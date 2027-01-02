"""Linux side of publish.py. Executed over verified SSH, never accepts a data directory argument."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tarfile
import time
import urllib.request
import runpy
import tempfile
from contextlib import closing


SCHEMA_MODULE = "webapp/backend/database.py"
REVIEWED_UPGRADE = (
    "df3c1bdbc654ccb5ed32629ac5ef1452f06287c33e6620ede9d3ce5189ea0af6",
    "133b843c06c81bb855b5cf30b162d55e156203be310755feb89ce9dff3ef3a87",
)


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def command(*args):
    return subprocess.check_output(args).decode().strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rehearse_upgrade(app, stage, data):
    pair = digest(app / SCHEMA_MODULE), digest(stage / SCHEMA_MODULE)
    if pair[0] == pair[1]:
        return
    require(pair == REVIEWED_UPGRADE, "Unreviewed schema change")
    schema = runpy.run_path(str(stage / SCHEMA_MODULE))
    require(len(schema["MIGRATIONS"]) == 28, "Unexpected schema target")
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        copy = Path(tmp) / "accounts.sqlite3"
        with closing(sqlite3.connect((data / copy.name).as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
        def inventory(version):
            with closing(sqlite3.connect(copy)) as db:
                require(db.execute("PRAGMA user_version").fetchone()[0] == version, "Unexpected schema version")
                require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                        and not db.execute("PRAGMA foreign_key_check").fetchone(), "Invalid rehearsal database")
                return [db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] for table in
                        ("users", "assets", "generation_jobs", "credit_ledger", "credit_wallets",
                         "job_credit", "user_provider_keys", "server_provider_config")]
        before = inventory(27)
        schema["Database"](copy).migrate()
        require(before == inventory(28), "Rehearsal inventory mismatch")
        print("verified migration on isolated copy 27 -> 28", before, flush=True)


def counts(data):
    with sqlite3.connect((data / "accounts.sqlite3").as_uri() + "?mode=ro", uri=True) as db:
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite check failed")
        require(not db.execute("SELECT 1 FROM generation_jobs WHERE status IN ('queued','running') LIMIT 1").fetchone(),
                "Wait for active tasks")
        return [db.execute("SELECT count(*) FROM " + t).fetchone()[0]
                for t in ("users", "assets", "credit_ledger")]


def snapshots(rain):
    root = Path("/var/backups/banana3-rain" if rain else "/home/ubuntu/banana3-backups/automatic-v1")
    started = time.time()
    for op in ("run", "drill"):
        if rain:
            command("/opt/banana3/backup/run", op)
        else:
            command("sudo", "-n", "systemctl", "start", f"banana3-backup@{op}.service")
    def read(name):
        path = root / (name + ".json")
        report = json.loads(path.read_text())
        require(path.stat().st_mtime >= started and report["ok"], "Missing fresh backup report")
        return report
    source = read("run-source")
    result = {}
    for target in ("local", "r2"):
        saved, drill = read("run-" + target), read("drill-" + target)
        require(saved["snapshot"] == drill["snapshot"] and saved["database_sha256"] == source["database_sha256"]
                and drill["assets"] == source["assets"] and not drill["pending_jobs"], "Backup mismatch")
        result[target] = saved["snapshot"]
        print(target, saved["snapshot"][:12], "users/assets/ledger/keys",
              drill["users"], drill["assets"], drill["ledger"], drill["keys_checked"], flush=True)
    return result


def health_request(host):
    return urllib.request.Request("http://127.0.0.1:8765/api/health", headers={"Host": host})


def release(site, phase, rev, run, hashes, archive, host):
    import fcntl
    require(site in ("rain", "oracle") and re.fullmatch("[0-9a-f]{40}", rev)
            and re.fullmatch("[0-9a-f]{32}", run), "Bad release parameters")
    rain = site == "rain"
    app = Path("/opt/banana3/app" if rain else "/home/ubuntu/banana3")
    data = Path("/var/lib/banana3" if rain else "/home/ubuntu/banana3-data")
    service = "banana3-rain" if rain else "banana3"
    expected = "banana3-rain-test" if rain else "banana3"
    base = Path("/opt/banana3/releases" if rain else "/home/ubuntu/banana3-releases")
    base.mkdir(mode=0o700, exist_ok=True)
    lock = (base / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stage = base / run
    os.chdir(app)
    def check():
        command("systemctl", "is-active", service)
        pid = command("systemctl", "show", service, "-p", "MainPID", "--value")
        env = dict(s.split("=", 1) for s in Path("/proc", pid, "environ").read_text().split("\0") if "=" in s)
        require(env.get("NB_WEB_R2_NAMESPACE", "banana3") == expected and env.get("NB_WEB_DATA_DIR") == str(data)
                and all(env.get("NB_WEB_R2_" + k) for k in ("BUCKET", "ENDPOINT", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY")),
                "Site configuration mismatch")
        require(Path("/proc", pid, "cwd").resolve() == app, "Unexpected working directory")
        require(counts(data)[0] > 0, "Missing users")
    check()
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with local.open(health_request(host), timeout=5) as response:
        require(json.load(response)["status"] == "ok", "Preflight health check failed")
    front = "webapp/frontend/dist/"
    def verify(root):
        for name, sha in hashes.items():
            require(digest(root / name) == sha, "Mismatch: " + name)
    if not rain:
        require(command("git", "branch", "--show-current") == "main" and not command("git", "status", "--porcelain"),
                "Production checkout is not clean main")
    if phase == "prepare":
        stage.mkdir(mode=0o700)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for item in tar:
                name = item.name
                require(item.isfile() and name in hashes and not Path(name).is_absolute()
                        and ".." not in Path(name).parts, "Unexpected package member")
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    shutil.copyfileobj(tar.extractfile(item), output)
        verify(stage)
        deps = "webapp/backend/requirements.txt"
        require(digest(app / deps) == hashes[deps], "Review dependencies separately")
        rehearse_upgrade(app, stage, data)
        if not rain:
            command("git", "fetch", "origin", "main")
            require(command("git", "rev-parse", "FETCH_HEAD") == rev, "Remote main changed")
            command("git", "merge-base", "--is-ancestor", "HEAD", rev)
            require(not command("git", "diff", "--name-only", "HEAD", rev, "--", "prompt_styles",
                                "style_presets", "config.json", "outputs", "web_data"), "Protected paths changed")
            (stage / "previous").write_text(command("git", "rev-parse", "HEAD"))
        else:
            for folder in ("app/api", "app/core", "webapp/backend"):
                require(all(str(p) in hashes for p in Path(folder).glob("*.py")), "Review removed modules")
            if (base / "current.json").exists():
                previous = json.loads((base / "current.json").read_text())
                require(all(digest(app / k) == v for k,v in previous["hashes"].items()), "Rain checkout drift")
            else:
                verify(app)  # Initial adoption only if already identical.
        command(str(app / ("../venv/bin/python" if rain else ".venv-web/bin/python")), "-B", "-c",
                "import sys;sys.path.insert(0,sys.argv[1]);import webapp.backend.main", str(stage))
        (stage / "revision").write_text(rev)
        (stage / "original.json").write_text(json.dumps({
            k: digest(app / k) if (app / k).exists() else None for k in hashes
        }))
        return
    require((stage / "revision").read_text() == rev, "Wrong staging directory")
    verify(stage)
    original = json.loads((stage / "original.json").read_text())
    require(all((digest(app / k) if (app / k).exists() else None) == v for k,v in original.items()),
            "Site changed during release")
    marker = stage / "backups.json"
    if phase == "backup":
        marker.write_text(json.dumps(snapshots(rain)))
        return
    require(phase == "apply" and set(json.loads(marker.read_text())) == {"local", "r2"}
            and time.time() - marker.stat().st_mtime < 3600, "Fresh verified backups required")
    if not rain:
        require(command("git", "rev-parse", "HEAD") == (stage / "previous").read_text(), "Checkout changed")
    def changed(name):
        path = app / name
        require(path.resolve().is_relative_to(app) and not path.is_symlink(), "Unsafe destination")
        return not path.exists() or digest(path) != hashes[name]
    updates = [k for k in hashes if changed(k)]
    restart = any(not k.startswith(front) for k in updates)
    def install(name):
        dest = app / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            old = stage / "old" / name
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, old)
        tmp = dest.with_name(dest.name + "." + run)
        shutil.copyfile(stage / name, tmp)
        tmp.chmod(0o644)
        tmp.replace(dest)
    if restart:
        command("sudo", "-n", "systemctl", "stop", service)
    try:
        before = counts(data)
        if not rain:
            command("git", "merge", "--ff-only", rev)
        for name in sorted(updates, key=lambda k: k == front + "index.html"):
            if rain or name.startswith(front):
                install(name)
        verify(app)
    finally:
        if restart:
            command("sudo", "-n", "systemctl", "start", service)
    for _ in range(30):
        try:
            with local.open(health_request(host), timeout=2) as response:
                if json.load(response)["status"] == "ok":
                    break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Health check failed")
    check()
    require(all(a >= b for a,b in zip(counts(data),before)), "Data count decreased")
    record = stage / "applied.json"
    record.write_text(json.dumps(dict(revision=rev, hashes=hashes)))
    tmp = stage / "current.tmp"
    shutil.copyfile(record, tmp)
    tmp.replace(base / "current.json")
    print("verified", rev, expected, "changed", len(updates), "restart", restart, "counts", counts(data))
