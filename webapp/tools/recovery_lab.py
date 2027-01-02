"""Isolated queue fairness, client replay and app restart checks for load_lab."""
import secrets
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from webapp.tools.mock_lab import ORIGIN, check, isolate, lab_worker, login, mock_server


def burst(fn):
    gate = threading.Barrier(8)
    def once(_):
        gate.wait(20)
        return fn()
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(once, range(8)))


def run():
    import httpx
    from fastapi.testclient import TestClient
    from webapp.backend import credits, worker
    from webapp.backend.generation_settings import GenerationSettings
    from webapp.backend.main import create_app
    from webapp.backend.settings import WebSettings

    key, password = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="banana-restart-"))) / "web"
        port, calls = stack.enter_context(mock_server((2, 2), key))
        web = WebSettings(root, cookie_secure=False, allowed_origins=(ORIGIN["Origin"],))
        config = GenerationSettings(base_url=f"http://127.0.0.1:{port}/v1", api_key=key, model="mock-success")
        stack.enter_context(patch.object(worker, "_child_run", partial(lab_worker, root, port, key)))
        body = {"mode": "text_to_image", "prompt": "synthetic"}
        users = {}

        def submit(name, request_id=None):
            uid, client, headers = users[name]
            return client.post("/api/jobs", headers={**headers, "Idempotency-Key": request_id or str(uuid4())},
                               json=body)

        # Close the first application with one request in flight.
        app = create_app(web, root / "none", password, config)
        with TestClient(app) as admin:
            ah = login(admin, "admin", password)
            for name in ("early", "later", "interrupted", "expired"):
                uid = admin.post("/api/admin/users", headers=ah,
                                 json={"username": name, "password": password}).json()["user"]["id"]
                client = stack.enter_context(httpx.Client(transport=admin._transport, base_url=ORIGIN["Origin"]))
                users[name] = uid, client, login(client, name, password)
            marker = str(uuid4())
            replies = burst(lambda: submit("interrupted", marker))
            check(len({r.json()["job"]["id"] for r in replies}) == 1, "Idempotency")
            deadline = time.monotonic() + 35
            while calls.value == 0:
                check(time.monotonic() < deadline, "No dispatch")
                time.sleep(.025)
        check(calls.value == 1, "Repeated dispatch")

        # Reopen the same disposable DB without a consumer to seed an abandoned lease and queued work.
        app = create_app(web, root / "none", password, config, start_worker=False)
        with TestClient(app) as admin:
            ah = login(admin, "admin", password)
            for name, (uid, _, _) in users.items():
                client = stack.enter_context(httpx.Client(transport=admin._transport, base_url=ORIGIN["Origin"]))
                users[name] = uid, client, login(client, name, password)
            check(submit("interrupted", marker).json()["job"]["error_code"] == "worker_stopped", "Stop state")
            jobs = app.state.jobs
            submit("expired").raise_for_status()
            stale = jobs.claim()
            check(jobs.dispatch_once(stale), "Lease setup")
            first = burst(lambda: submit("early"))
            check(Counter(r.status_code for r in first) == {202: 5, 429: 3}, "Active constraint")
            admin.patch("/api/admin/credits/price", headers=ah, json={"amount_cny": "20.00"}).raise_for_status()
            later = burst(lambda: submit("later"))
            check(Counter(r.status_code for r in later) == {202: 1, 402: 7}, "Insufficient funds")
            for name, amount in (("early","18.00"), ("later","0.00"), ("expired","19.60")):
                check(credits.wallet(jobs.db, users[name][0])["available_cny"] == amount, "Incorrect reservation")
            with jobs.db.transaction() as conn:
                conn.execute("UPDATE generation_jobs SET deadline=1 WHERE id=?", (stale["id"],))
                ordered = [r[0] for r in conn.execute(
                    "SELECT id FROM generation_jobs WHERE owner_id=? ORDER BY created_at,rowid", (users["early"][0],))]

        app = create_app(web, root / "none", password, config)
        with TestClient(app) as admin:
            login(admin, "admin", password)
            jobs = app.state.jobs
            check(not jobs.dispatch_once(stale), "Stale worker accepted")
            deadline = time.monotonic()+140
            overlap = False
            while True:
                with jobs.db.connection() as conn:
                    rows = conn.execute("SELECT * FROM generation_jobs ORDER BY started_at,rowid").fetchall()
                active = [r["owner_id"] for r in rows if r["status"] == "running"]
                check(len(set(active)) == len(active), "Parallel jobs for same user")
                overlap |= len(active) == 2
                if all(r["status"] not in ("queued","running") for r in rows):
                    break
                check(time.monotonic() < deadline, "Queue stalled")
                time.sleep(.1)
            check(overlap and calls.value == 7, "No overlap or duplicate dispatch")
            successes = [r for r in rows if r["status"] == "succeeded"]
            check(len(successes) == 6 and successes[1]["owner_id"] == users["later"][0], "Queue starvation")
            check([r["id"] for r in successes if r["owner_id"] == users["early"][0]] == ordered, "FIFO")
            logs = admin.get("/api/admin/generation-errors").json()["items"]
            check(sorted(r["error_code"] for r in logs) == ["job_timeout","worker_stopped"], "Recovery log")
            for name, amount in (("early","18.00"), ("later","0.00"), ("expired","20.00"), ("interrupted","20.00")):
                uid = users[name][0]
                wallet = credits.wallet(jobs.db, uid)
                check(wallet["available_cny"] == wallet["cny"] == amount and
                      credits.ledger(jobs.db, uid)["reconciliation"]["balanced"], "Reconciliation")
            check(ordered[0] == successes[0]["id"], "First job")
            print("PASS: 8 duplicate requests, 5+3 queue, 1+7 funds, FIFO, overlap, restart, expired lease, 7 mock calls")


if __name__ == "__main__":
    isolate()
    run()
