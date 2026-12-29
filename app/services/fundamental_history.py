from __future__ import annotations

from typing import Any


def _number(fact: Any) -> float | None:
    if isinstance(fact, dict):
        value = fact.get("value")
    else:
        value = fact
    return float(value) if isinstance(value, (int, float)) else None


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def _cagr(first: float | None, last: float | None, periods: int) -> float | None:
    if first is None or last is None or first <= 0 or last <= 0 or periods <= 0:
        return None
    return ((last / first) ** (1 / periods) - 1) * 100


def analyze_fundamental_history(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Valuta crescita e tenuta su osservazioni annuali ufficiali, senza colmare buchi."""
    rows = sorted(history, key=lambda row: int(row.get("fiscal_year") or 0))[-4:]
    years = [int(row["fiscal_year"]) for row in rows if row.get("fiscal_year")]
    if len(years) < 2:
        return {
            "status": "insufficiente",
            "years": years,
            "year_count": len(years),
            "score": 50.0,
            "quality_score": 50.0,
            "growth_score": 50.0,
            "coverage": 0.0,
            "metrics": {},
            "limitation": "Servono almeno tre esercizi annuali comparabili per incidere sul ranking.",
        }

    def series(metric: str) -> list[float | None]:
        return [_number(row.get("facts", {}).get(metric)) for row in rows]

    revenue = series("revenue")
    net_income = series("net_income")
    operating_income = series("operating_income")
    eps = series("diluted_eps")
    operating_cash_flow = series("operating_cash_flow")
    capex = series("capital_expenditure")
    assets = series("assets")
    equity = series("equity")
    periods = max(1, years[-1] - years[0])
    revenue_cagr = _cagr(revenue[0], revenue[-1], periods)
    eps_cagr = _cagr(eps[0], eps[-1], periods)

    revenue_growth_periods = [
        current > previous
        for previous, current in zip(revenue, revenue[1:])
        if previous is not None and current is not None
    ]
    positive_income = [value > 0 for value in net_income if value is not None]
    free_cash_flow = [
        cash - investment if cash is not None and investment is not None else None
        for cash, investment in zip(operating_cash_flow, capex)
    ]
    positive_fcf = [value > 0 for value in free_cash_flow if value is not None]
    margins = [
        income / sales * 100 if income is not None and sales not in (None, 0) else None
        for income, sales in zip(net_income, revenue)
    ]
    valid_margins = [value for value in margins if value is not None]
    operating_margins = [
        income / sales * 100 if income is not None and sales not in (None, 0) else None
        for income, sales in zip(operating_income, revenue)
    ]
    valid_operating_margins = [value for value in operating_margins if value is not None]
    margin_change = (
        valid_margins[-1] - valid_margins[0] if len(valid_margins) >= 2 else None
    )
    equity_assets = (
        equity[-1] / assets[-1] * 100
        if equity[-1] is not None and assets[-1] not in (None, 0)
        else None
    )

    growth_parts: list[float] = []
    if revenue_cagr is not None:
        growth_parts.append(_clamp(50 + revenue_cagr * 2.5))
    if eps_cagr is not None:
        growth_parts.append(_clamp(50 + eps_cagr * 1.5))
    if revenue_growth_periods:
        growth_parts.append(100 * sum(revenue_growth_periods) / len(revenue_growth_periods))

    quality_parts: list[float] = []
    if positive_income:
        quality_parts.append(100 * sum(positive_income) / len(positive_income))
    if positive_fcf:
        quality_parts.append(100 * sum(positive_fcf) / len(positive_fcf))
    if margin_change is not None:
        quality_parts.append(_clamp(50 + margin_change * 4))
    if equity_assets is not None:
        quality_parts.append(_clamp(equity_assets * 2))

    raw_growth = sum(growth_parts) / len(growth_parts) if growth_parts else 50.0
    raw_quality = sum(quality_parts) / len(quality_parts) if quality_parts else 50.0
    available_cells = sum(
        value is not None
        for values in (revenue, net_income, operating_income, eps, operating_cash_flow, capex, assets, equity)
        for value in values
    )
    coverage = available_cells / max(1, len(rows) * 8)
    reliability = min(1.0, max(0.0, (len(years) - 1) / 3)) * coverage
    growth_score = 50 + (raw_growth - 50) * reliability
    quality_score = 50 + (raw_quality - 50) * reliability
    score = 0.5 * growth_score + 0.5 * quality_score

    return {
        "status": "disponibile" if len(years) >= 3 and coverage >= 0.5 else "parziale",
        "years": years,
        "year_count": len(years),
        "score": round(score, 2),
        "quality_score": round(quality_score, 2),
        "growth_score": round(growth_score, 2),
        "coverage": round(coverage, 2),
        "metrics": {
            "revenue_cagr_pct": round(revenue_cagr, 2) if revenue_cagr is not None else None,
            "eps_cagr_pct": round(eps_cagr, 2) if eps_cagr is not None else None,
            "positive_revenue_years": sum(revenue_growth_periods),
            "comparable_revenue_periods": len(revenue_growth_periods),
            "positive_income_years": sum(positive_income),
            "income_years": len(positive_income),
            "positive_fcf_years": sum(positive_fcf),
            "fcf_years": len(positive_fcf),
            "net_margin_change_pp": round(margin_change, 2) if margin_change is not None else None,
            "latest_operating_margin_pct": (
                round(valid_operating_margins[-1], 2) if valid_operating_margins else None
            ),
            "latest_equity_assets_pct": round(equity_assets, 2) if equity_assets is not None else None,
        },
        "limitation": "Serie XBRL annuali dichiarate; nessuna ricostruzione dei valori mancanti.",
    }
