"""Authenticated asset and job HTTP endpoints."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from webapp.backend.assets import thumbnail_type
from webapp.backend.image_cache import revalidate_image
from webapp.backend.auth import SessionUser
from webapp.backend.auth_routes import current_session, mutation_session
from webapp.backend.errors import ServiceError
from webapp.backend.jobs import AnnotationBody, GenerationBody

router = APIRouter(prefix="/api")


def public_asset(record: dict) -> dict:
    return {key: record[key] for key in ("id", "kind", "width", "height", "size_bytes", "created_at", "media_type")}


@router.post("/assets", status_code=201)
async def upload(request: Request, kind: Literal["upload", "mask"] = Query("upload"),
                 actor: SessionUser = Depends(mutation_session)):
    settings = request.app.state.generation_settings
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ("image/png", "image/jpeg", "image/webp"):
        raise ServiceError(415, "image_format", "仅支持 PNG、JPEG 和 WebP 图片")
    length = request.headers.get("content-length")
    if length:
        try:
            size = int(length)
        except ValueError as exc:
            raise ServiceError(400, "invalid_length", "请求长度无效") from exc
        if size < 0 or size > settings.max_upload_bytes:
            raise ServiceError(413, "image_size", "图片超过大小限制")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > settings.max_upload_bytes:
            raise ServiceError(413, "image_size", "图片超过大小限制")
        data.extend(chunk)
    record = await run_in_threadpool(request.app.state.assets.save, actor.user_id, bytes(data), kind, None, content_type)
    return {"asset": public_asset(record)}


@router.get("/assets/{asset_id}")
def asset_metadata(asset_id: UUID, request: Request, actor: SessionUser = Depends(current_session)):
    return {"asset": public_asset(request.app.state.assets.get(actor.user_id, str(asset_id)))}


@router.get("/assets/{asset_id}/content")
def asset_content(asset_id: UUID, request: Request, download: bool = False, local: bool = False,
                  actor: SessionUser = Depends(current_session)):
    assets = request.app.state.assets
    asset = str(asset_id)
    record = assets.get(actor.user_id, asset)
    r2 = request.app.state.r2_store
    if r2 and not local:
        url = r2.delivery_url(assets, actor.user_id, asset, session=actor.token_hash, download=download)
        if url:
            return RedirectResponse(url)
    path = assets.path(actor.user_id, asset, record["media_type"])
    if not path.is_file():
        raise ServiceError(404, "asset_unavailable", "图片文件不可用")
    response = FileResponse(path, media_type=record["media_type"], filename=path.name if download else None)
    if download or record["kind"] == "mask":
        return response
    return revalidate_image(request, response, f"{asset}-{path.suffix[1:]}")


@router.get("/assets/{asset_id}/thumbnail")
def asset_thumbnail(asset_id: UUID, request: Request, local: bool = False,
                    actor: SessionUser = Depends(current_session)):
    assets = request.app.state.assets
    asset = str(asset_id)
    r2 = request.app.state.r2_store
    if r2 and not local:
        url = r2.delivery_url(assets, actor.user_id, asset, session=actor.token_hash, thumbnail=True)
        if url:
            return RedirectResponse(url)
    data = assets.thumbnail(actor.user_id, asset)
    record = assets.get(actor.user_id, asset)
    response = Response(data, media_type=thumbnail_type(record["kind"], record["media_type"]))
    return revalidate_image(request, response, f"{asset}-thumb-v1")


@router.get("/assets/{asset_id}/annotations")
def asset_annotations(asset_id: UUID, request: Request, actor: SessionUser = Depends(current_session)):
    import json
    jobs = request.app.state.jobs
    jobs.assets.get(actor.user_id, str(asset_id))
    with jobs.db.connection() as conn:
        row = conn.execute("SELECT annotations_json FROM asset_annotations WHERE asset_id=? AND owner_id=?",
                           (str(asset_id), actor.user_id)).fetchone()
        if row:
            return {"annotations": json.loads(row[0])}
        # Older jobs stored annotations in their request, associated with the source image.
        rows = conn.execute("""SELECT request_json FROM generation_jobs WHERE owner_id=?
            AND json_extract(request_json, '$.source_asset_id')=?
            ORDER BY created_at DESC, rowid DESC""", (actor.user_id, str(asset_id)))
        for old in rows:
            annotations = json.loads(old[0]).get("annotations")
            if annotations:
                return {"annotations": annotations}
    return {"annotations": []}


class AssetAnnotationsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    annotations: list[AnnotationBody] = Field(max_length=20)


@router.patch("/assets/{asset_id}/annotations")
def save_asset_annotations(asset_id: UUID, body: AssetAnnotationsBody, request: Request,
                           actor: SessionUser = Depends(mutation_session)):
    jobs = request.app.state.jobs
    asset = jobs.assets.get(actor.user_id, str(asset_id))
    if asset["kind"] == "mask":
        raise ServiceError(400, "invalid_source", "蒙版不能保存空间标注")
    jobs.check_annotation_references(actor.user_id, body.annotations)
    with jobs.db.transaction() as conn:
        jobs.record_annotations(conn, actor.user_id, str(asset_id), body.annotations)
    return {"saved": True}


@router.post("/layout-preview")
def preview_layout(body: GenerationBody, request: Request, actor: SessionUser = Depends(mutation_session)):
    from webapp.backend.worker import build_messages

    if body.mode != "image_to_image" or not body.annotations:
        raise ServiceError(422, "invalid_preview", "请选择带标注的原图")
    jobs = request.app.state.jobs
    jobs.check_annotation_references(actor.user_id, body.annotations)
    if jobs.assets.get(actor.user_id, str(body.source_asset_id))["kind"] == "mask":
        raise ServiceError(400, "invalid_source", "蒙版不能用作底图")
    labels = []
    content = build_messages(body, actor.user_id, jobs.assets, labels)[0]["content"]
    images = []
    for i, part in enumerate(content):
        if part["type"] == "image_url":
            title = "布局底图" if not images else "空间标注图" if len(images) == 1 else "参考图"
            if len(images) >= 2 and content[i-1]["type"] == "text":
                title = content[i-1]["text"].split("，")[0]
            images.append({"title": title, "url": part["image_url"]["url"]})
    return {"images": images, "labels": labels}


@router.post("/jobs", status_code=202)
def submit(body: GenerationBody, request: Request, actor: SessionUser = Depends(mutation_session)):
    source, config = request.app.state.server_config.resolve(actor.user_id)
    if not config.configured:
        if source == "individual":
            raise ServiceError(503, "individual_key_invalid", "独立密钥配置异常，请联系管理员")
        raise ServiceError(503, "provider_unconfigured", "服务端尚未配置生成接口")
    if body.mode == "analyze" and not config.vision_model:
        raise ServiceError(503, "vision_unconfigured", "服务端尚未配置视觉分析模型")
    return {"job": request.app.state.jobs.submit(actor.user_id, request.headers.get("idempotency-key", ""), body,
                                                 key_source=source, base_url=config.base_url)}


@router.get("/jobs/{job_id}")
def job_status(job_id: UUID, request: Request, actor: SessionUser = Depends(current_session)):
    return {"job": request.app.state.jobs.get(actor.user_id, str(job_id))}


@router.post("/assets/{asset_id}/viewed")
def mark_result_viewed(asset_id: UUID, request: Request, actor: SessionUser = Depends(mutation_session)):
    with request.app.state.jobs.db.transaction() as conn:
        changed = conn.execute("UPDATE assets SET unread=0 WHERE id=? AND owner_id=? AND kind='result'",
                               (str(asset_id), actor.user_id))
        if not changed.rowcount:
            raise ServiceError(404, "asset_not_found", "图片不存在")
    return {"ok": True}


@router.post("/jobs/{job_id}/hide")
def hide_failed_job(job_id: UUID, request: Request, actor: SessionUser = Depends(mutation_session)):
    db = request.app.state.jobs.db
    with db.transaction() as conn:
        row = conn.execute("SELECT status FROM generation_jobs WHERE id=? AND owner_id=?",
                           (str(job_id), actor.user_id)).fetchone()
        if not row:
            raise ServiceError(404, "job_not_found", "任务不存在")
        if row["status"] not in ("failed", "timed_out"):
            raise ServiceError(409, "job_active", "只能移除失败或超时任务")
        conn.execute("INSERT OR IGNORE INTO hidden_jobs VALUES (?,?)", (str(job_id), actor.user_id))
    return {"hidden": True}


@router.get("/jobs")
def list_jobs(request: Request, limit: int = Query(30, ge=1, le=100), active: bool = False,
              actor: SessionUser = Depends(current_session)):
    if active and request.headers.get("x-workbench-active") == "1" and actor.user["role"] == "user":
        request.app.state.monitor.touch(actor.token_hash)
    jobs = request.app.state.jobs
    with jobs.db.connection() as conn:
        ids = [row["id"] for row in conn.execute("""SELECT id FROM generation_jobs
            WHERE owner_id=? AND NOT EXISTS (SELECT 1 FROM hidden_jobs WHERE job_id=generation_jobs.id)
            AND (?=0 OR status IN ('queued','running'))
            ORDER BY created_at DESC, rowid DESC LIMIT ?""", (actor.user_id, int(active), limit))]
    return {"jobs": [jobs.get(actor.user_id, job_id) for job_id in ids]}


@router.get("/job-requests/{key}")
def lookup_request(key: str, request: Request, actor: SessionUser = Depends(current_session)):
    jobs = request.app.state.jobs
    with jobs.db.connection() as conn:
        row = conn.execute("SELECT id FROM generation_jobs WHERE owner_id=? AND idempotency_key=?",
                           (actor.user_id, key)).fetchone()
    if not row:
        raise ServiceError(404, "job_not_found", "任务不存在")
    return {"job": jobs.get(actor.user_id, row["id"])}
