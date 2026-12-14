# -*- coding: utf-8 -*-
"""左侧悬浮垂直工具栏与画笔大小调节浮层。"""

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QLineEdit,
    QPlainTextEdit,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.core.models import CanvasTool, EditMode
from app.ui.theme import PALETTE, make_icon


class BrushSizePopup(QFrame):
    """选中画笔或橡皮擦时紧邻工具栏右侧弹出的笔刷粗细调节条。"""

    brush_size_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BrushPopup")
        self.setFixedSize(210, 48)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        lbl = QLabel("笔刷")
        lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(6, 200)
        self.slider.setValue(36)

        self.val_label = QLabel("36px")
        self.val_label.setFixedWidth(38)
        self.val_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.val_label.setStyleSheet(f"color: {PALETTE['accent']}; font-weight: 600; font-size: 12px;")

        self.slider.valueChanged.connect(self._on_value_changed)

        layout.addWidget(lbl)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.val_label)

    def _on_value_changed(self, value: int) -> None:
        self.val_label.setText(f"{value}px")
        self.brush_size_changed.emit(value)

    def set_value(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.val_label.setText(f"{value}px")
        self.slider.blockSignals(False)


class AnnotationToolPopup(QFrame):
    """空间标注浮动工具框：选择绘制形状，并编辑/删除当前选中标注。"""

    shape_selected = Signal(str)
    edit_requested = Signal()
    delete_requested = Signal()
    save_requested = Signal(int, str, str)
    cancel_edit_requested = Signal(int)
    reference_image_requested = Signal()
    reference_image_clear_requested = Signal()
    moved = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AnnotationToolPopup")
        self.setStyleSheet(
            f"QFrame#AnnotationToolPopup {{ background:rgba(20,23,31,245); border:1px solid {PALETTE['border']}; border-radius:12px; }}"
            f"QToolButton {{ color:{PALETTE['text_primary']}; background:transparent; border:1px solid transparent; border-radius:7px; padding:5px 8px; }}"
            f"QToolButton:checked {{ color:{PALETTE['accent_text']}; background:{PALETTE['accent']}; }}"
            f"QToolButton:hover {{ border-color:{PALETTE['border']}; }}"
            f"QToolButton:disabled {{ color:{PALETTE['text_muted']}; }}"
            f"QToolButton#AnnotationSaveButton {{ color:{PALETTE['accent_text']}; background:{PALETTE['accent']}; border-radius:8px; padding:5px 14px; font-weight:600; }}"
            "QToolButton#AnnotationDeleteButton { color:#FF8B8B; }"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)
        title_bar = QHBoxLayout()
        title_bar.setContentsMargins(2, 0, 2, 0)
        self.drag_handle = QLabel("⠿")
        self.drag_handle.setToolTip("按住拖动标注工具框")
        self.drag_handle.setStyleSheet(f"color:{PALETTE['accent']}; font-size:18px; border:0;")
        self.drag_handle.setCursor(Qt.CursorShape.SizeAllCursor)
        self.drag_handle.installEventFilter(self)
        self.title_label = QLabel("空间标注")
        self.title_label.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12px; font-weight:600; border:0;")
        self.title_label.setCursor(Qt.CursorShape.SizeAllCursor)
        self.title_label.setMinimumWidth(150)
        self.title_label.installEventFilter(self)
        self.close_button = QToolButton()
        self.close_button.setText("×")
        self.close_button.setFixedSize(24, 24)
        self.close_button.clicked.connect(self._cancel_editor)
        title_bar.addWidget(self.drag_handle)
        title_bar.addWidget(self.title_label)
        title_bar.addStretch(1)
        title_bar.addWidget(self.close_button)
        root.addLayout(title_bar)
        self.shape_group = QButtonGroup(self)
        self.shape_group.setExclusive(True)
        shape_row = QHBoxLayout()
        shape_row.setSpacing(4)
        for index, (shape, label) in enumerate((("rect", "矩形"), ("polygon", "多边形"), ("ellipse", "圆形"))):
            button = QToolButton()
            button.setText(label)
            button.setCheckable(True)
            self.shape_group.addButton(button, index)
            shape_row.addWidget(button)
            button.clicked.connect(lambda checked=False, value=shape: self.shape_selected.emit(value))
            if index == 0:
                button.setChecked(True)
        root.addLayout(shape_row)
        self.hint = QLabel("拖动绘制；点击已有标注编辑，拖动可移动/缩放")
        self.hint.setStyleSheet(f"color:{PALETTE['text_secondary']}; font-size:10px; border:0; padding:0 2px;")
        root.addWidget(self.hint)
        action_row = QHBoxLayout()
        self.edit_button = QToolButton()
        self.edit_button.setText("编辑文字")
        self.action_delete_button = QToolButton()
        self.action_delete_button.setText("删除")
        self.edit_button.setEnabled(False)
        self.action_delete_button.setEnabled(False)
        self.edit_button.clicked.connect(self.edit_requested)
        self.action_delete_button.clicked.connect(self.delete_requested)
        action_row.addWidget(self.edit_button)
        action_row.addWidget(self.action_delete_button)
        action_row.addStretch(1)
        root.addLayout(action_row)
        self.editor_panel = QWidget()
        editor_layout = QVBoxLayout(self.editor_panel)
        editor_layout.setContentsMargins(0, 3, 0, 0)
        editor_layout.setSpacing(6)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("物品名称，例如：鞋柜")
        self.name_edit.setFixedHeight(32)
        self.name_edit.setStyleSheet(
            f"QLineEdit {{ color:{PALETTE['text_primary']}; background:rgba(255,255,255,8); border:1px solid {PALETTE['border']}; border-radius:8px; padding:0 9px; }}"
        )
        self.description_edit = QPlainTextEdit()
        self.description_edit.setPlaceholderText("颜色、材质、尺寸或摆放要求…")
        self.description_edit.setFixedHeight(74)
        self.description_edit.setStyleSheet(
            f"QPlainTextEdit {{ color:{PALETTE['text_primary']}; background:rgba(255,255,255,8); border:1px solid {PALETTE['border']}; border-radius:8px; padding:7px; }}"
        )
        editor_layout.addWidget(self.name_edit)
        editor_layout.addWidget(self.description_edit)
        reference_row = QHBoxLayout()
        reference_row.setSpacing(6)
        self.reference_image_button = QToolButton()
        self.reference_image_button.setText("上传并裁剪参考图")
        self.reference_image_button.setToolTip("裁剪物品参考图，供 AI 设计此标注位置")
        self.reference_image_button.clicked.connect(self.reference_image_requested)
        self.reference_image_preview = QLabel()
        self.reference_image_preview.setFixedSize(34, 34)
        self.reference_image_preview.setScaledContents(True)
        self.reference_image_preview.setStyleSheet(f"background:rgba(255,255,255,8); border:1px solid {PALETTE['border']}; border-radius:6px;")
        self.reference_image_preview.setVisible(False)
        self.reference_image_name = QLabel("")
        self.reference_image_name.setStyleSheet(f"color:{PALETTE['text_secondary']}; font-size:10px; border:0;")
        self.reference_image_name.setMaximumWidth(150)
        self.reference_image_name.setVisible(False)
        self.reference_image_clear = QToolButton()
        self.reference_image_clear.setText("移除")
        self.reference_image_clear.setVisible(False)
        self.reference_image_clear.clicked.connect(self.reference_image_clear_requested)
        reference_row.addWidget(self.reference_image_button)
        reference_row.addWidget(self.reference_image_preview)
        reference_row.addWidget(self.reference_image_name, 1)
        reference_row.addWidget(self.reference_image_clear)
        editor_layout.addLayout(reference_row)
        editor_actions = QHBoxLayout()
        self.save_button = QToolButton()
        self.save_button.setText("保存")
        self.save_button.setObjectName("AnnotationSaveButton")
        self.editor_delete_button = QToolButton()
        self.editor_delete_button.setText("删除此标注")
        self.editor_delete_button.setObjectName("AnnotationDeleteButton")
        self.save_button.clicked.connect(self._save_editor)
        self.editor_delete_button.clicked.connect(self.delete_requested)
        editor_actions.addWidget(self.save_button)
        editor_actions.addWidget(self.editor_delete_button)
        editor_actions.addStretch(1)
        editor_layout.addLayout(editor_actions)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(6)
        self.editor_panel.setVisible(False)
        root.addWidget(self.editor_panel)
        self.editor_index = -1
        self._drag_global = None
        self._drag_origin = QPoint()
        self.setFixedWidth(292)
        self.adjustSize()

    def set_selected(self, selected: bool) -> None:
        self.edit_button.setEnabled(selected)
        self.action_delete_button.setEnabled(selected)

    def set_reference_image(self, path: str) -> None:
        from pathlib import Path
        from PySide6.QtGui import QPixmap

        has_image = bool(path)
        self.reference_image_button.setText("更换参考图" if has_image else "上传并裁剪参考图")
        self.reference_image_preview.setPixmap(QPixmap(path) if has_image else QPixmap())
        self.reference_image_preview.setVisible(has_image)
        self.reference_image_name.setText(Path(path).name if has_image else "")
        self.reference_image_name.setToolTip(path)
        self.reference_image_name.setVisible(has_image)
        self.reference_image_clear.setVisible(has_image)
        self.adjustSize()

    def open_editor(self, index: int, name: str, description: str) -> None:
        self.editor_index = index
        self.title_label.setText(f"编辑标注 · {name or '新标注'}")
        self.name_edit.setText(name)
        self.description_edit.setPlainText(description)
        self.editor_panel.setVisible(True)
        self.edit_button.setVisible(False)
        self.action_delete_button.setVisible(False)
        self.adjustSize()
        self.raise_()

    def close_editor(self) -> None:
        self.editor_panel.setVisible(False)
        self.edit_button.setVisible(True)
        self.action_delete_button.setVisible(True)
        self.editor_index = -1
        self.title_label.setText("空间标注")
        self.adjustSize()

    def _save_editor(self) -> None:
        if self.editor_index >= 0:
            self.save_requested.emit(
                self.editor_index,
                self.name_edit.text().strip(),
                self.description_edit.toPlainText().strip(),
            )

    def _cancel_editor(self) -> None:
        if self.editor_index >= 0:
            self.cancel_edit_requested.emit(self.editor_index)
        else:
            self.close_editor()

    def eventFilter(self, watched, event) -> bool:
        if watched in (self.title_label, self.drag_handle):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_global = event.globalPosition().toPoint()
                self._drag_origin = self.pos()
                return True
            if event.type() == QEvent.Type.MouseMove and self._drag_global is not None:
                delta = event.globalPosition().toPoint() - self._drag_global
                target = self._drag_origin + delta
                bounds = self.parentWidget().rect()
                target.setX(max(0, min(bounds.width() - self.width(), target.x())))
                target.setY(max(0, min(bounds.height() - self.height(), target.y())))
                old_geometry = self.geometry()
                self.move(target)
                dirty = old_geometry.united(self.geometry()).adjusted(-8, -8, 8, 8)
                self.parentWidget().update(dirty)
                self.moved.emit()
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and self._drag_global is not None:
                self._drag_global = None
                return True
        return super().eventFilter(watched, event)


class LeftToolbar(QFrame):
    """左侧悬浮垂直工具栏：画笔、智能点选、标注、风格、视角与放大工具。"""

    tool_selected = Signal(object)            # CanvasTool
    smart_analyze_clicked = Signal()
    reanalyze_clicked = Signal()
    mode_toggled = Signal(object)             # EditMode (INPAINT <-> IMAGE_TO_IMAGE)
    upscale_requested = Signal(str)           # "2K" | "4K"
    clear_mask_clicked = Signal()
    style_clicked = Signal()
    camera_angle_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("class", "FloatingPanel")
        self.setObjectName("LeftToolbar")
        self.setStyleSheet(
            f"""
            QFrame#LeftToolbar {{
                background-color: rgba(20, 23, 31, 240);
                border: 1px solid {PALETTE['border']};
                border-radius: 16px;
            }}
            """
        )

        self._current_edit_mode = EditMode.INPAINT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 10, 7, 10)
        layout.setSpacing(6)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)

        # 0. 选择与平移 / 点击热区
        self.btn_select = self._make_tool_btn(
            "cursor", "选择 / 移动与点击部位 (V)", checkable=True
        )
        # 1. 画笔局部涂抹
        self.btn_brush = self._make_tool_btn(
            "brush", "工具 1：画笔局部涂抹 (B) — 涂抹半透明高亮选区", checkable=True
        )
        # 辅助：选区橡皮擦
        self.btn_eraser = self._make_tool_btn(
            "eraser", "选区橡皮擦 (E) — 擦除多余涂抹区域", checkable=True
        )

        self._tool_group.addButton(self.btn_select, 0)
        self._tool_group.addButton(self.btn_brush, 1)
        self._tool_group.addButton(self.btn_eraser, 2)
        self.btn_select.setChecked(True)

        self.btn_select.clicked.connect(lambda: self.tool_selected.emit(CanvasTool.SELECT_PAN))
        self.btn_brush.clicked.connect(lambda: self.tool_selected.emit(CanvasTool.BRUSH))
        self.btn_eraser.clicked.connect(lambda: self.tool_selected.emit(CanvasTool.ERASER))

        # 分割线
        sep1 = self._make_separator()

        # 2. 智能分析与点选部位
        self.btn_analyze = self._make_tool_btn(
            "analyze", "工具 2：智能分析与点选部位 — 自动识别画面物体热区", checkable=False
        )
        self.btn_analyze.clicked.connect(self.smart_analyze_clicked)
        self.btn_reanalyze = QToolButton()
        self.btn_reanalyze.setText("↻")
        self.btn_reanalyze.setFixedSize(40, 24)
        self.btn_reanalyze.setToolTip("重新分析画面（会再次调用 AI）")
        self.btn_reanalyze.setStyleSheet(
            f"QToolButton {{ color:{PALETTE['text_secondary']}; border:0; font-size:20px; }}"
            f"QToolButton:hover {{ color:{PALETTE['accent']}; }}"
        )
        self.btn_reanalyze.clicked.connect(self.reanalyze_clicked)

        self.btn_annotate = self._make_tool_btn(
            "annotate", "空间标注：矩形、圆形或多边形标记位置；可移动、缩放、编辑和删除", checkable=True
        )
        self._tool_group.addButton(self.btn_annotate, 3)
        self.btn_annotate.clicked.connect(lambda: self.tool_selected.emit(CanvasTool.ANNOTATE))

        self.btn_style = self._make_tool_btn(
            "style", "风格转换：选择风格预设并应用到当前图片", checkable=False
        )
        self.btn_style.clicked.connect(self.style_clicked)

        self.btn_camera_angle = self._make_tool_btn(
            "camera_angle", "改变视角：设置左右机位角度（25° / 45° / 70°）", checkable=True
        )
        self.btn_camera_angle.clicked.connect(self.camera_angle_clicked)

        # 3. 图生图 / 局部重绘模式切换
        self.btn_mode_switch = self._make_tool_btn(
            "mode_switch", "工具 3：切换 图生图 / 局部重绘 模式", checkable=True
        )
        self.btn_mode_switch.setChecked(True)
        self.btn_mode_switch.clicked.connect(self._on_mode_btn_clicked)

        # 4. 全图增强 / 细节放大 (Upscale 2K/4K)
        self.btn_upscale = self._make_tool_btn(
            "upscale", "工具 4：全图增强 / 细节放大 (2K / 4K)", checkable=False
        )
        self.btn_upscale.clicked.connect(self._show_upscale_menu)

        sep2 = self._make_separator()

        # 清除画笔蒙版与选区
        self.btn_clear_mask = self._make_tool_btn(
            "broom", "清除画笔涂抹与点选部位选区", checkable=False
        )
        self.btn_clear_mask.clicked.connect(self.clear_mask_clicked)

        for w in (
            self.btn_select,
            self.btn_brush,
            self.btn_eraser,
            sep1,
            self.btn_analyze,
            self.btn_reanalyze,
            self.btn_annotate,
            self.btn_style,
            self.btn_mode_switch,
            self.btn_camera_angle,
            self.btn_upscale,
            sep2,
            self.btn_clear_mask,
        ):
            layout.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)

        self.adjustSize()

    def _make_tool_btn(self, icon_name: str, tooltip: str, checkable: bool) -> QToolButton:
        btn = QToolButton()
        btn.setIcon(make_icon(icon_name, PALETTE["text_primary"], 20))
        btn.setIconSize(QSize(20, 20))
        btn.setFixedSize(40, 40)
        btn.setCheckable(checkable)
        btn.setToolTip(tooltip)
        return btn

    def _make_separator(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(26, 1)
        line.setStyleSheet(f"background-color: {PALETTE['border']};")
        return line

    def _on_mode_btn_clicked(self) -> None:
        if self._current_edit_mode == EditMode.IMAGE_TO_IMAGE:
            self._current_edit_mode = EditMode.INPAINT
        else:
            self._current_edit_mode = EditMode.IMAGE_TO_IMAGE
        self.sync_edit_mode(self._current_edit_mode)
        self.mode_toggled.emit(self._current_edit_mode)

    def _show_upscale_menu(self) -> None:
        menu = QMenu(self)
        act_2k = menu.addAction("全图增强放大 · 2K 高清")
        act_4k = menu.addAction("全图增强放大 · 4K 超清")
        pos = self.btn_upscale.mapToGlobal(self.btn_upscale.rect().topRight())
        chosen = menu.exec(pos)
        if chosen == act_2k:
            self.upscale_requested.emit("2K")
        elif chosen == act_4k:
            self.upscale_requested.emit("4K")

    def sync_canvas_tool(self, tool: CanvasTool) -> None:
        if tool == CanvasTool.SELECT_PAN:
            self.btn_select.setChecked(True)
        elif tool == CanvasTool.BRUSH:
            self.btn_brush.setChecked(True)
        elif tool == CanvasTool.ERASER:
            self.btn_eraser.setChecked(True)
        elif tool == CanvasTool.ANNOTATE:
            self.btn_annotate.setChecked(True)

    def sync_edit_mode(self, mode: EditMode) -> None:
        """同步显示当前图像编辑模式图标与提示文案。"""
        self._current_edit_mode = mode
        if mode == EditMode.CUTOUT:
            self.btn_mode_switch.setChecked(False)
        elif mode == EditMode.INPAINT:
            self.btn_mode_switch.setChecked(True)
            self.btn_mode_switch.setToolTip("当前：局部重绘模式（点击切换为 全图图生图）")
        elif mode == EditMode.IMAGE_TO_IMAGE:
            self.btn_mode_switch.setChecked(False)
            self.btn_mode_switch.setToolTip("当前：全图图生图模式（点击切换为 局部重绘）")

    def set_has_image(self, has_image: bool) -> None:
        """无底图时禁用仅针对已有图片的工具按钮，避免误操作。"""
        for btn in (
            self.btn_brush,
            self.btn_eraser,
            self.btn_analyze,
            self.btn_reanalyze,
            self.btn_annotate,
            self.btn_style,
            self.btn_camera_angle,
            self.btn_mode_switch,
            self.btn_upscale,
            self.btn_clear_mask,
        ):
            btn.setEnabled(has_image)

    def set_camera_angle_state(self, direction: str = "", angle: int = 0) -> None:
        active = direction in ("左侧", "右侧") and angle in (25, 45, 70)
        self.btn_camera_angle.setChecked(active)
        self.btn_camera_angle.setToolTip(
            f"当前视角：{direction} {angle}°。点击可调整或清除" if active
            else "改变视角：设置左右机位角度（25° / 45° / 70°）"
        )
