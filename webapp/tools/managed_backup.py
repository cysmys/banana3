"""Standalone Linux backup runner. Never starts FastAPI or a generation worker."""
import argparse
import json
import os
import re
import subprocess
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet

from webapp.backend import backup
from webapp.backend.database import Database
from webapp.backend.r2_storage import R2Settings

PREFIX = "banana3-backups/production-v1"
HOST = "banana3-production"
TAG = "web-data-v1"
DB = "accounts.sqlite3"
TARGETS = ("local", "r2")


def audit(source: Path, restored: Path, key: str) -> dict:
    """Compare every business table before running migrations on the disposable restore."""
    with closing(backup.readonly(restored / DB)) as conn:
        conn.execute("ATTACH DATABASE ? AS original", ((source / DB).as_uri() + "?mode=ro",))
        counts = {}
        for (name,) in conn.execute("SELECT name FROM original.sqlite_master WHERE type='table'"):
            if name.startswith("sqlite_"):
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
                raise ValueError("invalid table")
            if name in ("sessions", "login_attempts"):
                if conn.execute(f'SELECT 1 FROM main."{name}" LIMIT 1').fetchone():
                    raise ValueError("session cleanup failed")
                continue
            counts[name] = conn.execute(f'SELECT count(*) FROM main."{name}"').fetchone()[0]
            # Include rowid to distinguish duplicate rows. All current tables have rowids.
            if (conn.execute(f'SELECT count(*) FROM original."{name}"').fetchone()[0] != counts[name]
                    or conn.execute(f'SELECT rowid,* FROM original."{name}" EXCEPT '
                                    f'SELECT rowid,* FROM main."{name}" LIMIT 1').fetchone()):
                raise ValueError("restore mismatch")
    db = Database(restored / DB)
    db.migrate()
    assets = backup.asset_paths(db.path)
    for owner, asset, sha, media in assets:
        rel = Path("assets") / owner / (asset + backup.IMAGE_EXTENSIONS[media])
        if backup.file_hash(backup.checked_file(restored, rel)) != sha:
            raise ValueError("restore asset mismatch")
    checked = 0
    with db.connection() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1").fetchone():
            raise ValueError("no active administrator")
        for row in conn.execute("""SELECT encrypted_key FROM server_provider_config WHERE key_source='stored'
                                 UNION ALL SELECT encrypted_key FROM user_provider_keys"""):
            if not Fernet(key.encode()).decrypt(row[0].encode()):
                raise ValueError("empty credential")
            checked += 1
        pending = conn.execute("SELECT count(*) FROM generation_jobs WHERE status IN ('queued','running')").fetchone()[0]
    return dict(tables=len(counts), users=counts["users"], assets=len(assets),
                ledger=counts.get("credit_ledger", 0), keys_checked=checked, pending_jobs=pending)


