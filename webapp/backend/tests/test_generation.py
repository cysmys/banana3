import base64
import io
import json
import secrets
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend import provider as provider_module
from webapp.backend.generation_settings import GenerationSettings
from webapp.backend.jobs import GenerationBody
from webapp.backend.main import create_app
from webapp.backend.provider import ImageProvider, ProviderError, download_public_image, safe_usage
from webapp.backend.settings import WebSettings
from webapp.backend.worker import run_claimed

ORIGIN = {"Origin": "http://testserver"}


def png(size=(8, 8), color="white"):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def generation_app(tmp_path, bootstrap_password, monkeypatch):
    monkeypatch.setenv("NB_WEB_CONFIG_ENCRYPTION_KEY", Fernet.generate_key().decode())
    return create_app(WebSettings(tmp_path / "web", cookie_secure=False, allowed_origins=("http://testserver",)),
                      frontend_dir=tmp_path / "no-build", bootstrap_password=bootstrap_password,
                      generation_settings=GenerationSettings(base_url="https://provider.invalid/v1",
                                                             api_key=secrets.token_urlsafe(24), vision_model="mock-vision"),
                      start_worker=False)


def sign_in(client, username, password):
    response = client.post("/api/auth/login", headers=ORIGIN, json={"username": username, "password": password})
    assert response.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def submit(client, headers, body, key=None):
    return client.post("/api/jobs", headers={**headers, "Idempotency-Key": key or str(uuid4())}, json=body)


def upload(client, headers, data=None, kind="upload"):
    return client.post(f"/api/assets?kind={kind}", content=data or png(),
                       headers={**headers, "Content-Type": "image/png"})


class FakeProvider:
    def __init__(self, error=None):
        self.calls = 0
        self.error = error

    def generate(self, messages):
        self.calls += 1
        assert messages[0]["role"] == "user"
        if self.error:
            raise ProviderError(self.error)
        return [png()], {"actual_cost_cny": "0.25"}


@pytest.mark.parametrize("individual", [True, False])
def test_internal_credit_lifecycle(generation_app, bootstrap_password, individual):
    with TestClient(generation_app) as admin:
        ah = sign_in(admin, "admin", bootstrap_password)
        user = admin.post("/api/admin/users/auto", headers=ah).json()["user"]
        uid = user["id"]
        issued = admin.post(f"/api/admin/users/{uid}/copy-password", headers=ah).json()["password"]
        with TestClient(generation_app) as client:
            store = generation_app.state.server_config
            if individual:
                store.set_user_key(uid, "test-user-key")
            uh = sign_in(client, user["username"], issued)
            assert client.get("/api/quota").json()["cny"] == "20.00"
            assert client.get("/api/admin/users/" + uid + "/credits").status_code == 403
            assert client.patch("/api/admin/credits/price", headers=uh, json={"amount_cny": "1"}).status_code == 403
            assert admin.patch("/api/admin/credits/price", headers=ah, json={"amount_cny": "19.80"}).status_code == 200
            body = {"mode": "text_to_image", "prompt": "test"}
            key = str(uuid4())
            assert submit(client, uh, body, key).status_code == 202
            assert client.get("/api/quota").json()["available_cny"] == "0.20"
            assert submit(client, uh, body).status_code == 402
            jobs, assets = generation_app.state.jobs, generation_app.state.assets
            job = jobs.claim()
            assert store.for_job(job).api_key == ("test-user-key" if individual else store.defaults.api_key)
            run_claimed(job, jobs, assets, FakeProvider())
            run_claimed(job, jobs, assets, FakeProvider())
            assert client.get("/api/quota").json()["cny"] == "0.20"
            top = {"amount_cny": "5.00", "request_key": str(uuid4())}
            path = f"/api/admin/users/{uid}/credits"
            assert admin.post(path, headers=ah, json=top).json()["cny"] == "5.20"
            assert admin.post(path, headers=ah, json=top).json()["cny"] == "5.20"
            assert submit(client, uh, body).status_code == 402
            assert admin.patch("/api/admin/credits/price", headers=ah, json={"amount_cny": "0.40"}).status_code == 200
            assert submit(client, uh, body).status_code == 202
            run_claimed(jobs.claim(), jobs, assets, FakeProvider("api_error"))
            assert client.get("/api/quota").json()["available_cny"] == "5.20"
            entries = admin.get(path).json()["entries"]
            assert [e["kind"] for e in entries] == ["topup", "generation", "initial"]
            assert entries[1]["amount_cny"] == "-19.80" and entries[1]["image_count"] == 1
            from webapp.backend.records import usage_report
            report = usage_report(jobs.db, uid, 0, int(time.time()) + 60, 0, 50)
            assert next(r for r in report["items"] if r["id"] == job["id"])["charged_cny"] == "19.80"


@pytest.mark.parametrize("status,code", [(401, "api_unauthorized"), (403, "api_forbidden"),
                                         (429, "api_rate_limited")])
