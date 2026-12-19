# -*- coding: utf-8 -*-
"""顶部沉浸式工作台操作栏。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from app.ui.theme import PALETTE, make_icon


class TopBar(QWidget):
    """顶部工具栏：左侧文件操作，中央状态胶囊，右侧撤销/重做/导出/设置。"""

    new_canvas_clicked = Signal()
    open_image_clicked = Signal()
    clear_canvas_clicked = Signal()
    undo_clicked = Signal()
    redo_clicked = Signal()
    export_clicked = Signal()
    settings_clicked = Signal()
    quota_clicked = Signal()
    usage_log_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(52)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(8)

        # 品牌标识
        brand_icon = QLabel()
        brand_icon.setPixmap(make_icon("logo", PALETTE["accent"], 22).pixmap(22, 22))
        brand_title = QLabel("AI效果图快速生成器")
        brand_title.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {PALETTE['text_primary']}; letter-spacing: 0.4px;"
        )
        layout.addWidget(brand_icon)
        layout.addWidget(brand_title)
        layout.addSpacing(8)

        # 左侧文件按钮组
        self.btn_new = self._make_ghost_btn("新建画布", "new_file", "新建空白画布 (Ctrl+N)")
        self.btn_open = self._make_ghost_btn("打开图片", "open", "打开本地图片 (Ctrl+O)")
        self.btn_clear = self._make_ghost_btn("清空画布", "clear", "清空当前画布与选区")
        self.btn_clear.setEnabled(False)

        self.btn_new.clicked.connect(self.new_canvas_clicked)
        self.btn_open.clicked.connect(self.open_image_clicked)
        self.btn_clear.clicked.connect(self.clear_canvas_clicked)

        layout.addWidget(self.btn_new)
        layout.addWidget(self.btn_open)
        layout.addWidget(self.btn_clear)

        layout.addStretch(1)

        # 中央状态指示胶囊
        self.status_pill = QPushButton("")
        self.status_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status_pill.clicked.connect(self.quota_clicked)
        self.status_pill.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {PALETTE['bg_elevated']};
                color: {PALETTE['text_secondary']};
                border: 1px solid {PALETTE['border']};
                border-radius: 13px;
                padding: 4px 14px;
                font-size: 12px;
                text-align: center;
            }}
            QPushButton:hover {{ border-color: {PALETTE['accent']}; color: {PALETTE['accent']}; }}
            """
        )
        self.status_pill.setToolTip("点击查看 API Token 额度详情")
        self._state_status_text = ""
        self._quota_status_text = "额度：查询中…"
        layout.addWidget(self.status_pill)

        layout.addStretch(1)

        # 右侧编辑与系统按钮组
        self.btn_undo = self._make_ghost_btn("撤销", "undo", "撤销上一步 (Ctrl+Z)")
        self.btn_redo = self._make_ghost_btn("重做", "redo", "重做下一步 (Ctrl+Y)")
        self.btn_undo.setEnabled(False)
        self.btn_redo.setEnabled(False)

        self.btn_export = QPushButton("导出")
        self.btn_export.setIcon(make_icon("export", PALETTE["text_primary"], 16))
        self.btn_export.setToolTip("将当前画布图片另存为本地文件 (Ctrl+S)")
        self.btn_export.setEnabled(False)

        self.btn_settings = QPushButton("设置")
        self.btn_settings.setIcon(make_icon("settings", PALETTE["text_primary"], 16))
        self.btn_settings.setToolTip("配置 Base URL、API Key 与模型参数")

        self.btn_usage_log = QPushButton("使用日志")
        self.btn_usage_log.setToolTip("查询图片生成和编辑的使用记录")

        self.btn_undo.clicked.connect(self.undo_clicked)
        self.btn_redo.clicked.connect(self.redo_clicked)
        self.btn_export.clicked.connect(self.export_clicked)
        self.btn_settings.clicked.connect(self.settings_clicked)
        self.btn_usage_log.clicked.connect(self.usage_log_clicked)

        layout.addWidget(self.btn_undo)
        layout.addWidget(self.btn_redo)
        layout.addWidget(self.btn_export)
        layout.addWidget(self.btn_usage_log)
        layout.addWidget(self.btn_settings)

    def _make_ghost_btn(self, text: str, icon_name: str, tooltip: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("variant", "ghost")
        btn.setIcon(make_icon(icon_name, PALETTE["text_primary"], 16))
        btn.setToolTip(tooltip)
        return btn

    def update_state(
        self,
        has_image: bool,
        can_undo: bool,
        can_redo: bool,
        status_text: str,
    ) -> None:
        """同步顶部栏按钮启用状态与中央状态指示文案。"""
        self.btn_clear.setEnabled(has_image)
        self.btn_export.setEnabled(has_image)
        self.btn_undo.setEnabled(can_undo)
        self.btn_redo.setEnabled(can_redo)
        self._state_status_text = status_text
        self._render_status_text()

    def set_quota_status(self, text: str, tooltip: str | None = None) -> None:
        self._quota_status_text = text
        if tooltip:
            self.status_pill.setToolTip(tooltip)
        self._render_status_text()

    def _render_status_text(self) -> None:
        parts = [part for part in (self._state_status_text, self._quota_status_text) if part]
        self.status_pill.setText("  ·  ".join(parts))
        self.status_pill.setVisible(bool(parts))
