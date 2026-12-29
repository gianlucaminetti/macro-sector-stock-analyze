from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from math import isfinite
from threading import Lock
from time import time
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.config import ROOT_DIR, Settings, get_settings
from app.etf_scouting.cli import export_ranking_csv
from app.etf_scouting.config import ScoutingConfig, load_etf_universe, load_scouting_config
from app.etf_scouting.data_provider import DEFAULT_CACHE_DIR, ETFScoutingDataProvider
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata
from app.etf_scouting.pac import (
    PacRequest,
    compare_pac,
    load_pac_pairs,
    pac_series_for,
    pac_tickers,
    pair_details,
    simulate_pac_comparison,
)
from app.etf_scouting.pac_plan import (
    BasketPacRequest,
    PlanRequest,
    evaluate_plan,
    evaluate_plan_comparison,
    simulate_basket_pac,
)
from app.etf_scouting.pipeline import (
    _parse_manual_tokens,
    _resolve_manual_etf,
    analyze_manual_tickers,
    run_etf_scouting,
)
from app.etf_scouting.universe_loader import load_full_ucits_universe

etf_scouting_router = APIRouter(prefix="/api/etf-scouting", tags=["etf-scouting"])


def _build_overridden_config(
    asset_class: str | None = None,
    exposure_tier: str | None = None,
    income_policy: Literal["acc", "dist", "both"] | None = None,
    preferred_domicile: str | None = None,
    domicile_mode: Literal["preference", "required"] | None = None,
    replication_mode: Literal["preference", "required"] | None = None,
    require_eur_hedged: bool | None = None,
    exclude_leveraged_and_inverse: bool | None = None,
    strategy: str | None = None,
    max_ter_pct: float | None = None,
    min_aum_eur_m: float | None = None,
    require_verified_aum_ter: bool | None = None,
    min_history_years: float | None = None,
    evaluation_window_years: int | None = None,
    rank_by_net_tax: bool | None = None,
    max_pairwise_correlation: float | None = None,
    max_downside_correlation: float | None = None,
    max_holdings_overlap: float | None = None,
    max_sector_overlap: float | None = None,
    max_etfs_per_area: int | None = None,
    construction_mode: Literal["free", "core_satellite"] | None = None,
    initial_capital_eur: float | None = None,
    as_of_date: date | None = None,
):
    cfg, _ = load_scouting_config()
    if asset_class is not None and asset_class.strip():
        cfg.gate1.asset_class = asset_class.strip().lower()
    if exposure_tier is not None:
        cfg.gate1.exposure_tier = None if exposure_tier.lower() in {"", "any", "all"} else exposure_tier.strip().lower()
    if income_policy is not None:
        cfg.gate1.income_policy = income_policy
    if preferred_domicile is not None and preferred_domicile.strip():
        cfg.gate1.preferred_domicile = preferred_domicile.strip()
    if domicile_mode is not None:
        cfg.gate1.domicile_mode = domicile_mode
    if replication_mode is not None:
        cfg.gate1.replication_mode = replication_mode
    if require_eur_hedged is not None:
        cfg.gate1.require_eur_hedged_for_non_eurozone = require_eur_hedged
    if exclude_leveraged_and_inverse is not None:
        cfg.gate1.exclude_leveraged_and_inverse = exclude_leveraged_and_inverse
    if strategy is not None:
        cfg.gate1.strategy = None if strategy.lower() in {"", "any", "all"} else strategy
    if max_ter_pct is not None:
        cfg.gate1.max_ter_pct = max_ter_pct
    if min_aum_eur_m is not None:
        cfg.gate1.min_aum_eur_m = min_aum_eur_m
    if require_verified_aum_ter is not None:
        cfg.gate1.require_verified_aum_ter = require_verified_aum_ter
    if min_history_years is not None:
        cfg.gate1.min_history_years = min_history_years
    if evaluation_window_years is not None:
        cfg.gate2.evaluation_window_years = None if evaluation_window_years == 0 else evaluation_window_years
    if rank_by_net_tax is not None:
        cfg.gate2.rank_by_net_tax = rank_by_net_tax
    if max_pairwise_correlation is not None:
        cfg.basket.max_pairwise_correlation = max_pairwise_correlation
    if max_downside_correlation is not None:
        cfg.basket.max_downside_correlation = max_downside_correlation
    if max_holdings_overlap is not None:
        cfg.basket.max_holdings_overlap = max_holdings_overlap
    if max_sector_overlap is not None:
        cfg.basket.max_sector_overlap = max_sector_overlap
    if max_etfs_per_area is not None:
        cfg.basket.max_etfs_per_area = max_etfs_per_area
    if construction_mode is not None:
        cfg.basket.construction_mode = construction_mode
    if initial_capital_eur is not None:
        cfg.basket.initial_capital_eur = initial_capital_eur
    if as_of_date is not None:
        cfg.reproducibility.as_of_date = as_of_date.isoformat()
    return cfg


