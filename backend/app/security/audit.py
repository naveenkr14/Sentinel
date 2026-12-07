"""Best-effort audit for rejected actions, outside any failed write transaction."""

import logging
from collections import OrderedDict
from threading import Lock
from time import time

from app import storage
from app.models import db as sqlite
from app.security.persistence import demo_mode, security_write

logger = logging.getLogger("sentinel.security")
_samples = OrderedDict()
_sample_lock = Lock()


def _sample(event_type, service_id):
    store = storage.active_store()
    key = (event_type, service_id, sqlite.DATABASE_PATH if store is sqlite else id(store.engine))
    minute = int(time()) // 60
    with _sample_lock:
        if _samples.get(key) == minute:
            return False
        _samples[key] = minute
        _samples.move_to_end(key)
        if len(_samples) > 64:
            _samples.popitem(last=False)
        return True


def record_rejection(event_type, *, actor_id=None, request_id=None, service_id=None, details=None, result="DENIED"):
    if demo_mode():
        return
    try:
        if not _sample(event_type, service_id):
            return
        with security_write() as transaction:
            transaction.event(event_type, result=result, actor_id=actor_id, request_id=request_id, sampled=True,
                              service_id=service_id, details=details)
    except storage.DatabaseError:
        logger.warning("security_audit_unavailable event=%s request_id=%s", event_type, request_id)
