# -*- coding: utf-8 -*-
"""Mock HTTP 服务端端到端 API 客户端测试。"""

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image
from PySide6.QtGui import QColor

from app.api.client import ApiClientError, NanoBananaClient
from app.api.image_codec import create_blank_qimage
from app.core.models import AppConfig, EditMode, GenerateParams


def _png_bytes(color=(200, 90, 40), size=(80, 60)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _MockServerContext:
    """本地轻量级 OpenAI 兼容 Mock HTTP 服务器上下文。"""

    def __init__(self) -> None:
        self.requests_log = []
        self.png_data = _png_bytes()
        self.b64_data = base64.b64encode(self.png_data).decode("ascii")
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                if self.path == "/v1/models":
                    if auth != "Bearer sk-valid":
                        self.send_response(401)
                        self.end_headers()
                        self.wfile.write(b'{"error": {"message": "Invalid key"}}')
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    body = json.dumps(
                        {
                            "data": [
                                {"id": "gemini-nano-banana-3"},
                                {"id": "gemini-2.5-flash-preview-tts"},
                                {"id": "gemini-3-flash-preview"},
                            ]
                        }
                    ).encode("utf-8")
                    self.wfile.write(body)
                    return

                if self.path == "/files/generated.png":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.end_headers()
                    self.wfile.write(parent.png_data)
                    return

                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                req_json = json.loads(raw.decode("utf-8"))
                parent.requests_log.append(req_json)

                msg_content = req_json["messages"][0]["content"]
                # 判断是否为智能画面分析请求
                text_joined = ""
                if isinstance(msg_content, str):
                    text_joined = msg_content
                elif isinstance(msg_content, list):
                    text_joined = " ".join(
                        b.get("text", "") for b in msg_content if isinstance(b, dict)
                    )

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()

                if "JSON 数组" in text_joined:
                    # 模拟真实中转站行为：绘图模型把分析请求也当画图返回，只有视觉模型返回 JSON
                    if req_json.get("model") == "gemini-nano-banana-3":
                        resp = {
                            "choices": [
                                {
                                    "message": {
                                        "content": f"已按要求标注：\n![img](data:image/png;base64,{parent.b64_data})"
                                    }
                                }
                            ]
                        }
                    else:
                        resp = {
                            "choices": [
                                {
                                    "message": {
                                        "content": '```json\n[{"name": "桌子", "bbox": [200, 100, 800, 900]}]\n```'
                                    }
                                }
                            ]
                        }
                elif "返回MarkdownURL" in text_joined:
                    port = parent.server.server_address[1]
                    resp = {
                        "choices": [
                            {
                                "message": {
                                    "content": f"已完成生成：\n![result](http://127.0.0.1:{port}/files/generated.png)"
                                }
                            }
                        ]
                    }
                else:
                    resp = {
                        "choices": [
                            {
                                "message": {
                                    "content": f"![img](data:image/png;base64,{parent.b64_data})"
                                }
                            }
                        ]
                    }
                self.wfile.write(json.dumps(resp).encode("utf-8"))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        port = self.server.server_address[1]
        return f"http://127.0.0.1:{port}"


def test_api_client_models_generate_and_analyze():
    with _MockServerContext() as srv:
        # 1. 测试无效 Key 报错
        bad_cfg = AppConfig(base_url=srv.base_url, api_key="sk-wrong")
        ok, msg, models = NanoBananaClient(bad_cfg).test_connection()
        assert not ok
        assert "401" in msg

        # 2. 测试连通性与自动补齐 /v1
        good_cfg = AppConfig(base_url=srv.base_url, api_key="sk-valid", model="gemini-nano-banana-3")
        client = NanoBananaClient(good_cfg)
        ok, msg, models = client.test_connection()
        assert ok
        assert "gemini-nano-banana-3" in models

        # 3. 测试 Markdown 外链自动下载并解码为 QImage
        imgs_url = client.generate_or_edit(
            params=GenerateParams(prompt="返回MarkdownURL", mode=EditMode.TEXT_TO_IMAGE, count=1),
            base_image=None,
            brush_mask=None,
            bboxes=[],
        )
        assert len(imgs_url) == 1
        assert imgs_url[0].width() == 80 and imgs_url[0].height() == 60

        # 4. 测试生成数量 count=3 自动并发补齐
        imgs_batch = client.generate_or_edit(
            params=GenerateParams(prompt="三张图测试", mode=EditMode.TEXT_TO_IMAGE, count=3),
            base_image=None,
            brush_mask=None,
            bboxes=[],
        )
        assert len(imgs_batch) == 3

        # 5. 测试智能分析自动探测并切换视觉模型（即使 vision_model 留空，也不会拿 banana 绘图模型盲发扣费）
        sample = create_blank_qimage(100, 100, QColor("#334455"))
        regions = client.analyze_image_regions(sample)
        assert len(regions) == 1
        assert regions[0].name == "桌子"
        assert abs(regions[0].ymin - 0.2) < 1e-6
        assert good_cfg.vision_model == "gemini-3-flash-preview"
        assert srv.requests_log[-1]["model"] == "gemini-3-flash-preview"

        # 6. 测试当强行用绘图模型分析且模型返回图片时，抛出清晰诊断提示并折叠 Base64
        forced_bad_vision = NanoBananaClient(
            AppConfig(
                base_url=srv.base_url,
                api_key="sk-valid",
                model="gemini-nano-banana-3",
                vision_model="gemini-nano-banana-3",
            )
        )
        try:
            forced_bad_vision.analyze_image_regions(sample)
            assert False, "绘图模型返回图片时应抛出明确诊断异常"
        except ApiClientError as exc:
            err_str = str(exc)
            assert "画面分析模型" in err_str
            assert "[Base64 图片数据已省略]" in err_str

        # 7. 测试空 Key 拒绝调用
        no_key_client = NanoBananaClient(AppConfig(base_url=srv.base_url, api_key=""))
        try:
            no_key_client.analyze_image_regions(sample)
            assert False, "空 API Key 应该抛出 ApiClientError"
        except ApiClientError:
            pass
