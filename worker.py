import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from time import sleep
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from tasks import connect, process

LEASE = timedelta(seconds=15)
HEARTBEAT = 5
DEMO_DELAY = int(os.getenv("SCHEDULER_DEMO_DELAY", "0"))
WORKER_ID = f"{socket.gethostname()}-{uuid4().hex[:8]}"
log = logging.getLogger(__name__)


def database_time(connection):
    return connection.execute("SELECT clock_timestamp() AS now").fetchone()["now"]


def claim_task():
    with connect() as connection:
        task = connection.execute(
            """
            SELECT * FROM tasks
            WHERE status = 'queued' AND deadline_at > clock_timestamp()
            ORDER BY priority DESC, deadline_at, created_at, id
            LIMIT 1 FOR UPDATE SKIP LOCKED
            """
        ).fetchone()
        if task is None:
            return None

        now = database_time(connection)
        if now >= task["deadline_at"]:
            transition(connection, task, now, "expired", "deadline", "Дедлайн истёк")
            return None

        attempt = connection.execute(
            """
            INSERT INTO task_attempts (task_id, attempt_no, worker_id, started_at, lease_until)
            SELECT %s, count(*) + 1, %s, %s, %s
            FROM task_attempts WHERE task_id = %s
            RETURNING id
            """,
            (task["id"], WORKER_ID, now, min(now + LEASE, task["deadline_at"]), task["id"]),
        ).fetchone()
        connection.execute(
            "UPDATE tasks SET status = 'running', active_attempt_id = %s WHERE id = %s",
            (attempt["id"], task["id"]),
        )
        return task | {"active_attempt_id": attempt["id"]}


def transition(connection, task, now, status, outcome, reason=None, result=None):
    # Callers hold the task lock before touching its attempt or changing its status.
    if task["active_attempt_id"] is not None:
        connection.execute(
            "UPDATE task_attempts SET finished_at = %s, outcome = %s WHERE id = %s",
            (now, outcome, task["active_attempt_id"]),
        )
    connection.execute(
        """
        UPDATE tasks SET status = %s, active_attempt_id = NULL, result = %s,
                         finished_at = %s, failure_reason = %s
        WHERE id = %s
        """,
        (status, Jsonb(result) if result is not None else None,
         None if status == "queued" else now, reason, task["id"]),
    )


def recover_tasks():
    with connect() as connection:
        candidates = connection.execute(
            """
            SELECT t.id, t.deadline_at, t.active_attempt_id
            FROM tasks t LEFT JOIN task_attempts a ON a.id = t.active_attempt_id
            WHERE (t.status IN ('queued', 'running') AND t.deadline_at <= clock_timestamp())
               OR (t.status = 'running' AND a.lease_until <= clock_timestamp())
            ORDER BY t.id LIMIT 50 FOR UPDATE OF t SKIP LOCKED
            """
        ).fetchall()
        for task in candidates:
            # Read attempt data after acquiring the task lock; a heartbeat may
            # have changed it since the candidate query took its snapshot.
            attempt = None
            if task["active_attempt_id"] is not None:
                attempt = connection.execute(
                    "SELECT lease_until, attempt_no FROM task_attempts WHERE id = %s",
                    (task["active_attempt_id"],),
                ).fetchone()
            now = database_time(connection)
            if now >= task["deadline_at"]:
                transition(connection, task, now, "expired", "deadline", "Дедлайн истёк")
            elif attempt and now >= attempt["lease_until"]:
                if attempt["attempt_no"] < 3:
                    transition(connection, task, now, "queued", "lease_expired")
                else:
                    transition(connection, task, now, "failed", "lease_expired", "Лимит попыток исчерпан")


def update_attempt(task, *, renew=False, result=None, error=None):
    with connect() as connection:
        current = connection.execute(
            "SELECT id, status, deadline_at, active_attempt_id FROM tasks WHERE id = %s FOR UPDATE",
            (task["id"],),
        ).fetchone()
        attempt_id = task["active_attempt_id"]
        if current["status"] != "running" or current["active_attempt_id"] != attempt_id:
            return False

        attempt = connection.execute(
            "SELECT lease_until FROM task_attempts WHERE id = %s", (attempt_id,)
        ).fetchone()
        now = database_time(connection)
        if now >= current["deadline_at"]:
            transition(connection, current, now, "expired", "deadline", "Дедлайн истёк")
            return False
        if now >= attempt["lease_until"]:
            return False
        if renew:
            connection.execute(
                "UPDATE task_attempts SET lease_until = %s WHERE id = %s",
                (min(now + LEASE, current["deadline_at"]), attempt_id),
            )
        elif error:
            transition(connection, current, now, "failed", "error", error)
        else:
            transition(connection, current, now, "succeeded", "succeeded", result=result)
        return True


def process_task(task):
    if DEMO_DELAY:
        sleep(DEMO_DELAY)
    return process(task)


def execute_task(pool, task):
    future = pool.submit(process_task, task)
    while not wait([future], timeout=HEARTBEAT).done:
        if not update_attempt(task, renew=True):
            wait([future])
            return
    try:
        result = future.result()
    except Exception:
        log.exception("Task %s failed", task["id"])
        update_attempt(task, error="Ошибка при обработке текста")
    else:
        update_attempt(task, result=result)


def main():
    logging.basicConfig(level=logging.INFO)
    log.info("Worker %s started", WORKER_ID)
    with ThreadPoolExecutor(max_workers=1) as pool:
        while True:
            try:
                recover_tasks()
                task = claim_task()
                if task is None:
                    sleep(1)
                    continue
                execute_task(pool, task)
            except psycopg.OperationalError:
                log.exception("Database connection failed. Retrying.")
                sleep(1)


if __name__ == "__main__":
    main()
