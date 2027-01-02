from datetime import datetime

import httpx
from fastapi.testclient import TestClient

from webapp.backend.credits import BEIJING
from webapp.backend.provider import ImageProvider
from webapp.backend.tests.test_generation import FakeProvider, generation_app, sign_in, submit, upload
from webapp.backend.worker import run_claimed

PATH = "/api/admin/generation-errors"


def test_failure_projection_filters_and_permissions(generation_app, bootstrap_password, monkeypatch):
    with TestClient(generation_app) as admin:
        assert admin.get(PATH).status_code == 401
        ah = sign_in(admin, "admin", bootstrap_password)
        uid = admin.post("/api/admin/users/auto", headers=ah).json()["user"]["id"]
        password = admin.post(f"/api/admin/users/{uid}/copy-password", headers=ah).json()["password"]
        with TestClient(generation_app) as client:
            headers = sign_in(client, "user001", password)
            assert client.get(PATH).status_code == 403
            jobs = generation_app.state.jobs
            source = upload(client, headers).json()["asset"]["id"]
            mask = upload(client, headers, kind="mask").json()["asset"]["id"]
            modes = ["text_to_image", "image_to_image", "inpaint", "upscale"]
            def respond(request):
                return httpx.Response(429, headers={"x-request-id": "req-123"},
                                      text="Bearer private-data data:image/png;base64,ABCD")
            client_type = httpx.Client
            monkeypatch.setattr(httpx, "Client", lambda **kw: client_type(transport=httpx.MockTransport(respond), **kw))
            for mode in modes:
                body = dict(mode=mode, prompt="客户私密提示", resolution="2K")
                if mode != "text_to_image":
                    body["source_asset_id"] = source
                if mode == "inpaint":
                    body["mask_asset_id"] = mask
                submit(client, headers, body).raise_for_status()
                job = jobs.claim()
                run_claimed(job, jobs, jobs.assets, ImageProvider(jobs.settings))
                jobs.fail(job, "worker_failed")
            response = admin.get(PATH)
            rows = response.json()["items"]
            assert len(rows) == 4 and {r["mode"] for r in rows} == set(modes)
            for secret in ("客户私密", "private-data", "base64", jobs.settings.api_key, "request_json", "usage_json"):
                assert secret not in response.text
            row = rows[0]
            assert row["upstream_id"] == "req-123" and row["upstream_status"] == 429
            assert row["upstream_ms"] >= 0 and row["request_model"] == jobs.settings.model
            assert row["resolution"] == "2K" and row["retries"] == 0
            assert "预留已释放" in row["billing"] and row["upstream_billing"] == "未知"
            day = datetime.fromtimestamp(row["finished_at"], BEIJING).date()
            params = dict(start=str(day), end=str(day), job_id=row["id"], error="api_rate_limited", user=uid)
            assert admin.get(PATH, params=params).json()["items"] == [row]
            for key, val in (("error","api_timeout"), ("user","admin"), ("job_id","absent"), ("offset",30)):
                assert not admin.get(PATH, params={**params, key: val}).json()["items"]
            assert len(admin.get(PATH, params={"user":"user001"}).json()["items"]) == 4
            assert admin.get(PATH + "?start=2026-02-02&end=2026-01-01").status_code == 422
            assert client.get("/api/quota").json()["available_cny"] == "20.00"


def test_hidden_success_analysis_and_unsafe_headers(generation_app, bootstrap_password, monkeypatch):
    with TestClient(generation_app) as client:
        headers = sign_in(client, "admin", bootstrap_password)
        jobs = generation_app.state.jobs
        source = upload(client, headers).json()["asset"]["id"]
        submit(client, headers, dict(mode="analyze", source_asset_id=source)).raise_for_status()
        jobs.fail(jobs.claim(), "worker_failed")
        body = dict(mode="text_to_image", prompt="test")
        submit(client, headers, body).raise_for_status()
        run_claimed(jobs.claim(), jobs, jobs.assets, FakeProvider())
        assert not client.get(PATH).json()["items"]
        client_type = httpx.Client
        def respond(request):
            return httpx.Response(200, headers={"x-request-id": "req-" + jobs.settings.api_key}, text="invalid")
        monkeypatch.setattr(httpx, "Client", lambda **kw: client_type(transport=httpx.MockTransport(respond), **kw))
        submit(client, headers, body).raise_for_status()
        run_claimed(jobs.claim(), jobs, jobs.assets, ImageProvider(jobs.settings))
        row = client.get(PATH).json()["items"][0]
        assert row["stage"] == "解析响应" and row["upstream_status"] == 200 and row["upstream_id"] is None
        submit(client, headers, body).raise_for_status()
        job = jobs.claim()
        with jobs.db.transaction() as conn:
            conn.execute("UPDATE generation_jobs SET deadline=1 WHERE id=?", (job["id"],))
        jobs.expire()
        row = client.get(PATH + "?error=job_timeout").json()["items"][0]
        assert row["upstream_billing"] == "未发送" and row["upstream_ms"] is None
