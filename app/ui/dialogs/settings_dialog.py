# -*- coding: utf-8 -*-
"""设置窗口：支持基础 API 配置与密码保护的高级参数。"""

import hashlib
import hmac
from typing import List

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.api.client import NanoBananaClient, pick_recommended_vision_model
from app.core.config_manager import normalize_base_url
from app.core.models import AppConfig, MaskSendStrategy
from app.core.quota import USD_TO_CNY_RATE, estimate_cny, format_raw_quota
from app.ui.theme import PALETTE

_ADVANCED_PASSWORD_SHA256 = "cca8657c93c98bd08d36e30623b7a2d79200c2e31145386901233c0362d57782"


class _TestConnThread(QThread):
    """后台异步执行 `/v1/models` 连通性测试的线程。"""

    finished_signal = Signal(bool, str, list)

    def __init__(self, temp_config: AppConfig) -> None:
        super().__init__()
        self._temp_config = temp_config

    def run(self) -> None:
        try:
            client = NanoBananaClient(self._temp_config)
            ok, msg, models = client.test_connection()
        except Exception as exc:
            ok, msg, models = False, f"连接测试失败：{exc}", []
        self.finished_signal.emit(ok, msg, models)


class _UsageQueryThread(QThread):
    """后台查询业务 API Key 额度。"""

    finished_signal = Signal(bool, str, object, object)

    def __init__(self, temp_config: AppConfig) -> None:
        super().__init__()
        self._temp_config = temp_config

    def run(self) -> None:
        try:
            client = NanoBananaClient(self._temp_config)
            data = client.get_token_usage()
            try:
                conversion_info = client.get_quota_conversion_info()
                conversion_error = ""
            except Exception as exc:
                conversion_info = None
                conversion_error = str(exc)
            self.finished_signal.emit(True, conversion_error, data, conversion_info)
        except Exception as exc:
            self.finished_signal.emit(False, str(exc), {}, None)


