"""Authenticated history, usage and administrator-only desktop import endpoints."""

import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from webapp.backend.auth import SessionUser
from webapp.backend.auth_routes import admin_mutation, admin_session, current_session
from webapp.backend.errors import ServiceError
from webapp.backend import legacy, records

router = APIRouter(prefix="/api")


class ImportBody(BaseModel):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.get("/history")
def get_history(request: Request, offset: int = Query(0, ge=0), limit: int = Query(40, ge=1, le=100),
                actor: SessionUser = Depends(current_session)):
    return records.history(request.app.state.assets.db, actor.user_id, offset, limit)


@router.get("/usage")
def get_usage(request: Request, start: int, end: int, offset: int = Query(0, ge=0),
              limit: int = Query(50, ge=1, le=100), actor: SessionUser = Depends(current_session)):
    if end <= start or end - start > 33 * 86400:
        raise ServiceError(400, "invalid_period", "查询范围无效")
    return records.usage_report(request.app.state.assets.db, actor.user_id, start, end, offset, limit)


@router.get("/admin/legacy/preview")
def preview(request: Request, actor: SessionUser = Depends(admin_session)):
    if actor.user_id != legacy.primary_admin(request.app.state.assets.db):
        raise ServiceError(403, "forbidden", "仅初始管理员可导入桌面数据")
    return legacy.inspect(*legacy.sources(), request.app.state.generation_settings)[0]


@router.post("/admin/legacy/import")
async def perform_import(body: ImportBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    def run():
        report, plans = legacy.inspect(*legacy.sources(), request.app.state.generation_settings)
        return legacy.import_plans(report, plans, body.fingerprint, actor.user_id, request.app.state.assets)
    return await run_in_threadpool(run)


@router.get("/admin/legacy/batches")
def batches(request: Request, actor: SessionUser = Depends(admin_session)):
    db = request.app.state.assets.db
    if actor.user_id != legacy.primary_admin(db):
        raise ServiceError(403, "forbidden", "仅初始管理员可查看导入记录")
    with db.connection() as conn:
        rows = conn.execute("""SELECT fingerprint, report_json, result_json, imported_at FROM legacy_batches
            WHERE owner_id=? ORDER BY id DESC LIMIT 20""", (actor.user_id,)).fetchall()
    return {"batches": [{"fingerprint": r["fingerprint"], "report": json.loads(r["report_json"]),
                         "result": json.loads(r["result_json"]), "imported_at": r["imported_at"]} for r in rows]}
