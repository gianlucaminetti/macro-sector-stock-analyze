from app.schemas import UserSettings
from app.services.portfolio import build_portfolio_hypothesis, size_portfolio


def _analysis() -> dict:
    sectors = [
        {"id": "technology", "name": "Tecnologia", "score": 78, "confidence": 0.82},
        {"id": "industrials", "name": "Industriali", "score": 72, "confidence": 0.78},
        {"id": "healthcare", "name": "Salute", "score": 66, "confidence": 0.74},
    ]
    stocks = []
    for index, (ticker, sector_id, sector, score) in enumerate(
        [
            ("TEC1", "technology", "Tecnologia", 82),
            ("TEC2", "technology", "Tecnologia", 76),
            ("IND1", "industrials", "Industriali", 74),
            ("HLT1", "healthcare", "Salute", 70),
        ],
        start=1,
    ):
        stocks.append(
            {
                "ticker": ticker,
                "company": f"Company {ticker}",
                "sector_id": sector_id,
                "sector": sector,
                "score": score,
                "confidence": 0.75,
                "penalty": index,
                "selection_reason": f"#{index} nel ranking verificabile",
                "risks": ["rischio operativo"],
                "region_label": "USA",
                "price": 100 + index * 10,
                "currency": "EUR",
                "price_date": "2026-08-05",
                "exchange": "NASDAQ",
            }
        )
    return {
        "as_of": "2026-08-06T08:00:00Z",
        "mode": "live-partial",
        "demo": False,
        "macro": {
            "regime": "disinflazione",
            "confidence": 0.76,
            "indicators": [{"name": "EUR/USD di riferimento BCE", "value": 1.1}],
            "gold_analysis": {
                "status": "disponibile",
                "trend": "laterale/consolidamento",
                "confidence": 0.8,
                "source_url": "https://example.test/gold",
            },
        },
        "quality": {"completeness": 0.82},
        "geopolitical_risks": [
            {
                "area": "Rotte energetiche",
                "score": 82,
                "affected": ["Industriali"],
                "sector_effects": {"Industriali": 35},
            }
        ],
        "sectors": sectors,
        "stocks": stocks,
        "etfs": [
            {"symbol": "TEK", "name": "Technology ETF", "sector": "Tecnologia", "sector_rank": 1, "efficiency_score": 85, "opportunity_score": 76, "ter_pct": 0.15, "exposure": "USA", "price": 50, "currency": "EUR", "price_date": "2026-08-05", "exchange": "LSE"},
            {"symbol": "IND", "name": "Industrials ETF", "sector": "Industriali", "sector_rank": 2, "efficiency_score": 78, "opportunity_score": 70, "ter_pct": 0.2, "exposure": "USA", "price": 80, "currency": "EUR", "price_date": "2026-08-05", "exchange": "LSE"},
            {"symbol": "HLT", "name": "Healthcare ETF", "sector": "Salute", "sector_rank": 3, "efficiency_score": 74, "opportunity_score": 65, "ter_pct": 0.25, "exposure": "USA", "price": 70, "currency": "EUR", "price_date": "2026-08-05", "exchange": "LSE"},
        ],
        "news": [{"decayed_relevance": 0.7}, {"decayed_relevance": 0.3}],
    }


def test_portfolio_is_fully_allocated_and_respects_concentration_caps():
    result = build_portfolio_hypothesis(_analysis(), UserSettings(risk_profile="medio"))
    assert sum(item["weight_pct"] for item in result["allocations"]) == 100
    assert max(item["weight_pct"] for item in result["allocations"] if item["kind"] == "stock") <= 8
    assert max(value for sector, value in result["sector_mix"].items() if sector != "Riserva") <= 30
    assert result["audit"]["expected_returns_used"] is False
    assert result["audit"]["orders_generated"] is False
    assert all(item["exchange"] for item in result["allocations"] if item["kind"] in {"stock", "sector_etf"})
    assert any("obbligazioni" in item for item in result["limitations"])


def test_low_risk_profile_keeps_more_reserve_than_high_risk_profile():
    low = build_portfolio_hypothesis(_analysis(), UserSettings(risk_profile="basso"))
    high = build_portfolio_hypothesis(_analysis(), UserSettings(risk_profile="alto"))
    assert low["asset_mix"]["reserve"] > high["asset_mix"]["reserve"]
    assert low["asset_mix"]["stock"] < high["asset_mix"]["stock"]


def test_missing_gold_data_moves_hedge_budget_to_reserve():
    analysis = _analysis()
    analysis["macro"]["gold_analysis"] = {"status": "evidenza insufficiente"}
    result = build_portfolio_hypothesis(analysis, UserSettings(risk_profile="medio"))
    assert "gold" not in result["asset_mix"]
    assert all(item["kind"] != "gold" for item in result["allocations"])


def test_portfolio_keeps_half_of_each_quoted_instrument_group():
    result = build_portfolio_hypothesis(_analysis(), UserSettings(risk_profile="medio"))
    quoted = [item for item in result["allocations"] if item["kind"] in {"stock", "sector_etf"}]
    assert len([item for item in quoted if item["kind"] == "stock"]) == 2
    assert len([item for item in quoted if item["kind"] == "sector_etf"]) == 2
    assert result["constraints"]["instrument_reduction_pct"] == 50
    assert result["constraints"]["eligible_quoted_instruments"] == 7
    assert result["constraints"]["selected_quoted_instruments"] == 4


def test_portfolio_sizing_uses_integer_units_and_preserves_unallocated_cash():
    analysis = _analysis()
    portfolio = build_portfolio_hypothesis(analysis, UserSettings(risk_profile="medio"))
    sizing = size_portfolio(portfolio, analysis, 10_000)
    quoted = [row for row in sizing["rows"] if row["kind"] in {"stock", "sector_etf"}]
    assert all(isinstance(row["units"], int) for row in quoted)
    assert sizing["invested_total"] + sizing["cash_after_rounding"] == 10_000
    assert sizing["orders_generated"] is False


def test_portfolio_sizing_converts_usd_prices_with_the_ecb_indicator():
    analysis = _analysis()
    analysis["stocks"][0]["currency"] = "USD"
    portfolio = build_portfolio_hypothesis(analysis, UserSettings(risk_profile="medio"))
    sizing = size_portfolio(portfolio, analysis, 10_000)
    stock = next(row for row in sizing["rows"] if row["symbol"] == "TEC1")
    assert stock["price_reference_currency"] == 100.0
    assert stock["fx_rate"] == round(1 / 1.1, 8)
    assert stock["units"] is not None


def test_portfolio_sizing_caps_leverage_by_the_instrument_margin_requirement():
    analysis = _analysis()
    portfolio = build_portfolio_hypothesis(analysis, UserSettings(risk_profile="medio"))
    sizing = size_portfolio(
        portfolio,
        analysis,
        10_000,
        leverage_multiplier=3,
        default_initial_margin_pct=50,
        margin_requirements={"TEC1": 40},
    )
    stock = next(row for row in sizing["rows"] if row["symbol"] == "TEC1")
    assert stock["margin_implied_leverage"] == 2.5
    assert stock["effective_leverage"] == 2.5
    assert stock["margin_units"] >= stock["units"]
    assert stock["initial_margin_required"] <= stock["target_amount"]
    assert sizing["orders_generated"] is False
