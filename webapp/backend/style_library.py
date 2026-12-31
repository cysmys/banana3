"""Shared Web style catalogs seeded from the two bundled desktop libraries."""

import base64
import binascii
import hashlib
import io
import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, field_validator

from webapp.backend.assets import normalize_image
from webapp.backend.image_cache import revalidate_image
from webapp.backend.auth_routes import admin_mutation, admin_session, current_session
from webapp.backend.errors import ServiceError
from webapp.backend.http_safety import MAX_STYLE_PREVIEW_BASE64, MAX_STYLE_PREVIEW_BYTES
from webapp.backend.settings import PROJECT_ROOT

StyleKind = Literal["prompt", "preset"]
router = APIRouter(prefix="/api")
DIRECTORIES = {"prompt": "prompt_styles", "preset": "style_presets"}


class StyleBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=8000)
    preview_base64: str | None = Field(default=None, max_length=MAX_STYLE_PREVIEW_BASE64, repr=False)

    @field_validator("preview_base64")
    @classmethod
    def nonempty_preview(cls, value: str | None) -> str | None:
        if value == "":
            raise ValueError("empty preview")
        return value


def bundled_styles(kind: StyleKind) -> list[dict]:
    root = PROJECT_ROOT / DIRECTORIES[kind]
    try:
        data = json.loads((root / "styles.json").read_text(encoding="utf-8-sig"))
        entries = data.get("styles")
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, ValueError, AttributeError):
        raise ServiceError(503, "style_library_unavailable", "风格库读取失败") from None
    return [item for item in entries if isinstance(item, dict)
            and isinstance(item.get("name"), str) and item["name"].strip()
            and isinstance(item.get("prompt"), str) and item["prompt"].strip()]


def preview_path(kind: StyleKind, item: dict) -> Path | None:
    root = (PROJECT_ROOT / DIRECTORIES[kind]).resolve()
    name = item.get("image")
    if not isinstance(name, str) or not name or any(char in name for char in ("/", "\\", "\0")):
        return None
    path = root / name
    if path.is_symlink() or path.resolve().parent != root or path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
        return None
    return path if path.is_file() else None


def thumbnail(raw: bytes, settings) -> bytes:
    normalized, _, _ = normalize_image(raw, settings, max_bytes=MAX_STYLE_PREVIEW_BYTES)
    output = io.BytesIO()
    with Image.open(io.BytesIO(normalized)) as image:
        image.thumbnail((800, 800), Image.Resampling.LANCZOS)
        if "A" in image.getbands():
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")
        image.save(output, format="JPEG", quality=86)
    return output.getvalue()


def bundled_preview(kind: StyleKind, entry: dict, settings) -> bytes | None:
    path = preview_path(kind, entry)
    if path is None:
        return None
    try:
        with path.open("rb") as file:
            return thumbnail(file.read(MAX_STYLE_PREVIEW_BYTES + 1), settings)
    except (OSError, ServiceError):
        return None


def catalog_db(request: Request, kind: StyleKind):
    db = request.app.state.assets.db
    with db.connection() as conn:
        if conn.execute("SELECT 1 FROM style_catalogs WHERE kind=?", (kind,)).fetchone():
            return db
    settings = request.app.state.generation_settings
    initial = []
    for index, entry in enumerate(bundled_styles(kind)):
        category = entry.get("category")
        category = category.strip() if isinstance(category, str) else ""
        initial.append((kind, index, entry["name"], category or "为你推荐", entry["prompt"],
                        bundled_preview(kind, entry, settings)))
    with db.transaction() as conn:
        inserted = conn.execute("INSERT OR IGNORE INTO style_catalogs(kind) VALUES (?)", (kind,))
        if inserted.rowcount:
            conn.executemany("INSERT INTO web_styles VALUES (?, ?, ?, ?, ?, ?)", initial)
    return db


def catalog(request: Request, kind: StyleKind) -> dict:
    db = catalog_db(request, kind)
    with db.connection() as conn:
        rows = conn.execute("""SELECT position AS "index", name, category, prompt, preview IS NOT NULL AS has_preview
            FROM web_styles WHERE kind=? ORDER BY position""", (kind,)).fetchall()
    return {"styles": [dict(row, has_preview=bool(row["has_preview"])) for row in rows]}


@router.get("/styles/{kind}", dependencies=[Depends(current_session)])
def list_styles(kind: StyleKind, request: Request):
    return catalog(request, kind)


@router.get("/styles/{kind}/{index}/preview", dependencies=[Depends(current_session)])
def style_preview(kind: StyleKind, index: int, request: Request):
    db = catalog_db(request, kind)
    with db.connection() as conn:
        row = conn.execute("SELECT preview FROM web_styles WHERE kind=? AND position=?", (kind, index)).fetchone()
    if not row or row["preview"] is None:
        raise ServiceError(404, "style_preview_missing", "风格预览不存在")
    preview = row["preview"]
    return revalidate_image(request, Response(preview, media_type="image/jpeg"), hashlib.sha256(preview).hexdigest())


@router.get("/admin/styles/{kind}", dependencies=[Depends(admin_session)])
def admin_styles(kind: StyleKind, request: Request):
    return catalog(request, kind)


def save_style(request: Request, kind: StyleKind, body: StyleBody, index: int | None) -> dict:
    preview = None
    if body.preview_base64 is not None:
        try:
            raw = base64.b64decode(body.preview_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ServiceError(400, "invalid_preview", "缩略图数据无效") from exc
        preview = thumbnail(raw, request.app.state.generation_settings)
    db = catalog_db(request, kind)
    with db.transaction() as conn:
        if index is None:
            index = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM web_styles WHERE kind=?",
                                 (kind,)).fetchone()[0]
            conn.execute("INSERT INTO web_styles VALUES (?, ?, ?, ?, ?, ?)",
                         (kind, index, body.name, body.category, body.prompt, preview))
        else:
            updated = conn.execute("""UPDATE web_styles SET name=?, category=?, prompt=?, preview=COALESCE(?, preview)
                WHERE kind=? AND position=?""", (body.name, body.category, body.prompt, preview, kind, index))
            if updated.rowcount == 0:
                raise ServiceError(404, "style_not_found", "风格不存在")
        has_preview = conn.execute("SELECT preview IS NOT NULL FROM web_styles WHERE kind=? AND position=?",
                                   (kind, index)).fetchone()[0]
    return {"style": {"index": index, "name": body.name, "category": body.category, "prompt": body.prompt,
                      "has_preview": bool(has_preview)}}


@router.post("/admin/styles/{kind}", status_code=201, dependencies=[Depends(admin_mutation)])
def create_style(kind: StyleKind, body: StyleBody, request: Request):
    return save_style(request, kind, body, None)


@router.patch("/admin/styles/{kind}/{index}", dependencies=[Depends(admin_mutation)])
def update_style(kind: StyleKind, index: int, body: StyleBody, request: Request):
    return save_style(request, kind, body, index)
