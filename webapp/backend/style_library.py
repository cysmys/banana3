"""Read-only desktop style libraries. Preview images never leave these directories."""

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from webapp.backend.auth_routes import current_session
from webapp.backend.errors import ServiceError
from webapp.backend.settings import PROJECT_ROOT

StyleKind = Literal["prompt", "preset"]
router = APIRouter(prefix="/api/styles", dependencies=[Depends(current_session)])
DIRECTORIES = {"prompt": "prompt_styles", "preset": "style_presets"}


def styles(kind: StyleKind) -> list[dict]:
    root = PROJECT_ROOT / DIRECTORIES[kind]
    try:
        data = json.loads((root / "styles.json").read_text(encoding="utf-8-sig"))
        entries = data.get("styles", [])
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
    if not isinstance(name, str) or not name:
        return None
    path = root / name
    if path.is_symlink() or path.resolve().parent != root or path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
        return None
    return path if path.is_file() else None


@router.get("/{kind}")
def list_styles(kind: StyleKind):
    return {"styles": [{"index": i, "name": item["name"], "category": item.get("category") or "为你推荐",
                        "prompt": item["prompt"], "has_preview": preview_path(kind, item) is not None}
                       for i, item in enumerate(styles(kind))]}


@router.get("/{kind}/{index}/preview")
def style_preview(kind: StyleKind, index: int):
    entries = styles(kind)
    path = preview_path(kind, entries[index]) if 0 <= index < len(entries) else None
    if not path:
        raise ServiceError(404, "style_preview_missing", "风格预览不存在")
    return FileResponse(path, headers={"Cache-Control": "private, no-cache"})
