"""Server-only provider configuration and resource limits."""

import os
import ipaddress
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field


MAX_CONCURRENCY = 100


class TaskLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    global_concurrency: int = Field(ge=1, le=MAX_CONCURRENCY)
    user_concurrency: int = Field(ge=1, le=MAX_CONCURRENCY)
    max_global_queue: int = Field(ge=1, le=500)
    max_user_queue: int = Field(ge=1, le=500)

    @classmethod
    def read(cls, conn, defaults):
        row = conn.execute("""SELECT global_concurrency, user_concurrency, max_global_queue, max_user_queue
                              FROM task_limits WHERE id=1""").fetchone()
        if row:
            return cls(**dict(row))
        return cls(**{key: getattr(defaults, key) for key in cls.model_fields})


def normalize_provider_url(value: str) -> str:
    base = value.strip().rstrip("/")
    if not base:
        return ""
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or "\\" in base or any(c.isspace() or ord(c) < 32 for c in base)):
        raise ValueError("服务地址必须是无凭据的 HTTPS 地址")
    _ = parsed.port
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")) or "%" in host:
        raise ValueError("服务地址必须使用公网主机")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("服务地址必须使用公网主机")
    return base if base.endswith("/v1") else base + "/v1"


@dataclass(frozen=True)
class GenerationSettings:
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    model: str = "gemini-nano-banana-3"
    vision_model: str = ""
    enforce_public_dns: bool = False
    global_concurrency: int = MAX_CONCURRENCY
    user_concurrency: int = 1
    timeout_seconds: int = 180
    max_upload_bytes: int = 20 * 1024 * 1024
    max_pixels: int = 24_000_000
    max_image_edge: int = 16_384
    max_response_bytes: int = 40 * 1024 * 1024
    max_user_queue: int = 5
    max_global_queue: int = 500

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    @classmethod
    def from_env(cls) -> "GenerationSettings":
        base = normalize_provider_url(os.environ.get("NB_WEB_API_BASE_URL", ""))
        return cls(base_url=base, api_key=os.environ.get("NB_WEB_API_KEY", "").strip(), enforce_public_dns=True,
                   model=os.environ.get("NB_WEB_API_MODEL", "gemini-nano-banana-3").strip(),
                   vision_model=os.environ.get("NB_WEB_VISION_MODEL", "").strip())
