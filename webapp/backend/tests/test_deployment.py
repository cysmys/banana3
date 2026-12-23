import hashlib
import io
import sqlite3
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend import backup, database
from webapp.backend.assets import AssetStore, normalize_image
from webapp.backend.auth import AuthService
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
        webp = auth_app.state.assets.save(owner, buf.getvalue(), "upload")
        mask = auth_app.state.assets.save(owner, buf.getvalue(), "mask")
        jpg_buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(jpg_buf, "JPEG")
        jpeg = auth_app.state.assets.save(owner, jpg_buf.getvalue(), "upload")
        assert [item["media_type"] for item in (webp, mask, jpeg)] == ["image/webp", "image/png", "image/jpeg"]
        data = auth_app.state.assets.root.parent
        target = tmp_path / "snapshot"
        assert backup.backup(data, target)["assets"] == 3
        assert len(backup.verify(target)) == 3
        with pytest.raises(ValueError):
            backup.backup(data, target)
        restored = tmp_path / "restored"
        assert backup.restore(target, restored)["assets"] == 3
        assert {file.suffix for file in (restored / "assets" / owner).iterdir()} == {".webp", ".png", ".jpg"}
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


def test_restore_old_png_backup_and_migrate(bootstrap_password, tmp_path, monkeypatch):
    source = tmp_path / "old-data"
    db = database.Database(source / "accounts.sqlite3")
    with monkeypatch.context() as previous_schema:
        previous_schema.setattr(database, "MIGRATIONS", database.MIGRATIONS[:-1])
        db.migrate()
    AuthService(db, 3600).initialize_admin(bootstrap_password)
    asset_id = str(uuid4())
    png = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(png, "PNG")
    raw = png.getvalue()
    with db.transaction() as conn:
        owner = conn.execute("SELECT id FROM users").fetchone()[0]
        conn.execute("""INSERT INTO assets(id, owner_id, kind, width, height, size_bytes, sha256, created_at)
            VALUES (?,?,'upload',8,8,?,?,1)""", (asset_id, owner, len(raw), hashlib.sha256(raw).hexdigest()))
    path = source / "assets" / owner / f"{asset_id}.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    snapshot, restored = tmp_path / "snapshot", tmp_path / "restore"
    assert backup.backup(source, snapshot)["assets"] == 1
    assert backup.restore(snapshot, restored)["assets"] == 1
    restored_db = database.Database(restored / "accounts.sqlite3")
    restored_db.migrate()
    assets = AssetStore(restored_db, restored / "assets", GenerationSettings())
    assert assets.get(owner, asset_id)["media_type"] == "image/png"
    assert assets.read(owner, asset_id) == raw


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
