import base64
import io
import json

from fastapi.testclient import TestClient
from PIL import Image

from webapp.backend import style_library
from webapp.backend.jobs import GenerationBody


def test_style_catalog_import_edit_and_permissions(auth_app, bootstrap_password, tmp_path, monkeypatch):
    monkeypatch.setattr(style_library, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "prompt_styles"
    root.mkdir()
    preview = root / "preview.jpg"
    Image.new("RGB", (1200, 600), "red").save(preview)
    original_preview = preview.read_bytes()
    (root / "styles.json").write_text(json.dumps({"styles": [
        {"name": "风格", "prompt": "提示", "image": "preview.jpg"},
        {"name": "越界", "prompt": "提示", "image": "../outside.jpg"},
    ]}), encoding="utf-8")
    (tmp_path / "outside.jpg").write_bytes(b"private")
    original_catalog = (root / "styles.json").read_bytes()
    preset = tmp_path / "style_presets"
    preset.mkdir()
    (preset / "styles.json").write_text(json.dumps({"styles": [{"name": "转换", "prompt": "保留布局"}]}), encoding="utf-8")
    origin = {"Origin": "http://testserver"}
    image = io.BytesIO()
    Image.new("RGBA", (500, 250), "blue").save(image, format="PNG")
    replacement = base64.b64encode(image.getvalue()).decode()
    with TestClient(auth_app) as client:
        assert client.get("/api/styles/prompt").status_code == 401
        response = client.post("/api/auth/login", headers={"Origin": "http://testserver"},
                               json={"username": "admin", "password": bootstrap_password})
        assert response.status_code == 200
        headers = {**origin, "X-CSRF-Token": response.json()["csrf_token"]}
        choices = client.get("/api/admin/styles/prompt").json()["styles"]
        assert choices[0]["has_preview"] and not choices[1]["has_preview"]
        image_path = "/api/styles/prompt/0/preview"
        response = client.get(image_path)
        conditional = {"If-None-Match": response.headers["etag"]}
        assert client.get(image_path, headers=conditional).status_code == 304
        original_web_preview = response.content
        assert Image.open(io.BytesIO(original_web_preview)).size == (800, 400)
        assert client.get("/api/styles/prompt/1/preview").status_code == 404
        item = {"name": "现代风格", "category": "客厅", "prompt": "新增提示词", "preview_base64": replacement}
        assert client.patch("/api/admin/styles/prompt/0", headers=origin, json=item).status_code == 403
        invalid = {**item, "preview_base64": "aW52YWxpZA=="}
        assert client.patch("/api/admin/styles/prompt/0", headers=headers, json=invalid).status_code == 415
        assert client.get("/api/styles/prompt").json()["styles"] == choices
        assert client.patch("/api/admin/styles/prompt/0", headers=headers, json=item).status_code == 200
        edited_preview = client.get(image_path, headers=conditional)
        assert edited_preview.status_code == 200 and edited_preview.headers["etag"] != response.headers["etag"]
        assert edited_preview.headers["content-type"] == "image/jpeg"
        assert Image.open(io.BytesIO(edited_preview.content)).size == (500, 250)
        assert client.get("/api/styles/prompt").json()["styles"][0]["prompt"] == item["prompt"]
        assert client.get("/api/styles/preset").json()["styles"][0]["name"] == "转换"
        created = client.post("/api/admin/styles/preset", headers=headers, json=item)
        assert created.status_code == 201 and created.json()["style"]["index"] == 1
        credentials = {"username": "artist", "password": "test-only-password"}
        assert client.post("/api/admin/users", headers=headers, json=credentials).status_code == 201
        with TestClient(auth_app) as ordinary:
            login = ordinary.post("/api/auth/login", headers=origin, json=credentials)
            assert login.status_code == 200
            ordinary_headers = {**origin, "X-CSRF-Token": login.json()["csrf_token"]}
            assert ordinary.get("/api/styles/preset").json()["styles"][1]["name"] == item["name"]
            assert ordinary.get("/api/admin/styles/preset").status_code == 403
            assert ordinary.post("/api/admin/styles/preset", headers=ordinary_headers, json=item).status_code == 403
    assert (root / "styles.json").read_bytes() == original_catalog
    assert preview.read_bytes() == original_preview
    assert (tmp_path / "outside.jpg").read_bytes() == b"private"


def test_style_only_generation_is_valid():
    assert GenerationBody(mode="text_to_image", prompt_style_prompt="风格提示").prompt_style_prompt
    assert GenerationBody(mode="image_to_image", source_asset_id="00000000-0000-0000-0000-000000000001",
                          style_prompt="调整风格").style_prompt


def test_hide_failed_job_keeps_record(auth_app, bootstrap_password):
    from uuid import uuid4
    with TestClient(auth_app) as client:
        login = client.post("/api/auth/login", headers={"Origin": "http://testserver"},
                            json={"username": "admin", "password": bootstrap_password})
        session = login.json()
        owner = session["user"]["id"]
        job = auth_app.state.jobs.submit(owner, uuid4().hex,
            GenerationBody(mode="text_to_image", prompt="test"))
        with auth_app.state.jobs.db.transaction() as conn:
            conn.execute("UPDATE generation_jobs SET status='failed' WHERE id=?", (job["id"],))
        headers = {"Origin": "http://testserver", "X-CSRF-Token": session["csrf_token"]}
        assert client.post(f"/api/jobs/{job['id']}/hide", headers=headers).status_code == 200
        assert client.get("/api/jobs").json()["jobs"] == []
        assert client.get(f"/api/jobs/{job['id']}").status_code == 200


def test_annotations_belong_to_source(auth_app, bootstrap_password):
    import io
    from uuid import uuid4
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buffer, "PNG")
    with TestClient(auth_app) as client:
        login = client.post("/api/auth/login", headers={"Origin": "http://testserver"},
                            json={"username": "admin", "password": bootstrap_password}).json()
        owner = login["user"]["id"]
        headers = {"Origin": "http://testserver", "X-CSRF-Token": login["csrf_token"]}
        source = auth_app.state.assets.save(owner, buffer.getvalue(), "upload")
        other = auth_app.state.assets.save(owner, buffer.getvalue(), "upload")
        body = GenerationBody(mode="image_to_image", source_asset_id=source["id"],
                              annotations=[{"xmin": .1, "ymin": .1, "xmax": .5, "ymax": .5}])
        job = auth_app.state.jobs.submit(owner, uuid4().hex, body)
        assert job["source_asset"]["id"] == source["id"]
        path = f"/api/assets/{source['id']}/annotations"
        assert len(client.get(path).json()["annotations"]) == 1
        updated = {"xmin": .2, "ymin": .2, "xmax": .6, "ymax": .6, "name": "吊灯",
                   "reference_asset_id": other["id"]}
        assert client.patch(path, json={"annotations": [updated]}).status_code == 403
        assert client.patch(path, headers=headers, json={"annotations": [updated]}).status_code == 200
        auth_app.state.jobs.submit(owner, uuid4().hex, body.model_copy(update={"persist_annotations": False}))
        stored = client.get(path).json()["annotations"]
        assert stored[0]["name"] == "吊灯" and stored[0]["reference_asset_id"] == other["id"]
        assert client.patch(path, headers=headers, json={"annotations": []}).status_code == 200
        assert client.get(path).json() == {"annotations": []}
        assert any(item["id"] == source["id"] for item in client.get("/api/history").json()["items"])
        assert client.get(f"/api/assets/{other['id']}/annotations").json()["annotations"] == []

        credentials = {"username": "otherartist", "password": "test-only-password"}
        assert client.post("/api/admin/users", headers=headers, json=credentials).status_code == 201
        with TestClient(auth_app) as other_client:
            login = other_client.post("/api/auth/login", headers={"Origin": "http://testserver"}, json=credentials).json()
            other_headers = {"Origin": "http://testserver", "X-CSRF-Token": login["csrf_token"]}
            assert other_client.get(path).status_code == 404
            assert other_client.patch(path, headers=other_headers, json={"annotations": []}).status_code == 404
            own = auth_app.state.assets.save(login["user"]["id"], buffer.getvalue(), "upload")
            assert other_client.patch(f"/api/assets/{own['id']}/annotations", headers=other_headers,
                                      json={"annotations": [updated]}).status_code == 404
