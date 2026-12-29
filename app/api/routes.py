import asyncio
import json
from datetime import datetime, timezone
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import __version__
from app.config import Settings, get_settings
from app.database import get_db
from app.providers.ibkr_common import (
    candidate_ibkr_ports,
    ibapi_installed,
    market_data_label,
    probe_ibkr_connection,
)
from app.providers.registry import provider_catalog
from app.schemas import HealthResponse, PortfolioSizingRequest, RefreshResponse, SimulationRequest, UserSettings
from app.scoring import ScoringEngine
from app.services.analysis import AnalysisService
from app.services.backtest import backtest_status
from app.services.export import export_csv, export_html, export_json
from app.services.portfolio import PORTFOLIO_RULE_VERSION, build_portfolio_hypothesis, size_portfolio
from app.services.real_analysis import build_business_cycle_analysis

router = APIRouter(prefix="/api")

_refresh_jobs: dict[str, dict] = {}
_refresh_jobs_lock = Lock()


def _publish_refresh(job_id: str, event: str, **payload) -> None:
    item = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    with _refresh_jobs_lock:
        job = _refresh_jobs.get(job_id)
        if not job:
            return
        job["events"].append(item)
        job["status"] = payload.get("status", job["status"])
        if len(_refresh_jobs) > 20:
            completed = [
                key
                for key, value in _refresh_jobs.items()
                if value["status"] in {"completed", "failed"}
            ]
            for key in completed[:-10]:
                _refresh_jobs.pop(key, None)


async def _run_refresh_job(job_id: str, bind: Engine, settings: Settings) -> None:
    session_factory = sessionmaker(bind=bind, autoflush=False, expire_on_commit=False)
    db = session_factory()
    try:
        _publish_refresh(job_id, "progress", status="running", percent=2, message="Job avviato")
        analyzer = AnalysisService(db, settings)
        run = await analyzer.refresh(
            lambda percent, message, provider=None: _publish_refresh(
                job_id,
                "progress",
                status="running",
                percent=percent,
                message=message,
                provider=provider,
            )
        )
        _publish_refresh(
            job_id,
            "complete",
            status="completed",
            percent=100,
            message="Aggiornamento completato",
            run_id=run.id,
            mode=run.mode,
            warnings=run.errors
            + (["Ranking e tesi sono dimostrativi"] if run.mode == "demo" else []),
        )
    except Exception as exc:
        db.rollback()
        _publish_refresh(
            job_id,
            "error",
            status="failed",
            percent=100,
            message="Aggiornamento non riuscito",
            detail=str(exc),
        )
    finally:
        db.close()


