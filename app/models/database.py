from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="demo")
    algorithm_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="completed")
    parameters: Mapped[dict] = mapped_column(JSON)
    providers: Mapped[list] = mapped_column(JSON)
    missing_data: Mapped[list] = mapped_column(JSON)
    errors: Mapped[list] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)


class AppSettings(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    payload: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ProviderCache(Base):
    __tablename__ = "provider_cache"

    cache_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalysisSnapshot(Base):
    __tablename__ = "analysis_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_run_id: Mapped[int] = mapped_column(
        ForeignKey("analysis_runs.id"), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    as_of: Mapped[str] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(16))
    algorithm_version: Mapped[str] = mapped_column(String(32))
    universe: Mapped[dict] = mapped_column(JSON)
    sector_scores: Mapped[list] = mapped_column(JSON)
    stock_scores: Mapped[list] = mapped_column(JSON)
    price_observations: Mapped[list] = mapped_column(JSON)
    benchmarks: Mapped[list] = mapped_column(JSON)
