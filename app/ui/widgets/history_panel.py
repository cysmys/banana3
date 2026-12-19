# -*- coding: utf-8 -*-
"""右侧可折叠会话历史记录栏：缩略图卡片、时间戳/模式徽章、点击回溯与文件夹定位。"""

from pathlib import Path
from typing import List

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.core.models import EditMode, HistoryEntry
from app.ui.theme import PALETTE, make_icon


_MODE_DISPLAY = {
    "source": "原始图片",
    EditMode.TEXT_TO_IMAGE.value: "文生图",
    EditMode.IMAGE_TO_IMAGE.value: "图生图",
    EditMode.INPAINT.value: "局部重绘",
    EditMode.CUTOUT.value: "部位拆解",
    EditMode.UPSCALE.value: "画质增强",
}

_THUMBNAIL_SIZES = {"small": 42, "medium": 58, "large": 78}


class HistoryCardWidget(QWidget):
    """历史记录列表单条卡片组件。"""

    def __init__(self, entry: HistoryEntry, thumb_size: int = 58, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)

        # 缩略图
        thumb_lbl = QLabel()
        thumb_lbl.setObjectName("historyThumbnail")
        thumb_lbl.setFixedSize(thumb_size + 2, thumb_size + 2)
        thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb_lbl.setStyleSheet(
            f"background-color: {PALETTE['bg_input']}; border-radius: 7px; border: 1px solid {PALETTE['border']};"
        )
        pm = QPixmap(entry.image_path)
        if not pm.isNull():
            scaled = pm.scaled(
                thumb_size, thumb_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            thumb_lbl.setPixmap(scaled)
        else:
            thumb_lbl.setText("缺失")

        # 右侧信息区
        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 1, 0, 1)
        info_col.setSpacing(3)

        top_meta = QHBoxLayout()
        top_meta.setSpacing(6)
        mode_text = _MODE_DISPLAY.get(entry.mode, entry.mode or "生成")
        badge = QLabel(f"{mode_text} · {entry.resolution}")
        badge.setStyleSheet(
            f"color: {PALETTE['accent']}; font-size: 10.5px; font-weight: 600;"
        )
        time_lbl = QLabel(entry.timestamp[11:19] if len(entry.timestamp) >= 19 else entry.timestamp)
        time_lbl.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 10.5px;")
        top_meta.addWidget(badge)
        top_meta.addStretch(1)
        top_meta.addWidget(time_lbl)

        prompt_text = (entry.note if entry.mode == "source" and entry.note else entry.prompt or entry.note or "未填写提示词").replace("\n", " ")
        if len(prompt_text) > 42:
            prompt_text = prompt_text[:41] + "…"
        prompt_lbl = QLabel(prompt_text)
        prompt_lbl.setWordWrap(True)
        prompt_lbl.setStyleSheet(f"color: {PALETTE['text_primary']}; font-size: 11.5px;")

        size_lbl = QLabel(f"{entry.width}×{entry.height}  {entry.aspect_ratio}")
        size_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 10.5px;")

        info_col.addLayout(top_meta)
        info_col.addWidget(prompt_lbl, 1)
        info_col.addWidget(size_lbl)

        layout.addWidget(thumb_lbl)
        layout.addLayout(info_col, 1)


