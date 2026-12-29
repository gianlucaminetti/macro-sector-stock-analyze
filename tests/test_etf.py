import asyncio

from app.config import Settings
from app.providers.etf import IBKRSectorETFProvider, score_etfs


def test_etf_efficiency_uses_cost_liquidity_and_volatility():
    rows = [
        {"sector": "Tecnologia", "sector_rank": 1, "ter_pct": 0.15, "average_daily_turnover": 10_000_000, "annualized_volatility_pct": 18, "return_1y_pct": 12},
        {"sector": "Industriali", "sector_rank": 2, "ter_pct": 0.45, "average_daily_turnover": 1_000_000, "annualized_volatility_pct": 25, "return_1y_pct": 8},
    ]

    result = score_etfs(rows, {"Tecnologia": 65, "Industriali": 60})

    assert result[0]["efficiency_score"] > result[1]["efficiency_score"]
    assert result[0]["opportunity_score"] > result[1]["opportunity_score"]


def test_sector_etf_provider_keeps_official_ucits_metadata_with_market_data():
    class FakeClient:
        def __init__(self, *_args):
            pass

        def fetch(self, catalog, _timeout_seconds):
            return {
                "rows": [
                    {
                        **item,
                        "price": 42.0,
                        "price_date": "2026-08-05",
                        "return_1m_pct": 2.0,
                        "return_3m_pct": 5.0,
                        "return_1y_pct": 11.0,
                        "annualized_volatility_pct": 19.0,
                        "average_daily_turnover": 5_000_000,
                        "market_observation_count": 250,
                        "status": "disponibile",
                    }
                    for item in catalog
                ],
                "errors": [],
            }

    provider = IBKRSectorETFProvider(
        Settings(_env_file=None, ibkr_enabled=True),
        [{"name": "Tecnologia", "rank": 1, "score": 65.0}],
        client_factory=FakeClient,
    )
    result = asyncio.run(provider.fetch())

    assert not result.errors
    assert len(result.data["etfs"]) == 1
    etf = result.data["etfs"][0]
    assert etf["symbol"] == "IUIT"
    assert etf["isin"] == "IE00B3WJKG14"
    assert etf["ucits"] is True
    assert etf["status"] == "disponibile"
