# -*- coding: utf-8 -*-
"""基于无头 Qt (offscreen) 的全流程 UI 交互与修图工作流集成测试。"""

import os
from pathlib import Path
from typing import List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QFormLayout, QLabel

from app.api.image_codec import create_blank_qimage
from app.api.client import NanoBananaClient
from app.core.config_manager import ConfigManager
from app.core.models import AppConfig, BBoxItem, CanvasTool, EditMode, GenerateParams
from app.ui.main_window import ApiTaskWorker, MainWindow
from app.ui.widgets.history_panel import HistoryPanel
from app.core.models import HistoryEntry


class _FakeClient:
    """用于 UI 集成测试的确定性假客户端，模拟真实延迟外的多格式生成与分析返回。"""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.call_history = []

    def test_connection(self):
        return True, "Mock 连接成功", ["gemini-nano-banana-3"]

    def analyze_image_regions(self, base_image: QImage, cancel_event=None) -> List[BBoxItem]:
        self.call_history.append(("analyze", base_image.width(), base_image.height()))
        return [
            BBoxItem(name="橱柜", ymin=0.2, xmin=0.2, ymax=0.8, xmax=0.8, selected=False),
            BBoxItem(name="台面", ymin=0.5, xmin=0.3, ymax=0.7, xmax=0.7, selected=False),
        ]

    def generate_or_edit(
        self,
        params: GenerateParams,
        base_image=None,
        brush_mask=None,
        bboxes=None,
        cancel_event=None,
        progress_cb=None,
    ) -> List[QImage]:
        self.call_history.append(("generate", params.mode, params.prompt, params.resolution, params.count))
        # 根据模式返回不同特征色图像，便于断言多轮修图结果
        color_map = {
            EditMode.TEXT_TO_IMAGE: QColor("#1E6091"),
            EditMode.INPAINT: QColor("#D97706"),
            EditMode.CUTOUT: QColor("#F8FAFC"),
            EditMode.UPSCALE: QColor("#10B981"),
            EditMode.IMAGE_TO_IMAGE: QColor("#7C3AED"),
        }
        c = color_map.get(params.mode, QColor("#FFFFFF"))
        size = (256, 256) if params.mode == EditMode.UPSCALE else (128, 128)
        return [create_blank_qimage(size[0], size[1], c) for _ in range(params.count)]


def _wait_until(app: QApplication, predicate, timeout_ms: int = 4000) -> None:
    import time

    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError("等待异步 UI 状态超时")


