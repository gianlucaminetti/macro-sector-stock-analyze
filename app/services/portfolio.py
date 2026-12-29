from __future__ import annotations

from collections import defaultdict
from math import ceil, floor
from typing import Any

from app.schemas import UserSettings

PORTFOLIO_RULE_VERSION = "1.1.0-compact-deterministic-allocation"
INSTRUMENT_KEEP_RATIO = 0.5

RISK_BUDGETS = {
    "basso": {"reserve": 27.0, "gold": 8.0, "etf": 45.0, "stocks": 20.0, "stock_cap": 6.0, "etf_cap": 15.0, "sector_cap": 25.0},
    "medio": {"reserve": 16.0, "gold": 7.0, "etf": 42.0, "stocks": 35.0, "stock_cap": 8.0, "etf_cap": 16.0, "sector_cap": 30.0},
    "alto": {"reserve": 8.0, "gold": 5.0, "etf": 32.0, "stocks": 55.0, "stock_cap": 10.0, "etf_cap": 18.0, "sector_cap": 35.0},
}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def _risk_score(risk: dict[str, Any]) -> float:
    value = risk.get("score")
    if isinstance(value, (int, float)):
        return _clamp(value)
    return {"alto": 85.0, "medio": 60.0, "basso": 30.0}.get(str(risk.get("level", "")).casefold(), 50.0)


def _allocate_capped(items: list[dict[str, Any]], total: float, cap: float) -> tuple[list[dict[str, Any]], float]:
    if not items or total <= 0:
        return [], max(0.0, total)
    weights = [0.0] * len(items)
    remaining = total
    active = set(range(len(items)))
    while remaining > 1e-8 and active:
        score_sum = sum(max(0.01, float(items[index]["desirability"])) for index in active)
        distributed = 0.0
        saturated: set[int] = set()
        for index in active:
            room = cap - weights[index]
            proposed = remaining * max(0.01, float(items[index]["desirability"])) / score_sum
            addition = min(room, proposed)
            weights[index] += addition
            distributed += addition
            if room - addition <= 1e-8:
                saturated.add(index)
        remaining -= distributed
        active -= saturated
        if distributed <= 1e-8:
            break
    allocations = [{**item, "weight_pct": weight} for item, weight in zip(items, weights) if weight > 1e-8]
    return allocations, max(0.0, remaining)


