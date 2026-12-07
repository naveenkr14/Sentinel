"""Atomic Redis admission policies. A configured outage fails closed."""

import hmac
import json
import os
from uuid import uuid4

from fastapi import HTTPException

from app import config
from app.infrastructure import redis_support as redis
from app.infrastructure import telemetry

_FIXED_WINDOW = """
local retry = 0
for i, key in ipairs(KEYS) do
    local used = tonumber(redis.call('GET', key) or '0')
    if used + tonumber(ARGV[i * 2]) > tonumber(ARGV[i * 2 - 1]) then
        retry = math.max(retry, redis.call('PTTL', key), 1)
    end
end
if retry > 0 then return retry end
for i, key in ipairs(KEYS) do
    local cost = tonumber(ARGV[i * 2])
    local used = redis.call('INCRBY', key, cost)
    if used == cost then redis.call('PEXPIRE', key, ARGV[#ARGV]) end
end
return 0
"""

_LOGIN_RESERVE = """
local stamp = redis.call('TIME')
local now = tonumber(stamp[1]) * 1000 + math.floor(tonumber(stamp[2]) / 1000)
local ttl = tonumber(ARGV[2])
for i = 1, 4 do redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now - ttl) end
for i = 1, 3 do
    if redis.call('ZCARD', KEYS[i]) >= tonumber(ARGV[i + 2]) then return 0 end
end
for i = 1, 3 do
    redis.call('ZADD', KEYS[i], now, ARGV[1])
    redis.call('PEXPIRE', KEYS[i], ttl)
end
return 1
"""

_LOGIN_FINISH = """
if ARGV[2] == 'yes' then
    for i = 1, 3 do redis.call('ZREM', KEYS[i], ARGV[1]) end
    for _, token in ipairs(redis.call('ZRANGE', KEYS[4], 0, -1)) do
        redis.call('ZREM', KEYS[1], token)
    end
    redis.call('DEL', KEYS[4])
else
    local started = redis.call('ZSCORE', KEYS[1], ARGV[1])
    local ttl = redis.call('PTTL', KEYS[1])
    if started and ttl > 0 then
        redis.call('ZADD', KEYS[4], started, ARGV[1])
        redis.call('PEXPIRE', KEYS[4], ttl)
    end
end
return 1
"""


def enabled():
    return redis.enabled("SENTINEL_ENABLE_REDIS_QUOTA")


def _eval(script, keys, *args):
    try:
        return redis.call("quota", "eval", script, len(keys), *keys, *args)
    except redis.RedisUnavailable:
        raise HTTPException(503, "Request quota unavailable") from None


def _key(kind, *identity):
    secret = os.getenv("SENTINEL_QUOTA_KEY_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Request quota unavailable")
    try:
        prefix = redis.namespace()
    except redis.RedisUnavailable:
        raise HTTPException(503, "Request quota unavailable") from None
    tag = hmac.digest(secret.encode(), json.dumps(identity).encode(), "sha256").hex()
    return f"{prefix}:quota:v1:{kind}:{tag}"


def reserve_login(address, username):
    pair = _key("login-pair", address, username)
    keys = (pair, _key("login-account", username), _key("login-address", address), pair + ":failed")
    token = uuid4().hex
    limit = config.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
    ttl = config.LOGIN_RATE_LIMIT_WINDOW_SECONDS * 1000
    if _eval(_LOGIN_RESERVE, keys, token, ttl, limit, limit * 4, limit * 10):
        return keys, token
    telemetry.count("redis", "rate_limited")
    return None


def finish_login(attempt, *, success):
    keys, token = attempt
    _eval(_LOGIN_FINISH, keys, token, "yes" if success else "no")


# Separate endpoint limits plus a shared scoring-item ceiling across service endpoints.
_LIMITS = {"transaction": 60, "batch": 20, "async-batch": 20, "job-read": 120, "webhook": 60}


def enforce(endpoint, identity, *, items=0):
    if not enabled():
        return
    keys = [_key(endpoint, identity)]
    limits = [_LIMITS[endpoint], 1]
    if items:
        keys.append(_key("webhook-items" if endpoint == "webhook" else "service-items", identity))
        limits.extend((300, items))
    blocked_ms = _eval(_FIXED_WINDOW, keys, *limits, 60_000)
    if blocked_ms:
        telemetry.count("redis", "rate_limited")
        raise HTTPException(429, "Request quota exceeded", headers={"Retry-After": str((blocked_ms + 999) // 1000)})
