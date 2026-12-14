# -*- coding: utf-8 -*-
"""基于无头 Qt (offscreen) 的全流程 UI 交互与修图工作流集成测试。"""

import os
from pathlib import Path
from typing import List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from app.api.image_codec import create_blank_qimage
from app.core.config_manager import ConfigManager
from app.core.models import AppConfig, BBoxItem, CanvasTool, EditMode, GenerateParams
from app.ui.main_window import MainWindow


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
        # 根据模式返回不同特征色图像，便于断言多轮修图与对比原图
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


def test_full_ui_workflow(tmp_path: Path):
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

    # 6. 验证按住“对比原图”按钮切回初始蓝色原图、松开恢复橙色修图结果
    assert win.top_bar.btn_compare.isEnabled()
    win.top_bar.compare_pressed.emit()
    assert win.canvas._base_item.pixmap().toImage().pixelColor(10, 10) == QColor("#1E6091")
    win.top_bar.compare_released.emit()
    assert win.canvas._base_item.pixmap().toImage().pixelColor(10, 10) == QColor("#D97706")

    # 7. 验证全图增强放大 4K
    win.on_upscale_requested("4K")
    _wait_until(
        app,
        lambda: win._active_worker is None
        and win.canvas.base_image.width() == 256,
    )
    assert win.canvas.base_image.pixelColor(10, 10) == QColor("#10B981")

    # 8. 验证一键拆解/抠图与右侧历史栏折叠/回溯
    win.on_cutout_clicked()
    win.bottom_console.prompt_input.setPlainText("抠出橱柜")
    win.bottom_console._emit_submit()
    _wait_until(
        app,
        lambda: win._active_worker is None
        and win.canvas.base_image.pixelColor(10, 10) == QColor("#F8FAFC"),
    )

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
    set_dlg.edit_base_url.setText("https://yuangeluyou.com")
    updated_cfg = set_dlg.get_config()
    assert updated_cfg.base_url == "https://yuangeluyou.com/v1"
    set_dlg.close()

    win.close()
