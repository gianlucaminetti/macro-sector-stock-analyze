from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text

from app.database import run_migrations


def test_migrations_create_and_preserve_schema():
    database = Path(__file__).parent / f".migration-{uuid4().hex}.db"
    url = f"sqlite:///{database.as_posix()}"
    try:
        run_migrations(url)
        engine = create_engine(url)
        tables = set(inspect(engine).get_table_names())
        assert {"analysis_runs", "analysis_snapshots", "app_settings", "provider_cache", "alembic_version"} <= tables

        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO app_settings (id, payload, updated_at) VALUES (1, '{}', CURRENT_TIMESTAMP)")
            )
        run_migrations(url)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT COUNT(*) FROM app_settings")) == 1
            triggers = set(
                connection.scalars(
                    text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
                )
            )
            assert {"analysis_snapshots_no_update", "analysis_snapshots_no_delete"} <= triggers
        engine.dispose()
    finally:
        database.unlink(missing_ok=True)
