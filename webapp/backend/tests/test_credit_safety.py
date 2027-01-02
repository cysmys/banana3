"""Transaction races and wallet recovery on disposable databases only."""
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from webapp.backend import backup, credits, database
from webapp.backend.auth import AuthService
from webapp.backend.errors import ServiceError
from webapp.backend.jobs import GenerationBody
from webapp.backend.tests.test_generation import FakeProvider, generation_app, png, sign_in, submit
from webapp.backend.worker import run_claimed


def race(action, n=8):
    barrier = Barrier(n)
    def run(i):
        barrier.wait(timeout=15)
        try:
            return action(i)
        except ServiceError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


@pytest.fixture
def account(generation_app, bootstrap_password):
    with TestClient(generation_app) as admin:
        ah = sign_in(admin, "admin", bootstrap_password)
        uid = admin.post("/api/admin/users/auto", headers=ah).json()["user"]["id"]
        password = admin.post(f"/api/admin/users/{uid}/copy-password", headers=ah).json()["password"]
        with TestClient(generation_app) as user:
            uh = sign_in(user, "user001", password)
            aid = admin.get("/api/auth/session").json()["user"]["id"]
            yield admin, ah, aid, user, uh, uid, generation_app.state.jobs


def test_concurrent_reserve_settle_refund_and_topup(account):
    admin, ah, aid, user, uh, uid, jobs = account
    db = jobs.db
    admin.patch("/api/admin/credits/price", headers=ah, json={"amount_cny": "20.00"}).raise_for_status()
    body = GenerationBody(mode="text_to_image", prompt="test")
    results = race(lambda i: jobs.submit(uid, uuid4().hex, body, key_source="shared"))
    assert results.count("insufficient_credit") == 7
    assert credits.wallet(db, uid)["available_cny"] == "0.00"
    job = jobs.claim()
    assert jobs.dispatch_once(job)
    def save(i):
        jobs.assets.save_results(uid, job["id"], job["run_token"], [png()], {})
        return "ok"
    assert race(save).count("ok") == 1
    assert len(jobs.get(uid, job["id"])["results"]) == 1
    assert credits.wallet(db, uid)["cny"] == "0.00"
    charge = credits.ledger(db, uid)["entries"][0]["id"]
    key = uuid4().hex
    def adjust(i):
        if i % 2:
            return credits.topup(db, aid, uid, Decimal("1.00"), key)
        return credits.refund(db, aid, uid, charge)["refunded"]
    assert race(adjust).count(True) == 1
    assert credits.wallet(db, uid)["cny"] == "21.00"
    assert credits.ledger(db, uid)["reconciliation"]["balanced"]
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM credit_refunds").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM credit_ledger WHERE user_id=?", (uid,)).fetchone()[0] == 3


def test_repeat_submission_and_late_result(account):
    admin, ah, aid, user, uh, uid, jobs = account
    body = GenerationBody(mode="text_to_image", prompt="test")
    key = uuid4().hex
    results = race(lambda i: jobs.submit(uid, key, body, key_source="shared"))
    assert len({item["id"] for item in results}) == 1
    assert credits.wallet(jobs.db, uid)["available_cny"] == "19.60"
    job = jobs.claim()
    with jobs.db.transaction() as conn:
        conn.execute("UPDATE generation_jobs SET deadline=1 WHERE id=?", (job["id"],))
    jobs.expire()
    with pytest.raises(ServiceError):
        jobs.assets.save_results(uid, job["id"], job["run_token"], [png()], {})
    assert credits.wallet(jobs.db, uid)["available_cny"] == "20.00"
    assert credits.ledger(jobs.db, uid)["total"] == 1


