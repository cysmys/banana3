"""Web-only configuration. Never reads or writes the desktop config.json."""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCAL_ORIGINS = (
    "http://127.0.0.1:8000", "http://localhost:8000",
    "http://127.0.0.1:5173", "http://localhost:5173",
)


def validate_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username
            or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("NB_WEB_ALLOWED_ORIGINS 必须是无路径的 HTTP(S) origin")
    _ = parsed.port  # Reject invalid ports.
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


@dataclass(frozen=True)
class WebSettings:
    data_dir: Path
    cookie_secure: bool = True
    allowed_origins: tuple[str, ...] = LOCAL_ORIGINS
    session_seconds: int = 12 * 60 * 60

    @classmethod
    def from_env(cls) -> "WebSettings":
        raw = os.environ.get("NB_WEB_DATA_DIR", "").strip()
        path = Path(raw).expanduser() if raw else PROJECT_ROOT / "web_data"
        secure = os.environ.get("NB_WEB_COOKIE_SECURE", "1")
        if secure not in ("0", "1"):
            raise ValueError("NB_WEB_COOKIE_SECURE 必须为 0 或 1")
        raw_origins = os.environ.get("NB_WEB_ALLOWED_ORIGINS", "").strip()
        origins = tuple(validate_origin(item.strip()) for item in raw_origins.split(",")) if raw_origins else LOCAL_ORIGINS
        return cls(data_dir=path.resolve(), cookie_secure=secure == "1", allowed_origins=origins)
