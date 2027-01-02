"""One remote request per job. Provider URLs and credentials are server-only."""

import base64
import binascii
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

import httpx
from app.api.chat_payload import build_chat_payload
from app.api.response_parser import extract_images_from_response, extract_text_from_response, parse_bboxes_from_text
from app.core.usage_log import extract_response_usage

from webapp.backend.generation_settings import GenerationSettings
from webapp.backend.generation_errors import safe_identifier


class ProviderError(Exception):
    def __init__(self, code: str, usage: dict | None = None):
        super().__init__(code)
        self.code, self.usage = code, usage


def _public_addresses(host: str) -> list[str]:
    try:
        addresses = list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(
            host, 443, type=socket.SOCK_STREAM)))
        if not addresses:
            raise ValueError()
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "ipv4_mapped", None):
                raise ValueError()
            if isinstance(ip, ipaddress.IPv6Address) and (
                ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")
                or ip in ipaddress.ip_network("64:ff9b:1::/48") or "%" in address
            ):
                raise ValueError()
        return addresses
    except (OSError, ValueError) as exc:
        raise ProviderError("download_failed") from exc


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str):
        super().__init__(host, 443, timeout=15, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def download_public_image(url: str, limit: int) -> bytes:
    """Resolve and pin a public IP on every HTTPS hop. Never forward credentials."""
    try:
        for _ in range(4):
            if any(ord(char) < 32 for char in url):
                raise ValueError()
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                    or parsed.port not in (None, 443) or parsed.fragment):
                raise ValueError()
            host = parsed.hostname.encode("idna").decode("ascii")
            addresses = _public_addresses(host)
            conn = PinnedHTTPSConnection(host, addresses[0])
            try:
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
                conn.request("GET", path, headers={"Accept": "image/*", "Accept-Encoding": "identity"})
                response = conn.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        raise ValueError()
                    url = urljoin(url, location)
                    continue
                if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError()
                length = response.getheader("Content-Length")
                if length and (int(length) < 0 or int(length) > limit):
                    raise ValueError()
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError()
                return data
            finally:
                conn.close()
        raise ValueError()
    except ProviderError:
        raise
    except (OSError, ValueError, UnicodeError, http.client.HTTPException) as exc:
        raise ProviderError("download_failed") from exc


def safe_usage(payload: dict, headers, secret: str = "") -> dict:
    extracted = extract_response_usage(payload, headers, 200)
    result = {}
    for key in ("quota_consumed", "actual_cost", "actual_cost_cny"):
        value = extracted.get(key)
        if value is not None and (not secret or secret not in str(value)) and re.fullmatch(r"\d{1,18}(?:\.\d{1,12})?", str(value)):
            result[key] = str(value)
    for key in ("quota_unit", "quota_currency", "actual_cost_currency", "request_id"):
        value = extracted.get(key)
        if key == "request_id" and not safe_identifier(value, secret):
            continue
        if value and (not secret or secret not in str(value)) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", str(value)):
            result[key] = str(value)
    return result


class ImageProvider:
    def __init__(self, settings: GenerationSettings):
        self.settings = settings

    def _request(self, messages: list[dict], model: str, extra: dict | None = None) -> tuple[dict, dict]:
        self.upstream_status = self.upstream_id = None
        started = time.monotonic()
        try:
            return self._send(messages, model, extra)
        finally:
            self.upstream_ms = round((time.monotonic() - started) * 1000)

    def _send(self, messages: list[dict], model: str, extra: dict | None) -> tuple[dict, dict]:
        if not self.settings.configured:
            raise ProviderError("provider_unconfigured")
        payload = build_chat_payload(model, messages, extra)
        url = self.settings.base_url + "/chat/completions"
        timeout = httpx.Timeout(min(180.0, float(self.settings.timeout_seconds)), connect=20.0)
        try:
            from webapp.backend.outbound import PublicHTTPTransport
            transport = {"transport": PublicHTTPTransport()} if self.settings.enforce_public_dns else {}
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False, **transport) as client:
                with client.stream("POST", url, json=payload, headers={
                    "Authorization": "Bearer " + self.settings.api_key, "Accept-Encoding": "identity"
                }) as response:
                    self.upstream_status = response.status_code
                    for header in ("x-request-id", "request-id", "openai-request-id"):
                        self.upstream_id = safe_identifier(response.headers.get(header), self.settings.api_key)
                        if self.upstream_id:
                            break
                    if response.status_code < 200 or response.status_code >= 300:
                        code = {401: "api_unauthorized", 403: "api_forbidden", 404: "api_not_found",
                                429: "api_rate_limited"}.get(response.status_code, "api_error")
                        raise ProviderError(code)
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ProviderError("invalid_response")
                    length = response.headers.get("content-length")
                    if length and int(length) > self.settings.max_response_bytes:
                        raise ProviderError("invalid_response")
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        data.extend(chunk)
                        if len(data) > self.settings.max_response_bytes:
                            raise ProviderError("invalid_response")
                    headers = dict(response.headers)
        except httpx.TimeoutException as exc:
            raise ProviderError("api_timeout") from exc
        except httpx.ConnectError as exc:
            raise ProviderError("api_connection_error") from exc
        except (httpx.RequestError, ValueError) as exc:
            raise ProviderError("api_error") from exc
        try:
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError()
            usage = safe_usage(result, headers, self.settings.api_key)
            self.upstream_id = self.upstream_id or usage.get("request_id")
        except (ValueError, TypeError, RecursionError) as exc:
            raise ProviderError("invalid_response") from exc
        return result, usage

    def analyze(self, messages: list[dict], width: int, height: int) -> tuple[list[dict], dict]:
        if not self.settings.vision_model:
            raise ProviderError("vision_unconfigured")
        result, usage = self._request(messages, self.settings.vision_model, {"temperature": 0.1})
        try:
            items = parse_bboxes_from_text(extract_text_from_response(result), width, height)
            regions = [{"name": item.name[:80], "description": item.description[:1000],
                        "xmin": item.xmin, "ymin": item.ymin, "xmax": item.xmax, "ymax": item.ymax}
                       for item in items[:20] if 0 <= item.xmin < item.xmax <= 1 and 0 <= item.ymin < item.ymax <= 1]
        except (ValueError, TypeError, RecursionError) as exc:
            raise ProviderError("invalid_response", usage) from exc
        if not regions:
            raise ProviderError("invalid_response", usage)
        return regions, usage

    def generate(self, messages: list[dict], extra: dict | None = None) -> tuple[list[bytes], dict]:
        result, usage = self._request(messages, self.settings.model, extra)
        images = extract_images_from_response(result)
        if not images or len(images) > 4:
            raise ProviderError("invalid_response", usage)
        output, remaining = [], self.settings.max_response_bytes
        for image in images:
            try:
                if image.kind in ("data_url", "b64"):
                    encoded = image.value
                    if image.kind == "data_url":
                        prefix, encoded = encoded.split(",", 1)
                        if not re.fullmatch(r"data:image/(png|jpeg|webp);base64", prefix, re.IGNORECASE):
                            raise ValueError()
                    raw = base64.b64decode(re.sub(r"\s+", "", encoded), validate=True)
                elif image.kind == "url":
                    raw = download_public_image(image.value, remaining)
                else:
                    raise ValueError()
                remaining -= len(raw)
                if not raw or remaining < 0:
                    raise ValueError()
                output.append(raw)
            except ProviderError as exc:
                raise ProviderError(exc.code, usage) from exc
            except (ValueError, binascii.Error) as exc:
                raise ProviderError("invalid_response", usage) from exc
        return output, usage