def _compact_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mantiene il 50% dei candidati, privilegiando qualità e diversificazione settoriale."""
    if len(items) <= 1:
        return items
    target = max(1, ceil(len(items) * INSTRUMENT_KEEP_RATIO))
    ranked = sorted(
        items,
        key=lambda item: (-float(item.get("desirability", 0)), str(item.get("symbol") or "")),
    )
    selected: list[dict[str, Any]] = []
    selected_symbols: set[str] = set()
    represented_sectors: set[str] = set()
    for item in ranked:
        sector_id = str(item.get("sector_id"))
        if sector_id in represented_sectors:
            continue
        selected.append(item)
        selected_symbols.add(str(item.get("symbol")))
        represented_sectors.add(sector_id)
        if len(selected) == target:
            return selected
    for item in ranked:
        if str(item.get("symbol")) in selected_symbols:
            continue
        selected.append(item)
        if len(selected) == target:
            break
    return selected


def _sector_risk_overlay(sector: dict[str, Any], risks: list[dict[str, Any]]) -> tuple[float, list[str]]:
    sector_name = str(sector.get("name", ""))
    penalties: list[float] = []
    notes: list[str] = []
    for risk in risks:
        affected = risk.get("affected", [])
        effects = risk.get("sector_effects", {})
        if sector_name not in affected and sector_name not in effects:
            continue
        score = _risk_score(risk)
        effect = effects.get(sector_name)
        adverse = max(0.0, 50.0 - float(effect)) / 50.0 if isinstance(effect, (int, float)) else 0.35
        penalties.append(score / 100 * adverse)
        notes.append(f"{risk.get('area', 'rischio geopolitico')}: {score:.0f}/100")
    return min(0.35, max(penalties, default=0.0) * 0.45), notes


def build_portfolio_hypothesis(result: dict[str, Any], settings: UserSettings) -> dict[str, Any]:
    """Costruisce un'ipotesi allocativa auditabile senza stime di rendimento né ordini."""
    profile = settings.risk_profile
    budget = dict(RISK_BUDGETS[profile])
    quality = _clamp(float(result.get("quality", {}).get("completeness", 0.0)) * 100) / 100
    macro_confidence = _clamp(float(result.get("macro", {}).get("confidence", 0.0)) * 100) / 100
    data_buffer = min(18.0, (1 - quality) * 14 + max(0.0, 0.6 - macro_confidence) * 10)
    if result.get("demo"):
        data_buffer = max(data_buffer, 12.0)
    risk_assets = budget["etf"] + budget["stocks"]
    if data_buffer and risk_assets:
        budget["etf"] -= data_buffer * budget["etf"] / risk_assets
        budget["stocks"] -= data_buffer * budget["stocks"] / risk_assets
        budget["reserve"] += data_buffer

    risks = result.get("geopolitical_risks", [])
    max_geo_risk = max((_risk_score(risk) for risk in risks), default=0.0)
    gold = result.get("macro", {}).get("gold_analysis", {})
    gold_available = gold.get("status") == "disponibile"
    if gold_available and max_geo_risk >= 75:
        hedge_increment = min(3.0, (max_geo_risk - 75) / 10)
        transfer = min(hedge_increment, budget["stocks"])
        budget["stocks"] -= transfer
        budget["gold"] += transfer
    elif not gold_available:
        budget["reserve"] += budget["gold"]
        budget["gold"] = 0.0

    sectors = result.get("sectors", [])
    sector_by_id = {str(item.get("id")): item for item in sectors}
    sector_by_name = {str(item.get("name")): item for item in sectors}
    sector_desirability: dict[str, float] = {}
    sector_risk_notes: dict[str, list[str]] = {}
    for sector in sectors:
        overlay, notes = _sector_risk_overlay(sector, risks)
        confidence = _clamp(float(sector.get("confidence", 0.5)) * 100) / 100
        desirability = max(1.0, float(sector.get("score", 0))) * confidence * (1 - overlay)
        sector_desirability[str(sector.get("id"))] = desirability
        sector_risk_notes[str(sector.get("id"))] = notes

    etf_candidates = []
    for etf in result.get("etfs", []):
        sector = sector_by_name.get(str(etf.get("sector")))
        if not sector:
            continue
        sector_id = str(sector.get("id"))
        efficiency = _clamp(float(etf.get("efficiency_score", 50)))
        etf_candidates.append(
            {
                "kind": "sector_etf",
                "symbol": etf.get("symbol"),
                "name": etf.get("name"),
                "sector": etf.get("sector"),
                "sector_id": sector_id,
                "region": etf.get("exposure"),
                "score": etf.get("opportunity_score"),
                "confidence": sector.get("confidence"),
                "price": etf.get("price"),
                "currency": etf.get("currency"),
                "price_date": etf.get("price_date"),
                "exchange": etf.get("exchange"),
                "desirability": sector_desirability.get(sector_id, 1.0) * (0.75 + efficiency / 400),
                "rationale": f"Proxy UCITS del settore #{etf.get('sector_rank', 'n.d.')} con TER {etf.get('ter_pct', 'n.d.')}%.",
                "risks": sector_risk_notes.get(sector_id, []),
                "source_url": etf.get("source_url"),
            }
        )
    eligible_etf_count = len(etf_candidates)
    etf_candidates = _compact_candidates(etf_candidates)
    etf_allocations, unused_etf = _allocate_capped(etf_candidates, budget["etf"], budget["etf_cap"])

    stock_candidates = []
    for stock in result.get("stocks", []):
        sector_id = str(stock.get("sector_id"))
        if sector_id not in sector_by_id:
            continue
        confidence = _clamp(float(stock.get("confidence", 0.5)) * 100) / 100
        penalty_factor = 1 - min(0.4, float(stock.get("penalty", 0)) / 100)
        stock_candidates.append(
            {
                "kind": "stock",
                "symbol": stock.get("ticker"),
                "name": stock.get("company"),
                "sector": stock.get("sector") or sector_by_id[sector_id].get("name"),
                "sector_id": sector_id,
                "region": stock.get("region_label") or stock.get("region"),
                "score": stock.get("score"),
                "confidence": stock.get("confidence"),
                "price": stock.get("price"),
                "currency": stock.get("currency"),
                "price_date": stock.get("price_date"),
                "exchange": stock.get("exchange"),
                "desirability": max(1.0, float(stock.get("score", 0))) * confidence * penalty_factor * max(0.5, sector_desirability.get(sector_id, 1.0) / 60),
                "rationale": stock.get("selection_reason") or stock.get("thesis") or "Titolo selezionato dal ranking deterministico.",
                "risks": list(stock.get("risks", []))[:3] + sector_risk_notes.get(sector_id, [])[:2],
                "source_url": stock.get("source_url"),
            }
        )
    eligible_stock_count = len(stock_candidates)
    stock_candidates = _compact_candidates(stock_candidates)
    stock_allocations, unused_stocks = _allocate_capped(stock_candidates, budget["stocks"], budget["stock_cap"])

    allocations = etf_allocations + stock_allocations
    by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in allocations:
        by_sector[str(item.get("sector_id"))].append(item)
    trimmed = 0.0
    for members in by_sector.values():
        total = sum(float(item["weight_pct"]) for item in members)
        if total <= budget["sector_cap"]:
            continue
        factor = budget["sector_cap"] / total
        for item in members:
            original = float(item["weight_pct"])
            item["weight_pct"] = original * factor
            trimmed += original - item["weight_pct"]

    if budget["gold"] > 0:
        allocations.append(
            {
                "kind": "gold",
                "symbol": None,
                "name": "Oro — esposizione da selezionare",
                "sector": "Copertura reale",
                "sector_id": "gold",
                "region": "Globale",
                "score": None,
                "confidence": gold.get("confidence"),
                "desirability": 0,
                "weight_pct": budget["gold"],
                "rationale": f"Diversificatore condizionale: trend osservato {gold.get('trend', 'non determinabile')}; rischio geopolitico massimo {max_geo_risk:.0f}/100.",
                "risks": ["nessun rendimento atteso stimato", "strumento, costi e replica da verificare prima di qualsiasi decisione"],
                "source_url": gold.get("source_url"),
            }
        )

    reserve_weight = budget["reserve"] + unused_etf + unused_stocks + trimmed
    allocations.append(
        {
            "kind": "reserve",
            "symbol": None,
            "name": "Riserva liquida in valuta di riferimento",
            "sector": "Riserva",
            "sector_id": "reserve",
            "region": settings.reference_currency,
            "score": None,
            "confidence": 1.0,
            "desirability": 0,
            "weight_pct": reserve_weight,
            "rationale": "Margine prudenziale per dati mancanti, volatilità e futuri ribilanciamenti; non è una previsione sui tassi.",
            "risks": ["rendimento reale non stimato", "rischio inflazione"],
            "source_url": None,
        }
    )

    for item in allocations:
        item["weight_pct"] = round(float(item["weight_pct"]), 2)
        item.pop("desirability", None)
    rounding_error = round(100.0 - sum(float(item["weight_pct"]) for item in allocations), 2)
    reserve = next(item for item in allocations if item["kind"] == "reserve")
    reserve["weight_pct"] = round(float(reserve["weight_pct"]) + rounding_error, 2)
    allocations.sort(key=lambda item: (item["kind"] == "reserve", -float(item["weight_pct"])))

    asset_mix: dict[str, float] = defaultdict(float)
    sector_mix: dict[str, float] = defaultdict(float)
    for item in allocations:
        asset_mix[item["kind"]] += float(item["weight_pct"])
        sector_mix[str(item["sector"])] += float(item["weight_pct"])
    news_count = len(result.get("news", []))
    relevant_news = sum(1 for item in result.get("news", []) if float(item.get("decayed_relevance", 0)) >= 0.5)

    return {
        "version": PORTFOLIO_RULE_VERSION,
        "as_of": result.get("as_of"),
        "mode": result.get("mode"),
        "profile": profile,
        "reference_currency": settings.reference_currency,
        "status": "ipotesi didattica" if result.get("demo") else "ipotesi di ricerca",
        "allocations": allocations,
        "asset_mix": {key: round(value, 2) for key, value in asset_mix.items()},
        "sector_mix": {key: round(value, 2) for key, value in sorted(sector_mix.items(), key=lambda row: row[1], reverse=True)},
        "inputs": {
            "macro_regime": result.get("macro", {}).get("regime"),
            "macro_confidence": macro_confidence,
            "data_completeness": quality,
            "max_geopolitical_risk": round(max_geo_risk, 2),
            "gold_trend": gold.get("trend") if gold_available else "non disponibile",
            "sector_count": len(sectors),
            "stock_count": len(result.get("stocks", [])),
            "etf_count": len(result.get("etfs", [])),
            "news_count": news_count,
            "high_relevance_news_count": relevant_news,
        },
        "constraints": {
            "max_stock_pct": budget["stock_cap"],
            "max_etf_pct": budget["etf_cap"],
            "max_sector_pct": budget["sector_cap"],
            "quality_buffer_pct": round(data_buffer, 2),
            "instrument_keep_ratio": INSTRUMENT_KEEP_RATIO,
            "instrument_reduction_pct": round((1 - INSTRUMENT_KEEP_RATIO) * 100),
            "eligible_quoted_instruments": eligible_etf_count + eligible_stock_count,
            "selected_quoted_instruments": len(etf_allocations) + len(stock_allocations),
        },
        "rebalance_triggers": [
            "nuovo run con variazione di almeno 5 punti nello score di un settore rappresentato",
            "confidenza o completezza dei dati sotto il 60%",
            "violazione di una condizione di invalidazione del titolo",
            "peso effettivo distante oltre 20% dal peso ipotetico per movimento di mercato",
        ],
        "limitations": [
            "non considera patrimonio complessivo, reddito, passività, orizzonte, fabbisogni di liquidità o fiscalità personali",
            "non include un modello dedicato per obbligazioni e credito: la riserva non equivale a una raccomandazione obbligazionaria",
            "l'esposizione all'oro è generica: strumento, replica, copertura valutaria, costi e liquidità restano da selezionare",
        ],
        "audit": {
            "method": "budget per profilo di rischio → qualità/confidenza → ranking → penalità geopolitica → cap di concentrazione",
            "expected_returns_used": False,
            "llm_used": False,
            "orders_generated": False,
            "news_treatment": "la rilevanza news è riportata come contesto; nessuna direzione viene inventata senza evidenza strutturata",
        },
        "disclaimer": "Ipotesi illustrativa e non personalizzata: non è consulenza finanziaria, non promette rendimenti e non genera ordini. Verificare fiscalità, costi, liquidità e adeguatezza personale.",
    }