def test_key_routing_and_no_fallback(generation_app, bootstrap_password, monkeypatch, status, code):
    with TestClient(generation_app) as admin:
        ah = sign_in(admin, "admin", bootstrap_password)
        user = admin.post("/api/admin/users/auto", headers=ah).json()["user"]
        uid = user["id"]
        password = admin.post(f"/api/admin/users/{uid}/copy-password", headers=ah).json()["password"]
        client = TestClient(generation_app)
        uh = sign_in(client, user["username"], password)
        jobs, store = generation_app.state.jobs, generation_app.state.server_config
        body = {"mode": "text_to_image", "prompt": "test"}
        private = secrets.token_urlsafe(32)
        store.set_user_key(uid, private)
        response = submit(client, uh, body)
        assert response.status_code == 202
        assert private not in response.text and store.defaults.api_key not in response.text
        assert "_key_source" not in response.text
        job = jobs.claim()
        assert job["key_source"] == "individual"
        calls = []

        def unauthorized(request):
            calls.append(request.headers["authorization"])
            return httpx.Response(status)

        client_type = httpx.Client
        with monkeypatch.context() as m:
            m.setattr(provider_module.httpx, "Client", lambda **kwargs: client_type(
                transport=httpx.MockTransport(unauthorized), **kwargs))
            run_claimed(job, jobs, generation_app.state.assets, ImageProvider(store.for_job(job)))
        assert calls == ["Bearer " + private]
        assert jobs.get(uid, job["id"])["error_code"] == code
        assert client.get("/api/quota").json()["available_cny"] == "20.00"
        assert submit(client, uh, body).status_code == 202
        store.set_user_key(uid, None)
        queued = jobs.claim()
        assert not store.for_job(queued).configured
        assert not store.for_job(dict(queued, key_source=None)).configured
        jobs.fail(queued, "provider_unconfigured")
        assert submit(client, uh, body).status_code == 202
        new = jobs.claim()
        assert store.for_job(new).api_key == store.defaults.api_key
        store.set_user_key(uid, private)
        assert not store.for_job(new).configured
        jobs.fail(new, "provider_unconfigured")
        with store.db.transaction() as conn:
            conn.execute("UPDATE user_provider_keys SET encrypted_key='invalid' WHERE user_id=?", (uid,))
        assert submit(client, uh, body).json()["error"]["code"] == "individual_key_invalid"
        assert client.get("/api/quota").json()["available_cny"] == "20.00"
        client.close()


def test_assets_isolation_validation_and_csrf(generation_app, bootstrap_password):
    with TestClient(generation_app) as admin:
        headers = sign_in(admin, "admin", bootstrap_password)
        assert admin.post("/api/assets", content=png(), headers={"Content-Type": "image/png"}).status_code == 403
        assert admin.post("/api/assets", content=b"bad", headers={**headers, "Content-Type": "image/png"}).status_code == 415
        assert admin.post("/api/assets", content=png(), headers={**headers, "Content-Type": "image/jpeg"}).status_code == 415
        assert upload(admin, headers, png((5000, 5000))).status_code == 413
        asset = upload(admin, headers).json()["asset"]
        assert asset["width"] == 8
        assert asset["media_type"] == "image/webp"
        assert admin.get(f"/api/assets/{asset['id']}/content").headers["content-type"] == "image/webp"
        assert admin.get(f"/api/assets/{asset['id']}/thumbnail").headers["content-type"] == "image/jpeg"
        password = secrets.token_urlsafe(24)
        created = admin.post("/api/admin/users", headers=headers, json={"username": "artist", "password": password})
        assert created.status_code == 201
        from cryptography.fernet import Fernet
        store = generation_app.state.server_config
        store.encryption_key = Fernet.generate_key().decode()
        store.set_user_key(created.json()["user"]["id"], "test-user-key")
        other = TestClient(generation_app)
        try:
            other_headers = sign_in(other, "artist", password)
            assert other.get(f"/api/assets/{asset['id']}").status_code == 404
            assert other.get(f"/api/assets/{asset['id']}/content").status_code == 404
            assert other.get(f"/api/assets/{asset['id']}/thumbnail").status_code == 404
            assert submit(other, other_headers, {"mode": "image_to_image", "prompt": "edit",
                                                 "source_asset_id": asset["id"]}).status_code == 404
        finally:
            other.close()


def test_modes_idempotency_and_results(generation_app, bootstrap_password):
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        source = upload(client, headers).json()["asset"]["id"]
        mask = upload(client, headers, kind="mask").json()["asset"]["id"]
        cases = [
            {"mode": "text_to_image", "prompt": "room"},
            {"mode": "image_to_image", "prompt": "edit", "source_asset_id": source},
            {"mode": "inpaint", "prompt": "local", "source_asset_id": source, "mask_asset_id": mask},
            {"mode": "upscale", "resolution": "4K", "source_asset_id": source},
        ]
        for body in cases:
            key = str(uuid4())
            response = submit(client, headers, body, key)
            assert response.status_code == 202
            job_id = response.json()["job"]["id"]
            assert client.get(f"/api/job-requests/{key}").json()["job"]["id"] == job_id
            assert any(item["id"] == job_id for item in client.get("/api/jobs?active=true").json()["jobs"])
            assert submit(client, headers, body, key).json()["job"]["id"] == job_id
            assert submit(client, headers, {**body, "prompt": "different"}, key).status_code == 409
            job = generation_app.state.jobs.claim()
            fake = FakeProvider()
            run_claimed(job, generation_app.state.jobs, generation_app.state.assets, fake)
            run_claimed(job, generation_app.state.jobs, generation_app.state.assets, fake)
            result = client.get(f"/api/jobs/{job_id}").json()["job"]
            assert result["status"] == "succeeded"
            assert all(item["id"] != job_id for item in client.get("/api/jobs?active=true").json()["jobs"])
            assert len(result["results"]) == 1 and fake.calls == 1
            assert result["results"][0]["unread"] is True
            viewed = "/api/assets/" + result["results"][0]["id"] + "/viewed"
            assert client.post(viewed).status_code == 403
            for _ in range(2):
                assert client.post(viewed, headers=headers).status_code == 200
            assert client.get(f"/api/jobs/{job_id}").json()["job"]["results"][0]["unread"] is False
            assert result["usage"]["actual_cost_cny"] == "0.25"
            assert client.get(f"/api/assets/{result['results'][0]['id']}/content").status_code == 200
        assert len(client.get("/api/jobs").json()["jobs"]) == 4
        assert submit(client, headers, {"mode": "inpaint", "prompt": "x", "source_asset_id": source}).status_code == 422
        assert submit(client, headers, {"mode": "upscale", "source_asset_id": source}).status_code == 422


