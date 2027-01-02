import sqlite3
from pathlib import Path

import pytest

from webapp.ops import publish, release_host


def test_rehearse_25_to_27_only_on_copy(tmp_path, monkeypatch):
    from webapp.backend import database
    app, stage, data = (tmp_path / part for part in ("app", "stage", "data"))
    for base in (app, stage):
        (base / release_host.SCHEMA_MODULE).parent.mkdir(parents=True)
    old = app / release_host.SCHEMA_MODULE
    new = stage / release_host.SCHEMA_MODULE
    old.write_text("unreviewed")
    new.write_bytes(Path(database.__file__).read_bytes())
    with pytest.raises(RuntimeError, match="Unreviewed"):
        release_host.rehearse_upgrade(app, stage, data)
    monkeypatch.setattr(release_host, "REVIEWED_UPGRADE", (release_host.digest(old), release_host.digest(new)))
    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:25])
    db = database.Database(data / "accounts.sqlite3")
    db.migrate()
    release_host.rehearse_upgrade(app, stage, data)
    with db.connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 25
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='credit_refunds'").fetchone()


def test_origin_checked_health():
    req = release_host.health_request("192.0.2.1")
    assert req.host == "127.0.0.1:8765"
    assert req.get_header("Host") == "192.0.2.1"


@pytest.mark.parametrize("fail", [None, "rain", "oracle"])
def test_backup_barrier(monkeypatch, fail):
    calls = []

    def fake(site, phase, *args):
        calls.append((site, phase))
        if phase == "backup" and site == fail:
            raise RuntimeError("backup failed")

    monkeypatch.setattr(publish, "ssh", fake)
    sites = ("rain", "oracle")
    if fail:
        with pytest.raises(RuntimeError, match="backup failed"):
            publish.publish(sites, "", "", {}, b"")
        assert not any(phase == "apply" for _, phase in calls)
    else:
        publish.publish(sites, "", "", {}, b"")
        assert calls == [(s, phase) for phase in ("prepare", "backup", "apply") for s in sites]


@pytest.mark.parametrize("status", ["queued", "running"])
def test_block_active_tasks(tmp_path, status):
    with sqlite3.connect(tmp_path / "accounts.sqlite3") as db:
        db.execute("CREATE TABLE generation_jobs(status TEXT)")
        db.execute("INSERT INTO generation_jobs VALUES (?)", (status,))
    with pytest.raises(RuntimeError, match="active tasks"):
        release_host.counts(tmp_path)
