"""Read-only provider checks. No generation requests or balance-based usage attribution."""

import threading
import time

import httpx

from app.core.quota import USD_TO_CNY_RATE, estimate_cny, estimate_usd, parse_finite_decimal
from webapp.backend.errors import ServiceError
from webapp.backend.outbound import PublicHTTPTransport


def quota_result(usage: dict, status: dict | None) -> dict:
    if usage.get("unlimited_quota") is True:
        return {"status": "unlimited", "cny": None, "raw": None, "unit": None,
                "usd": None, "quota_per_usd": None, "usd_to_cny": str(USD_TO_CNY_RATE)}
    raw = usage.get("total_available")
    if raw is None:
        raw = usage.get("remain_quota")
    value = parse_finite_decimal(raw)
    per = parse_finite_decimal(status.get("quota_per_unit")) if isinstance(status, dict) else None
    if value is None or value < 0:
        return {"status": "unknown", "cny": None, "raw": None, "unit": None,
                "usd": None, "quota_per_usd": None, "usd_to_cny": str(USD_TO_CNY_RATE)}
    usd = estimate_usd(value, status)
    cny = estimate_cny(value, status)
    return {"status": "ok" if cny is not None else "unknown", "cny": format(cny, "f") if cny is not None else None,
            "raw": format(value, "f"), "unit": "服务商点数" if per is not None and per > 0 else "未知",
            "usd": format(usd, "f") if usd is not None else None,
            "quota_per_usd": format(per, "f") if per is not None and per > 0 else None,
            "usd_to_cny": str(USD_TO_CNY_RATE)}


class QuotaService:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.cached = None
        self.cached_config = None
        self.expires = 0.0
        self.last_query = 0.0
        self.user_services = {}

    def for_user(self, user_id):
        with self.lock:
            if user_id not in self.user_services:
                parent = self
                class UserConfig:
                    def current(self):
                        return parent.config.for_user(user_id)
                self.user_services[user_id] = QuotaService(UserConfig())
            return self.user_services[user_id]

    @staticmethod
    def get_json(url: str, key: str | None = None) -> dict:
        from webapp.backend.provider import ProviderError
        headers = {"Accept-Encoding": "identity"}
        if key:
            headers["Authorization"] = "Bearer " + key
        try:
            with httpx.Client(timeout=8.0, follow_redirects=False, trust_env=False,
                              transport=PublicHTTPTransport()) as client:
                with client.stream("GET", url, headers=headers) as response:
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                        raise ValueError()
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > 1024 * 1024:
                            raise ValueError()
            import json
            result = json.loads(data)
            if not isinstance(result, dict) or result.get("success") is False:
                raise ValueError()
            return result
        except (httpx.HTTPError, httpx.InvalidURL, ProviderError, ValueError, TypeError, UnicodeError, RecursionError):
            raise ServiceError(503, "quota_unavailable", "服务商查询失败，请稍后重试") from None

    def query(self, force: bool = False) -> dict:
        config = self.config.current()
        if not config.configured:
            return {"status": "unconfigured", "cny": None}
        with self.lock:
            now = time.monotonic()
            if config == self.cached_config and now < self.expires and (not force or now - self.last_query < 10):
                return dict(self.cached)
            root = config.base_url.removesuffix("/v1")
            try:
                response = self.get_json(root + "/api/usage/token/", config.api_key)
                usage = response.get("data")
                if response.get("success") is not True or not isinstance(usage, dict):
                    raise ValueError()
                try:
                    status = self.get_json(root + "/api/status").get("data")
                except ServiceError:
                    status = None
                result = quota_result(usage, status)
            except (ServiceError, ValueError):
                result = {"status": "unavailable", "cny": None}
            self.cached, self.cached_config = result, config
            self.last_query = time.monotonic()
            self.expires = self.last_query + (30 if result["status"] in ("ok", "unlimited") else 10)
            return dict(result)

    def connection_check(self) -> dict:
        config = self.config.current()
        if not config.configured:
            raise ServiceError(400, "provider_unconfigured", "请先保存完整服务配置")
        result = self.get_json(config.base_url + "/models", config.api_key)
        models = result.get("data")
        if not isinstance(models, list):
            return {"reachable": True, "model_listed": None}
        ids = {item.get("id") for item in models if isinstance(item, dict) and isinstance(item.get("id"), str)}
        return {"reachable": True, "model_listed": config.model in ids}