def test_compact_photo_and_lossless_masks():
    from app.api.image_codec import pil_to_qimage
    from app.api.prompt_builder import build_analyze_messages, build_generation_messages
    from app.core.models import EditMode, GenerateParams, MaskSendStrategy

    photo = pil_to_qimage(Image.new("RGB", (1800, 900), "white"))
    transparent = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    transparent.putpixel((4, 4), (255, 0, 0, 255))
    mask = pil_to_qimage(transparent)
    for source, fmt, size in [(photo, "JPEG", (1500, 750)), (mask, "PNG", (32, 32))]:
        url = build_analyze_messages(source, compact=True)[0]["content"][1]["image_url"]["url"]
        with Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) as image:
            assert (image.format, image.size) == (fmt, size)
            if fmt == "PNG":
                assert image.convert("RGBA").tobytes() == transparent.tobytes()
    base = pil_to_qimage(Image.new("RGB", (32, 32), "white"))
    messages = build_generation_messages(GenerateParams(prompt="test", mode=EditMode.INPAINT),
                                         base, mask, [], MaskSendStrategy.DUAL_BW_MASK, compact=True)
    urls = [part["image_url"]["url"] for part in messages[0]["content"] if part["type"] == "image_url"]
    assert urls[0].startswith("data:image/jpeg") and urls[1].startswith("data:image/png")
    with Image.open(io.BytesIO(base64.b64decode(urls[1].split(",")[1]))) as image:
        assert image.getpixel((4, 4))[0] == 255 and image.getpixel((5, 4))[0] == 0


def test_main_reference_dispatch(generation_app, bootstrap_password):
    class Capture(FakeProvider):
        def generate(self, messages):
            self.content = messages[0]["content"]
            return super().generate(messages)

    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        source = upload(client, headers).json()["asset"]["id"]
        mask = upload(client, headers, kind="mask").json()["asset"]["id"]
        ref = upload(client, headers, png((1000, 500), "red")).json()["asset"]["id"]
        jobs = generation_app.state.jobs
        for mode, expected in [("text_to_image", 1), ("image_to_image", 2), ("inpaint", 3)]:
            body = dict(mode=mode, prompt="窗户换成参考款式", reference_asset_id=ref)
            if mode != "text_to_image":
                body["source_asset_id"] = source
            if mode == "inpaint":
                body["mask_asset_id"] = mask
                assert submit(client, headers, dict(body, reference_asset_id=mask)).status_code == 400
            assert submit(client, headers, body).status_code == 202
            fake = Capture()
            run_claimed(jobs.claim(), jobs, generation_app.state.assets, fake)
            assert fake.calls == 1
            urls = [part["image_url"]["url"] for part in fake.content if part["type"] == "image_url"]
            assert len(urls) == expected and all(u.startswith("data:image/jpeg;base64,") for u in urls)
            assert "窗户" in fake.content[0]["text"] and "参考图" in fake.content[-2]["text"]
            if mode == "inpaint":
                assert "蒙版内" in fake.content[-2]["text"]
            with Image.open(io.BytesIO(base64.b64decode(urls[-1].split(",")[1]))) as image:
                assert image.size == (800, 400) and image.getpixel((0, 0))[0] > 240


def test_failures_and_timeout_never_requeue(generation_app, bootstrap_password, monkeypatch):
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        jobs, assets = generation_app.state.jobs, generation_app.state.assets
        for code in ("api_error", "invalid_response", "download_failed", "api_timeout"):
            job_id = submit(client, headers, {"mode": "text_to_image", "prompt": "test"}).json()["job"]["id"]
            job = jobs.claim()
            run_claimed(job, jobs, assets, FakeProvider(code))
            result = jobs.get(job["owner_id"], job_id)
            assert result["error_code"] == code
            assert result["status"] == ("timed_out" if code == "api_timeout" else "failed")
            assert jobs.claim() is None
        job_id = submit(client, headers, {"mode": "text_to_image", "prompt": "save"}).json()["job"]["id"]
        job = jobs.claim()
        monkeypatch.setattr(assets, "save_results", lambda *args: (_ for _ in ()).throw(OSError()))
        run_claimed(job, jobs, assets, FakeProvider())
        assert jobs.get(job["owner_id"], job_id)["error_code"] == "save_failed"
        job_id = submit(client, headers, {"mode": "text_to_image", "prompt": "timeout"}).json()["job"]["id"]
        job = jobs.claim()
        with jobs.db.transaction() as conn:
            conn.execute("UPDATE generation_jobs SET deadline=? WHERE id=?", (int(time.time()) - 1, job_id))
        assert jobs.claim() is None
        assert jobs.get(job["owner_id"], job_id)["status"] == "timed_out"


def test_concurrency_limits(generation_app, bootstrap_password):
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        jobs = generation_app.state.jobs
        order = [submit(client, headers, {"mode": "text_to_image", "prompt": str(i)}).json()["job"]["id"]
                 for i in range(5)]
        first = jobs.claim()
        assert first["id"] == order[0]
        assert first and jobs.claim() is None  # One running job per user.
        rejected = submit(client, headers, {"mode": "text_to_image", "prompt": "sixth"})
        assert rejected.status_code == 429 and rejected.json()["error"]["code"] == "queue_full"
        with jobs.db.connection() as conn:
            assert conn.execute("SELECT deadline-started_at FROM generation_jobs WHERE id=?",
                                (first["id"],)).fetchone()[0] == 180
        password = secrets.token_urlsafe(24)
        created = client.post("/api/admin/users", headers=headers, json={"username": "artist", "password": password})
        assert created.status_code == 201
        user_id = created.json()["user"]["id"]
        from cryptography.fernet import Fernet
        store = generation_app.state.server_config
        store.encryption_key = Fernet.generate_key().decode()
        store.set_user_key(user_id, "test-user-key")
        other = TestClient(generation_app)
        try:
            other_headers = sign_in(other, "artist", password)
            assert other.get(f"/api/jobs/{first['id']}").status_code == 404
            assert submit(other, other_headers, {"mode": "text_to_image", "prompt": "other"}).status_code == 202
            second = jobs.claim()
            assert second["owner_id"] == user_id
            assert jobs.claim() is None
            run_claimed(first, jobs, generation_app.state.assets, FakeProvider())
            result = jobs.get(first["owner_id"], first["id"])["results"][0]
            assert other.post(f"/api/assets/{result['id']}/viewed", headers=other_headers).status_code == 404
            for expected in order[1:]:
                current = jobs.claim()
                assert current["id"] == expected and jobs.claim() is None
                jobs.fail(current, "test_failure")
            assert jobs.claim() is None
            assert client.patch(f"/api/admin/users/{user_id}", headers=headers, json={"enabled": False}).status_code == 200
            fake = FakeProvider()
            run_claimed(second, jobs, generation_app.state.assets, fake)
            assert fake.calls == 0
            assert jobs.get(user_id, second["id"])["error_code"] == "dispatch_rejected"
        finally:
            other.close()
        assert jobs.claim() is None