def size_portfolio(
    portfolio: dict[str, Any],
    result: dict[str, Any],
    capital: float,
    leverage_multiplier: float = 1.0,
    default_initial_margin_pct: float = 100.0,
    margin_requirements: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Converte i pesi in unità intere senza creare ordini o inventare cambi mancanti."""
    reference_currency = str(portfolio.get("reference_currency") or "EUR").upper()
    eur_usd = None
    for indicator in result.get("macro", {}).get("indicators", []):
        if not str(indicator.get("name", "")).upper().startswith("EUR/USD"):
            continue
        try:
            candidate = float(indicator.get("value"))
            eur_usd = candidate if candidate > 0 else None
        except (TypeError, ValueError):
            eur_usd = None
        break

    def reference_price(price: Any, currency: Any) -> tuple[float | None, float | None]:
        try:
            numeric_price = float(price)
        except (TypeError, ValueError):
            return None, None
        if numeric_price <= 0:
            return None, None
        source_currency = str(currency or "").upper()
        if source_currency == reference_currency:
            return numeric_price, 1.0
        if source_currency == "USD" and reference_currency == "EUR" and eur_usd:
            return numeric_price / eur_usd, 1 / eur_usd
        if source_currency == "EUR" and reference_currency == "USD" and eur_usd:
            return numeric_price * eur_usd, eur_usd
        return None, None

    leverage_multiplier = max(1.0, min(10.0, float(leverage_multiplier)))
    default_initial_margin_pct = max(0.01, min(100.0, float(default_initial_margin_pct)))
    margin_requirements = margin_requirements or {}
    rows = []
    for item in portfolio.get("allocations", []):
        target_amount = round(float(capital) * float(item.get("weight_pct", 0)) / 100, 2)
        converted_price, fx_rate = reference_price(item.get("price"), item.get("currency"))
        tradable = item.get("kind") in {"stock", "sector_etf"} and bool(item.get("symbol"))
        units = floor(target_amount / converted_price) if tradable and converted_price else None
        invested_amount = round(units * converted_price, 2) if units is not None else 0.0
        residual_amount = round(target_amount - invested_amount, 2)
        symbol = str(item.get("symbol") or "")
        initial_margin_pct = (
            max(0.01, min(100.0, float(margin_requirements.get(symbol, default_initial_margin_pct))))
            if tradable
            else None
        )
        margin_implied_leverage = 100 / initial_margin_pct if initial_margin_pct else None
        effective_leverage = (
            min(leverage_multiplier, margin_implied_leverage)
            if margin_implied_leverage is not None
            else None
        )
        margin_units = (
            floor(target_amount * effective_leverage / converted_price)
            if tradable and converted_price and effective_leverage
            else None
        )
        leveraged_notional = (
            round(margin_units * converted_price, 2) if margin_units is not None else 0.0
        )
        initial_margin_required = (
            round(leveraged_notional * initial_margin_pct / 100, 2)
            if initial_margin_pct is not None
            else 0.0
        )
        if item.get("kind") == "reserve":
            status = "riserva liquida"
        elif item.get("kind") == "gold":
            status = "strumento per l'oro da selezionare"
        elif converted_price is None:
            status = "prezzo o cambio non disponibile"
        elif units == 0:
            status = "importo insufficiente per una unità intera"
        else:
            status = "calcolato su unità intere"
        rows.append(
            {
                "kind": item.get("kind"),
                "symbol": item.get("symbol"),
                "name": item.get("name"),
                "weight_pct": item.get("weight_pct"),
                "target_amount": target_amount,
                "price": item.get("price"),
                "price_currency": item.get("currency"),
                "price_date": item.get("price_date"),
                "fx_rate": round(fx_rate, 8) if fx_rate is not None else None,
                "price_reference_currency": round(converted_price, 4) if converted_price is not None else None,
                "units": units,
                "invested_amount": invested_amount,
                "residual_amount": residual_amount,
                "initial_margin_pct": initial_margin_pct,
                "margin_implied_leverage": round(margin_implied_leverage, 4) if margin_implied_leverage is not None else None,
                "effective_leverage": round(effective_leverage, 4) if effective_leverage is not None else None,
                "margin_units": margin_units,
                "leveraged_notional": leveraged_notional,
                "initial_margin_required": initial_margin_required,
                "status": status,
            }
        )
    invested_total = round(sum(row["invested_amount"] for row in rows), 2)
    leveraged_notional_total = round(sum(row["leveraged_notional"] for row in rows), 2)
    initial_margin_total = round(sum(row["initial_margin_required"] for row in rows), 2)
    return {
        "capital": round(float(capital), 2),
        "reference_currency": reference_currency,
        "rows": rows,
        "invested_total": invested_total,
        "cash_after_rounding": round(float(capital) - invested_total, 2),
        "leverage_multiplier": leverage_multiplier,
        "default_initial_margin_pct": default_initial_margin_pct,
        "leveraged_notional_total": leveraged_notional_total,
        "initial_margin_total": initial_margin_total,
        "margin_cash_remaining": round(float(capital) - initial_margin_total, 2),
        "eur_usd": eur_usd,
        "orders_generated": False,
        "margin_source": "percentuali inserite localmente dall'utente; da verificare in TWS Preview",
        "method": "quantità cash = floor(importo/prezzo); quantità a margine = floor(importo × min(leva impostata, 100/margine%) / prezzo)",
    }
