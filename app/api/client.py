# -*- coding: utf-8 -*-
"""OpenAI 兼容多模态 API 客户端：支持连通性测试、模型拉取、生图/修图与画面分析。"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional, Tuple

import httpx
from PySide6.QtGui import QImage

from app.api.image_codec import bytes_to_qimage, extract_region_dominant_colors
from app.api.prompt_builder import build_analyze_messages, build_generation_messages
from app.api.response_parser import (
    ExtractedImage,
    decode_data_url_or_b64,
    extract_images_from_response,
    extract_text_from_response,
    parse_bboxes_from_text,
)
from app.core.usage_log import extract_response_usage
from app.core.config_manager import normalize_base_url
from app.core.models import AppConfig, BBoxItem, GenerateParams, MaskSendStrategy, SpatialAnnotation

# 明显属于绘图/视频/音频/向量等非视觉文本对话的关键词
_NON_VISION_CHAT_KEYWORDS = (
    "banana",
    "image",
    "imagen",
    "dall",
    "flux",
    "midjourney",
    "mj_",
    "seedream",
    "seedance",
    "tts",
    "speech",
    "scribe",
    "eleven",
    "embedding",
    "wan",
    "kling",
    "i2v",
    "t2v",
    "video",
)

# 适合执行工具2“画面物体分析与 JSON BBox 定位”的推荐视觉模型优先级列表
_PREFERRED_VISION_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.5-flash",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-3-pro-preview",
    "gemini-3.1-pro-preview",
    "gpt-4.1-mini",
    "gpt-4o",
    "gpt-4o-mini",
    "qwen3.5-plus",
)


def is_image_generation_model(model_name: str) -> bool:
    """判断模型名称是否属于纯生图/视频/音频专用模型，而非通用视觉理解对话模型。"""
    lower = (model_name or "").strip().lower()
    return any(kw in lower for kw in _NON_VISION_CHAT_KEYWORDS)


def pick_recommended_vision_model(models: List[str]) -> str:
    """从模型列表中自动筛选最适合做画面分析与 JSON 定位的多模态视觉理解模型。"""
    if not models:
        return ""
    lower_map = {m.lower(): m for m in models if isinstance(m, str) and m.strip()}

    for preferred in _PREFERRED_VISION_MODELS:
        if preferred in lower_map:
            return lower_map[preferred]
    for preferred in _PREFERRED_VISION_MODELS:
        for low, orig in lower_map.items():
            if low.startswith(preferred) and not is_image_generation_model(low):
                return orig
    for m in models:
        low = m.lower()
        if is_image_generation_model(low):
            continue
        if any(tag in low for tag in ("gemini", "gpt-4o", "gpt-4.1", "qwen")):
            return m
    return ""


def sanitize_response_preview(raw_text: str, limit: int = 500) -> str:
    """压缩超长 Base64 字符串，保留可读的诊断预览片段。"""
    compacted = re.sub(
        r"data:image/[a-zA-Z0-9+.\-]+;base64,[A-Za-z0-9+/=\r\n]+",
        "[Base64 图片数据已省略]",
        raw_text or "",
    )
    compacted = compacted.strip()
    if len(compacted) > limit:
        return compacted[:limit] + "..."
    return compacted


class ApiClientError(RuntimeError):
    """API 请求或响应解析过程中出现的可读错误。"""


class NanoBananaClient:
    """封装与 OpenAI 兼容中转站的 HTTP 通信逻辑。"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def _headers(self) -> dict:
        """构造统一请求头。"""
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _base_url(self) -> str:
        return normalize_base_url(self.config.base_url)

    def _ensure_not_cancelled(self, cancel_event: Optional[threading.Event]) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise ApiClientError("任务已被用户取消")

    def test_connection(self) -> Tuple[bool, str, List[str]]:
        """
        调用 `GET /v1/models` 测试 API 连通性与 Key 有效性。
        返回 `(是否成功, 提示信息, 模型ID列表)`。
        """
        if not self.config.api_key.strip():
            return False, "请先填写 API Key", []

        url = f"{self._base_url()}/models"
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.get(url, headers=self._headers())
        except httpx.TimeoutException:
            return False, f"连接超时（20s）：{url}", []
        except httpx.RequestError as exc:
            return False, f"网络请求失败：{exc}", []

        if resp.status_code == 401:
            return False, "鉴权失败 (401)：API Key 无效或已过期", []
        if resp.status_code == 403:
            return False, "访问被拒绝 (403)：该 Key 无权访问当前接口", []
        if resp.status_code >= 400:
            detail = resp.text[:200].strip()
            return False, f"接口返回异常 ({resp.status_code})：{detail}", []

        models: List[str] = []
        try:
            data = resp.json()
            raw_list = data.get("data") if isinstance(data, dict) else None
            if isinstance(raw_list, list):
                for item in raw_list:
                    if isinstance(item, dict) and item.get("id"):
                        models.append(str(item["id"]))
        except Exception:
            pass

        if models:
            return True, f"连接成功！共获取到 {len(models)} 个可用模型。", models
        return True, "连接成功！（服务端未返回标准模型列表，您可手动输入模型名称）", []

    def get_token_usage(self, timeout_seconds: float = 20.0) -> dict:
        """查询当前业务 API Key 的额度；该接口仅使用 Bearer Key，不发送用户令牌头。"""
        api_key = self.config.api_key.strip()
        if not api_key:
            raise ApiClientError("请先填写 API Key")

        base = self._base_url()
        service_root = base[:-3] if base.endswith("/v1") else base
        url = f"{service_root}/api/usage/token/"
        headers = {"Authorization": f"Bearer {api_key}"}
        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise ApiClientError(f"查询额度超时（{timeout_seconds:g}s）：{url}") from exc
        except httpx.RequestError as exc:
            raise ApiClientError(f"查询额度网络请求失败：{exc}") from exc

        try:
            payload = resp.json()
        except Exception:
            payload = {}

        if resp.status_code == 401:
            detail = "API Key 无效或已过期"
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict) and error.get("message"):
                    detail = str(error["message"])
            raise ApiClientError(f"额度查询鉴权失败 (401)：{detail}")
        if resp.status_code >= 400:
            detail = ""
            if isinstance(payload, dict):
                error = payload.get("error")
                if isinstance(error, dict):
                    detail = str(error.get("message", ""))
                detail = detail or str(payload.get("message", ""))
            raise ApiClientError(f"额度查询失败 ({resp.status_code})：{detail or resp.text[:200]}")

        if not isinstance(payload, dict) or not payload.get("success"):
            message = payload.get("message", "服务端未返回成功状态") if isinstance(payload, dict) else "响应格式异常"
            raise ApiClientError(f"额度查询失败：{message}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ApiClientError("额度查询响应缺少 data 对象")
        return data

    def get_quota_conversion_info(self, timeout_seconds: float = 8.0) -> dict:
        """读取服务端公开的额度单位与币种参数；不在客户端假定汇率。"""
        base = self._base_url()
        service_root = base[:-3] if base.endswith("/v1") else base
        url = f"{service_root}/api/status"
        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url)
        except httpx.TimeoutException as exc:
            raise ApiClientError("读取额度换算参数超时") from exc
        except httpx.RequestError as exc:
            raise ApiClientError(f"读取额度换算参数失败：{exc}") from exc

        if resp.status_code >= 400:
            raise ApiClientError(f"读取额度换算参数失败（HTTP {resp.status_code}）")
        try:
            payload = resp.json()
        except Exception as exc:
            raise ApiClientError("额度换算参数响应不是有效 JSON") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ApiClientError("额度换算参数响应缺少 data 对象")
        return data

    def _post_chat_completions(
        self,
        messages: List[dict],
        extra_params: Optional[dict] = None,
        cancel_event: Optional[threading.Event] = None,
        model_override: Optional[str] = None,
        response_usage_callback: Optional[Callable[[dict], None]] = None,
    ) -> dict:
        """发送 `POST /v1/chat/completions` 请求并返回 JSON 字典。"""
        self._ensure_not_cancelled(cancel_event)
        if not self.config.api_key.strip():
            raise ApiClientError("尚未配置 API Key，请先在右上角【设置】中填写。")

        url = f"{self._base_url()}/chat/completions"
        chosen_model = (model_override or self.config.model).strip() or "gemini-nano-banana-3"
        payload = {
            "model": chosen_model,
            "messages": messages,
            "stream": False,
        }
        if extra_params:
            payload.update(extra_params)

        timeout = httpx.Timeout(float(max(15, self.config.timeout_seconds)), connect=20.0)
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                resp = client.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as exc:
            self._notify_response_usage(response_usage_callback, {}, {}, None)
            raise ApiClientError(
                f"请求超时（超过 {self.config.timeout_seconds} 秒），可在【设置】中调大超时时间。"
            ) from exc
        except httpx.RequestError as exc:
            self._notify_response_usage(response_usage_callback, {}, {}, None)
            raise ApiClientError(f"网络连接异常：{exc}") from exc

        if resp.status_code >= 400:
            self._notify_response_usage(
                response_usage_callback,
                self._safe_response_json(resp),
                resp.headers,
                resp.status_code,
            )
            self._ensure_not_cancelled(cancel_event)
            err_msg = self._extract_error_message(resp)
            raise ApiClientError(f"API 调用失败 ({resp.status_code})：{err_msg}")

        try:
            response_payload = resp.json()
        except Exception as exc:
            self._notify_response_usage(response_usage_callback, {}, resp.headers, resp.status_code)
            self._ensure_not_cancelled(cancel_event)
            raise ApiClientError(f"API 返回的不是合法 JSON：{resp.text[:200]}") from exc
        self._notify_response_usage(
            response_usage_callback,
            response_payload,
            resp.headers,
            resp.status_code,
        )
        self._ensure_not_cancelled(cancel_event)
        return response_payload

    @staticmethod
    def _safe_response_json(resp: httpx.Response) -> dict:
        try:
            payload = resp.json()
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _notify_response_usage(
        callback: Optional[Callable[[dict], None]],
        payload: object,
        headers: object,
        status_code: int | None,
    ) -> None:
        if callback is None:
            return
        try:
            safe_headers = headers if hasattr(headers, "items") else {}
            callback(extract_response_usage(payload, safe_headers, status_code))
        except Exception:
            # 日志元数据解析失败不能改变图片生成请求的结果。
            pass

    @staticmethod
    def _extract_error_message(resp: httpx.Response) -> str:
        """提取友好的接口报错信息。"""
        try:
            data = resp.json()
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict) and err.get("message"):
                    return str(err["message"])
                if data.get("message"):
                    return str(data["message"])
        except Exception:
            pass
        return resp.text[:250].strip() or "未知错误"

    def _resolve_extracted_images(
        self,
        extracted: List[ExtractedImage],
        cancel_event: Optional[threading.Event] = None,
    ) -> List[QImage]:
        """将提取到的图片链接或 Base64 数据统一解码为 QImage 列表。"""
        images: List[QImage] = []
        timeout = httpx.Timeout(60.0, connect=15.0)

        with httpx.Client(timeout=timeout, follow_redirects=True) as dl_client:
            for item in extracted:
                self._ensure_not_cancelled(cancel_event)
                try:
                    if item.kind in ("data_url", "b64"):
                        raw = decode_data_url_or_b64(item.value)
                    elif item.kind == "url":
                        resp = dl_client.get(item.value)
                        if resp.status_code >= 400:
                            raise ApiClientError(f"下载生成图片失败 ({resp.status_code})：{item.value}")
                        raw = resp.content
                    else:
                        continue
                    qimg = bytes_to_qimage(raw)
                    images.append(qimg)
                except ApiClientError:
                    raise
                except Exception as exc:
                    raise ApiClientError(f"解码生成图片失败：{exc}") from exc
        return images

    def resolve_vision_model(self) -> str:
        """
        确定用于【工具 2：智能分析与点选部位】的视觉识别模型。
        若未显式设置且当前生图主模型是绘图专用模型（如 gemini-nano-banana-3），
        会先从本地缓存或免费的 GET /v1/models 中自动优选一个视觉理解模型，避免误用生图模型扣费。
        """
        explicit = self.config.vision_model.strip()
        if explicit:
            return explicit

        main_model = self.config.model.strip() or "gemini-nano-banana-3"
        if not is_image_generation_model(main_model):
            return main_model

        # 先从本地缓存模型列表中查找视觉模型
        picked = pick_recommended_vision_model(self.config.cached_models)
        if picked:
            self.config.vision_model = picked
            return picked

        # 若缓存中尚未拉取模型列表，免费查询一次 GET /v1/models（不扣费）
        ok, _, models = self.test_connection()
        if ok and models:
            for m in models:
                if m not in self.config.cached_models:
                    self.config.cached_models.append(m)
            picked = pick_recommended_vision_model(models)
            if picked:
                self.config.vision_model = picked
                return picked

        raise ApiClientError(
            f"当前主模型（{main_model}）属于图像生成专用模型，无法稳定输出部位坐标 JSON。\n\n"
            "请点击右上角【设置】，在【画面分析模型】中选择或填入一个多模态视觉理解模型"
            "（例如：gemini-3-flash-preview、gemini-3.5-flash 或 gpt-4o）。"
        )

    def analyze_image_regions(
        self,
        base_image: QImage,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[BBoxItem]:
        """调用视觉模型分析当前画面中的主要物体与部位，并返回归一化热区列表。"""
        if base_image is None or base_image.isNull():
            raise ApiClientError("当前画布没有图片，无法进行画面分析。")

        vision_model = self.resolve_vision_model()
        messages = build_analyze_messages(base_image)
        payload = self._post_chat_completions(
            messages,
            extra_params={"temperature": 0.1},
            cancel_event=cancel_event,
            model_override=vision_model,
        )
        raw_text = extract_text_from_response(payload)
        extracted_imgs = extract_images_from_response(payload)

        if not raw_text and extracted_imgs:
            raise ApiClientError(
                f"智能分析失败：所选分析模型（{vision_model}）直接生成并返回了图片，而非部位 JSON 坐标。\n\n"
                "请在右上角【设置】中将【画面分析模型】切换为支持纯文本 JSON 输出的视觉理解模型"
                "（如 gemini-3-flash-preview 或 gpt-4o）。"
            )

        if not raw_text:
            raise ApiClientError(
                f"模型（{vision_model}）未返回有效的画面分析文本结果。\n"
                f"原始响应片段：{sanitize_response_preview(str(payload), 400)}"
            )

        try:
            items = parse_bboxes_from_text(
                raw_text,
                image_width=base_image.width(),
                image_height=base_image.height(),
            )
        except Exception as exc:
            if extracted_imgs or is_image_generation_model(vision_model):
                raise ApiClientError(
                    f"智能分析失败：模型（{vision_model}）返回了图片或非坐标内容（{exc}）。\n\n"
                    "说明：绘图模型通常会把分析请求误认为画图任务并扣费出图。\n"
                    "请在【设置】中将【画面分析模型】设为视觉对话模型（如 gemini-3-flash-preview）。\n\n"
                    f"模型实际返回预览：\n{sanitize_response_preview(raw_text, 450)}"
                ) from exc
            raise ApiClientError(
                f"解析画面部位坐标失败（使用模型：{vision_model}）：{exc}\n\n"
                f"模型返回原文：\n{sanitize_response_preview(raw_text, 600)}"
            ) from exc

        if not items:
            raise ApiClientError(
                f"模型（{vision_model}）未能识别出画面中的可点选部位，请尝试更换图片或使用画笔涂抹。\n\n"
                f"模型返回原文：\n{sanitize_response_preview(raw_text, 400)}"
            )
        for item in items:
            if not item.dominant_colors:
                item.dominant_colors = extract_region_dominant_colors(base_image, item, count=2)
        return items

    def generate_or_edit(
        self,
        params: GenerateParams,
        base_image: Optional[QImage],
        brush_mask: Optional[QImage],
        bboxes: List[BBoxItem],
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        annotations: Optional[List[SpatialAnnotation]] = None,
        usage_callback: Optional[Callable[[dict], None]] = None,
    ) -> List[QImage]:
        """
        执行文生图、局部重绘、图生图、抠图或画质增强。
        当用户要求的生成数量 `count > 1` 且单次调用返回数量不足时，自动并发补齐剩余张数。
        """
        strategy = MaskSendStrategy(self.config.mask_strategy)
        messages = build_generation_messages(
            params=params,
            base_image=base_image,
            brush_mask=brush_mask,
            bboxes=bboxes,
            mask_strategy=strategy,
            annotations=annotations,
        )

        extra_params: Optional[dict] = None
        if self.config.send_extra_params:
            ratio_val = params.aspect_ratio
            if ratio_val == "原图比例":
                ratio_val = "auto"
            extra_params = {
                "aspect_ratio": ratio_val,
                "image_size": params.resolution,
            }

        target_count = max(1, min(4, int(params.count)))

        def _run_once() -> List[QImage]:
            self._ensure_not_cancelled(cancel_event)
            payload = self._post_chat_completions(
                messages=messages,
                extra_params=extra_params,
                cancel_event=cancel_event,
                response_usage_callback=usage_callback,
            )
            extracted = extract_images_from_response(payload)
            if not extracted:
                text_hint = extract_text_from_response(payload)
                preview = text_hint[:240] if text_hint else str(payload)[:240]
                raise ApiClientError(f"接口未返回任何图片数据，模型返回文本：{preview}")
            return self._resolve_extracted_images(extracted, cancel_event=cancel_event)

        if progress_cb:
            progress_cb(f"正在请求模型 {self.config.model} 生成图像 (1/{target_count})...")

        collected: List[QImage] = _run_once()
        if len(collected) >= target_count:
            return collected[:target_count]

        # 若单次响应图片数少于目标张数，自动并发补齐
        remaining = target_count - len(collected)
        if progress_cb:
            progress_cb(f"已获得 {len(collected)} 张，正在并发生成剩余 {remaining} 张...")

        with ThreadPoolExecutor(max_workers=min(3, remaining)) as pool:
            futures = [pool.submit(_run_once) for _ in range(remaining)]
            for fut in as_completed(futures):
                self._ensure_not_cancelled(cancel_event)
                batch_imgs = fut.result()
                for img in batch_imgs:
                    collected.append(img)
                    if len(collected) >= target_count:
                        break
                if len(collected) >= target_count:
                    break

        return collected[:target_count]
