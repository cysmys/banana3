from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app.api.chat_payload import build_chat_payload
from app.api.pillow_codec import pil_to_data_url
from app.core.models import GenerateParams, EditMode
from webapp.backend.main import create_app
from webapp.backend.settings import WebSettings


def test_health_and_independent_data_directory(tmp_path, bootstrap_password):
    data_dir = tmp_path / "web-data"
    frontend = tmp_path / "frontend"
    (frontend / "assets").mkdir(parents=True)
    (frontend / "assets/room-AbC12345.webp").write_bytes(b"test")
    app = create_app(WebSettings(data_dir), frontend_dir=frontend,
                     bootstrap_password=bootstrap_password)
    assert not data_dir.exists()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.headers["X-Request-ID"]
        assert data_dir.is_dir()
        assert "immutable" in client.get("/assets/room-AbC12345.webp").headers["cache-control"]
        assert response.headers["cache-control"] == "no-store"
        missing = client.get("/api/missing")
        assert missing.status_code == 404
        assert missing.json()["error"]["request_id"] == missing.headers["X-Request-ID"]


def test_errors_do_not_echo_details(tmp_path, bootstrap_password):
    app = create_app(WebSettings(tmp_path / "data"), frontend_dir=tmp_path / "no-build",
                     bootstrap_password=bootstrap_password)

    @app.get("/api/test-error")
    def fail():
        raise HTTPException(status_code=400, detail="sensitive detail")

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.get("/api/test-error")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "http_error"
        assert "sensitive detail" not in response.text


def test_shared_payload_preserves_desktop_behavior():
    assert build_chat_payload(" model ", [{"role": "user"}], {"stream": True}) == {
        "model": "model", "messages": [{"role": "user"}], "stream": True
    }
    assert build_chat_payload("", [])["model"] == "gemini-nano-banana-3"


def test_shared_image_encoding_and_models_do_not_require_qt():
    image = Image.new("RGBA", (2, 3), (255, 0, 0, 100))
    assert pil_to_data_url(image).startswith("data:image/png;base64,")
    assert pil_to_data_url(image, "JPEG").startswith("data:image/jpeg;base64,")
    assert image.mode == "RGBA"
    assert GenerateParams(prompt="test").mode == EditMode.TEXT_TO_IMAGE
