from types import SimpleNamespace

from app.config import Settings
from app.schemas import UserSettings
from app.services.analysis import AnalysisService
from app.services.live_ranking import build_live_rankings, deduplicate_instruments
from app.services.real_analysis import build_real_result


def _instrument(symbol: str, sector: str, offset: float) -> dict:
    return {
        "conid": int(1000 + offset),
        "symbol": symbol,
        "name": f"{symbol} Corporation",
        "currency": "USD",
        "exchange": "SMART",
        "primary_exchange": "NASDAQ",
        "region": "US",
        "industry": "Technology" if sector == "Tecnologia" else "Industrial",
        "category": sector,
        "subcategory": "Test industry",
        "sector": sector,
        "isin": f"US000000{int(offset):04d}",
        "scan_hits": [{"component": "liquidity", "scan_code": "MOST_ACTIVE_USD", "rank": 1}],
        "fundamentals": {
            "MKTCAP": 5000 + offset * 500,
            "NPRICE": 100 + offset,
            "TTMROEPCT": 10 + offset,
            "TTMROIPCT": 8 + offset,
            "TTMOPMGN": 12 + offset,
            "TTMNPMGN": 9 + offset,
            "QCURRATIO": 1.2 + offset / 10,
            "QTOTD2EQ": 80 - offset,
            "REVTRENDGR": 4 + offset,
            "EPSTRENDGR": 5 + offset,
            "TTMREVCHG": 3 + offset,
            "TTMEPSCHG": 4 + offset,
            "REVCHNGYR": 3 + offset,
            "PEEXCLXOR": 30 - offset,
            "PRICE2BK": 6 - offset / 2,
            "TTMPR2REV": 4 - offset / 4,
            "TTMPRFCFPS": 25 - offset,
            "AFEEPSNTM": 5 + offset,
            "PR4WKPCT": 1 + offset,
            "PR13WKPCT": 3 + offset,
            "PR52WKPCT": 7 + offset,
            "BETA": 1.1,
            "LATESTADATE": "2026-06-30",
        },
        "quote": {"last": 100 + offset},
        "source": "IBKR test",
        "demo": False,
    }


def _universe() -> dict:
    rows = [
        _instrument("TEC1", "Tecnologia", 1),
        _instrument("TEC2", "Tecnologia", 2),
        _instrument("TEC3", "Tecnologia", 3),
        _instrument("IND1", "Industriali", 4),
        _instrument("IND2", "Industriali", 5),
        _instrument("IND3", "Industriali", 6),
    ]
    return {
        "instruments": rows,
        "acquired_at": "2026-08-03T09:00:00Z",
        "methodology": "scanner IBKR di test",
    }


def test_dynamic_universe_produces_sector_ranking_and_per_sector_shortlist():
    settings = UserSettings(max_sectors=2, max_stocks_per_sector=2)
    result = build_live_rankings(
        settings,
        {"regime": "crescita in accelerazione"},
        _universe(),
        [],
    )
    assert len(result["sectors"]) == 2
    assert result["favored_sectors"]
    assert result["penalized_sectors"]
    assert {item["id"] for item in result["favored_sectors"]}.isdisjoint(
        {item["id"] for item in result["penalized_sectors"]}
    )
    assert len(result["stocks"]) == 4
    assert {stock["sector"] for stock in result["stocks"]} == {"Tecnologia", "Industriali"}
    assert all(stock["demo"] is False for stock in result["stocks"])
    assert all(stock["score"] == round(stock["gross_score"] - stock["penalty"], 2) for stock in result["stocks"])
    assert all(sum(s["probability"] for s in stock["scenarios"].values()) == 100 for stock in result["stocks"])
    assert [stock["sector_rank"] for stock in result["stocks"]] == [1, 1, 2, 2]
    assert [stock["rank_in_sector"] for stock in result["stocks"]] == [1, 2, 1, 2]
    assert all(stock["profile"]["label"] in {"Qualità e crescita", "Solidità", "Crescita", "Valutazione", "Bilanciato"} for stock in result["stocks"])
    assert all(stock["region_label"] == "USA" for stock in result["stocks"])
    assert result["audit"]["universe_count"] == 6
    assert all(stock["peer_metrics"]["pe"] is not None for stock in result["stocks"])
    assert all(stock["peer_metrics"]["roic"] is not None for stock in result["stocks"])
    assert all(stock["peer_metrics"]["operating_margin"] is not None for stock in result["stocks"])


