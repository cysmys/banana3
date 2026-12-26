"""Authenticated preferences and administrator-only provider configuration."""

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from webapp.backend.auth import SessionUser
from webapp.backend.auth_routes import admin_mutation, admin_session, current_session, mutation_session
from webapp.backend.camera_settings import camera_prompt, save_camera_prompt
from webapp.backend.layout import layout_prompt
from webapp.backend.errors import ServiceError
from webapp.backend.server_config import preference, set_preference
from webapp.backend import credits

router = APIRouter(prefix="/api")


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
    return {"low_quota_cny": preference(request.app.state.assets.db, actor.user_id)}


@router.patch("/preferences")
def save_preferences(body: PreferenceBody, request: Request, actor: SessionUser = Depends(mutation_session)):
    return {"low_quota_cny": set_preference(request.app.state.assets.db, actor.user_id, body.low_quota_cny)}


@router.get("/admin/provider")
def get_provider(request: Request, actor: SessionUser = Depends(admin_session)):
    return request.app.state.server_config.view()


@router.get("/admin/camera-prompt")
def get_camera_prompt(request: Request, actor: SessionUser = Depends(admin_session)):
    return {"template": camera_prompt(request.app.state.assets.db)}


@router.patch("/admin/camera-prompt")
def update_camera_prompt(body: PromptBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    return {"template": save_camera_prompt(request.app.state.assets.db, body.template)}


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