def service(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> AnalysisService:
    return AnalysisService(db, settings)


@router.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> HealthResponse:
    db.execute(text("SELECT 1"))
    return HealthResponse(
        status="ok",
        version=__version__,
        mode=(
            "demo"
            if settings.demo_mode
            else "live-partial-enabled"
            if settings.ibkr_enabled
            else "live-partial"
        ),
        database="ok",
        providers={
            "fixture": "test-only" if settings.demo_mode else "esclusa dalla pipeline reale",
            "fred": "configurato" if settings.fred_api_key else "non configurato",
            "ibkr": "abilitato" if settings.ibkr_enabled else "disabilitato",
            "sector_etfs": "abilitato" if settings.ibkr_enabled else "solo anagrafica UCITS",
            "ecb": "abilitato" if settings.ecb_enabled else "disabilitato",
            "eurostat": "abilitato" if settings.eurostat_enabled else "disabilitato",
            "world_bank": "abilitato" if settings.world_bank_enabled else "disabilitato",
            "commodities": "abilitato" if settings.commodities_enabled else "disabilitato",
            "sec_edgar": "configurato" if settings.sec_enabled and settings.sec_user_agent else "contatto richiesto",
            "official_news": "abilitato" if settings.official_news_enabled else "disabilitato",
            "geopolitics": "abilitato" if settings.geopolitical_enabled else "disabilitato",
            "ollama": (
                f"locale · {settings.ollama_model}"
                if settings.llm_provider == "ollama"
                else "disabilitato"
            ),
        },
    )


@router.post("/refresh", response_model=RefreshResponse, status_code=status.HTTP_202_ACCEPTED)
async def refresh(
    background_tasks: BackgroundTasks,
    analyzer: AnalysisService = Depends(service),
    settings: Settings = Depends(get_settings),
) -> RefreshResponse:
    job_id = uuid4().hex
    with _refresh_jobs_lock:
        _refresh_jobs[job_id] = {"status": "queued", "events": []}
    _publish_refresh(job_id, "progress", status="queued", percent=0, message="Aggiornamento in coda")
    background_tasks.add_task(_run_refresh_job, job_id, analyzer.db.get_bind(), settings)
    return RefreshResponse(
        job_id=job_id,
        status="queued",
        stream_url=f"/api/refresh/stream?job_id={job_id}",
    )


@router.get("/refresh/stream")
async def refresh_stream(job_id: str = Query(..., min_length=1)) -> StreamingResponse:
    with _refresh_jobs_lock:
        if job_id not in _refresh_jobs:
            raise HTTPException(status_code=404, detail="Job di aggiornamento non trovato")

    async def events():
        cursor = 0
        while True:
            with _refresh_jobs_lock:
                job = _refresh_jobs.get(job_id)
                pending = list(job["events"][cursor:]) if job else []
                terminal = bool(job and job["status"] in {"completed", "failed"})
            for item in pending:
                cursor += 1
                yield f"event: {item['event']}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            if terminal and not pending:
                break
            if not pending:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/refresh/status")
def refresh_status(job_id: str = Query(..., min_length=1)) -> dict:
    with _refresh_jobs_lock:
        job = _refresh_jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job di aggiornamento non trovato")
        latest = dict(job["events"][-1]) if job["events"] else {}
        return {
            "job_id": job_id,
            "status": job["status"],
            "percent": latest.get("percent", 0),
            "message": latest.get("message", "Aggiornamento in corso"),
            "provider": latest.get("provider"),
            "detail": latest.get("detail"),
            "run_id": latest.get("run_id"),
        }


@router.get("/dashboard")
async def dashboard(analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    result = dict(run.result)
    macro = dict(result.get("macro", {}))
    if "business_cycle" not in macro:
        macro["business_cycle"] = build_business_cycle_analysis(macro.get("indicators", []))
        result["macro"] = macro
    if result.get("portfolio_hypothesis", {}).get("version") != PORTFOLIO_RULE_VERSION:
        settings = UserSettings.model_validate(run.parameters)
        result["portfolio_hypothesis"] = build_portfolio_hypothesis(run.result, settings)
    return {"run_id": run.id, "run_created_at": run.created_at.isoformat(), "run_status": run.status, **result}


@router.get("/sectors")
async def sectors(analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    return {"mode": run.mode, "as_of": run.result.get("as_of"), "items": run.result.get("sectors", [])}


@router.get("/stocks/{ticker}")
async def stock(ticker: str, analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    for item in run.result.get("stocks", []):
        if item["ticker"].casefold() == ticker.casefold():
            return {"mode": run.mode, "as_of": run.result.get("as_of"), "item": item}
    raise HTTPException(status_code=404, detail="Titolo non presente nella shortlist corrente")


@router.get("/news")
async def news(analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    return {"mode": run.mode, "as_of": run.result.get("as_of"), "items": run.result.get("news", [])}


@router.get("/providers/ibkr/status")
def ibkr_status(settings: Settings = Depends(get_settings)) -> dict:
    has_ibapi = ibapi_installed()
    candidates = candidate_ibkr_ports(settings.ibkr_port, auto_detect=settings.ibkr_auto_detect_port)
    probe = (
        probe_ibkr_connection(
            settings.ibkr_host,
            settings.ibkr_port,
            auto_detect=settings.ibkr_auto_detect_port,
        )
        if settings.ibkr_enabled
        else {
            "connected": False,
            "active_port": None,
            "client_type": None,
            "account_mode": None,
            "port_label": None,
            "candidate_ports": candidates,
        }
    )
    connected = bool(settings.ibkr_enabled and has_ibapi and probe["connected"])
    active_port = probe["active_port"] if connected else None
    if not settings.ibkr_enabled:
        status_label = "IBKR disabilitato"
    elif not has_ibapi:
        status_label = "IBKR: libreria ibapi assente"
    elif connected:
        status_label = f"IBKR connesso · {probe['port_label']} (:{active_port})"
    else:
        status_label = f"IBKR offline (porte {', '.join(map(str, candidates))})"

    return {
        "enabled": settings.ibkr_enabled,
        "ibapi_installed": has_ibapi,
        "connected": connected,
        "status_label": status_label,
        "universe_enabled": settings.ibkr_universe_enabled,
        "universe_max_symbols": settings.ibkr_universe_max_symbols,
        "universe_regions": ["US", "EU", "CN/HK"],
        "scanner_rows": settings.ibkr_scanner_rows,
        "host": settings.ibkr_host,
        "port": active_port or settings.ibkr_port,
        "configured_port": settings.ibkr_port,
        "active_port": active_port,
        "auto_detect_port": settings.ibkr_auto_detect_port,
        "candidate_ports": candidates,
        "client_type": probe["client_type"] if connected else None,
        "account_mode": probe["account_mode"] if connected else None,
        "port_label": probe["port_label"] if connected else None,
        "requested_market_data_type": settings.ibkr_market_data_type,
        "requested_market_data_label": market_data_label(settings.ibkr_market_data_type),
        "read_only_implementation": True,
        "order_methods_present": False,
    }


@router.get("/providers/status")
def providers_status(settings: Settings = Depends(get_settings)) -> list[dict]:
    return [item.__dict__ for item in provider_catalog(settings)]


@router.get("/history")
def history(limit: int = Query(20, ge=1, le=100), analyzer: AnalysisService = Depends(service)) -> list[dict]:
    return [
        {
            "id": run.id,
            "created_at": run.created_at,
            "mode": run.mode,
            "status": run.status,
            "algorithm_version": run.algorithm_version,
            "providers": run.providers,
            "missing_data": run.missing_data,
            "errors": run.errors,
        }
        for run in analyzer.history(limit)
    ]


@router.get("/settings", response_model=UserSettings)
def get_user_settings(analyzer: AnalysisService = Depends(service)) -> UserSettings:
    return analyzer.get_user_settings()


@router.put("/settings", response_model=UserSettings)
def update_user_settings(payload: UserSettings, analyzer: AnalysisService = Depends(service)) -> UserSettings:
    return analyzer.save_user_settings(payload)


@router.get("/backtest")
def backtest(analyzer: AnalysisService = Depends(service)) -> dict:
    return backtest_status(analyzer.db)


@router.get("/portfolio")
async def portfolio(analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    if (hypothesis := run.result.get("portfolio_hypothesis")) and hypothesis.get("version") == PORTFOLIO_RULE_VERSION:
        return hypothesis
    settings = UserSettings.model_validate(run.parameters)
    return build_portfolio_hypothesis(run.result, settings)


@router.post("/portfolio/size")
async def portfolio_size(payload: PortfolioSizingRequest, analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    settings = UserSettings.model_validate(run.parameters)
    hypothesis = build_portfolio_hypothesis(run.result, settings)
    return size_portfolio(
        hypothesis,
        run.result,
        payload.capital,
        payload.leverage_multiplier,
        payload.default_initial_margin_pct,
        payload.margin_requirements,
    )


@router.post("/simulate")
async def simulate(payload: SimulationRequest, analyzer: AnalysisService = Depends(service)) -> dict:
    run = await analyzer.latest_or_create()
    settings = UserSettings.model_validate(run.parameters)
    return ScoringEngine(settings).simulate(run.result, payload.model_dump())


@router.get("/export/{format}")
async def export(
    format: Literal["json", "csv", "html"], analyzer: AnalysisService = Depends(service)
) -> Response:
    run = await analyzer.latest_or_create()
    exporters = {
        "json": (export_json, "application/json", "analysis.json"),
        "csv": (export_csv, "text/csv; charset=utf-8", "analysis.csv"),
        "html": (export_html, "text/html; charset=utf-8", "analysis-report.html"),
    }
    exporter, media_type, filename = exporters[format]
    return Response(
        content=exporter(run.result),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
