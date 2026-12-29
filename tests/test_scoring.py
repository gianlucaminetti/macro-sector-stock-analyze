import asyncio
from pathlib import Path

from app.providers.demo import DemoProvider
from app.schemas import UserSettings
from app.scoring.engine import ScoringEngine


def get_result():
    provider = DemoProvider(Path("data/demo_fixture.json"))
    payload = asyncio.run(provider.fetch()).data
    return ScoringEngine(UserSettings()).score(payload)


def test_sector_score_is_weighted_and_explainable():
    result = get_result()
    sector = result["sectors"][0]
    assert 0 <= sector["score"] <= 100
    assert round(sum(row["contribution"] for row in sector["score_explanation"]), 2) == sector["score"]
    assert len(sector["score_explanation"]) == 7


def test_news_are_deduplicated_by_event_and_decayed():
    result = get_result()
    assert len(result["news"]) == 3
    policy = next(item for item in result["news"] if item["event_id"] == "demo-policy-001")
    assert len(policy["related_urls"]) == 1
    assert 0 < policy["decay_factor"] <= 1


def test_stock_penalties_are_separate_and_scenarios_sum_to_100():
    result = get_result()
    stock = next(item for item in result["stocks"] if item["ticker"] == "CFD")
    assert stock["score"] == stock["gross_score"] - stock["penalty"]
    assert sum(item["probability"] for item in stock["scenarios"].values()) == 100


def test_filters_market_cap_and_liquidity():
    settings = UserSettings(min_market_cap_m=20_000, min_daily_liquidity_m=50)
    provider = DemoProvider(Path("data/demo_fixture.json"))
    result = ScoringEngine(settings).score(asyncio.run(provider.fetch()).data)
    assert all(item["market_cap_m"] >= 20_000 for item in result["stocks"])
    assert all(item["daily_liquidity_m"] >= 50 for item in result["stocks"])

