import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import ROOT_DIR, Settings
from app.models import AnalysisRun, AppSettings, ProviderCache
from app.providers.demo import DemoProvider
from app.providers.commodities import IBKRWeeklyGoldProvider, WorldBankCommodityProvider
from app.providers.etf import IBKRSectorETFProvider
from app.providers.fred import FredMacroProvider
from app.providers.geopolitical import GeopoliticalRiskProvider
from app.providers.ibkr_universe import IBKRUniverseProvider
from app.providers.llm import OllamaProvider
from app.providers.macro import ECBMacroProvider, EurostatMacroProvider, WorldBankMacroProvider
from app.providers.official_news import OfficialNewsProvider
from app.providers.registry import provider_catalog
from app.providers.sec import SECEdgarProvider
from app.schemas import UserSettings
from app.scoring import ALGORITHM_VERSION, ScoringEngine
from app.services.real_analysis import build_real_result
from app.services.portfolio import build_portfolio_hypothesis
from app.services.snapshots import build_snapshot

logger = logging.getLogger(__name__)


class AnalysisService:
    def __init__(self, db: Session, config: Settings):
        self.db = db
        self.config = config

    def get_user_settings(self) -> UserSettings:
        row = self.db.get(AppSettings, 1)
        return UserSettings.model_validate(row.payload) if row else UserSettings()

    def save_user_settings(self, settings: UserSettings) -> UserSettings:
        row = self.db.get(AppSettings, 1)
        if row:
            row.payload = settings.model_dump()
        else:
            self.db.add(AppSettings(id=1, payload=settings.model_dump()))
        self.db.commit()
        return settings

    async def refresh(
        self, progress: Callable[[int, str, str | None], None] | None = None
    ) -> AnalysisRun:
        def report(percent: int, message: str, provider: str | None = None) -> None:
            if progress:
                progress(percent, message, provider)

        report(5, "Preparazione dell'analisi")
        settings = self.get_user_settings()
        provider_results = []
        complete_universe: dict[str, Any] = {"instruments": []}

        real_provider_results = []
        if not self.config.demo_mode:
            providers = [
                ECBMacroProvider(self.config),
                EurostatMacroProvider(self.config),
                WorldBankMacroProvider(self.config),
                WorldBankCommodityProvider(self.config),
                IBKRWeeklyGoldProvider(self.config),
                FredMacroProvider(self.config),
                IBKRUniverseProvider(self.config, settings.min_market_cap_m),
                OfficialNewsProvider(self.config),
                GeopoliticalRiskProvider(self.config),
            ]
            completed = 0

            async def fetch_provider(provider):
                nonlocal completed
                report(10, f"Scansione provider {provider.name}", provider.name)
                provider_result = await provider.fetch()
                completed += 1
                report(
                    10 + round(45 * completed / len(providers)),
                    f"Provider {provider.name} completato",
                    provider.name,
                )
                return provider_result

            fetched = await asyncio.gather(*(fetch_provider(provider) for provider in providers))
            for provider, provider_result in zip(providers, fetched, strict=True):
                cache_key = f"{provider.name}:live-data"
                if provider.name == "ibkr-tws-universe":
                    provider_result.data = self._stabilize_universe_coverage(
                        provider_result.data, provider_result.missing
                    )
                    provider_result.data = self._annotate_universe_consensus_revisions(
                        provider_result.data
                    )
                if provider_result.data and any(
                    provider_result.data.get(key)
                    for key in ("indicators", "companies", "events", "series", "instruments")
                ) and provider_result.data.get("cache_status") != "stale-fallback":
                    self._save_cache(cache_key, provider_result.provider, provider_result.data)
                elif provider_result.errors:
                    cached = self._load_cache(cache_key)
                    if cached:
                        cached["cache_status"] = "stale-fallback"
                        provider_result.data = cached
                        provider_result.errors.append(
                            f"{provider_result.provider}: usata cache precedente, marcata come non fresca"
                        )
                real_provider_results.append(provider_result)
            provider_results.extend(real_provider_results)

        if self.config.demo_mode:
            report(20, "Caricamento fixture dimostrativa", "fixture")
            demo = await DemoProvider(ROOT_DIR / "data" / "demo_fixture.json").fetch()
            provider_results.insert(0, demo)
            if not demo.data:
                result = self._empty_result(settings, demo.errors)
            else:
                result = ScoringEngine(settings).score(demo.data)
            result["mode"] = "demo"
            complete_universe = {
                "instruments": demo.data.get("stocks", []),
                "acquired_at": demo.data.get("as_of"),
                "demo": True,
            }
            report(65, "Scoring deterministico completato", "fixture")
        else:
            report(58, "Calcolo del ranking preliminare")
            by_name = {item.provider: item.data for item in real_provider_results}
            result = build_real_result(
                settings,
                macro_data=[
                    by_name.get("ecb", {}),
                    by_name.get("eurostat", {}),
                    by_name.get("world_bank", {}),
                    by_name.get("world_bank_commodities", {}),
                    by_name.get("ibkr-weekly-gold", {}),
                    by_name.get("fred", {}),
                ],
                fundamentals_data={},
                news_data=[by_name.get("official_news", {})],
                universe_data=by_name.get("ibkr-tws-universe", {}),
                geopolitics_data=by_name.get("geopolitical_official", {}),
            )
            top_sector_names = {item["name"] for item in result.get("sectors", [])}
            shortlist_symbols = [item["ticker"] for item in result.get("stocks", [])]
            top_sector_us_symbols = [
                row["symbol"]
                for row in by_name.get("ibkr-tws-universe", {}).get("instruments", [])
                if row.get("region") == "US" and row.get("sector") in top_sector_names
            ]
            sec_symbols = list(dict.fromkeys(shortlist_symbols + top_sector_us_symbols))
            sec_provider = SECEdgarProvider(self.config, sec_symbols)
            etf_provider = IBKRSectorETFProvider(self.config, result.get("sectors", []))
            report(65, "Acquisizione SEC EDGAR e ETF IBKR", "sec-edgar/ibkr-etf")
            sec_result, etf_result = await asyncio.gather(sec_provider.fetch(), etf_provider.fetch())
            for provider, provider_result, cache_key in (
                (sec_provider, sec_result, "sec_edgar:live-data"),
                (etf_provider, etf_result, "ibkr-sector-etfs:live-data"),
            ):
                if provider_result.data:
                    self._save_cache(cache_key, provider_result.provider, provider_result.data)
                elif provider_result.errors:
                    cached = self._load_cache(cache_key)
                    if cached:
                        cached["cache_status"] = "stale-fallback"
                        provider_result.data = cached
                        provider_result.errors.append(
                            f"{provider_result.provider}: usata cache precedente, marcata come non fresca"
                        )
                provider_results.append(provider_result)
                real_provider_results.append(provider_result)
            llm_result = None
            if self.config.llm_provider == "ollama":
                report(78, "Sintesi locale dei documenti con Ollama", "ollama")
                llm_provider = OllamaProvider(
                    self.config,
                    sec_companies=sec_result.data.get("companies", []),
                    ecb_events=by_name.get("official_news", {}).get("events", []),
                )
                llm_result = await llm_provider.fetch()
                provider_results.append(llm_result)
                real_provider_results.append(llm_result)
            result = build_real_result(
                settings,
                macro_data=[
                    by_name.get("ecb", {}),
                    by_name.get("eurostat", {}),
                    by_name.get("world_bank", {}),
                    by_name.get("world_bank_commodities", {}),
                    by_name.get("ibkr-weekly-gold", {}),
                    by_name.get("fred", {}),
                ],
                fundamentals_data=sec_result.data,
                etf_data=etf_result.data,
                news_data=[by_name.get("official_news", {}), sec_result.data],
                universe_data=by_name.get("ibkr-tws-universe", {}),
                geopolitics_data=by_name.get("geopolitical_official", {}),
            )
            if llm_result and llm_result.data:
                sec_summaries = {
                    str(item.get("symbol", "")).upper(): item
                    for item in llm_result.data.get("sec", [])
                }
                ecb_summaries = {
                    str(item.get("url", "")): item for item in llm_result.data.get("ecb", [])
                }
                sec_sources = {
                    str(item.get("symbol", "")).upper(): item.get("source_url")
                    for item in sec_result.data.get("companies", [])
                }
                for stock in result.get("stocks", []):
                    if summary := sec_summaries.get(str(stock.get("ticker", "")).upper()):
                        stock["local_llm_risk_summary"] = {
                            **summary,
                            "source_url": sec_sources.get(str(stock.get("ticker", "")).upper()),
                        }
                for event in result.get("news", []):
                    if summary := ecb_summaries.get(str(event.get("url", ""))):
                        event["local_llm_summary"] = summary
                result["local_llm"] = {
                    "provider": "ollama",
                    "model": llm_result.data["model"],
                    "endpoint": llm_result.data["endpoint"],
                    "score_dependency": False,
                }
            complete_universe = result.get("universe", {"instruments": []})
            report(82, "Scoring deterministico finale completato")

        errors = [error for result in provider_results for error in result.errors]
        missing = [item for result in provider_results for item in result.missing]
        status = "completed" if not errors else "partial"

        result["provider_catalog"] = [item.__dict__ for item in provider_catalog(self.config)]
        result["provider_errors"] = errors
        result["missing_data"] = sorted(set(missing + result.get("quality", {}).get("missing", [])))
        result["generated_at"] = datetime.now(timezone.utc).isoformat()
        result["portfolio_hypothesis"] = build_portfolio_hypothesis(result, settings)
        report(90, "Persistenza dello snapshot di analisi")

        run = AnalysisRun(
            mode=result["mode"],
            algorithm_version=ALGORITHM_VERSION,
            status=status,
            parameters=settings.model_dump(),
            providers=[{"name": item.provider, "demo": item.demo} for item in provider_results],
            missing_data=result["missing_data"],
            errors=errors,
            result=result,
        )
        self.db.add(run)
        self.db.flush()
        self.db.add(build_snapshot(run, result, complete_universe))
        self.db.commit()
        self.db.refresh(run)
        report(100, "Aggiornamento completato")
        logger.info("Analisi %s completata in modalità %s (%s)", run.id, run.mode, run.status)
        return run

    def _save_cache(self, cache_key: str, provider: str, payload: dict) -> None:
        now = datetime.now(timezone.utc)
        row = self.db.get(ProviderCache, cache_key)
        if row:
            row.provider = provider
            row.payload = payload
            row.fetched_at = now
            row.expires_at = now + timedelta(seconds=self.config.cache_ttl_seconds)
            row.error = None
        else:
            self.db.add(
                ProviderCache(
                    cache_key=cache_key,
                    provider=provider,
                    payload=payload,
                    fetched_at=now,
                    expires_at=now + timedelta(seconds=self.config.cache_ttl_seconds),
                )
            )
        self.db.commit()

    def _load_cache(self, cache_key: str) -> dict | None:
        row = self.db.get(ProviderCache, cache_key)
        return dict(row.payload) if row and row.payload else None

    def _stabilize_universe_coverage(self, fresh: dict, missing: list[str]) -> dict:
        """Evita che una risposta IBKR parziale sovrascriva un campione recente più completo."""
        selected_count = int(fresh.get("selected_count") or 0)
        fresh_count = len(fresh.get("instruments", []))
        selected_region_counts = {
            str(region): int(count)
            for region, count in fresh.get("selected_region_counts", {}).items()
            if int(count) > 0
        }
        if selected_region_counts:
            statement = select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(20)
            runs = list(self.db.scalars(statement))
            historical: dict[str, tuple[list[dict[str, Any]], int]] = {}
            for run in runs:
                rows_by_region: dict[str, list[dict[str, Any]]] = {}
                for row in ((run.result or {}).get("universe", {}).get("instruments", [])):
                    rows_by_region.setdefault(str(row.get("region") or ""), []).append(row)
                for region, rows in rows_by_region.items():
                    if region and len(rows) > len(historical.get(region, ([], 0))[0]):
                        historical[region] = (rows, run.id)

            fresh_by_region: dict[str, list[dict[str, Any]]] = {}
            for row in fresh.get("instruments", []):
                fresh_by_region.setdefault(str(row.get("region") or ""), []).append(row)
            merged: list[dict[str, Any]] = []
            region_freshness: dict[str, dict[str, Any]] = {}
            fallback_messages: list[str] = []
            for region, target in selected_region_counts.items():
                current = fresh_by_region.get(region, [])
                if len(current) / max(1, target) >= 0.5:
                    merged.extend(current)
                    region_freshness[region] = {"status": "fresh", "count": len(current), "target": target}
                    continue
                historical_rows, run_id = historical.get(region, ([], 0))
                if len(historical_rows) > len(current) and len(historical_rows) / max(1, target) >= 0.5:
                    reused = historical_rows[:target]
                    merged.extend(reused)
                    region_freshness[region] = {
                        "status": "stale-fallback",
                        "count": len(reused),
                        "target": target,
                        "run_id": run_id,
                    }
                    fallback_messages.append(
                        f"{region}: risposta corrente {len(current)}/{target}; riusati {len(reused)} strumenti reali dal run #{run_id}"
                    )
                else:
                    merged.extend(current)
                    region_freshness[region] = {
                        "status": "fresh-partial",
                        "count": len(current),
                        "target": target,
                    }
                    fallback_messages.append(f"{region}: copertura ratios parziale {len(current)}/{target}")

            if fallback_messages:
                result = dict(fresh)
                result["instruments"] = merged
                result["region_counts"] = {
                    region: sum(1 for row in merged if row.get("region") == region)
                    for region in selected_region_counts
                }
                result["cache_status"] = (
                    "mixed-fresh-stale-fallback"
                    if any(item["status"] == "stale-fallback" for item in region_freshness.values())
                    else "fresh-partial"
                )
                result["region_freshness"] = region_freshness
                result["fresh_attempt"] = {
                    "instrument_count": fresh_count,
                    "selected_count": selected_count,
                    "region_counts": fresh.get("region_counts", {}),
                    "selected_region_counts": selected_region_counts,
                    "acquired_at": fresh.get("acquired_at"),
                }
                result["fallback_reason"] = "; ".join(fallback_messages)
                missing.extend(fallback_messages)
                return result
            return fresh

        if not selected_count or fresh_count / selected_count >= 0.5:
            return fresh

        statement = select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(20)
        best_run: AnalysisRun | None = None
        best_universe: dict | None = None
        best_count = fresh_count
        for run in self.db.scalars(statement):
            universe = (run.result or {}).get("universe", {})
            count = len(universe.get("instruments", []))
            if count > best_count:
                best_run, best_universe, best_count = run, universe, count
        if not best_universe or best_count / max(1, int(best_universe.get("selected_count") or best_count)) < 0.5:
            missing.append(
                f"copertura ratios IBKR parziale: {fresh_count}/{selected_count} strumenti selezionati"
            )
            return fresh

        fallback = dict(best_universe)
        fallback["cache_status"] = "stale-fallback"
        fallback["fallback_reason"] = (
            f"risposta corrente parziale ({fresh_count}/{selected_count}); "
            f"riusato il campione reale più completo del run #{best_run.id} ({best_count} strumenti)"
        )
        fallback["fresh_attempt"] = {
            "instrument_count": fresh_count,
            "selected_count": selected_count,
            "acquired_at": fresh.get("acquired_at"),
        }
        missing.append(fallback["fallback_reason"])
        return fallback

    def _annotate_universe_consensus_revisions(self, universe: dict) -> dict:
        """Confronta AFEEPSNTM corrente con l'ultima fotografia reale disponibile per titolo."""
        instruments = universe.get("instruments", [])
        if not instruments:
            return universe

        def instrument_key(row: dict[str, Any]) -> str:
            conid = row.get("conid")
            return f"conid:{conid}" if conid else f"{row.get('region')}:{row.get('symbol')}"

        statement = select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(20)
        previous: dict[str, dict[str, Any]] = {}
        for run in self.db.scalars(statement):
            old_universe = (run.result or {}).get("universe", {})
            old_as_of = old_universe.get("acquired_at") or (run.result or {}).get("as_of")
            for row in old_universe.get("instruments", []):
                key = instrument_key(row)
                value = row.get("fundamentals", {}).get("AFEEPSNTM")
                if key not in previous and isinstance(value, (int, float)):
                    previous[key] = {
                        "value": float(value),
                        "run_id": run.id,
                        "as_of": old_as_of,
                    }

        annotated = []
        comparable_count = 0
        analyst_ranked_count = 0
        for original in instruments:
            row = dict(original)
            if any(str(hit.get("component", "")).startswith("analyst_") for hit in row.get("scan_hits", [])):
                analyst_ranked_count += 1
            current = row.get("fundamentals", {}).get("AFEEPSNTM")
            old = previous.get(instrument_key(row))
            if isinstance(current, (int, float)) and old and old["value"] != 0:
                delta_pct = round((float(current) - old["value"]) / abs(old["value"]) * 100, 2)
                direction = "in aumento" if delta_pct > 0.25 else "in diminuzione" if delta_pct < -0.25 else "stabile"
                row["consensus_revision"] = {
                    "field": "AFEEPSNTM",
                    "current": float(current),
                    "previous": old["value"],
                    "delta_pct": delta_pct,
                    "direction": direction,
                    "previous_run_id": old["run_id"],
                    "previous_as_of": old["as_of"],
                }
                comparable_count += 1
            annotated.append(row)

        result = dict(universe)
        result["instruments"] = annotated
        result["consensus_revision_comparable_count"] = comparable_count
        result["consensus_ranked_count"] = analyst_ranked_count
        return result

    def latest(self) -> AnalysisRun | None:
        return self.db.scalar(select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(1))

    async def latest_or_create(self) -> AnalysisRun:
        return self.latest() or await self.refresh()

    def history(self, limit: int = 20) -> list[AnalysisRun]:
        statement = select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(limit)
        return list(self.db.scalars(statement))

    @staticmethod
    def _empty_result(settings: UserSettings, errors: list[str]) -> dict[str, Any]:
        return {
            "algorithm_version": ALGORITHM_VERSION,
            "demo": True,
            "mode": "demo",
            "data_label": "EVIDENZA INSUFFICIENTE — FIXTURE NON DISPONIBILE",
            "macro": {"regime": "scenario incerto o misto", "confidence": 0, "indicators": []},
            "sectors": [],
            "favored_sectors": [],
            "penalized_sectors": [],
            "stocks": [],
            "news": [],
            "sources": [],
            "quality": {"completeness": 0, "missing": ["tutti i dati"]},
            "settings": settings.model_dump(),
            "provider_errors": errors,
        }
