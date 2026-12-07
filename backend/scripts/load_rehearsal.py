"""Bounded Locust runner for the private disposable Sentinel Compose service."""

from locust import HttpUser, between, task
from locust.env import Environment
from locust.stats import StatsEntry
from gevent import sleep, spawn

import argparse
import hashlib
import hmac
import json
import random
import re
import subprocess
from collections import Counter, deque
from itertools import count
from pathlib import Path
from time import monotonic, time
from uuid import uuid4

from scripts.seed_load_rehearsal import verify_target
from scripts.simulate_investigation import fictional_transaction

WORKLOADS = ("transaction_read", "score", "batch", "async", "job_status", "webhook", "case_read", "case_action")
WEIGHTS = (26, 16, 10, 10, 10, 8, 14, 6)


class SentinelUser(HttpUser):
    wait_time = between(.15, .4)

    def on_start(self):
        config = self.environment
        self.client.trust_env = False
        self.actor = config.fixtures[next(config.actor_index)]
        self.pending = deque()
        self.headers = {"Authorization": "Bearer " + self.actor["key"]}
        self.case = None
        self.sequence = 0
        login = {"username": self.actor["username"], "password": self.actor["password"]}
        response = self.client.post("/api/v1/auth/login", json=login, timeout=5, allow_redirects=False, name="setup login")
        response.raise_for_status()
        csrf = self.client.get("/api/v1/auth/csrf", timeout=5, allow_redirects=False, name="setup CSRF")
        csrf.raise_for_status()
        self.csrf = {"X-CSRF-Token": csrf.json()["csrf_token"]}

    def send(self, method, path, *, name, expected, conflict=False, **kwargs):
        counters = self.environment.observations
        with self.client.request(method, "/api/v1" + path, name=name, catch_response=True, timeout=10,
                                 allow_redirects=False, **kwargs) as response:
            code = response.status_code
            if code == 429 or (code == 409 and conflict):
                counters[f"expected_{code}"] += 1
                response.success()
                return None
            if code != expected:
                counters["unexpected"] += 1
                response.failure(f"unexpected HTTP {code}")
                return None
            counters[f"HTTP_{code}"] += 1
            return response.json()

    def new_item(self):
        identifier = "LOAD-" + uuid4().hex
        row = fictional_transaction(identifier)
        # Avoid putting every fictional record under the same merchant.
        row["merchant_id"] = self.actor["username"].split("@")[0]
        return row

    def _submit_async(self):
        if len(self.pending) >= 4:
            return self._poll()
        accepted = self.send("POST", "/ingestion/batch/async", name="accept async batch", expected=202,
                             headers={**self.headers, "Idempotency-Key": uuid4().hex},
                             json={"transactions": [self.new_item(), self.new_item()]})
        if accepted:
            self.pending.append((accepted["job_id"], monotonic()))

    def _poll(self):
        if not self.pending:
            return self._submit_async()
        key, accepted = self.pending.popleft()
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("Invalid rehearsal job ID")
        job = self.send("GET", "/jobs/" + key, name="job status", expected=200, headers=self.headers)
        if job is None or job["status"] in {"PENDING", "RUNNING", "RETRYING"}:
            self.pending.append((key, accepted))
            return
        self.environment.observations["transactions_completed"] += job["progress"]["succeeded"]
        self.environment.observations["jobs_completed"] += 1
        if job["status"] != "SUCCEEDED":
            self.environment.observations["unexpected_job_outcomes"] += 1
        self.environment.events.request.fire(request_type="JOB", name="async observed completion",
                                             response_time=(monotonic() - accepted) * 1000, response_length=0,
                                             exception=None, context={})

    def _case_action(self):
        path = "/cases/" + self.actor["case_id"]
        if self.case is None:
            self.case = self.send("GET", path, name="case detail", expected=200)
        if self.case is not None:
            command = {"expected_version": self.case["version"]}
            if self.case["status"] == "ASSIGNED":
                command.update(action="start", rationale="Start the fictional investigation.")
            else:
                command.update(action="add_note", content="Fictional load rehearsal observation.")
            self.case = self.send("POST", path + "/actions", name=f"case {command['action']}", expected=200,
                                  json=command, headers=self.csrf)

    @task
    def run_workload(self):
        job = self.environment.workload
        if job == "mixed":
            job = random.choices(WORKLOADS, WEIGHTS, k=1)[0]
        self.sequence += 1
        counters = self.environment.observations
        match job:
            case "transaction_read":
                self.send("GET", "/transactions/" + self.actor["transaction_id"], name="transaction detail", expected=200)
            case "score":
                row = self.new_item()
                conflict = self.sequence % 15 == 0
                if conflict:
                    row["transaction_id"] = self.actor["transaction_id"]
                saved = self.send("POST", "/ingestion/transactions", name="single score", expected=200,
                                  json=row, headers=self.headers, conflict=conflict)
                counters["transactions_completed"] += int(saved is not None)
            case "batch":
                scored = self.send("POST", "/ingestion/batch", name="synchronous batch", expected=200,
                                   json={"transactions": [self.new_item(), self.new_item()]}, headers=self.headers)
                if scored:
                    for item in scored["results"]:
                        counters["transactions_completed" if item["status"] == 200 else "unexpected_batch_items"] += 1
            case "async":
                if self.pending:
                    self._poll()
                else:
                    self._submit_async()
            case "job_status":
                self._poll()
            case "webhook":
                source, timestamp = "fictional", str(int(time()))
                event = {"source_id": source, "event_id": uuid4().hex, "event_type": "transaction.submitted",
                         "transaction": self.new_item()}
                payload = json.dumps(event, separators=(",", ":")).encode()
                signature = hmac.new(self.environment.webhook,
                                     f"v1\n{timestamp}\n{source}\n".encode() + payload, hashlib.sha256).hexdigest()
                headers = {"Content-Type": "application/json", "X-Sentinel-Source": source,
                           "X-Sentinel-Timestamp": timestamp, "X-Sentinel-Signature": "sha256=" + signature}
                result = self.send("POST", "/webhooks/transactions", name="signed webhook", expected=200,
                                   data=payload, headers=headers)
                counters["transactions_completed"] += int(result is not None and not result["duplicate"])
            case "case_read":
                self.send("GET", "/cases/" + self.actor["case_id"], name="case detail", expected=200)
            case "case_action":
                self._case_action()


