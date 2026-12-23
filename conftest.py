"""Shared fixtures. Tests use a real PostgreSQL, in a separate *_test database."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from copilot_core.config import get_settings
from copilot_core.db import get_engine, get_session_factory
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session

os.environ["GEMINI_API_KEY"] = ""  # never spend real quota from a developer's .env

ALEMBIC_INI = Path(__file__).parent / "packages/core/alembic.ini"


@pytest.fixture(scope="session")
def alembic_config() -> Iterator[Config]:
    url = make_url(get_settings().database_url)
    test_url = url.set(database=f"{url.database}_test")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{test_url.database}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{test_url.database}"'))
    admin.dispose()

    os.environ["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    config = Config(str(ALEMBIC_INI))
    command.upgrade(config, "head")
    yield config
    get_engine().dispose()


@pytest.fixture
def session(alembic_config: Config) -> Iterator[Session]:
    with get_session_factory()() as session:
        session.execute(text("TRUNCATE repos CASCADE"))
        session.commit()
        yield session
