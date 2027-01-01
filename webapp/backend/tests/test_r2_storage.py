import io
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend.jobs import GenerationBody
from webapp.backend.main import create_app
from webapp.backend.r2_storage import LINK_SECONDS, R2CopyWorker, R2Settings, R2Store
from webapp.backend.settings import WebSettings

ORIGIN = {"Origin": "http://testserver"}
ENDPOINT = "https://" + "0" * 32 + ".r2.cloudflarestorage.com"


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.links = []
        self.unavailable = False

    def put_object(self, *, Bucket, Key, Body, ContentType, CacheControl):
        if self.unavailable:
            raise OSError("unavailable")
        assert Bucket == "test-images" and CacheControl == "private, max-age=40, must-revalidate"
        self.objects[Key] = (ContentType, Body if isinstance(Body, bytes) else Body.read())

    def generate_presigned_url(self, method, *, Params, ExpiresIn):
        assert method == "get_object" and ExpiresIn == LINK_SECONDS and Params["Key"] in self.objects
        self.links.append(Params)
        return f"{ENDPOINT}/{Params['Bucket']}/{Params['Key']}?signed=example"


def png(size=(12, 8)) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, "blue").save(data, format="PNG")
    return data.getvalue()


def login(client, username, password):
    response = client.post("/api/auth/login", headers=ORIGIN, json={"username": username, "password": password})
    assert response.status_code == 200
    body = response.json()
    return body["user"]["id"], {**ORIGIN, "X-CSRF-Token": body["csrf_token"]}