@etf_scouting_router.get("/config")
def get_etf_scouting_config() -> dict:
    cfg, sha = load_scouting_config()
    return {"config": cfg.model_dump(), "config_sha256": sha}


def _query_config(
    asset_class: str | None = Query(default=None),
    exposure_tier: str | None = Query(default=None),
    income_policy: Literal["acc", "dist", "both"] | None = Query(default=None),
    preferred_domicile: str | None = Query(default=None),
    domicile_mode: Literal["preference", "required"] | None = Query(default=None),
    replication_mode: Literal["preference", "required"] | None = Query(default=None),
    require_eur_hedged: bool | None = Query(default=None),
    exclude_leveraged_and_inverse: bool | None = Query(default=None),
    strategy: str | None = Query(default=None),
    max_ter_pct: float | None = Query(default=None, ge=0.0, le=5.0),
    min_aum_eur_m: float | None = Query(default=None, ge=0.0),
    require_verified_aum_ter: bool | None = Query(default=None),
    min_history_years: float | None = Query(default=None, ge=0.5, le=30.0),
    evaluation_window_years: int | None = Query(default=None, ge=0, le=30),
    rank_by_net_tax: bool | None = Query(default=None),
    max_pairwise_correlation: float | None = Query(default=None, ge=-1.0, le=1.0),
    max_downside_correlation: float | None = Query(default=None, ge=-1.0, le=1.0),
    max_holdings_overlap: float | None = Query(default=None, ge=0.0, le=1.0),
    max_sector_overlap: float | None = Query(default=None, ge=0.0, le=1.0),
    max_etfs_per_area: int | None = Query(default=None, ge=1, le=10),
    construction_mode: Literal["free", "core_satellite"] | None = Query(default=None),
    initial_capital_eur: float | None = Query(default=None, gt=0.0),
    as_of_date: date | None = Query(default=None),
) -> ScoutingConfig:
    return _build_overridden_config(
        asset_class=asset_class,
        exposure_tier=exposure_tier,
        income_policy=income_policy,
        preferred_domicile=preferred_domicile,
        domicile_mode=domicile_mode,
        replication_mode=replication_mode,
        require_eur_hedged=require_eur_hedged,
        exclude_leveraged_and_inverse=exclude_leveraged_and_inverse,
        strategy=strategy,
        max_ter_pct=max_ter_pct,
        min_aum_eur_m=min_aum_eur_m,
        require_verified_aum_ter=require_verified_aum_ter,
        min_history_years=min_history_years,
        evaluation_window_years=evaluation_window_years,
        rank_by_net_tax=rank_by_net_tax,
        max_pairwise_correlation=max_pairwise_correlation,
        max_downside_correlation=max_downside_correlation,
        max_holdings_overlap=max_holdings_overlap,
        max_sector_overlap=max_sector_overlap,
        max_etfs_per_area=max_etfs_per_area,
        construction_mode=construction_mode,
        initial_capital_eur=initial_capital_eur,
        as_of_date=as_of_date,
    )


REPORT_DATABASE = ROOT_DIR / "data" / "etf_scouting_reports.db"
REPORT_TTL_SECONDS = 7 * 86400
RANKING_PAGE_SIZE = 50
_inflight_reports: dict[tuple[str, bool], Future[dict]] = {}
_inflight_lock = Lock()
_report_mem_cache: OrderedDict[tuple[str, str], tuple[int, dict]] = OrderedDict()
_report_cache_lock = Lock()
_REPORT_MEM_CACHE_MAX = 4