class HistoryPanel(QFrame):
    """右侧可折叠历史记录栏。"""

    entry_selected = Signal(object)       # HistoryEntry
    entry_delete_requested = Signal(str)  # entry_id
    open_outputs_folder_requested = Signal()
    batch_entry_selected = Signal(object)  # HistoryEntry
    prompt_reuse_requested = Signal(object)  # HistoryEntry

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HistoryPanel")
        self._collapsed = False
        self._batch_entries: List[HistoryEntry] = []
        self._batch_index = 0
        self._entries: List[HistoryEntry] = []
        self._active_path = ""
        self._expanded_width = 276
        self._collapsed_width = 40
        self.setFixedWidth(self._expanded_width)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 标题栏
        header = QWidget()
        header.setFixedHeight(44)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 8, 6)
        header_layout.setSpacing(6)

        self.btn_toggle = QToolButton()
        self.btn_toggle.setIcon(make_icon("collapse", PALETTE["text_primary"], 16))
        self.btn_toggle.setFixedSize(26, 26)
        self.btn_toggle.setToolTip("折叠/展开历史记录栏")
        self.btn_toggle.clicked.connect(self.toggle_collapsed)

        self.title_label = QLabel("历史记录 (0)")
        self.title_label.setStyleSheet("font-size: 12.5px; font-weight: 600;")

        self.btn_open_dir = QPushButton("目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        self.btn_open_dir.setToolTip("打开本地 ./outputs/ 输出目录")
        self.btn_open_dir.setStyleSheet("font-size: 11px; padding: 3px 7px;")
        self.btn_open_dir.clicked.connect(self.open_outputs_folder_requested)

        header_layout.addWidget(self.btn_toggle)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.btn_open_dir)

        root.addWidget(header)

        self.size_controls = QWidget()
        size_layout = QHBoxLayout(self.size_controls)
        size_layout.setContentsMargins(10, 0, 10, 6)
        size_layout.setSpacing(8)
        size_label = QLabel("缩略图")
        size_label.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        self.combo_thumbnail_size = QComboBox()
        self.combo_thumbnail_size.addItem("小", "small")
        self.combo_thumbnail_size.addItem("中", "medium")
        self.combo_thumbnail_size.addItem("大", "large")
        self.combo_thumbnail_size.setCurrentIndex(1)
        self.combo_thumbnail_size.setToolTip("调整历史记录中的缩略图大小")
        self.combo_thumbnail_size.currentIndexChanged.connect(self._on_thumbnail_size_changed)
        size_layout.addWidget(size_label)
        size_layout.addWidget(self.combo_thumbnail_size, 1)
        root.addWidget(self.size_controls)

        # 列表内容区
        self.content_container = QWidget()
        content_layout = QVBoxLayout(self.content_container)
        content_layout.setContentsMargins(0, 0, 0, 6)
        content_layout.setSpacing(4)

        self.list_widget = QListWidget()
        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        self.list_widget.customContextMenuRequested.connect(self._on_context_menu)

        self.empty_hint = QLabel("暂无生成记录\n生成或修图后的版本将自动保存在此")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setStyleSheet(
            f"color: {PALETTE['text_muted']}; font-size: 12px; padding: 24px;"
        )

        self.batch_nav = QWidget()
        batch_layout = QHBoxLayout(self.batch_nav)
        batch_layout.setContentsMargins(8, 2, 8, 2)
        batch_layout.setSpacing(6)
        self.btn_batch_prev = QPushButton("‹")
        self.btn_batch_prev.setFixedWidth(30)
        self.btn_batch_prev.clicked.connect(lambda: self._step_batch(-1))
        self.lbl_batch_count = QLabel("")
        self.lbl_batch_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_batch_count.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        self.btn_batch_next = QPushButton("›")
        self.btn_batch_next.setFixedWidth(30)
        self.btn_batch_next.clicked.connect(lambda: self._step_batch(1))
        batch_layout.addWidget(self.btn_batch_prev)
        batch_layout.addWidget(self.lbl_batch_count, 1)
        batch_layout.addWidget(self.btn_batch_next)
        self.batch_nav.setVisible(False)

        content_layout.addWidget(self.batch_nav)
        content_layout.addWidget(self.empty_hint)
        content_layout.addWidget(self.list_widget, 1)
        root.addWidget(self.content_container, 1)

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed:
            self.setFixedWidth(self._collapsed_width)
            self.title_label.setVisible(False)
            self.btn_open_dir.setVisible(False)
            self.size_controls.setVisible(False)
            self.content_container.setVisible(False)
            self.btn_toggle.setIcon(make_icon("expand", PALETTE["text_primary"], 16))
        else:
            self.setFixedWidth(self._expanded_width)
            self.title_label.setVisible(True)
            self.btn_open_dir.setVisible(True)
            self.size_controls.setVisible(True)
            self.content_container.setVisible(True)
            self.btn_toggle.setIcon(make_icon("collapse", PALETTE["text_primary"], 16))
        self._refresh_batch_nav()

    def set_entries(self, entries: List[HistoryEntry], active_path: str = "") -> None:
        """刷新展示历史列表并高亮当前正在编辑的版本。"""
        self._entries = list(entries)
        self._active_path = active_path
        self._render_entries()

    def _thumbnail_size(self) -> int:
        return _THUMBNAIL_SIZES.get(self.combo_thumbnail_size.currentData(), _THUMBNAIL_SIZES["medium"])

    def _on_thumbnail_size_changed(self, _index: int) -> None:
        self._render_entries()

    def _render_entries(self) -> None:
        self.list_widget.clear()
        self.title_label.setText(f"历史记录 ({len(self._entries)})")
        has_items = len(self._entries) > 0
        self.empty_hint.setVisible(not has_items)
        self.list_widget.setVisible(has_items)

        thumb_size = self._thumbnail_size()
        row_height = thumb_size + 20
        for entry in self._entries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setSizeHint(QSize(max(100, self.list_widget.viewport().width()), row_height))
            card = HistoryCardWidget(entry, thumb_size)
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, card)
            if self._active_path and Path(entry.image_path) == Path(self._active_path):
                item.setSelected(True)

    def set_batch_entries(self, entries: List[HistoryEntry], active_path: str = "") -> None:
        """在历史栏提供本轮多张结果的直接切换入口。"""
        self._batch_entries = list(entries) if len(entries) > 1 else []
        if self._batch_entries and active_path:
            self._batch_index = next(
                (i for i, entry in enumerate(self._batch_entries) if Path(entry.image_path) == Path(active_path)),
                0,
            )
        else:
            self._batch_index = 0
        self._refresh_batch_nav()

    def set_batch_current(self, entry: HistoryEntry) -> bool:
        for i, candidate in enumerate(self._batch_entries):
            if Path(candidate.image_path) == Path(entry.image_path):
                self._batch_index = i
                self._refresh_batch_nav()
                return True
        self.set_batch_entries([])
        return False

    def _refresh_batch_nav(self) -> None:
        has_batch = len(self._batch_entries) > 1
        self.batch_nav.setVisible(has_batch and not self._collapsed)
        if has_batch:
            self.lbl_batch_count.setText(f"本轮结果  {self._batch_index + 1} / {len(self._batch_entries)}")
            self.btn_batch_prev.setEnabled(self._batch_index > 0)
            self.btn_batch_next.setEnabled(self._batch_index < len(self._batch_entries) - 1)

    def _step_batch(self, delta: int) -> None:
        next_index = self._batch_index + delta
        if 0 <= next_index < len(self._batch_entries):
            self._batch_index = next_index
            self._refresh_batch_nav()
            self.batch_entry_selected.emit(self._batch_entries[next_index])

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, HistoryEntry):
            self.entry_selected.emit(entry)

    def _on_context_menu(self, pos) -> None:
        item = self.list_widget.itemAt(pos)
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, HistoryEntry):
            return
        menu = QMenu(self)
        act_load = menu.addAction("加载此版本到画布继续编辑")
        act_reuse_prompt = menu.addAction("复用此记录的提示词")
        act_reuse_prompt.setEnabled(
            bool(entry.prompt.strip())
            and entry.mode != "source"
            and not entry.prompt.startswith("历史图片（已恢复旧记录）")
        )
        act_del = menu.addAction("从历史列表移除（保留本地文件）")
        chosen = menu.exec(self.list_widget.mapToGlobal(pos))
        if chosen == act_load:
            self.entry_selected.emit(entry)
        elif chosen == act_reuse_prompt:
            self.prompt_reuse_requested.emit(entry)
        elif chosen == act_del:
            self.entry_delete_requested.emit(entry.entry_id)
