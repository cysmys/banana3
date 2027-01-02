"""Keep the lab's audit hook, environment and spawned workers out of the pytest process."""

import json
import os
import subprocess
import sys
from pathlib import Path

from webapp.tools.mock_api import CASES


ROOT = Path(__file__).resolve().parents[3]


def test_mock_lab_guard():
    # Exercise the registered audit policy directly, without making a connection or DNS lookup.
    code = """
import sys
from webapp.tools.mock_api import restrict_network
restrict_network(12345)
sys.audit('socket.connect', None, ('127.0.0.1', 12345))
for name, args in [
    ('socket.connect', (None, ('127.0.0.1', 8000))),
    ('socket.connect', (None, ('192.0.2.1', 12345))),
    ('socket.getaddrinfo', ('blocked.invalid', 443)),
    ('socket.sendto', (None, ('::1', 12345))),
]:
    try:
        sys.audit(name, *args)
    except PermissionError:
        continue
    raise RuntimeError('network guard failed')
"""
    subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, timeout=15, check=True)


def test_mock_lab_scenarios(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NB_", "AWS_", "R2_"))}
    reserved = tmp_path / "must-not-be-used"
    temp = tmp_path / "lab"
    temp.mkdir()
    env.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), NB_WEB_DATA_DIR=str(reserved),
               NB_WEB_API_BASE_URL="invalid-url", NB_WEB_R2_BUCKET="invalid-test-setting",
               NB_WEB_COOKIE_SECURE="invalid")
    proc = subprocess.run([sys.executable, "-B", "-m", "webapp.tools.mock_lab", "--delay", "0.01", "0.03"],
                          cwd=ROOT, env=env, timeout=300, check=True, stdout=subprocess.PIPE, text=True)
    rows = [json.loads(line) for line in proc.stdout.splitlines()]
    assert rows.pop() == {"passed": len(CASES), "mock_requests": len(CASES)}
    assert [item["case"] for item in rows] == list(CASES)
    assert sum(item["status"] == "succeeded" for item in rows) == 5
    assert all(item["charge"] == ("0.40" if item["status"] == "succeeded" else "0.00") for item in rows)
    assert not reserved.exists()
    assert not list(temp.glob("banana-mock-*"))
