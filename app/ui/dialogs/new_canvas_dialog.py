# -*- coding: utf-8 -*-
"""新建空白画布弹窗：用于选择预设尺寸或自定义宽高与画布底色。"""

from typing import Tuple

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class NewCanvasDialog(QDialog):
    """新建画布参数对话框。"""

    PRESETS = [
        ("1:1 正方形 (1024 × 1024)", 1024, 1024),
        ("16:9 横屏宽幅 (1280 × 720)", 1280, 720),
        ("9:16 竖屏海报 (720 × 1280)", 720, 1280),
        ("4:3 经典横版 (1200 × 900)", 1200, 900),
        ("3:4 经典竖版 (900 × 1200)", 900, 1200),
    ]

    BACKGROUNDS = [
        ("深邃炭黑 (#1A1D24)", QColor("#1A1D24")),
        ("纯白画纸 (#FFFFFF)", QColor("#FFFFFF")),
        ("中性灰 (#808080)", QColor("#808080")),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新建空白画布")
        self.setMinimumWidth(380)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(10)

        self.combo_preset = QComboBox()
        for label, _, _ in self.PRESETS:
            self.combo_preset.addItem(label)
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)

        self.spin_width = QSpinBox()
        self.spin_width.setRange(256, 4096)
        self.spin_width.setSingleStep(64)
        self.spin_width.setSuffix(" px")
        self.spin_width.setValue(1024)

        self.spin_height = QSpinBox()
        self.spin_height.setRange(256, 4096)
        self.spin_height.setSingleStep(64)
        self.spin_height.setSuffix(" px")
        self.spin_height.setValue(1024)

        self.combo_bg = QComboBox()
        for label, _ in self.BACKGROUNDS:
            self.combo_bg.addItem(label)

        form.addRow("常用画幅：", self.combo_preset)
        form.addRow("画布宽度：", self.spin_width)
        form.addRow("画布高度：", self.spin_height)
        form.addRow("背景底色：", self.combo_bg)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("创建画布")
        btn_ok.setProperty("variant", "accent")
        btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        root.addLayout(btn_row)

    def _on_preset_changed(self, idx: int) -> None:
        if 0 <= idx < len(self.PRESETS):
            _, w, h = self.PRESETS[idx]
            self.spin_width.setValue(w)
            self.spin_height.setValue(h)

    def get_canvas_spec(self) -> Tuple[int, int, QColor]:
        """返回用户设定的 `(width, height, fill_color)`。"""
        idx = self.combo_bg.currentIndex()
        color = self.BACKGROUNDS[idx][1] if 0 <= idx < len(self.BACKGROUNDS) else QColor("#1A1D24")
        return self.spin_width.value(), self.spin_height.value(), color