def test_monitor(generation_app, bootstrap_password):
    path = "/api/admin/monitor"
    with TestClient(generation_app) as admin:
        assert admin.get(path).status_code == 401
        ah = sign_in(admin, "admin", bootstrap_password)
        assert admin.get(path).json()["logged"] == 0
        admin.post("/api/admin/users", headers=ah,
                   json={"username": "viewer", "password": bootstrap_password}).raise_for_status()
        monitor = generation_app.state.monitor
        with httpx.Client(transport=admin._transport, base_url="http://testserver") as user:
            sign_in(user, "viewer", bootstrap_password)
            uh = sign_in(user, "viewer", bootstrap_password)
            assert user.get(path+"?users=true").status_code == 403
            assert "users" not in admin.get(path).json()
            submit(user, uh, {"mode": "text_to_image", "prompt": "secret draft"}).raise_for_status()
            job = generation_app.state.jobs.claim()
            submit(user, uh, {"mode": "text_to_image", "prompt": "secret draft"}).raise_for_status()
            res = admin.get(path+"?users=true")
            assert "secret draft" not in res.text and "token" not in res.text
            data = res.json()
            assert data["logged"] == data["online"] == 1
            assert data["running"] == data["queued"] == 1 and len(data["tasks"]) == 2
            row, = data["users"]
            assert row["running"] == row["queued"] == 1 and row["username"] == "viewer"
            assert monitor.snapshot(row["login"]+61)["away"] == 1
            assert monitor.snapshot(row["login"]+301, True, True)["users"][0]["state"] == "offline"
            user.get("/api/jobs?active=true")
            assert not monitor.seen
            user.get("/api/jobs?active=true", headers={"X-Workbench-Active":"1"})
            assert len(monitor.seen) == 1
            user.post("/api/auth/logout", headers=uh).raise_for_status()
            assert admin.get(path).json()["logged"] == 1
            generation_app.state.jobs.fail(job, "worker_failed")
            assert admin.get(path).json()["running"] == 0
            with generation_app.state.jobs.db.transaction() as conn:
                conn.execute("UPDATE users SET enabled=0 WHERE username='viewer'")
            data = admin.get(path).json()
            assert not data["logged"] and data["queued"] == 1
    assert not monitor.thread.is_alive()


def test_linux_counters(tmp_path):
    from webapp.backend.monitor import linux_totals
    (tmp_path / "stat").write_text("cpu  10 5 20 50 7 2 3 3 5 2\ncpu0 1 2 3 4 5 6 7 8\n")
    (tmp_path / "meminfo").write_text("MemTotal: 4000 kB\nMemFree: 50 kB\nMemAvailable: 1600 kB\n")
    assert linux_totals(tmp_path) == (100, 57, 4000*1024, 1600*1024)


def test_monitor_metrics(generation_app, bootstrap_password, monkeypatch):
    from webapp.backend import monitor
    with TestClient(generation_app) as admin:
        sign_in(admin, "admin", bootstrap_password)
        generation_app.state.monitor.stop()
        m = monitor.Monitor(generation_app.state.jobs)
        samples = iter([(100, 30, 1000, 600), (200, 55, 1000, 400)])
        monkeypatch.setattr(monitor, "system_totals", lambda: next(samples))
        m.tick()
        assert m.resources["cpu"] is None
        m.tick()
        assert m.resources["cpu"] == 75 and m.resources["memory"]["percent"] == 60
        def unavailable():
            raise OSError()
        monkeypatch.setattr(monitor, "system_totals", unavailable)
        m.tick()
        assert m.history[-1]["cpu"] is None and m.history[-1]["memory"] is None


def test_admin_task_limits(generation_app, bootstrap_password):
    path = "/api/admin/task-limits"
    with TestClient(generation_app) as admin:
        assert admin.get(path).status_code == 401
        ah = sign_in(admin, "admin", bootstrap_password)
        assert admin.get(path).json() == dict(global_concurrency=100, user_concurrency=1,
                                              max_global_queue=500, max_user_queue=5)
        limits = dict(global_concurrency=2, user_concurrency=2, max_global_queue=4, max_user_queue=3)
        assert admin.patch(path, json=limits).status_code == 403
        password = secrets.token_urlsafe(24)
        admin.post("/api/admin/users", headers=ah, json={"username": "artist", "password": password}).raise_for_status()
        other = TestClient(generation_app)
        try:
            uh = sign_in(other, "artist", password)
            assert other.get(path).status_code == 403
            assert other.patch(path, headers=uh, json=limits).status_code == 403
            assert admin.patch(path, headers=ah, json=limits).json() == limits
            for invalid in (dict(user_concurrency=0), dict(global_concurrency=101), dict(max_user_queue=True),
                            dict(max_global_queue=501), dict(user_concurrency=3), dict(max_user_queue=1),
                            dict(max_user_queue=5), dict(max_global_queue=2), dict(global_concurrency=1.5)):
                assert admin.patch(path, headers=ah, json=limits | invalid).status_code == 422
            assert admin.get(path).json() == limits
            jobs = generation_app.state.jobs
            body = dict(mode="text_to_image", prompt="test")
            for _ in range(3):
                submit(other, uh, body).raise_for_status()
            first, second = jobs.claim(), jobs.claim()
            assert first and second and jobs.claim() is None
            assert submit(other, uh, body).status_code == 429
            submit(admin, ah, body).raise_for_status()
            assert submit(admin, ah, body).status_code == 429
            assert jobs.claim() is None
            lower = dict(global_concurrency=1, user_concurrency=1, max_global_queue=1, max_user_queue=1)
            admin.patch(path, headers=ah, json=lower).raise_for_status()
            assert other.get("/api/quota").json()["available_cny"] == "18.80"
            assert jobs.get(first["owner_id"], first["id"])["status"] == "running"
            jobs.fail(first, "worker_failed")
            assert jobs.claim() is None
            jobs.fail(second, "worker_failed")
            third = jobs.claim()
            assert third["owner_id"] == first["owner_id"] and jobs.claim() is None
            admin.patch(path, headers=ah, json=limits).raise_for_status()
            assert jobs.claim()["owner_id"] != first["owner_id"]
        finally:
            other.close()
    with TestClient(generation_app) as restarted:
        sign_in(restarted, "admin", bootstrap_password)
        assert restarted.get(path).json() == limits


