"""Local load driver. Invoke only through python -m in a disposable interpreter."""
import argparse
import json
import math
import multiprocessing
import secrets
import statistics
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from pathlib import Path
from uuid import uuid4

from webapp.tools.mock_lab import (CASES, EXPECTED, ORIGIN, check, isolate, lab_worker,
                                   login, mock_server, request_body)

clock = time.perf_counter


def summary(values):
    ordered = sorted(values)
    return [round(v, 3) for v in (statistics.mean(values), ordered[math.ceil(len(values)*.95)-1], ordered[-1])]


def emit(**values):
    print(json.dumps(values, sort_keys=True), flush=True)


def child(root, port, key, web, config, job, r2):
    case = json.loads(job["request_json"])["prompt"].split()[0]
    check(case in CASES, "Unknown scenario")
    lab_worker(root, port, key, web, replace(config, model="mock-" + case), job, r2)


def monitor(done, peaks):
    import psutil
    parent = psutil.Process()
    # Use host CPU. Per-PID samples taken at different instants cannot be summed as a peak.
    psutil.cpu_percent()
    while not done.is_set():
        rss = private = processes = 0
        for process in [parent, *parent.children()]:
            try:
                mem = process.memory_info()
            except psutil.Error:
                continue
            processes += 1
            rss += mem.rss
            private += getattr(mem, "private", mem.rss)
        peaks["cpu"] = max(peaks["cpu"], psutil.cpu_percent())
        peaks["rss_mb"] = max(peaks["rss_mb"], round(rss/2**20))
        peaks["private_mb"] = max(peaks["private_mb"], round(private/2**20))
        peaks["workers"] = max(peaks["workers"], processes-2)
        peaks["samples"] += 1
        free = int(psutil.virtual_memory().available/2**20)
        peaks["free_mb"] = min(peaks.get("free_mb", free), free)
        done.wait(.25)


