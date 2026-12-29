import pytest
from copilot_core.config import Settings


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_hosted_database_addresses_use_our_driver(scheme: str) -> None:
    settings = Settings(database_url=f"{scheme}://u:p@host/db?sslmode=require")
    assert settings.database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"