@pytest.fixture
def r2_env(monkeypatch):
    monkeypatch.delenv("NB_WEB_R2_NAMESPACE", raising=False)
    monkeypatch.setenv("NB_WEB_R2_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("NB_WEB_R2_BUCKET", "test-images")
    monkeypatch.setenv("NB_WEB_R2_ACCESS_KEY_ID", "example-access")
    monkeypatch.setenv("NB_WEB_R2_SECRET_ACCESS_KEY", "example-secret")


@pytest.mark.parametrize("namespace", [None, "banana3-rain-test"])
def test_r2_upload_generation_delivery_and_local_fallback(tmp_path, bootstrap_password, monkeypatch, r2_env, namespace):
    if namespace:
        monkeypatch.setenv("NB_WEB_R2_NAMESPACE", namespace)
    root = namespace or "banana3"
    assert R2Settings.from_env().target == ENDPOINT + "/test-images" + ("/" + namespace if namespace else "")
    fake = FakeS3()
    monkeypatch.setattr(R2Store, "from_settings", classmethod(lambda cls, settings: cls(settings, fake)))
    app = create_app(WebSettings(tmp_path / "web", cookie_secure=False, allowed_origins=("http://testserver",)),
                     frontend_dir=tmp_path / "no-build", bootstrap_password=bootstrap_password, start_worker=False)
    with TestClient(app, follow_redirects=False) as client:
        owner, headers = login(client, "admin", bootstrap_password)
        asset = client.post("/api/assets", content=png(), headers={**headers, "Content-Type": "image/png"}).json()["asset"]
        assert asset["media_type"] == "image/webp"
        asset_id = asset["id"]
        content = f"/api/assets/{asset_id}/content"
        thumb = f"/api/assets/{asset_id}/thumbnail"
        assert ENDPOINT in client.get("/api/health").headers["Content-Security-Policy"]
        for path in (thumb, content):
            initial = client.get(path)
            assert initial.status_code == 200 and initial.headers["vary"] == "Cookie"
            conditional = {"If-None-Match": initial.headers["etag"]}
            cached = client.get(path, headers=conditional)
            assert cached.status_code == 304 and not cached.content
            assert "private" in cached.headers["cache-control"]
        assets = app.state.assets
        mirror = R2CopyWorker(assets, app.state.r2_store)
        fake.unavailable = True
        assert mirror.copy_next()
        assert not mirror.copy_next()
        assert client.get(thumb).status_code == 200
        assert not fake.links
        with assets.db.transaction() as conn:
            conn.execute("UPDATE r2_asset_copies SET retry_at=0 WHERE asset_id=?", (asset_id,))
        fake.unavailable = False
        assert mirror.copy_next()
        assert not mirror.copy_next()
        monkeypatch.setattr("webapp.backend.r2_storage.monotonic", lambda: 1)
        original_link = client.get(content)
        assert original_link.status_code == 307 and original_link.headers["Location"].startswith(ENDPOINT)
        assert original_link.headers["Location"].endswith("image.webp?signed=example")
        assert fake.objects[f"{root}/assets/{owner}/{asset_id}/image.webp"][0] == "image/webp"
        assert f"/{root}/assets/" in original_link.headers["Location"]
        assert original_link.headers["Cache-Control"] == "no-store"
        assert client.get(content).status_code == 307
        assert len(fake.links) == 1
        monkeypatch.setattr("webapp.backend.r2_storage.monotonic", lambda: 42)
        assert client.get(content).status_code == 307
        assert len(fake.links) == 2
        assert client.get(content).status_code == 307
        assert len(fake.links) == 2
        assert client.get(thumb).headers["Location"].endswith("thumbnail.jpg?signed=example")
        assert client.get(f"{content}?download=true").status_code == 307
        assert fake.links[-1]["ResponseContentDisposition"] == f'attachment; filename="{asset_id}.webp"'
        fallback = client.get(f"{content}?download=true&local=true")
        assert fallback.status_code == 200 and fallback.headers["Content-Disposition"].startswith("attachment;")
        assert assets.read(owner, asset_id) == fallback.content

        job = app.state.jobs.submit(owner, uuid4().hex, GenerationBody(mode="text_to_image", prompt="mock"))
        claimed = app.state.jobs.claim()
        assets.save_results(owner, job["id"], claimed["run_token"], [png((1536, 1024))], {})
        result = app.state.jobs.get(owner, job["id"])["results"][0]
        result_id = result["id"]
        assert (result["width"], result["height"], result["media_type"]) == (1536, 1024, "image/webp")
        result_path = f"/api/assets/{result_id}"
        local_result = client.get(f"{result_path}/content?local=true")
        assert local_result.headers["Content-Type"] == "image/webp"
        with Image.open(io.BytesIO(local_result.content)) as image:
            assert image.format == "WEBP" and image.size == (1536, 1024)
        assert client.get(f"{result_path}/thumbnail?local=true").headers["Content-Type"] == "image/webp"
        assert mirror.copy_next()
        assert client.get(f"{result_path}/content").headers["Location"].endswith("image.webp?signed=example")
        assert client.get(f"{result_path}/thumbnail").headers["Location"].endswith("thumbnail.webp?signed=example")
        assert client.get(f"{result_path}/content?download=true").status_code == 307
        assert fake.links[-1]["ResponseContentDisposition"] == f'attachment; filename="{result_id}.webp"'
        key = f"{root}/assets/{owner}/{result_id}/image.webp"
        assert all(name.startswith(f"{root}/assets/") for name in fake.objects)
        assert fake.objects[key] == ("image/webp", local_result.content)
        mask = assets.save(owner, png(), "mask")
        assert not mirror.copy_next()
        assert client.get(f"/api/assets/{mask['id']}/content").status_code == 200

        password = "other-user-test-password"
        created = client.post("/api/admin/users", headers=headers, json={"username": "artist", "password": password})
        assert created.status_code == 201
        client.cookies.clear()
        assert client.get(content, headers=conditional).status_code == 401
        login(client, "artist", password)
        assert client.get(content, headers=conditional).status_code == 404
        assert client.get(thumb).status_code == 404


@pytest.mark.parametrize("namespace", ["", "../banana3", "test/other", "banana3-backups"])
def test_r2_rejects_unsafe_namespace(r2_env, monkeypatch, namespace):
    monkeypatch.setenv("NB_WEB_R2_NAMESPACE", namespace)
    with pytest.raises(ValueError, match="R2 settings"):
        R2Settings.from_env()


def test_r2_rejects_untrusted_endpoint(r2_env, monkeypatch):
    monkeypatch.setenv("NB_WEB_R2_ENDPOINT", "https://example.com/bucket")
    with pytest.raises(ValueError, match="R2 settings"):
        R2Settings.from_env()
