from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import AnalysisSnapshot
from app.services.backtest import backtest_status, performance_metrics


def test_performance_metrics_include_drawdown_and_hit_rate():
    metrics = performance_metrics([0.10, -0.20, 0.05])
    assert metrics["total_return"] == -0.076
    assert metrics["max_drawdown"] == -0.2
    assert metrics["hit_rate"] == 0.666667


def test_empty_returns_do_not_fabricate_metrics():
    assert all(value is None for value in performance_metrics([]).values())


def _snapshot(snapshot_id, day, stock_price, benchmark_price):
    return AnalysisSnapshot(
        id=snapshot_id,
        analysis_run_id=snapshot_id,
        created_at=datetime(2026, 1, day, tzinfo=timezone.utc),
        as_of=f"2026-01-{day:02d}",
        mode="live-partial",
        algorithm_version="test",
        universe={"instruments": [{"symbol": "AAA"}]},
        sector_scores=[{"id": "technology", "score": 80}],
        stock_scores=[{"ticker": "AAA", "sector": "Tecnologia", "score": 75}],
        price_observations=[{"symbol": "AAA", "price": stock_price, "currency": "EUR"}],
        benchmarks=[{"symbol": "TEK", "sector": "Tecnologia", "price": benchmark_price, "currency": "EUR"}],
    )


def test_point_in_time_backtest_uses_frozen_recommendations_and_benchmark():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([
            _snapshot(1, 1, 100, 50),
            _snapshot(2, 16, 110, 52),
            _snapshot(3, 31, 105, 51),
        ])
        db.commit()
        result = backtest_status(db, minimum_history_days=30)
    assert result["executed"] is True
    assert result["metrics"]["total_return"] == 0.05
    assert result["metrics"]["max_drawdown"] == -0.045455
    assert result["metrics"]["hit_rate"] == 0.5
    assert result["benchmark_metrics"]["total_return"] == 0.02


def test_backtest_refuses_missing_terminal_prices_to_avoid_survivorship_bias():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        first = _snapshot(1, 1, 100, 50)
        last = _snapshot(2, 31, 105, 51)
        last.price_observations = []
        db.add_all([first, last])
        db.commit()
        result = backtest_status(db, minimum_history_days=30)
    assert result["executed"] is False
    assert "survivorship bias" in result["reason"]
