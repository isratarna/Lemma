"""The test-database override in conftest.py (TEST_DATABASE_URL / DATABASE_URL)."""

import pytest

from . import conftest


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return monkeypatch


def test_no_override_means_sqlite(env: pytest.MonkeyPatch) -> None:
    assert conftest._postgres_test_url() is None
    env.setenv("DATABASE_URL", "sqlite:///somewhere/dev.db")
    assert conftest._postgres_test_url() is None


def test_postgres_override(env: pytest.MonkeyPatch) -> None:
    url = "postgresql+psycopg://postgres:postgres@localhost:5432/lemma_test"
    env.setenv("DATABASE_URL", url)
    assert conftest._postgres_test_url() == url
    # TEST_DATABASE_URL wins over DATABASE_URL.
    other = "postgresql+psycopg://u:p@db:5432/other_test"
    env.setenv("TEST_DATABASE_URL", other)
    assert conftest._postgres_test_url() == other


def test_override_refuses_non_test_databases(env: pytest.MonkeyPatch) -> None:
    env.setenv("DATABASE_URL", "postgresql+psycopg://u:p@prod.example.com:5432/postgres")
    with pytest.raises(pytest.UsageError, match="must contain 'test'"):
        conftest._postgres_test_url()
    env.setenv("DATABASE_URL", "mysql://u:p@localhost/lemma_test")
    with pytest.raises(pytest.UsageError, match="SQLite or Postgres"):
        conftest._postgres_test_url()


def test_this_run_uses_the_selected_database(database_url: str) -> None:
    if conftest.ON_POSTGRES:
        assert database_url == conftest.POSTGRES_URL
    else:
        assert database_url.startswith("sqlite:///")


@conftest.sqlite_only
def test_sqlite_only_marker_runs_here_on_sqlite() -> None:
    assert not conftest.ON_POSTGRES
