"""Business-operation facade over the default SQLite and optional PostgreSQL stores."""

from functools import cache, wraps

from app import config
from app.models import db as sqlite
from app.models.db import DatabaseError


@cache
def _postgres(url):
    try:
        from app.storage.postgres import PostgresStore
        return PostgresStore(url)
    except ImportError:
        raise DatabaseError("Install backend/requirements-postgres.txt to select PostgreSQL") from None


def active_store():
    if config.DEMO_DATA or config.HOSTED_DEMO:
        return sqlite
    if config.STORAGE_BACKEND == "sqlite":
        return sqlite
    if config.STORAGE_BACKEND != "postgresql":
        raise DatabaseError("SENTINEL_STORAGE_BACKEND must be sqlite or postgresql")
    return _postgres(config.DATABASE_URL)


def dispose(*, close=True):
    store = active_store()
    if store is not sqlite:
        store.engine.dispose(close=close)


def _dispatch(sqlite_operation):
    @wraps(sqlite_operation)
    def operation(*args, **kwargs):
        return getattr(active_store(), sqlite_operation.__name__)(*args, **kwargs)
    return operation


init_db = _dispatch(sqlite.init_db)
save_transaction = _dispatch(sqlite.save_transaction)
get_transaction = _dispatch(sqlite.get_transaction)
list_transactions = _dispatch(sqlite.list_transactions)
list_merchant_history = _dispatch(sqlite.list_merchant_history)
save_evidence = _dispatch(sqlite.save_evidence)
get_evidence = _dispatch(sqlite.get_evidence)
link_evidence = _dispatch(sqlite.link_evidence)
create_user = _dispatch(sqlite.create_user)
get_user_by_username = _dispatch(sqlite.get_user_by_username)
get_user_by_id = _dispatch(sqlite.get_user_by_id)
update_last_login = _dispatch(sqlite.update_last_login)
create_session = _dispatch(sqlite.create_session)
get_session_with_user = _dispatch(sqlite.get_session_with_user)
touch_session = _dispatch(sqlite.touch_session)
revoke_session = _dispatch(sqlite.revoke_session)
rotate_session = _dispatch(sqlite.rotate_session)
reset_admin_password = _dispatch(sqlite.reset_admin_password)
