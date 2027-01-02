"""Persistent, idempotent generation queue. Running jobs are never requeued."""

import hashlib
import json
import re
import secrets
import time
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from webapp.backend.assets import AssetStore
from webapp.backend.database import Database
from webapp.backend.room import room_camera
from webapp.backend.errors import ServiceError
from webapp.backend.generation_settings import GenerationSettings, TaskLimits
from webapp.backend import credits
from webapp.backend.generation_errors import safe_identifier
from app.core.usage_log import provider_origin


class PlaneAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    xmin: float = Field(ge=0, le=1)
    ymin: float = Field(ge=0, le=1)
    xmax: float = Field(ge=0, le=1)
    ymax: float = Field(ge=0, le=1)
    name: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=1000)
    reference_asset_id: UUID | None = None
    shape: Literal["rect", "ellipse", "polygon"] = "rect"
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_geometry(self):
        if self.xmin >= self.xmax or self.ymin >= self.ymax:
            raise ValueError("invalid bounds")
        if self.shape == "polygon":
            if len(self.points) < 3 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in self.points):
                raise ValueError("invalid polygon")
            xs, ys = zip(*self.points)
            if (abs(min(xs) - self.xmin) > 0.0001 or abs(max(xs) - self.xmax) > 0.0001 or
                    abs(min(ys) - self.ymin) > 0.0001 or abs(max(ys) - self.ymax) > 0.0001):
                raise ValueError("polygon bounds mismatch")
        elif self.points:
            raise ValueError("unexpected points")
        return self


FaceName = Literal["正面", "背面", "左侧面", "右侧面", "顶面", "底面"]


class FaceDesign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=1000)
    reference_asset_id: UUID | None = None


class BoxAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    shape: Literal["box"]
    name: str = Field(max_length=80)
    description: str = Field(default="", max_length=1000)
    points: list = Field(default_factory=list, max_length=0)
    xmin: float = Field(ge=0, le=1)
    ymin: float = Field(ge=0, le=1)
    xmax: float = Field(ge=0, le=1)
    ymax: float = Field(ge=0, le=1)
    depth: float = Field(ge=.01, le=1)
    yaw: float = Field(ge=-180, le=180)
    horizon: float = Field(ge=0, le=1)
    faces: dict[FaceName, FaceDesign]
    room: list[tuple[float, float]] | None = Field(default=None, min_length=6, max_length=6)
    distance: float | None = Field(default=None, ge=0, le=1.6)

    @model_validator(mode="after")
    def validate_box(self):
        if self.xmin >= self.xmax or self.ymin >= self.ymax:
            raise ValueError("invalid box bounds")
        if (self.room is None) != (self.distance is None):
            raise ValueError("incomplete calibration")
        if self.room:
            room_camera(self.room)
        return self


AnnotationBody = PlaneAnnotation | BoxAnnotation


class CameraView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["左侧", "右侧"]
    angle: int = Field(strict=True, ge=1, le=90)
    subject: str = Field(default="", max_length=200)


class GenerationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["text_to_image", "image_to_image", "inpaint", "upscale", "analyze"]
    prompt: str = Field(default="", max_length=8000)
    prompt_style_name: str = Field(default="", max_length=80)
    prompt_style_prompt: str = Field(default="", max_length=8000)
    style_name: str = Field(default="", max_length=80)
    style_prompt: str = Field(default="", max_length=8000)
    aspect_ratio: Literal["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "原图比例"] = "1:1"
    resolution: Literal["1K", "2K", "4K"] = "1K"
    source_asset_id: UUID | None = None
    mask_asset_id: UUID | None = None
    reference_asset_id: UUID | None = None
    annotations: list[AnnotationBody] = Field(default_factory=list, max_length=20)
    persist_annotations: bool = True
    camera_view: CameraView | None = None

    @model_validator(mode="after")
    def validate_mode(self):
        if self.style_prompt and self.mode != "image_to_image":
            raise ValueError("style transform requires image editing")
        if self.camera_view and (self.mode != "image_to_image" or self.annotations or
                                 self.style_prompt or self.style_name or self.prompt_style_prompt or self.prompt_style_name):
            raise ValueError("camera view requires an independent image edit")
        if (self.mode not in ("upscale", "analyze") and not self.prompt.strip() and not self.annotations and
                not self.prompt_style_prompt and not self.style_prompt and not self.camera_view):
            raise ValueError("prompt required")
        if self.mode == "text_to_image" and (self.source_asset_id or self.mask_asset_id):
            raise ValueError("text generation cannot use assets")
        if self.mode != "text_to_image" and not self.source_asset_id:
            raise ValueError("source required")
        if self.mode == "inpaint" and not self.mask_asset_id:
            raise ValueError("mask required")
        if self.mode != "inpaint" and self.mask_asset_id:
            raise ValueError("mask not allowed")
        if self.annotations and self.mode != "image_to_image":
            raise ValueError("annotations require image editing")
        if self.reference_asset_id and (self.mode in ("analyze", "upscale") or self.camera_view or self.style_prompt):
            raise ValueError("reference requires a prompt-based generation or edit")
        if self.mode == "upscale" and self.resolution not in ("2K", "4K"):
            raise ValueError("upscale requires 2K or 4K")
        return self


class JobStore:
    def __init__(self, db: Database, assets: AssetStore, settings: GenerationSettings):
        self.db, self.assets, self.settings = db, assets, settings

    def check_annotation_references(self, owner: str, annotations: list[AnnotationBody]) -> None:
        for item in annotations:
            designs = item.faces.values() if isinstance(item, BoxAnnotation) else [item]
            for design in designs:
                if design.reference_asset_id:
                    ref = self.assets.get(owner, str(design.reference_asset_id))
                    if ref["kind"] == "mask":
                        raise ServiceError(400, "invalid_reference", "参考图不能使用蒙版")

    @staticmethod
    def record_annotations(conn, owner: str, asset_id: str, annotations: list[AnnotationBody]) -> None:
        payload = json.dumps([item.model_dump(mode="json") for item in annotations], ensure_ascii=False)
        conn.execute("""INSERT INTO asset_annotations VALUES (?,?,?)
            ON CONFLICT(asset_id) DO UPDATE SET annotations_json=excluded.annotations_json""",
            (asset_id, owner, payload))

    def submit(self, owner: str, key: str, body: GenerationBody, *,
               key_source: str | None = None, base_url: str | None = None) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{16,128}", key or ""):
            raise ServiceError(400, "idempotency_required", "请提供 16 至 128 位 Idempotency-Key")
        source = self.assets.get(owner, str(body.source_asset_id)) if body.source_asset_id else None
        reference = self.assets.get(owner, str(body.reference_asset_id)) if body.reference_asset_id else None
        if reference and reference["kind"] == "mask":
            raise ServiceError(400, "invalid_reference", "参考图不能使用蒙版")
        self.check_annotation_references(owner, body.annotations)
        mask = self.assets.get(owner, str(body.mask_asset_id)) if body.mask_asset_id else None
        if source and source["kind"] == "mask":
            raise ServiceError(400, "invalid_source", "原图不能使用蒙版资产")
        if mask and (mask["kind"] != "mask" or not source or
                     (mask["width"], mask["height"]) != (source["width"], source["height"])):
            raise ServiceError(400, "invalid_mask", "蒙版须与原图尺寸一致")
        # Keep existing idempotency fingerprints for clients that use the default behavior.
        excluded = {"persist_annotations": True} if body.persist_annotations else {}
        if body.camera_view is None:
            excluded["camera_view"] = True
        elif not body.camera_view.subject:
            excluded["camera_view"] = {"subject"}
        request = body.model_dump(mode="json", exclude=excluded)
        encoded = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id, fingerprint FROM generation_jobs WHERE owner_id=? AND idempotency_key=?",
                                    (owner, key)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ServiceError(409, "idempotency_conflict", "相同请求标识对应了不同参数")
                job_id = existing["id"]
            else:
                user_count = conn.execute("""SELECT COUNT(*) FROM generation_jobs
                    WHERE owner_id=? AND status IN ('queued','running')""", (owner,)).fetchone()[0]
                total = conn.execute("SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running')").fetchone()[0]
                limits = TaskLimits.read(conn, self.settings)
                if user_count >= limits.max_user_queue or total >= limits.max_global_queue:
                    raise ServiceError(429, "queue_full", "任务队列已满，请稍后提交")
                job_id = str(uuid4())
                # Server-only routing metadata is not part of the client's idempotency fingerprint.
                if key_source is not None:
                    request["_key_source"] = key_source
                conn.execute("""INSERT INTO generation_jobs
                    (id, owner_id, idempotency_key, fingerprint, request_json, status, created_at, provider_origin)
                    VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)""", (job_id, owner, key, fingerprint,
                    json.dumps(request, ensure_ascii=False), int(time.time()), provider_origin(base_url or self.settings.base_url)))
                if body.mode != "analyze":
                    credits.reserve(conn, owner, job_id)
                if body.source_asset_id and body.mode == "image_to_image" and body.persist_annotations and not body.camera_view:
                    self.record_annotations(conn, owner, str(body.source_asset_id), body.annotations)
        return self.get(owner, job_id)

    def get(self, owner: str, job_id: str) -> dict:
        with self.db.connection() as conn:
            row = conn.execute("""SELECT id, status, created_at, started_at, finished_at, error_code,
                usage_json, analysis_json, request_json, deadline FROM generation_jobs WHERE id=? AND owner_id=?""", (job_id, owner)).fetchone()
            if not row:
                raise ServiceError(404, "job_not_found", "任务不存在")
            results = [dict(r, unread=bool(r["unread"])) for r in conn.execute("""SELECT id, kind, width, height, size_bytes, created_at, media_type, unread
                FROM assets WHERE job_id=? AND owner_id=? ORDER BY created_at, id""", (job_id, owner))]
            request = json.loads(row["request_json"])
            source_id = request.get("source_asset_id")
            source = conn.execute("""SELECT id, kind, width, height, size_bytes, created_at, media_type
                FROM assets WHERE id=? AND owner_id=? AND kind IN ('upload','result')""",
                (source_id, owner)).fetchone() if source_id else None
        if row["status"] == "running" and row["deadline"] is not None and row["deadline"] <= int(time.time()):
            self.expire()
            return self.get(owner, job_id)
        return {"id": row["id"], "mode": request["mode"], "source_asset_id": source_id,
                "source_asset": dict(source) if source else None, "status": row["status"],
                "annotations": request.get("annotations", []), "reference_asset_id": request.get("reference_asset_id"),
                "prompt": request.get("prompt", ""),
                "camera_view": request.get("camera_view"),
                "created_at": row["created_at"], "started_at": row["started_at"], "finished_at": row["finished_at"],
                "error_code": row["error_code"], "usage": json.loads(row["usage_json"]) if row["usage_json"] else None,
                "results": results, "analysis": json.loads(row["analysis_json"]) if row["analysis_json"] else None}

    def expire(self) -> None:
        with self.db.transaction() as conn:
            now = int(time.time())
            conn.execute("""UPDATE generation_jobs SET status='timed_out', finished_at=?, error_code='job_timeout'
                WHERE status='running' AND deadline<=?""", (now, now))

    def claim(self) -> dict | None:
        now = int(time.time())
        with self.db.transaction() as conn:
            conn.execute("""UPDATE generation_jobs SET status='timed_out', finished_at=?, error_code='job_timeout'
                WHERE status='running' AND deadline<=?""", (now, now))
            count = conn.execute("SELECT COUNT(*) FROM generation_jobs WHERE status='running'").fetchone()[0]
            limits = TaskLimits.read(conn, self.settings)
            if count >= limits.global_concurrency:
                return None
            row = conn.execute("""SELECT q.* FROM generation_jobs q WHERE q.status='queued'
                AND (SELECT COUNT(*) FROM generation_jobs r WHERE r.status='running' AND r.owner_id=q.owner_id) < ?
                ORDER BY q.created_at, q.rowid LIMIT 1""", (limits.user_concurrency,)).fetchone()
            if not row:
                return None
            token = secrets.token_hex(32)
            conn.execute("""UPDATE generation_jobs SET status='running', started_at=?, deadline=?, run_token=?
                WHERE id=? AND status='queued'""", (now, now + self.settings.timeout_seconds, token, row["id"]))
            request = json.loads(row["request_json"])
            source = request.pop("_key_source", None)
            return {"id": row["id"], "owner_id": row["owner_id"], "request_json": json.dumps(request),
                    "key_source": source, "provider_origin": row["provider_origin"], "run_token": token}

    def dispatch_once(self, job: dict) -> bool:
        with self.db.transaction() as conn:
            changed = conn.execute("""UPDATE generation_jobs SET dispatched_at=?, provider_origin=?,
                request_model=CASE WHEN json_extract(request_json,'$.mode')!='analyze' THEN ? END
                WHERE id=? AND run_token=?
                AND status='running' AND dispatched_at IS NULL AND deadline>?
                AND (json_extract(request_json,'$.mode')='analyze' OR
                    EXISTS (SELECT 1 FROM job_credit c WHERE c.job_id=generation_jobs.id))
                AND NOT EXISTS (SELECT 1 FROM credit_ledger l WHERE l.job_id=generation_jobs.id)
                AND EXISTS (SELECT 1 FROM users WHERE users.id=generation_jobs.owner_id AND enabled=1)""",
                (int(time.time()), provider_origin(self.settings.base_url),
                 safe_identifier(self.settings.model, self.settings.api_key, model=True),
                 job["id"], job["run_token"], int(time.time())))
            return changed.rowcount == 1

    def reject_undispatched(self, job: dict) -> None:
        with self.db.transaction() as conn:
            conn.execute("""UPDATE generation_jobs SET status='failed', error_code='dispatch_rejected', finished_at=?
                WHERE id=? AND run_token=? AND status='running' AND dispatched_at IS NULL""",
                (int(time.time()), job["id"], job["run_token"]))

    def finish_analysis(self, job: dict, regions: list[dict], usage: dict) -> None:
        with self.db.transaction() as conn:
            conn.execute("""UPDATE generation_jobs SET status='succeeded', finished_at=?, analysis_json=?, usage_json=?
                WHERE id=? AND run_token=? AND status='running' AND deadline>?""",
                (int(time.time()), json.dumps(regions, ensure_ascii=False), json.dumps(usage),
                 job["id"], job["run_token"], int(time.time())))

    def fail(self, job: dict, code: str, usage: dict | None = None, timed_out: bool = False, *, provider=None) -> None:
        with self.db.transaction() as conn:
            conn.execute("""UPDATE generation_jobs SET status=?, error_code=?, finished_at=?, usage_json=?,
                upstream_status=?, upstream_id=?, upstream_ms=?
                WHERE id=? AND run_token=? AND status='running'""",
                ("timed_out" if timed_out else "failed", code, int(time.time()),
                 json.dumps(usage) if usage else None, getattr(provider, "upstream_status", None),
                 safe_identifier(getattr(provider, "upstream_id", None), self.settings.api_key),
                 getattr(provider, "upstream_ms", None), job["id"], job["run_token"]))
