import hashlib
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend import legacy
from webapp.backend.database import Database, MIGRATIONS
from webapp.backend.errors import ServiceError
from webapp.backend.generation_settings import GenerationSettings

ORIGIN = {"Origin": "http://testserver"}


def login(client, username, password):
    r = client.post("/api/auth/login", headers=ORIGIN, json={"username": username, "password": password})
    assert r.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": r.json()["csrf_token"]}


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    root = tmp_path / "desktop"
    root.mkdir()
    image = root / "nb3_example.png"
    Image.new("RGB", (24, 12), "red").save(image)
    index = [{"entry_id": "one", "image_path": str(image), "timestamp": "2025-12-31 23:59:00",
              "prompt": "room", "mode": "image_to_image", "future_field": 12},
             {"image_path": str(root / "missing.png")}]
    (root / "session_history.json").write_text(json.dumps(index), encoding="utf-8")
    log = root / "usage_logs.sqlite3"
    with sqlite3.connect(log) as conn:
        conn.execute("""CREATE TABLE usage_operations (
            operation_id TEXT, completed_at_utc TEXT, operation_type TEXT, succeeded INTEGER,
            provider_origin TEXT, actual_cost TEXT, actual_cost_currency TEXT, estimated_cost_cny TEXT,
            api_quota_consumed TEXT, api_quota_unit TEXT, duration_seconds REAL, total_tokens INTEGER)""")
        conn.execute("INSERT INTO usage_operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     ("op1", "2025-12-31T23:59:59+00:00", "local_retouch", 0, "service-a",
                      None, None, "2.5", None, None, None, 9000))
    monkeypatch.setenv("NB_WEB_LEGACY_OUTPUTS_DIR", str(root))
    monkeypatch.setenv("NB_WEB_LEGACY_USAGE_DB", str(log))
    return root


def hashes(root):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()}


def test_preview_import_repeat_permissions(auth_app, bootstrap_password, desktop):
    before = hashes(desktop)
    with TestClient(auth_app) as admin:
        headers = login(admin, "admin", bootstrap_password)
        preview = admin.get("/api/admin/legacy/preview").json()
        assert (preview["history"], preview["usage"]) == (1, 1)
        assert any("missing.png" in issue for issue in preview["issues"])
        assert "history:future_field" in preview["unknown_fields"]
        assert "usage:total_tokens" in preview["unknown_fields"]
        body = {"fingerprint": preview["fingerprint"]}
        assert admin.post("/api/admin/legacy/import", json=body, headers=ORIGIN).status_code == 403
        first = admin.post("/api/admin/legacy/import", json=body, headers=headers).json()
        assert first["verified"] == {"history": 1, "usage": 1}
        assert first["verification_failures"] == [] and first["expected"] == 2
        second = admin.post("/api/admin/legacy/import", json=body, headers=headers).json()
        assert second["history"] == second["usage"] == 0 and second["skipped"] == 2
        batches = admin.get("/api/admin/legacy/batches").json()["batches"]
        assert len(batches) == 2 and "history:future_field" in batches[0]["report"]["unknown_fields"]
        item = admin.get("/api/history").json()["items"][0]
        assert item["metadata"]["prompt"] == "room"
        password = "test-only-password-12345"
        assert admin.post("/api/admin/users", headers=headers,
                          json={"username": "artist", "password": password}).status_code == 201
        with TestClient(auth_app) as other:
            user_headers = login(other, "artist", password)
            assert other.get("/api/history").json()["total"] == 0
            assert other.get(f"/api/assets/{item['id']}/content").status_code == 404
            assert other.get("/api/usage?start=0&end=2000000000").status_code == 400
            assert other.get("/api/usage?start=1767130000&end=1767310000").json()["total"] == 0
            assert other.get("/api/admin/legacy/preview").status_code == 403
            assert other.get("/api/admin/legacy/batches").status_code == 403
            assert other.post("/api/admin/legacy/import", json=body, headers=user_headers).status_code == 403
        (desktop / "session_history.json").write_text("[]", encoding="utf-8")
        assert admin.post("/api/admin/legacy/import", json=body, headers=headers).status_code == 409
        # Restore only the synthetic fixture, never a desktop source.
        (desktop / "session_history.json").write_bytes(b"[]")
    after = hashes(desktop)
    assert {k: v for k, v in before.items() if k != "session_history.json"} == {
        k: v for k, v in after.items() if k != "session_history.json"}