def batch(cases, delay, label):
    import httpx
    import psutil
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from webapp.backend import credits, worker
    from webapp.backend.generation_settings import GenerationSettings
    from webapp.backend.main import create_app
    from webapp.backend.settings import WebSettings

    n = len(cases)
    free = int(psutil.virtual_memory().available/2**20)
    emit(start=label, free_mb=free, cpus=psutil.cpu_count(), total_mb=int(psutil.virtual_memory().total/2**20))
    check(free > 2048 + 60*n, "Insufficient available memory for this tier")
    key, password = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    stats = multiprocessing.get_context("spawn").Array("i", 2)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="banana-load-"))).resolve() / "web"
        port, calls = stack.enter_context(mock_server((delay, delay), key, stats))
        config = GenerationSettings(base_url=f"http://127.0.0.1:{port}/v1", api_key=key, model="mock-success")
        app = create_app(WebSettings(root, cookie_secure=False, allowed_origins=(ORIGIN["Origin"],)),
                         root / "no-frontend", password, config)
        stack.enter_context(patch.object(worker, "_child_run", partial(child, root, port, key)))
        admin = stack.enter_context(TestClient(app))
        db = app.state.jobs.db
        check(not app.state.r2_store and db.path == root / "accounts.sqlite3", "Isolation failure")
        ah = login(admin, "admin", password)

        def client():
            return stack.enter_context(httpx.Client(base_url=ORIGIN["Origin"], transport=admin._transport,
                                                    trust_env=False))

        def account(i):
            name = f"lab{i:03}"
            resp = admin.post("/api/admin/users", headers=ah, json={"username": name, "password": password})
            resp.raise_for_status()
            session = client()
            return resp.json()["user"]["id"], session, login(session, name, password)

        accounts = [account(i) for i in range(n)]
        bodies = []
        for i, case in enumerate(cases):
            uid, session, headers = accounts[i]
            body = request_body(session, headers, case)
            body["prompt"] = f"{case} sample {i}"
            bodies.append(body)
        check(config.global_concurrency == 100 and config.user_concurrency == 1, "Unexpected defaults")
        gate = threading.Barrier(n)
        starts = {}
        done = threading.Event()
        peaks = Counter()
        probes = {"login": [], "history": []}
        probe_errors = []
        probe_client = client()

        def probe():
            while not done.wait(1):
                for name in probes:
                    t = clock()
                    try:
                        if name == "login":
                            login(probe_client, "lab000", password)
                        else:
                            probe_client.get("/api/history").raise_for_status()
                        probes[name].append(clock()-t)
                    except Exception as exc:
                        probe_errors.append(type(exc).__name__)

        def submit(i):
            uid, session, headers = accounts[i]
            gate.wait(30)
            t = clock()
            response = session.post("/api/jobs", headers={**headers, "Idempotency-Key": str(uuid4())},
                                    json=bodies[i])
            response.raise_for_status()
            job = response.json()["job"]["id"]
            starts[job] = t
            return job, clock()-t

        sampler = threading.Thread(target=monitor, args=(done, peaks), daemon=True)
        heartbeat = threading.Thread(target=probe, daemon=True)
        sampler.start()
        heartbeat.start()
        running = parallel = 0
        elapsed = {}
        try:
            with ThreadPoolExecutor(max_workers=n) as pool:
                submitted = list(pool.map(submit, range(n)))
            ids = [job for job, _ in submitted]
            check(len(set(ids)) == n, "Duplicate job IDs")
            # Drop a client after acceptance. Recreate it and recover the same job by session and login.
            uid, old, _ = accounts[0]
            cookies = httpx.Cookies(old.cookies)
            old.close()
            fresh = client()
            fresh.cookies.update(cookies)
            path = "/api/jobs/" + ids[0]
            check(fresh.get(path).json()["job"]["id"] == ids[0], "Refresh recovery")
            fresh.cookies.clear()
            accounts[0] = uid, fresh, login(fresh, "lab000", password)
            check(fresh.get(path).json()["job"]["id"] == ids[0], "Login recovery")
            with db.connection() as conn:
                while len(elapsed) < n:
                    check(clock() - min(starts.values()) < 220, "Batch stalled")
                    check(peaks.get("free_mb", free) >= 2048, "Low memory stop")
                    rows = conn.execute("SELECT id,status,owner_id FROM generation_jobs").fetchall()
                    active = Counter(r["owner_id"] for r in rows if r["status"] == "running")
                    running = max(running, sum(active.values()))
                    parallel = max(parallel, max(active.values(), default=0))
                    now = clock()
                    for row in rows:
                        if row["status"] not in ("queued", "running"):
                            elapsed.setdefault(row["id"], now - starts[row["id"]])
                    time.sleep(.1)
        finally:
            done.set()
            sampler.join()
            heartbeat.join()
        check(peaks["samples"] > 0, "No resource measurements")
        emit(tier=label, running=running, per_user=parallel, upstream=stats[1], calls=calls.value,
             submit_s=summary([t for _, t in submitted]), total_s=summary(elapsed.values()),
             probes={k: [len(v), summary(v) if v else []] for k, v in probes.items()},
             probe_errors=probe_errors, **peaks)
        errors = Counter()
        refunds = []
        success = 0
        seen = set()
        for i, job_id in enumerate(ids):
            uid, session, _ = accounts[i]
            other = accounts[(i+1) % n][1]
            path = "/api/jobs/" + job_id
            job = session.get(path).json()["job"]
            check(job["prompt"] == bodies[i]["prompt"] and other.get(path).status_code == 404, "Job ownership")
            logs = admin.get("/api/admin/generation-errors", params={"job_id": job_id}).json()["items"]
            ok = job["status"] == "succeeded"
            ledger = credits.ledger(db, uid)
            charges = [r for r in ledger["entries"] if r["kind"] == "generation"]
            balance = "19.60" if ok else "20.00"
            wallet = session.get("/api/quota").json()
            check(wallet["cny"] == wallet["available_cny"] == balance and
                  ledger["reconciliation"]["balanced"] and len(charges) == int(ok), "Charge mismatch")
            check(len(job["results"]) == int(ok) and len(logs) == int(not ok), "Result/log count")
            if not ok:
                errors[job["error_code"]] += 1
                log = logs[0]
                check(log["owner_id"] == uid and log["error_code"] == job["error_code"] and
                      log["stage"] and log["started_at"] and log["finished_at"] and
                      log["billing"].startswith("未扣费") and log["retries"] == 0, "Incomplete error")
                if cases[i].isdigit():
                    check(log["upstream_status"] == int(cases[i]), "HTTP mismatch")
                continue
            success += 1
            asset = job["results"][0]["id"]
            path = f"/api/assets/{asset}/content"
            check(asset not in seen and session.get(path).headers["content-type"] == "image/webp"
                  and other.get(path).status_code == 404, "Asset ownership")
            seen.add(asset)
            history = session.get("/api/history").json()["items"]
            check(any(row["id"] == asset and row["metadata"]["prompt"] == job["prompt"] for row in history),
                  "Missing history")
            check(charges[0]["job_id"] == job_id, "Wrong charge")
            refunds.append(f"/api/admin/spending/{uid}/refund/{charges[0]['id']}")

        def refund(path):
            return admin.post(path, headers=ah).raise_for_status().json()["refunded"]

        with ThreadPoolExecutor(max_workers=min(n, 16)) as pool:
            refunded = list(pool.map(refund, [p for path in refunds for p in (path, path)]))
        check(all(sum(refunded[i:i+2]) == 1 for i in range(0, len(refunded), 2)), "Double refund")
        for uid, _, _ in accounts:
            check(credits.wallet(db, uid)["available_cny"] == "20.00" and
                  credits.ledger(db, uid)["reconciliation"]["balanced"], "Wallet not restored")
        with db.connection() as conn:
            check(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and
                  not conn.execute("PRAGMA foreign_key_check").fetchall(), "Database integrity")
        emit(verified=label, success=success, errors=errors, refunds=sum(refunded), denied=n+success)
        check(calls.value == n and not probe_errors and parallel == 1 and
              errors == Counter(EXPECTED[c] for c in cases if c in EXPECTED), "Unexpected batch outcome")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tiers", nargs="+", choices=["10","30","50","100","mixed"])
    parser.add_argument("--delay", type=int, choices=range(1, 121), default=15)
    args = parser.parse_args()
    isolate()
    for tier in args.tiers:
        modes = ["success","edit","inpaint","upscale"]
        cases = CASES if tier == "mixed" else [modes[i % 4] for i in range(int(tier))]
        batch(cases, args.delay if tier != "mixed" else 3, tier)
