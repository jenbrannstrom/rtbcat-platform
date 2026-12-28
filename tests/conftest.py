"""Shared, isolated test database for buyer analytics."""

import os
from pathlib import Path
from uuid import uuid4
import pytest


@pytest.fixture
def disposable_buyer(monkeypatch, request):
    """Only create and remove a unique sibling of the dedicated SQL test DB."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    dsn = os.environ.get("RTBCAT_SQL_TEST_DSN")
    if not dsn:
        pytest.skip("Use the dedicated rtbcat_query_tests PostgreSQL service")
    from scripts.postgres_migrate import run_migrations

    dbname = "test_agent_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.info.dbname == "rtbcat_query_tests"
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
        try:
            scoped = make_conninfo(dsn, dbname=dbname)
            monkeypatch.setenv("POSTGRES_DSN", scoped)
            monkeypatch.setenv("POSTGRES_SERVING_DSN", scoped)
            if getattr(request, "param", None) == "before_079":
                from scripts import postgres_migrate

                with monkeypatch.context() as legacy:
                    files = postgres_migrate.get_pending_migrations()
                    legacy.setattr(
                        postgres_migrate,
                        "get_pending_migrations",
                        lambda: [
                            (version, path)
                            for version, path in files
                            if version[:3] < "079"
                        ],
                    )
                    assert run_migrations()[1] == 0
            else:
                assert run_migrations()[1] == 0
            with psycopg.connect(scoped) as c:
                c.execute(
                    (
                        Path(__file__).parent / "fixtures" / "agent_review.sql"
                    ).read_text()
                )
            yield scoped
        finally:
            root.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(dbname)))