def test_global_queue_boundaries(generation_app, bootstrap_password):
    # Seed a snapshot at the limits without launching workers or issuing model requests.
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        jobs = generation_app.state.jobs
        now = int(time.time())
        with jobs.db.transaction() as conn:
            for i in range(100):
                uid = str(uuid4())
                conn.execute("""INSERT INTO users(id,username,password_hash,role,created_at,password_changed_at)
                    VALUES (?,?, '!', 'user', ?,?)""", (uid, f"queued{i}", now, now))
                for slot in range(5 if i < 99 else 4):
                    conn.execute("""INSERT INTO generation_jobs
                        (id,owner_id,idempotency_key,fingerprint,request_json,status,created_at,deadline)
                        VALUES (?,?,?,'fixture','{}',?,?,?)""",
                        (str(uuid4()), uid, str(uuid4()), "queued" if slot else "running", now, now + 180))
        body = {"mode": "text_to_image", "prompt": "boundary"}
        accepted = submit(client, headers, body)
        assert accepted.status_code == 202
        assert submit(client, headers, body).status_code == 429
        assert jobs.claim() is None
        with jobs.db.transaction() as conn:
            conn.execute("UPDATE generation_jobs SET status='failed' WHERE owner_id=? AND status='running'", (uid,))
        # The newly available global slot can now be claimed.
        assert jobs.claim() is not None
        assert jobs.claim() is None
        assert submit(client, headers, body).status_code == 202


