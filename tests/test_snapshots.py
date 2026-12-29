from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
import pytest

from app.config import Settings
from app.database import Base
from app.models import AnalysisSnapshot
from app.services.analysis import AnalysisService


@pytest.mark.asyncio
async def test_each_refresh_persists_complete_point_in_time_snapshot():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        run = await AnalysisService(
            db, Settings(_env_file=None, demo_mode=True, ibkr_enabled=False)
        ).refresh()
        snapshot = db.scalar(
            select(AnalysisSnapshot).where(AnalysisSnapshot.analysis_run_id == run.id)
        )
        assert snapshot is not None
        assert snapshot.algorithm_version == run.algorithm_version
        assert len(snapshot.universe["instruments"]) >= len(snapshot.stock_scores)
        assert snapshot.sector_scores
        assert db.scalar(select(func.count(AnalysisSnapshot.id))) == 1
