"""Optional private R2 copies for browser delivery. Local assets remain authoritative."""

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from time import monotonic
from uuid import UUID

from webapp.backend.assets import AssetStore, IMAGE_EXTENSIONS, thumbnail_type
from webapp.backend.errors import ServiceError

logger = logging.getLogger(__name__)
LINK_SECONDS = 120
# A reused link plus browser freshness must stay within the signed URL lifetime.
REUSE_SECONDS = LINK_SECONDS // 3
IMAGE_CACHE = f"private, max-age={REUSE_SECONDS}, must-revalidate"
DEFAULT_NAMESPACE = "banana3"


@dataclass(frozen=True)
class R2Settings:
    endpoint: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    namespace: str = DEFAULT_NAMESPACE

    @classmethod
    def from_env(cls):
        settings = cls(*(
            os.environ.get(name, "").strip() for name in (
                "NB_WEB_R2_ENDPOINT", "NB_WEB_R2_BUCKET",
                "NB_WEB_R2_ACCESS_KEY_ID", "NB_WEB_R2_SECRET_ACCESS_KEY",
            )
        ), namespace=os.environ.get("NB_WEB_R2_NAMESPACE", DEFAULT_NAMESPACE).strip())
        if not any((settings.endpoint, settings.bucket, settings.access_key, settings.secret_key)):
            return None
        endpoint = r"https://[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com"
        if (not re.fullmatch(endpoint, settings.endpoint)
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", settings.bucket)
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", settings.namespace)
                or settings.namespace == "banana3-backups"
                or not settings.access_key or not settings.secret_key):
            raise ValueError("Invalid or incomplete R2 settings")
        return settings

    @property
    def target(self) -> str:
        # Existing production copy rows use the bucket URL alone.
        bucket_url = f"{self.endpoint}/{self.bucket}"
        return bucket_url if self.namespace == DEFAULT_NAMESPACE else f"{bucket_url}/{self.namespace}"


class R2Store:
    def __init__(self, settings: R2Settings, client):
        self.settings = settings
        self.client = client

        @lru_cache(maxsize=512)
        def preview_link(key: str, session: str, window: int) -> str:
            # Session and time window partition the cache, never the URL or object key.
            return client.generate_presigned_url("get_object", Params={"Bucket": settings.bucket, "Key": key},
                                                 ExpiresIn=LINK_SECONDS)

        self.preview_link = preview_link

    @classmethod
    def from_settings(cls, settings: R2Settings):
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3", endpoint_url=settings.endpoint, region_name="auto",
            aws_access_key_id=settings.access_key, aws_secret_access_key=settings.secret_key,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1},
                          request_checksum_calculation="when_required"),
        )
        return cls(settings, client)

    def object_key(self, owner: str, asset: str, thumbnail: bool, media_type: str | None = None) -> str:
        default_type = "image/jpeg" if thumbnail else "image/png"
        variant = ("thumbnail" if thumbnail else "image") + IMAGE_EXTENSIONS[media_type or default_type]
        return f"{self.settings.namespace}/assets/{UUID(owner)}/{UUID(asset)}/{variant}"

    def upload(self, owner: str, asset: str, path: Path, thumbnail: bytes, media_type: str, kind: str) -> None:
        with path.open("rb") as original:
            self.client.put_object(Bucket=self.settings.bucket, Key=self.object_key(owner, asset, False, media_type),
                                   Body=original, ContentType=media_type, CacheControl=IMAGE_CACHE)
        preview_type = thumbnail_type(kind, media_type)
        self.client.put_object(Bucket=self.settings.bucket, Key=self.object_key(owner, asset, True, preview_type),
                               Body=thumbnail, ContentType=preview_type, CacheControl=IMAGE_CACHE)

    def delivery_url(self, assets: AssetStore, owner: str, asset: str, *,
                     session: str, thumbnail: bool = False, download: bool = False) -> str | None:
        with assets.db.connection() as conn:
            ready = conn.execute("""SELECT a.media_type, a.kind FROM r2_asset_copies r JOIN assets a ON a.id=r.asset_id
                WHERE a.id=? AND a.owner_id=? AND r.target=? AND r.ready=1""",
                (asset, owner, self.settings.target)).fetchone()
        if not ready:
            return None
        media_type = ready["media_type"]
        object_type = thumbnail_type(ready["kind"], media_type) if thumbnail else media_type
        args = {"Bucket": self.settings.bucket, "Key": self.object_key(owner, asset, thumbnail, object_type)}
        if download:
            args["ResponseContentDisposition"] = f'attachment; filename="{UUID(asset)}{IMAGE_EXTENSIONS[media_type]}"'
        try:
            if download:
                url = self.client.generate_presigned_url("get_object", Params=args, ExpiresIn=LINK_SECONDS)
            else:
                url = self.preview_link(args["Key"], session, int(monotonic() // REUSE_SECONDS))
        except Exception:
            logger.warning("R2 link generation failed. Serving the local copy.")
            return None
        return url if url.startswith(self.settings.endpoint + "/") else None


class R2CopyWorker:
    def __init__(self, assets: AssetStore, store: R2Store):
        self.assets = assets
        self.store = store
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="r2-asset-copy", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=5)

    def copy_next(self) -> bool:
        target = self.store.settings.target
        now = int(time.time())
        with self.assets.db.connection() as conn:
            row = conn.execute("""SELECT a.owner_id, r.asset_id, r.attempts, a.media_type, a.kind
                FROM r2_asset_copies r JOIN assets a ON a.id=r.asset_id
                WHERE r.target=? AND r.ready=0 AND r.retry_at <= ?
                ORDER BY r.retry_at, a.created_at, r.asset_id LIMIT 1""", (target, now)).fetchone()
        if not row:
            return False
        owner, asset, attempts, media_type, kind = row
        try:
            path = self.assets.path(owner, asset, media_type)
            preview = self.assets.thumbnail(owner, asset)
            self.store.upload(owner, asset, path, preview, media_type, kind)
        except Exception:
            retry_at = int(time.time()) + min(60 * 2 ** min(attempts, 6), 3600)
            with self.assets.db.transaction() as conn:
                conn.execute("""UPDATE r2_asset_copies SET attempts=attempts+1, retry_at=?
                    WHERE asset_id=? AND target=? AND ready=0""", (retry_at, asset, target))
            if attempts == 0:
                logger.warning("R2 asset copy failed. The local copy remains available.")
        else:
            with self.assets.db.transaction() as conn:
                conn.execute("UPDATE r2_asset_copies SET ready=1 WHERE asset_id=? AND target=?", (asset, target))
        return True

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                if self.copy_next():
                    continue
            except (OSError, ServiceError):
                logger.warning("R2 copy worker could not read local storage.")
            except Exception:
                logger.warning("R2 copy worker will retry after a local error.")
            self.stop_event.wait(2)