def test_annotations_and_analysis_jobs(generation_app, bootstrap_password):
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        source = upload(client, headers, png((100, 80))).json()["asset"]["id"]
        jobs, assets = generation_app.state.jobs, generation_app.state.assets
        annotation = {"xmin": .1, "ymin": .2, "xmax": .7, "ymax": .8, "shape": "polygon",
                      "points": [[.1, .2], [.7, .3], [.5, .8]], "name": "沙发", "description": "浅色"}
        body = {"mode": "image_to_image", "source_asset_id": source, "annotations": [annotation]}
        assert submit(client, headers, {**body, "annotations": [{**annotation, "xmax": 2}]}).status_code == 422
        assert submit(client, headers, {**body, "mode": "inpaint"}).status_code == 422
        response = submit(client, headers, body)
        assert response.status_code == 202
        job = jobs.claim()
        class Capture(FakeProvider):
            def generate(self, messages):
                self.messages = messages
                return super().generate(messages)
            def analyze(self, messages, width, height):
                assert (width, height) == (100, 80)
                assert messages[0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
                self.calls += 1
                return [{"name": "沙发", "description": "浅色", "xmin": .1, "ymin": .2,
                         "xmax": .7, "ymax": .8}], {}
        fake = Capture()
        run_claimed(job, jobs, assets, fake)
        assert jobs.get(job["owner_id"], job["id"])["status"] == "succeeded"
        urls = [b["image_url"]["url"] for b in fake.messages[0]["content"] if b["type"] == "image_url"]
        assert len(urls) == 2 and all(u.startswith("data:image/jpeg;base64,") for u in urls)
        preview = client.post("/api/layout-preview", headers=headers, json=body).json()
        assert [image["url"] for image in preview["images"]] == urls
        response = submit(client, headers, {"mode": "analyze", "source_asset_id": source})
        assert response.status_code == 202
        job = jobs.claim()
        run_claimed(job, jobs, assets, fake)
        result = jobs.get(job["owner_id"], job["id"])
        assert result["status"] == "succeeded" and result["analysis"][0]["name"] == "沙发"
        assert result["source_asset_id"] == source and fake.calls == 2


def test_help_link_permissions_and_validation(generation_app, bootstrap_password):
    endpoint = "/api/admin/help-link"
    custom = {"url": "https://example.org/help?doc=1#intro"}
    with TestClient(generation_app) as client, TestClient(generation_app) as other:
        assert other.get("/api/help-link").status_code == 401
        headers = sign_in(client, "admin", bootstrap_password)
        assert client.get("/api/help-link").json()["url"] == "https://my.feishu.cn/wiki/Uzrkwfe7Bi8JHWkur8GcACESnfh"
        account = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        password = client.post(f"/api/admin/users/{account['id']}/copy-password", headers=headers).json()["password"]
        other_headers = sign_in(other, account["username"], password)
        assert other.patch(endpoint, headers=other_headers, json=custom).status_code == 403
        assert client.patch(endpoint, headers=ORIGIN, json=custom).status_code == 403
        assert client.patch(endpoint, headers=headers, json=custom).json() == custom
        for url in ("", "javascript:alert(1)", "http://example.org", "https://name:password@example.org"):
            assert client.patch(endpoint, headers=headers, json={"url": url}).status_code == 422
        assert other.get("/api/help-link").json() == custom


def test_analysis_prompt_is_admin_only_and_keeps_output_rules(generation_app, bootstrap_password):
    from app.api.prompt_builder import build_analyze_messages
    from app.api.image_codec import pil_to_qimage

    endpoint = "/api/admin/analysis-prompt"
    default = "请仔细分析这张图片中的主要物体、背景元素以及可独立修改的局部区域/部位。"
    custom = "优先识别衣柜和床头柜。"
    with TestClient(generation_app) as client, TestClient(generation_app) as other:
        headers = sign_in(client, "admin", bootstrap_password)
        account = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        password = client.post(f"/api/admin/users/{account['id']}/copy-password", headers=headers).json()["password"]
        other_headers = sign_in(other, account["username"], password)
        settings = client.get(endpoint).json()
        assert settings["template"] == default
        suffix = settings["suffix"]
        assert "bbox" in suffix and "JSON" in suffix
        assert client.patch(endpoint, headers=headers, json={"template": custom, "suffix": "override"}).status_code == 422
        assert other.get(endpoint).status_code == 403
        assert other.patch(endpoint, headers=other_headers, json={"template": custom}).status_code == 403
        assert client.patch(endpoint, headers=ORIGIN, json={"template": custom}).status_code == 403
        assert client.patch(endpoint, headers=headers, json={"template": "  "}).status_code == 422
        assert client.patch(endpoint, headers=headers, json={"template": custom}).status_code == 200
        assert client.get(endpoint).json() == {"template": custom, "suffix": suffix}
        source = upload(client, headers).json()["asset"]["id"]
        assert submit(client, headers, {"mode": "analyze", "source_asset_id": source}).status_code == 202

        class Capture:
            def analyze(self, messages, width, height):
                self.text = messages[0]["content"][0]["text"]
                return [], {}

        fake = Capture()
        jobs = generation_app.state.jobs
        run_claimed(jobs.claim(), jobs, generation_app.state.assets, fake)
        desktop = build_analyze_messages(pil_to_qimage(Image.new("RGB", (8, 8))))[0]["content"][0]["text"]
        assert desktop.startswith(default + "\n") and "bbox" in desktop
        assert fake.text == desktop.replace(default, custom, 1)
        assert fake.text == custom + suffix


def test_camera_view_uses_admin_template_and_preserves_annotations(generation_app, bootstrap_password, monkeypatch):
    endpoint = "/api/admin/camera-prompt"
    with TestClient(generation_app) as client, TestClient(generation_app) as user:
        headers = sign_in(client, "admin", bootstrap_password)
        account = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        issued = client.post(f"/api/admin/users/{account['id']}/copy-password", headers=headers).json()["password"]
        user_headers = sign_in(user, account["username"], issued)
        template = "保持家具布局，向{direction}调整{angle}度。"
        default_template = client.get(endpoint).json()["template"]
        assert "拍摄主体为{subject}" in default_template
        assert user.get(endpoint).status_code == 403
        assert user.patch(endpoint, headers=user_headers, json={"template": template}).status_code == 403
        assert client.patch(endpoint, headers=ORIGIN, json={"template": template}).status_code == 403
        assert client.patch(endpoint, headers=headers, json={"template": "缺少参数"}).status_code == 422
        assert client.patch(endpoint, headers=headers, json={"template": template}).json() == {"template": template}
        assert client.get(endpoint).json()["template"] == template

        source = upload(client, headers, png((100, 80))).json()["asset"]["id"]
        annotation_url = f"/api/assets/{source}/annotations"
        annotation = {"xmin": .1, "ymin": .2, "xmax": .7, "ymax": .8, "name": "沙发"}
        assert client.patch(annotation_url, headers=headers, json={"annotations": [annotation]}).status_code == 200
        before = client.get(annotation_url).json()
        body = {"mode": "image_to_image", "source_asset_id": source, "aspect_ratio": "原图比例",
                "camera_view": {"direction": "左侧", "angle": 75, "subject": "电视柜"}}
        assert submit(client, headers, {**body, "source_asset_id": None}).status_code == 422
        assert submit(client, headers, {**body, "annotations": [annotation]}).status_code == 422
        for angle in (0, -1, 25.5, 91, 105):
            assert submit(client, headers, {**body, "camera_view": {"direction": "左侧", "angle": angle}}).status_code == 422
        for angle in range(15, 91, 15):
            GenerationBody.model_validate({**body, "camera_view": {"direction": "右侧", "angle": angle}})
        legacy = {**body, "camera_view": {"direction": "右侧", "angle": 70}}
        assert GenerationBody.model_validate(legacy).camera_view.angle == 70
        assert submit(client, headers, {**body, "camera_prompt_template": template}).status_code == 422
        key = str(uuid4())
        response = submit(client, headers, body, key)
        assert response.status_code == 202
        public_job = response.json()["job"]
        assert public_job["camera_view"] == body["camera_view"]
        assert template not in response.text
        assert submit(client, headers, body, key).json()["job"]["id"] == public_job["id"]

        jobs, assets = generation_app.state.jobs, generation_app.state.assets
        job = jobs.claim()
        messages_sent = []
        fake = FakeProvider()
        generate = fake.generate

        def capture(messages):
            messages_sent.extend(messages)
            return generate(messages)

        monkeypatch.setattr(fake, "generate", capture)
        run_claimed(job, jobs, assets, fake)
        assert jobs.get(job["owner_id"], job["id"])["status"] == "succeeded"
        text, image = messages_sent[0]["content"]
        assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert "保持家具布局，向左侧调整75度。拍摄主体为电视柜。" in text["text"]
        assert "沙发" not in text["text"]
        assert image["type"] == "image_url"
        assert client.get(annotation_url).json() == before
        client.patch(endpoint, headers=headers, json={"template": default_template}).raise_for_status()
        view = {"direction": "右侧", "angle": 50, "subject": "左侧餐柜"}
        assert submit(client, headers, {**body, "camera_view": view}).status_code == 202
        run_claimed(jobs.claim(), jobs, assets, fake)
        assert messages_sent[-1]["content"][0]["text"].startswith(
            "将拍摄机位围绕房间向右平移旋转50度，拍摄主体为左侧餐柜，生成参考图中同一个房间透视效果图。")


def test_calibrated_room_projection():
    from webapp.backend.room import room_camera
    room = [(.22,.2), (.78,.2), (.78,.76), (.22,.76), (.05,.92), (.95,.92)]
    camera = room_camera(room)
    assert camera(0, 0, 0) == pytest.approx(room[0])
    assert camera(1, 1, 0) == pytest.approx(room[2])
    assert camera(.5, 1, .6)[1] > camera(.5, 1, 0)[1]
    assert camera(.5, 0, .6)[1] < camera(.5, 0, 0)[1]
    with pytest.raises(ValueError):
        room_camera(room[:4] + [(.5, .5), (.8, .8)])


def test_box_preview_matches_dispatch_and_checks_ownership(generation_app, bootstrap_password):
    with TestClient(generation_app) as client, TestClient(generation_app) as other:
        headers = sign_in(client, "admin", bootstrap_password)
        user = client.post("/api/admin/users/auto", headers=headers).json()["user"]
        issued = client.post(f"/api/admin/users/{user['id']}/copy-password", headers=headers).json()["password"]
        other_headers = sign_in(other, user["username"], issued)
        endpoint = "/api/admin/layout-prompt"
        assert other.get(endpoint).status_code == 403
        assert other.patch(endpoint, headers=other_headers, json={"template": "x"}).status_code == 403
        assert client.patch(endpoint, headers=headers, json={"template": "保留门洞和柜体结构"}).status_code == 200
        assert client.get(endpoint).json()["template"] == "保留门洞和柜体结构"
        source = upload(client, headers, png((640, 480))).json()["asset"]["id"]
        ref = upload(client, headers, png((900, 450), "red")).json()["asset"]["id"]
        second = upload(client, headers, png(color="blue")).json()["asset"]["id"]
        foreign = upload(other, other_headers).json()["asset"]["id"]
        assert submit(client, headers, dict(mode="image_to_image", source_asset_id=source,
                                            prompt="更换款式", reference_asset_id=foreign)).status_code == 404
        box = dict(shape="box", name="衣柜", xmin=.4, xmax=.7, ymin=.1, ymax=1,
                   room=[[.22,.2],[.78,.2],[.78,.76],[.22,.76],[.05,.92],[.95,.92]], distance=.3,
                   depth=.3, yaw=-35, horizon=.5, faces={
                       "正面": {"description": "白色柜门", "reference_asset_id": ref},
                       "右侧面": {"description": "木饰面", "reference_asset_id": second},
                       "背面": {"description": "背板"}})
        plain = dict(shape="rect", name="背景墙", xmin=.1, xmax=.3, ymin=.1, ymax=.8)
        body = dict(mode="image_to_image", source_asset_id=source, annotations=[box, plain],
                    persist_annotations=False, prompt="现代卧室")
        preview_url = "/api/layout-preview"
        invalid = dict(box, faces={"底面": {"reference_asset_id": foreign}})
        assert client.post(preview_url, headers=headers, json=dict(body, annotations=[invalid])).status_code == 404
        assert submit(client, headers, dict(body, annotations=[invalid])).status_code == 404
        assert other.post(preview_url, headers=other_headers, json=body).status_code == 404
        path = f"/api/assets/{source}/annotations"
        assert client.patch(path, headers=headers, json={"annotations": body["annotations"]}).status_code == 200
        saved = client.get(path).json()
        assert saved["annotations"][0]["faces"]["右侧面"]["reference_asset_id"] == second
        preview = client.post(preview_url, headers=headers, json=body).raise_for_status().json()
        assert len(preview["images"]) == 4
        assert "背景墙" in str(preview["labels"]) and "背面（不可见）" in str(preview["labels"])
        urls = [image["url"] for image in preview["images"]]
        assert all(u.startswith("data:image/jpeg;base64,") for u in urls)
        assert urls[0] != urls[1]
        with Image.open(io.BytesIO(base64.b64decode(urls[0].split(",")[1]))) as image:
            assert image.getpixel((330, 240))[0] < 250
        assert urls[2].startswith("data:image/jpeg")
        jobs = generation_app.state.jobs
        assert jobs.claim() is None
        assert submit(client, headers, body).status_code == 202

        class Capture(FakeProvider):
            def generate(self, messages):
                self.content = messages[0]["content"]
                return super().generate(messages)

        fake = Capture()
        run_claimed(jobs.claim(), jobs, generation_app.state.assets, fake)
        assert fake.calls == 1
        assert [item["image_url"]["url"] for item in fake.content if item["type"] == "image_url"] == urls
        assert "保留门洞和柜体结构" in fake.content[0]["text"]
        assert "白色柜门" in fake.content[0]["text"] and "木饰面" in fake.content[0]["text"]
        assert client.get(path).json() == saved


def test_vision_response_uses_configured_model(monkeypatch):
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content":
            '[{"name":"chair","desc":"wood","bbox":[100,200,700,800]}]'}}]})
    client_type = httpx.Client
    monkeypatch.setattr(provider_module.httpx, "Client",
                        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs))
    config = GenerationSettings(base_url="https://provider.invalid/v1", api_key=secrets.token_urlsafe(24),
                                vision_model="mock-vision")
    regions, _ = ImageProvider(config).analyze([], 100, 80)
    assert requests[0]["model"] == "mock-vision" and len(requests) == 1
    assert regions[0]["xmin"] == pytest.approx(.2)


