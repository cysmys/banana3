"""HTTP adapters for authentication and administrator operations."""

from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from webapp.backend.auth import AuthError, AuthService, SessionUser
from webapp.backend.settings import WebSettings

COOKIE = "nb_session"
router = APIRouter(prefix="/api")


class GuideStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["skipped", "completed"]


class AnnotationLesson(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint: int = Field(strict=True, ge=1, le=3)


class LoginBody(BaseModel):
    username: str = Field(max_length=128)
    password: str = Field(max_length=128)


class PasswordBody(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class CreateUserBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


class UserKeyBody(BaseModel):
    api_key: str | None = Field(max_length=1024, repr=False)


class EnabledBody(BaseModel):
    enabled: bool


class NoteBody(BaseModel):
    note: str = Field(max_length=500)


def service(request: Request) -> AuthService:
    return request.app.state.auth


def require_origin(request: Request) -> None:
    origin = request.headers.get("origin", "")
    settings: WebSettings = request.app.state.settings
    if origin not in settings.allowed_origins:
        raise AuthError(403, "origin_rejected", "请求来源不受信任")


def current_session(request: Request, auth: AuthService = Depends(service)) -> SessionUser:
    return auth.session(request.cookies.get(COOKIE))


def mutation_session(request: Request, actor: SessionUser = Depends(current_session),
                     auth: AuthService = Depends(service)) -> SessionUser:
    require_origin(request)
    auth.check_csrf(actor, request.headers.get("x-csrf-token"))
    return actor


def admin_session(actor: SessionUser = Depends(current_session)) -> SessionUser:
    if actor.user["role"] != "admin":
        raise AuthError(403, "forbidden", "需要管理员权限")
    return actor


def admin_mutation(actor: SessionUser = Depends(mutation_session)) -> SessionUser:
    if actor.user["role"] != "admin":
        raise AuthError(403, "forbidden", "需要管理员权限")
    return actor


def set_session(response: Response, request: Request, token: str) -> None:
    settings: WebSettings = request.app.state.settings
    response.set_cookie(COOKIE, token, max_age=settings.session_seconds, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/")


@router.post("/auth/login")
def login(body: LoginBody, request: Request, response: Response, auth: AuthService = Depends(service)):
    require_origin(request)
    ip = request.client.host if request.client else "unknown"
    token, csrf, user = auth.login(body.username, body.password, ip)
    set_session(response, request, token)
    return {"user": user, "csrf_token": csrf}


@router.get("/auth/session")
def session(actor: SessionUser = Depends(current_session)):
    return {"user": actor.user, "csrf_token": actor.csrf_token}


@router.post("/auth/guide")
def finish_guide(body: GuideStatus, actor: SessionUser = Depends(mutation_session),
                 auth: AuthService = Depends(service)):
    auth.finish_guide(actor, body.status)
    return {"ok": True}


@router.post("/auth/guide/annotations")
def annotation_lesson(body: AnnotationLesson, actor: SessionUser = Depends(mutation_session),
                      auth: AuthService = Depends(service)):
    auth.save_annotation_lesson(actor, body.checkpoint)
    return {"ok": True}


@router.post("/auth/guide/inpaint")
def finish_inpaint_lesson(actor: SessionUser = Depends(mutation_session), auth: AuthService = Depends(service)):
    auth.finish_practice(actor, "inpaint")
    return {"ok": True}


@router.post("/auth/guide/box")
def finish_box_lesson(actor: SessionUser = Depends(mutation_session), auth: AuthService = Depends(service)):
    auth.finish_practice(actor, "box")
    return {"ok": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response, actor: SessionUser = Depends(mutation_session),
           auth: AuthService = Depends(service)):
    auth.logout(actor)
    settings: WebSettings = request.app.state.settings
    response.delete_cookie(COOKIE, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")
    return {"ok": True}


@router.post("/auth/password")
def change_password(body: PasswordBody, request: Request, response: Response,
                    actor: SessionUser = Depends(mutation_session), auth: AuthService = Depends(service)):
    ip = request.client.host if request.client else "unknown"
    token, csrf = auth.change_password(actor, body.current_password, body.new_password, ip)
    set_session(response, request, token)
    return {"user": actor.user, "csrf_token": csrf}


@router.get("/admin/users")
def list_users(request: Request, actor: SessionUser = Depends(admin_session), auth: AuthService = Depends(service)):
    from webapp.backend.credits import wallet
    users = auth.list_users(actor)
    for user in users:
        source, config = request.app.state.server_config.resolve(user["id"])
        user["provider_key_source"] = source
        user["has_api_key"] = source == "individual" or (source == "admin" and bool(config.api_key))
        user["provider_configured"] = config.configured
        user["credit_cny"] = wallet(request.app.state.assets.db, user["id"])["cny"]
    return {"users": users}


@router.post("/admin/users/auto", status_code=201)
def create_numbered_user(request: Request, actor: SessionUser = Depends(admin_mutation), auth: AuthService = Depends(service)):
    return {"user": auth.create_numbered_user(actor, request.app.state.server_config.cipher())}


@router.post("/admin/users/{user_id}/api-key")
def set_user_key(user_id: str, body: UserKeyBody, request: Request, actor: SessionUser = Depends(admin_mutation)):
    request.app.state.server_config.set_user_key(user_id, body.api_key)
    return {"ok": True}


@router.post("/admin/users", status_code=201)
def create_user(body: CreateUserBody, actor: SessionUser = Depends(admin_mutation),
                auth: AuthService = Depends(service)):
    return {"user": auth.create_user(actor, body.username, body.password)}


@router.patch("/admin/users/{user_id}")
def set_enabled(user_id: str, body: EnabledBody, actor: SessionUser = Depends(admin_mutation),
                auth: AuthService = Depends(service)):
    return {"user": auth.set_enabled(actor, user_id, body.enabled)}


@router.patch("/admin/users/{user_id}/note")
def set_note(user_id: str, body: NoteBody, actor: SessionUser = Depends(admin_mutation),
             auth: AuthService = Depends(service)):
    return {"user": auth.set_note(actor, user_id, body.note)}


@router.post("/admin/users/{user_id}/password")
def reset_password(user_id: str, request: Request, actor: SessionUser = Depends(admin_mutation),
                   auth: AuthService = Depends(service)):
    auth.reset_password(actor, user_id, request.app.state.server_config.cipher())
    return {"ok": True}


@router.post("/admin/users/{user_id}/copy-password")
def copy_password(user_id: str, request: Request, actor: SessionUser = Depends(admin_mutation),
                  auth: AuthService = Depends(service)):
    return {"password": auth.issued_password(actor, user_id, request.app.state.server_config.cipher())}
