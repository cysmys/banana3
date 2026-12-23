import json

from fastapi.testclient import TestClient

from webapp.backend import style_library
from webapp.backend.jobs import GenerationBody


def test_style_libraries_are_authenticated_and_read_only(auth_app, bootstrap_password, tmp_path, monkeypatch):
    monkeypatch.setattr(style_library, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "prompt_styles"
    root.mkdir()
    (root / "preview.jpg").write_bytes(b"preview")
    (root / "styles.json").write_text(json.dumps({"styles": [
        {"name": "风格", "prompt": "提示", "image": "preview.jpg"},
        {"name": "越界", "prompt": "提示", "image": "../outside.jpg"},
    ]}), encoding="utf-8")
    (tmp_path / "outside.jpg").write_bytes(b"private")
    with TestClient(auth_app) as client:
        assert client.get("/api/styles/prompt").status_code == 401
        response = client.post("/api/auth/login", headers={"Origin": "http://testserver"},
                               json={"username": "admin", "password": bootstrap_password})
        assert response.status_code == 200
        choices = client.get("/api/styles/prompt").json()["styles"]
        assert choices[0]["has_preview"] and not choices[1]["has_preview"]
        assert client.get("/api/styles/prompt/0/preview").content == b"preview"
        assert client.get("/api/styles/prompt/1/preview").status_code == 404
    assert (root / "styles.json").exists() and (tmp_path / "outside.jpg").read_bytes() == b"private"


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
        source = auth_app.state.assets.save(owner, buffer.getvalue(), "upload")
        other = auth_app.state.assets.save(owner, buffer.getvalue(), "upload")
        body = GenerationBody(mode="image_to_image", source_asset_id=source["id"],
                              annotations=[{"xmin": .1, "ymin": .1, "xmax": .5, "ymax": .5}])
        auth_app.state.jobs.submit(owner, uuid4().hex, body)
        assert len(client.get(f"/api/assets/{source['id']}/annotations").json()["annotations"]) == 1
        assert client.get(f"/api/assets/{other['id']}/annotations").json()["annotations"] == []