def test_provider_uses_one_request_and_safe_metadata(monkeypatch):
    calls = []
    data = base64.b64encode(png()).decode()
    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"images": [
            {"b64_json": data}]}}], "usage": {"total_tokens": 123, "actual_cost_cny": "0.25"}},
            headers={"x-request-id": "req-123"})
    client_type = httpx.Client
    monkeypatch.setattr(provider_module.httpx, "Client",
                        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs))
    config = GenerationSettings(base_url="https://provider.invalid/v1", api_key=secrets.token_urlsafe(24))
    images, usage = ImageProvider(config).generate([{"role": "user", "content": "test"}])
    assert len(calls) == 1 and images == [png()]
    assert usage["actual_cost_cny"] == "0.25" and usage["request_id"] == "req-123"
    assert "total_tokens" not in usage
    assert "actual_cost_cny" not in safe_usage({"balance": 20, "usage": {"total_tokens": 100}}, {})
    assert "request_id" not in safe_usage({"request_id": config.api_key}, {}, config.api_key)


@pytest.mark.parametrize(("status", "content", "code"), [
    (401, b"unauthorized", "api_unauthorized"),
    (403, b"forbidden", "api_forbidden"),
    (404, b"not found", "api_not_found"),
    (429, b"limited", "api_rate_limited"),
    (500, b"upstream error", "api_error"),
    (200, b"not json", "invalid_response"),
    (200, b'{"choices":[]}', "invalid_response"),
])
def test_provider_failure_does_not_retry(monkeypatch, status, content, code):
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(status, content=content)
    client_type = httpx.Client
    monkeypatch.setattr(provider_module.httpx, "Client",
                        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs))
    config = GenerationSettings(base_url="https://provider.invalid/v1", api_key=secrets.token_urlsafe(24))
    with pytest.raises(ProviderError, match=code):
        ImageProvider(config).generate([])
    assert len(calls) == 1


