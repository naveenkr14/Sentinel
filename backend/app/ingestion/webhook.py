"""Verify a timestamped HMAC over the request bytes before interpreting JSON."""

import hashlib
import hmac
import json
import re
from functools import lru_cache
from time import time

from fastapi import HTTPException

from app import config
from app.infrastructure import telemetry
from app.ingestion.processing import Receipt

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}")
HEX_KEY = re.compile(r"[0-9a-fA-F]{64}")
SIGNATURE = re.compile(r"sha256=[0-9a-f]{64}")
TIMESTAMP = re.compile(r"[1-9][0-9]{0,11}")
FRESHNESS_SECONDS = 300


def signed_message(source: str, timestamp: str, body: bytes) -> bytes:
    return f"v1\n{timestamp}\n{source}\n".encode("ascii") + body


@lru_cache(maxsize=1)
def _keys(raw):
    try:
        items = json.loads(raw, object_pairs_hook=_unique_keys)
        if not isinstance(items, dict) or len(items) > 100:
            raise ValueError
        if any(not IDENTIFIER.fullmatch(source) or not isinstance(key, str) or not HEX_KEY.fullmatch(key)
               for source, key in items.items()):
            raise ValueError
        return {source: bytes.fromhex(key) for source, key in items.items()}
    except (ValueError, RecursionError):
        raise HTTPException(503, "Webhook verification unavailable") from None


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON number")


def parse_json(body):
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid JSON body") from None


@telemetry.tracked("auth", "webhook")
def verify(source, stamp, signature, body):
    if (not IDENTIFIER.fullmatch(source) or not TIMESTAMP.fullmatch(stamp) or not SIGNATURE.fullmatch(signature)
            or abs(int(time()) - int(stamp)) > FRESHNESS_SECONDS):
        raise HTTPException(401, "Invalid webhook signature or timestamp")
    secret = _keys(config.WEBHOOK_SECRETS).get(source)
    expected = hmac.digest(secret if secret is not None else bytes(32), signed_message(source, stamp, body), "sha256")
    if not hmac.compare_digest(expected, bytes.fromhex(signature[7:])) or secret is None:
        raise HTTPException(401, "Invalid webhook signature or timestamp")


def parse_event(source, body):
    envelope = parse_json(body)
    if not isinstance(envelope, dict) or envelope.keys() != {"event_id", "event_type", "source_id", "transaction"}:
        raise HTTPException(422, "Invalid webhook event envelope")
    event_id = envelope["event_id"]
    if not isinstance(event_id, str) or not IDENTIFIER.fullmatch(event_id):
        raise HTTPException(422, "Invalid webhook event identifier")
    if envelope["source_id"] != source or envelope["event_type"] != "transaction.submitted":
        raise HTTPException(422, "Invalid webhook source or event type")
    return Receipt(source, event_id, hashlib.sha256(body).hexdigest()), envelope["transaction"]
