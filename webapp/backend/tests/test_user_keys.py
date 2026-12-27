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
        assert not store.for_user(second["id"]).api_key
        issued = client.post(f"/api/admin/users/{first['id']}/copy-password", headers=headers).json()["password"]
        client.post("/api/auth/logout", headers=headers)
        assert client.post("/api/auth/login", headers=origin,
                           json={"username": "user001", "password": issued}).status_code == 200
        assert client.get("/api/admin/users").status_code == 403
