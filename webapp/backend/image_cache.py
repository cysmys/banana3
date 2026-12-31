"""Reuse image bytes only after the route has verified session and ownership."""

from fastapi import Request, Response


def revalidate_image(request: Request, response: Response, tag: str) -> Response:
    etag = f'"{tag}"'
    headers = {"Cache-Control": "private, no-cache, must-revalidate", "Vary": "Cookie", "ETag": etag}
    if etag in (item.strip().removeprefix("W/") for item in request.headers.get("if-none-match", "").split(",")):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response
