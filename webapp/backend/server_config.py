"""Encrypted server provider settings and per-user preferences."""

import os
import time
from dataclasses import replace
from decimal import Decimal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from webapp.backend.errors import ServiceError
from webapp.backend.generation_settings import GenerationSettings, normalize_provider_url


class ServerConfig:
    def __init__(self, db, defaults: GenerationSettings, encryption_key: str | None = None):
        self.db, self.defaults = db, defaults
        self.encryption_key = encryption_key if encryption_key is not None else os.environ.get(
            "NB_WEB_CONFIG_ENCRYPTION_KEY", "")

    def cipher(self) -> Fernet:
        try:
            return Fernet(self.encryption_key.encode())
        except (ValueError, TypeError):
            raise ServiceError(503, "encryption_unconfigured", "请先配置服务端设置加密密钥") from None

    def current(self) -> GenerationSettings:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM server_provider_config WHERE id=1").fetchone()
        if not row:
            return self.defaults
        key = ""
        if (row["key_source"] == "env" and
                urlsplit(self.defaults.base_url).netloc.lower() == urlsplit(row["base_url"]).netloc.lower()):
            key = self.defaults.api_key
        if row["key_source"] == "stored":
            try:
                key = self.cipher().decrypt(row["encrypted_key"].encode()).decode()
            except (ServiceError, InvalidToken, ValueError, UnicodeError, AttributeError):
                key = ""  # Fail closed if the encryption key is unavailable or changed.
        return replace(self.defaults, base_url=row["base_url"], model=row["model"],
                       vision_model=row["vision_model"], api_key=key, enforce_public_dns=True)

    def view(self) -> dict:
        config = self.current()
        try:
            self.cipher()
            can_store_key = True
        except ServiceError:
            can_store_key = False
        with self.db.connection() as conn:
            row = conn.execute("SELECT key_source FROM server_provider_config WHERE id=1").fetchone()
        source = row["key_source"] if row else ("env" if self.defaults.api_key else "none")
        return {"base_url": config.base_url, "model": config.model, "vision_model": config.vision_model,
                "has_key": bool(config.api_key), "key_source": source, "can_store_key": can_store_key}

    def for_user(self, user_id: str) -> GenerationSettings:
        config = self.current()
        with self.db.connection() as conn:
            user = conn.execute("SELECT role, enabled FROM users WHERE id=?", (user_id,)).fetchone()
            row = conn.execute("SELECT * FROM user_provider_keys WHERE user_id=?", (user_id,)).fetchone()
        if not user or not user["enabled"]:
            return replace(config, api_key="")
        if user["role"] == "admin":
            return config
        key = ""
        origin = urlsplit(config.base_url).netloc.lower()
        if row and row["base_origin"] == origin:
            try:
                key = self.cipher().decrypt(row["encrypted_key"].encode()).decode()
            except (ServiceError, InvalidToken, ValueError, UnicodeError):
                pass
        return replace(config, api_key=key)

    def user_key_status(self, user_id: str) -> bool:
        return bool(self.for_user(user_id).api_key)

    def set_user_key(self, user_id: str, key: str | None):
        if key is not None and (not key or len(key) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in key)):
            raise ServiceError(400, "invalid_key", "API Key 格式无效")
        config = self.current()
        origin = urlsplit(config.base_url).netloc.lower()
        if key and not origin:
            raise ServiceError(400, "provider_unconfigured", "请先配置管理员高级设置中的 Base URL")
        encrypted = self.cipher().encrypt(key.encode()).decode() if key else None
        with self.db.transaction() as conn:
            user = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if not user or user["role"] != "user":
                raise ServiceError(404, "user_not_found", "普通用户不存在")
            if encrypted:
                conn.execute("INSERT OR REPLACE INTO user_provider_keys VALUES (?,?,?)", (user_id, encrypted, origin))
            else:
                conn.execute("DELETE FROM user_provider_keys WHERE user_id=?", (user_id,))

    def save(self, base_url: str, model: str, vision_model: str, api_key: str | None, clear_key: bool):
        try:
            base = normalize_provider_url(base_url)
        except ValueError:
            raise ServiceError(400, "invalid_url", "服务地址必须是无凭据的 HTTPS 地址") from None
        model, vision_model = model.strip(), vision_model.strip()
        if not model or any(c.isspace() for c in model + vision_model):
            raise ServiceError(400, "invalid_model", "请输入有效模型名称")
        if api_key and clear_key:
            raise ServiceError(400, "invalid_key", "不能同时设置和清除密钥")
        if api_key and any(ord(c) < 33 or ord(c) > 126 for c in api_key):
            raise ServiceError(400, "invalid_key", "API Key 格式无效")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM server_provider_config WHERE id=1").fetchone()
            old_base = row["base_url"] if row else self.defaults.base_url
            source = row["key_source"] if row else ("env" if self.defaults.api_key else "none")
            encrypted = row["encrypted_key"] if row else None
            # Prevent silently sending an existing secret to a different origin.
            if source != "none" and urlsplit(old_base).netloc.lower() != urlsplit(base).netloc.lower() and not (api_key or clear_key):
                raise ServiceError(400, "key_required", "更改服务主机时请重新输入 API Key 或明确清除密钥")
            if clear_key:
                source, encrypted = "none", None
            elif api_key:
                encrypted = self.cipher().encrypt(api_key.encode()).decode()
                source = "stored"
            conn.execute("""INSERT INTO server_provider_config VALUES (1,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url, model=excluded.model,
                vision_model=excluded.vision_model, key_source=excluded.key_source,
                encrypted_key=excluded.encrypted_key, updated_at=excluded.updated_at""",
                (base, model, vision_model, source, encrypted, int(time.time())))
        return self.view()


def preference(db, user_id: str) -> str:
    with db.connection() as conn:
        row = conn.execute("SELECT low_quota_cny FROM user_preferences WHERE user_id=?", (user_id,)).fetchone()
    return row[0] if row else "20.00"


def set_preference(db, user_id: str, value: Decimal) -> str:
    if not value.is_finite() or value < 0 or value > 1_000_000 or value.as_tuple().exponent < -2:
        raise ServiceError(400, "invalid_threshold", "阈值须为 0 至 1000000 元，最多两位小数")
    text = format(value.quantize(Decimal("0.01")), "f")
    with db.transaction() as conn:
        conn.execute("""INSERT INTO user_preferences VALUES (?,?) ON CONFLICT(user_id)
            DO UPDATE SET low_quota_cny=excluded.low_quota_cny""", (user_id, text))
    return text
