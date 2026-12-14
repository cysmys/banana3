# -*- coding: utf-8 -*-
"""Nano Banana 3 主工作台窗口：串联画布、工具栏、控制台、历史记录与异步 API 任务调度。"""

import os
import subprocess
import sys
import threading
import tempfile
import uuid
from pathlib import Path
from typing import Callable, List, Optional

from PIL import Image, ImageOps
from PySide6.QtCore import QEvent, QPoint, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.api.client import ApiClientError, NanoBananaClient
from app.api.image_codec import create_blank_qimage, pil_to_qimage
from app.canvas.interactive_canvas import InteractiveCanvas
from app.core.config_manager import ConfigManager
from app.core.history_manager import CanvasSnapshot, SessionHistoryManager, UndoRedoStack
from app.core.models import AppConfig, BBoxItem, CanvasTool, EditMode, GenerateParams, HistoryEntry, SpatialAnnotation
from app.ui.dialogs.new_canvas_dialog import NewCanvasDialog
from app.ui.dialogs.settings_dialog import SettingsDialog
from app.ui.dialogs.style_picker_dialog import PROMPT_STYLE_DIR, StylePickerDialog
from app.ui.dialogs.camera_angle_dialog import CameraAngleDialog
from app.ui.dialogs.image_crop_dialog import ImageCropDialog
from app.ui.theme import PALETTE, make_icon
from app.ui.widgets.bottom_console import BottomConsole
from app.ui.widgets.history_panel import HistoryPanel
from app.ui.widgets.left_toolbar import AnnotationToolPopup, BrushSizePopup, LeftToolbar
from app.ui.widgets.top_bar import TopBar


ANNOTATION_REFERENCE_DIR = Path(tempfile.gettempdir()) / "nano-banana-3" / "annotation-references"


class ApiTaskWorker(QThread):
    """后台异步 API 任务线程，避免网络请求阻塞界面响应。"""

    analyze_succeeded = Signal(list)       # List[BBoxItem]
    generate_succeeded = Signal(list, object)  # List[QImage], GenerateParams
    task_failed = Signal(str)
    status_updated = Signal(str)

    def __init__(
        self,
        client: NanoBananaClient,
        task_kind: str,
        base_image: Optional[QImage],
        brush_mask: Optional[QImage] = None,
        bboxes: Optional[List[BBoxItem]] = None,
        params: Optional[GenerateParams] = None,
        annotations: Optional[List[SpatialAnnotation]] = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.task_kind = task_kind  # "analyze" | "generate"
        self.base_image = base_image.copy() if base_image is not None else None
        self.brush_mask = brush_mask.copy() if brush_mask is not None else None
        self.bboxes = [
            BBoxItem(b.name, b.ymin, b.xmin, b.ymax, b.xmax, b.selected)
            for b in (bboxes or [])
        ]
        self.params = params
        self.annotations = list(annotations or [])
        self.cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            if self.task_kind == "analyze":
                if self.base_image is None:
                    raise ApiClientError("当前画布无图像可分析")
                items = self.client.analyze_image_regions(
                    self.base_image,
                    cancel_event=self.cancel_event,
                )
                self.analyze_succeeded.emit(items)
            elif self.task_kind == "generate":
                if self.params is None:
                    raise ApiClientError("缺少生成参数")
                generation_kwargs = dict(
                    params=self.params,
                    base_image=self.base_image,
                    brush_mask=self.brush_mask,
                    bboxes=self.bboxes,
                    cancel_event=self.cancel_event,
                    progress_cb=lambda msg: self.status_updated.emit(msg),
                )
                # 保留轻量 mock/旧版客户端的兼容性；无标注时无需传新参数。
                if self.annotations:
                    generation_kwargs["annotations"] = self.annotations
                images = self.client.generate_or_edit(**generation_kwargs)
                self.generate_succeeded.emit(images, self.params)
        except Exception as exc:
            self.task_failed.emit(str(exc))


class CanvasViewportContainer(QWidget):
    """承载主画布以及四周悬浮控件（左侧工具栏、笔刷气泡、底部胶囊控制台、缩放角标、Toast）的容器。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.canvas = InteractiveCanvas(self)
        layout.addWidget(self.canvas)

        self.left_toolbar = LeftToolbar(self)
        self.brush_popup = BrushSizePopup(self)
        self.brush_popup.setVisible(False)
        self.annotation_popup = AnnotationToolPopup(self)
        self.annotation_popup.setVisible(False)
        self._annotation_popup_positioned = False
        self.bottom_console = BottomConsole(self)

        # 右下角缩放比例与一键适应屏幕胶囊
        self.zoom_btn = QPushButton("100%")
        self.zoom_btn.setParent(self)
        self.zoom_btn.setToolTip("当前缩放比例（点击或双击画布自适应屏幕）")
        self.zoom_btn.setFixedHeight(28)
        self.zoom_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: rgba(20, 23, 31, 225);
                color: {PALETTE['text_secondary']};
                border: 1px solid {PALETTE['border']};
                border-radius: 14px;
                padding: 2px 12px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{
                color: {PALETTE['accent']};
                border-color: {PALETTE['accent']};
            }}
            """
        )

        # 顶部居中浮动提示 Toast
        self.toast_label = QLabel(self)
        self.toast_label.setVisible(False)
        self.toast_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast_label.setWordWrap(True)

        # 确保悬浮控件层级在画布上方
        for overlay in (
            self.left_toolbar,
            self.brush_popup,
            self.annotation_popup,
            self.bottom_console,
            self.zoom_btn,
            self.toast_label,
        ):
            overlay.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.reposition_overlays()

    def reposition_overlays(self) -> None:
        """根据画布视口尺寸动态计算悬浮控件锚点位置。"""
        w = self.width()
        h = self.height()

        # 1. 左侧工具栏垂直偏中放置
        lt_w = self.left_toolbar.sizeHint().width()
        lt_h = self.left_toolbar.sizeHint().height()
        lt_x = 16
        lt_y = max(16, int((h - lt_h) * 0.42))
        self.left_toolbar.setGeometry(lt_x, lt_y, lt_w, lt_h)

        # 2. 画笔调节气泡紧贴左侧工具栏的画笔按钮右侧
        bp_x = lt_x + lt_w + 10
        bp_y = lt_y + 42
        self.brush_popup.move(bp_x, bp_y)
        if not self._annotation_popup_positioned:
            self.annotation_popup.move(bp_x, lt_y + 220)
            self._annotation_popup_positioned = True
        else:
            popup_pos = self.annotation_popup.pos()
            popup_pos.setX(max(0, min(w - self.annotation_popup.width(), popup_pos.x())))
            popup_pos.setY(max(0, min(h - self.annotation_popup.height(), popup_pos.y())))
            self.annotation_popup.move(popup_pos)

        # 3. 选中分析热区时，将组合编辑面板放在左侧；其他状态保留底部控制台。
        left_reserved = lt_x + lt_w + 20
        if self.bottom_console.region_editor_visible:
            console_w = min(460, max(360, w - left_reserved - 32))
            console_h = min(
                max(300, self.bottom_console.minimumSizeHint().height(), self.bottom_console.sizeHint().height()),
                h - 32,
            )
            cx = left_reserved
            cy = min(72, max(16, h - console_h - 16))
        else:
            avail_w = max(360, w - left_reserved - 24)
            console_w = min(760, avail_w)
            console_h = self.bottom_console.sizeHint().height()
            cx = max(left_reserved, int((w - console_w) / 2))
            cy = max(16, h - console_h - 18)
        self.bottom_console.setGeometry(cx, cy, console_w, console_h)
        self.bottom_console.raise_()

        # 4. 右下角缩放角标
        zb_w = max(62, self.zoom_btn.sizeHint().width())
        self.zoom_btn.setGeometry(w - zb_w - 16, h - 42, zb_w, 28)

        # 5. 顶部 Toast 居中
        if self.toast_label.isVisible():
            self._position_toast()

    def _position_toast(self) -> None:
        max_w = min(540, max(240, self.width() - 160))
        self.toast_label.setMaximumWidth(max_w)
        self.toast_label.adjustSize()
        tw = max(180, self.toast_label.width() + 24)
        th = self.toast_label.height() + 8
        tx = int((self.width() - tw) / 2)
        self.toast_label.setGeometry(tx, 16, tw, th)