def test_history_thumbnail_sizes_rebuild_cards_and_handle_missing_images(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    image_path = tmp_path / "history.png"
    create_blank_qimage(320, 200, QColor("#1E6091")).save(str(image_path))
    entries = [
        HistoryEntry(
            entry_id=f"entry-{index}",
            timestamp="2026-12-16T12:00:00",
            image_path=str(image_path if index == 0 else tmp_path / f"missing-{index}.png"),
            prompt="test prompt",
            mode=EditMode.TEXT_TO_IMAGE.value,
            aspect_ratio="16:10",
            resolution="1K",
            width=320,
            height=200,
        )
        for index in range(20)
    ]
    panel = HistoryPanel()
    panel.set_entries(entries, str(image_path))
    assert panel.list_widget.count() == 20
    assert panel.list_widget.selectedItems()
    initial_height = panel.list_widget.item(0).sizeHint().height()

    panel.combo_thumbnail_size.setCurrentIndex(0)
    small_card = panel.list_widget.itemWidget(panel.list_widget.item(0))
    small_thumb = small_card.findChild(QLabel, "historyThumbnail")
    assert small_thumb.size().width() == 44
    assert panel.list_widget.item(0).sizeHint().height() < initial_height
    assert panel.list_widget.count() == 20

    panel.combo_thumbnail_size.setCurrentIndex(2)
    large_card = panel.list_widget.itemWidget(panel.list_widget.item(0))
    large_thumb = large_card.findChild(QLabel, "historyThumbnail")
    assert large_card is not small_card
    assert large_thumb.size().width() == 80
    assert panel.list_widget.item(0).sizeHint().height() > initial_height
    missing_card = panel.list_widget.itemWidget(panel.list_widget.item(1))
    assert any(label.text() == "缺失" for label in missing_card.findChildren(QLabel))
    panel.close()


def test_generation_log_measures_time_and_queries_balance_on_success_and_failure():
    app = QApplication.instance() or QApplication([])

    class BalanceClient(NanoBananaClient):
        def __init__(self, fail):
            super().__init__(AppConfig())
            self.fail = fail
            self.balance_calls = 0

        def get_token_usage(self, timeout_seconds=20.0):
            self.balance_calls += 1
            return {"total_available": 500_000 - (self.balance_calls - 1) * 1_000}

        def generate_or_edit(self, **kwargs):
            if self.fail:
                raise RuntimeError("生成失败")
            return [create_blank_qimage(8, 8, QColor("#1E6091"))]

    for fail in (False, True):
        client = BalanceClient(fail)
        worker = ApiTaskWorker(
            client=client,
            task_kind="generate",
            base_image=None,
            params=GenerateParams(prompt="测试"),
            quota_conversion_info={"quota_per_unit": 500_000},
        )
        records = []
        worker.operation_record.connect(records.append)
        worker.run()
        assert client.balance_calls == 2
        assert len(records) == 1
        assert records[0]["succeeded"] is not fail
        assert records[0]["duration_seconds"] >= 0
        assert records[0]["estimated_cost_cny"] == "0.013500"


def test_full_ui_workflow(tmp_path: Path, monkeypatch):
    # Startup quota checks are independent of this desktop workflow test.
    monkeypatch.setattr(MainWindow, "_start_quota_query", lambda self, initial=True: None)
    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.config.api_key = "sk-ui-test"
    cfg_mgr.config.outputs_dir = str(tmp_path / "outputs")
    cfg_mgr.save()

    fake_clients: List[_FakeClient] = []

    def _factory(c: AppConfig):
        fc = _FakeClient(c)
        fake_clients.append(fc)
        return fc

    win = MainWindow(config_manager=cfg_mgr, client_factory=_factory)
    win.show()
    app.processEvents()

    # 1. 初始应为空白文生图模式
    assert not win.canvas.has_image
    assert not win.top_bar.btn_undo.isEnabled()

    # 2. 执行文生图（生成 2 张）
    win.bottom_console.prompt_input.setPlainText("现代极简暗黑风格厨房")
    win.bottom_console.combo_count.setCurrentIndex(1)  # 2 张
    win.bottom_console._emit_submit()
    _wait_until(app, lambda: win.canvas.has_image and win._active_worker is None)

    assert win.canvas.base_image is not None
    assert win.canvas.base_image.pixelColor(10, 10) == QColor("#1E6091")
    assert len(win.session_history.entries) == 2
    assert win.history_panel.list_widget.count() == 2

    # 3. 切换到画笔工具并涂抹一笔 -> 验证 Undo/Redo
    win.on_tool_selected(CanvasTool.BRUSH)
    assert win.brush_popup.isVisible()
    from app.api.image_codec import paint_stroke_on_mask

    paint_stroke_on_mask(win.canvas.mask_image, 10, 10, 50, 50, 20, erase=False)
    win.canvas._refresh_mask_pixmap()
    win._on_mask_stroke_finished()
    assert win.canvas.has_mask()
    assert win.top_bar.btn_undo.isEnabled()

    win.on_undo()
    assert not win.canvas.has_mask()
    win.on_redo()
    assert win.canvas.has_mask()

    # 4. 点击智能分析画面部位，并模拟点选其中一个热区
    win.on_smart_analyze()
    _wait_until(app, lambda: len(win.canvas.bboxes) == 2 and win._active_worker is None)
    assert win.canvas.tool == CanvasTool.SELECT_PAN

    # 直接触发点击热区命中逻辑
    boxes = win.canvas.bboxes
    boxes[1].selected = True
    win.canvas.set_bboxes(boxes)
    win._on_region_clicked(boxes[1])
    assert "台面" in win.bottom_console.prompt_input.toPlainText()
    assert win.bottom_console.target_badge.isVisible()

    # 5. 在已选热区 + 涂抹基础上发起局部重绘（第 2 轮修图）
    win.bottom_console.combo_count.setCurrentIndex(0)
    win.bottom_console.prompt_input.setPlainText("换成黑色大理石台面")
    win.bottom_console._emit_submit()
    _wait_until(
        app,
        lambda: win._active_worker is None
        and win.canvas.base_image.pixelColor(10, 10) == QColor("#D97706"),
    )

    # 6. 对比功能移除后，原图数据仍保留，正常预览继续显示当前修图结果
    assert not hasattr(win.top_bar, "btn_compare")
    assert win.canvas.original_image.pixelColor(10, 10) == QColor("#1E6091")
    assert win.canvas._base_item.pixmap().toImage().pixelColor(10, 10) == QColor("#D97706")

    # 7. 验证全图增强放大 4K
    win.on_upscale_requested("4K")
    _wait_until(
        app,
        lambda: win._active_worker is None
        and win.canvas.base_image.width() == 256,
    )
    assert win.canvas.base_image.pixelColor(10, 10) == QColor("#10B981")

    # 8. 验证右侧历史栏折叠/回溯

    # 右侧历史栏折叠与展开
    assert not win.history_panel.is_collapsed
    win.history_panel.toggle_collapsed()
    assert win.history_panel.is_collapsed
    win.history_panel.toggle_collapsed()
    assert not win.history_panel.is_collapsed

    # 点击历史栏最旧一条（第 1 轮蓝色生图）进行回溯
    oldest_entry = win.session_history.entries[-1]
    win.on_history_entry_selected(oldest_entry)
    assert win.canvas.base_image.pixelColor(10, 10) == QColor("#1E6091")

    # 9. 验证新建画布与设置弹窗构造、持久化逻辑
    from app.ui.dialogs.new_canvas_dialog import NewCanvasDialog
    from app.ui.dialogs.settings_dialog import SettingsDialog

    new_dlg = NewCanvasDialog(win)
    new_dlg.combo_preset.setCurrentIndex(1)  # 16:9 (1280x720)
    w, h, _ = new_dlg.get_canvas_spec()
    assert (w, h) == (1280, 720)
    new_dlg.close()

    set_dlg = SettingsDialog(cfg_mgr.config, win)
    basic_labels = {
        set_dlg.basic_form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget().text()
        for row in range(set_dlg.basic_form.rowCount())
        if set_dlg.basic_form.itemAt(row, QFormLayout.ItemRole.LabelRole) is not None
        and set_dlg.basic_form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget() is not None
    }
    advanced_labels = {
        set_dlg.advanced_form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget().text()
        for row in range(set_dlg.advanced_form.rowCount())
        if set_dlg.advanced_form.itemAt(row, QFormLayout.ItemRole.LabelRole) is not None
        and set_dlg.advanced_form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget() is not None
    }
    assert "Base URL：" not in basic_labels
    assert "生图/修图模型：" not in basic_labels
    assert "Base URL：" in advanced_labels
    assert "生图/修图模型：" in advanced_labels
    assert set_dlg.pages.currentWidget() is set_dlg.basic_page
    set_dlg.edit_base_url.setText("https://yuangeluyou.com")
    updated_cfg = set_dlg.get_config()
    assert updated_cfg.base_url == "https://yuangeluyou.com/v1"
    set_dlg.close()

    win._quota_query_is_initial = False
    win._on_quota_query_finished(
        True,
        "",
        {"total_available": 189_374, "unlimited_quota": False},
        {"quota_per_unit": 500_000},
    )
    assert "剩余额度：¥2.56" in win.top_bar.status_pill.text()
    assert "$" not in win.top_bar.status_pill.text()

    win._show_quota_warning_popup(5, 20)
    assert win._quota_warning_popup.isVisible()
    assert win._quota_warning_popup.windowModality() == Qt.WindowModality.NonModal
    assert win._quota_warning_timer.isSingleShot()
    assert win._quota_warning_timer.interval() == 10_000
    win._hide_quota_warning_popup()
    assert not win._quota_warning_popup.isVisible()

    win.close()
