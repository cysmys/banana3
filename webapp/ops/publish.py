"""Run from the repository root. See DEPLOYMENT.md. No credentials in the bundle."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import uuid


def git(*args):
    return subprocess.check_output(["git", *args])


def bundle(rev):
    front = Path("webapp/frontend")
    files = {}
    for name in git("ls-tree", "-r", "--name-only", rev, "app", "webapp").decode().splitlines():
        if re.fullmatch(r"(?:(?:app/api|app/core|webapp/backend)/\w+\.py|(?:app|webapp)/__init__\.py|webapp/backend/requirements\.txt)", name):
            files[name] = git("show", f"{rev}:{name}")
    # Build into a fresh directory. Never include old dist files or the working tree.
    with tempfile.TemporaryDirectory(dir=front) as tmp:
        out = Path(tmp).resolve()
        subprocess.run([shutil.which("npm.cmd" if os.name == "nt" else "npm"), "run", "build",
                        "--", "--outDir", str(out)], cwd=front, check=True)
        for path in out.rglob("*"):
            if path.is_file():
                name = path.relative_to(out).as_posix()
                if not re.fullmatch(r"index\.html|assets/[\w.-]+\.(?:js|css|webp)", name):
                    raise ValueError("Unexpected public asset: " + name)
                files["webapp/frontend/dist/" + name] = path.read_bytes()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return stream.getvalue(), {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}


def ssh(site, phase, rev, run, hashes, archive):
    prefix = "NB_RELEASE_" + site.upper()
    host = os.environ[prefix + "_IP"]
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
        raise ValueError("Expected IPv4 address")
    user = "root" if site == "rain" else "ubuntu"
    binary = os.environ.get("NB_RELEASE_SSH", "ssh")
    cmd = [binary, "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
           "-o", "UpdateHostKeys=no", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
           "-o", "ServerAliveInterval=20", "-i", os.environ[prefix + "_KEY"],
           user + "@" + host, "python3 -B -"]
    source = Path(__file__).with_name("release_host.py").read_bytes()
    args = site, phase, rev, run, hashes, archive if phase == "prepare" else b"", host
    subprocess.run(cmd, input=source + b"\nrelease(*" + repr(args).encode() + b")\n", check=True)
    if phase == "apply":
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = "https://" + host
        with direct.open(url + "/api/health", timeout=20) as response:
            if json.load(response).get("status") != "ok":
                raise RuntimeError("Public health failed")
        prefix = "webapp/frontend/dist/"
        for name, digest in hashes.items():
            if name.startswith(prefix):
                path = name[len(prefix):]
                with direct.open(url + "/" + ("" if path == "index.html" else path), timeout=30) as response:
                    if hashlib.sha256(response.read()).hexdigest() != digest:
                        raise RuntimeError("Public asset mismatch: " + path)
        print(site, "public HTTPS and assets verified", flush=True)


def publish(sites, rev, run, hashes, archive):
    for phase in ("prepare", "backup", "apply"):
        for site in sites:
            print(site, phase, rev, run, flush=True)
            ssh(site, phase, rev, run, hashes, archive)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=("rain", "oracle", "both"))
    args = parser.parse_args()
    rev = git("rev-parse", "HEAD").decode().strip()
    if git("ls-remote", "origin", "refs/heads/main").decode().split()[0] != rev:
        raise SystemExit("HEAD must match origin/main")
    if git("status", "--porcelain", "--", "app", "webapp"):
        raise SystemExit("Commit app and webapp changes first")
    archive, hashes = bundle(rev)
    if git("diff", "--name-only", rev, "--", "app", "webapp"):
        raise SystemExit("Source changed during build")
    publish(("rain", "oracle") if args.target == "both" else (args.target,),
            rev, uuid.uuid4().hex, hashes, archive)
