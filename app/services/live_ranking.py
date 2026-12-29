import re
from collections import defaultdict
from statistics import median
from typing import Any

from app.schemas import UserSettings

LIVE_RANKING_VERSION = "2.0.0-historical-fundamentals"

QUALITY_FIELDS = {
    "TTMROEPCT": False,
    "TTMROIPCT": False,
    "TTMOPMGN": False,
    "TTMNPMGN": False,
    "QCURRATIO": False,
    "QTOTD2EQ": True,
}
GROWTH_FIELDS = {
    "REVTRENDGR": False,
    "EPSTRENDGR": False,
    "TTMREVCHG": False,
    "TTMEPSCHG": False,
    "REVCHNGYR": False,
}
VALUATION_FIELDS = {
    "PEEXCLXOR": True,
    "PRICE2BK": True,
    "TTMPR2REV": True,
    "TTMPRFCFPS": True,
}
MOMENTUM_FIELDS = {"PR4WKPCT": False, "PR13WKPCT": False, "PR52WKPCT": False}

ANALYST_COMPONENT_LABELS = {
    "analyst_upside": "potenziale rispetto al target medio",
    "analyst_rating": "rating medio",
    "analyst_coverage": "copertura degli analisti",
}

FIELD_LABELS = {
    "TTMROEPCT": "ROE TTM",
    "TTMROIPCT": "ROI TTM",
    "TTMOPMGN": "margine operativo TTM",
    "TTMNPMGN": "margine netto TTM",
    "QCURRATIO": "current ratio",
    "QTOTD2EQ": "debito/patrimonio",
    "REVTRENDGR": "trend ricavi",
    "EPSTRENDGR": "trend EPS",
    "TTMREVCHG": "variazione ricavi TTM",
    "TTMEPSCHG": "variazione EPS TTM",
    "REVCHNGYR": "crescita ricavi annua",
    "PEEXCLXOR": "P/E normalizzato",
    "PRICE2BK": "prezzo/patrimonio",
    "TTMPR2REV": "prezzo/ricavi",
    "TTMPRFCFPS": "prezzo/free cash flow",
    "PR4WKPCT": "rendimento 4 settimane",
    "PR13WKPCT": "rendimento 13 settimane",
    "PR52WKPCT": "rendimento 52 settimane",
    "BETA": "beta",
    "MKTCAP": "capitalizzazione",
    "NetDebt_I": "debito netto",
}

FIELD_BOUNDS = {
    "TTMROEPCT": (-200, 200),
    "TTMROIPCT": (-200, 200),
    "TTMOPMGN": (-100, 100),
    "TTMNPMGN": (-100, 100),
    "QCURRATIO": (0, 20),
    "QTOTD2EQ": (-100, 1000),
    "REVTRENDGR": (-500, 500),
    "EPSTRENDGR": (-500, 500),
    "TTMREVCHG": (-500, 500),
    "TTMEPSCHG": (-500, 500),
    "REVCHNGYR": (-500, 500),
    "PEEXCLXOR": (0, 200),
    "PRICE2BK": (0, 100),
    "TTMPR2REV": (0, 100),
    "TTMPRFCFPS": (0, 200),
    "PR4WKPCT": (-100, 500),
    "PR13WKPCT": (-100, 1000),
    "PR52WKPCT": (-100, 2000),
}

HOME_CURRENCY_BY_ISIN_PREFIX = {
    "US": "USD", "GB": "GBP", "CH": "CHF", "NO": "NOK", "SE": "SEK",
    "DK": "DKK", "PL": "PLN", "DE": "EUR", "FR": "EUR", "IT": "EUR",
    "ES": "EUR", "NL": "EUR", "BE": "EUR", "FI": "EUR", "AT": "EUR",
    "CN": "CNY", "HK": "HKD",
}


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def _number(row: dict[str, Any], key: str) -> float | None:
    value = row.get("fundamentals", {}).get(key)
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    bounds = FIELD_BOUNDS.get(key)
    if bounds and not bounds[0] <= number <= bounds[1]:
        return None
    return number


