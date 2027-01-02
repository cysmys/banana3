"""Authenticated quota and administrator-only billing and provider configuration."""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Query
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr

from webapp.backend.auth import SessionUser
from webapp.backend.auth_routes import admin_mutation, admin_session, current_session
from webapp.backend.camera_settings import camera_prompt, save_camera_prompt
from webapp.backend.analysis_settings import analysis_prompt, save_analysis_prompt
from webapp.backend.layout import layout_prompt
from webapp.backend.errors import ServiceError
from webapp.backend import credits
from webapp.backend.generation_errors import error_report
from webapp.backend.generation_settings import TaskLimits

router = APIRouter(prefix="/api")
DEFAULT_MANUAL_URL = "https://my.feishu.cn/wiki/Uzrkwfe7Bi8JHWkur8GcACESnfh"


class HelpLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: HttpUrl


@router.get("/admin/task-limits")
def task_limits(request: Request, actor: SessionUser = Depends(admin_session)):
    jobs = request.app.state.jobs
    with jobs.db.connection() as conn:
        return TaskLimits.read(conn, jobs.settings)


@router.patch("/admin/task-limits")
def update_task_limits(request: Request, body: TaskLimits, actor: SessionUser = Depends(admin_mutation)):
    if body.user_concurrency > body.global_concurrency or body.max_user_queue > body.max_global_queue:
        raise ServiceError(422, "invalid_limits", "个人上限不能超过对应的总体上限")
    if body.global_concurrency > body.max_global_queue or body.user_concurrency > body.max_user_queue:
        raise ServiceError(422, "invalid_limits", "并发数不能超过对应的任务数")
    with request.app.state.jobs.db.transaction() as conn:
        conn.execute("""INSERT INTO task_limits
            (id,global_concurrency,user_concurrency,max_global_queue,max_user_queue)
            VALUES (1,:global_concurrency,:user_concurrency,:max_global_queue,:max_user_queue)
            ON CONFLICT(id) DO UPDATE SET global_concurrency=excluded.global_concurrency,
                user_concurrency=excluded.user_concurrency, max_global_queue=excluded.max_global_queue,
                max_user_queue=excluded.max_user_queue""", body.model_dump())
    return body


@router.get("/admin/generation-errors")
def generation_errors(request: Request, start: date | None = None, end: date | None = None,
                      user: str = Query("", max_length=80), job_id: str = Query("", max_length=64),
                      error: str = Query("", max_length=64), offset: int = Query(0, ge=0, le=10_000_000),
                      actor: SessionUser = Depends(admin_session)):
    return error_report(request.app.state.jobs.db, start, end, user, job_id, error, offset)


@router.get("/help-link")
def get_help_link(request: Request, actor: SessionUser = Depends(current_session)):
    with request.app.state.assets.db.connection() as conn:
        row = conn.execute("SELECT manual_url FROM help_settings WHERE id=1").fetchone()
    return {"url": row["manual_url"] if row else DEFAULT_MANUAL_URL}


@router.patch("/admin/help-link")
def update_help_link(body: HelpLinkBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    if body.url.scheme != "https" or body.url.username or body.url.password:
        raise ServiceError(422, "invalid_help_link", "请填写不含账号密码的 HTTPS 链接")
    url = str(body.url)
    with request.app.state.assets.db.transaction() as conn:
        conn.execute("""INSERT INTO help_settings (id, manual_url) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET manual_url=excluded.manual_url""", (url,))
    return {"url": url}


class PreferenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low_quota_cny: Decimal = Field(ge=0, le=1_000_000, allow_inf_nan=False)


class PromptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: str = Field(min_length=1, max_length=8000)


class CreditAmount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_cny: Decimal = Field(allow_inf_nan=False)


class TopupBody(CreditAmount):
    request_key: UUID


class ProviderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=512)
    model: str = Field(min_length=1, max_length=128)
    vision_model: str = Field(default="", max_length=128)
    api_key: SecretStr | None = Field(default=None, max_length=1024)
    clear_key: bool = False


@router.get("/preferences")
def get_preferences(request: Request, actor: SessionUser = Depends(current_session)):
    # Older workspaces still read the threshold from this endpoint.
    with request.app.state.assets.db.connection() as conn:
        value = conn.execute("SELECT low_quota_cents FROM credit_settings WHERE id=1").fetchone()[0]
    return {"low_quota_cny": credits.money(value)}


