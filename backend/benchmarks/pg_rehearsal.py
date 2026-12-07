"""Disposable database helper for integration tests and benchmarks."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.storage.postgres import make_engine, postgres_url


def alembic_run(engine, operation, revision):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        operation(config, revision)


@contextmanager
def disposable_database(raw_url, *, upgrade=True):
    url = postgres_url(raw_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.query:
        raise ValueError("Rehearsals require an explicit loopback URL without connection overrides")
    admin = make_engine(url)
    name = "sentinel_p5_" + uuid4().hex
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f"CREATE DATABASE {name}"))
        engine = make_engine(url.set(database=name))
        try:
            if upgrade:
                alembic_run(engine, command.upgrade, "head")
            yield url.set(database=name), engine
        finally:
            engine.dispose()
            with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(text(f"DROP DATABASE {name}"))
    finally:
        admin.dispose()
