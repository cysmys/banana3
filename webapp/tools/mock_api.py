"""Local-only chat/completions simulator, launched in its own process by mock_lab."""

import base64
import io
import json
import random
import secrets
import socket
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


HTTP_ERRORS = (401, 403, 429, 500, 502, 503, 504)
CASES = ("success", "edit", "inpaint", "upscale", "duplicate",
         *(str(code) for code in HTTP_ERRORS), "timeout", "disconnect", "empty",
         "invalid_json", "corrupt", "download", "storage", "database")


def restrict_network(port=None):
    """Process-lifetime guard. The parent also needs loopback for asyncio socket pairs."""
    def guard(event, args):
        if event == "socket.getaddrinfo":
            host, target = args[:2]
        elif event in ("socket.connect", "socket.sendto"):
            address = args[-1]
            if not isinstance(address, tuple):
                raise PermissionError("Mock lab: non-IP destination blocked")
            host, target = address[:2]
        elif event in ("socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"):
            raise PermissionError("Mock lab: DNS blocked")
        else:
            return
        if host not in ("127.0.0.1", b"127.0.0.1") or (port is not None and target != port):
            raise PermissionError("Mock lab: destination blocked")
    sys.addaudithook(guard)


def sample_png(color, size=(96, 64)):
    from PIL import Image
    buf = io.BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(buf, "PNG")
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No request, credential or body logging.

    def reply(self, status, payload):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Request-ID", "req-" + secrets.token_hex(12))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.connection.settimeout(10)
        if self.path != "/v1/chat/completions":
            return self.reply(404, {})
        if not secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                      ("Bearer " + self.server.key).encode()):
            return self.reply(401, {})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8 * 1024 * 1024:
                return self.reply(413, {})
            body = json.loads(self.rfile.read(length))
            model = body["model"]
            scenario = model.removeprefix("mock-")
            messages = body["messages"]
            if (model != "mock-" + scenario or scenario not in CASES or body["stream"] is not False
                    or not isinstance(messages, list) or not messages or not messages[0]["content"]):
                return self.reply(400, {})
            if scenario in ("edit", "inpaint", "upscale"):
                parts = messages[0]["content"]
                pictures = [p for p in parts if p["type"] == "image_url"]
                if len(pictures) < (2 if scenario == "inpaint" else 1):
                    return self.reply(400, {})
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return self.reply(400, {})
        with self.server.calls.get_lock():
            self.server.calls.value += 1
        stats = self.server.stats
        if stats is not None:
            with stats.get_lock():
                stats[0] += 1
                stats[1] = max(stats[0], stats[1])
        try:
            self.respond(scenario)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # The restart exercise deliberately terminates a worker during the response.
            self.close_connection = True
        finally:
            if stats is not None:
                with stats.get_lock():
                    stats[0] -= 1

    def respond(self, scenario):
        if scenario == "timeout":
            time.sleep(3)
            return
        time.sleep(random.uniform(*self.server.delay))
        if scenario == "disconnect":
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if scenario.isdigit():
            return self.reply(int(scenario), {"error": {"message": "simulated failure", "code": scenario}})
        if scenario in ("empty", "invalid_json"):
            return self.reply(200, b"" if scenario == "empty" else b"{")
        size = (1024, 576) if self.server.stats is not None else (96, 64)
        raw = b"broken" if scenario == "corrupt" else sample_png("#" + secrets.token_hex(3), size)
        image = {"b64_json": base64.b64encode(raw).decode()}
        if scenario == "download":
            image = {"url": "https://unreachable.invalid/result.webp"}
        message = {"role": "assistant", "images": [image] * (2 if scenario == "duplicate" else 1)}
        self.reply(200, {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]})


def serve(ready, stop, calls, key, delay, stats=None):
    restrict_network(0)
    # HTTPServer normally performs a reverse DNS lookup while binding.
    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = False
        request_queue_size = 128
        def server_bind(self):
            from socketserver import TCPServer
            TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address

    with LocalServer(("127.0.0.1", 0), Handler) as server:
        server.stats = stats
        server.key, server.delay, server.calls = key, delay, calls
        server.timeout = .2
        ready.send(server.server_port)
        ready.close()
        while not stop.is_set():
            server.handle_request()
