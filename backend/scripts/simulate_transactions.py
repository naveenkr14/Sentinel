"""Generate fictional scoring fixtures and submit only to a literal loopback endpoint."""

import argparse
import hmac
import json
import os
import random
import re
from collections import Counter
from datetime import datetime, timedelta
from time import sleep, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def loopback_url(raw):
    parts = urlsplit(raw)
    if (parts.scheme not in ("http", "https") or parts.hostname not in ("127.0.0.1", "::1")
            or parts.username is not None or parts.password is not None or parts.path not in ("", "/")
            or parts.query or parts.fragment or not parts.port):
        raise argparse.ArgumentTypeError("Use a literal loopback HTTP(S) origin with an explicit port")
    return raw.rstrip("/")


def generate(args):
    randomizer = random.Random(args.seed)
    original = None
    merchants = args.merchants.split(",")
    for index in range(args.count):
        elapsed = (index // args.burst_size) * args.burst_interval + (index % args.burst_size)
        item = {
            "transaction_id": f"SYNTHETIC-{args.seed}-{index}",
            "merchant_id": merchants[(index // args.burst_size) % len(merchants)],
            "timestamp": (args.start + timedelta(seconds=elapsed)).isoformat(),
            "amount": round(randomizer.uniform(args.min_amount, args.max_amount), 2),
            "currency": "USD", "is_disputed": False, "Time": float(elapsed),
            **{f"V{feature}": round(randomizer.uniform(-2, 2), 6) for feature in range(1, 29)},
        }
        if original is not None and args.conflict_every and (index + 1) % args.conflict_every == 0:
            item = {**original, "amount": original["amount"] + 1}
        elif original is not None and args.duplicate_every and (index + 1) % args.duplicate_every == 0:
            item = original.copy()
        else:
            original = item.copy()
        if args.invalid_every and (index + 1) % args.invalid_every == 0:
            item.pop("V28")
        yield item


def body_bytes(payload):
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def send(opener, base, path, body, headers):
    request = Request(base + path, data=body, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with opener.open(request, timeout=12) as response:
            message = json.load(response)
            if path.endswith("/batch") and isinstance(message.get("results"), list):
                return [item["status"] for item in message["results"]]
            return [response.status]
    except HTTPError as error:
        return [error.code]


def submit(args, source_items, parser):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    key = os.getenv("SENTINEL_SIM_API_KEY")
    raw_webhook_secret = os.getenv("SENTINEL_SIM_WEBHOOK_SECRET", "")
    if args.mode != "webhook" and not key:
        parser.error("Set SENTINEL_SIM_API_KEY for the chosen ingestion scope")
    if args.mode == "webhook":
        try:
            webhook_secret = bytes.fromhex(raw_webhook_secret)
            if len(webhook_secret) != 32:
                raise ValueError
        except ValueError:
            parser.error("Set SENTINEL_SIM_WEBHOOK_SECRET to a 32-byte hex signing key")
    outcomes = Counter()
    for index in range(0, len(source_items), args.batch_size if args.mode == "batch" else 1):
        if args.mode == "webhook":
            event = {"event_id": f"synthetic-{args.seed}-{index}", "source_id": args.source,
                     "event_type": "transaction.submitted", "transaction": source_items[index]}
            body = body_bytes(event)
            for _ in range(2 if args.webhook_retry else 1):
                stamp = str(int(time()))
                message = f"v1\n{stamp}\n{args.source}\n".encode("ascii") + body
                signature = "sha256=" + hmac.digest(webhook_secret, message, "sha256").hex()
                headers = {"X-Sentinel-Source": args.source, "X-Sentinel-Timestamp": stamp,
                           "X-Sentinel-Signature": signature}
                outcomes.update(send(opener, args.base_url, "/api/v1/webhooks/transactions", body, headers))
                sleep(1 / args.rate)
        else:
            payload = ({"transactions": source_items[index:index + args.batch_size]} if args.mode == "batch"
                       else source_items[index])
            path = "/api/v1/ingestion/batch" if args.mode == "batch" else "/api/v1/ingestion/transactions"
            outcomes.update(send(opener, args.base_url, path, body_bytes(payload), {"Authorization": "Bearer " + key}))
            sleep((len(payload["transactions"]) if args.mode == "batch" else 1) / args.rate)
    return dict(outcomes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", type=loopback_url, default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=("single", "batch", "webhook"), default="single")
    parser.add_argument("--source", default="synthetic")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--merchants", default="synthetic-market,synthetic-travel")
    parser.add_argument("--min-amount", type=float, default=5)
    parser.add_argument("--max-amount", type=float, default=300)
    parser.add_argument("--start", type=datetime.fromisoformat, default="2026-01-01T00:00:00+00:00")
    parser.add_argument("--rate", type=float, default=5, help="Maximum submitted items per second")
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--burst-size", type=int, default=3)
    parser.add_argument("--burst-interval", type=int, default=900, help="Synthetic seconds between bursts")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--duplicate-every", type=int, default=0)
    parser.add_argument("--conflict-every", type=int, default=0)
    parser.add_argument("--invalid-every", type=int, default=0)
    parser.add_argument("--webhook-retry", action="store_true")
    parser.add_argument("--send", action="store_true", help="Submit to the loopback app. Default just prints fictional rows.")
    args = parser.parse_args()
    if not (1 <= args.count <= 10000 and 1 <= args.batch_size <= 100 and 1 <= args.burst_size <= 60
            and 0 < args.rate <= 1000 and 0 <= args.min_amount <= args.max_amount <= 1_000_000
            and args.burst_size <= args.burst_interval <= 86400 and args.start.utcoffset() is not None
            and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.source) and all(args.merchants.split(","))
            and min(args.duplicate_every, args.conflict_every, args.invalid_every) >= 0):
        parser.error("Invalid simulator workload bounds")
    items = list(generate(args))
    try:
        if args.send:
            print(json.dumps({"synthetic": True, "statuses": submit(args, items, parser)}, sort_keys=True))
        else:
            print(json.dumps({"synthetic": True, "transactions": items}, indent=2))
    except URLError:
        parser.exit(1, "Could not connect to the loopback application\n")


if __name__ == "__main__":
    main()