def _first_number(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = row.get("fundamentals", {}).get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return None


def deduplicate_instruments(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mantiene una sola quotazione per ISIN, preferendo il mercato/cambio domestico."""
    selected: dict[str, dict[str, Any]] = {}

    def priority(row: dict[str, Any]) -> tuple[int, int, int, int, int]:
        isin = str(row.get("isin") or "")
        prefix = isin[:2]
        home_currency = HOME_CURRENCY_BY_ISIN_PREFIX.get(prefix)
        domestic_currency = int(bool(home_currency and row.get("currency") == home_currency))
        home_region = "US" if prefix == "US" else "CN" if prefix in {"CN", "HK"} else "EU" if home_currency else None
        domestic_region = int(bool(home_region and row.get("region") == home_region))
        local_china_listing = int(row.get("region") == "CN" and row.get("currency") in {"HKD", "CNY", "CNH"})
        scanner_hits = len(row.get("scan_hits", []))
        simple_symbol = int(" " not in str(row.get("symbol") or ""))
        return domestic_currency, domestic_region, local_china_listing, scanner_hits, simple_symbol

    for row in rows:
        key = str(row.get("isin") or f"conid:{row.get('conid')}")
        current = selected.get(key)
        if current is None or priority(row) > priority(current):
            selected[key] = row
    return list(selected.values())


def _percentile(values: list[float], value: float, inverse: bool = False) -> float:
    if len(values) <= 1:
        score = 50.0
    else:
        below = sum(item < value for item in values)
        equal = sum(item == value for item in values)
        score = 100 * (below + (equal - 1) / 2) / (len(values) - 1)
    return round(100 - score if inverse else score, 2)


def _component_score(
    row: dict[str, Any],
    peers: list[dict[str, Any]],
    fields: dict[str, bool],
) -> tuple[float, float, list[dict[str, Any]]]:
    details: list[dict[str, Any]] = []
    scores = []
    for field, inverse in fields.items():
        value = _number(row, field)
        peer_values = [candidate for peer in peers if (candidate := _number(peer, field)) is not None]
        if value is None or not peer_values:
            details.append({"field": field, "label": FIELD_LABELS[field], "value": None, "percentile": None})
            continue
        score = _percentile(peer_values, value, inverse)
        scores.append(score)
        details.append(
            {"field": field, "label": FIELD_LABELS[field], "value": value, "percentile": score}
        )
    coverage = len(scores) / len(fields)
    return (round(sum(scores) / len(scores), 2) if scores else 0.0, round(coverage, 2), details)


def _analyst_consensus(row: dict[str, Any]) -> dict[str, Any]:
    """Trasforma i rank scanner Refinitiv in un segnale relativo, senza inventare valori TWS."""
    best_hits: dict[str, dict[str, Any]] = {}
    for hit in row.get("scan_hits", []):
        component = str(hit.get("component") or "")
        if component not in ANALYST_COMPONENT_LABELS:
            continue
        current = best_hits.get(component)
        if current is None or int(hit.get("rank", 9999)) < int(current.get("rank", 9999)):
            best_hits[component] = hit

    metrics = []
    rank_scores = []
    for component, label in ANALYST_COMPONENT_LABELS.items():
        hit = best_hits.get(component)
        if not hit:
            continue
        rank = int(hit.get("rank", 0))
        scan_limit = max(2, int(hit.get("scan_limit") or 30))
        rank_score = max(50.0, 100.0 - 50.0 * rank / (scan_limit - 1))
        rank_scores.append(rank_score)
        metrics.append(
            {
                "id": component,
                "label": label,
                "rank": rank + 1,
                "scan_limit": scan_limit,
                "rank_score": round(rank_score, 2),
                "scan_code": hit.get("scan_code"),
            }
        )

    scanner_coverage = len(metrics) / len(ANALYST_COMPONENT_LABELS)
    raw_rank_score = sum(rank_scores) / len(rank_scores) if rank_scores else 50.0
    # Un solo rank non equivale a un consensus completo: il segnale viene ricondotto verso 50.
    scanner_score = 50.0 + (raw_rank_score - 50.0) * scanner_coverage

    forward_eps = _number(row, "AFEEPSNTM")
    price = _number(row, "NPRICE")
    forward_pe = (
        round(price / forward_eps, 2)
        if price is not None and forward_eps is not None and forward_eps > 0
        else None
    )
    revision = row.get("consensus_revision") if isinstance(row.get("consensus_revision"), dict) else None
    revision_score = None
    if revision and isinstance(revision.get("delta_pct"), (int, float)):
        revision_score = max(0.0, min(100.0, 50.0 + float(revision["delta_pct"]) * 2.5))
    signal_score = scanner_score if revision_score is None else 0.85 * scanner_score + 0.15 * revision_score

    return {
        "status": "disponibile" if metrics or forward_eps is not None else "non disponibile",
        "score": round(signal_score, 2),
        "scanner_score": round(scanner_score, 2),
        "scanner_coverage": round(scanner_coverage, 2),
        "metrics": metrics,
        "forward_eps_ntm": forward_eps,
        "forward_pe": forward_pe,
        "revision": revision,
        "source": "IBKR scanner Refinitiv + Fundamental Ratios 258",
        "kind": "rank relativo nel mercato regionale; non valore numerico della colonna TWS",
        "limitation": "L'API scanner espone ordine e appartenenza ai risultati, non target e rating medi numerici.",
    }


def _weighted_score(components: dict[str, float], weights: dict[str, float]) -> tuple[float, list[dict]]:
    explanation, total = [], 0.0
    for key, weight in weights.items():
        value = max(0.0, min(100.0, float(components.get(key, 0))))
        contribution = value * weight
        total += contribution
        explanation.append(
            {
                "component": key,
                "value": round(value, 2),
                "weight": weight,
                "contribution": round(contribution, 2),
            }
        )
    return round(total, 2), explanation


def _macro_fit(sector: str, regime: str) -> float:
    matrices = {
        "crescita in accelerazione": {
            "Tecnologia": 78,
            "Industriali": 78,
            "Consumi ciclici": 75,
            "Materiali": 68,
            "Finanziari": 65,
            "Utilities": 38,
            "Consumi difensivi": 45,
        },
        "crescita in rallentamento": {
            "Consumi difensivi": 75,
            "Utilities": 72,
            "Salute": 70,
            "Consumi ciclici": 35,
            "Industriali": 40,
            "Materiali": 38,
        },
        "disinflazione": {
            "Tecnologia": 74,
            "Immobiliare": 72,
            "Consumi ciclici": 68,
            "Industriali": 62,
            "Energia": 42,
        },
        "inflazione persistente": {
            "Energia": 75,
            "Materiali": 70,
            "Finanziari": 62,
            "Immobiliare": 35,
            "Tecnologia": 45,
        },
        "stagflazione": {
            "Energia": 75,
            "Utilities": 68,
            "Consumi difensivi": 68,
            "Materiali": 62,
            "Consumi ciclici": 28,
            "Industriali": 35,
        },
    }
    return float(matrices.get(regime, {}).get(sector, 50))


def _geopolitical_fit(sector: str, risks: list[dict[str, Any]]) -> tuple[float, list[dict[str, Any]]]:
    transmissions: list[dict[str, Any]] = []
    weighted_total = 0.0
    total_weight = 0.0
    for risk in risks:
        raw_effect = risk.get("sector_effects", {}).get(sector)
        if not isinstance(raw_effect, (int, float)):
            continue
        severity = max(0.0, min(1.0, float(risk.get("score", 50)) / 100))
        adjusted = 50 + (float(raw_effect) - 50) * severity
        weight = max(0.1, float(risk.get("confidence", 0.5)))
        weighted_total += adjusted * weight
        total_weight += weight
        transmissions.append(
            {
                "risk_id": risk.get("id"),
                "area": risk.get("area"),
                "risk_level": risk.get("level"),
                "risk_score": risk.get("score"),
                "effect_score": round(adjusted, 2),
                "mechanism": risk.get("mechanism"),
            }
        )
    score = weighted_total / total_weight if total_weight else 50.0
    return round(score, 2), transmissions


def _stock_penalties(row: dict[str, Any], coverage: float) -> list[dict[str, Any]]:
    penalties: list[dict[str, Any]] = []
    debt_equity = _number(row, "QTOTD2EQ")
    pe = _number(row, "PEEXCLXOR")
    beta = _number(row, "BETA")
    revenue_growth = _number(row, "TTMREVCHG")
    scan_components = {hit["component"] for hit in row.get("scan_hits", [])}
    if debt_equity is not None and debt_equity > 200:
        penalties.append({"reason": "debito/patrimonio superiore al 200%", "points": 8.0})
    if pe is not None and pe > 75:
        penalties.append({"reason": "valutazione P/E estrema", "points": 5.0})
    if beta is not None and beta > 2:
        penalties.append({"reason": "beta superiore a 2", "points": 3.0})
    if revenue_growth is not None and revenue_growth < 0:
        penalties.append({"reason": "ricavi TTM in contrazione", "points": 5.0})
    if coverage < 0.75:
        penalties.append(
            {"reason": "copertura fondamentale incompleta", "points": round((0.75 - coverage) * 20, 2)}
        )
    if "liquidity" not in scan_components:
        penalties.append({"reason": "liquidità non confermata dallo scanner Most Active", "points": 5.0})
    return penalties


def _evidence(row: dict[str, Any], component_details: dict[str, list[dict]]) -> list[str]:
    ranked = []
    for component, details in component_details.items():
        for item in details:
            if item.get("value") is not None and item.get("percentile") is not None:
                ranked.append((item["percentile"], f"{item['label']}: {item['value']:.2f}; percentile {item['percentile']:.0f} nel campione ({component})"))
    return [text for _, text in sorted(ranked, reverse=True)[:5]]


def _consensus_evidence(consensus: dict[str, Any], region_label: str) -> list[str]:
    evidence = [
        f"Refinitiv — {item['label']}: rank #{item['rank']} nei primi {item['scan_limit']} dello scanner {region_label}"
        for item in consensus.get("metrics", [])
    ]
    if consensus.get("forward_eps_ntm") is not None:
        text = f"stima analisti EPS prossimi 12 mesi: {consensus['forward_eps_ntm']:.3f}"
        if consensus.get("forward_pe") is not None:
            text += f"; P/E forward derivato {consensus['forward_pe']:.2f}x"
        evidence.append(text)
    revision = consensus.get("revision") or {}
    if isinstance(revision.get("delta_pct"), (int, float)):
        evidence.append(
            f"revisione EPS NTM rispetto al run #{revision['previous_run_id']}: {revision['delta_pct']:+.2f}% ({revision['direction']})"
        )
    return evidence


def _consensus_catalysts(consensus: dict[str, Any], region_label: str) -> list[str]:
    catalysts = [
        f"Refinitiv · {item['label']} · rank #{item['rank']} {region_label}"
        for item in consensus.get("metrics", [])
    ]
    revision = consensus.get("revision") or {}
    if isinstance(revision.get("delta_pct"), (int, float)):
        catalysts.append(
            f"EPS NTM {revision['direction']} · {revision['delta_pct']:+.2f}% vs run #{revision['previous_run_id']}"
        )
    return catalysts


def _risks(row: dict[str, Any], penalties: list[dict], consensus: dict[str, Any]) -> list[str]:
    risks = [item["reason"] for item in penalties]
    pe = _number(row, "PEEXCLXOR")
    beta = _number(row, "BETA")
    if pe is None:
        risks.append("P/E non disponibile o non significativo")
    if beta is not None and beta > 1.4:
        risks.append(f"sensibilità al mercato elevata: beta {beta:.2f}")
    if not row.get("isin"):
        risks.append("identificativo ISIN non restituito da ContractDetails")
    if consensus.get("status") != "disponibile":
        risks.append("consensus Refinitiv non disponibile per il titolo nel campione corrente")
    elif not consensus.get("metrics"):
        risks.append("EPS forward disponibile, ma nessun posizionamento nei top scanner consensus Refinitiv")
    else:
        risks.append("target e rating medi numerici visibili in TWS ma non restituiti dal callback scanner API")
    if not consensus.get("revision"):
        risks.append("storico della revisione EPS NTM non ancora confrontabile")
    history = row.get("fundamental_history_analysis") or {}
    if history.get("status") != "disponibile":
        risks.append("storico fondamentale annuale di almeno tre esercizi non disponibile")
    return list(dict.fromkeys(risks))[:5]


def _stock_profile(components: dict[str, float]) -> dict[str, str]:
    quality = components["quality"]
    growth = components["growth"]
    valuation = components["valuation"]
    if quality >= 65 and growth >= 65:
        return {"id": "quality-growth", "label": "Qualità e crescita", "description": "solidità operativa e crescita entrambe sopra il 65/100"}
    if quality >= 65:
        return {"id": "quality", "label": "Solidità", "description": "qualità fondamentale sopra il 65/100"}
    if growth >= 65:
        return {"id": "growth", "label": "Crescita", "description": "crescita fondamentale sopra il 65/100"}
    if valuation >= 65:
        return {"id": "valuation", "label": "Valutazione", "description": "valutazione relativa sopra il 65/100"}
    return {"id": "balanced", "label": "Bilanciato", "description": "nessuna singola componente supera la soglia del 65/100"}


def build_live_rankings(
    settings: UserSettings,
    macro: dict[str, Any],
    universe_data: dict[str, Any],
    news: list[dict[str, Any]],
    geopolitical_risks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_rows = [row for row in universe_data.get("instruments", []) if row.get("sector")]
    rows = deduplicate_instruments(raw_rows)
    if not rows:
        return {"sectors": [], "favored_sectors": [], "penalized_sectors": [], "stocks": [], "audit": {"reason": "universo dinamico non disponibile"}}

    stock_models: list[dict[str, Any]] = []
    for row in rows:
        industry_peers = [peer for peer in rows if peer.get("category") == row.get("category")]
        valuation_peers = industry_peers if len(industry_peers) >= 3 else [peer for peer in rows if peer.get("sector") == row.get("sector")]
        if len(valuation_peers) < 3:
            valuation_peers = rows
        quality, quality_cov, quality_details = _component_score(row, rows, QUALITY_FIELDS)
        growth, growth_cov, growth_details = _component_score(row, rows, GROWTH_FIELDS)
        valuation, valuation_cov, valuation_details = _component_score(row, valuation_peers, VALUATION_FIELDS)
        momentum, momentum_cov, momentum_details = _component_score(row, rows, MOMENTUM_FIELDS)
        historical = row.get("fundamental_history_analysis") or {
            "status": "insufficiente", "score": 50.0, "quality_score": 50.0,
            "growth_score": 50.0, "coverage": 0.0, "years": [], "metrics": {},
        }
        if historical.get("status") == "disponibile":
            quality = round(0.7 * quality + 0.3 * float(historical["quality_score"]), 2)
            growth = round(0.65 * growth + 0.35 * float(historical["growth_score"]), 2)
        moat = round(
            0.5 * quality
            + 0.3 * _component_score(row, rows, {"TTMOPMGN": False, "REVTRENDGR": False})[0]
            + 0.2 * float(historical.get("quality_score", 50.0)),
            2,
        )
        consensus = _analyst_consensus(row)
        catalysts = consensus["score"]
        coverage = round((quality_cov + growth_cov + valuation_cov + momentum_cov) / 4, 2)
        components = {
            "quality": quality,
            "growth": growth,
            "valuation": valuation,
            "catalysts": catalysts,
            "consensus": catalysts,
            "history": float(historical.get("score", 50.0)),
            "moat": moat,
            "momentum": momentum,
            "sector_fit": 0.0,
        }
        stock_models.append(
            {
                "raw": row,
                "components": components,
                "consensus": consensus,
                "historical": historical,
                "coverage": coverage,
                "component_details": {
                    "qualità": quality_details,
                    "crescita": growth_details,
                    "valutazione": valuation_details,
                    "momentum": momentum_details,
                },
            }
        )

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for model in stock_models:
        grouped[model["raw"]["sector"]].append(model)

    minimum_sector_size = min(3, settings.max_stocks_per_sector)
    excluded_small_sectors = {
        sector: len(members)
        for sector, members in grouped.items()
        if len(members) < minimum_sector_size
    }
    grouped = defaultdict(
        list,
        {
            sector: members
            for sector, members in grouped.items()
            if len(members) >= minimum_sector_size
        },
    )

    regime = macro.get("regime", "scenario incerto o misto")
    geopolitical_risks = geopolitical_risks or []
    sectors = []
    for sector, members in grouped.items():
        earnings = median(model["components"]["growth"] for model in members)
        valuation = median(model["components"]["valuation"] for model in members)
        momentum = median(model["components"]["momentum"] for model in members)
        geopolitical_score, geopolitical_transmission = _geopolitical_fit(sector, geopolitical_risks)
        components = {
            "macro_fit": _macro_fit(sector, regime),
            "policy": 50.0,
            "geopolitics_commodities": geopolitical_score,
            "earnings": round(earnings, 2),
            "valuation": round(valuation, 2),
            "momentum": round(momentum, 2),
            "news": 50.0,
        }
        score, explanation = _weighted_score(components, settings.sector_weights)
        empirical = ["earnings", "valuation", "momentum", "macro_fit"]
        confidence = round(min(0.78, 0.35 + len(members) / 40 + len(empirical) / 20), 2)
        driver_labels = {
            "macro_fit": "compatibilità con il regime macro",
            "earnings": "crescita fondamentale relativa",
            "valuation": "valutazione relativa",
            "momentum": "forza relativa",
            "policy": "politica monetaria neutrale nel modello",
            "news": "news settoriali insufficienti",
            "geopolitics_commodities": "trasmissione geopolitica da fonti istituzionali",
        }
        top_drivers = sorted(explanation, key=lambda item: item["contribution"], reverse=True)[:3]
        sector_id = _slug(sector)
        sectors.append(
            {
                "id": sector_id,
                "name": sector,
                "industry": f"Campione dinamico: {len(members)} società",
                "score": score,
                "confidence": confidence,
                "components": components,
                "score_explanation": explanation,
                "trend": [score],
                "drivers": [driver_labels[item["component"]] for item in top_drivers],
                "risks": [
                    "campione costruito da scanner IBKR, non indice settoriale completo",
                    *[
                        f"{item['area']}: {item['mechanism']}"
                        for item in geopolitical_transmission[:2]
                    ],
                    "politica fiscale e news settoriali hanno evidenza ancora incompleta",
                ],
                "geopolitical_transmission": geopolitical_transmission,
                "favorable_scenario": f"Il regime {regime} persiste e crescita/momentum del campione restano sopra la mediana.",
                "adverse_scenario": "Deterioramento degli utili o inversione della forza relativa del settore.",
                "indicators_to_monitor": ["crescita ricavi/EPS", "valutazione relativa", "momentum 13 e 52 settimane"],
                "constituents": [model["raw"]["symbol"] for model in members],
                "evidence_status": "evidenza sufficiente" if confidence >= 0.6 else "evidenza parziale",
                "source": "IBKR scanner + Fundamental Ratios 258 + regime macro ufficiale",
            }
        )
    sectors.sort(key=lambda item: item["score"], reverse=True)
    for rank, sector in enumerate(sectors, start=1):
        sector["rank"] = rank
    sector_score = {item["name"]: item for item in sectors}

    stocks = []
    for model in stock_models:
        row = model["raw"]
        if row["sector"] not in sector_score:
            continue
        sector = sector_score[row["sector"]]
        model["components"]["sector_fit"] = sector["score"]
        gross, explanation = _weighted_score(model["components"], settings.stock_weights)
        penalties = _stock_penalties(row, model["coverage"])
        if gross > 50 and model["coverage"] < 1:
            penalties.append(
                {
                    "reason": "attenuazione dello score per copertura fondamentale incompleta",
                    "points": round((gross - 50) * (1 - model["coverage"]), 2),
                }
            )
        penalty = min(40.0, sum(item["points"] for item in penalties))
        score = round(max(0.0, gross - penalty), 2)
        consensus = model["consensus"]
        historical = model["historical"]
        confidence = round(
            min(
                0.92,
                model["coverage"] * 0.72
                + consensus["scanner_coverage"] * 0.12
                + (0.08 * float(historical.get("coverage", 0.0)) if historical.get("status") == "disponibile" else 0.0),
            ),
            2,
        )
        region_label = {"US": "USA", "EU": "Europa", "CN": "Cina/Hong Kong"}.get(
            row.get("region"), row.get("region")
        )
        evidence = list(
            dict.fromkeys(
                _consensus_evidence(consensus, region_label)[:3]
                + _evidence(row, model["component_details"])
            )
        )[:6]
        if historical.get("status") == "disponibile":
            metrics = historical.get("metrics", {})
            evidence.insert(
                0,
                f"storico SEC {historical['years'][0]}–{historical['years'][-1]}: "
                f"CAGR ricavi {metrics.get('revenue_cagr_pct') if metrics.get('revenue_cagr_pct') is not None else 'n.d.'}% · "
                f"FCF positivo {metrics.get('positive_fcf_years', 0)}/{metrics.get('fcf_years', 0)} esercizi",
            )
            evidence = evidence[:6]
        risks = _risks(row, penalties, consensus)
        fundamentals = row.get("fundamentals", {})
        missing = [
            FIELD_LABELS[field]
            for field in set(QUALITY_FIELDS) | set(GROWTH_FIELDS) | set(VALUATION_FIELDS) | set(MOMENTUM_FIELDS)
            if _number(row, field) is None
        ]
        thesis = (
            f"Deduzione quantitativa: {row['name']} combina qualità {model['components']['quality']:.0f}/100, "
            f"crescita {model['components']['growth']:.0f}/100 e valutazione relativa {model['components']['valuation']:.0f}/100 "
            f"con storico fondamentale {historical.get('score', 50):.0f}/100 e segnale consensus Refinitiv {consensus['score']:.0f}/100 "
            f"nel settore {row['sector']} "
            f"(settore {sector['score']:.1f}/100)."
        )
        stocks.append(
            {
                "conid": row.get("conid"),
                "ticker": row["symbol"],
                "company": row["name"],
                "exchange": row.get("primary_exchange") or row.get("exchange"),
                "currency": row.get("currency"),
                "region": row.get("region"),
                "region_label": region_label,
                "sector_id": sector["id"],
                "sector": row["sector"],
                "industry": row.get("subcategory") or row.get("category") or row.get("industry"),
                "price": fundamentals.get("NPRICE") or row.get("quote", {}).get("last"),
                "price_date": universe_data.get("acquired_at", "")[:10],
                "market_cap_m": fundamentals.get("MKTCAP"),
                "gross_score": gross,
                "penalty": round(penalty, 2),
                "score": score,
                "confidence": confidence,
                "components": model["components"],
                "analyst_consensus": consensus,
                "fundamental_history": row.get("fundamental_history", []),
                "historical_fundamentals": historical,
                "peer_metrics": {
                    "pe": _number(row, "PEEXCLXOR"),
                    "ev_ebitda": _first_number(row, "EV2EBITDA", "TTMEVEBITDA", "EVEBITDA"),
                    "roic": _number(row, "TTMROIPCT"),
                    "operating_margin": _number(row, "TTMOPMGN"),
                    "revenue_cagr_3y": historical.get("metrics", {}).get("revenue_cagr_pct"),
                    "geopolitical_risk": max(
                        (
                            float(risk.get("score", 0))
                            for risk in geopolitical_risks
                            if row["sector"] in risk.get("affected", [])
                            or row["sector"] in risk.get("sector_effects", {})
                        ),
                        default=None,
                    ),
                },
                "profile": _stock_profile(model["components"]),
                "score_explanation": explanation,
                "penalties": penalties,
                "thesis": thesis,
                "evidence": evidence,
                "risks": risks,
                "scenarios": {
                    "base": {"probability": 50, "text": "Fondamentali e regime settoriale evolvono in linea con i dati correnti."},
                    "positivo": {"probability": 25, "text": "Crescita e margini superano il campione mantenendo valutazioni sostenibili."},
                    "negativo": {"probability": 25, "text": "Utili, margini o momentum si deteriorano rispetto ai concorrenti."},
                },
                "catalysts": _consensus_catalysts(consensus, region_label),
                "invalidation": [
                    "punteggio qualità o crescita sotto la mediana del settore",
                    "due aggiornamenti consecutivi con momentum relativo in peggioramento",
                    "aumento materiale della leva senza crescita del cash flow",
                ],
                "data_to_update": ["ultimo filing", "guidance", "prossima fotografia consensus", "news societarie", "liquidità media verificata"],
                "missing_data": missing,
                "fundamental_as_of": fundamentals.get("LATESTADATE"),
                "source": row.get("source"),
                "source_url": "https://ibkrcampus.com/campus/ibkr-api-page/twsapi-doc/",
                "demo": False,
                "interpretation": "Ranking relativo rule-based; non raccomandazione né previsione certa.",
            }
        )
    stocks.sort(key=lambda item: item["score"], reverse=True)

    visible_sectors = sectors[: settings.max_sectors]
    shortlist = []
    overall_rank = 0
    for sector_rank, sector in enumerate(visible_sectors, start=1):
        candidates = [stock for stock in stocks if stock["sector_id"] == sector["id"]]
        for rank_in_sector, stock in enumerate(candidates[: settings.max_stocks_per_sector], start=1):
            overall_rank += 1
            ranked_stock = {
                **stock,
                "sector_rank": sector_rank,
                "rank_in_sector": rank_in_sector,
                "overall_display_order": overall_rank,
                "selection_reason": (
                    f"#{rank_in_sector} nel settore #{sector_rank} {sector['name']}; "
                    f"profilo {stock['profile']['label'].casefold()}, consensus Refinitiv {stock['components']['consensus']:.0f}/100."
                ),
            }
            shortlist.append(ranked_stock)
    side_count = min(5, max(1, len(sectors) // 2))
    return {
        "sectors": visible_sectors,
        "favored_sectors": sectors[:side_count],
        "penalized_sectors": list(reversed(sectors[-side_count:])),
        "stocks": shortlist,
        "audit": {
            "version": LIVE_RANKING_VERSION,
            "universe_count": len(rows),
            "raw_listing_count": len(raw_rows),
            "duplicate_listing_count": len(raw_rows) - len(rows),
            "sector_count": len(sectors),
            "stock_count": len(stocks),
            "shortlist_count": len(shortlist),
            "methodology": universe_data.get("methodology"),
            "provider_warning_count": len(universe_data.get("warnings", [])),
            "minimum_sector_sample": minimum_sector_size,
            "excluded_small_sectors": excluded_small_sectors,
            "limitations": [
                "campione scanner, non total market",
                "ratios IBKR/Reuters correnti, non point-in-time",
                "consensus Refinitiv disponibile come rank scanner; target e rating medi numerici non sono nel callback API",
                "news societarie non ancora complete",
            ],
        },
    }
