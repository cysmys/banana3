import io
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend import backup
from webapp.backend.assets import normalize_image
from webapp.backend.generation_settings import GenerationSettings
from webapp.backend.worker import Supervisor


def test_host_and_body_limits(auth_app):
    with TestClient(auth_app) as client:
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
        response = client.get("/api/health")
        assert response.headers["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        large = b"x" * (128 * 1024 + 1)
        assert client.post("/api/auth/login", content=large).status_code == 413
        assert client.post("/api/auth/login", content=iter([large[:60000], large[60000:]])).status_code == 413


def test_extreme_image_edge_rejected():
    buf = io.BytesIO()
    Image.new("RGB", (16385, 1)).save(buf, "PNG")
    from webapp.backend.errors import ServiceError
    with pytest.raises(ServiceError) as exc:
        normalize_image(buf.getvalue(), GenerationSettings())
    assert exc.value.status == 413


def test_backup_restore_is_verified_and_never_overwrites(auth_app, bootstrap_password, tmp_path):
    with TestClient(auth_app) as client:
        response = client.post("/api/auth/login", headers={"Origin": "http://testserver"},
                               json={"username": "admin", "password": bootstrap_password})
        assert response.status_code == 200
        owner = response.json()["user"]["id"]
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buf, "PNG")
        auth_app.state.assets.save(owner, buf.getvalue(), "upload")
        data = auth_app.state.assets.root.parent
        target = tmp_path / "snapshot"
        assert backup.backup(data, target)["assets"] == 1
        assert len(backup.verify(target)) == 1
        with pytest.raises(ValueError):
            backup.backup(data, target)
        restored = tmp_path / "restored"
        assert backup.restore(target, restored)["assets"] == 1
        with sqlite3.connect(restored / "accounts.sqlite3") as conn:
            assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        with pytest.raises(ValueError):
            backup.restore(target, restored)
        with pytest.raises(ValueError):
            backup.backup(data, data / "nested")
        image = next((target / "assets").rglob("*.png"))
        image.write_bytes(b"corrupted test copy")
        with pytest.raises(ValueError):
            backup.verify(target)


def test_supervisor_recovers_after_failed_completion_write():
    failed = threading.Event()
    class Jobs:
        def fail(self, *args, **kwargs):
            failed.set()
            raise OSError("temporary database failure")
        def claim(self):
            return None
    class Process:
        def is_alive(self): return False
        def join(self): pass
        def close(self): pass
    supervisor = Supervisor(None, GenerationSettings(), Jobs())
    supervisor.active["job"] = (Process(), {"id": "job"})
    supervisor.start()
    try:
        assert failed.wait(3)
        assert not supervisor.active
        assert supervisor.thread.is_alive()
    finally:
        supervisor.stop()