class SettingsDialog(QDialog):
    """API 与局部重图策略设置窗口。"""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(520)
        self.setModal(True)

        self._initial_config = config
        self._cached_models = list(config.cached_models)
        self._test_thread: _TestConnThread | None = None
        self._usage_thread: _UsageQueryThread | None = None
        self._pending_dialog_result: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        self.title_label = QLabel("基础设置")
        self.title_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        root.addWidget(self.title_label)

        self.pages = QStackedWidget()
        self.basic_page = QWidget()
        self.advanced_page = QWidget()
        self.basic_layout = QVBoxLayout(self.basic_page)
        self.basic_layout.setContentsMargins(0, 0, 0, 0)
        self.advanced_layout = QVBoxLayout(self.advanced_page)
        self.advanced_layout.setContentsMargins(0, 0, 0, 0)
        self.basic_form = self._make_form()
        self.advanced_form = self._make_form()
        form = self.advanced_form

        # Base URL 输入与实时标准化预览
        url_box = QVBoxLayout()
        url_box.setSpacing(4)
        self.edit_base_url = QLineEdit(config.base_url)
        self.edit_base_url.setPlaceholderText("例如：https://yuangeluyou.com/v1")
        self.lbl_url_preview = QLabel()
        self.lbl_url_preview.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        self.edit_base_url.textChanged.connect(self._update_url_preview)
        url_box.addWidget(self.edit_base_url)
        url_box.addWidget(self.lbl_url_preview)
        form.addRow("Base URL：", url_box)

        form = self.basic_form
        # API Key 输入与显示切换
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.edit_api_key = QLineEdit(config.api_key)
        self.edit_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit_api_key.setPlaceholderText("输入 sk-xxx")
        self.btn_toggle_key = QPushButton("显示")
        self.btn_toggle_key.setFixedWidth(56)
        self.btn_toggle_key.setCheckable(True)
        self.btn_toggle_key.toggled.connect(self._on_toggle_key_visibility)
        key_row.addWidget(self.edit_api_key, 1)
        key_row.addWidget(self.btn_toggle_key)
        form.addRow("API Key：", key_row)

        usage_row = QHBoxLayout()
        self.btn_query_usage = QPushButton("查询额度")
        self.btn_query_usage.setFixedWidth(96)
        self.btn_query_usage.clicked.connect(self._on_query_usage)
        self.lbl_usage = QLabel("尚未查询")
        self.lbl_usage.setWordWrap(True)
        self.lbl_usage.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        usage_row.addWidget(self.btn_query_usage)
        usage_row.addWidget(self.lbl_usage, 1)
        form.addRow("Token 额度：", usage_row)

        self.spin_quota_warning_threshold = QDoubleSpinBox()
        self.spin_quota_warning_threshold.setRange(0, 1_000_000)
        self.spin_quota_warning_threshold.setDecimals(2)
        self.spin_quota_warning_threshold.setSuffix(" 元")
        self.spin_quota_warning_threshold.setValue(config.quota_warning_threshold_cny)
        self.spin_quota_warning_threshold.setToolTip("启动时额度低于此人民币估算值时提醒；设为 0 可关闭提醒。")
        form.addRow("低额度提醒阈值：", self.spin_quota_warning_threshold)

        form = self.advanced_form
        # 模型选择（可下拉 + 手动输入）
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self.combo_model = QComboBox()
        self.combo_model.setEditable(True)
        self.combo_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for m in self._cached_models:
            self.combo_model.addItem(m)
        if config.model and self.combo_model.findText(config.model) == -1:
            self.combo_model.insertItem(0, config.model)
        self.combo_model.setCurrentText(config.model or "gemini-nano-banana-3")

        self.btn_test = QPushButton("测试连接")
        self.btn_test.setFixedWidth(96)
        self.btn_test.clicked.connect(self._on_test_connection)
        model_row.addWidget(self.combo_model, 1)
        model_row.addWidget(self.btn_test)
        form.addRow("生图/修图模型：", model_row)

        form = self.advanced_form
        # 智能分析专用视觉模型（工具 2）
        vision_box = QVBoxLayout()
        vision_box.setSpacing(4)
        self.combo_vision_model = QComboBox()
        self.combo_vision_model.setEditable(True)
        self.combo_vision_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.combo_vision_model.lineEdit().setPlaceholderText("留空则自动从可用模型中优选视觉识别模型")
        for m in self._cached_models:
            self.combo_vision_model.addItem(m)
        if config.vision_model and self.combo_vision_model.findText(config.vision_model) == -1:
            self.combo_vision_model.insertItem(0, config.vision_model)
        self.combo_vision_model.setCurrentText(config.vision_model)
        vision_hint = QLabel("用于【工具 2：智能分析部位】输出 JSON 坐标，请选多模态对话模型（如 gemini-3-flash-preview），勿用生图模型。")
        vision_hint.setWordWrap(True)
        vision_hint.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        vision_box.addWidget(self.combo_vision_model)
        vision_box.addWidget(vision_hint)
        form.addRow("画面分析模型：", vision_box)

        # 局部重绘图像发送策略
        self.combo_mask_strategy = QComboBox()
        self.combo_mask_strategy.addItem(
            "双图引导：原图 + 半透明红色高亮引导图（推荐）",
            MaskSendStrategy.DUAL_GUIDED.value,
        )
        self.combo_mask_strategy.addItem(
            "双图遮罩：原图 + 黑白二值 Mask 遮罩图",
            MaskSendStrategy.DUAL_BW_MASK.value,
        )
        self.combo_mask_strategy.addItem(
            "单图引导：仅发送带红色高亮标记的引导图",
            MaskSendStrategy.SINGLE_GUIDED.value,
        )
        idx = self.combo_mask_strategy.findData(config.mask_strategy)
        if idx >= 0:
            self.combo_mask_strategy.setCurrentIndex(idx)
        form.addRow("局部修图方式：", self.combo_mask_strategy)

        # 超时设置
        self.spin_timeout = QSpinBox()
        self.spin_timeout.setRange(15, 600)
        self.spin_timeout.setSuffix(" 秒")
        self.spin_timeout.setValue(config.timeout_seconds)
        form.addRow("请求超时：", self.spin_timeout)

        # 扩展请求参数开关
        self.chk_extra_params = QCheckBox("在请求体额外附带 aspect_ratio / image_size 字段（仅部分中转支持）")
        self.chk_extra_params.setChecked(config.send_extra_params)
        self.chk_extra_params.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        form.addRow("", self.chk_extra_params)

        self.basic_layout.addLayout(self.basic_form)
        self.btn_advanced = QPushButton("高级设置（需密码）")
        self.btn_advanced.clicked.connect(self._open_advanced_settings)
        self.basic_layout.addWidget(self.btn_advanced, 0, Qt.AlignmentFlag.AlignLeft)

        self.advanced_layout.addLayout(self.advanced_form)
        self.btn_back_to_basic = QPushButton("返回基础设置")
        self.btn_back_to_basic.clicked.connect(self._return_to_basic_settings)
        self.advanced_layout.addWidget(self.btn_back_to_basic, 0, Qt.AlignmentFlag.AlignLeft)
        self.pages.addWidget(self.basic_page)
        self.pages.addWidget(self.advanced_page)
        root.addWidget(self.pages)

        # 连接测试反馈标签
        self.lbl_status = QLabel("提示：修改配置后点击“保存配置”立即生效，参数自动保存到 config.json。")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(
            f"background-color: {PALETTE['bg_elevated']}; border: 1px solid {PALETTE['border']}; "
            f"border-radius: 8px; padding: 8px 10px; color: {PALETTE['text_secondary']}; font-size: 12px;"
        )
        root.addWidget(self.lbl_status)

        # 底部操作按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存配置")
        self.btn_save.setProperty("variant", "accent")
        self.btn_save.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

        self._update_url_preview(self.edit_base_url.text())

    @staticmethod
    def _make_form() -> QFormLayout:
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return form

    def _open_advanced_settings(self) -> None:
        password, accepted = QInputDialog.getText(
            self,
            "验证高级设置",
            "请输入高级设置密码：",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(digest, _ADVANCED_PASSWORD_SHA256):
            self.lbl_status.setText("密码错误，无法进入高级设置。")
            self.lbl_status.setStyleSheet(
                f"background-color: {PALETTE['bg_elevated']}; border: 1px solid {PALETTE['border']}; "
                f"border-radius: 8px; padding: 8px 10px; color: {PALETTE['danger']}; font-size: 12px;"
            )
            return
        self.title_label.setText("高级设置")
        self.pages.setCurrentWidget(self.advanced_page)

    def _return_to_basic_settings(self) -> None:
        self.title_label.setText("基础设置")
        self.pages.setCurrentWidget(self.basic_page)

    def _update_url_preview(self, text: str) -> None:
        normalized = normalize_base_url(text)
        self.lbl_url_preview.setText(f"实际请求地址：{normalized}/chat/completions")

    def _on_toggle_key_visibility(self, checked: bool) -> None:
        if checked:
            self.edit_api_key.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_toggle_key.setText("隐藏")
        else:
            self.edit_api_key.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_toggle_key.setText("显示")

    def _build_temp_config(self) -> AppConfig:
        current_model = self.combo_model.currentText().strip() or "gemini-nano-banana-3"
        vision_model = self.combo_vision_model.currentText().strip()
        models = list(self._cached_models)
        if current_model not in models:
            models.insert(0, current_model)
        if vision_model and vision_model not in models:
            models.append(vision_model)
        return AppConfig(
            base_url=normalize_base_url(self.edit_base_url.text()),
            api_key=self.edit_api_key.text().strip(),
            model=current_model,
            vision_model=vision_model,
            cached_models=models,
            timeout_seconds=self.spin_timeout.value(),
            mask_strategy=str(self.combo_mask_strategy.currentData()),
            send_extra_params=self.chk_extra_params.isChecked(),
            outputs_dir=self._initial_config.outputs_dir,
            quota_warning_threshold_cny=self.spin_quota_warning_threshold.value(),
        )

    def _on_test_connection(self) -> None:
        self.btn_test.setEnabled(False)
        self.btn_test.setText("测试中...")
        self.lbl_status.setText("正在请求 GET /v1/models 验证连通性，请稍候...")
        self.lbl_status.setStyleSheet(
            f"background-color: {PALETTE['bg_elevated']}; border: 1px solid {PALETTE['border']}; "
            f"border-radius: 8px; padding: 8px 10px; color: {PALETTE['info']}; font-size: 12px;"
        )

        temp_cfg = self._build_temp_config()
        self._test_thread = _TestConnThread(temp_cfg)
        self._test_thread.finished_signal.connect(self._on_test_finished)
        self._test_thread.finished.connect(self._on_background_thread_stopped)
        self._test_thread.start()

    def _on_query_usage(self) -> None:
        temp_cfg = self._build_temp_config()
        if not temp_cfg.api_key:
            self.lbl_usage.setText("请先填写 API Key")
            self.lbl_usage.setStyleSheet(f"color: {PALETTE['danger']}; font-size: 11px;")
            return
        if self._usage_thread is not None and self._usage_thread.isRunning():
            return

        self.btn_query_usage.setEnabled(False)
        self.btn_query_usage.setText("查询中…")
        self.lbl_usage.setText("正在读取额度…")
        self.lbl_usage.setStyleSheet(f"color: {PALETTE['info']}; font-size: 11px;")
        self._usage_thread = _UsageQueryThread(temp_cfg)
        self._usage_thread.finished_signal.connect(self._on_usage_query_finished)
        self._usage_thread.finished.connect(self._on_background_thread_stopped)
        self._usage_thread.start()

    def _on_usage_query_finished(
        self,
        ok: bool,
        message: str,
        data: object,
        conversion_info: object,
    ) -> None:
        self.btn_query_usage.setEnabled(True)
        self.btn_query_usage.setText("查询额度")
        if not ok or not isinstance(data, dict):
            self.lbl_usage.setText(message or "额度查询失败")
            self.lbl_usage.setStyleSheet(f"color: {PALETTE['danger']}; font-size: 11px;")
            return

        used_raw = data.get("total_used")
        granted_raw = data.get("total_granted")
        available_raw = data.get("total_available")
        if available_raw is None:
            available_raw = data.get("remain_quota")
        used = format_raw_quota(used_raw) if used_raw is not None else None
        granted = format_raw_quota(granted_raw) if granted_raw is not None else None
        available = format_raw_quota(available_raw) if available_raw is not None else None
        unlimited = data.get("unlimited_quota") is True
        conversion_info = conversion_info if isinstance(conversion_info, dict) else None
        available_cny = estimate_cny(available_raw, conversion_info)
        used_cny = estimate_cny(used_raw, conversion_info)
        granted_cny = estimate_cny(granted_raw, conversion_info)
        name = str(data.get("name", "")).strip()
        prefix = f"{name} · " if name else ""
        if unlimited:
            text = f"{prefix}无限额度"
            text += " · 可用不限"
        elif available_cny is not None:
            text = f"{prefix}剩余额度：¥{available_cny:,.2f}"
            if granted_cny is not None:
                text += f" / 总额 ¥{granted_cny:,.2f}"
            if used_cny is not None:
                text += f" · 已用 ¥{used_cny:,.2f}"
        elif available_raw is not None:
            text = f"{prefix}剩余额度金额暂不可估算"
        else:
            text = f"{prefix}额度数据不完整"
        if not unlimited and available_cny is None and available_raw is not None:
            text += "（服务端换算参数不可用）"
        self.lbl_usage.setText(text)
        self.lbl_usage.setToolTip(
            f"额度原始点数：总额 {granted or '-'}，已用 {used or '-'}，可用 {available or '-'}\n"
            f"换算：额度点数 ÷ quota_per_unit，再 × {USD_TO_CNY_RATE}，估算人民币\n"
            f"quota_per_unit：{conversion_info.get('quota_per_unit', '未知') if conversion_info else '未知'} 点/美元\n"
            f"换算接口信息：{message or '读取成功'}\n"
            f"额度限制：{'启用' if data.get('model_limits_enabled') else '未启用'}\n"
            f"模型额度：{data.get('model_limits', {})}"
        )
        self.lbl_usage.setStyleSheet(f"color: {PALETTE['success']}; font-size: 11px;")

    def _has_running_background_thread(self) -> bool:
        return any(
            thread is not None and thread.isRunning()
            for thread in (self._test_thread, self._usage_thread)
        )

    def done(self, result: int) -> None:
        """后台请求运行中延迟关闭，确保 QThread 不会随弹窗提前销毁。"""
        if self._has_running_background_thread():
            self._pending_dialog_result = result
            self.btn_test.setEnabled(False)
            self.btn_query_usage.setEnabled(False)
            self.btn_save.setEnabled(False)
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("后台请求结束后关闭设置窗口…")
            return
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._has_running_background_thread():
            self._pending_dialog_result = int(QDialog.DialogCode.Rejected)
            self.btn_test.setEnabled(False)
            self.btn_query_usage.setEnabled(False)
            self.btn_save.setEnabled(False)
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("后台请求结束后关闭设置窗口…")
            event.ignore()
            return
        super().closeEvent(event)

    def _on_background_thread_stopped(self) -> None:
        if self._pending_dialog_result is not None and not self._has_running_background_thread():
            result = self._pending_dialog_result
            self._pending_dialog_result = None
            self.done(result)

    def _on_test_finished(self, ok: bool, message: str, models: List[str]) -> None:
        self.btn_test.setEnabled(True)
        self.btn_test.setText("测试连接")

        if ok:
            self.lbl_status.setStyleSheet(
                f"background-color: rgba(63, 185, 80, 0.12); border: 1px solid rgba(63, 185, 80, 0.45); "
                f"border-radius: 8px; padding: 8px 10px; color: {PALETTE['success']}; font-size: 12px;"
            )
            if models:
                current_text = self.combo_model.currentText().strip()
                current_vision = self.combo_vision_model.currentText().strip()
                merged = list(models)
                if current_text and current_text not in merged:
                    merged.insert(0, current_text)
                self._cached_models = merged
                self.combo_model.clear()
                self.combo_model.addItems(merged)
                self.combo_model.setCurrentText(current_text or merged[0])

                # 若画面分析模型为空，自动从拉取列表推荐最合适的视觉模型
                recommended_vision = current_vision or pick_recommended_vision_model(merged)
                self.combo_vision_model.clear()
                self.combo_vision_model.addItems(merged)
                self.combo_vision_model.setCurrentText(recommended_vision)
                if not current_vision and recommended_vision:
                    message = f"{message} 已自动匹配画面分析模型：{recommended_vision}"
        else:
            self.lbl_status.setStyleSheet(
                f"background-color: rgba(255, 85, 85, 0.12); border: 1px solid rgba(255, 85, 85, 0.45); "
                f"border-radius: 8px; padding: 8px 10px; color: {PALETTE['danger']}; font-size: 12px;"
            )
        self.lbl_status.setText(message)

    def get_config(self) -> AppConfig:
        """返回用户编辑后的配置对象。"""
        return self._build_temp_config()