@pytest.mark.parametrize("dns_failure", [False, True])
def test_provider_rejects_unusable_dns_without_sending_request(monkeypatch, dns_failure):
    def resolve(*args, **kwargs):
        if dns_failure:
            raise socket.gaierror("test DNS failure")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    monkeypatch.setattr(provider_module.socket, "getaddrinfo", resolve)
    config = GenerationSettings(base_url="https://provider.invalid/v1",
                                api_key=secrets.token_urlsafe(24), enforce_public_dns=True)
    expected = "provider_dns_failed" if dns_failure else "provider_address_blocked"
    with pytest.raises(ProviderError, match=expected):
        ImageProvider(config).generate([])


def test_provider_timeout_does_not_retry(monkeypatch):
    calls = []
    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout", request=request)
    client_type = httpx.Client
    monkeypatch.setattr(provider_module.httpx, "Client",
                        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs))
    config = GenerationSettings(base_url="https://provider.invalid/v1", api_key=secrets.token_urlsafe(24))
    with pytest.raises(ProviderError, match="api_timeout"):
        ImageProvider(config).generate([])
    assert len(calls) == 1


def test_download_rejects_private_and_non_https(monkeypatch):
    monkeypatch.setattr(provider_module.socket, "getaddrinfo",
                        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))])
    for url in ("http://example.com/a", "https://example.com/a", "https://user@example.com/a",
                "https://example.com:8443/a"):
        with pytest.raises(ProviderError, match="download_failed"):
            download_public_image(url, 1000)


def test_download_revalidates_redirect_and_pins_address(monkeypatch):
    hosts = []
    def resolve(host, *args, **kwargs):
        hosts.append(host)
        address = "8.8.8.8" if host == "public.example" else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]
    class Redirect:
        def __init__(self, host, address):
            assert host == "public.example" and address == "8.8.8.8"
        def request(self, *args, **kwargs):
            pass
        def getresponse(self):
            return self
        status = 302
        def getheader(self, name, default=None):
            return "https://internal.example/image"
        def close(self):
            pass
    monkeypatch.setattr(provider_module.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(provider_module, "PinnedHTTPSConnection", Redirect)
    with pytest.raises(ProviderError, match="download_failed"):
        download_public_image("https://public.example/image", 1000)
    assert hosts == ["public.example", "internal.example"]


@pytest.mark.parametrize("shared_user", [False, True])
def test_supervisor_with_local_mock_server(tmp_path, bootstrap_password, shared_user):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            assert self.headers["Authorization"] == "Bearer " + config.api_key
            calls.append(self.rfile.read(int(self.headers["Content-Length"])))
            payload = json.dumps({"choices": [{"message": {"images": [
                {"b64_json": base64.b64encode(png()).decode()}]}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Explicit loopback-only test provider. Environment configuration requires HTTPS.
        config = GenerationSettings(base_url=f"http://127.0.0.1:{server.server_port}/v1",
                                    api_key=secrets.token_urlsafe(24), timeout_seconds=30)
        app = create_app(WebSettings(tmp_path / "data", cookie_secure=False, allowed_origins=("http://testserver",)),
                         frontend_dir=tmp_path / "no-build", bootstrap_password=bootstrap_password,
                         generation_settings=config)
        with TestClient(app) as client:
            headers = sign_in(client, "admin", bootstrap_password)
            if shared_user:
                password = secrets.token_urlsafe(20)
                assert client.post("/api/admin/users", headers=headers,
                                   json={"username": "artist", "password": password}).status_code == 201
                client.post("/api/auth/logout", headers=headers)
                headers = sign_in(client, "artist", password)
            job_id = submit(client, headers, {"mode": "text_to_image", "prompt": "local mock"}).json()["job"]["id"]
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                job = client.get(f"/api/jobs/{job_id}").json()["job"]
                if job["status"] not in ("queued", "running"):
                    break
                time.sleep(0.2)
            assert job["status"] == "succeeded", job
            assert len(calls) == 1 and len(job["results"]) == 1
            assert client.get("/api/quota").json()["cny"] == "19.60"
            assert config.api_key not in json.dumps(job)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