def _save_report(report: dict) -> None:
    REPORT_DATABASE.parent.mkdir(parents=True, exist_ok=True)
    now = int(time())
    with closing(sqlite3.connect(REPORT_DATABASE)) as connection, connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS reports (report_id TEXT PRIMARY KEY, created_at INTEGER, payload TEXT)"
        )
        connection.execute(
            "INSERT INTO reports VALUES (?, ?, ?)",
            (report["report_id"], now, json.dumps(report, ensure_ascii=False)),
        )
        connection.execute("DELETE FROM reports WHERE created_at < ?", (now - REPORT_TTL_SECONDS,))
    cache_key = (str(REPORT_DATABASE.resolve()), report["report_id"])
    with _report_cache_lock:
        _report_mem_cache[cache_key] = (now, report)
        _report_mem_cache.move_to_end(cache_key)
        while len(_report_mem_cache) > _REPORT_MEM_CACHE_MAX:
            _report_mem_cache.popitem(last=False)


def _load_report(report_id: str) -> dict:
    now = int(time())
    cache_key = (str(REPORT_DATABASE.resolve()), report_id)
    with _report_cache_lock:
        cached = _report_mem_cache.get(cache_key)
        if cached is not None:
            created_at, payload = cached
            if created_at >= now - REPORT_TTL_SECONDS:
                _report_mem_cache.move_to_end(cache_key)
                return payload
            _report_mem_cache.pop(cache_key, None)
    row = None
    if REPORT_DATABASE.is_file():
        with closing(sqlite3.connect(REPORT_DATABASE)) as connection:
            row = connection.execute(
                "SELECT created_at, payload FROM reports WHERE report_id = ? AND created_at >= ?",
                (report_id, now - REPORT_TTL_SECONDS),
            ).fetchone()
    if row is None:
        raise HTTPException(404, "Report non più disponibile. Riesegui lo scouting.")
    created_at, raw_payload = row
    parsed = json.loads(raw_payload)
    with _report_cache_lock:
        _report_mem_cache[cache_key] = (int(created_at), parsed)
        _report_mem_cache.move_to_end(cache_key)
        while len(_report_mem_cache) > _REPORT_MEM_CACHE_MAX:
            _report_mem_cache.popitem(last=False)
    return parsed


def _basket_profile_key(cfg: ScoutingConfig) -> str:
    payload = {
        "gate1": cfg.gate1.model_dump(),
        "gate2": {
            "evaluation_window_years": cfg.gate2.evaluation_window_years,
            "rank_by_net_tax": cfg.gate2.rank_by_net_tax,
        },
        "basket": {
            k: v
            for k, v in cfg.basket.model_dump().items()
            if k not in {"initial_capital_eur"}
        },
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _get_current_macro_regime() -> str | None:
    try:
        from app.database import SessionLocal
        from app.models.database import AnalysisRun

        with SessionLocal() as db:
            run = db.query(AnalysisRun).order_by(AnalysisRun.created_at.desc()).first()
            if run and isinstance(run.result, dict):
                macro = run.result.get("macro")
                if isinstance(macro, dict):
                    regime = macro.get("regime") or macro.get("regime_label")
                    if regime:
                        return str(regime).strip()
    except Exception:
        return None
    return None


def _ensure_basket_history_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS basket_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_key TEXT NOT NULL,
            valid_since TEXT NOT NULL,
            recorded_at INTEGER NOT NULL,
            status TEXT NOT NULL,
            selected_isins TEXT NOT NULL,
            macro_regime TEXT,
            portfolio_score REAL,
            change_reason TEXT NOT NULL
        )
        """
    )


def _load_latest_basket_state(profile_key: str) -> dict | None:
    if not REPORT_DATABASE.is_file():
        return None
    with closing(sqlite3.connect(REPORT_DATABASE)) as connection:
        _ensure_basket_history_table(connection)
        row = connection.execute(
            """
            SELECT valid_since, status, selected_isins, macro_regime, portfolio_score, change_reason
            FROM basket_history
            WHERE profile_key = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (profile_key,),
        ).fetchone()
    if row is None:
        return None
    valid_since, status, isins_json, macro_regime, portfolio_score, change_reason = row
    return {
        "valid_since": valid_since,
        "status": status,
        "selected_isins": json.loads(isins_json),
        "macro_regime": macro_regime,
        "portfolio_score": portfolio_score,
        "change_reason": change_reason,
    }