def resources(project, settings, samples, done):
    import requests

    session = requests.Session()
    session.trust_env = False
    while not done[0]:
        sample = {}
        try:
            result = session.get(settings["host"] + "/ops/metrics",
                                 headers={"Authorization": "Bearer " + settings["ops_token"]}, timeout=4)
            result.raise_for_status()
            prefixes = ("sentinel_db_pool_checked_out ", "sentinel_outbox_pending ",
                        "sentinel_oldest_pending_job_seconds ", "sentinel_jobs_snapshot{", "sentinel_redis_used_bytes{")
            sample["metrics"] = [line for line in result.text.splitlines() if line.startswith(prefixes)]
            if project:
                names = subprocess.check_output(["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
                                                 "--format", "{{.Names}}"], text=True, timeout=4).splitlines()
                if names:
                    stats = subprocess.check_output(["docker", "stats", "--no-stream", "--format",
                                                     "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *names], text=True, timeout=8)
                    sample["containers"] = stats.splitlines()
        except (requests.RequestException, subprocess.SubprocessError, OSError):
            sample["measurement_error"] = True
        samples.append(sample)
        sleep(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--users", type=int, choices=(1, 10, 25, 50, 100), required=True)
    parser.add_argument("--warmup", type=int, default=8)
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--workload", choices=(*WORKLOADS, "mixed"), default="mixed")
    parser.add_argument("--compose-project")
    args = parser.parse_args()
    if not 4 <= args.warmup <= 120 or not 5 <= args.seconds <= 300:
        parser.error("Use a bounded 4–120s warm-up and 5–300s steady window")
    if args.compose_project and not re.fullmatch(r"sentinel-p10-[a-z0-9-]{1,32}", args.compose_project):
        parser.error("Provide the isolated Phase 10 Compose project")
    settings = json.loads(args.fixtures.read_text())
    verify_target(settings["host"], settings["ops_token"], settings["rehearsal"])
    if len(settings["users"]) < args.users:
        parser.error("Provision at least one distinct fixture identity per user")
    environment = Environment(user_classes=[SentinelUser], host=settings["host"])
    environment.fixtures = settings["users"]
    environment.actor_index = count()
    environment.observations = Counter()
    environment.workload = args.workload
    environment.webhook = bytes.fromhex(settings["webhook_secret"])
    runner = environment.create_local_runner()
    runner.start(args.users, spawn_rate=min(10, args.users))
    sleep(args.warmup)
    environment.stats.reset_all()
    environment.observations.clear()
    samples, done = [], [False]
    sampler = spawn(resources, args.compose_project, settings, samples, done)
    start = monotonic()
    sleep(args.seconds)
    elapsed = monotonic() - start
    done[0] = True
    runner.quit()
    sampler.join(timeout=10)

    def stats(entry):
        return {"count": entry.num_requests, "errors": entry.num_failures, "median_ms": entry.median_response_time,
                "p95_ms": entry.get_response_time_percentile(.95), "p99_ms": entry.get_response_time_percentile(.99),
                "max_ms": round(entry.max_response_time, 2)}
    total = StatsEntry(environment.stats, "HTTP only", "", use_response_times_cache=False)
    operations = {}
    for (name, method), entry in environment.stats.entries.items():
        if entry.num_requests:
            operations[name] = stats(entry)
            if method != "JOB":
                total.extend(entry)
    print(json.dumps({"users": args.users, "workload": args.workload, "warmup_seconds": args.warmup, "seconds": round(elapsed, 2),
                      "http": stats(total), "http_requests_per_second": round(total.num_requests / elapsed, 2),
                      "transactions_per_second": round(environment.observations["transactions_completed"] / elapsed, 2),
                      "outcomes": dict(environment.observations), "operations": operations, "resources": samples}, indent=2))
    return int(bool(total.num_failures or runner.exceptions))


if __name__ == "__main__":
    raise SystemExit(main())