@router.patch("/preferences")
def save_preferences(body: PreferenceBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    value = 0 if body.low_quota_cny == 0 else credits.cents(body.low_quota_cny)
    with request.app.state.assets.db.transaction() as conn:
        conn.execute("UPDATE credit_settings SET low_quota_cents=? WHERE id=1", (value,))
    return {"low_quota_cny": credits.money(value)}


@router.get("/admin/provider")
def get_provider(request: Request, actor: SessionUser = Depends(admin_session)):
    return request.app.state.server_config.view()


@router.get("/admin/camera-prompt")
def get_camera_prompt(request: Request, actor: SessionUser = Depends(admin_session)):
    return {"template": camera_prompt(request.app.state.assets.db)}


@router.patch("/admin/camera-prompt")
def update_camera_prompt(body: PromptBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    return {"template": save_camera_prompt(request.app.state.assets.db, body.template)}


@router.get("/admin/analysis-prompt")
def get_analysis_prompt(request: Request, actor: SessionUser = Depends(admin_session)):
    from app.api.prompt_builder import ANALYSIS_PROMPT_SUFFIX

    return {"template": analysis_prompt(request.app.state.assets.db), "suffix": ANALYSIS_PROMPT_SUFFIX}


@router.patch("/admin/analysis-prompt")
def update_analysis_prompt(body: PromptBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    return {"template": save_analysis_prompt(request.app.state.assets.db, body.template)}


@router.get("/admin/layout-prompt")
def get_layout_prompt(request: Request, actor: SessionUser = Depends(admin_session)):
    return {"template": layout_prompt(request.app.state.assets.db)}


@router.patch("/admin/layout-prompt")
def update_layout_prompt(body: PromptBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    template = body.template.strip()
    if not template:
        raise ServiceError(422, "empty_prompt", "请填写立体布局基础提示词")
    with request.app.state.assets.db.transaction() as conn:
        conn.execute("""INSERT INTO layout_prompt_settings VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET template=excluded.template""", (template,))
    return {"template": template}


@router.patch("/admin/provider")
def save_provider(body: ProviderBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    store = request.app.state.server_config
    view = store.save(body.base_url, body.model, body.vision_model,
                      body.api_key.get_secret_value() if body.api_key else None, body.clear_key)
    config = store.current()
    request.app.state.generation_settings = config
    request.app.state.jobs.settings = config
    return view


@router.post("/admin/provider/check")
def check_provider(request: Request, actor: SessionUser = Depends(admin_mutation)):
    return request.app.state.quota_service.connection_check()


@router.get("/quota")
def quota(request: Request, refresh: bool = False, actor: SessionUser = Depends(current_session)):
    return credits.wallet(request.app.state.assets.db, actor.user_id)


@router.get("/admin/credits/initial")
def get_initial(request: Request, actor: SessionUser = Depends(admin_session)):
    with request.app.state.assets.db.connection() as conn:
        value = conn.execute("SELECT initial_cents FROM credit_settings WHERE id=1").fetchone()[0]
    return {"initial_cny": credits.money(value)}


@router.patch("/admin/credits/initial")
def save_initial(body: CreditAmount, request: Request, actor: SessionUser = Depends(admin_mutation)):
    value = 0 if body.amount_cny == 0 else credits.cents(body.amount_cny)
    with request.app.state.assets.db.transaction() as conn:
        conn.execute("UPDATE credit_settings SET initial_cents=? WHERE id=1", (value,))
    return {"initial_cny": credits.money(value)}


@router.get("/admin/topups")
def topups(request: Request, month: str, actor: SessionUser = Depends(admin_session)):
    return credits.spending_ranking(request.app.state.assets.db, month, topups=True)


@router.get("/admin/topups/{user_id}")
def topup_details(request: Request, user_id: str, month: str, offset: int = Query(0, ge=0),
                  actor: SessionUser = Depends(admin_session)):
    return credits.topup_details(request.app.state.assets.db, user_id, month, offset)


@router.get("/admin/spending")
def spending(request: Request, month: str | None = None, actor: SessionUser = Depends(admin_session)):
    return credits.spending_ranking(request.app.state.assets.db, month)


@router.get("/admin/spending/{user_id}")
def spending_period(request: Request, user_id: str, month: str | None = None, days: Literal["7"] = "7",
                    end: date | None = None, actor: SessionUser = Depends(admin_session)):
    return credits.spending_period(request.app.state.assets.db, user_id, month, end)


@router.get("/admin/spending/{user_id}/details")
def spending_details(request: Request, user_id: str, day: date, offset: int = Query(0, ge=0),
                     actor: SessionUser = Depends(admin_session)):
    return credits.spending_details(request.app.state.assets.db, user_id, day, offset)


@router.post("/admin/spending/{user_id}/refund/{charge_id}")
def refund(user_id: str, charge_id: int, request: Request, actor: SessionUser = Depends(admin_mutation)):
    if not 0 < charge_id < 2**63:
        raise ServiceError(422, "invalid_charge", "扣费流水编号无效")
    return credits.refund(request.app.state.assets.db, actor.user_id, user_id, charge_id)


@router.get("/admin/credits/price")
def get_price(request: Request, actor: SessionUser = Depends(admin_session)):
    with request.app.state.assets.db.connection() as conn:
        return {"price_cny": credits.money(credits.price(conn))}


@router.patch("/admin/credits/price")
def save_price(body: CreditAmount, request: Request, actor: SessionUser = Depends(admin_mutation)):
    value = credits.cents(body.amount_cny)
    with request.app.state.assets.db.transaction() as conn:
        conn.execute("UPDATE credit_settings SET price_cents=? WHERE id=1", (value,))
    return {"price_cny": credits.money(value)}


@router.post("/admin/users/{user_id}/credits")
def add_credit(user_id: str, body: TopupBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    credits.topup(request.app.state.assets.db, actor.user_id, user_id, body.amount_cny, str(body.request_key))
    return credits.wallet(request.app.state.assets.db, user_id)


@router.get("/admin/users/{user_id}/credits")
def credit_history(user_id: str, request: Request, offset: int = Query(0, ge=0),
                   actor: SessionUser = Depends(admin_session)):
    db = request.app.state.assets.db
    return {**credits.wallet(db, user_id), **credits.ledger(db, user_id, offset)}


@router.get("/admin/quota")
def quota_details(request: Request, actor: SessionUser = Depends(admin_session)):
    return credits.wallet(request.app.state.assets.db, actor.user_id)
