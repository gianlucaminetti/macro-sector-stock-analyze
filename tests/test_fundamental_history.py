from app.providers.sec import _annual_history
from app.services.fundamental_history import analyze_fundamental_history


def _annual(value, year, *, unit="USD", form="10-K", start=True):
    row = {
        "val": value,
        "end": f"{year}-12-31",
        "filed": f"{year + 1}-02-15",
        "form": form,
        "fy": year,
        "fp": "FY",
        "frame": f"CY{year}",
        "accn": f"{year}-annual",
    }
    if start:
        row["start"] = f"{year}-01-01"
    return {unit: [row]}


def test_sec_extracts_four_annual_periods_and_excludes_quarters():
    revenue_units = {}
    for year, value in ((2021, 100), (2022, 112), (2023, 125), (2024, 145)):
        revenue_units.setdefault("USD", []).extend(_annual(value, year)["USD"])
    revenue_units["USD"].append(
        {
            "val": 40,
            "start": "2024-01-01",
            "end": "2024-03-31",
            "filed": "2024-05-01",
            "form": "10-Q",
            "frame": "CY2024Q1",
        }
    )
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {"label": "Revenue", "units": revenue_units},
                "NetIncomeLoss": {
                    "label": "Net income",
                    "units": {"USD": [
                        _annual(value, year)["USD"][0]
                        for year, value in ((2021, 8), (2022, 10), (2023, 12), (2024, 15))
                    ]},
                },
                "Assets": {
                    "label": "Assets",
                    "units": {"USD": [
                        _annual(value, year, start=False)["USD"][0]
                        for year, value in ((2021, 80), (2022, 90), (2023, 100), (2024, 110))
                    ]},
                },
            }
        }
    }

    history = _annual_history(facts)

    assert [row["fiscal_year"] for row in history] == [2021, 2022, 2023, 2024]
    assert history[-1]["facts"]["revenue"]["value"] == 145
    assert history[-1]["facts"]["assets"]["value"] == 110


def test_history_analysis_rewards_consistent_growth_and_cash_generation():
    history = []
    for year, revenue, income, cash, capex in (
        (2021, 100, 10, 18, 5),
        (2022, 112, 12, 21, 6),
        (2023, 126, 15, 25, 7),
        (2024, 145, 19, 30, 8),
    ):
        history.append(
            {
                "fiscal_year": year,
                "facts": {
                    "revenue": {"value": revenue},
                    "net_income": {"value": income},
                    "operating_income": {"value": income * 1.4},
                    "diluted_eps": {"value": income / 10},
                    "operating_cash_flow": {"value": cash},
                    "capital_expenditure": {"value": capex},
                    "assets": {"value": 80 + (year - 2021) * 10},
                    "equity": {"value": 45 + (year - 2021) * 7},
                },
            }
        )

    result = analyze_fundamental_history(history)

    assert result["status"] == "disponibile"
    assert result["score"] > 70
    assert result["metrics"]["positive_fcf_years"] == 4
    assert result["metrics"]["revenue_cagr_pct"] > 10
    assert result["metrics"]["latest_operating_margin_pct"] > 10
