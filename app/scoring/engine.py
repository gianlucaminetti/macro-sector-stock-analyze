from copy import deepcopy
from datetime import datetime, timezone
from math import exp, log
from typing import Any

from app.schemas import UserSettings

ALGORITHM_VERSION = "1.9.0-rules"

INFLATION_SENSITIVITY = {
    "technology": -0.5,
    "industrials": -0.4,
    "healthcare": -0.1,
    "financials": 0.25,
    "energy": 0.2,
    "consumer": -0.8,
    "utilities": -0.4,
}
ENERGY_RISK_SENSITIVITY = {
    "technology": -0.1,
    "industrials": -0.6,
    "healthcare": -0.05,
    "financials": -0.2,
    "energy": 0.3,
    "consumer": -0.5,
    "utilities": -0.35,
}


def _weighted_score(components: dict[str, float], weights: dict[str, float]) -> tuple[float, list[dict]]:
    explanation = []
    total = 0.0
    for key, weight in weights.items():
        value = max(0.0, min(100.0, float(components.get(key, 0))))
        contribution = value * weight
        total += contribution
        explanation.append(
            {"component": key, "value": round(value, 2), "weight": weight, "contribution": round(contribution, 2)}
        )
    return round(total, 2), explanation


class ScoringEngine:
    def __init__(self, settings: UserSettings):
        self.settings = settings

    def deduplicate_news(self, news: list[dict[str, Any]]) -> list[dict[str, Any]]:
        groups: dict[str, dict[str, Any]] = {}
        for item in news:
            event_key = item.get("event_id") or item.get("url") or item["title"].casefold()
            if event_key not in groups:
                groups[event_key] = deepcopy(item)
                groups[event_key]["related_urls"] = []
            elif item.get("url") != groups[event_key].get("url"):
                groups[event_key]["related_urls"].append(item.get("url"))
        return list(groups.values())

    def apply_news_decay(self, news: list[dict[str, Any]], as_of: datetime) -> list[dict[str, Any]]:
        half_life = self.settings.news_half_life_days
        for item in news:
            event_at = datetime.fromisoformat(item["event_at"].replace("Z", "+00:00"))
            age_days = max(0.0, (as_of - event_at).total_seconds() / 86400)
            decay = exp(-log(2) * age_days / half_life)
            item["age_days"] = round(age_days, 1)
            item["decay_factor"] = round(decay, 4)
            item["decayed_relevance"] = round(float(item["relevance"]) * decay, 4)
        return news

    def score(self, payload: dict[str, Any]) -> dict[str, Any]:
        as_of = datetime.fromisoformat(payload["as_of"].replace("Z", "+00:00"))
        news = self.apply_news_decay(self.deduplicate_news(payload.get("news", [])), as_of)
        sectors = []
        for raw in payload.get("sectors", []):
            sector = deepcopy(raw)
            total, explanation = _weighted_score(sector["components"], self.settings.sector_weights)
            completeness = len(sector.get("sources", [])) / max(1, sector.get("expected_source_count", 3))
            confidence = min(float(sector.get("base_confidence", 0.5)), completeness)
            sector.update(
                score=total,
                score_explanation=explanation,
                confidence=round(confidence, 2),
                evidence_status="evidenza sufficiente" if confidence >= 0.6 else "evidenza insufficiente",
            )
            sectors.append(sector)
        sectors.sort(key=lambda item: item["score"], reverse=True)

        sector_scores = {item["id"]: item["score"] for item in sectors}
        stocks = []
        for raw in payload.get("stocks", []):
            stock = deepcopy(raw)
            if stock["market_cap_m"] < self.settings.min_market_cap_m:
                continue
            if stock["daily_liquidity_m"] < self.settings.min_daily_liquidity_m:
                continue
            components = dict(stock["components"])
            components["sector_fit"] = sector_scores.get(stock["sector_id"], 0)
            gross, explanation = _weighted_score(components, self.settings.stock_weights)
            penalty_items = stock.get("penalties", [])
            penalty = min(40.0, sum(float(item["points"]) for item in penalty_items))
            missing = stock.get("missing_data", [])
            if missing and not any(item.get("reason") == "dati incompleti" for item in penalty_items):
                penalty += min(15.0, len(missing) * 3.0)
            score = max(0.0, gross - penalty)
            source_ratio = len(stock.get("sources", [])) / max(1, stock.get("expected_source_count", 3))
            confidence = min(float(stock.get("base_confidence", 0.5)), source_ratio)
            stock.update(
                components=components,
                gross_score=gross,
                penalty=round(penalty, 2),
                score=round(score, 2),
                score_explanation=explanation,
                confidence=round(confidence, 2),
                evidence_status="evidenza sufficiente" if confidence >= 0.6 else "evidenza insufficiente",
            )
            stocks.append(stock)
        stocks.sort(key=lambda item: item["score"], reverse=True)

        top_sector_ids = {item["id"] for item in sectors[: self.settings.max_sectors]}
        shortlist, count_by_sector = [], {}
        for stock in stocks:
            if stock["sector_id"] not in top_sector_ids:
                continue
            count = count_by_sector.get(stock["sector_id"], 0)
            if count < self.settings.max_stocks_per_sector:
                shortlist.append(stock)
                count_by_sector[stock["sector_id"]] = count + 1

        result = {
            "algorithm_version": ALGORITHM_VERSION,
            "as_of": payload["as_of"],
            "demo": True,
            "data_label": "DATI DIMOSTRATIVI — NON REALI",
            "macro": payload.get("macro", {}),
            "geopolitical_risks": payload.get("geopolitical_risks", []),
            "sectors": sectors[: self.settings.max_sectors],
            "favored_sectors": sectors[: min(5, len(sectors))],
            "penalized_sectors": list(reversed(sectors[-min(5, len(sectors)) :])),
            "stocks": shortlist,
            "news": sorted(news, key=lambda item: item["decayed_relevance"], reverse=True),
            "sources": payload.get("sources", []),
            "quality": payload.get("quality", {}),
            "settings": self.settings.model_dump(),
            "disclaimer": "Strumento di ricerca. Non costituisce consulenza finanziaria né una promessa di rendimento.",
        }
        return result

    def simulate(self, current: dict[str, Any], shocks: dict[str, float | None]) -> dict[str, Any]:
        """Ricalcola ranking e score in memoria con sensibilità dichiarate e riproducibili."""
        simulated = deepcopy(current)
        inflation_delta = float(shocks.get("inflation_delta_pp") or 0)
        energy_target = shocks.get("energy_geopolitical_risk")
        current_energy_risk = max(
            (
                float(risk.get("score", {"alto": 85, "medio": 60, "basso": 30}.get(risk.get("level"), 0)))
                for risk in current.get("geopolitical_risks", [])
                if "Energia" in risk.get("affected", [])
            ),
            default=50.0,
        )
        energy_delta = float(energy_target) - current_energy_risk if energy_target is not None else 0.0

        sectors = []
        for raw in simulated.get("sectors", []):
            sector = deepcopy(raw)
            sector_id = sector.get("id", "")
            components = dict(sector.get("components", {}))
            components["macro_fit"] = max(
                0.0,
                min(100.0, float(components.get("macro_fit", 0)) + inflation_delta * 8 * INFLATION_SENSITIVITY.get(sector_id, 0)),
            )
            components["geopolitics_commodities"] = max(
                0.0,
                min(
                    100.0,
                    float(components.get("geopolitics_commodities", 0))
                    + energy_delta * 0.35 * ENERGY_RISK_SENSITIVITY.get(sector_id, 0),
                ),
            )
            score, explanation = _weighted_score(components, self.settings.sector_weights)
            sector.update(components=components, score=score, score_explanation=explanation)
            sectors.append(sector)
        sectors.sort(key=lambda row: row["score"], reverse=True)

        sector_scores = {row["id"]: row["score"] for row in sectors}
        stocks = []
        for raw in simulated.get("stocks", []):
            stock = deepcopy(raw)
            components = dict(stock.get("components", {}))
            components["sector_fit"] = sector_scores.get(stock.get("sector_id"), 0)
            gross, explanation = _weighted_score(components, self.settings.stock_weights)
            score = max(0.0, gross - float(stock.get("penalty", 0)))
            stock.update(
                components=components,
                gross_score=gross,
                score=round(score, 2),
                score_explanation=explanation,
            )
            stocks.append(stock)
        stocks.sort(key=lambda row: row["score"], reverse=True)

        current_by_id = {row["id"]: (rank, row) for rank, row in enumerate(current.get("sectors", []), 1)}
        simulated_by_id = {row["id"]: (rank, row) for rank, row in enumerate(sectors, 1)}
        comparison = []
        for sector_id, (current_rank, current_row) in current_by_id.items():
            simulated_rank, simulated_row = simulated_by_id[sector_id]
            comparison.append(
                {
                    "id": sector_id,
                    "name": current_row["name"],
                    "current_rank": current_rank,
                    "current_score": current_row["score"],
                    "simulated_rank": simulated_rank,
                    "simulated_score": simulated_row["score"],
                    "score_delta": round(simulated_row["score"] - current_row["score"], 2),
                    "rank_delta": current_rank - simulated_rank,
                }
            )
        comparison.sort(key=lambda row: row["simulated_rank"])
        return {
            "algorithm_version": ALGORITHM_VERSION,
            "persisted": False,
            "shocks": {
                "inflation_delta_pp": inflation_delta,
                "energy_geopolitical_risk": energy_target,
                "current_energy_geopolitical_risk": current_energy_risk,
            },
            "comparison": comparison,
            "simulated_sectors": sectors,
            "simulated_stocks": stocks,
            "audit": {
                "method": "ricalcolo deterministico in memoria",
                "inflation_rule": "macro_fit += shock_pp × 8 × sensibilità_settore",
                "energy_rule": "geopolitics_commodities += delta_rischio × 0.35 × sensibilità_settore",
                "inflation_sensitivity": INFLATION_SENSITIVITY,
                "energy_risk_sensitivity": ENERGY_RISK_SENSITIVITY,
                "disclaimer": "Scenario ipotetico, non previsione né promessa di rendimento.",
            },
        }
