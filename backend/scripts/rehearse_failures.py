"""Exercise outages only in a token-verified, loopback Compose rehearsal."""

import argparse
import hashlib
import hmac
import json
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep, time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from scripts.seed_load_rehearsal import verify_target
from scripts.simulate_investigation import fictional_transaction


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True, timeout=35).stdout


def await_condition(check, seconds=35):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        try:
            if outcome := check():
                return outcome
        except httpx.HTTPError:
            pass
        sleep(.4)
    raise RuntimeError("Rehearsal did not return to its expected state")


@contextmanager
def stopped(project, service):
    name = f"{project}-{service}-1"
    docker("stop", "-t", "5", name)
    try:
        yield
    finally:
        docker("start", name)


def check_dashboard_services(settings, trace_id, container, grafana_secret):
    search = """import sys, urllib.request
with urllib.request.urlopen('http://tempo:3200/api/traces/' + sys.argv[1], timeout=3) as response:
    print(response.read().decode())
"""
    def trace():
        try:
            data = docker("exec", container, "python", "-c", search, trace_id)
        except subprocess.CalledProcessError:
            return False
        return all(name in data for name in ("http.request", "outbox.publish", "worker.task"))

    assert await_condition(trace)
    with httpx.Client(trust_env=False, timeout=4) as client:
        observed = client.get("http://127.0.0.1:19090/api/v1/query", params={"query": 'up{job="sentinel"}'})
        observed.raise_for_status()
        assert any(row["value"][1] == "1" for row in observed.json()["data"]["result"])
        if grafana_secret:
            credentials = ("admin", grafana_secret.read_text().strip())
            dashboards = client.get("http://127.0.0.1:13000/api/search", params={"type": "dash-db"}, auth=credentials)
            dashboards.raise_for_status()
            expected = {"api", "database", "redis", "celery", "scoring", "investigations", "infrastructure"}
            deployed = {item["uid"] for item in dashboards.json()}
            assert {"sentinel-" + name for name in expected} <= deployed
    return True


def rehearse(settings, project, grafana_secret):
    host = settings["host"]
    verify_target(host, settings["ops_token"], settings["rehearsal"])
    container = f"{project}-api-1"
    port = urlsplit(host).port
    if f"127.0.0.1:{port}" not in docker("port", container, "8000/tcp").splitlines():
        raise ValueError("The Compose project does not serve the verified loopback API")
    auth = {"Authorization": "Bearer " + settings["ops_token"]}
    service = {"Authorization": "Bearer " + settings["users"][-1]["key"]}
    results = {}
    with httpx.Client(base_url=host, timeout=9, trust_env=False, follow_redirects=False) as client:
        def ready():
            return client.get("/ops/readiness", headers=auth).status_code == 200

        def fixture(prefix):
            return fictional_transaction(prefix + "-" + uuid4().hex)

        def submit(trace_id):
            tx = fixture("RECOVERY")
            response = client.post("/api/v1/ingestion/batch/async", json={"transactions": [tx]},
                                   headers={**service, "Idempotency-Key": uuid4().hex,
                                            "traceparent": "00-" + trace_id + "-" + "a" * 16 + "-01"})
            assert response.status_code == 202
            return response.json()["job_id"], tx

        def completed(job):
            response = client.get("/api/v1/jobs/" + job, headers=service)
            response.raise_for_status()
            if response.json()["status"] == "SUCCEEDED":
                return response.json()
            return None

        trace_id = uuid4().hex
        with stopped(project, "dispatcher"), stopped(project, "worker"):
            job, tx = submit(trace_id)
            assert client.get("/api/v1/jobs/" + job, headers=service).json()["status"] == "PENDING"
            docker("restart", "-t", "8", container)
            await_condition(lambda: client.get("/api/v1/system/health").status_code == 200)
        await_condition(ready)
        recovered = await_condition(lambda: completed(job))
        retry = client.post("/api/v1/ingestion/transactions", json=tx, headers=service).raise_for_status()
        assert retry.json() == recovered["results"][0]["score"]
        results["pending_job_survived_api_dispatcher_and_worker_restart"] = True
        results["prometheus_grafana_tempo_and_distributed_trace"] = check_dashboard_services(
            settings, trace_id, container, grafana_secret,
        )

        stamp = str(int(time()))
        event = {"source_id": "fictional", "event_type": "transaction.submitted", "event_id": uuid4().hex,
                 "transaction": fixture("WEBHOOK")}
        body = json.dumps(event, separators=(",", ":")).encode()
        digest = hmac.new(bytes.fromhex(settings["webhook_secret"]), f"v1\n{stamp}\nfictional\n".encode() + body,
                          hashlib.sha256).hexdigest()
        headers = {"Content-Type": "application/json", "X-Sentinel-Timestamp": stamp,
                   "X-Sentinel-Source": "fictional", "X-Sentinel-Signature": "sha256=" + digest}
        first, second = (client.post("/api/v1/webhooks/transactions", content=body, headers=headers).raise_for_status().json()
                         for _ in range(2))
        assert not first["duplicate"] and second["duplicate"] and first["score"] == second["score"]
        results["signed_webhook_replay_preserved_one_committed_score"] = True

        with stopped(project, "postgres"):
            assert client.get("/api/v1/system/health").status_code == 200
            assert client.get("/ops/readiness", headers=auth).status_code == 503
        await_condition(ready)
        assert completed(job)["results"] == recovered["results"]
        results["postgres_outage_readiness_and_recovery"] = True

        with stopped(project, "redis-quota"):
            rejected = client.post("/api/v1/ingestion/transactions", json=fixture("QUOTA"), headers=service)
            assert rejected.status_code == 503 and client.get("/ops/readiness", headers=auth).status_code == 503
        await_condition(ready)
        results["redis_outage_failed_closed_and_recovered"] = True

        with stopped(project, "collector"):
            response = client.post("/api/v1/ingestion/transactions", json=fixture("NO-COLLECTOR"), headers=service)
            assert response.status_code == 200 and ready()
        results["collector_outage_left_scoring_available"] = True
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--compose-project", required=True)
    parser.add_argument("--grafana-password-file", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"sentinel-p10-[a-z0-9-]{1,32}", args.compose_project):
        parser.error("Use the deliberately isolated Phase 10 Compose project")
    settings = json.loads(args.fixtures.read_text())
    print(json.dumps(rehearse(settings, args.compose_project, args.grafana_password_file), indent=2))


if __name__ == "__main__":
    main()
