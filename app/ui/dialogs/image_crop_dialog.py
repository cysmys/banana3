# -*- coding: utf-8 -*-
"""为物品参考图框选需要提供给模型的局部内容。"""

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)


class _CropView(QGraphicsView):
    selection_valid_changed = Signal(bool)

    def __init__(self, image: QImage, parent=None) -> None:
        super().__init__(parent)
        self.source_image = image
        preview = image.scaled(1100, 650, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
        self._scale_x = image.width() / preview.width()
        self._scale_y = image.height() / preview.height()
        self._scene = QGraphicsScene(self)
        self._scene.addItem(QGraphicsPixmapItem(QPixmap.fromImage(preview)))
        self._scene.setSceneRect(QRectF(0, 0, preview.width(), preview.height()))
        self.setScene(self._scene)
        self.setSceneRect(self._scene.sceneRect())
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor("#111318"))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._drag_start: QPointF | None = None
        self._selection = QGraphicsRectItem()
        self._selection.setPen(QPen(QColor("#F5C451"), 3))
        self._selection.setBrush(QColor(245, 196, 81, 34))
        self._selection.setZValue(2)
        self._scene.addItem(self._selection)
        self._selection.setVisible(False)
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def _scene_point(self, viewport_pos) -> QPointF:
        point = self.mapToScene(viewport_pos)
        rect = self._scene.sceneRect()
        return QPointF(max(rect.left(), min(point.x(), rect.right())),
                       max(rect.top(), min(point.y(), rect.bottom())))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            point = self.mapToScene(event.position().toPoint())
            if not self._scene.sceneRect().contains(point):
                return
            self._drag_start = self._scene_point(event.position().toPoint())
            self._selection.setRect(QRectF(self._drag_start, self._drag_start))
            self._selection.setVisible(True)
            self.selection_valid_changed.emit(False)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None:
            current = self._scene_point(event.position().toPoint())
            rect = QRectF(self._drag_start, current).normalized().intersected(self._scene.sceneRect())
            self._selection.setRect(rect)
            self.selection_valid_changed.emit(rect.width() >= 8 and rect.height() >= 8)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            self._drag_start = None
            rect = self._selection.rect()
            valid = rect.width() >= 8 and rect.height() >= 8
            self.selection_valid_changed.emit(valid)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def source_crop_rect(self) -> QRect:
        rect = self._selection.rect().normalized()
        x = max(0, int(round(rect.left() * self._scale_x)))
        y = max(0, int(round(rect.top() * self._scale_y)))
        right = min(self.source_image.width(), int(round(rect.right() * self._scale_x)))
        bottom = min(self.source_image.height(), int(round(rect.bottom() * self._scale_y)))
        return QRect(x, y, max(0, right - x), max(0, bottom - y))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class ImageCropDialog(QDialog):
    def __init__(self, image: QImage, parent=None) -> None:
        super().__init__(parent)
        self.source_image = image
        self.setWindowTitle("裁剪物品参考图")
        self.setModal(True)
        self.resize(800, 600)
        self.setMinimumSize(600, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        title = QLabel("框选要参考的物品")
        title.setStyleSheet("font-size:17px; font-weight:700;")
        layout.addWidget(title)
        hint = QLabel("拖动鼠标框住单个物品，尽量排除图片里无关的家具和背景。裁剪图最长边会自动压到 800 像素并保存为 JPG。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9ba3af;")
        layout.addWidget(hint)

        self.crop_view = _CropView(image, self)
        layout.addWidget(self.crop_view, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.use_button = QPushButton("裁剪并使用")
        self.use_button.setProperty("variant", "accent")
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self.accept)
        buttons.addWidget(self.use_button)
        layout.addLayout(buttons)
        self.crop_view.selection_valid_changed.connect(self.use_button.setEnabled)

    def cropped_image(self) -> QImage:
        rect = self.crop_view.source_crop_rect()
        if rect.isEmpty():
            return QImage()
        return self.source_image.copy(rect)
