# -*- coding: utf-8 -*-
"""底部悬浮胶囊指令控制台：多行输入、选中部位胶囊、快捷参数与生成状态动画。"""

from typing import List

from PySide6.QtCore import QTimer, Qt, Signal, QSize
from PySide6.QtGui import QKeyEvent, QIcon
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.models import BBoxItem, CanvasTool, EditMode, GenerateParams
from app.ui.widgets.color_picker import ColorPickerDialog
from app.ui.theme import PALETTE, make_icon


class PromptTextEdit(QPlainTextEdit):
    """支持 Enter 发送、Shift+Enter 换行的自适应高度多行输入框。"""

    submit_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PromptInput")
        self.setPlaceholderText("描述要进行的修改，或输入文生图提示词...（Enter 发送，Shift+Enter 换行）")
        self.setMinimumHeight(38)
        self.setMaximumHeight(96)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.textChanged.connect(self._adjust_height)
        self._adjust_height()

    def _adjust_height(self) -> None:
        doc_h = self.document().size().height()
        target = int(max(38, min(96, doc_h * 20 + 14)))
        self.setFixedHeight(target)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
            else:
                event.accept()
                self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class BottomConsole(QFrame):
    """底部胶囊悬浮指令控制台。"""

    submit_clicked = Signal(object)  # GenerateParams
    cancel_clicked = Signal()
    clear_selection_requested = Signal()
    prompt_style_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BottomConsole")

        self._mode: EditMode = EditMode.TEXT_TO_IMAGE
        self._selected_region_name: str = ""
        self._has_brush_mask: bool = False
        self._selected_box: BBoxItem | None = None
        self._recolor_hex: str = ""
        self._recolor_name: str = ""
        self._prompt_style_name: str = ""
        self._prompt_style_prompt: str = ""
        self._prompt_style_image: str = ""
        self._color_buttons: List[QPushButton] = []
        self._custom_color_button: QPushButton | None = None
        self._is_busy: bool = False
        self._dot_step: int = 0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(400)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        root = QVBoxLayout(self)
        self._console_layout = root
        root.setContentsMargins(16, 10, 14, 10)
        root.setSpacing(6)

        # 顶部上下文提示微条（展示选中部位/涂抹状态与模式标签）
        self.context_bar = QHBoxLayout()
        self.context_bar.setContentsMargins(2, 0, 2, 0)
        self.context_bar.setSpacing(8)

        self.mode_badge = QLabel("文生图")
        self.mode_badge.setStyleSheet(
            f"""
            background-color: rgba(245, 196, 81, 0.16);
            color: {PALETTE['accent']};
            border: 1px solid rgba(245, 196, 81, 0.45);
            border-radius: 9px;
            padding: 2px 8px;
            font-size: 11px;
            font-weight: 600;
            """
        )

        self.target_badge = QLabel("")
        self.target_badge.setVisible(False)
        self.target_badge.setStyleSheet(
            f"""
            background-color: rgba(88, 166, 255, 0.16);
            color: #79C0FF;
            border: 1px solid rgba(88, 166, 255, 0.45);
            border-radius: 9px;
            padding: 2px 8px;
            font-size: 11px;
            """
        )

        self.btn_clear_target = QPushButton("清除选区")
        self.btn_clear_target.setVisible(False)
        self.btn_clear_target.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                border: none;
                color: {PALETTE['text_secondary']};
                font-size: 11px;
                padding: 1px 4px;
            }}
            QPushButton:hover {{ color: {PALETTE['danger']}; }}
            """
        )
        self.btn_clear_target.clicked.connect(self.clear_selection_requested)

        self.busy_progress = QProgressBar()
        self.busy_progress.setRange(0, 0)  # 无限滚动呼吸条
        self.busy_progress.setFixedHeight(3)
        self.busy_progress.setTextVisible(False)
        self.busy_progress.setVisible(False)
        self.busy_progress.setStyleSheet(
            f"""
            QProgressBar {{
                background-color: {PALETTE['bg_input']};
                border: none;
                border-radius: 1px;
            }}
            QProgressBar::chunk {{
                background-color: {PALETTE['accent']};
                border-radius: 1px;
            }}
            """
        )

        self.context_bar.addWidget(self.mode_badge)
        self.context_bar.addWidget(self.target_badge)
        self.context_bar.addWidget(self.btn_clear_target)
        self.context_bar.addStretch(1)
        root.addLayout(self.context_bar)

        self.recolor_panel = QWidget()
        recolor_layout = QVBoxLayout(self.recolor_panel)
        recolor_layout.setContentsMargins(2, 2, 2, 2)
        recolor_layout.setSpacing(7)
        recolor_label = QLabel("重新着色")
        recolor_label.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        recolor_layout.addWidget(recolor_label)
        self.recolor_row = QHBoxLayout()
        self.recolor_row.setContentsMargins(0, 0, 0, 0)
        self.recolor_row.setSpacing(12)
        recolor_layout.addLayout(self.recolor_row)
        self.recolor_panel.setVisible(False)
        root.addWidget(self.recolor_panel)

        self.prompt_label = QLabel("输入修改内容")
        self.prompt_label.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        self.prompt_label.setVisible(False)
        root.addWidget(self.prompt_label)

        # 中央输入行
        self.prompt_input = PromptTextEdit()
        self.prompt_input.submit_requested.connect(self._emit_submit)
        root.addWidget(self.prompt_input)

        self.btn_prompt_style = QPushButton("选择风格")
        self.btn_prompt_style.setProperty("pill", "true")
        self.btn_prompt_style.setToolTip("从独立的风格提示词库中选择一种风格")
        self.btn_prompt_style.clicked.connect(self.prompt_style_requested)
        self.btn_clear_prompt_style = QPushButton("清除")
        self.btn_clear_prompt_style.setVisible(False)
        self.btn_clear_prompt_style.setStyleSheet("QPushButton { background:transparent; border:0; color:#9a9a9a; }")
        self.btn_clear_prompt_style.clicked.connect(self.clear_prompt_style)

        # 底部参数胶囊与发送按钮行
        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(2, 2, 0, 0)
        bottom_row.setSpacing(8)

        self.combo_ratio = self._make_pill_combo(
            ["1:1", "16:9", "9:16", "4:3", "3:4", "原图比例"],
            "输出画面比例",
        )
        self.combo_res = self._make_pill_combo(
            ["1K 调试", "2K 高清", "4K 超清"],
            "输出分辨率规格",
        )
        self.combo_count = self._make_pill_combo(
            ["1 张", "2 张", "3 张", "4 张"],
            "单次生成图片数量",
        )

        self.btn_send = QPushButton("生成")
        self.btn_send.setProperty("variant", "accent")
        self.btn_send.setIcon(make_icon("send", PALETTE["accent_text"], 16))
        self.btn_send.setMinimumWidth(92)
        self.btn_send.setFixedHeight(34)
        self.btn_send.clicked.connect(self._emit_submit)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setProperty("variant", "danger")
        self.btn_cancel.setFixedHeight(34)
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self.cancel_clicked)

        bottom_row.addWidget(self.combo_ratio)
        bottom_row.addWidget(self.combo_res)
        bottom_row.addWidget(self.combo_count)
        bottom_row.addWidget(self.btn_prompt_style)
        bottom_row.addWidget(self.btn_clear_prompt_style)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.btn_cancel)
        bottom_row.addWidget(self.btn_send)

        root.addLayout(bottom_row)
        root.addWidget(self.busy_progress)

    def _make_pill_combo(self, items: List[str], tooltip: str) -> QComboBox:
        combo = QComboBox()
        combo.setProperty("pill", "true")
        combo.addItems(items)
        combo.setToolTip(tooltip)
        return combo

    def set_image_ratio_default(self) -> None:
        """切换到新图片时默认按原图比例生成；用户随后仍可手动选择其他比例。"""
        self.combo_ratio.setCurrentText("原图比例")

    def set_context_state(
        self,
        mode: EditMode,
        selected_bboxes: List[BBoxItem],
        has_brush_mask: bool,
        canvas_tool: CanvasTool = CanvasTool.SELECT_PAN,
        has_annotations: bool = False,
    ) -> None:
        """同步显示当前工作模式与已选部位/涂抹标记。"""
        self._mode = mode
        if has_annotations:
            self.prompt_input.setPlaceholderText("描述参考图中的物品如何用于标注位置…（Enter 发送，Shift+Enter 换行）")
        else:
            self.prompt_input.setPlaceholderText("描述要进行的修改，或输入文生图提示词...（Enter 发送，Shift+Enter 换行）")
        self._has_brush_mask = has_brush_mask
        names = [b.name for b in selected_bboxes if b.selected]
        self._selected_region_name = "、".join(names)
        selected_box = next((b for b in selected_bboxes if b.selected), None)
        editor_mode = selected_box is not None and mode == EditMode.INPAINT
        if selected_box is not self._selected_box and (
            selected_box is None or self._selected_box is None or selected_box.name != self._selected_box.name
        ):
            self._recolor_hex = ""
            self._recolor_name = ""
        self._selected_box = selected_box
        self.recolor_panel.setVisible(editor_mode)
        self.prompt_label.setVisible(editor_mode)
        if canvas_tool == CanvasTool.ANNOTATE:
            placeholder = "可选：补充整体风格、色调或房间要求..."
        elif editor_mode:
            placeholder = "描述修改内容，例如：把柜门改为无拉手设计..."
        else:
            placeholder = "描述要进行的修改，或输入文生图提示词...（Enter 发送，Shift+Enter 换行）"
        self.prompt_input.setPlaceholderText(placeholder)
        for widget in (self.combo_ratio, self.combo_res, self.combo_count):
            widget.setVisible(not editor_mode)
        self._refresh_color_choices(selected_box)
        self._console_layout.invalidate()
        self._console_layout.activate()
        self.updateGeometry()

        mode_names = {
            EditMode.TEXT_TO_IMAGE: "文生图",
            EditMode.IMAGE_TO_IMAGE: "全图图生图",
            EditMode.INPAINT: "局部重绘",
            EditMode.CUTOUT: "拆解 / 抠图",
            EditMode.UPSCALE: "全图增强放大",
        }
        self.mode_badge.setText(mode_names.get(mode, "创作模式"))

        parts: List[str] = []
        if names:
            parts.append(self._selected_region_name if editor_mode else f"点选部位: {self._selected_region_name}")
        if has_brush_mask:
            parts.append("画笔涂抹选区")
        if parts:
            self.target_badge.setText(" · ".join(parts))
            self.target_badge.setVisible(True)
            self.btn_clear_target.setVisible(True)
        else:
            self.target_badge.setVisible(False)
            self.btn_clear_target.setVisible(False)

        if not self._is_busy:
            self.btn_send.setText("生成" if mode == EditMode.TEXT_TO_IMAGE else "执行")

    @property
    def region_editor_visible(self) -> bool:
        return self._selected_box is not None and self._mode == EditMode.INPAINT

    def _refresh_color_choices(self, box: BBoxItem | None) -> None:
        while self.recolor_row.count():
            item = self.recolor_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._color_buttons.clear()
        if box is None:
            return
        colors = []
        for value in box.dominant_colors:
            color = QColor(value)
            if color.isValid() and color.name().lower() not in [c.lower() for c in colors]:
                colors.append(color.name())
        while len(colors) < 2:
            colors.append("#D8D4C9" if not colors else "#BDB8AD")
        for color_hex in colors[:2]:
            button = QPushButton()
            button.setFixedSize(42, 42)
            button.setCheckable(True)
            button.setToolTip(f"使用颜色 {color_hex}")
            button.setStyleSheet(
                f"QPushButton {{ background: {color_hex}; border: 1px solid rgba(255,255,255,100); border-radius: 18px; }}"
                "QPushButton:checked { border: 3px solid white; }"
            )
            button.clicked.connect(lambda checked=False, c=color_hex: self._select_recolor(c, f"色值 {c}"))
            button.setChecked(self._recolor_hex.lower() == color_hex.lower())
            self.recolor_row.addWidget(button)
            self._color_buttons.append(button)
        picker = QPushButton()
        picker.setFixedSize(42, 42)
        picker.setCheckable(True)
        picker.setToolTip("选择自定义颜色")
        picker.setStyleSheet(
            "QPushButton { border: 1px solid rgba(255,255,255,120); border-radius: 21px;"
            " background: qconicalgradient(cx:0.5, cy:0.5, angle:0, stop:0 red, stop:0.17 yellow,"
            " stop:0.34 lime, stop:0.51 cyan, stop:0.68 blue, stop:0.85 magenta, stop:1 red); }"
        )
        picker.clicked.connect(self._choose_custom_color)
        self.recolor_row.addWidget(picker)
        self._custom_color_button = picker
        self.recolor_row.addStretch(1)
        self.recolor_panel.updateGeometry()

    def _select_recolor(self, color_hex: str, label: str) -> None:
        self._recolor_hex = color_hex
        self._recolor_name = label
        matched_swatch = False
        for button in self._color_buttons:
            matched = button.toolTip().lower() == f"使用颜色 {color_hex}".lower()
            button.setChecked(matched)
            matched_swatch = matched_swatch or matched
        if self._custom_color_button is not None:
            self._custom_color_button.setChecked(not matched_swatch)

    def _choose_custom_color(self) -> None:
        initial = QColor(self._recolor_hex) if self._recolor_hex else QColor("#ffffff")
        dialog = ColorPickerDialog(initial, self)
        if dialog.exec() == ColorPickerDialog.DialogCode.Accepted:
            color = dialog.selected_color()
            self._select_recolor(color.name(), f"色值 {color.name()}")

    def apply_selected_region_prompt_hint(self, region_name: str) -> None:
        """
        用户点击画面部位热区时，若输入框为空或仅为旧部位模板，则自动预填修改提示方便直接补充；
        若用户已输入自定义内容，则仅聚焦输入框而不覆盖用户文本。
        """
        current = self.prompt_input.toPlainText().strip()
        if not current or current.startswith("将【") and current.endswith("】修改为："):
            self.prompt_input.setPlainText(f"将【{region_name}】修改为：")
        cursor = self.prompt_input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.prompt_input.setTextCursor(cursor)
        self.prompt_input.setFocus()

    def set_busy(self, busy: bool, status_label: str = "生成中") -> None:
        """切换任务运行中的加载动画与按钮可用状态。"""
        self._is_busy = busy
        self.busy_progress.setVisible(busy)
        self.btn_cancel.setVisible(busy)
        self.btn_send.setEnabled(not busy)
        self.prompt_input.setReadOnly(busy)

        if busy:
            self._busy_base_label = status_label
            self._dot_step = 0
            self.btn_send.setText(status_label)
            self._anim_timer.start()
        else:
            self._anim_timer.stop()
            self.btn_send.setText("生成" if self._mode == EditMode.TEXT_TO_IMAGE else "执行")

    def _on_anim_tick(self) -> None:
        self._dot_step = (self._dot_step + 1) % 4
        dots = "." * self._dot_step
        self.btn_send.setText(f"{getattr(self, '_busy_base_label', '处理中')}{dots}")

    def current_resolution(self) -> str:
        raw = self.combo_res.currentText()
        if raw.startswith("2K"):
            return "2K"
        if raw.startswith("4K"):
            return "4K"
        return "1K"

    def current_params(self) -> GenerateParams:
        count_val = self.combo_count.currentIndex() + 1
        return GenerateParams(
            prompt=self.prompt_input.toPlainText().strip(),
            mode=self._mode,
            aspect_ratio=self.combo_ratio.currentText(),
            resolution=self.current_resolution(),
            count=max(1, min(4, count_val)),
            selected_region_name=self._selected_region_name,
            recolor_hex=self._recolor_hex,
            recolor_name=self._recolor_name,
            prompt_style_name=self._prompt_style_name,
            prompt_style_prompt=self._prompt_style_prompt,
        )

    def set_prompt_style(self, name: str, prompt: str, image_path: str = "") -> None:
        self._prompt_style_name = name
        self._prompt_style_prompt = prompt
        self._prompt_style_image = image_path
        self.btn_prompt_style.setText(name or "选择风格")
        self.btn_prompt_style.setIcon(QIcon(image_path) if image_path else QIcon())
        self.btn_prompt_style.setIconSize(QSize(24, 24))
        self.btn_clear_prompt_style.setVisible(bool(name))

    def clear_prompt_style(self) -> None:
        self.set_prompt_style("", "", "")

    def _emit_submit(self) -> None:
        if self._is_busy:
            return
        self.submit_clicked.emit(self.current_params())