def test_sector_with_too_few_candidates_is_not_ranked():
    universe = _universe()
    universe["instruments"].append(_instrument("ONE", "Government", 9))
    result = build_live_rankings(
        UserSettings(max_sectors=3, max_stocks_per_sector=3),
        {"regime": "crescita in accelerazione"},
        universe,
        [],
    )

    assert "Government" not in {sector["name"] for sector in result["sectors"]}
    assert result["audit"]["minimum_sector_sample"] == 3
    assert result["audit"]["excluded_small_sectors"] == {"Government": 1}


def test_refinitiv_scanner_ranks_and_eps_revision_feed_stock_consensus():
    universe = _universe()
    target = next(row for row in universe["instruments"] if row["symbol"] == "TEC3")
    target["scan_hits"].extend(
        [
            {"component": "analyst_upside", "scan_code": "SCAN_avgAnalystTarget2PriceRatio_DESC", "rank": 2, "scan_limit": 30},
            {"component": "analyst_rating", "scan_code": "SCAN_avgRating_ASC", "rank": 4, "scan_limit": 30},
            {"component": "analyst_coverage", "scan_code": "SCAN_numRatings_DESC", "rank": 1, "scan_limit": 30},
        ]
    )
    target["consensus_revision"] = {
        "field": "AFEEPSNTM",
        "current": 8.0,
        "previous": 7.5,
        "delta_pct": 6.67,
        "direction": "in aumento",
        "previous_run_id": 31,
        "previous_as_of": "2026-08-03T10:00:00Z",
    }
    result = build_live_rankings(
        UserSettings(max_sectors=2, max_stocks_per_sector=3),
        {"regime": "crescita in accelerazione"},
        universe,
        [],
    )
    stock = next(item for item in result["stocks"] if item["ticker"] == "TEC3")
    assert stock["components"]["consensus"] > 80
    assert stock["components"]["catalysts"] == stock["components"]["consensus"]
    assert len(stock["analyst_consensus"]["metrics"]) == 3
    assert stock["analyst_consensus"]["forward_eps_ntm"] == 8
    assert stock["analyst_consensus"]["revision"]["previous_run_id"] == 31
    assert any("Refinitiv" in item for item in stock["catalysts"])
    assert "target e rating medi numerici" in result["audit"]["limitations"][2]


def test_geopolitical_transmission_changes_sector_component():
    risks = [
        {
            "id": "trade-technology",
            "area": "Frammentazione commerciale e tecnologia",
            "level": "alto",
            "score": 80,
            "confidence": 0.8,
            "mechanism": "dazi e controlli all'export",
            "sector_effects": {"Tecnologia": 40, "Industriali": 60},
        }
    ]
    result = build_live_rankings(
        UserSettings(max_sectors=2, max_stocks_per_sector=1),
        {"regime": "crescita in accelerazione"},
        _universe(),
        [],
        risks,
    )
    sectors = {sector["name"]: sector for sector in result["sectors"]}
    assert sectors["Tecnologia"]["components"]["geopolitics_commodities"] == 42
    assert sectors["Industriali"]["components"]["geopolitics_commodities"] == 58
    assert sectors["Tecnologia"]["geopolitical_transmission"][0]["risk_id"] == "trade-technology"


def test_real_result_connects_dynamic_universe_to_dashboard_outputs():
    result = build_real_result(
        UserSettings(max_sectors=2, max_stocks_per_sector=1),
        universe_data=_universe(),
    )
    assert result["sectors"]
    assert result["stocks"]
    assert result["fundamentals"]["ibkr_universe_count"] == 6
    assert result["ranking_audit"]["shortlist_count"] == 2
    assert "universo dinamico e ratios fondamentali IBKR" not in result["missing_data"]
    assert "market_data" not in result
    assert all(stock["rank_in_sector"] == 1 for stock in result["stocks"])
    assert all(stock["profile"]["label"] for stock in result["stocks"])