class MainWindow(QMainWindow):
    """Nano Banana 3 桌面端主窗口。"""

    def __init__(
        self,
        config_manager: Optional[ConfigManager] = None,
        client_factory: Optional[Callable[[AppConfig], NanoBananaClient]] = None,
    ) -> None:
        super().__init__()
        self._cleanup_annotation_reference_temp_dir()
        self.setWindowTitle("Nano Banana 3 - AI 生图与交互式修图工作台")
        self.setWindowIcon(make_icon("logo", PALETTE["accent"], 32))
        self.resize(1380, 880)
        self.setMinimumSize(1024, 680)

        self.config_manager = config_manager or ConfigManager("config.json")
        self.client_factory = client_factory or (lambda cfg: NanoBananaClient(cfg))
        self.session_history = SessionHistoryManager(self.config_manager.config.outputs_dir)
        self.undo_stack = UndoRedoStack(max_steps=40)

        self._edit_mode: EditMode = EditMode.TEXT_TO_IMAGE
        self._active_worker: Optional[ApiTaskWorker] = None
        self._active_history_path: str = ""
        self._analysis_epoch = 0
        self._analysis_request_epoch = 0
        self._pending_annotation_index: Optional[int] = None
        self._image_ratio_default_key: Optional[int] = None
        self._camera_view_direction = ""
        self._camera_view_angle = 0
        self._deferred_annotation_reference_cleanup: set[str] = set()
        self._annotation_reference_path = ""

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self._build_ui()
        self._install_image_drop_targets()
        self._bind_signals()
        self._bind_shortcuts()

        # 初始化历史基线状态与历史栏
        self.undo_stack.reset(self._capture_snapshot("初始空白画布"))
        self.history_panel.set_entries(self.session_history.entries, self._active_history_path)
        self._sync_all_ui_state()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. 顶部操作栏
        self.top_bar = TopBar(self)
        root.addWidget(self.top_bar)

        # 2. 下方工作区：左侧+中央画布视口 + 右侧可折叠历史栏
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.viewport_container = CanvasViewportContainer(self)
        self.canvas = self.viewport_container.canvas
        self.left_toolbar = self.viewport_container.left_toolbar
        self.brush_popup = self.viewport_container.brush_popup
        self.annotation_popup = self.viewport_container.annotation_popup
        self.bottom_console = self.viewport_container.bottom_console

        self.history_panel = HistoryPanel(self)

        body.addWidget(self.viewport_container, 1)
        body.addWidget(self.history_panel, 0)
        root.addLayout(body, 1)

    def _install_image_drop_targets(self) -> None:
        """让整个工作区及其覆盖控件都能接收本地图片拖放。"""
        self.setAcceptDrops(True)
        targets = [self, self.centralWidget(), *self.centralWidget().findChildren(QWidget)]
        targets.append(self.canvas.viewport())
        for widget in targets:
            if widget is not None:
                widget.setAcceptDrops(True)
                widget.installEventFilter(self)

    @staticmethod
    def _first_dropped_image(event) -> str:
        if not event.mimeData().hasUrls():
            return ""
        supported = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = url.toLocalFile()
            if Path(path).suffix.lower() in supported:
                return path
        return ""

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if self._first_dropped_image(event):
                event.acceptProposedAction()
                return True
        elif event.type() == QEvent.Type.Drop:
            image_path = self._first_dropped_image(event)
            if image_path:
                self.load_image_from_path(image_path)
                event.acceptProposedAction()
                return True
        return super().eventFilter(watched, event)

    def _bind_signals(self) -> None:
        # 顶部栏信号
        self.top_bar.new_canvas_clicked.connect(self.on_new_canvas)
        self.top_bar.open_image_clicked.connect(self.on_open_image)
        self.top_bar.clear_canvas_clicked.connect(self.on_clear_canvas)
        self.top_bar.undo_clicked.connect(self.on_undo)
        self.top_bar.redo_clicked.connect(self.on_redo)
        self.top_bar.compare_pressed.connect(lambda: self.canvas.set_compare_original(True))
        self.top_bar.compare_released.connect(lambda: self.canvas.set_compare_original(False))
        self.top_bar.export_clicked.connect(self.on_export_image)
        self.top_bar.settings_clicked.connect(self.on_open_settings)

        # 左侧悬浮工具栏信号
        self.left_toolbar.tool_selected.connect(self.on_tool_selected)
        self.brush_popup.brush_size_changed.connect(self.canvas.set_brush_size)
        self.annotation_popup.shape_selected.connect(self.canvas.set_annotation_shape)
        self.annotation_popup.edit_requested.connect(self.on_edit_selected_annotation)
        self.annotation_popup.delete_requested.connect(self.on_delete_selected_annotation)
        self.annotation_popup.save_requested.connect(self.on_save_annotation_edit)
        self.annotation_popup.cancel_edit_requested.connect(self.on_cancel_annotation_edit)
        self.annotation_popup.moved.connect(self._refresh_canvas_after_annotation_popup_move)
        self.left_toolbar.smart_analyze_clicked.connect(self.on_smart_analyze)
        self.left_toolbar.reanalyze_clicked.connect(self.on_reanalyze)
        self.left_toolbar.mode_toggled.connect(self.on_mode_toggled)
        self.left_toolbar.upscale_requested.connect(self.on_upscale_requested)
        self.left_toolbar.clear_mask_clicked.connect(self.on_clear_selection)
        self.left_toolbar.style_clicked.connect(self.on_style_picker_clicked)
        self.left_toolbar.camera_angle_clicked.connect(self.on_camera_angle_requested)

        # 画布交互信号
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        self.canvas.mask_stroke_finished.connect(self._on_mask_stroke_finished)
        self.canvas.region_clicked.connect(self._on_region_clicked)
        self.canvas.annotation_created.connect(self._on_annotation_created)
        self.canvas.annotation_selection_changed.connect(self._on_annotation_selection_changed)
        self.canvas.annotation_geometry_changed.connect(self._on_annotation_geometry_changed)
        self.canvas.annotation_edit_requested.connect(self.on_edit_annotation_requested)
        self.canvas.selection_changed.connect(lambda _: self._sync_all_ui_state())
        self.canvas.image_dropped.connect(self.load_image_from_path)
        self.canvas.canvas_content_changed.connect(self._sync_all_ui_state)
        self.viewport_container.zoom_btn.clicked.connect(self.canvas.fit_to_view)

        # 底部悬浮控制台信号
        self.bottom_console.submit_clicked.connect(self.on_submit_generation)
        self.bottom_console.cancel_clicked.connect(self.on_cancel_task)
        self.bottom_console.clear_selection_requested.connect(self.on_clear_selection)
        self.bottom_console.prompt_style_requested.connect(self.on_prompt_style_requested)
        self.annotation_popup.reference_image_requested.connect(self.on_annotation_reference_requested)
        self.annotation_popup.reference_image_clear_requested.connect(self.on_clear_annotation_reference)

        # 右侧历史记录栏信号
        self.history_panel.entry_selected.connect(self.on_history_entry_selected)
        self.history_panel.batch_entry_selected.connect(self.on_history_entry_selected)
        self.history_panel.entry_delete_requested.connect(self.on_history_entry_deleted)
        self.history_panel.open_outputs_folder_requested.connect(self.on_open_outputs_folder)
        self.history_panel.prompt_reuse_requested.connect(self.on_reuse_history_prompt)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Z"), self, self.on_undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.on_redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.on_redo)
        QShortcut(QKeySequence("Ctrl+O"), self, self.on_open_image)
        QShortcut(QKeySequence("Ctrl+N"), self, self.on_new_canvas)
        QShortcut(QKeySequence("Ctrl+S"), self, self.on_export_image)

        # 单键工具快捷键（通过 QAction 添加，并在触发时避开文本输入焦点）
        for key, tool in (("V", CanvasTool.SELECT_PAN), ("B", CanvasTool.BRUSH), ("E", CanvasTool.ERASER)):
            act = QAction(self)
            act.setShortcut(QKeySequence(key))
            act.triggered.connect(lambda _=False, t=tool: self._trigger_tool_shortcut(t))
            self.addAction(act)

    def _trigger_tool_shortcut(self, tool: CanvasTool) -> None:
        if self.bottom_console.prompt_input.hasFocus():
            return
        if not self.canvas.has_image and tool != CanvasTool.SELECT_PAN:
            return
        self.on_tool_selected(tool)

    # ---------- 状态同步与提示 ----------

    def _capture_snapshot(self, desc: str) -> CanvasSnapshot:
        return CanvasSnapshot(
            base_image=self.canvas.base_image,
            original_image=self.canvas.original_image,
            mask_image=self.canvas.mask_image.copy() if self.canvas.mask_image is not None else None,
            bboxes=self.canvas.bboxes,
            annotations=self.canvas.annotations,
            mode=self._edit_mode,
            description=desc,
        )

    def _sync_all_ui_state(self) -> None:
        has_img = self.canvas.has_image
        if has_img and self.canvas.base_image is not None:
            image_key = self.canvas.base_image.cacheKey()
            if image_key != self._image_ratio_default_key:
                self.bottom_console.set_image_ratio_default()
                self._image_ratio_default_key = image_key
        else:
            self._image_ratio_default_key = None
        if self._pending_annotation_index is not None and self._pending_annotation_index >= len(self.canvas.annotations):
            self._pending_annotation_index = None
            self.annotation_popup.close_editor()
        if (
            self.annotation_popup.editor_index >= 0
            and self.annotation_popup.editor_index >= len(self.canvas.annotations)
        ):
            self.annotation_popup.close_editor()
        if not has_img:
            self._edit_mode = EditMode.TEXT_TO_IMAGE
        elif self._edit_mode == EditMode.TEXT_TO_IMAGE:
            self._edit_mode = EditMode.INPAINT

        has_mask = self.canvas.has_mask()
        selected_boxes = self.canvas.selected_bboxes

        # 顶部状态胶囊文案
        if not has_img:
            status_text = f"文生图就绪 · 模型 {self.config_manager.config.model}"
        else:
            img = self.canvas.base_image
            mode_label = {
                EditMode.IMAGE_TO_IMAGE: "图生图模式",
                EditMode.INPAINT: "局部重绘模式",
                EditMode.CUTOUT: "拆解/抠图模式",
                EditMode.UPSCALE: "画质增强模式",
            }.get(self._edit_mode, "编辑模式")
            status_text = f"{img.width()}×{img.height()} · {mode_label}"

        can_compare = (
            has_img
            and self.canvas.original_image is not None
            and self.canvas.base_image is not None
            and self.canvas.original_image.cacheKey() != self.canvas.base_image.cacheKey()
        )
        # 若经过多轮修图，cacheKey 可能不同；也允许在底图与初始图尺寸或内容不同时启用对比
        if has_img and self.canvas.original_image is not None and self.undo_stack.step_count > 1:
            can_compare = True

        self.top_bar.update_state(
            has_image=has_img,
            can_undo=self.undo_stack.can_undo,
            can_redo=self.undo_stack.can_redo,
            can_compare=can_compare,
            status_text=status_text,
        )
        self.left_toolbar.set_has_image(has_img)
        self.left_toolbar.sync_canvas_tool(self.canvas.tool)
        self.left_toolbar.sync_edit_mode(self._edit_mode)
        self.bottom_console.set_context_state(
            self._edit_mode,
            selected_boxes,
            has_mask,
            canvas_tool=self.canvas.tool,
            has_annotations=bool(self.canvas.annotations),
        )
        if not self.canvas.annotations and self._annotation_reference_path:
            self.on_clear_annotation_reference()
        show_brush_popup = has_img and self.canvas.tool in (CanvasTool.BRUSH, CanvasTool.ERASER)
        self.brush_popup.setVisible(show_brush_popup)
        show_annotation_popup = has_img and self.canvas.tool == CanvasTool.ANNOTATE
        self.annotation_popup.setVisible(show_annotation_popup)
        self.annotation_popup.set_selected(self.canvas.selected_annotation_index is not None)
        self.viewport_container.reposition_overlays()

    def _refresh_canvas_after_annotation_popup_move(self) -> None:
        self.canvas.viewport().update()

    def _on_zoom_changed(self, factor: float) -> None:
        pct = int(round(factor * 100))
        self.viewport_container.zoom_btn.setText(f"{pct}%")

    def show_toast(self, message: str, level: str = "info", duration_ms: int = 3200) -> None:
        """在画布顶部显示柔和的圆角状态提示条。"""
        colors = {
            "info": (PALETTE["info"], "rgba(22, 26, 35, 238)", "rgba(88, 166, 255, 0.5)"),
            "success": (PALETTE["success"], "rgba(20, 34, 25, 240)", "rgba(63, 185, 80, 0.55)"),
            "warn": (PALETTE["accent"], "rgba(36, 31, 18, 240)", "rgba(245, 196, 81, 0.55)"),
            "error": ("#FF7B7B", "rgba(42, 20, 22, 242)", "rgba(255, 85, 85, 0.6)"),
        }
        fg, bg, bd = colors.get(level, colors["info"])
        lbl = self.viewport_container.toast_label
        lbl.setText(message)
        lbl.setStyleSheet(
            f"""
            background-color: {bg};
            color: {fg};
            border: 1px solid {bd};
            border-radius: 12px;
            padding: 7px 14px;
            font-size: 12.5px;
            font-weight: 500;
            """
        )
        lbl.setVisible(True)
        lbl.raise_()
        self.viewport_container._position_toast()
        self._toast_timer.start(duration_ms)

    def _hide_toast(self) -> None:
        self.viewport_container.toast_label.setVisible(False)

    # ---------- 文件与画布基础操作 ----------

    def on_new_canvas(self) -> None:
        dlg = NewCanvasDialog(self)
        if dlg.exec() != NewCanvasDialog.DialogCode.Accepted:
            return
        w, h, color = dlg.get_canvas_spec()
        self._analysis_epoch += 1
        blank = create_blank_qimage(w, h, color)
        self._active_history_path = ""
        self.history_panel.set_batch_entries([])
        self._edit_mode = EditMode.INPAINT
        self.canvas.load_image(blank, reset_original=True, clear_mask=True, clear_bboxes=True)
        self.undo_stack.reset(self._capture_snapshot("新建空白画布"))
        self._sync_all_ui_state()
        self.show_toast(f"已创建 {w}×{h} 空白画布，可涂抹或输入提示词图生图", "info")

    def on_open_image(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "打开本地图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)",
        )
        if file_path:
            self.load_image_from_path(file_path)

    def load_image_from_path(self, file_path: str) -> None:
        """从本地路径安全加载图片（自动纠正 EXIF 旋转）并初始化修图环境。"""
        try:
            with Image.open(file_path) as pil_img:
                transposed = ImageOps.exif_transpose(pil_img)
                qimg = pil_to_qimage(transposed)
        except Exception as exc:
            QMessageBox.critical(self, "打开图片失败", f"无法读取该图片文件：\n{exc}")
            return

        self._analysis_epoch += 1
        try:
            source_entry = self.session_history.save_source_image(qimg, Path(file_path).name)
        except Exception as exc:
            self.show_toast(f"原图未能加入历史记录：{exc}", "error")
            self._active_history_path = file_path
        else:
            self._active_history_path = source_entry.image_path
        self.history_panel.set_batch_entries([])
        self._edit_mode = EditMode.INPAINT
        self.canvas.set_tool(CanvasTool.SELECT_PAN)
        self.canvas.load_image(qimg, reset_original=True, clear_mask=True, clear_bboxes=True)
        self.undo_stack.reset(self._capture_snapshot(f"加载图片 {Path(file_path).name}"))
        self.history_panel.set_entries(self.session_history.entries, self._active_history_path)
        self._sync_all_ui_state()
        self.show_toast(f"已加载图片：{Path(file_path).name} ({qimg.width()}×{qimg.height()})", "success")

    def on_clear_canvas(self) -> None:
        self._analysis_epoch += 1
        self._active_history_path = ""
        self.history_panel.set_batch_entries([])
        self._edit_mode = EditMode.TEXT_TO_IMAGE
        self.canvas.set_tool(CanvasTool.SELECT_PAN)
        self.canvas.clear_canvas()
        self.undo_stack.reset(self._capture_snapshot("清空画布"))
        self.history_panel.set_entries(self.session_history.entries, "")
        self._sync_all_ui_state()
        self.show_toast("画布已清空，已切换为文生图模式", "info")

    def on_export_image(self) -> None:
        if not self.canvas.has_image or self.canvas.base_image is None:
            return
        target_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "导出图片",
            "nano_banana_3_export.png",
            "PNG 高清无损 (*.png);;JPEG 高压缩 (*.jpg *.jpeg);;WEBP 图片 (*.webp)",
        )
        if not target_path:
            return
        fmt = "PNG"
        lower = target_path.lower()
        if lower.endswith((".jpg", ".jpeg")) or "JPEG" in selected_filter:
            fmt = "JPEG"
        elif lower.endswith(".webp") or "WEBP" in selected_filter:
            fmt = "WEBP"

        ok = self.canvas.base_image.save(target_path, fmt, 95)
        if ok:
            self.show_toast(f"已成功导出到：{target_path}", "success")
        else:
            QMessageBox.warning(self, "导出失败", f"无法保存到指定路径：\n{target_path}")

    # ---------- 撤销、重做与工具操作 ----------

    def on_undo(self) -> None:
        snap = self.undo_stack.undo()
        if snap is None:
            return
        self._edit_mode = snap.mode
        self.canvas.restore_state(
            snap.base_image,
            snap.original_image,
            snap.mask_image,
            snap.bboxes,
            snap.annotations,
        )
        self._save_active_annotation_history()
        self._sync_all_ui_state()
        self.show_toast("已撤销上一步操作", "info", 1600)

    def on_redo(self) -> None:
        snap = self.undo_stack.redo()
        if snap is None:
            return
        self._edit_mode = snap.mode
        self.canvas.restore_state(
            snap.base_image,
            snap.original_image,
            snap.mask_image,
            snap.bboxes,
            snap.annotations,
        )
        self._save_active_annotation_history()
        self._sync_all_ui_state()
        self.show_toast("已重做操作", "info", 1600)

    def on_tool_selected(self, tool: CanvasTool) -> None:
        if not self.canvas.has_image and tool != CanvasTool.SELECT_PAN:
            self.show_toast("请先打开图片或生成一张图后再使用画笔工具", "warn")
            self.left_toolbar.sync_canvas_tool(CanvasTool.SELECT_PAN)
            return
        if tool != CanvasTool.SELECT_PAN:
            self.canvas.clear_region_selection()
        if tool == CanvasTool.ANNOTATE:
            self._edit_mode = EditMode.IMAGE_TO_IMAGE
        self.canvas.set_tool(tool)
        if tool in (CanvasTool.BRUSH, CanvasTool.ERASER) and self._edit_mode == EditMode.IMAGE_TO_IMAGE:
            self._edit_mode = EditMode.INPAINT
        self._sync_all_ui_state()

    def on_mode_toggled(self, new_mode: EditMode) -> None:
        self.canvas.clear_region_selection()
        self._edit_mode = new_mode
        self._sync_all_ui_state()
        label = "局部重绘模式" if new_mode == EditMode.INPAINT else "全图图生图模式"
        self.show_toast(f"已切换为：{label}", "info", 1800)

    def _on_annotation_created(self, geometry: SpatialAnnotation) -> None:
        if self._pending_annotation_index is not None:
            self.show_toast("请先保存或取消当前标注，再添加下一个。", "warn")
            return
        number = len(self.canvas.annotations) + 1
        annotation = SpatialAnnotation(
            geometry.xmin, geometry.ymin, geometry.xmax, geometry.ymax,
            "新标注", "", shape=geometry.shape, points=geometry.points,
        )
        self.canvas.add_annotation(annotation)
        self._pending_annotation_index = number - 1
        self.annotation_popup.open_editor(number - 1, annotation.name, annotation.description)
        self._edit_mode = EditMode.IMAGE_TO_IMAGE
        self._sync_all_ui_state()
        self.show_toast(f"已添加第 {number} 个位置，直接在浮窗填写名称和要求。", "info", 2200)

    def _on_annotation_selection_changed(self, index: int) -> None:
        self.annotation_popup.set_selected(index >= 0)

    def _on_annotation_geometry_changed(self) -> None:
        if self._pending_annotation_index is not None:
            return
        self.undo_stack.push(self._capture_snapshot("调整空间标注位置或大小"))
        self._save_active_annotation_history()
        self._sync_all_ui_state()

    def _save_active_annotation_history(self) -> None:
        if self._active_history_path:
            self.session_history.update_annotations(self._active_history_path, self.canvas.annotations)

    def on_edit_selected_annotation(self) -> None:
        index = self.canvas.selected_annotation_index
        if index is not None:
            self.on_edit_annotation_requested(index)

    def on_edit_annotation_requested(self, index: int) -> None:
        annotations = self.canvas.annotations
        if not 0 <= index < len(annotations):
            return
        if self._pending_annotation_index is not None and self._pending_annotation_index != index:
            self.show_toast("请先保存或取消当前标注。", "warn")
            return
        current = annotations[index]
        self.canvas.set_tool(CanvasTool.ANNOTATE)
        self.left_toolbar.sync_canvas_tool(CanvasTool.ANNOTATE)
        self.annotation_popup.open_editor(index, current.name, current.description)
        self._sync_all_ui_state()

    def on_save_annotation_edit(self, index: int, name: str, description: str) -> None:
        if not name:
            self.show_toast("物品名称不能为空", "warn")
            return
        annotations = self.canvas.annotations
        if not 0 <= index < len(annotations):
            return
        annotations[index] = SpatialAnnotation(
            annotations[index].xmin, annotations[index].ymin,
            annotations[index].xmax, annotations[index].ymax,
            name, description, shape=annotations[index].shape, points=annotations[index].points,
        )
        self.canvas.set_annotations(annotations)
        self.canvas.select_annotation(index)
        self.undo_stack.push(self._capture_snapshot(f"编辑空间标注：{name}"))
        self._pending_annotation_index = None
        self.annotation_popup.close_editor()
        self._save_active_annotation_history()
        self._sync_all_ui_state()

    def on_annotation_reference_requested(self) -> None:
        if not self.canvas.annotations:
            self.show_toast("请先在画面上绘制一个空间标注，再添加物品参考图。", "warn")
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择物品参考图",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not file_path:
            return
        source_image = QImage(file_path)
        if source_image.isNull():
            self.show_toast("无法读取这张图片，请换一张图片试试。", "error")
            return

        crop_dialog = ImageCropDialog(source_image, self)
        if crop_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        cropped = crop_dialog.cropped_image()
        if cropped.isNull():
            self.show_toast("裁剪区域无效，请重新框选物品。", "warn")
            return
        if max(cropped.width(), cropped.height()) > 800:
            cropped = cropped.scaled(
                800, 800,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        cropped = cropped.convertToFormat(QImage.Format.Format_RGB888)
        ANNOTATION_REFERENCE_DIR.mkdir(parents=True, exist_ok=True)
        target_path = ANNOTATION_REFERENCE_DIR / f"{uuid.uuid4().hex}.jpg"
        if not cropped.save(str(target_path), "JPEG", 84):
            self.show_toast("保存裁剪后的参考图失败。", "error")
            return

        old_path = self._annotation_reference_path
        self._annotation_reference_path = str(target_path)
        self.annotation_popup.set_reference_image(self._annotation_reference_path)
        self._delete_annotation_reference_temp(old_path)
        self.bottom_console.prompt_input.setFocus()
        self.show_toast("参考图已添加；可在下方输入它在标注位置的使用方式。", "success", 2600)

    def _delete_annotation_reference_temp(self, file_path: str) -> None:
        if not file_path:
            return
        try:
            path = Path(file_path).resolve()
            if path.parent == ANNOTATION_REFERENCE_DIR.resolve() and path.suffix.lower() == ".jpg":
                path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _cleanup_annotation_reference_temp_dir() -> None:
        try:
            if ANNOTATION_REFERENCE_DIR.exists():
                for path in ANNOTATION_REFERENCE_DIR.glob("*.jpg"):
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    def on_clear_annotation_reference(self) -> None:
        old_path = self._annotation_reference_path
        self._annotation_reference_path = ""
        self.annotation_popup.set_reference_image("")
        if old_path and self._active_worker is not None and self._active_worker.isRunning():
            self._deferred_annotation_reference_cleanup.add(old_path)
        else:
            self._delete_annotation_reference_temp(old_path)

    def on_cancel_annotation_edit(self, index: int) -> None:
        if self._pending_annotation_index == index:
            annotations = self.canvas.annotations
            if 0 <= index < len(annotations):
                annotations.pop(index)
                self.canvas.set_annotations(annotations)
                self.canvas.select_annotation(None)
            self._pending_annotation_index = None
        self.annotation_popup.close_editor()
        self._save_active_annotation_history()
        self._sync_all_ui_state()

    def on_delete_selected_annotation(self) -> None:
        index = self.canvas.selected_annotation_index
        if index is not None:
            self.on_annotation_delete_requested(index)

    def on_annotation_delete_requested(self, index: int) -> None:
        annotations = self.canvas.annotations
        if not 0 <= index < len(annotations):
            return
        self.canvas.select_annotation(None)
        removed = annotations.pop(index)
        self.canvas.set_annotations(annotations)
        if self._pending_annotation_index == index:
            self._pending_annotation_index = None
        else:
            self.undo_stack.push(self._capture_snapshot(f"移除空间标注：{removed.name}"))
        self.annotation_popup.close_editor()
        self._save_active_annotation_history()
        self._sync_all_ui_state()

    def on_clear_selection(self) -> None:
        self.canvas.clear_selection_and_mask()
        self.undo_stack.push(self._capture_snapshot("清除选区"))
        self._sync_all_ui_state()

    def _on_mask_stroke_finished(self) -> None:
        if self._edit_mode not in (EditMode.INPAINT, EditMode.CUTOUT):
            self._edit_mode = EditMode.INPAINT
        self.undo_stack.push(self._capture_snapshot("画笔涂抹选区"))
        self._sync_all_ui_state()

    def _on_region_clicked(self, box: Optional[BBoxItem]) -> None:
        if self._edit_mode not in (EditMode.INPAINT, EditMode.CUTOUT):
            self._edit_mode = EditMode.INPAINT
        self.undo_stack.push(self._capture_snapshot("点选画面部位"))
        self._sync_all_ui_state()
        if box is not None and box.selected:
            self.bottom_console.apply_selected_region_prompt_hint(box.name)
            self.show_toast(f"已选中部位：【{box.name}】，请在下方输入修改要求", "info", 2400)

    # ---------- 设置弹窗 ----------

    def on_open_settings(self) -> None:
        dlg = SettingsDialog(self.config_manager.config, self)
        if dlg.exec() == SettingsDialog.DialogCode.Accepted:
            updated = dlg.get_config()
            self.config_manager.save(updated)
            self.session_history.set_outputs_dir(updated.outputs_dir)
            self._sync_all_ui_state()
            self.show_toast(f"配置已保存（模型：{updated.model}）", "success")

    def _ensure_api_key_ready(self) -> bool:
        if self.config_manager.config.api_key.strip():
            return True
        self.show_toast("请先配置 API Key 后再调用模型能力", "warn")
        self.on_open_settings()
        return bool(self.config_manager.config.api_key.strip())

    # ---------- 异步 API 执行：画面分析 / 生图修图 / 全图增强 ----------

    def _ensure_idle(self) -> bool:
        if self._active_worker is not None and self._active_worker.isRunning():
            self.show_toast("当前已有任务正在处理中，请稍候或先取消", "warn")
            return False
        return True

    def on_smart_analyze(self, force: bool = False) -> None:
        if not self.canvas.has_image or self.canvas.base_image is None:
            self.show_toast("请先打开或生成一张图片再进行画面分析", "warn")
            return
        if not self._ensure_idle():
            return
        if self.canvas.bboxes and not force:
            self.canvas.set_tool(CanvasTool.SELECT_PAN)
            self._sync_all_ui_state()
            self.show_toast("已加载当前图片的上次分析结果，无需再次调用 AI。点击 ↻ 可重新分析。", "info", 3500)
            return
        if not self._ensure_api_key_ready():
            return

        client = self.client_factory(self.config_manager.config)
        self.bottom_console.set_busy(True, "分析画面中")
        self.show_toast("正在调用 AI 识别画面中的物体与可编辑部位...", "info", 6000)

        worker = ApiTaskWorker(
            client=client,
            task_kind="analyze",
            base_image=self.canvas.base_image,
        )
        self._analysis_request_epoch = self._analysis_epoch
        worker.analyze_succeeded.connect(self._on_analyze_succeeded)
        worker.task_failed.connect(self._on_worker_failed)
        worker.finished.connect(self._on_worker_finished)
        self._active_worker = worker
        worker.start()

    def on_reanalyze(self) -> None:
        """忽略当前画布已缓存的热区，重新请求 AI 分析。"""
        self.on_smart_analyze(force=True)

    def _on_analyze_succeeded(self, items: List[BBoxItem]) -> None:
        if self._analysis_request_epoch != self._analysis_epoch:
            self.show_toast("分析期间画布图片已切换，已忽略旧图片的分析结果。", "warn")
            return
        # 若分析阶段自动探测并匹配到了视觉模型，持久化保存到 config.json
        self.config_manager.save()
        self.canvas.set_bboxes(items)
        self.canvas.set_tool(CanvasTool.SELECT_PAN)
        self.undo_stack.push(self._capture_snapshot("智能分析画面热区"))
        self._sync_all_ui_state()
        used_vision = self.config_manager.config.vision_model or self.config_manager.config.model
        self.show_toast(
            f"识别出 {len(items)} 个部位（模型：{used_vision}）！悬停预览，点击即可选中修改",
            "success",
            5000,
        )

    def on_upscale_requested(self, target_res: str) -> None:
        if not self.canvas.has_image or self.canvas.base_image is None:
            return
        if self._pending_annotation_index is not None or self.annotation_popup.editor_index >= 0:
            self.show_toast("请先保存或取消当前标注，再开始生成。", "warn")
            return
        if not self._ensure_idle() or not self._ensure_api_key_ready():
            return

        params = GenerateParams(
            prompt=self.bottom_console.prompt_input.toPlainText().strip(),
            mode=EditMode.UPSCALE,
            aspect_ratio="原图比例",
            resolution=target_res,
            count=1,
        )
        self._start_generation_worker(params, busy_label=f"增强 {target_res} 中")

    def on_style_picker_clicked(self) -> None:
        if not self.canvas.has_image:
            self.show_toast("请先打开或生成一张图片，再选择风格。", "warn")
            return
        if not self._ensure_idle():
            return
        dialog = StylePickerDialog(self)
        popup_origin = self.viewport_container.mapToGlobal(QPoint(82, 28))
        screen = QApplication.screenAt(popup_origin) or QApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            popup_origin.setX(max(bounds.left(), min(popup_origin.x(), bounds.right() - dialog.width() + 1)))
            popup_origin.setY(max(bounds.top(), min(popup_origin.y(), bounds.bottom() - dialog.height() + 1)))
        dialog.move(popup_origin)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.selected_preset is None:
            return
        preset = dialog.selected_preset
        resolution_text = self.bottom_console.combo_res.currentText().split()[0]
        params = GenerateParams(
            prompt=self.bottom_console.prompt_input.toPlainText().strip(),
            mode=EditMode.IMAGE_TO_IMAGE,
            aspect_ratio=self.bottom_console.combo_ratio.currentText(),
            resolution=resolution_text,
            count=1,
            style_name=preset.name,
            style_prompt=preset.prompt,
            style_image_path="",
        )
        self.on_submit_generation(params)

    def on_prompt_style_requested(self) -> None:
        if not self._ensure_idle():
            return
        dialog = StylePickerDialog(self, PROMPT_STYLE_DIR, "选择生成风格")
        popup_origin = self.viewport_container.mapToGlobal(QPoint(82, 28))
        screen = QApplication.screenAt(popup_origin) or QApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            popup_origin.setX(max(bounds.left(), min(popup_origin.x(), bounds.right() - dialog.width() + 1)))
            popup_origin.setY(max(bounds.top(), min(popup_origin.y(), bounds.bottom() - dialog.height() + 1)))
        dialog.move(popup_origin)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.selected_preset is None:
            return
        preset = dialog.selected_preset
        self.bottom_console.set_prompt_style(preset.name, preset.prompt, preset.image_path)

    def on_camera_angle_requested(self) -> None:
        if not self.canvas.has_image:
            self.show_toast("请先打开或生成一张图片，再设置新视角。", "warn")
            return
        if not self._ensure_idle():
            self.left_toolbar.set_camera_angle_state(self._camera_view_direction, self._camera_view_angle)
            return
        dialog = CameraAngleDialog(
            self,
            direction=self._camera_view_direction or "右侧",
            angle=self._camera_view_angle or 45,
            image=self.canvas.base_image,
            can_clear=bool(self._camera_view_direction and self._camera_view_angle),
        )
        popup_origin = self.viewport_container.mapToGlobal(QPoint(82, 28))
        screen = QApplication.screenAt(popup_origin) or QApplication.primaryScreen()
        if screen is not None:
            bounds = screen.availableGeometry()
            popup_origin.setX(max(bounds.left(), min(popup_origin.x(), bounds.right() - dialog.width() + 1)))
            popup_origin.setY(max(bounds.top(), min(popup_origin.y(), bounds.bottom() - dialog.height() + 1)))
        dialog.move(popup_origin)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if dialog.clear_requested:
                self._camera_view_direction, self._camera_view_angle = "", 0
                self.left_toolbar.set_camera_angle_state()
            else:
                self._camera_view_direction, self._camera_view_angle = dialog.direction, dialog.angle
                self.left_toolbar.set_camera_angle_state(dialog.direction, dialog.angle)
                self.on_submit_generation(self.bottom_console.current_params())
        else:
            self.left_toolbar.set_camera_angle_state(self._camera_view_direction, self._camera_view_angle)

    def on_submit_generation(self, params: GenerateParams) -> None:
        if not self._ensure_idle() or not self._ensure_api_key_ready():
            return

        has_img = self.canvas.has_image
        params.annotation_reference_path = self._annotation_reference_path
        if self._camera_view_direction and self._camera_view_angle:
            params.camera_direction = self._camera_view_direction
            params.camera_angle = self._camera_view_angle
        if has_img and params.camera_direction and params.camera_angle:
            params.mode = EditMode.IMAGE_TO_IMAGE
        if not has_img:
            params.mode = EditMode.TEXT_TO_IMAGE
            if not params.prompt:
                self.show_toast("请输入文生图提示词后再发送", "warn")
                self.bottom_console.prompt_input.setFocus()
                return
        else:
            if self._pending_annotation_index is not None or self.annotation_popup.editor_index >= 0:
                self.show_toast("请先保存或取消当前标注，再开始生成。", "warn")
                return
            if params.mode in (EditMode.IMAGE_TO_IMAGE, EditMode.INPAINT) and self.canvas.annotations:
                params.mode = EditMode.IMAGE_TO_IMAGE
            if (
                params.mode in (EditMode.IMAGE_TO_IMAGE, EditMode.INPAINT)
                and not params.prompt
                and not params.recolor_hex
                and not self.canvas.annotations
                and not params.style_prompt
                and not params.style_name
                and not params.prompt_style_prompt
                and not params.camera_angle
            ):
                self.show_toast("请输入需要修改或重绘的描述提示词", "warn")
                self.bottom_console.prompt_input.setFocus()
                return
            if params.mode == EditMode.INPAINT and not self.canvas.has_mask() and not self.canvas.selected_bboxes:
                # 用户处于局部重绘模式但未涂抹也没点选，平滑降级为全图编辑并提醒
                params.mode = EditMode.IMAGE_TO_IMAGE

        self._save_active_annotation_history()

        busy_text = "拆解抠图中" if params.mode == EditMode.CUTOUT else "AI 生成中"
        self._start_generation_worker(params, busy_label=busy_text)

    def _start_generation_worker(self, params: GenerateParams, busy_label: str) -> None:
        client = self.client_factory(self.config_manager.config)
        self.bottom_console.set_busy(True, busy_label)
        self.show_toast(f"{busy_label}，请耐心等待模型响应...", "info", 8000)

        worker = ApiTaskWorker(
            client=client,
            task_kind="generate",
            base_image=self.canvas.base_image,
            brush_mask=self.canvas.mask_image,
            bboxes=self.canvas.bboxes,
            params=params,
            annotations=self.canvas.annotations,
        )
        worker.status_updated.connect(lambda msg: self.show_toast(msg, "info", 4000))
        worker.generate_succeeded.connect(self._on_generate_succeeded)
        worker.task_failed.connect(self._on_worker_failed)
        worker.finished.connect(self._on_worker_finished)
        self._active_worker = worker
        worker.start()

    def on_cancel_task(self) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.request_cancel()
            self.show_toast("正在中止当前请求...", "warn", 2000)

    def _on_generate_succeeded(self, images: List[QImage], params: GenerateParams) -> None:
        if not images:
            self.show_toast("模型未返回可用图片", "error")
            return

        if params.camera_angle:
            self._camera_view_direction, self._camera_view_angle = "", 0
            self.left_toolbar.set_camera_angle_state()
        if params.annotation_reference_path:
            self.on_clear_annotation_reference()

        saved_entries: List[HistoryEntry] = []
        for idx, img in enumerate(images):
            try:
                entry = self.session_history.save_generated_image(
                    image=img,
                    prompt=params.prompt or ("全图增强放大" if params.mode == EditMode.UPSCALE else "局部抠图"),
                    mode=params.mode.value,
                    aspect_ratio=params.aspect_ratio,
                    resolution=params.resolution,
                    batch_index=idx if len(images) > 1 else 0,
                )
                saved_entries.append(entry)
            except Exception as exc:
                self.show_toast(f"保存本地输出图片失败：{exc}", "error")

        first_img = images[0]
        was_empty = not self.canvas.has_image
        if was_empty:
            self._analysis_epoch += 1
        if saved_entries:
            self._active_history_path = saved_entries[0].image_path

        # 多轮连续修图：新生成结果自动成为下一轮底图，清空上一轮选区与已发送输入框以便下一轮快速点选填入
        self.bottom_console.prompt_input.clear()
        self._edit_mode = EditMode.INPAINT
        self.canvas.load_image(
            first_img,
            reset_original=was_empty,
            clear_mask=True,
            clear_bboxes=was_empty,
            clear_annotations=True,
            auto_fit=True,
        )
        self.undo_stack.push(self._capture_snapshot(f"AI 生成结果 ({params.mode.value})"))
        self.history_panel.set_entries(self.session_history.entries, self._active_history_path)
        self.history_panel.set_batch_entries(saved_entries, self._active_history_path)
        self._sync_all_ui_state()
        self.show_toast(
            f"生成完成！共保存 {len(images)} 张；可在右侧“本轮结果”逐张查看。",
            "success",
            4000,
        )

    def _on_worker_failed(self, err_msg: str) -> None:
        if "取消" in err_msg:
            self.show_toast("已取消本次操作", "warn", 2500)
            return
        # 若自动探测期间更新了 cached_models，先保存避免下次重复请求
        self.config_manager.save()
        first_line = err_msg.splitlines()[0].strip() if err_msg else "未知错误"
        self.show_toast(f"操作失败：{first_line}", "error", 5000)
        self._show_error_dialog(err_msg)

    def _show_error_dialog(self, err_msg: str) -> None:
        """弹出可持久查看、可复制的错误详情窗口，避免长错误提示一闪而过。"""
        dlg = QDialog(self)
        dlg.setWindowTitle("请求或解析异常详情 - Nano Banana 3")
        dlg.setMinimumWidth(520)
        dlg.setMinimumHeight(260)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        title = QLabel("任务未能完成，详细诊断信息如下：")
        title.setStyleSheet(f"color: {PALETTE['danger']}; font-weight: 700; font-size: 13.5px;")
        layout.addWidget(title)

        detail_box = QPlainTextEdit()
        detail_box.setReadOnly(True)
        detail_box.setPlainText(err_msg)
        layout.addWidget(detail_box, 1)

        btn_row = QHBoxLayout()
        btn_copy = QPushButton("复制错误信息")
        btn_copy.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(err_msg),
                self.show_toast("已复制错误信息到剪贴板", "info", 2000),
            )
        )
        btn_row.addWidget(btn_copy)

        if "API 设置" in err_msg or "画面分析模型" in err_msg or "API Key" in err_msg:
            btn_settings = QPushButton("前往 API 设置")
            btn_settings.setProperty("variant", "accent")
            btn_settings.clicked.connect(lambda: (dlg.accept(), self.on_open_settings()))
            btn_row.addWidget(btn_settings)

        btn_row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        dlg.exec()

    def _on_worker_finished(self) -> None:
        self.bottom_console.set_busy(False)
        self._active_worker = None
        for path in self._deferred_annotation_reference_cleanup:
            self._delete_annotation_reference_temp(path)
        self._deferred_annotation_reference_cleanup.clear()
        self._sync_all_ui_state()

    # ---------- 右侧历史记录回溯 ----------

    def on_reuse_history_prompt(self, entry: HistoryEntry) -> None:
        prompt = entry.prompt.strip()
        if not prompt:
            self.show_toast("这条历史记录没有可复用的提示词。", "warn")
            return
        current = self.bottom_console.prompt_input.toPlainText().strip()
        if current:
            answer = QMessageBox.question(
                self,
                "替换当前提示词？",
                "下方输入框已有内容。要用历史记录中的提示词替换吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.bottom_console.prompt_input.setPlainText(prompt)
        cursor = self.bottom_console.prompt_input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.bottom_console.prompt_input.setTextCursor(cursor)
        self.bottom_console.prompt_input.setFocus()
        self.show_toast("提示词已填入下方输入框，可继续修改后生成。", "success", 2200)

    def on_history_entry_selected(self, entry: HistoryEntry) -> None:
        path = Path(entry.image_path)
        if not path.exists():
            self.show_toast("该历史图片文件已被移动或删除", "error")
            return
        try:
            with Image.open(path) as pil_img:
                qimg = pil_to_qimage(pil_img)
        except Exception as exc:
            self.show_toast(f"加载历史版本失败：{exc}", "error")
            return

        self._analysis_epoch += 1
        self._active_history_path = entry.image_path
        self.history_panel.set_batch_current(entry)
        self._edit_mode = EditMode.INPAINT
        restored_tool = CanvasTool.ANNOTATE if entry.annotations else CanvasTool.SELECT_PAN
        self.canvas.set_tool(restored_tool)
        self.left_toolbar.sync_canvas_tool(restored_tool)
        was_empty = not self.canvas.has_image
        self.canvas.load_image(
            qimg,
            reset_original=was_empty,
            clear_mask=True,
            clear_bboxes=True,
            auto_fit=True,
            clear_annotations=True,
        )
        self.canvas.set_annotations(entry.annotations)
        self.undo_stack.push(self._capture_snapshot(f"回溯历史版本 {entry.timestamp}"))
        self.history_panel.set_entries(self.session_history.entries, self._active_history_path)
        self._sync_all_ui_state()
        self.show_toast("已回溯到选定历史版本，可继续涂抹或修改", "info", 2500)

    def on_history_entry_deleted(self, entry_id: str) -> None:
        self.session_history.remove_entry(entry_id)
        self.history_panel.set_entries(self.session_history.entries, self._active_history_path)

    def on_open_outputs_folder(self) -> None:
        out_dir = Path(self.config_manager.config.outputs_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(str(out_dir))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(out_dir)])
        else:
            subprocess.Popen(["xdg-open", str(out_dir)])
