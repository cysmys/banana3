import io
import json
from contextlib import nullcontext

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from PIL import Image

from webapp.tools import managed_backup as mb


def test_recovery_checks_assets_keys_and_pending_jobs(auth_app, tmp_path):
    key = Fernet.generate_key()
    with TestClient(auth_app):
        assets = auth_app.state.assets
        with assets.db.transaction() as conn:
            owner = conn.execute("SELECT id FROM users").fetchone()[0]
            conn.execute("INSERT INTO user_provider_keys VALUES (?,?,?)",
                         (owner, Fernet(key).encrypt(b'test-only').decode(), "example.invalid"))
            conn.execute("""INSERT INTO generation_jobs
                (id,owner_id,idempotency_key,fingerprint,request_json,status,created_at)
                VALUES ('test',?,'demo','demo','{}','queued',1)""", (owner,))
        buf = io.BytesIO()
        Image.new("RGB", (10, 12), "blue").save(buf, "PNG")
        assets.save(owner, buf.getvalue(), "mask")
        source, restored = tmp_path / "source", tmp_path / "restored"
        mb.backup.backup(assets.root.parent, source)
        mb.backup.restore(source, restored)
        result = mb.audit(source, restored, key.decode())
        assert result["keys_checked"] == result["assets"] == result["pending_jobs"] == 1
        with pytest.raises(InvalidToken):
            mb.audit(source, restored, Fernet.generate_key().decode())
        with mb.Database(restored / mb.DB).transaction() as conn:
            conn.execute("UPDATE credit_wallets SET balance_cents=1")
        with pytest.raises(ValueError, match="mismatch"):
            mb.audit(source, restored, key.decode())


def test_partial_failure_is_visible_and_does_not_touch_prior_snapshots(auth_app, tmp_path, monkeypatch):
    with TestClient(auth_app):
        root = tmp_path / "auto"
        root.mkdir()
        monkeypatch.setattr(mb, "locked", lambda _: nullcontext())
        runner = object.__new__(mb.Runner)
        runner.data, runner.root = auth_app.state.assets.root.parent, root
        calls = []
        def fake_save(target, stage):
            calls.append(target)
            mb.backup.verify(stage)
            if target == "r2":
                raise OSError("sensitive mock details")
            return "f" * 64
        monkeypatch.setattr(runner, "save", fake_save)
        assert not runner.run("run", mb.TARGETS)
        assert calls == ["local", "r2"]
        assert json.loads((root / "run-local.json").read_text())["ok"]
        report = (root / "run-r2.json").read_text()
        assert not json.loads(report)["ok"] and "sensitive" not in report
        monkeypatch.setattr(runner, "drill", lambda *args: {"snapshot": "a" * 64})
        monkeypatch.setattr(runner, "restic", lambda *args: pytest.fail("no prune without verified new backup"))
        assert not runner.run("maintain", mb.TARGETS)


def test_backup_uses_separate_prefix_and_restricted_environment(monkeypatch, tmp_path):
    runner = object.__new__(mb.Runner)
    runner.password = runner.binary = runner.root = tmp_path
    monkeypatch.setenv("NB_WEB_R2_ENDPOINT", "https://" + "a" * 32 + ".r2.cloudflarestorage.com")
    monkeypatch.setenv("NB_WEB_R2_BUCKET", "test-bucket")
    monkeypatch.setenv("NB_WEB_R2_ACCESS_KEY_ID", "mockid")
    monkeypatch.setenv("NB_WEB_R2_SECRET_ACCESS_KEY", "mocksecret")
    monkeypatch.setenv("NB_WEB_CONFIG_ENCRYPTION_KEY", "private")
    def run(args, env, **kwargs):
        assert env["RESTIC_REPOSITORY"].endswith("/test-bucket/" + mb.PREFIX)
        assert "NB_WEB_CONFIG_ENCRYPTION_KEY" not in env
        assert "mocksecret" not in str(args)
        return mb.subprocess.CompletedProcess(args, 0, stdout=b"[]")
    monkeypatch.setattr(mb.subprocess, "run", run)
    assert runner.snapshots("r2") == []
