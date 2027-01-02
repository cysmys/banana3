"""Run a disposable, sequential generation lab. Never imported by the production app."""

import argparse
import io
import json
import multiprocessing
import os
import secrets
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from webapp.tools.mock_api import CASES, HTTP_ERRORS, restrict_network, sample_png, serve

EXPECTED = {
    "401": "api_unauthorized", "403": "api_forbidden", "429": "api_rate_limited",
    **{str(status): "api_error" for status in HTTP_ERRORS if status >= 500},
    "timeout": "api_timeout", "disconnect": "api_error", "empty": "invalid_response",
    "invalid_json": "invalid_response", "corrupt": "invalid_result", "download": "download_failed",
    "storage": "save_failed", "database": "database_failed",
}
ORIGIN = {"Origin": "http://testserver"}


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


@contextmanager
def mock_server(delay, key, stats=None):
    ctx = multiprocessing.get_context("spawn")
    ready, sender = ctx.Pipe(duplex=False)
    stop = ctx.Event()
    calls = ctx.Value("i", 0)
    process = ctx.Process(target=serve, args=(sender, stop, calls, key, delay, stats), daemon=True)
    process.start()
    sender.close()
    try:
        check(ready.poll(15), "Mock service did not start")
        yield ready.recv(), calls
    finally:
        ready.close()
        stop.set()
        process.join(4)
        if process.is_alive():
            process.terminate()
            process.join()
        process.close()