def test_duplicate_isin_prefers_the_domestic_listing():
    us = _instrument("HOME", "Tecnologia", 10)
    us["isin"] = "US0000000001"
    eu_cross_listing = {**us, "conid": 9999, "symbol": "H0M", "currency": "EUR", "region": "EU"}
    rows = deduplicate_instruments([eu_cross_listing, us])
    assert len(rows) == 1
    assert rows[0]["symbol"] == "HOME"


def test_duplicate_chinese_offshore_isin_prefers_hong_kong_over_us_adr():
    adr = _instrument("ADR", "Tecnologia", 10)
    adr.update(isin="KY0000000001", region="US", currency="USD")
    hong_kong = {**adr, "conid": 9998, "symbol": "9988", "local_symbol": "9988", "region": "CN", "currency": "HKD"}
    rows = deduplicate_instruments([adr, hong_kong])
    assert len(rows) == 1
    assert rows[0]["symbol"] == "9988"


def test_partial_universe_attempt_reuses_more_complete_real_run():
    historical = {"instruments": [_instrument(f"OLD{i}", "Tecnologia", i) for i in range(60)], "selected_count": 80}

    class FakeDB:
        def scalars(self, _statement):
            return [SimpleNamespace(id=9, result={"universe": historical})]

    service = AnalysisService(FakeDB(), Settings(_env_file=None))
    missing = []
    fresh = {"instruments": [_instrument("NEW", "Tecnologia", 1)], "selected_count": 80}
    result = service._stabilize_universe_coverage(fresh, missing)
    assert result["cache_status"] == "stale-fallback"
    assert len(result["instruments"]) == 60
    assert result["fresh_attempt"]["instrument_count"] == 1
    assert missing


def test_partial_universe_fallback_is_applied_per_region_without_losing_fresh_china():
    historical_us = [_instrument(f"US{i}", "Tecnologia", i) for i in range(25)]
    historical_eu = [
        {**_instrument(f"EU{i}", "Industriali", 100 + i), "region": "EU", "currency": "EUR"}
        for i in range(24)
    ]

    class FakeDB:
        def scalars(self, _statement):
            return [SimpleNamespace(id=12, result={"universe": {"instruments": historical_us + historical_eu}})]

    fresh_cn = [
        {**_instrument(f"CN{i}", "Tecnologia", 200 + i), "region": "CN", "currency": "HKD"}
        for i in range(20)
    ]
    fresh = {
        "instruments": historical_us[:5] + historical_eu[:1] + fresh_cn,
        "selected_count": 80,
        "selected_region_counts": {"US": 27, "EU": 27, "CN": 26},
        "region_counts": {"US": 5, "EU": 1, "CN": 20},
        "acquired_at": "2026-08-04T12:00:00Z",
    }
    missing = []
    result = AnalysisService(FakeDB(), Settings(_env_file=None))._stabilize_universe_coverage(fresh, missing)
    assert result["cache_status"] == "mixed-fresh-stale-fallback"
    assert result["region_counts"] == {"US": 25, "EU": 24, "CN": 20}
    assert result["region_freshness"]["CN"]["status"] == "fresh"
    assert result["region_freshness"]["US"]["run_id"] == 12
    assert any(row["region"] == "CN" for row in result["instruments"])


def test_consensus_revision_uses_previous_real_universe_snapshot():
    previous = _instrument("TEC1", "Tecnologia", 1)
    previous["fundamentals"]["AFEEPSNTM"] = 6.0

    class FakeDB:
        def scalars(self, _statement):
            return [
                SimpleNamespace(
                    id=31,
                    result={
                        "as_of": "2026-08-03T10:00:00Z",
                        "universe": {"acquired_at": "2026-08-03T10:00:00Z", "instruments": [previous]},
                    },
                )
            ]

    current = _instrument("TEC1", "Tecnologia", 1)
    current["fundamentals"]["AFEEPSNTM"] = 6.6
    current["scan_hits"].append(
        {"component": "analyst_rating", "scan_code": "SCAN_avgRating_ASC", "rank": 5, "scan_limit": 30}
    )
    result = AnalysisService(FakeDB(), Settings(_env_file=None))._annotate_universe_consensus_revisions(
        {"instruments": [current]}
    )
    revision = result["instruments"][0]["consensus_revision"]
    assert revision["delta_pct"] == 10.0
    assert revision["direction"] == "in aumento"
    assert result["consensus_revision_comparable_count"] == 1
    assert result["consensus_ranked_count"] == 1