@contextmanager
def locked(root):
    import fcntl
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Runner:
    def __init__(self, root: Path, data: Path, binary: Path, password: Path):
        self.root, self.data = root.resolve(), data.resolve()
        self.binary, self.password = binary.resolve(), password.resolve()
        if self.root.is_relative_to(self.data) or self.data.is_relative_to(self.root):
            raise ValueError("overlapping directories")
        if not self.password.is_file() or self.password.stat().st_mode & 0o077:
            raise ValueError("private password file required")

    def restic(self, target, *args, cwd=None):
        env = {"PATH": os.defpath, "RESTIC_PASSWORD_FILE": str(self.password),
               "RESTIC_CACHE_DIR": str(self.root / "cache"), "TMPDIR": str(self.root)}
        if target == "r2":
            cfg = R2Settings.from_env()
            if not cfg:
                raise ValueError("missing R2 settings")
            env.update(AWS_ACCESS_KEY_ID=cfg.access_key, AWS_SECRET_ACCESS_KEY=cfg.secret_key,
                       AWS_DEFAULT_REGION="auto", RESTIC_REPOSITORY=f"s3:{cfg.endpoint}/{cfg.bucket}/{PREFIX}")
        elif target == "local":
            env["RESTIC_REPOSITORY"] = str(self.root / "repository")
        else:
            raise ValueError("invalid target")
        proc = subprocess.run([str(self.binary), *args], cwd=cwd, env=env, capture_output=True, timeout=3600)
        if proc.returncode:
            # Never relay paths, credentials, signed URLs or user data to the service journal.
            raise RuntimeError(f"restic {args[0]} exit {proc.returncode}")
        return proc.stdout

    def snapshots(self, target):
        return json.loads(self.restic(target, "snapshots", "--json", "--host", HOST, "--tag", TAG))

    def save(self, target, stage):
        output = self.restic(target, "backup", "--json", "--host", HOST, "--tag", TAG,
                             "--group-by", "host,tags", ".", cwd=stage)
        summary = json.loads(output.splitlines()[-1])
        short = summary["snapshot_id"]
        matches = [r["id"] for r in self.snapshots(target) if r["id"].startswith(short)]
        if len(matches) != 1:
            raise ValueError("snapshot not confirmed")
        return matches[0]

    def drill(self, target, snapshot, destination=None):
        if snapshot == "latest":
            snapshot = max(self.snapshots(target), key=lambda r: r["time"])["id"]
        if not re.fullmatch("[0-9a-f]{64}", snapshot):
            raise ValueError("full snapshot ID required")
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            source = Path(temp) / "source"
            self.restic(target, "restore", snapshot, "--no-cache", "--verify", "--target", str(source))
            restored = Path(temp) / "trial"
            backup.restore(source, restored)
            report = audit(source, restored, os.environ.get("NB_WEB_CONFIG_ENCRYPTION_KEY", ""))
            if destination is not None:
                dest = backup.new_destination(destination, self.root, self.data)
                backup.restore(source, dest)
            return dict(snapshot=snapshot, **report)

    def report(self, operation, target, result):
        result = dict(time=datetime.now(timezone.utc).isoformat(), operation=operation, target=target, **result)
        line = json.dumps(result)
        path = self.root / f"{operation}-{target}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(line, encoding="utf8")
        temporary.replace(path)
        print(line, flush=True)

    def run(self, operation, targets, snapshot="latest", destination=None):
        failed = False
        with locked(self.root), tempfile.TemporaryDirectory(dir=self.root) as scratch:
            stage = Path(scratch) / "snapshot"
            if operation == "run":
                try:
                    meta = backup.backup(self.data, stage)
                    backup.verify(stage)
                except Exception as exc:
                    self.report(operation, "source", {"ok": False, "error": type(exc).__name__})
                    return False
                self.report(operation, "source", {"ok": True, **meta})
            for target in targets:
                try:
                    if operation == "init":
                        self.restic(target, "init")
                        result = {"initialized": True}
                    elif operation == "run":
                        result = dict(snapshot=self.save(target, stage), **meta)
                    elif operation == "list":
                        print(json.dumps([{"id": r["id"], "time": r["time"]} for r in self.snapshots(target)]))
                        continue
                    else:
                        result = self.drill(target, snapshot, destination)
                        if operation == "maintain":
                            # Only prune our own tagged history after verifying a fresh, restorable copy.
                            stamp = json.loads((self.root / f"run-{target}.json").read_text())
                            age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp["time"])).total_seconds()
                            if (stamp.get("snapshot") != result["snapshot"] or not stamp["ok"]
                                    or not 0 <= age <= 7200):
                                raise ValueError("recent snapshot required")
                            self.restic(target, "forget", "--host", HOST, "--tag", TAG,
                                        "--group-by", "host,tags", "--keep-hourly", "168",
                                        "--keep-daily", "30", "--keep-monthly", "12", "--prune")
                    self.report(operation, target, dict(ok=True, **result))
                except Exception as exc:
                    failed = True
                    error = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith("restic ") else type(exc).__name__
                    self.report(operation, target, dict(ok=False, error=error))
        return not failed


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["init", "run", "list", "drill", "maintain", "restore"])
    parser.add_argument("--target", choices=TARGETS)
    parser.add_argument("--snapshot", default="latest")
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    if args.operation == "restore" and not (args.target and args.destination and args.snapshot != "latest"):
        parser.error("restore requires --target, --snapshot FULL_ID and --destination NEW_DIRECTORY")
    if args.operation != "restore" and args.destination:
        parser.error("--destination is for restore only")
    if args.operation not in ("restore", "drill") and args.snapshot != "latest":
        parser.error("--snapshot is for restore or drill only")
    runner = Runner(*(Path(os.environ[name]) for name in (
        "NB_BACKUP_ROOT", "NB_WEB_DATA_DIR", "NB_RESTIC_BIN", "NB_BACKUP_PASSWORD_FILE")))
    return 0 if runner.run(args.operation, [args.target] if args.target else TARGETS,
                           args.snapshot, args.destination) else 1


if __name__ == "__main__":
    raise SystemExit(main())
