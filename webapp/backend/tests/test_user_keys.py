from cryptography.fernet import Fernet
from fastapi.testclient import TestClient


def test_numbered_users_and_isolated_keys(auth_app, bootstrap_password):
    with TestClient(auth_app) as client:
        origin = {"Origin": "http://testserver"}
        login = client.post("/api/auth/login", headers=origin,
                            json={"username": "admin", "password": bootstrap_password}).json()
        headers = {**origin, "X-CSRF-Token": login["csrf_token"]}
        store = auth_app.state.server_config
        store.encryption_key = Fernet.generate_key().decode()
        store.save("https://provider.example/v1", "model", "", "admin-test-key", False)
        first = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        second = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        assert (first["username"], second["username"]) == ("user001", "user002")
        assert client.post(f"/api/admin/users/{first['id']}/api-key", headers=headers,
                           json={"api_key": "first-test-key"}).status_code == 200
        assert store.for_user(first["id"]).api_key == "first-test-key"
        assert store.for_user(second["id"]).api_key == "admin-test-key"
        listing = client.get("/api/admin/users")
        assert "admin-test-key" not in listing.text and "first-test-key" not in listing.text
        users = {u["id"]: u for u in listing.json()["users"]}
        assert users[first["id"]]["provider_key_source"] == "individual"
        assert users[second["id"]]["provider_key_source"] == "shared"
        assert not users[second["id"]]["has_api_key"] and users[second["id"]]["provider_configured"]
        path = f"/api/admin/users/{first['id']}/api-key"
        assert client.post(path, headers=headers, json={}).status_code == 422
        store.save("https://other.invalid/v1", "model", "", "new-test-key", False)
        assert not store.for_user(first["id"]).configured
        assert store.for_user(second["id"]).api_key == "new-test-key"
        store.save("https://provider.example/v1", "model", "", None, True)
        assert store.for_user(first["id"]).api_key == "first-test-key"
        assert not store.for_user(second["id"]).configured
        store.save("https://provider.example/v1", "model", "", "admin-test-key", False)
        with store.db.transaction() as conn:
            conn.execute("UPDATE user_provider_keys SET encrypted_key='damaged' WHERE user_id=?", (first["id"],))
            conn.execute("UPDATE users SET enabled=0 WHERE id=?", (second["id"],))
        assert not store.for_user(first["id"]).configured
        assert not store.for_user(second["id"]).configured
        assert client.post(path, headers=headers, json={"api_key": None}).status_code == 200
        assert store.for_user(first["id"]).api_key == "admin-test-key"
        issued = client.post(f"/api/admin/users/{first['id']}/copy-password", headers=headers).json()["password"]
        client.post("/api/auth/logout", headers=headers)
        assert client.post("/api/auth/login", headers=origin,
                           json={"username": "user001", "password": issued}).status_code == 200
        assert client.get("/api/admin/users").status_code == 403
        assert client.get("/api/admin/provider").status_code == 403
