import sqlite3

import pytest

from webapp.ops import publish, release_host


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
