# -*- coding: utf-8 -*-
"""配置文件读写与 API URL 标准化管理。"""

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import List

from app.core.models import AppConfig, MaskSendStrategy


def normalize_base_url(raw_url: str) -> str:
    """
    标准化 OpenAI 兼容接口的 Base URL，确保末尾统一带有 `/v1` 且无多余斜杠。

    示例：
    - `https://yuangeluyou.com` -> `https://yuangeluyou.com/v1`
    - `https://yuangeluyou.com/` -> `https://yuangeluyou.com/v1`
    - `https://yuangeluyou.com/v1` -> `https://yuangeluyou.com/v1`
    - `https://yuangeluyou.com/v1/` -> `https://yuangeluyou.com/v1`
    """
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return "https://yuangeluyou.com/v1"
    if not cleaned.startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    if cleaned.endswith("/chat/completions"):
        cleaned = cleaned[: -len("/chat/completions")].rstrip("/")
    elif cleaned.endswith("/models"):
        cleaned = cleaned[: -len("/models")].rstrip("/")
    if not cleaned.endswith("/v1"):
        cleaned = f"{cleaned}/v1"
    return cleaned


class ConfigManager:
    """负责本地 `config.json` 的读取、校验与持久化保存。"""

    def __init__(self, config_path: Path | str = "config.json") -> None:
        self.config_path = Path(config_path)
        self._config = AppConfig()
        self.load()

    @property
    def config(self) -> AppConfig:
        """返回当前内存中的配置对象。"""
        return self._config

    def load(self) -> AppConfig:
        """从磁盘加载配置；若文件不存在或格式异常，则回退默认配置并自动初始化。"""
        if not self.config_path.exists():
            self._config = AppConfig()
            self.save(self._config)
            return self._config

        try:
            raw_text = self.config_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
            if not isinstance(data, dict):
                raise ValueError("配置文件根节点必须是 JSON 对象")

            base_url = normalize_base_url(str(data.get("base_url", "https://yuangeluyou.com/v1")))
            api_key = str(data.get("api_key", "")).strip()
            model = str(data.get("model", "gemini-nano-banana-3")).strip() or "gemini-nano-banana-3"
            vision_model = str(data.get("vision_model", "")).strip()

            cached_models_raw = data.get("cached_models", ["gemini-nano-banana-3"])
            cached_models: List[str] = []
            if isinstance(cached_models_raw, list):
                for item in cached_models_raw:
                    text = str(item).strip()
                    if text and text not in cached_models:
                        cached_models.append(text)
            if model not in cached_models:
                cached_models.insert(0, model)
            if vision_model and vision_model not in cached_models:
                cached_models.append(vision_model)

            timeout_val = int(data.get("timeout_seconds", 180))
            timeout_val = max(15, min(600, timeout_val))

            strategy = str(data.get("mask_strategy", MaskSendStrategy.DUAL_GUIDED.value))
            valid_strategies = {s.value for s in MaskSendStrategy}
            if strategy not in valid_strategies:
                strategy = MaskSendStrategy.DUAL_GUIDED.value

            send_extra_params = bool(data.get("send_extra_params", False))
            outputs_dir = str(data.get("outputs_dir", "outputs")).strip() or "outputs"
            try:
                quota_warning_threshold_cny = float(data.get("quota_warning_threshold_cny", 20.0))
                if not math.isfinite(quota_warning_threshold_cny) or quota_warning_threshold_cny < 0:
                    quota_warning_threshold_cny = 20.0
                quota_warning_threshold_cny = min(quota_warning_threshold_cny, 1_000_000.0)
            except (TypeError, ValueError):
                quota_warning_threshold_cny = 20.0

            self._config = AppConfig(
                base_url=base_url,
                api_key=api_key,
                model=model,
                vision_model=vision_model,
                cached_models=cached_models,
                timeout_seconds=timeout_val,
                mask_strategy=strategy,
                send_extra_params=send_extra_params,
                outputs_dir=outputs_dir,
                quota_warning_threshold_cny=quota_warning_threshold_cny,
            )
        except Exception:
            self._config = AppConfig()
        return self._config

    def save(self, config: AppConfig | None = None) -> AppConfig:
        """标准化并保存配置到磁盘。"""
        if config is not None:
            self._config = config
        threshold = self._config.quota_warning_threshold_cny
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = 20.0
        if not math.isfinite(threshold) or threshold < 0:
            threshold = 20.0
        self._config.quota_warning_threshold_cny = min(threshold, 1_000_000.0)
        self._config.base_url = normalize_base_url(self._config.base_url)
        self._config.api_key = self._config.api_key.strip()
        self._config.model = self._config.model.strip() or "gemini-nano-banana-3"
        self._config.vision_model = self._config.vision_model.strip()
        if self._config.model not in self._config.cached_models:
            self._config.cached_models.insert(0, self._config.model)
        if self._config.vision_model and self._config.vision_model not in self._config.cached_models:
            self._config.cached_models.append(self._config.vision_model)

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(asdict(self._config), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return self._config