def lab_worker(root, port, key, web, config, job, r2_target):
    # Spawn starts a fresh interpreter. Install the guard before importing application code.
    restrict_network(port)
    check(web.data_dir == root and not r2_target and config.api_key == key
          and config.base_url == f"http://127.0.0.1:{port}/v1"
          and config.model in {"mock-" + name for name in CASES}, "Unexpected worker configuration")
    from webapp.backend.worker import _child_run
    if config.model == "mock-timeout":
        config = replace(config, timeout_seconds=1)
    if config.model == "mock-database":
        from uuid import UUID
        job_id = str(UUID(job["id"]))
        trigger = "mock_failure_" + UUID(job_id).hex
        with closing(sqlite3.connect(root / "accounts.sqlite3")) as conn:
            conn.execute(f"""CREATE TRIGGER {trigger} BEFORE INSERT ON assets
                WHEN NEW.kind='result' AND NEW.job_id='{job_id}'
                BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
    original_open = Path.open
    def open_file(path, mode="r", *args, **kwargs):
        if config.model == "mock-storage" and mode == "xb" and path.is_relative_to(root / "assets"):
            raise OSError("simulated image write failure")
        return original_open(path, mode, *args, **kwargs)
    try:
        with (patch.object(Path, "open", open_file) if config.model == "mock-storage" else nullcontext()):
            _child_run(web, config, job, None)
    finally:
        if config.model == "mock-database":
            with closing(sqlite3.connect(root / "accounts.sqlite3")) as conn:
                conn.execute(f"DROP TRIGGER {trigger}")


def login(client, username, password):
    response = client.post("/api/auth/login", headers=ORIGIN, json={"username": username, "password": password})
    response.raise_for_status()
    return {**ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def request_body(client, headers, case):
    mode = {"edit": "image_to_image", "inpaint": "inpaint", "upscale": "upscale"}.get(case, "text_to_image")
    body = {"mode": mode, "prompt": "synthetic room", "resolution": "2K"}
    if mode != "text_to_image":
        for kind in (["upload", "mask"] if mode == "inpaint" else ["upload"]):
            response = client.post("/api/assets?kind=" + kind, content=sample_png("white"),
                                   headers={**headers, "Content-Type": "image/png"})
            response.raise_for_status()
            body["source_asset_id" if kind == "upload" else "mask_asset_id"] = response.json()["asset"]["id"]
    return body


def exercise(app, admin, client, headers, uid, case, calls):
    from webapp.backend import credits
    from PIL import Image

    store = app.state.server_config
    store.defaults = replace(store.defaults, model="mock-" + case)
    db = app.state.jobs.db
    before = Decimal(credits.wallet(db, uid)["cny"])
    count = calls.value
    body = request_body(client, headers, case)
    post_headers = {**headers, "Idempotency-Key": str(uuid4())}
    def submit():
        response = client.post("/api/jobs", headers=post_headers, json=body)
        response.raise_for_status()
        return response.json()["job"]["id"]

    job_id = submit()
    deadline = time.monotonic() + store.defaults.timeout_seconds + 15
    while True:
        response = client.get("/api/jobs/" + job_id)
        response.raise_for_status()
        job = response.json()["job"]
        if job["status"] not in ("queued", "running"):
            break
        check(time.monotonic() < deadline, "No terminal job state")
        time.sleep(.12)
    if case == "duplicate":
        check(submit() == job_id, "Duplicate submission created another job")
    error = EXPECTED.get(case)
    expected_status = "timed_out" if case == "timeout" else ("failed" if error else "succeeded")
    check(job["status"] == expected_status and job["error_code"] == error,
          f"{case}: unexpected {job['status']} / {job['error_code']}")
    check(calls.value == count + 1, "Expected exactly one upstream request")
    check(len(job["results"]) == int(not error), "Unexpected number of results")
    if not error:
        content = client.get("/api/assets/" + job["results"][0]["id"] + "/content")
        content.raise_for_status()
        with Image.open(io.BytesIO(content.content)) as image:
            image.load()
            check(image.format == "WEBP" and image.size == (96, 64), "Invalid saved image")
    logs = admin.get("/api/admin/generation-errors", params={"job_id": job_id}).json()["items"]
    check(len(logs) == int(bool(error)), "Unexpected error log count")
    if error:
        check(logs[0]["error_code"] == error and logs[0]["owner_id"] == uid, "Incorrect error log")
        if case.isdigit():
            check(logs[0]["upstream_status"] == int(case), "Missing HTTP status")
    wallet = client.get("/api/quota").json()
    amount = before - Decimal(wallet["cny"])
    check(wallet["available_cny"] == wallet["cny"] and amount == (0 if error else Decimal("0.40")),
          "Incorrect charge or outstanding hold")
    entries = credits.ledger(db, uid)
    check(entries["reconciliation"]["balanced"] and
          sum(e["job_id"] == job_id for e in entries["entries"]) == int(not error), "Ledger mismatch")
    return {"case": case, "status": job["status"], "error": error, "charge": str(amount)}


def isolate():
    # This command runs in a standalone interpreter. Never inherit production configuration.
    for name in list(os.environ):
        if name.upper().startswith(("NB_", "AWS_", "R2_")) or name.upper().endswith("_PROXY"):
            del os.environ[name]
    restrict_network()
    from cryptography.fernet import Fernet
    os.environ["NB_WEB_CONFIG_ENCRYPTION_KEY"] = Fernet.generate_key().decode()


def run(cases, delay):
    isolate()
    from fastapi.testclient import TestClient
    from webapp.backend import worker
    from webapp.backend.generation_settings import GenerationSettings
    from webapp.backend.main import create_app
    from webapp.backend.settings import WebSettings

    key, password = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix="banana-mock-") as temp, mock_server(delay, key) as (port, calls):
        root = Path(temp).resolve() / "web"
        web = WebSettings(root, cookie_secure=False, allowed_origins=(ORIGIN["Origin"],))
        config = GenerationSettings(base_url=f"http://127.0.0.1:{port}/v1", api_key=key,
                                    model="mock-success", timeout_seconds=int(delay[1]) + 30)
        app = create_app(web, root / "no-frontend", password, config)
        target = partial(lab_worker, root, port, key)
        # Only the administrator client owns the application lifespan and supervisor.
        with patch.object(worker, "_child_run", target), TestClient(app) as admin, closing(TestClient(app)) as user:
            check(app.state.r2_store is None and app.state.jobs.db.path == root / "accounts.sqlite3",
                  "Lab storage isolation failed")
            ah = login(admin, "admin", password)
            account = admin.post("/api/admin/users/auto", headers=ah).json()["user"]
            uid = account["id"]
            issued = admin.post(f"/api/admin/users/{uid}/copy-password", headers=ah).json()["password"]
            headers = login(user, account["username"], issued)
            for case in cases:
                print(json.dumps(exercise(app, admin, user, headers, uid, case, calls)), flush=True)
            check(calls.value == len(cases), "Unexpected upstream traffic")
        print(json.dumps({"passed": len(cases), "mock_requests": calls.value}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--delay", type=float, nargs=2, default=(0, 0), metavar=("MIN", "MAX"))
    options = parser.parse_args()
    if not 0 <= options.delay[0] <= options.delay[1] <= 120:
        parser.error("Delay must satisfy 0 <= MIN <= MAX <= 120 seconds")
    run(options.case or CASES, options.delay)
