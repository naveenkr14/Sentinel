"""Explicit migrations for the PostgreSQL backend."""

from alembic import context

from app.config import DATABASE_URL
from app.storage.postgres import make_engine, postgres_url

VERSION_TABLE = "sentinel_alembic_version"


def run(connection):
    context.configure(connection=connection, version_table=VERSION_TABLE, version_table_schema="public")
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(url=postgres_url(DATABASE_URL), version_table=VERSION_TABLE,
                      version_table_schema="public", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    supplied = context.config.attributes.get("connection")
    if supplied is not None:
        run(supplied)
    else:
        engine = make_engine(DATABASE_URL)
        try:
            with engine.connect() as connection:
                run(connection)
        finally:
            engine.dispose()