def test_refund_permissions_reports_and_restore(account, tmp_path):
    admin, ah, aid, user, uh, uid, jobs = account
    db = jobs.db
    submit(user, uh, {"mode": "text_to_image", "prompt": "test"}).raise_for_status()
    job = jobs.claim()
    run_claimed(job, jobs, jobs.assets, FakeProvider())
    charge, initial = credits.ledger(db, uid)["entries"]
    day = datetime.fromtimestamp(charge["created_at"], credits.BEIJING).date()
    root = f"/api/admin/spending/{uid}"
    path = root + "/refund/" + str(charge["id"])
    assert user.post(path, headers=uh).status_code == 403
    assert admin.post(path).status_code == 403
    assert admin.post(path.replace(uid, aid), headers=ah).status_code == 404
    assert admin.post(root + "/refund/" + str(initial["id"]), headers=ah).status_code == 404
    admin.patch("/api/admin/credits/price", headers=ah, json={"amount_cny": "2.00"}).raise_for_status()
    with db.transaction() as conn:
        conn.execute("CREATE TRIGGER block_test BEFORE INSERT ON credit_refunds BEGIN SELECT RAISE(ABORT,'stop'); END")
    with pytest.raises(sqlite3.IntegrityError):
        credits.refund(db, aid, uid, charge["id"])
    assert credits.wallet(db, uid)["cny"] == "19.60"
    with db.transaction() as conn:
        conn.execute("DROP TRIGGER block_test")
    assert admin.post(path, headers=ah).json() == {"refunded": True, "amount_cny": "0.40"}
    assert not admin.post(path, headers=ah).json()["refunded"]
    assert credits.wallet(db, uid)["available_cny"] == "20.00"
    detail = admin.get(root + f"/details?day={day}").json()
    assert detail["reconciliation"]["balanced"] and detail["entries"][0]["refunded_by"] == "admin"
    assert not detail["entries"][0]["refundable"]
    assert not any(item["cents"] for item in admin.get(root + f"?end={day}").json()["days"])
    for route in ["spending", "topups"]:
        assert admin.get(f"/api/admin/{route}?month={day:%Y-%m}").json()["users"][0]["cents"] == 0
    now = int(time.time())
    report = user.get(f"/api/usage?start={now-300}&end={now+300}").json()
    assert report["items"][0]["charged_cny"] == "0.00" and report["items"][0]["refund_cny"] == "0.40"
    assert report["items"][0]["actual_cost_cny"] == "0.25"
    backup.backup(db.path.parent, tmp_path / "snapshot")
    backup.restore(tmp_path / "snapshot", tmp_path / "restored")
    restored = database.Database(tmp_path / "restored" / "accounts.sqlite3")
    assert not credits.refund(restored, aid, uid, charge["id"])["refunded"]
    assert credits.ledger(restored, uid)["reconciliation"]["balanced"]


def test_settlement_rollback_and_missing_reservation(account, monkeypatch):
    admin, ah, aid, user, uh, uid, jobs = account
    for missing in (False, True):
        submit(user, uh, {"mode": "text_to_image", "prompt": "test"}).raise_for_status()
        job = jobs.claim()
        if missing:
            with jobs.db.transaction() as conn:
                conn.execute("DELETE FROM job_credit WHERE job_id=?", (job["id"],))
        def fail(*args):
            raise sqlite3.OperationalError("test only")
        monkeypatch.setattr(jobs.assets, "register", fail)
        provider = FakeProvider()
        run_claimed(job, jobs, jobs.assets, provider)
        assert provider.calls == int(not missing)
        assert jobs.get(uid, job["id"])["status"] == "failed"
        item = admin.get("/api/admin/generation-errors", params={"job_id": job["id"]}).json()["items"][0]
        assert item["error_code"] == ("dispatch_rejected" if missing else "database_failed")
        assert item["upstream_billing"] == ("未发送" if missing else "上游已报告实际费用")
        assert credits.wallet(jobs.db, uid)["available_cny"] == "20.00"
        assert credits.ledger(jobs.db, uid)["total"] == 1


def test_previous_schema_upgrade_preserves_wallet(tmp_path, bootstrap_password, monkeypatch):
    db = database.Database(tmp_path / "accounts.sqlite3")
    with monkeypatch.context() as old:
        old.setattr(database, "MIGRATIONS", database.MIGRATIONS[:-2])
        db.migrate()
    AuthService(db, 3600).initialize_admin(bootstrap_password)
    with db.connection() as conn:
        uid = conn.execute("SELECT id FROM users").fetchone()[0]
    credits.topup(db, uid, uid, Decimal("1.23"), uuid4().hex)
    db.migrate()
    db.migrate()
    assert credits.wallet(db, uid)["cny"] == "21.23"
    assert credits.ledger(db, uid)["total"] == 2
    assert credits.ledger(db, uid)["reconciliation"]["balanced"]
