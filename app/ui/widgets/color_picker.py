# -*- coding: utf-8 -*-
"""紧凑型深色 HSV 颜色选择器。"""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class ColorPlane(QWidget):
    """白色到当前色的饱和度渐变，并叠加由透明到黑的明度渐变。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(148)
        self.hue = 0.11
        self.saturation = 0.72
        self.value = 0.78

    def set_color(self, color: QColor) -> None:
        hue = color.hsvHueF()
        self.hue = 0.0 if hue < 0 else hue
        self.saturation = color.hsvSaturationF()
        self.value = color.valueF()
        self.update()

    def selected_color(self) -> QColor:
        return QColor.fromHsvF(self.hue, self.saturation, self.value)

    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        hue_color = QColor.fromHsvF(self.hue, 1.0, 1.0)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 14, 14)
        painter.setClipPath(clip)
        painter.fillRect(self.rect(), hue_color)
        saturation_gradient = QLinearGradient(0, 0, w, 0)
        saturation_gradient.setColorAt(0, QColor(255, 255, 255, 255))
        saturation_gradient.setColorAt(1, QColor(255, 255, 255, 0))
        painter.fillRect(self.rect(), saturation_gradient)
        value_gradient = QLinearGradient(0, 0, 0, h)
        value_gradient.setColorAt(0, QColor(0, 0, 0, 0))
        value_gradient.setColorAt(1, QColor(0, 0, 0, 255))
        painter.fillRect(self.rect(), value_gradient)
        painter.setClipping(False)
        px = self.saturation * max(1, w - 1)
        py = (1.0 - self.value) * max(1, h - 1)
        painter.setPen(QPen(QColor(20, 22, 28, 210), 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(px, py), 8, 8)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawEllipse(QPointF(px, py), 7, 7)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._select_at(event.position())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._select_at(event.position())

    def _select_at(self, pos: QPointF) -> None:
        self.saturation = max(0.0, min(1.0, pos.x() / max(1, self.width() - 1)))
        self.value = 1.0 - max(0.0, min(1.0, pos.y() / max(1, self.height() - 1)))
        self.update()
        dialog = self.parentWidget()
        while dialog is not None and not isinstance(dialog, ColorPickerDialog):
            dialog = dialog.parentWidget()
        if dialog is not None:
            dialog._sync_color_from_plane()


class HueBar(QWidget):
    """彩虹色相选择条。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(20)
        self.hue = 0.11

    def set_hue(self, hue: float) -> None:
        self.hue = max(0.0, min(1.0, hue))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        gradient = QLinearGradient(0, 0, w, 0)
        for i in range(13):
            gradient.setColorAt(i / 12, QColor.fromHsvF((i / 12) % 1.0, 1.0, 1.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(self.rect(), h / 2, h / 2)
        x = self.hue * max(1, w - 1)
        painter.setPen(QPen(QColor(40, 40, 40, 220), 2))
        painter.setBrush(QColor("white"))
        painter.drawEllipse(QPointF(x, h / 2), h / 2 - 1, h / 2 - 1)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._select_at(event.position().x())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._select_at(event.position().x())

    def _select_at(self, x: float) -> None:
        self.hue = max(0.0, min(1.0, x / max(1, self.width() - 1)))
        self.update()
        dialog = self.parentWidget()
        while dialog is not None and not isinstance(dialog, ColorPickerDialog):
            dialog = dialog.parentWidget()
        if dialog is not None:
            dialog._sync_hue_from_bar()


class ColorPickerDialog(QDialog):
    """按截图布局组织的 HSV 色板、HEX 输入和常用色选择。"""

    PRESETS = ["#EF4444", "#F97316", "#FACC15", "#22C55E", "#3B82F6", "#A855F7", "#EC4899", "#FFFFFF", "#111111"]

    def __init__(self, initial: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("颜色选择器")
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedWidth(360)
        self.setStyleSheet(
            "QDialog { background:#181818; color:#E7E5E4; border:1px solid #373737; border-radius:16px; }"
            "QLabel { color:#B8B5B2; }"
            "QLineEdit { background:#353535; color:#F5F5F4; border:1px solid #484848;"
            " border-radius:12px; padding:9px 12px; font-size:15px; font-weight:600; }"
            "QPushButton { background:#292929; color:#E7E5E4; border:1px solid #454545;"
            " border-radius:14px; padding:8px 12px; }"
            "QPushButton:hover { background:#393939; }"
            "QPushButton#ApplyColor { background:#F4F1EC; color:#292524; border:0;"
            " border-radius:21px; font-size:15px; padding:10px; }"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("颜色选择器")
        title.setStyleSheet("font-size:15px; font-weight:600;")
        close = QPushButton("×")
        close.setFixedSize(32, 32)
        close.clicked.connect(self.reject)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(close)
        root.addLayout(header)

        self.plane = ColorPlane(self)
        self.plane.setStyleSheet("border-radius:14px;")
        root.addWidget(self.plane)
        self.hue_bar = HueBar(self)
        root.addWidget(self.hue_bar)

        input_row = QHBoxLayout()
        self.preview = QLabel()
        self.preview.setFixedSize(44, 44)
        self.preview.setStyleSheet("border:1px solid #777; border-radius:22px;")
        self.hex_edit = QLineEdit()
        self.hex_edit.setMaxLength(7)
        self.hex_edit.editingFinished.connect(self._sync_from_hex)
        input_row.addWidget(self.preview)
        input_row.addWidget(self.hex_edit, 1)
        root.addLayout(input_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(7)
        for preset in self.PRESETS:
            button = QPushButton()
            button.setFixedSize(28, 28)
            button.setToolTip(preset)
            button.setStyleSheet(
                f"QPushButton {{ background:{preset}; border:1px solid #6B6B6B; border-radius:14px; padding:0; }}"
            )
            button.clicked.connect(lambda checked=False, value=preset: self._set_color(QColor(value)))
            preset_row.addWidget(button)
        root.addLayout(preset_row)

        apply = QPushButton("应用")
        apply.setObjectName("ApplyColor")
        apply.clicked.connect(self.accept)
        root.addWidget(apply)

        start = initial if initial.isValid() else QColor("#C5BEB3")
        self._set_color(start)

    def selected_color(self) -> QColor:
        return self.plane.selected_color()

    def _set_color(self, color: QColor) -> None:
        self.plane.set_color(color)
        self.hue_bar.set_hue(self.plane.hue)
        self._sync_fields()

    def _sync_color_from_plane(self) -> None:
        self._sync_fields()

    def _sync_hue_from_bar(self) -> None:
        self.plane.hue = self.hue_bar.hue
        self.plane.update()
        self._sync_fields()

    def _sync_fields(self) -> None:
        color = self.plane.selected_color()
        self.preview.setStyleSheet(f"background:{color.name()}; border:1px solid #777; border-radius:22px;")
        self.hex_edit.setText(color.name().upper())

    def _sync_from_hex(self) -> None:
        color = QColor(self.hex_edit.text().strip())
        if color.isValid():
            self._set_color(color)
