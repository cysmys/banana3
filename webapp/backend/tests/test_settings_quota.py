import secrets
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from webapp.backend import quota_service
from webapp.backend.generation_settings import GenerationSettings, normalize_provider_url
from webapp.backend.main import create_app
from webapp.backend.quota_service import QuotaService, quota_result
from webapp.backend.server_config import ServerConfig
from webapp.backend.settings import WebSettings

ORIGIN = {"Origin": "http://testserver"}


def login(client, name, password):
    response = client.post("/api/auth/login", headers=ORIGIN, json={"username": name, "password": password})
    assert response.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


@pytest.fixture
def settings_app(tmp_path, bootstrap_password, monkeypatch):
    monkeypatch.setenv("NB_WEB_CONFIG_ENCRYPTION_KEY", Fernet.generate_key().decode())
    return create_app(WebSettings(tmp_path / "web", cookie_secure=False, allowed_origins=("http://testserver",)),
                      frontend_dir=tmp_path / "none", bootstrap_password=bootstrap_password,
                      generation_settings=GenerationSettings(), start_worker=False)


def test_admin_spending(settings_app, bootstrap_password):
    root = "/api/admin/spending"
    with TestClient(settings_app) as admin:
        headers = login(admin, "admin", bootstrap_password)
        assert admin.get(root).json()["users"] == []
        password = secrets.token_urlsafe(20)
        for name in ("artist", "designer", "inactive"):
            assert admin.post("/api/admin/users", headers=headers,
                              json={"username": name, "password": password}).status_code == 201
        users = {u["username"]: u["id"] for u in admin.get(root).json()["users"]}
        midnight = int(datetime.fromisoformat("2027-01-01T00:00:00+08:00").timestamp())
        with settings_app.state.assets.db.transaction() as conn:
            for name, cost, delta in [("artist", 40, -1), ("artist", 65, 0), ("designer", 70, 0)]:
                conn.execute("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
                    VALUES (?,'generation',?,1500,?)""", (users[name], -cost, midnight + delta))
            conn.execute("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
                VALUES (?,'topup',5000,7000,?)""", (users["inactive"], midnight))
        rows = admin.get(root).json()["users"]
        assert [(r["username"], r["cents"]) for r in rows] == [("artist", 105), ("designer", 70), ("inactive", 0)]
        path = root + "/" + users["artist"]
        days = admin.get(path + "?end=2027-01-01").json()["days"]
        assert [r["cents"] for r in days] == [0, 0, 0, 0, 0, 40, 65]
        for month, length in [("2024-02", 29), ("2026-02", 28), ("2026-04", 30), ("2026-12", 31)]:
            days = admin.get(path + "?month=" + month).json()["days"]
            assert len(days) == length and days[0]["date"] == month + "-01"
            assert days[-1]["date"] == f"{month}-{length}"
        assert days[-1]["cents"] == 40
        assert admin.get(path + "?month=2026-13").status_code == 422
        assert admin.get(root + "?month=2027-01").json()["users"][0]["cents"] == 70
        topups = "/api/admin/topups"
        assert admin.get(topups).status_code == 422
        assert [r["cents"] for r in admin.get(topups + "?month=2027-01").json()["users"]] == [5000, 0, 0]
        assert not any(r["cents"] for r in admin.get(topups + "?month=2026-12").json()["users"])
        monthly = topups + "/" + users["inactive"] + "?month=2027-01"
        assert admin.get(topups + "/" + users["artist"] + "?month=2027-01").json()["entries"] == []
        with settings_app.state.assets.db.transaction() as conn:
            conn.executemany("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
                VALUES (?,'topup',100,7100,?)""",
                [(users["inactive"], midnight + delta) for delta in [-1, *range(1, 51), 86400, 31 * 86400]])
        page = admin.get(monthly).json()
        assert page["more"] and len(page["entries"]) == 50
        assert page["entries"][0]["day_cents"] == 100
        assert page["entries"][1]["day_cents"] == 10000
        last = admin.get(monthly + "&offset=50").json()
        assert not last["more"] and len(last["entries"]) == 2
        assert last["entries"][-1]["month_cents"] == 10100
        assert last["entries"][-1]["day_cents"] == 10000
        assert admin.get(path + "?days=90").status_code == 422
        details = path + "/details?day=2026-12-31"
        assert [r["cents"] for r in admin.get(details).json()["entries"]] == [40]
        with TestClient(settings_app) as user:
            login(user, "artist", password)
            for url in (root, path, details, monthly, topups + "?month=2027-01", "/api/admin/credits/initial"):
                assert user.get(url).status_code == 403


def test_initial_credit_new_users_only(settings_app, bootstrap_password):
    url = "/api/admin/credits/initial"
    with TestClient(settings_app) as admin:
        headers = login(admin, "admin", bootstrap_password)
        assert admin.get(url).json()["initial_cny"] == "20.00"
        for amount in ("-1", "1.234", "1000001"):
            assert admin.patch(url, headers=headers, json={"amount_cny": amount}).status_code == 400
        assert admin.patch(url, headers=ORIGIN, json={"amount_cny": "5"}).status_code == 403
        ids = []
        for amount in ("20.00", "12.50", "0.00"):
            assert admin.patch(url, headers=headers, json={"amount_cny": amount}).json()["initial_cny"] == amount
            ids.append(admin.post("/api/admin/users/auto", headers=headers).json()["user"]["id"])
        for uid, expected in zip(ids, ("20.00", "12.50", "0.00")):
            wallet = admin.get(f"/api/admin/users/{uid}/credits").json()
            assert wallet["cny"] == expected
            assert [(e["kind"], e["amount_cny"]) for e in wallet["entries"]] == [("initial", expected)]
        with TestClient(settings_app) as user:
            issued = admin.post(f"/api/admin/users/{ids[0]}/copy-password", headers=headers).json()["password"]
            uh = login(user, "user001", issued)
            assert user.patch(url, headers=uh, json={"amount_cny": "9"}).status_code == 403


def test_quota_rules_and_unknowns():
    result = quota_result({"total_available": 189374}, {"quota_per_unit": 500000})
    assert result["raw"] == "189374" and result["usd"] == "0.3787" and result["cny"] == "2.56"
    assert result["usd_to_cny"] == "6.75"
    assert quota_result({"remain_quota": 0}, {"quota_per_unit": 500000})["cny"] == "0.00"
    for status in (None, {}, {"quota_per_unit": 0}, {"quota_per_unit": "NaN"}):
        result = quota_result({"total_available": 50}, status)
        assert result["status"] == "unknown" and result["cny"] is None and result["usd"] is None
    for raw in (None, True, "Infinity", -1):
        assert quota_result({"total_available": raw}, {"quota_per_unit": 1})["status"] == "unknown"
    assert quota_result({"unlimited_quota": True}, None)["status"] == "unlimited"
    for url in ("http://example.com", "https://user:pass@example.com", "https://example.com?a=1"):
        with pytest.raises(ValueError):
            normalize_provider_url(url)


def test_permissions_encryption_preferences_and_dynamic_config(settings_app, bootstrap_password, monkeypatch):
    secret = secrets.token_urlsafe(32)
    with TestClient(settings_app) as admin:
        headers = login(admin, "admin", bootstrap_password)
        assert admin.get("/api/preferences").json()["low_quota_cny"] == "20.00"
        body = {"base_url": "https://provider.invalid", "model": "image-model", "vision_model": "vision",
                "api_key": secret}
        assert admin.patch("/api/admin/provider", headers=ORIGIN, json=body).status_code == 403
        response = admin.patch("/api/admin/provider", headers=headers, json=body)
        assert response.status_code == 200 and response.json()["has_key"]
        assert secret not in response.text and secret not in admin.get("/api/admin/provider").text
        db = settings_app.state.assets.db
        with db.connection() as conn:
            stored = conn.execute("SELECT encrypted_key FROM server_provider_config").fetchone()[0]
        assert stored and secret not in stored
        assert ServerConfig(db, GenerationSettings()).current().api_key == secret
        assert not ServerConfig(db, GenerationSettings(), Fernet.generate_key().decode()).current().api_key
        changed = {**body, "base_url": "https://other.invalid", "api_key": None}
        assert admin.patch("/api/admin/provider", headers=headers, json=changed).status_code == 400
        assert admin.patch("/api/preferences", headers=ORIGIN, json={"low_quota_cny": "3.25"}).status_code == 403
        assert admin.patch("/api/preferences", headers=headers, json={"low_quota_cny": "3.25"}).status_code == 200
        assert admin.patch("/api/preferences", headers=headers, json={"low_quota_cny": "1.234"}).status_code == 400
        assert admin.patch("/api/preferences", headers=headers, json={"low_quota_cny": -1}).status_code == 422
        password = secrets.token_urlsafe(24)
        assert admin.post("/api/admin/users", headers=headers, json={"username": "artist", "password": password}).status_code == 201
        with TestClient(settings_app) as user:
            uh = login(user, "artist", password)
            with db.transaction() as conn:
                conn.execute("INSERT INTO user_preferences SELECT id,'99.00' FROM users WHERE username='artist'")
            assert user.get("/api/preferences").json()["low_quota_cny"] == "3.25"
            assert user.patch("/api/preferences", headers=uh, json={"low_quota_cny": "2"}).status_code == 403
            assert user.get("/api/quota").json()["low_quota_cny"] == "3.25"
            assert admin.patch("/api/preferences", headers=headers, json={"low_quota_cny": 0}).status_code == 200
            assert user.get("/api/quota").json()["low_quota_cny"] == "0.00"
            with db.connection() as conn:
                assert conn.execute("SELECT low_quota_cny FROM user_preferences").fetchone()[0] == "99.00"
            assert user.get("/api/admin/provider").status_code == 403
            assert user.patch("/api/admin/provider", headers=uh, json=body).status_code == 403
            assert user.get("/api/admin/quota").status_code == 403
            assert user.post("/api/admin/provider/check", headers=uh).status_code == 403
        calls = []
        def fake_get(url, key=None):
            calls.append((url, bool(key)))
            if url.endswith("/api/usage/token/"):
                return {"success": True, "data": {"total_available": 100}}
            if url.endswith("/api/status"):
                return {"data": {"quota_per_unit": 500000}}
            return {"data": [{"id": "image-model"}]}
        monkeypatch.setattr(QuotaService, "get_json", staticmethod(fake_get))
        assert admin.post("/api/admin/provider/check", headers=headers).json()["model_listed"] is True
        q = admin.get("/api/quota").json()
        assert q == {"status": "ok", "cny": "20.00", "available_cny": "20.00", "price_cny": "0.40",
                     "low_quota_cny": "0.00"}
        admin.get("/api/quota")
        assert len(calls) == 1  # Only the explicit provider connection check uses HTTP.
        assert settings_app.state.jobs.settings.model == "image-model"


def test_quota_failure_does_not_block_generation(settings_app, bootstrap_password, monkeypatch):
    with TestClient(settings_app) as client:
        headers = login(client, "admin", bootstrap_password)
        body = {"base_url": "https://provider.invalid", "model": "image", "api_key": secrets.token_urlsafe(32)}
        assert client.patch("/api/admin/provider", headers=headers, json=body).status_code == 200
        def failed(*args):
            from webapp.backend.errors import ServiceError
            raise ServiceError(503, "quota_unavailable", "unavailable")
        monkeypatch.setattr(QuotaService, "get_json", staticmethod(failed))
        assert client.get("/api/quota").json()["cny"] == "20.00"
        job = client.post("/api/jobs", headers={**headers, "Idempotency-Key": str(uuid4())},
                          json={"mode": "text_to_image", "prompt": "test"})
        assert job.status_code == 202
        assert client.patch("/api/admin/provider", headers=headers, json={**body, "api_key": None, "clear_key": True}).status_code == 200
        assert client.get("/api/quota").json()["cny"] == "20.00"


def test_missing_encryption_key_and_readonly_http(monkeypatch):
    monkeypatch.delenv("NB_WEB_CONFIG_ENCRYPTION_KEY", raising=False)
    from webapp.backend.errors import ServiceError
    # Transport verifies the quota client only performs GET and never follows redirects.
    seen = []
    def respond(request):
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://other.invalid"})
    client_type = httpx.Client
    def mock_client(**kw):
        kw.pop("transport").close()
        return client_type(transport=httpx.MockTransport(respond), **kw)
    monkeypatch.setattr(quota_service.httpx, "Client", mock_client)
    with pytest.raises(ServiceError):
        QuotaService.get_json("https://provider.invalid/api/usage/token/", "test-key")
    assert len(seen) == 1 and seen[0].method == "GET"
    with pytest.raises(ServiceError):
        ServerConfig(None, GenerationSettings()).cipher()


def test_public_transport_pins_tls_and_blocks_private(monkeypatch):
    from webapp.backend import provider
    from webapp.backend.outbound import PublicHTTPTransport
    transport = PublicHTTPTransport()
    transport.transport.close()
    seen = []
    def respond(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})
    transport.transport = httpx.MockTransport(respond)
    monkeypatch.setattr(provider, "_public_addresses", lambda host: ["8.8.8.8"])
    with httpx.Client(transport=transport) as client:
        assert client.get("https://public.example/models").status_code == 200
    assert seen[0].url.host == "8.8.8.8"
    assert seen[0].headers["host"] == "public.example"
    assert seen[0].extensions["sni_hostname"] == "public.example"
    def private(host):
        raise provider.ProviderError("download_failed")
    monkeypatch.setattr(provider, "_public_addresses", private)
    transport = PublicHTTPTransport()
    try:
        with httpx.Client(transport=transport) as client, pytest.raises(provider.ProviderError):
            client.get("https://private.example/models")
    finally:
        transport.close()


def test_environment_key_cannot_move_to_stored_host(settings_app, bootstrap_password):
    with TestClient(settings_app) as client:
        db = settings_app.state.assets.db
        old = GenerationSettings(base_url="https://first.example/v1", api_key="environment-key")
        store = ServerConfig(db, old)
        store.save(old.base_url, "model", "", None, False)
        assert store.current().api_key == "environment-key"
        moved = GenerationSettings(base_url="https://second.example/v1", api_key="other-key")
        assert ServerConfig(db, moved).current().api_key == ""