def _record_and_load_basket_history(profile_key: str, basket: dict) -> list[dict]:
    REPORT_DATABASE.parent.mkdir(parents=True, exist_ok=True)
    now = int(time())
    validity = basket.get("validity") or {}
    status = validity.get("status")
    selected = basket.get("selected_isins") or []
    with closing(sqlite3.connect(REPORT_DATABASE)) as connection, connection:
        _ensure_basket_history_table(connection)
        if selected and status in {"initial", "changed"}:
            connection.execute(
                """
                INSERT INTO basket_history (
                    profile_key, valid_since, recorded_at, status, selected_isins,
                    macro_regime, portfolio_score, change_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile_key,
                    str(validity.get("valid_since") or date.today().isoformat()),
                    now,
                    status,
                    json.dumps(selected, ensure_ascii=False),
                    validity.get("macro_regime"),
                    basket.get("portfolio_score"),
                    str(validity.get("change_reason") or ""),
                ),
            )
        rows = connection.execute(
            """
            SELECT valid_since, status, selected_isins, macro_regime, change_reason
            FROM basket_history
            WHERE profile_key = ?
            ORDER BY id DESC
            LIMIT 6
            """,
            (profile_key,),
        ).fetchall()
    return [
        {
            "valid_since": r[0],
            "status": r[1],
            "selected_isins": json.loads(r[2]),
            "macro_regime": r[3],
            "change_reason": r[4],
        }
        for r in rows
    ]


@etf_scouting_router.get("/run")
def run_etf_scouting_endpoint(
    cfg: ScoutingConfig = Depends(_query_config),
    refresh: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
) -> dict:
    key = (cfg.model_dump_json(), refresh)
    with _inflight_lock:
        job = _inflight_reports.get(key)
        if job is None:
            job = Future()
            _inflight_reports[key] = job
            owner = True
        else:
            owner = False
    if owner:
        try:
            profile_key = _basket_profile_key(cfg)
            prev_basket = _load_latest_basket_state(profile_key)
            macro_regime = _get_current_macro_regime()
            report = run_etf_scouting(
                config=cfg,
                settings=settings,
                force_refresh=refresh,
                previous_basket=prev_basket,
                current_macro_regime=macro_regime,
            )
            if isinstance(report.get("basket"), dict):
                history = _record_and_load_basket_history(profile_key, report["basket"])
                report["basket"].setdefault("validity", {})["history"] = history
            report["report_id"] = uuid4().hex
            _save_report(report)
            job.set_result(report)
        except Exception as exc:
            job.set_exception(exc)
            raise
        finally:
            with _inflight_lock:
                _inflight_reports.pop(key)
    else:
        report = job.result()
    first_page = report["ranking"][:RANKING_PAGE_SIZE]
    return {
        **{key: value for key, value in report.items() if key != "pac_metadata"}, "ranking": first_page,
        "summary": {**report["summary"], "ranking_rows_returned": len(first_page)},
    }


@etf_scouting_router.get("/ranking")
def get_ranking_page(
    report_id: str = Query(min_length=1, max_length=64),
    status: Literal["all", "candidates", "eligible", "insufficient_history", "needs_review", "excluded"] = "all",
    q: str = Query(default="", max_length=150),
    sort_by: Literal[
        "rank", "ticker", "isin", "status", "asset_class", "exposure_tier", "area", "sector_label",
        "income_policy", "domicile", "white_list_pct", "ter_pct",
        "aum_eur_m", "history_years", "cagr_reg", "net_cagr_it", "tax_drag_annual_bps", "r_squared",
        "primary_score", "final_score", "net_final_score", "calmar",
        "sharpe", "sortino", "volatility", "max_drawdown", "ulcer_index", "ret_5y", "rank_instability",
        "tracking_difference_pct",
    ] = "rank",
    ascending: bool = True,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=RANKING_PAGE_SIZE, ge=1, le=100),
) -> dict:
    query = q.strip().casefold()
    filtered = []
    for row in _load_report(report_id)["ranking"]:
        gate = row["gate1"]["status"]
        matches_status = status in {"all", gate} or (status == "candidates" and gate != "excluded")
        if matches_status and any(query in row[field].casefold() for field in ("isin", "ticker", "name")):
            filtered.append(row)

    def sort_value(row: dict):
        if sort_by == "ret_5y":
            return row["gate2"]["returns_by_horizon"].get("5Y")
        value = row.get(sort_by, row["gate1"].get(sort_by, row["gate2"].get(sort_by)))
        return value.casefold() if isinstance(value, str) else value if isinstance(value, (int, float)) else None

    valued = [(row, sort_value(row)) for row in filtered]
    ranked = [pair for pair in valued if pair[1] is not None]
    _COMPARABLE_SORT_FIELDS = {
        "cagr_reg", "net_cagr_it", "tax_drag_annual_bps", "r_squared",
        "primary_score", "final_score", "net_final_score", "calmar",
        "sharpe", "sortino", "volatility", "max_drawdown", "ulcer_index",
        "ret_5y", "rank_instability", "tracking_difference_pct",
    }
    if sort_by in _COMPARABLE_SORT_FIELDS:
        comp = [pair for pair in ranked if pair[0].get("gate2", {}).get("window_comparable", True)]
        non_comp = [pair for pair in ranked if not pair[0].get("gate2", {}).get("window_comparable", True)]
        comp.sort(key=lambda pair: pair[1], reverse=not ascending)
        non_comp.sort(key=lambda pair: pair[1], reverse=not ascending)
        ranked = comp + non_comp
    else:
        ranked.sort(key=lambda pair: pair[1], reverse=not ascending)
    ordered = [row for row, _ in ranked] + [row for row, value in valued if value is None]
    return {
        "rows": ordered[offset : offset + limit], "total": len(ordered),
        "pac_isins": [row["isin"] for row in filtered if row.get("pac_available")],
    }


@etf_scouting_router.get("/export/{fmt}")
def export_etf_scouting(
    fmt: Literal["json", "csv"],
    report_id: str = Query(min_length=1, max_length=64),
) -> Response:
    report = _load_report(report_id)
    if fmt == "csv":
        return Response(
            content=export_ranking_csv(report),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="etf-scouting-ranking.csv"'},
        )
    return Response(
        content=json.dumps(report, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="etf-scouting-report.json"'},
    )


_MAX_MANUAL_TICKERS = 30


@etf_scouting_router.get("/manual")
def run_manual_tickers_endpoint(
    tickers: str = Query(..., min_length=1, max_length=1500, description="Lista di ticker o ISIN separati da virgola, spazio o a capo"),
    as_of_date: date | None = Query(default=None),
    refresh: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
) -> dict:
    tokens = _parse_manual_tokens(tickers)
    if len(tokens) > _MAX_MANUAL_TICKERS:
        raise HTTPException(
            422,
            f"Troppi ticker inseriti ({len(tokens)}): il limite massimo per richiesta è {_MAX_MANUAL_TICKERS}.",
        )
    cfg = _build_overridden_config(as_of_date=as_of_date)
    try:
        return analyze_manual_tickers(tokens, config=cfg, settings=settings, force_refresh=refresh)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _pac_selection(report_id: str | None) -> tuple[dict[str, tuple[ETFMetadata, ...]], dict[str, dict]]:
    if report_id is None:
        return load_pac_pairs(), {}
    report = _load_report(report_id)
    ranked = {row["isin"]: row for row in report["ranking"]}
    if "pac_metadata" in report:
        by_isin = {item["isin"]: ETFMetadata(**item) for item in report["pac_metadata"]}
    else:
        universe, _ = load_etf_universe()
        by_isin = {
            etf.isin: replace(etf, yahoo_tickers=ranked[etf.isin].get("pac_tickers", pac_tickers(etf)))
            for etf in universe if etf.isin in ranked and ranked[etf.isin].get("pac_available")
        }
    selections = {isin: (by_isin[isin],) for isin in ranked if isin in by_isin}
    selections.update(load_pac_pairs(list(by_isin.values())))
    return selections, ranked


@etf_scouting_router.get("/pac/pairs")
def get_pac_pairs(report_id: str | None = Query(default=None, max_length=64)) -> list[dict]:
    selections, ranked = _pac_selection(report_id)
    options = []
    for group, selection in selections.items():
        option = pair_details(group, selection)
        for item in option["classes"]:
            row = ranked.get(item["isin"])
            if row:
                item["ranking_status"] = row["gate1"]["status_label"]
                ret_5y = (row.get("gate2", {}).get("returns_by_horizon") or {}).get("5Y")
                item["ret_5y_pct"] = round(float(ret_5y) * 100.0, 2) if ret_5y is not None else None
        options.append(option)
    return options


def _pac_market_data(
    request: PacRequest, settings: Settings,
) -> tuple[tuple[ETFMetadata, ...], dict[str, ETFMarketSeries]]:
    selections, _ = _pac_selection(request.report_id)
    pair = selections.get(request.group)
    if pair is None:
        raise HTTPException(422, "Selezione assente dalla classifica indicata o non verificabile per il PAC.")
    if request.start_month and request.start_month.day != 1:
        raise HTTPException(422, "Il mese iniziale deve essere indicato con il giorno 01.")
    cfg, _ = load_scouting_config()
    data_config = cfg.data.model_copy(update={
        "primary_source": "yahoo_finance",
        "fallback_sources": ["yahoo_finance"],
        "history_years": max(10, cfg.data.history_years),
    })
    series = {}
    today = date.today()
    prefer_xetra = all(any(ticker.endswith(".DE") for ticker in pac_tickers(etf)) for etf in pair)
    for etf in pair:
        tickers = pac_tickers(etf)
        if prefer_xetra:
            tickers.sort(key=lambda ticker: not ticker.endswith(".DE"))
        reason = "Nessuna quotazione in euro verificabile."
        for ticker in tickers:
            suffix = ticker[-2:]
            provider = ETFScoutingDataProvider(
                data_config, settings=settings,
                cache_dir=DEFAULT_CACHE_DIR / ("pac_xetra" if suffix == "DE" else f"pac_{suffix.lower()}"),
            )
            listing = replace(etf, yahoo_tickers=[ticker])
            result, _ = provider.fetch_universe_series([listing])
            cached = result.get(etf.isin)
            if cached and cached.points and cached.ticker_used != ticker:
                result, _ = provider.fetch_universe_series([listing], force_refresh=True)
            try:
                item = pac_series_for(listing, result)
            except ValueError as exc:
                reason = str(exc)
                continue
            needs_return = not isinstance(request, PlanRequest) or request.annual_return_pct is None
            if needs_return and (
                item.has_incomplete_adj_close or any("close grezzo" in warning for warning in item.warnings)
            ):
                reason = "Serie total return non verificabile."
                continue
            if isinstance(request, PlanRequest):
                if not any(
                    today - timedelta(days=7) <= point.obs_date < today
                    and isfinite(point.raw_close_eur) and point.raw_close_eur > 0
                    for point in reversed(item.points)
                ):
                    reason = "Chiusura recente in euro non disponibile."
                    continue
                if etf.income_policy == "dist" and request.annual_yield_pct is None and not item.dividends:
                    reason = "Distribuzioni storiche non disponibili."
                    continue
            else:
                completed = today.replace(day=1)
                months = {p.obs_date.year * 12 + p.obs_date.month for p in item.points if p.obs_date < completed}
                if request.start_month:
                    month = request.start_month.year * 12 + request.start_month.month
                    covers_window = all(index in months for index in range(month, month + request.months))
                else:
                    covers_window = len(months) >= request.months
                if not covers_window:
                    reason = "Storico insufficiente per la durata e il mese richiesti."
                    continue
            series[etf.isin] = item
            break
        if etf.isin not in series:
            raise HTTPException(422, f"{etf.isin} ({', '.join(tickers)}). {reason}")
    return pair, series


def _pac_compare_market_data(
    raw_tokens: list[str],
    exclude_isins: set[str],
    settings: Settings,
    *,
    report_id: str | None = None,
) -> list[tuple[str, ETFMetadata, ETFMarketSeries]]:
    tokens = _parse_manual_tokens(raw_tokens)[:6]
    if not tokens:
        return []
    cfg, _ = load_scouting_config()
    universe, _, _ = load_full_ucits_universe(
        include_xetra_catalog=cfg.data.include_xetra_catalog,
        force_refresh=False,
        cache_ttl_seconds=cfg.data.cache_ttl_seconds,
    )
    # Voce 17: preserva i metadati/profili verificati dal report attivo (es. ETF Xetra)
    if report_id:
        try:
            saved = _load_report(report_id)
            report_meta: dict[str, ETFMetadata] = {}
            for item in saved.get("pac_metadata") or []:
                etf_obj = ETFMetadata(**item)
                report_meta[etf_obj.isin.upper()] = etf_obj
            for row in saved.get("ranking") or []:
                ri = str(row["isin"]).upper()
                if ri not in report_meta and row.get("income_policy") in {"acc", "dist"}:
                    fallback_tickers = list(row.get("pac_tickers") or [])
                    md_ticker = (row.get("market_data") or {}).get("ticker_used")
                    if md_ticker and md_ticker not in fallback_tickers:
                        fallback_tickers.append(md_ticker)
                    row_ticker = row.get("ticker")
                    if row_ticker and row_ticker != "n.d." and row_ticker not in fallback_tickers:
                        fallback_tickers.append(row_ticker)
                    report_meta[ri] = ETFMetadata(
                        isin=ri,
                        name=row.get("name", ri),
                        issuer=row.get("issuer", "n.d."),
                        asset_class=row.get("asset_class", "equity"),
                        strategy=row.get("strategy", "broad_market"),
                        area=row.get("area", "Mondo"),
                        currency_hedged_eur=bool(row.get("currency_hedged_eur", False)),
                        eurozone_eur=bool(row.get("eurozone_eur", False)),
                        listing_currency=row.get("listing_currency", "EUR"),
                        income_policy=row.get("income_policy", "unknown"),
                        domicile=row.get("domicile", "n.d."),
                        aum_eur_m=row.get("aum_eur_m"),
                        ter_pct=row.get("ter_pct"),
                        replication=row.get("replication", "unknown"),
                        exchanges=row.get("exchanges") or [],
                        yahoo_tickers=fallback_tickers,
                        issuer_verified=bool((row.get("metadata_audit") or {}).get("issuer_verified", False)),
                        profile_verified=bool((row.get("metadata_audit") or {}).get("profile_verified", False)),
                    )
            if report_meta:
                universe = [report_meta.get(e.isin.upper(), e) for e in universe]
                existing_isins = {e.isin.upper() for e in universe}
                for isin_k, meta_v in report_meta.items():
                    if isin_k not in existing_isins:
                        universe.append(meta_v)
        except HTTPException:
            pass
    resolved: list[tuple[str, ETFMetadata]] = []
    seen = set(exclude_isins)
    for tok in tokens:
        try:
            etf = _resolve_manual_etf(tok, universe)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if etf.isin in seen:
            continue
        seen.add(etf.isin)
        resolved.append((tok, etf))
    if not resolved:
        return []

    data_config = cfg.data.model_copy(update={
        "primary_source": "yahoo_finance",
        "fallback_sources": ["yahoo_finance"],
        "history_years": max(10, cfg.data.history_years),
    })
    provider = ETFScoutingDataProvider(
        data_config,
        settings=settings,
        cache_dir=DEFAULT_CACHE_DIR / "pac_compare",
    )
    series_map, _ = provider.fetch_universe_series([etf for _, etf in resolved])
    mismatched = [
        etf for tok, etf in resolved
        if "." in tok and (item := series_map.get(etf.isin)) and item.points and item.ticker_used != tok
    ]
    if mismatched:
        refreshed, _ = provider.fetch_universe_series(mismatched, force_refresh=True)
        for etf in mismatched:
            item = refreshed.get(etf.isin)
            if item and item.ticker_used == etf.yahoo_tickers[0]:
                series_map[etf.isin] = item
            else:
                previous = series_map[etf.isin]
                series_map[etf.isin] = replace(
                    previous, points=[], dividends=[], error="Quotazione esatta non disponibile.",
                )
    return [(tok, etf, series_map[etf.isin]) for tok, etf in resolved if etf.isin in series_map]


@etf_scouting_router.post("/pac")
def simulate_pac_endpoint(request: PacRequest, settings: Settings = Depends(get_settings)) -> dict:
    pair, series = _pac_market_data(request, settings)
    today = date.today()
    try:
        report = compare_pac(pair, series, request, today)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if request.compare_tickers:
        win_start = date.fromisoformat(report["start"])
        win_end = date.fromisoformat(report["end"])
        extras = _pac_compare_market_data(
            request.compare_tickers, {e.isin for e in pair}, settings, report_id=request.report_id
        )
        report["comparisons"] = [
            simulate_pac_comparison(etf, comp_series, request, win_start, win_end, input_token=tok)
            for tok, etf, comp_series in extras
        ]
    else:
        report["comparisons"] = []
    return report


@etf_scouting_router.post("/pac/plan")
def plan_pac_endpoint(request: PlanRequest, settings: Settings = Depends(get_settings)) -> dict:
    pair, series = _pac_market_data(request, settings)
    today = date.today()
    try:
        report = evaluate_plan(pair, series, request, today)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if request.compare_tickers:
        extras = _pac_compare_market_data(
            request.compare_tickers, {e.isin for e in pair}, settings, report_id=request.report_id
        )
        report["benchmark_comparisons"] = [
            evaluate_plan_comparison(etf, comp_series, request, today, input_token=tok)
            for tok, etf, comp_series in extras
        ]
    else:
        report["benchmark_comparisons"] = []
    return report


@etf_scouting_router.post("/pac/basket")
def simulate_basket_pac_endpoint(request: BasketPacRequest, settings: Settings = Depends(get_settings)) -> dict:
    cfg, _ = load_scouting_config()
    by_isin: dict[str, ETFMetadata] = {}
    allowed_report_isins: set[str] | None = None

    if request.report_id is not None:
        # Report scaduto o inesistente -> 404 esplicito (mai silenziosamente ignorato)
        saved = _load_report(request.report_id)
        allowed_report_isins = {str(r["isin"]).upper() for r in saved.get("ranking") or []}
        for item in saved.get("pac_metadata") or []:
            etf_obj = ETFMetadata(**item)
            by_isin[etf_obj.isin.upper()] = etf_obj
        for row in saved.get("ranking") or []:
            ri = str(row["isin"]).upper()
            if ri not in by_isin:
                by_isin[ri] = ETFMetadata(
                    isin=ri,
                    name=row.get("name", ri),
                    issuer=row.get("issuer", "n.d."),
                    asset_class=row.get("asset_class", "equity"),
                    strategy=row.get("strategy", "broad_market"),
                    area=row.get("area", "Mondo"),
                    currency_hedged_eur=bool(row.get("currency_hedged_eur", False)),
                    eurozone_eur=bool(row.get("eurozone_eur", False)),
                    listing_currency=row.get("listing_currency", "EUR"),
                    income_policy=row.get("income_policy", "unknown"),
                    domicile=row.get("domicile", "n.d."),
                    aum_eur_m=row.get("aum_eur_m"),
                    ter_pct=row.get("ter_pct"),
                    replication=row.get("replication", "unknown"),
                    exchanges=row.get("exchanges") or [],
                    yahoo_tickers=row.get("pac_tickers") or [],
                    white_list_pct=row.get("white_list_pct"),
                    issuer_verified=bool((row.get("metadata_audit") or {}).get("issuer_verified", False)),
                    profile_verified=bool((row.get("metadata_audit") or {}).get("profile_verified", False)),
                )
    else:
        universe, _, _ = load_full_ucits_universe(
            include_xetra_catalog=cfg.data.include_xetra_catalog,
            force_refresh=False,
            cache_ttl_seconds=cfg.data.cache_ttl_seconds,
        )
        for e in universe:
            by_isin[e.isin.upper()] = e

    selected: list[ETFMetadata] = []
    seen: set[str] = set()
    for raw_isin in request.isins:
        isin = raw_isin.strip().upper()
        if not isin or isin in seen:
            continue
        seen.add(isin)
        if allowed_report_isins is not None and isin not in allowed_report_isins:
            raise HTTPException(422, f"ISIN {isin} estraneo al report indicato.")
        meta = by_isin.get(isin)
        if meta is None:
            raise HTTPException(422, f"Strumento {isin} non presente nel catalogo verificato.")
        selected.append(meta)
    if len(selected) < 2:
        raise HTTPException(422, "Servono almeno 2 ETF distinti per il PAC multi-ETF sul paniere.")

    # Voce 21: evita chiamate al provider se rendimento manuale e nessun ETF è dist;
    # su paniere misto con rendimento manuale scarica solo gli ETF a distribuzione.
    to_fetch = selected if request.annual_return_pct is None else [e for e in selected if e.income_policy == "dist"]
    series_map: dict[str, ETFMarketSeries] = {}
    if to_fetch:
        data_config = cfg.data.model_copy(update={"history_years": max(10, cfg.data.history_years)})
        provider = ETFScoutingDataProvider(data_config, settings=settings)
        series_map, _ = provider.fetch_universe_series(to_fetch)
    try:
        return simulate_basket_pac(selected, series_map, request, date.today())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
