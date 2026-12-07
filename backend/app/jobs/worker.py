"""Operate the dedicated Celery worker, outbox dispatcher, or health check."""

import argparse
import logging
import signal
import socket
import ssl
from threading import Event
from time import time

from celery import Celery, signals
from celery.exceptions import SoftTimeLimitExceeded

from app import storage
from app.infrastructure import redis_support, telemetry
from app.jobs import outbox, store

logger = logging.getLogger("sentinel.jobs")
TASK = "sentinel.process_background_job"
WORKER = f"sentinel@{socket.gethostname()}"


def create_app():
    broker = redis_support.url("broker")
    namespace = redis_support.namespace()
    queue = namespace.replace(":", ".") + ".jobs"
    celery = Celery("sentinel_jobs", broker=broker)
    celery.conf.update(
        task_default_queue=queue, task_routes={TASK: {"queue": queue}},
        task_serializer="json", accept_content=["json"], task_ignore_result=True,
        task_acks_late=True, task_acks_on_failure_or_timeout=True, task_reject_on_worker_lost=True,
        worker_hijack_root_logger=not telemetry.enabled(),
        task_soft_time_limit=75, task_time_limit=90, worker_prefetch_multiplier=1,
        worker_cancel_long_running_tasks_on_connection_loss=True,
        worker_soft_shutdown_timeout=10, broker_connection_retry_on_startup=True,
        broker_connection_max_retries=12, broker_connection_timeout=3, broker_pool_limit=2,
        broker_use_ssl={"ssl_cert_reqs": ssl.CERT_REQUIRED} if broker.startswith("rediss:") else False,
        broker_transport_options={"visibility_timeout": 180, "global_keyprefix": namespace + ":broker:",
                                  "socket_connect_timeout": 3, "socket_timeout": 3, "max_connections": 4,
                                  "retry_on_timeout": False},
    )

    @celery.task(name=TASK, bind=True)
    def run_job(task, identifier):
        from app.jobs.work import execute

        correlation = telemetry.CONTEXT.set(identifier)
        headers = task.request.headers or {}
        try:
            with telemetry.trace("worker.task", parent=headers.get("traceparent")), telemetry.operation("jobs", "execute"):
                execute(identifier, timeout_error=SoftTimeLimitExceeded)
            telemetry.log("job_execute", job_id=identifier)
        except storage.DatabaseError:
            logger.warning("job_database_unavailable job_id=%s", identifier)
            telemetry.log("job_execute", job_id=identifier, error_category="database_unavailable")
        finally:
            telemetry.CONTEXT.reset(correlation)

    return celery


@signals.worker_process_init.connect
def reset_child_pool(**_):
    storage.dispose(close=False)
    telemetry.configure_tracing()


@signals.worker_process_shutdown.connect
def close_child_pool(**_):
    storage.dispose()
    telemetry.close()


@signals.heartbeat_sent.connect
def observe_heartbeat(**_):
    telemetry.metric("worker", "set", time())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("worker", "dispatch", "dispatch-once", "health"))
    parser.add_argument("--concurrency", type=int, choices=(1, 2, 3, 4), default=1)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    telemetry.configure("worker" if args.action in {"worker", "health"} else "dispatcher")
    if args.action in {"dispatch", "dispatch-once"}:
        telemetry.configure_tracing()
    store.require_enabled()
    storage.init_db()
    celery = create_app()
    try:
        if args.action == "health":
            replies = celery.control.inspect(destination=[WORKER], timeout=2).ping()
            return 0 if replies and replies.get(WORKER, {}).get("ok") == "pong" else 1
        if args.action == "worker":
            storage.dispose()
            celery.worker_main(["worker", "--pool=prefork", f"--concurrency={args.concurrency}",
                                f"--hostname={WORKER}", "--loglevel=INFO"])
            return 0

        def publish(identifier):
            parent = telemetry.outgoing_parent()
            celery.send_task(TASK, args=[identifier], retry=False, headers={"traceparent": parent} if parent else None)

        if args.action == "dispatch-once":
            counts = outbox.dispatch(publish)
            logger.info("outbox_dispatch %s", counts)
            return int(bool(counts["failed"]))
        stopping = Event()
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stopping.set())
        while not stopping.is_set():
            try:
                counts = outbox.dispatch(publish)
                if any(counts.values()):
                    logger.info("outbox_dispatch %s", counts)
            except storage.DatabaseError:
                logger.warning("outbox_database_unavailable")
            stopping.wait(0.5)
        return 0
    finally:
        celery.close()
        storage.dispose()
        telemetry.close()


if __name__ == "__main__":
    raise SystemExit(main())
