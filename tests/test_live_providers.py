from app.config import Settings
from app.providers.commodities import normalize_ibkr_bar_date, parse_world_bank_gold_rows
from app.providers.macro import EurostatMacroProvider, jsonstat_observations
from app.providers.official_news import parse_feed
from app.providers.sec import SECEdgarProvider, _latest_fact
from app.schemas import UserSettings
from app.services.real_analysis import build_real_result


def test_jsonstat_parser_preserves_sparse_values_and_coordinates():
    payload = {
        "id": ["geo", "time"],
        "size": [1, 2],
        "dimension": {
            "geo": {"category": {"index": {"EA21": 0}}},
            "time": {"category": {"index": {"2026-05": 0, "2026-06": 1}}},
        },
        "value": {"0": 2.1, "1": 2.3},
    }
    assert jsonstat_observations(payload) == [
        {"geo": "EA21", "time": "2026-05", "value": 2.1},
        {"geo": "EA21", "time": "2026-06", "value": 2.3},
    ]


def test_eurostat_change_units_match_displayed_period_comparison():
    assert EurostatMacroProvider.series["ea_gdp_qoq"][2]["unit"] == "CLV_PCH_PRE"
    assert EurostatMacroProvider.series["ea_industrial_production"][2]["unit"] == "PCH_PRE"
    assert EurostatMacroProvider.series["ea_retail_sales"][2]["unit"] == "PCH_PRE"


def test_world_bank_gold_rows_are_normalized_to_monthly_observations():
    rows = [
        ["World Bank Pink Sheet"],
        ["Date", "Oil", "Gold"],
        ["2026M05", 70.0, 3300.5],
        ["2026M06", 68.0, 3500.25],
        ["2026M07", 66.0, 4073.0],
    ]
    assert parse_world_bank_gold_rows(rows) == [
        {"date": "2026-05", "value": 3300.5},
        {"date": "2026-06", "value": 3500.25},
        {"date": "2026-07", "value": 4073.0},
    ]


def test_ibkr_weekly_gold_dates_are_converted_to_iso_dates_for_charting():
    assert normalize_ibkr_bar_date("20260814") == "2026-08-14"
    assert normalize_ibkr_bar_date("202608") == "2026-08-01"


def test_official_rss_parser_marks_primary_data_not_demo():
    xml = b"""<?xml version='1.0'?><rss><channel><item>
      <title>ECB monetary policy decision</title>
      <link>https://www.ecb.europa.eu/test.html</link>
      <description>Official &amp; verified.</description>
      <pubDate>Mon, 03 Aug 2026 10:00:00 +0000</pubDate>
    </item></channel></rss>"""
    event = parse_feed(xml, "BCE", 10)[0]
    assert event["demo"] is False
    assert event["category"] == "tassi d'interesse"
    assert event["source_reliability"] == 0.98


def test_sec_fact_selection_uses_latest_filed_fact_without_derivation():
    payload = {
        "facts": {
            "us-gaap": {
                "Assets": {
                    "label": "Assets",
                    "units": {
                        "USD": [
                            {"val": 10, "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K"},
                            {"val": 12, "end": "2026-03-31", "filed": "2026-05-01", "form": "10-Q"},
                        ]
                    },
                }
            }
        }
    }
    fact = _latest_fact(payload, ("Assets",))
    assert fact["value"] == 12
    assert fact["form"] == "10-Q"


