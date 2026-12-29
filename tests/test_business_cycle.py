from app.services.real_analysis import build_business_cycle_analysis


def _indicator(identifier, value, trend="stabile", observations=None):
    return {
        "id": identifier,
        "name": identifier,
        "value": value,
        "unit": "%",
        "date": "2026-Q2",
        "trend": trend,
        "observations": observations or [],
    }


def test_business_cycle_identifies_expansion_from_broad_positive_activity():
    result = build_business_cycle_analysis(
        [
            _indicator("ea_gdp_qoq", 0.6, "in aumento", [{"date": "2026-Q1", "value": 0.3}, {"date": "2026-Q2", "value": 0.6}]),
            _indicator("ea_industrial_production", 0.4, "in aumento"),
            _indicator("ea_retail_sales", 0.2, "in aumento"),
            _indicator("ea_unemployment", 6.1, "in diminuzione"),
        ]
    )
    assert result["phase"] == "espansione"
    assert result["short_term"]["phase"] == "espansione"
    assert result["metrics"]["two_negative_gdp_quarters"] is False


def test_business_cycle_requires_two_negative_gdp_quarters_for_recession():
    result = build_business_cycle_analysis(
        [
            _indicator("ea_gdp_qoq", -0.3, "in diminuzione", [{"date": "2026-Q1", "value": -0.2}, {"date": "2026-Q2", "value": -0.3}]),
            _indicator("ea_industrial_production", -0.8, "in diminuzione"),
            _indicator("ea_retail_sales", -0.4, "in diminuzione"),
            _indicator("ea_unemployment", 7.1, "in aumento"),
        ]
    )
    assert result["phase"] == "recessione"
    assert result["metrics"]["two_negative_gdp_quarters"] is True


def test_business_cycle_identifies_recovery_after_non_positive_gdp():
    result = build_business_cycle_analysis(
        [
            _indicator("ea_gdp_qoq", 0.3, "in aumento", [{"date": "2026-Q1", "value": -0.1}, {"date": "2026-Q2", "value": 0.3}]),
            _indicator("ea_industrial_production", 0.2, "in aumento"),
            _indicator("ea_retail_sales", 0.1, "in aumento"),
            _indicator("ea_unemployment", 6.5, "stabile"),
        ]
    )
    assert result["phase"] == "ripresa"
    assert result["short_term"]["phase"] == "espansione"


def test_business_cycle_refuses_classification_with_insufficient_coverage():
    result = build_business_cycle_analysis([_indicator("ea_gdp_qoq", 0.2)])
    assert result["status"] == "evidenza insufficiente"
    assert result["phase"] == "non determinabile"