def test_readonly_rejects_external_and_wal(desktop):
    index = desktop / "session_history.json"
    index.write_text(json.dumps([{"image_path": str(desktop.parent / "outside.png")}]), encoding="utf-8")
    report, plans = legacy.inspect(desktop, desktop / "usage_logs.sqlite3", GenerationSettings())
    assert any("允许目录之外" in issue for issue in report["issues"])
    (desktop / "usage_logs.sqlite3-wal").write_bytes(b"pending")
    with pytest.raises(ServiceError) as exc:
        legacy.inspect(desktop, desktop / "usage_logs.sqlite3", GenerationSettings())
    assert exc.value.status == 409


def test_concurrent_import_is_idempotent(auth_app, bootstrap_password, desktop):
    with TestClient(auth_app) as admin:
        login(admin, "admin", bootstrap_password)
        assets = auth_app.state.assets
        owner = legacy.primary_admin(assets.db)
        report, plans = legacy.inspect(desktop, desktop / "usage_logs.sqlite3", assets.settings)
        def run(_):
            return legacy.import_plans(report, plans, report["fingerprint"], owner, assets)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, range(2)))
        assert sum(r["history"] for r in results) == 1
        assert sum(r["usage"] for r in results) == 1
        assert all(not r["verification_failures"] for r in results)


def test_usage_boundaries_units_and_unknown(auth_app, bootstrap_password):
    with TestClient(auth_app) as client:
        login(client, "admin", bootstrap_password)
        db = auth_app.state.assets.db
        owner = legacy.primary_admin(db)
        values = [
            ("a", 100, "svc1", "1.1", "USD", None, None, "7", "points", None),
            ("b", 101, "svc1", "2.2", "USD", "14", None, "5", "points", None),
            ("c", 102, "svc2", "3", "USD", None, None, "9", "credits", None),
            ("d", 103, "svc1", None, None, None, "4", None, None, None),
            ("e", 104, None, None, None, None, None, None, None, None),
            ("end", 105, "svc1", "99", "USD", None, None, None, None, None),
        ]
        with db.transaction() as conn:
            for id_, when, provider, cost, currency, cny, estimate, quota, unit, qc in values:
                conn.execute("""INSERT INTO imported_usage
                    (id,owner_id,completed_at,operation_type,succeeded,provider_origin,actual_cost,
                     actual_currency,actual_cost_cny,estimated_cost_cny,quota_consumed,quota_unit,quota_currency)
                    VALUES (?,?,?,'image_edit',0,?,?,?,?,?,?,?,?)""",
                    (id_, owner, when, provider, cost, currency, cny, estimate, quota, unit, qc))
        report = client.get("/api/usage?start=100&end=105&limit=2").json()
        assert report["total"] == 5 and report["success"] == 0
        assert report["unknown_cost"] == 2 and report["estimated_count"] == 1
        groups = {(g["kind"], g["provider"], g["unit"]): g["value"] for g in report["groups"]}
        assert groups[("actual", "svc1", "USD")] == "3.3"
        assert groups[("actual", "svc2", "USD")] == "3"
        assert groups[("quota", "svc1", "points")] == "12"
        assert groups[("quota", "svc2", "credits")] == "9"
        assert groups[("actual_cny", "svc1", "CNY")] == "14"
        assert groups[("estimated", "svc1", "CNY")] == "4"
        assert len(report["items"]) == 2


def test_upgrade_v3_preserves_existing_rows(tmp_path):
    db = Database(tmp_path / "old.sqlite3")
    with db.transaction() as conn:
        for migration in MIGRATIONS[:3]:
            for statement in migration:
                conn.execute(statement)
        conn.execute("PRAGMA user_version=3")
        conn.execute("INSERT INTO users VALUES ('id','name','hash','admin',1,1,1)")
    db.migrate()
    db.migrate()
    with db.connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert conn.execute("SELECT username FROM users").fetchone()[0] == "name"


def test_token_metadata_is_never_cost():
    data = {"operation_id": "id", "image_count": None, "request_ids_json": '["req-1","sk-secret"]',
            "response_usage_json": json.dumps([{"usage_details_json": json.dumps(
                {"usage": {"total_tokens": 1234, "api_key": "secret"}})}])}
    result = legacy.log_metadata(data)
    assert result["token_counts"] == [{"total_tokens": 1234}]
    assert result["request_ids"] == ["req-1"]
    assert "secret" not in json.dumps(result)
    assert "actual_cost" not in result
