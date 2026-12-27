import secrets
import sqlite3

import pytest
from fastapi.testclient import TestClient

from webapp.backend.auth import AuthError
from webapp.backend.database import Database, MIGRATIONS
from webapp.backend.main import create_app
from webapp.backend.settings import WebSettings

ORIGIN = {"Origin": "http://testserver"}


def login(client, username, password):
    return client.post("/api/auth/login", headers=ORIGIN, json={"username": username, "password": password})


def headers(session):
    return {**ORIGIN, "X-CSRF-Token": session["csrf_token"]}


def admin_login(client, password):
    response = login(client, "admin", password)
    assert response.status_code == 200
    return response.json()


def test_login_logout_and_csrf(auth_app, bootstrap_password):
    with TestClient(auth_app) as client:
        assert client.get("/api/auth/session").status_code == 401
        assert client.post("/api/auth/login", json={"username": "admin", "password": bootstrap_password}).status_code == 403
        response = login(client, "admin", bootstrap_password)
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        session = response.json()
        assert session["user"]["role"] == "admin"
        assert "password" not in str(session["user"])
        assert client.get("/api/auth/session").json()["csrf_token"] == session["csrf_token"]
        assert client.post("/api/auth/logout", headers=ORIGIN).status_code == 403
        assert client.post("/api/auth/logout", headers={**headers(session), "Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/auth/logout", headers=headers(session)).status_code == 200
        assert client.get("/api/auth/session").status_code == 401
        assert client.post("/api/auth/register", headers=ORIGIN, json={}).status_code == 404


def test_user_permissions_disable_reset_and_ownership(auth_app, bootstrap_password):
    password = secrets.token_urlsafe(24)
    with TestClient(auth_app) as admin:
        session = admin_login(admin, bootstrap_password)
        created = admin.post("/api/admin/users", headers=headers(session), json={"username": "artist", "password": password})
        assert created.status_code == 201
        user = created.json()["user"]
        assert user["role"] == "user"
        assert admin.post("/api/admin/users", headers=headers(session), json={"username": "ARTIST", "password": password}).status_code == 409
        user_client = TestClient(auth_app)
        try:
            user_session = login(user_client, "artist", password).json()
            assert user_client.get("/api/admin/users").status_code == 403
            assert user_client.post("/api/admin/users", headers=headers(user_session),
                                    json={"username": "other", "password": password}).status_code == 403
            assert user_client.patch(f"/api/admin/users/{user['id']}", headers=headers(user_session),
                                     json={"enabled": False}).status_code == 403
            actor = auth_app.state.auth.session(user_client.cookies.get("nb_session"))
            auth_app.state.auth.require_owner(actor, user["id"])
            with pytest.raises(AuthError) as denied:
                auth_app.state.auth.require_owner(actor, session["user"]["id"])
            assert denied.value.status == 404
            assert admin.patch(f"/api/admin/users/{user['id']}", headers=headers(session),
                               json={"enabled": False}).status_code == 200
            assert user_client.get("/api/auth/session").status_code == 401
            assert login(user_client, "artist", password).status_code == 401
            assert admin.patch(f"/api/admin/users/{user['id']}", headers=headers(session),
                               json={"enabled": True}).status_code == 200
            assert login(user_client, "artist", password).status_code == 200
            path = f"/api/admin/users/{user['id']}"
            assert admin.post(path + "/copy-password", headers=headers(session)).status_code == 409
            assert admin.post(path + "/password", headers=headers(session)).status_code == 200
            replacement = admin.post(path + "/copy-password", headers=headers(session)).json()["password"]
            assert len(replacement) == 8
            assert user_client.get("/api/auth/session").status_code == 401
            assert login(user_client, "artist", password).status_code == 401
            assert login(user_client, "artist", replacement).status_code == 200
            assert admin.patch(f"/api/admin/users/{session['user']['id']}", headers=headers(session),
                               json={"enabled": False}).status_code == 400
        finally:
            user_client.close()


def test_admin_user_notes(auth_app, bootstrap_password):
    with TestClient(auth_app) as admin:
        session = admin_login(admin, bootstrap_password)
        user = admin.post("/api/admin/users/auto", headers=headers(session)).json()["user"]
        assert user["admin_note"] == ""
        path = f"/api/admin/users/{user['id']}/note"
        assert admin.patch(path, json={"note": "备注"}).status_code == 403
        response = admin.patch(path, headers=headers(session), json={"note": "  项目负责人  "})
        assert response.status_code == 200
        assert response.json()["user"]["admin_note"] == "项目负责人"
        users = admin.get("/api/admin/users").json()["users"]
        assert next(item for item in users if item["id"] == user["id"])["admin_note"] == "项目负责人"
        assert admin.patch(path, headers=headers(session), json={"note": "x" * 501}).status_code == 422
        with TestClient(auth_app) as ordinary:
            issued = admin.post(f"/api/admin/users/{user['id']}/copy-password", headers=headers(session)).json()["password"]
            ordinary_session = login(ordinary, user["username"], issued).json()
            assert ordinary.patch(path, headers=headers(ordinary_session), json={"note": "修改"}).status_code == 403


def test_issued_password_lifecycle(auth_app, bootstrap_password):
    with TestClient(auth_app) as admin, TestClient(auth_app) as user:
        ah = headers(admin_login(admin, bootstrap_password))
        created = admin.post("/api/admin/users/auto", headers=ah)
        account = created.json()["user"]
        path = f"/api/admin/users/{account['id']}"
        copy_url = path + "/copy-password"
        assert admin.post(copy_url, headers=ORIGIN).status_code == 403
        response = admin.post(copy_url, headers=ah)
        issued = response.json()["password"]
        assert response.headers["cache-control"] == "no-store"
        assert len(issued) == 8 and issued.isalnum()
        assert issued not in created.text and issued not in admin.get("/api/admin/users").text
        with auth_app.state.auth.db.connection() as conn:
            row = conn.execute("SELECT issued_password FROM users WHERE id=?", (account["id"],)).fetchone()
            assert issued.encode() not in row[0]
        uh = headers(login(user, account["username"], issued).json())
        assert user.post(copy_url, headers=uh).status_code == 403
        assert user.post(path + "/password", headers=uh).status_code == 403
        assert admin.post(copy_url, headers=ah).json()["password"] == issued
        assert admin.post(path + "/password", headers=ah).status_code == 200
        new = admin.post(copy_url, headers=ah).json()["password"]
        assert len(new) == 8 and new != issued
        assert user.get("/api/auth/session").status_code == 401
        assert login(user, account["username"], issued).status_code == 401
        uh = headers(login(user, account["username"], new).json())
        for password, status in [("1234567", 422), ("12345678", 200)]:
            assert user.post("/api/auth/password", headers=uh, json={
                "current_password": new, "new_password": password}).status_code == status
        assert admin.post(copy_url, headers=ah).status_code == 409
        assert login(user, account["username"], "12345678").status_code == 200
        auth_app.state.server_config.encryption_key = ""
        assert admin.post(path + "/password", headers=ah).status_code == 503
        assert login(user, account["username"], "12345678").status_code == 200


def test_password_change_rotates_sessions(auth_app, bootstrap_password):
    new_password = secrets.token_urlsafe(24)
    with TestClient(auth_app) as client:
        session = admin_login(client, bootstrap_password)
        old_token = client.cookies.get("nb_session")
        response = client.post("/api/auth/password", headers=headers(session),
                               json={"current_password": bootstrap_password, "new_password": new_password})
        assert response.status_code == 200
        assert client.cookies.get("nb_session") != old_token
        assert response.json()["csrf_token"] != session["csrf_token"]
        with pytest.raises(AuthError):
            auth_app.state.auth.session(old_token)
        assert login(client, "admin", bootstrap_password).status_code == 401
        assert login(client, "admin", new_password).status_code == 200


def test_workspace_guide_is_account_scoped(auth_app, bootstrap_password):
    with TestClient(auth_app) as admin, TestClient(auth_app) as client:
        ah = headers(admin_login(admin, bootstrap_password))
        url = "/api/auth/guide"
        assert admin.post(url, headers=ah, json={"status": "completed"}).status_code == 403
        password = secrets.token_urlsafe(20)
        for username in ("guide_one", "guide_two"):
            assert admin.post("/api/admin/users", headers=ah, json={
                "username": username, "password": password}).status_code == 201
        initial = login(client, "guide_one", password).json()
        assert initial["user"]["guide_status"] == "new"
        inpaint = url + "/inpaint"
        assert not initial["user"]["inpaint_lesson_done"]
        assert admin.post(inpaint, headers=ah).status_code == 403
        assert client.post(inpaint, headers=ORIGIN).status_code == 403
        assert client.post(inpaint, headers=headers(initial)).status_code == 200
        box = url + "/box"
        assert not client.get("/api/auth/session").json()["user"]["box_lesson_done"]
        assert admin.post(box, headers=ah).status_code == 403
        assert client.post(box, headers=ORIGIN).status_code == 403
        for _ in range(2):
            assert client.post(box, headers=headers(initial)).status_code == 200
        assert client.get("/api/auth/session").json()["user"]["annotation_lesson"] == 0
        lesson = url + "/annotations"
        assert admin.post(lesson, headers=ah, json={"checkpoint": 1}).status_code == 403
        assert client.post(lesson, headers=ORIGIN, json={"checkpoint": 1}).status_code == 403
        for bad in ({"checkpoint": 4}, {"checkpoint": 1, "user_id": "other"}):
            assert client.post(lesson, headers=headers(initial), json=bad).status_code == 422
        for checkpoint in (1, 2, 3, 1):
            assert client.post(lesson, headers=headers(initial), json={"checkpoint": checkpoint}).status_code == 200
        assert client.post(url, headers=ORIGIN, json={"status": "completed"}).status_code == 403
        assert client.post(url, headers=headers(initial), json={"status": "completed", "user_id": "other"}).status_code == 422
        assert client.post(url, headers=headers(initial), json={"status": "skipped"}).status_code == 200
        assert client.get("/api/auth/session").json()["user"]["guide_status"] == "skipped"
        assert login(client, "guide_two", password).json()["user"]["guide_status"] == "new"
        assert client.get("/api/auth/session").json()["user"]["annotation_lesson"] == 0
        assert not client.get("/api/auth/session").json()["user"]["inpaint_lesson_done"]
        assert not client.get("/api/auth/session").json()["user"]["box_lesson_done"]
        again = login(client, "guide_one", password).json()
        assert again["user"]["inpaint_lesson_done"]
        assert again["user"]["box_lesson_done"]
        assert again["user"]["annotation_lesson"] == 3
        assert again["user"]["guide_status"] == "skipped"
        for status in ("completed", "skipped"):
            assert client.post(url, headers=headers(again), json={"status": status}).status_code == 200
        assert login(client, "guide_one", password).json()["user"]["guide_status"] == "completed"


def test_rate_limit(auth_app):
    with TestClient(auth_app) as client:
        for _ in range(5):
            assert login(client, "missing", secrets.token_urlsafe(24)).status_code == 401
        assert login(client, "missing", secrets.token_urlsafe(24)).status_code == 429


def test_bootstrap_and_migrations(tmp_path, bootstrap_password, monkeypatch):
    monkeypatch.delenv("NB_WEB_ADMIN_PASSWORD", raising=False)
    settings = WebSettings(tmp_path / "data", cookie_secure=True, allowed_origins=("https://testserver",))
    with pytest.raises(RuntimeError, match="NB_WEB_ADMIN_PASSWORD"):
        with TestClient(create_app(settings)):
            pass
    with TestClient(create_app(settings, bootstrap_password=bootstrap_password), base_url="https://testserver") as client:
        response = client.post("/api/auth/login", headers={"Origin": "https://testserver"},
                               json={"username": "admin", "password": bootstrap_password})
        assert response.status_code == 200
        assert "secure" in response.headers["set-cookie"].lower()
    with TestClient(create_app(settings), base_url="https://testserver"):
        pass
    with sqlite3.connect(settings.data_dir / "accounts.sqlite3") as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
        assert stored.startswith("$argon2") and bootstrap_password not in stored


def test_future_schema_is_rejected(tmp_path):
    db = Database(tmp_path / "accounts.sqlite3")
    db.migrate()
    with db.connection() as conn:
        conn.execute(f"PRAGMA user_version={len(MIGRATIONS) + 1}")
    with pytest.raises(RuntimeError, match="版本"):
        db.migrate()
