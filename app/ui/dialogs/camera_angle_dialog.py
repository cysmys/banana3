# -*- coding: utf-8 -*-
"""左右水平机位选择器，角度档位与可视化环绕手柄同步。"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from app.ui.theme import PALETTE


ANGLES = (25, 45, 70)


class CameraOrbitWidget(QWidget):
    angle_selected = Signal(str, int)

    def __init__(self, image=None, parent=None) -> None:
        super().__init__(parent)
        self.direction = "右侧"
        self.angle = 45
        self.image = QPixmap.fromImage(image) if image is not None and not image.isNull() else QPixmap()
        self._dragging = False
        self.setMinimumSize(330, 248)
        self.setMouseTracking(True)

    def _center(self) -> QPointF:
        return QPointF(self.width() / 2, 78)

    def _radius(self) -> float:
        return min(112.0, self.width() * 0.34)

    def _point_for(self, direction: str, angle: int) -> QPointF:
        center = self._center()
        sign = -1 if direction == "左侧" else 1
        rad = math.radians(angle * sign)
        radius = self._radius()
        return QPointF(center.x() + math.sin(rad) * radius, center.y() + math.cos(rad) * radius)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        center = self._center()
        radius = self._radius()
        p.setPen(QPen(QColor(255, 255, 255, 9), 1))
        for x in range(0, self.width(), 24):
            p.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 24):
            p.drawLine(0, y, self.width(), y)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.5, Qt.PenStyle.DashLine))
        p.drawArc(int(center.x() - radius), int(center.y() - radius), int(radius * 2), int(radius * 2), 200 * 16, 140 * 16)

        active_point = self._point_for(self.direction, self.angle)
        guide_color = QColor(PALETTE["accent"])
        guide_color.setAlpha(150)
        p.setPen(QPen(guide_color, 1.4))
        p.drawLine(active_point, center)

        image_rect = QRectF(center.x() - 27, center.y() - 39, 54, 78)
        p.setPen(QPen(QColor("#e8e9ed"), 1.5))
        p.setBrush(QColor("#252932"))
        p.drawRoundedRect(image_rect, 7, 7)
        if not self.image.isNull():
            clip = QPainterPath()
            clip.addRoundedRect(image_rect.adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)
            p.save()
            p.setClipPath(clip)
            scaled = self.image.scaled(image_rect.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
            sx = max(0, (scaled.width() - int(image_rect.width())) // 2)
            sy = max(0, (scaled.height() - int(image_rect.height())) // 2)
            p.drawPixmap(image_rect.toRect(), scaled, QRectF(sx, sy, image_rect.width(), image_rect.height()).toRect())
            p.restore()
        else:
            p.setPen(QColor("#bfc4ce"))
            p.drawText(image_rect, Qt.AlignmentFlag.AlignCenter, "房间")

        for direction in ("左侧", "右侧"):
            for angle in ANGLES:
                point = self._point_for(direction, angle)
                active = direction == self.direction and angle == self.angle
                marker_color = QColor(PALETTE["accent"] if active else ("#44d9c4" if direction == "左侧" else "#e65b9a"))
                p.setPen(QPen(QColor("#171a21"), 2))
                p.setBrush(marker_color)
                p.drawEllipse(point, 8 if active else 5.5, 8 if active else 5.5)
        p.setPen(QPen(QColor("white"), 1.5))
        p.setBrush(QColor(PALETTE["accent"]))
        p.drawEllipse(active_point, 10, 10)
        dx, dy = center.x() - active_point.x(), center.y() - active_point.y()
        length = max(1.0, math.hypot(dx, dy))
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        tip = QPointF(active_point.x() + ux * 7, active_point.y() + uy * 7)
        base = QPointF(active_point.x() - ux * 4, active_point.y() - uy * 4)
        arrow = QPolygonF([tip, QPointF(base.x() + px * 4, base.y() + py * 4),
                           QPointF(base.x() - px * 4, base.y() - py * 4)])
        p.setPen(QPen(QColor("#171a21"), 1.2))
        p.setBrush(QColor("#171a21"))
        p.drawPolygon(arrow)
        p.setPen(QColor("#44d9c4"))
        p.drawText(int(center.x() - radius + 5), 226, "左侧")
        p.setPen(QColor("#e65b9a"))
        p.drawText(int(center.x() + radius - 34), 226, "右侧")
        p.end()

    def _pick_at(self, pos: QPointF) -> None:
        center = self._center()
        dx, dy = pos.x() - center.x(), pos.y() - center.y()
        if dy <= 0 or math.hypot(dx, dy) < 28:
            return
        direction = "左侧" if dx < 0 else "右侧"
        degrees = math.degrees(math.atan2(abs(dx), dy))
        angle = min(ANGLES, key=lambda a: abs(a - degrees))
        if (direction, angle) != (self.direction, self.angle):
            self.direction, self.angle = direction, angle
            self.angle_selected.emit(direction, angle)
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._pick_at(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._pick_at(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CameraAngleDialog(QDialog):
    def __init__(self, parent=None, direction: str = "右侧", angle: int = 45, image=None, can_clear: bool = False) -> None:
        super().__init__(parent)
        self.direction = direction if direction in ("左侧", "右侧") else "右侧"
        self.angle = angle if angle in ANGLES else 45
        self.clear_requested = False
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedSize(390, 540)
        self.setStyleSheet("QDialog { background:transparent; }")

        shell = QFrame(self)
        shell.setObjectName("cameraShell")
        shell.setStyleSheet("""
            QFrame#cameraShell { background:rgba(24,26,32,248); border:1px solid #383d47; border-radius:22px; }
            QLabel { color:#f1f2f4; background:transparent; }
            QLabel#title { font-size:21px; font-weight:700; }
            QLabel#hint { color:#a1a5ad; font-size:12px; }
            QLabel#selection { color:#f5c451; font-size:15px; font-weight:600; }
            QPushButton { color:#d9dbe0; background:#292d35; border:1px solid #3e434e; border-radius:12px; padding:9px 12px; }
            QPushButton:hover { background:#363b45; }
            QPushButton:checked { color:#17191e; background:#f5c451; border-color:#f5c451; font-weight:700; }
            QPushButton#close { background:transparent; border:0; font-size:23px; padding:0; }
            QPushButton#apply { background:#f5c451; color:#17191e; border:0; font-weight:700; min-width:94px; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("改变视角")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch(1)
        close = QPushButton("×")
        close.setObjectName("close")
        close.setFixedSize(32, 32)
        close.clicked.connect(self.reject)
        header.addWidget(close)
        layout.addLayout(header)

        hint = QLabel("拖动机位手柄，或点击下方角度。仅调整左右水平视角")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        self.orbit = CameraOrbitWidget(image)
        self.orbit.direction = self.direction
        self.orbit.angle = self.angle
        self.orbit.angle_selected.connect(self._set_selection)
        layout.addWidget(self.orbit, 1)

        self.selection_label = QLabel()
        self.selection_label.setObjectName("selection")
        self.selection_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.selection_label)

        for side in ("左侧", "右侧"):
            row = QHBoxLayout()
            row.addWidget(QLabel(side))
            row.addStretch(1)
            for value in ANGLES:
                button = QPushButton(f"{value}°")
                button.setCheckable(True)
                button.setFixedWidth(68)
                button.clicked.connect(lambda checked=False, d=side, a=value: self._set_selection(d, a))
                row.addWidget(button)
                if side == "左侧":
                    if value == ANGLES[0]: self.left_25 = button
                    elif value == ANGLES[1]: self.left_45 = button
                    else: self.left_70 = button
                else:
                    if value == ANGLES[0]: self.right_25 = button
                    elif value == ANGLES[1]: self.right_45 = button
                    else: self.right_70 = button
            layout.addLayout(row)

        footer = QHBoxLayout()
        if can_clear:
            clear = QPushButton("清除视角")
            clear.clicked.connect(self._clear_and_accept)
            footer.addWidget(clear)
        footer.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        apply = QPushButton("应用视角")
        apply.setObjectName("apply")
        apply.clicked.connect(self.accept)
        footer.addWidget(apply)
        layout.addLayout(footer)
        self._refresh_selection()

    def _clear_and_accept(self) -> None:
        self.clear_requested = True
        self.accept()

    def _set_selection(self, direction: str, angle: int) -> None:
        self.direction, self.angle = direction, angle
        self.orbit.direction, self.orbit.angle = direction, angle
        self.orbit.update()
        self._refresh_selection()

    def _refresh_selection(self) -> None:
        self.selection_label.setText(f"已选：向{self.direction}旋转 {self.angle}°")
        for direction, angle, button in (
            ("左侧", 25, self.left_25), ("左侧", 45, self.left_45), ("左侧", 70, self.left_70),
            ("右侧", 25, self.right_25), ("右侧", 45, self.right_45), ("右侧", 70, self.right_70),
        ):
            button.setChecked(direction == self.direction and angle == self.angle)