def test_real_macro_regime_is_rule_based_and_sources_are_real():
    indicators = [
        {"id": "ea_inflation", "name": "Inflazione", "value": 2.2, "unit": "%", "date": "2026-06", "trend": "in diminuzione", "source": "Eurostat", "source_url": "https://example.test/hicp", "dataset_code": "hicp"},
        {"id": "ea_gdp_qoq", "name": "PIL", "value": 0.3, "unit": "%", "date": "2026-Q2", "trend": "in aumento", "source": "Eurostat", "source_url": "https://example.test/gdp", "dataset_code": "gdp"},
        {"id": "ea_industrial_production", "name": "Produzione", "value": 0.2, "unit": "%", "date": "2026-06", "trend": "in aumento", "source": "Eurostat", "source_url": "https://example.test/ip", "dataset_code": "ip"},
        {"id": "ea_unemployment", "name": "Disoccupazione", "value": 6.1, "unit": "%", "date": "2026-06", "trend": "stabile", "source": "Eurostat", "source_url": "https://example.test/u", "dataset_code": "u"},
    ]
    result = build_real_result(UserSettings(), macro_data=[{"indicators": indicators}])
    assert result["macro"]["regime"] == "disinflazione"
    assert "rule-based" in result["macro"]["classification"]
    assert all(source["demo"] is False for source in result["sources"])


def test_macro_outlook_classifies_disinflation_and_gold_in_euro():
    inflation_observations = [
        {"date": f"2026-{month:02d}", "value": value}
        for month, value in enumerate([3.2, 3.0, 2.8, 2.6, 2.4, 2.2, 2.0], start=1)
    ]
    gold_observations = [
        {"date": f"2025-{month:02d}", "value": 2000 + month * 20}
        for month in range(7, 13)
    ] + [
        {"date": f"2026-{month:02d}", "value": 2120 + month * 30}
        for month in range(1, 8)
    ]
    eur_usd_observations = [
        {"date": f"{row['date']}-15", "value": 1.10}
        for row in gold_observations
    ]
    common = {"source": "Eurostat", "source_url": "https://example.test/macro", "dataset_code": "test"}
    indicators = [
        {"id": "ea_inflation", "name": "Inflazione", "value": 2.0, "unit": "% a/a", "date": "2026-07", "trend": "in diminuzione", "observations": inflation_observations, **common},
        {"id": "ea_gdp_qoq", "name": "PIL", "value": 0.2, "unit": "% t/t", "date": "2026-Q2", "trend": "in aumento", "observations": [], **common},
        {"id": "ea_industrial_production", "name": "Produzione", "value": 0.1, "unit": "% m/m", "date": "2026-06", "trend": "in aumento", "observations": [], **common},
        {"id": "ea_unemployment", "name": "Disoccupazione", "value": 6.1, "unit": "%", "date": "2026-06", "trend": "stabile", "observations": [], **common},
        {"id": "eur_usd", "name": "EUR/USD", "value": 1.10, "unit": "USD per EUR", "date": "2026-07-31", "trend": "stabile", "observations": eur_usd_observations, "source": "BCE", "source_url": "https://example.test/ecb", "dataset_code": "EXR"},
        {"id": "gold_usd_oz", "name": "Oro", "value": gold_observations[-1]["value"], "unit": "USD/oncia troy", "date": "2026-07", "trend": "in aumento", "observations": gold_observations, "source": "World Bank — Pink Sheet", "source_url": "https://example.test/gold", "dataset_code": "CMO"},
    ]
    result = build_real_result(UserSettings(), macro_data=[{"indicators": indicators}])
    inflation = result["macro"]["inflation_analysis"]
    gold = result["macro"]["gold_analysis"]
    assert inflation["classification"] == "disinflazione"
    assert inflation["three_month_delta"] < 0
    assert "breve" in inflation["short_term"].casefold() or inflation["short_term"]
    assert gold["status"] == "disponibile"
    assert gold["current_eur_oz"] == round(gold["current_usd_oz"] / 1.10, 2)
    assert gold["changes_eur"]["12m"] is not None
    assert "target di prezzo" in gold["kind"]


def test_sec_uses_dynamic_shortlist_symbols_not_a_fixed_file():
    provider = SECEdgarProvider(
        Settings(_env_file=None, sec_max_companies=2),
        ["mu", "MU", "nvda", "amd"],
    )
    assert provider.symbols == ["MU", "NVDA"]
