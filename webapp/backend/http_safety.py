"""Bound API request bodies before JSON parsing."""

from starlette.responses import JSONResponse


class BodyLimitMiddleware:
    def __init__(self, app, upload_limit: int):
        self.app, self.upload_limit = app, upload_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        upload = scope["path"] == "/api/assets" and scope["method"] == "POST"
        limit = self.upload_limit if upload else 128 * 1024
        headers = dict(scope["headers"])
        try:
            length = int(headers.get(b"content-length", b"0"))
            if length < 0 or length > limit:
                raise ValueError()
        except ValueError:
            return await self.reject(scope, receive, send)
        if upload or scope["method"] not in ("POST", "PATCH", "PUT", "DELETE"):
            # The upload handler also checks every streamed chunk.
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                return await self.reject(scope, receive, send)
            if not message.get("more_body", False):
                break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()
        await self.app(scope, replay, send)

    @staticmethod
    async def reject(scope, receive, send):
        response = JSONResponse({"error": {"code": "request_too_large", "message": "请求体超过限制或长度无效"}},
                                status_code=413, headers={"Cache-Control": "no-store"})
        await response(scope, receive, send)
