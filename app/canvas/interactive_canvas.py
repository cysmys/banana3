# -*- coding: utf-8 -*-
"""基于 QGraphicsView 的交互式修图画布：无级缩放、空格拖拽、画笔涂抹、智能热区点选与原图对比。"""

import math
from pathlib import Path
from dataclasses import replace
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QWidget,
)

from app.api.image_codec import has_effective_mask, paint_stroke_on_mask
from app.canvas.mask_overlay import dot_hit_radii_norm, hit_test_bboxes
from app.core.models import BBoxItem, CanvasTool, SpatialAnnotation


class BBoxOverlayItem(QGraphicsItem):
    """在画布图片上方以“白色呼吸圆点”展示智能分析识别的部位，选中时显著放大并呈现柔光脉冲。"""

    def __init__(self) -> None:
        super().__init__()
        self._width = 0
        self._height = 0
        self._bboxes: List[BBoxItem] = []
        self._hovered_index: Optional[int] = None
        self._pulse_phase: float = 0.0
        self.setZValue(30)

    def set_image_size(self, width: int, height: int) -> None:
        self.prepareGeometryChange()
        self._width = max(0, width)
        self._height = max(0, height)
        self.update()

    def set_bboxes(self, bboxes: List[BBoxItem]) -> None:
        self._bboxes = bboxes
        self.update()

    def set_hovered_index(self, idx: Optional[int]) -> None:
        if self._hovered_index != idx:
            self._hovered_index = idx
            self.update()

    def set_pulse_phase(self, phase: float) -> None:
        self._pulse_phase = phase
        if self._bboxes and self.isVisible():
            self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._width, self._height)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: Optional[QWidget] = None,
    ) -> None:
        if self._width <= 0 or self._height <= 0 or not self._bboxes:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 获取当前视图缩放比例，确保呼吸圆点与标签在任何缩放级别下屏幕视觉尺寸一致
        lod = painter.worldTransform().m11()
        inv_scale = 1.0 / max(0.15, lod)

        # 正弦呼吸波 [0.0 ~ 1.0]
        breath = 0.5 + 0.5 * math.sin(self._pulse_phase)

        label_font = QFont("Microsoft YaHei UI", 10)
        label_font.setWeight(QFont.Weight.DemiBold)
        pixel_size = 12.0 * inv_scale
        label_font.setPixelSize(int(round(pixel_size)))
        painter.setFont(label_font)
        fm = QFontMetrics(label_font)

        # 先绘制未选中圆点，再绘制悬停/选中圆点，确保选中大呼吸圆点始终在最前层
        ordered = sorted(
            enumerate(self._bboxes),
            key=lambda pair: (1 if pair[1].selected else 0, 1 if pair[0] == self._hovered_index else 0),
        )

        for idx, box in ordered:
            is_hovered = idx == self._hovered_index
            is_selected = box.selected

            cx_norm, cy_norm = box.center_norm
            cx = cx_norm * self._width
            cy = cy_norm * self._height
            center = QPointF(cx, cy)

            # 计算呼吸圆点核心半径与外圈光晕半径（选中时明显放大）
            if is_selected:
                core_r = (9.5 + 1.5 * breath) * inv_scale
                glow_r = (26.0 + 10.0 * breath) * inv_scale
                core_alpha = 252
                glow_mid_alpha = int(175 + 45 * breath)
                glow_edge_alpha = int(60 + 35 * breath)
            elif is_hovered:
                core_r = (6.8 + 0.8 * breath) * inv_scale
                glow_r = (18.0 + 5.0 * breath) * inv_scale
                core_alpha = 248
                glow_mid_alpha = 155
                glow_edge_alpha = 40
            else:
                core_r = (4.8 + 0.7 * breath) * inv_scale
                glow_r = (13.0 + 4.5 * breath) * inv_scale
                core_alpha = int(220 + 30 * breath)
                glow_mid_alpha = int(105 + 45 * breath)
                glow_edge_alpha = 18

            # 1. 绘制外层白色柔和呼吸径向光晕
            grad = QRadialGradient(center, glow_r)
            grad.setColorAt(0.0, QColor(255, 255, 255, core_alpha))
            grad.setColorAt(0.32, QColor(255, 255, 255, glow_mid_alpha))
            grad.setColorAt(0.68, QColor(255, 255, 255, glow_edge_alpha))
            grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawEllipse(center, glow_r, glow_r)

            # 2. 极淡深色投影环（保证在纯白墙面/浅色背景上白色呼吸圆点也清晰锐利）
            painter.setPen(QPen(QColor(0, 0, 0, 55 if not is_selected else 75), 1.4 * inv_scale))
            painter.setBrush(QColor(255, 255, 255, core_alpha))
            painter.drawEllipse(center, core_r, core_r)

            # 3. 悬停时在呼吸圆点旁显示简洁名称标签（选中后左侧面板已有标题，仅悬停时提示名称避免遮挡）
            if is_hovered:
                tag_text = box.name
                text_w = fm.horizontalAdvance(tag_text)
                text_h = fm.height()
                pad_x = 9.0 * inv_scale
                pad_y = 3.5 * inv_scale
                tag_w = text_w + pad_x * 2
                tag_h = text_h + pad_y * 2

                tag_x = max(0.0, min(float(self._width) - tag_w, cx - tag_w * 0.5))
                tag_y = cy - glow_r - tag_h + 2.0 * inv_scale
                if tag_y < 0.0:
                    tag_y = cy + glow_r + 2.0 * inv_scale

                tag_rect = QRectF(tag_x, tag_y, tag_w, tag_h)
                painter.setBrush(QColor(18, 21, 28, 228))
                painter.setPen(QPen(QColor(255, 255, 255, 95), 1.0 * inv_scale))
                painter.drawRoundedRect(tag_rect, 8.0 * inv_scale, 8.0 * inv_scale)

                painter.setPen(QColor(245, 247, 250))
                painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag_text)

        painter.restore()


class SpatialAnnotationOverlayItem(QGraphicsItem):
    """显示空间规划图形与编辑控制点，不参与原图或修图蒙版。"""

    def __init__(self) -> None:
        super().__init__()
        self._width = 0
        self._height = 0
        self._annotations: List[SpatialAnnotation] = []
        self._preview_rect: Optional[QRectF] = None
        self._preview_points: List[QPointF] = []
        self._preview_shape = "rect"
        self._selected_index: Optional[int] = None
        self.setZValue(40)

    def set_image_size(self, width: int, height: int) -> None:
        self.prepareGeometryChange()
        self._width = max(0, width)
        self._height = max(0, height)
        self.update()

    def set_annotations(self, annotations: List[SpatialAnnotation]) -> None:
        self._annotations = list(annotations)
        if self._selected_index is not None and self._selected_index >= len(self._annotations):
            self._selected_index = None
        self.update()

    def set_selected_index(self, index: Optional[int]) -> None:
        self._selected_index = index
        self.update()

    def set_preview_rect(self, rect: Optional[QRectF], shape: str = "rect") -> None:
        self._preview_rect = rect.normalized() if rect is not None else None
        self._preview_shape = shape
        self.update()

    def set_preview_points(self, points: List[QPointF]) -> None:
        self._preview_points = list(points)
        self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self._width, self._height)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._width <= 0 or self._height <= 0:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        inv_scale = 1.0 / max(0.15, painter.worldTransform().m11())
        line_width = 2.5 * inv_scale
        font = QFont("Microsoft YaHei UI", 10)
        font.setBold(True)
        font.setPixelSize(max(9, int(round(13 * inv_scale))))
        painter.setFont(font)
        fm = QFontMetrics(font)

        for idx, item in enumerate(self._annotations):
            x1, y1, x2, y2 = item.normalized_rect()
            rect = QRectF(x1 * self._width, y1 * self._height, (x2 - x1) * self._width, (y2 - y1) * self._height)
            selected = idx == self._selected_index
            color = QColor("#FFD166" if selected else "#FF4D5F")
            painter.setPen(QPen(color, line_width * (1.4 if selected else 1.0)))
            painter.setBrush(QColor(color.red(), color.green(), color.blue(), 28))
            if item.shape == "ellipse":
                painter.drawEllipse(rect)
            elif item.shape == "polygon" and len(item.points) >= 3:
                path = QPainterPath()
                for point_index, (px, py) in enumerate(item.normalized_points()):
                    point = QPointF(px * self._width, py * self._height)
                    path.moveTo(point) if point_index == 0 else path.lineTo(point)
                path.closeSubpath()
                painter.drawPath(path)
            else:
                painter.drawRect(rect)

            label = f"{idx + 1}  {item.name}"
            label_w = fm.horizontalAdvance(label) + 16 * inv_scale
            label_h = fm.height() + 8 * inv_scale
            label_rect = QRectF(rect.left(), rect.top() - label_h, label_w, label_h)
            if label_rect.top() < 0:
                label_rect.moveTop(rect.top())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(23, 27, 36, 232))
            painter.drawRoundedRect(label_rect, 5 * inv_scale, 5 * inv_scale)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, label)
            if selected:
                handle_r = 5.0 * inv_scale
                for point in _annotation_handle_points(rect):
                    painter.setPen(QPen(QColor("#20242D"), 1.0 * inv_scale))
                    painter.setBrush(QColor("#FFFFFF"))
                    painter.drawEllipse(point, handle_r, handle_r)

        pen = QPen(QColor("#FFD166"), 2 * inv_scale, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(255, 209, 102, 35))
        if self._preview_rect is not None:
            if self._preview_shape == "ellipse":
                painter.drawEllipse(self._preview_rect)
            else:
                painter.drawRect(self._preview_rect)
        if len(self._preview_points) > 1:
            path = QPainterPath(self._preview_points[0])
            for point in self._preview_points[1:]:
                path.lineTo(point)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()


def _annotation_handle_points(rect: QRectF) -> List[QPointF]:
    return [
        rect.topLeft(), QPointF(rect.center().x(), rect.top()), rect.topRight(),
        QPointF(rect.right(), rect.center().y()), rect.bottomRight(),
        QPointF(rect.center().x(), rect.bottom()), rect.bottomLeft(),
        QPointF(rect.left(), rect.center().y()),
    ]


class InteractiveCanvas(QGraphicsView):
    """主修图交互画布组件。"""

    zoom_changed = Signal(float)
    mask_stroke_finished = Signal()
    region_clicked = Signal(object)      # 发送被点击的 BBoxItem（或 None）
    selection_changed = Signal(list)     # 发送当前所有被选中的 BBoxItem 列表
    annotation_created = Signal(object)   # SpatialAnnotation 的几何初始值
    annotation_selection_changed = Signal(int)
    annotation_geometry_changed = Signal()
    annotation_edit_requested = Signal(int)
    image_dropped = Signal(str)          # 拖拽图片文件到画布时触发
    canvas_content_changed = Signal()    # 画布有图/无图状态变更

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        # 渲染与视图交互配置
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # 图层元素
        self._base_item = QGraphicsPixmapItem()
        self._base_item.setZValue(10)
        self._base_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

        self._mask_item = QGraphicsPixmapItem()
        self._mask_item.setZValue(20)
        self._mask_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

        self._bbox_overlay = BBoxOverlayItem()
        self._annotation_overlay = SpatialAnnotationOverlayItem()

        self._scene.addItem(self._base_item)
        self._scene.addItem(self._mask_item)
        self._scene.addItem(self._bbox_overlay)
        self._scene.addItem(self._annotation_overlay)

        # 核心图像状态
        self._base_image: Optional[QImage] = None
        self._original_image: Optional[QImage] = None
        self._mask_image: Optional[QImage] = None
        self._bboxes: List[BBoxItem] = []
        self._annotations: List[SpatialAnnotation] = []

        # 工具与交互状态
        self._tool: CanvasTool = CanvasTool.SELECT_PAN
        self._brush_size: int = 36
        self._is_comparing_original: bool = False
        self._show_bboxes: bool = True

        self._space_pressed: bool = False
        self._is_panning: bool = False
        self._pan_last_pos = QPointF()

        self._is_drawing: bool = False
        self._is_drawing_annotation: bool = False
        self._annotation_start: Optional[QPointF] = None
        self._annotation_shape = "rect"
        self._polygon_points: List[QPointF] = []
        self._selected_annotation_index: Optional[int] = None
        self._annotation_drag_index: Optional[int] = None
        self._annotation_drag_mode = "move"
        self._annotation_drag_start = QPointF()
        self._annotation_drag_original: Optional[SpatialAnnotation] = None
        self._annotation_drag_moved = False
        self._last_draw_point = QPointF()
        self._stroke_modified: bool = False
        self._cursor_scene_pos: Optional[QPointF] = None

        self._zoom_factor: float = 1.0
        self._pulse_phase: float = 0.0
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(40)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)
        self._update_cursor()

    def _on_pulse_tick(self) -> None:
        self._pulse_phase = (self._pulse_phase + 0.16) % (math.pi * 2.0)
        self._bbox_overlay.set_pulse_phase(self._pulse_phase)

    def _sync_pulse_timer(self) -> None:
        should_run = bool(self.has_image and self._bboxes and self._show_bboxes and not self._is_comparing_original)
        if should_run and not self._pulse_timer.isActive():
            self._pulse_timer.start()
        elif not should_run and self._pulse_timer.isActive():
            self._pulse_timer.stop()

    # ---------- 属性读取 ----------

    @property
    def has_image(self) -> bool:
        return self._base_image is not None and not self._base_image.isNull()

    @property
    def base_image(self) -> Optional[QImage]:
        return self._base_image

    @property
    def original_image(self) -> Optional[QImage]:
        return self._original_image

    @property
    def mask_image(self) -> Optional[QImage]:
        return self._mask_image

    @property
    def bboxes(self) -> List[BBoxItem]:
        return list(self._bboxes)

    @property
    def annotations(self) -> List[SpatialAnnotation]:
        return list(self._annotations)

    @property
    def selected_bboxes(self) -> List[BBoxItem]:
        return [b for b in self._bboxes if b.selected]

    @property
    def tool(self) -> CanvasTool:
        return self._tool

    @property
    def brush_size(self) -> int:
        return self._brush_size

    @property
    def zoom_factor(self) -> float:
        return self._zoom_factor

    def has_mask(self) -> bool:
        """当前是否存在有效画笔涂抹区域。"""
        return has_effective_mask(self._mask_image)

    # ---------- 状态设置与图像操作 ----------

    def set_tool(self, tool: CanvasTool) -> None:
        if tool != CanvasTool.ANNOTATE:
            self._polygon_points.clear()
            self._annotation_overlay.set_preview_points([])
            self._annotation_overlay.set_preview_rect(None)
            self._is_drawing_annotation = False
            self._annotation_start = None
        self._tool = tool
        self._update_cursor()
        self.viewport().update()

    def set_brush_size(self, size: int) -> None:
        self._brush_size = max(4, min(220, int(size)))
        self.viewport().update()

    def set_annotation_shape(self, shape: str) -> None:
        if shape in ("rect", "polygon", "ellipse"):
            self._annotation_shape = shape
            self._polygon_points.clear()
            self._annotation_overlay.set_preview_points([])
            self._update_cursor()

    @property
    def selected_annotation_index(self) -> Optional[int]:
        return self._selected_annotation_index

    def select_annotation(self, index: Optional[int]) -> None:
        if index is not None and not 0 <= index < len(self._annotations):
            index = None
        self._selected_annotation_index = index
        self._annotation_overlay.set_selected_index(index)
        self.annotation_selection_changed.emit(index if index is not None else -1)

    def set_show_bboxes(self, visible: bool) -> None:
        self._show_bboxes = visible
        self._bbox_overlay.setVisible(visible and not self._is_comparing_original)

    def load_image(
        self,
        image: QImage,
        reset_original: bool = True,
        clear_mask: bool = True,
        clear_bboxes: bool = True,
        auto_fit: bool = True,
        clear_annotations: bool = True,
    ) -> None:
        """向画布加载或替换当前工作底图。"""
        if image.isNull():
            return
        self._base_image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        if reset_original or self._original_image is None or self._original_image.isNull():
            self._original_image = self._base_image.copy()

        if clear_mask or self._mask_image is None or self._mask_image.size() != self._base_image.size():
            self._mask_image = QImage(self._base_image.size(), QImage.Format.Format_RGBA8888)
            self._mask_image.fill(QColor(0, 0, 0, 0))

        if clear_bboxes:
            self._bboxes = []
        if clear_annotations:
            self._annotations = []
            self._selected_annotation_index = None
            self._polygon_points.clear()
            self._is_drawing_annotation = False
            self._annotation_start = None
            self._annotation_overlay.set_selected_index(None)
            self._annotation_overlay.set_preview_points([])
            self._annotation_overlay.set_preview_rect(None)

        self._refresh_scene_items()
        if auto_fit:
            self.fit_to_view()
        self.canvas_content_changed.emit()

    def restore_state(
        self,
        base_image: Optional[QImage],
        original_image: Optional[QImage],
        mask_image: Optional[QImage],
        bboxes: List[BBoxItem],
        annotations: Optional[List[SpatialAnnotation]] = None,
    ) -> None:
        """从撤销/重做历史快照恢复完整画布状态（不重置缩放视图）。"""
        self._base_image = base_image
        self._original_image = original_image
        if base_image is not None and not base_image.isNull():
            if mask_image is not None and mask_image.size() == base_image.size():
                self._mask_image = mask_image.copy()
            else:
                self._mask_image = QImage(base_image.size(), QImage.Format.Format_RGBA8888)
                self._mask_image.fill(QColor(0, 0, 0, 0))
        else:
            self._mask_image = None

        self._bboxes = [
            BBoxItem(
                name=b.name,
                ymin=b.ymin,
                xmin=b.xmin,
                ymax=b.ymax,
                xmax=b.xmax,
                selected=b.selected,
                description=b.description,
                dominant_colors=list(b.dominant_colors),
            )
            for b in bboxes
        ]
        self._annotations = list(annotations or [])
        self._selected_annotation_index = None
        self._bbox_overlay.set_hovered_index(None)
        self._refresh_scene_items()
        self._annotation_overlay.set_selected_index(None)
        self._sync_pulse_timer()
        self.selection_changed.emit(self.selected_bboxes)
        self.canvas_content_changed.emit()

    def clear_canvas(self) -> None:
        """清空当前画布图像、蒙版与热区。"""
        self._base_image = None
        self._original_image = None
        self._mask_image = None
        self._bboxes = []
        self._annotations = []
        self._selected_annotation_index = None
        self._polygon_points.clear()
        self._is_drawing_annotation = False
        self._annotation_drag_index = None
        self._is_comparing_original = False
        self._bbox_overlay.set_hovered_index(None)
        self._annotation_overlay.set_preview_rect(None)
        self._annotation_overlay.set_preview_points([])
        self._annotation_overlay.set_selected_index(None)
        self._refresh_scene_items()
        self._sync_pulse_timer()
        self.resetTransform()
        self._zoom_factor = 1.0
        self.zoom_changed.emit(1.0)
        self.selection_changed.emit([])
        self.canvas_content_changed.emit()

    def clear_selection_and_mask(self) -> None:
        """清除当前画笔涂抹选区与点选部位高亮。"""
        if self._base_image is not None and not self._base_image.isNull():
            self._mask_image = QImage(self._base_image.size(), QImage.Format.Format_RGBA8888)
            self._mask_image.fill(QColor(0, 0, 0, 0))
        for box in self._bboxes:
            box.selected = False
        self._refresh_mask_pixmap()
        self._bbox_overlay.set_bboxes(self._bboxes)
        self.selection_changed.emit([])

    def set_bboxes(self, bboxes: List[BBoxItem]) -> None:
        """设置智能分析返回的部位边界框列表并绘制呼吸圆点。"""
        self._bboxes = bboxes
        self._bbox_overlay.set_bboxes(self._bboxes)
        self._bbox_overlay.set_hovered_index(None)
        self._bbox_overlay.setVisible(self._show_bboxes and not self._is_comparing_original)
        self._sync_pulse_timer()
        self.selection_changed.emit(self.selected_bboxes)

    def set_annotations(self, annotations: List[SpatialAnnotation]) -> None:
        self._annotations = list(annotations)
        if self._selected_annotation_index is not None and self._selected_annotation_index >= len(self._annotations):
            self.select_annotation(None)
        self._annotation_overlay.set_annotations(self._annotations)

    def add_annotation(self, annotation: SpatialAnnotation) -> None:
        self._annotations.append(annotation)
        self._annotation_overlay.set_annotations(self._annotations)
        self.select_annotation(len(self._annotations) - 1)

    def clear_region_selection(self) -> None:
        """取消当前热区选中状态，但保留智能分析结果与画笔蒙版。"""
        if not any(box.selected for box in self._bboxes):
            return
        for box in self._bboxes:
            box.selected = False
        self._bbox_overlay.set_bboxes(self._bboxes)
        self.selection_changed.emit([])

    def set_compare_original(self, active: bool) -> None:
        """按住对比原图开关。"""
        if not self.has_image or self._original_image is None:
            return
        self._is_comparing_original = active
        if active:
            self._base_item.setPixmap(QPixmap.fromImage(self._original_image))
            self._mask_item.setVisible(False)
            self._bbox_overlay.setVisible(False)
            self._annotation_overlay.setVisible(False)
        else:
            self._base_item.setPixmap(QPixmap.fromImage(self._base_image))
            self._mask_item.setVisible(True)
            self._bbox_overlay.setVisible(self._show_bboxes)
            self._annotation_overlay.setVisible(True)
        self.viewport().update()

    def fit_to_view(self) -> None:
        """双指/双击自适应画布视口。"""
        if not self.has_image:
            return
        rect = self._base_item.boundingRect()
        if rect.isEmpty():
            return
        # 四周保留适当留白，避免图片紧贴悬浮工具栏
        margin_rect = rect.adjusted(-rect.width() * 0.08, -rect.height() * 0.08, rect.width() * 0.08, rect.height() * 0.14)
        self.fitInView(margin_rect, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom_factor = self.transform().m11()
        self._update_pixmap_interpolation()
        self.zoom_changed.emit(self._zoom_factor)

    # ---------- 内部刷新与绘制 ----------

    def _refresh_scene_items(self) -> None:
        if self._base_image is not None and not self._base_image.isNull():
            display_img = self._original_image if (self._is_comparing_original and self._original_image is not None) else self._base_image
            self._base_item.setPixmap(QPixmap.fromImage(display_img))
            self._base_item.setVisible(True)
            w, h = self._base_image.width(), self._base_image.height()
            self._scene.setSceneRect(-w * 0.5, -h * 0.5, w * 2.0, h * 2.0)
            self._bbox_overlay.set_image_size(w, h)
            self._bbox_overlay.set_bboxes(self._bboxes)
            self._bbox_overlay.setVisible(self._show_bboxes and not self._is_comparing_original)
            self._annotation_overlay.set_image_size(w, h)
            self._annotation_overlay.set_annotations(self._annotations)
            self._annotation_overlay.setVisible(not self._is_comparing_original)
            self._refresh_mask_pixmap()
            self._mask_item.setVisible(not self._is_comparing_original)
        else:
            self._base_item.setPixmap(QPixmap())
            self._base_item.setVisible(False)
            self._mask_item.setPixmap(QPixmap())
            self._mask_item.setVisible(False)
            self._bbox_overlay.set_image_size(0, 0)
            self._bbox_overlay.set_bboxes([])
            self._annotation_overlay.set_image_size(0, 0)
            self._annotation_overlay.set_annotations([])
            self._scene.setSceneRect(0, 0, 800, 600)
        self.viewport().update()

    def _refresh_mask_pixmap(self) -> None:
        if self._mask_image is not None and not self._mask_image.isNull():
            self._mask_item.setPixmap(QPixmap.fromImage(self._mask_image))
        else:
            self._mask_item.setPixmap(QPixmap())

    def _update_pixmap_interpolation(self) -> None:
        mode = (
            Qt.TransformationMode.FastTransformation
            if self._zoom_factor >= 3.0
            else Qt.TransformationMode.SmoothTransformation
        )
        self._base_item.setTransformationMode(mode)
        self._mask_item.setTransformationMode(mode)

    def _update_cursor(self) -> None:
        if self._is_panning or self._space_pressed:
            self.setCursor(Qt.CursorShape.ClosedHandCursor if self._is_panning else Qt.CursorShape.OpenHandCursor)
        elif self._tool in (CanvasTool.BRUSH, CanvasTool.ERASER) and self.has_image:
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self._tool == CanvasTool.ANNOTATE and self.has_image:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        """绘制深邃暗黑工作区点阵背景。"""
        painter.fillRect(rect, QColor("#0B0D11"))
        # 绘制极克制的空间参考点阵（仅在主视图层绘制，保持专业视觉）
        painter.save()
        step = 32
        left = int(rect.left()) - (int(rect.left()) % step)
        top = int(rect.top()) - (int(rect.top()) % step)
        dot_pen = QPen(QColor(255, 255, 255, 16), 1.5 / max(0.2, self._zoom_factor))
        painter.setPen(dot_pen)
        # 避免超低缩放率下绘制过多点影响性能
        if self._zoom_factor >= 0.25:
            x = left
            while x < rect.right():
                y = top
                while y < rect.bottom():
                    painter.drawPoint(x, y)
                    y += step
                x += step
        painter.restore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. 空画布引导界面
        if not self.has_image:
            self._draw_empty_state(painter)
            painter.end()
            return

        # 2. 原图对比角标提示
        if self._is_comparing_original:
            badge_rect = QRectF(self.viewport().width() / 2 - 70, 74, 140, 30)
            painter.setBrush(QColor(245, 196, 81, 230))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, 15, 15)
            painter.setPen(QColor("#111318"))
            f = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
            painter.setFont(f)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, "正在对比初始原图")

        # 3. 实时画笔/橡皮擦大小圆环光标预览
        if (
            not self._space_pressed
            and not self._is_panning
            and self._tool in (CanvasTool.BRUSH, CanvasTool.ERASER)
            and self._cursor_scene_pos is not None
        ):
            vp_pos = self.mapFromScene(self._cursor_scene_pos)
            diameter = max(4.0, self._brush_size * self._zoom_factor)
            radius = diameter / 2.0
            ring_color = QColor(255, 85, 85, 220) if self._tool == CanvasTool.BRUSH else QColor(230, 237, 243, 220)
            painter.setPen(QPen(ring_color, 1.5))
            painter.setBrush(QColor(255, 85, 85, 32) if self._tool == CanvasTool.BRUSH else QColor(255, 255, 255, 20))
            painter.drawEllipse(QPointF(vp_pos), radius, radius)

        painter.end()

    def _draw_empty_state(self, painter: QPainter) -> None:
        """当画布为空时绘制暗黑极简工作台引导卡片。"""
        vw = self.viewport().width()
        vh = self.viewport().height()
        card_w = min(440, vw - 80)
        card_h = 200
        cx = (vw - card_w) / 2
        cy = (vh - card_h) / 2 - 20

        path = QPainterPath()
        path.addRoundedRect(QRectF(cx, cy, card_w, card_h), 18, 18)
        painter.fillPath(path, QColor(22, 25, 33, 200))
        pen = QPen(QColor(255, 255, 255, 22), 1.2)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawPath(path)

        title_font = QFont("Microsoft YaHei UI", 14, QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor("#E6EDF3"))
        painter.drawText(
            QRectF(cx, cy + 36, card_w, 34),
            Qt.AlignmentFlag.AlignCenter,
            "Nano Banana 3 创作工作台",
        )

        sub_font = QFont("Microsoft YaHei UI", 10)
        painter.setFont(sub_font)
        painter.setPen(QColor("#8B949E"))
        painter.drawText(
            QRectF(cx + 24, cy + 78, card_w - 48, 86),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            "直接在下方输入提示词即可文生图\n"
            "或点击左上角【打开图片】/ 将本地图片拖入此画布开始修图\n"
            "支持滚轮缩放 · 空格拖拽平移 · 双击自适应屏幕",
        )

    # ---------- 鼠标、键盘与拖拽事件 ----------

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.has_image:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        next_zoom = self._zoom_factor * factor
        if next_zoom < 0.05 or next_zoom > 20.0:
            return
        self.scale(factor, factor)
        self._zoom_factor = self.transform().m11()
        self._update_pixmap_interpolation()
        self.zoom_changed.emit(self._zoom_factor)
        self.viewport().update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.has_image:
            if self._tool == CanvasTool.SELECT_PAN:
                self.fit_to_view()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = True
            self._update_cursor()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = False
            self._is_panning = False
            self._update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        if not self.has_image:
            super().mousePressEvent(event)
            return

        # 空格+左键 或 中键：平移动作
        if (event.button() == Qt.MouseButton.LeftButton and self._space_pressed) or (
            event.button() == Qt.MouseButton.MiddleButton
        ):
            self._is_panning = True
            self._pan_last_pos = event.position()
            self._update_cursor()
            event.accept()
            return

        if self._tool == CanvasTool.ANNOTATE and event.button() == Qt.MouseButton.RightButton and self._polygon_points:
            self._finish_polygon_annotation()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())

            if self._tool != CanvasTool.ANNOTATE and self._annotations:
                annotation_index = self._annotation_hit_index(scene_pos)
                if annotation_index is not None:
                    self.select_annotation(annotation_index)
                    self.annotation_edit_requested.emit(annotation_index)
                    event.accept()
                    return

            if self._tool == CanvasTool.ANNOTATE and not self._is_comparing_original:
                point = self._clamp_scene_pos(scene_pos)
                if self._annotation_shape == "polygon":
                    if self._polygon_points and math.hypot(point.x() - self._polygon_points[-1].x(), point.y() - self._polygon_points[-1].y()) < 4 / max(0.1, self._zoom_factor):
                        event.accept()
                        return
                    hit_index = self._annotation_hit_index(point)
                    if not self._polygon_points and hit_index is not None:
                        self._begin_annotation_edit(hit_index, point)
                    else:
                        self._polygon_points.append(point)
                        self._annotation_overlay.set_preview_points(self._polygon_points + [point])
                    event.accept()
                    return

                hit_index = self._annotation_hit_index(point)
                if hit_index is not None:
                    self._begin_annotation_edit(hit_index, point)
                    event.accept()
                    return
                self.select_annotation(None)
                self._is_drawing_annotation = True
                self._annotation_start = point
                self._annotation_overlay.set_preview_rect(QRectF(point, point), self._annotation_shape)
                event.accept()
                return

            # 画笔涂抹 / 橡皮擦模式
            if self._tool in (CanvasTool.BRUSH, CanvasTool.ERASER):
                if self._mask_image is not None and not self._is_comparing_original:
                    self._is_drawing = True
                    self._last_draw_point = scene_pos
                    self._stroke_modified = True
                    paint_stroke_on_mask(
                        self._mask_image,
                        scene_pos.x(),
                        scene_pos.y(),
                        scene_pos.x(),
                        scene_pos.y(),
                        self._brush_size,
                        erase=(self._tool == CanvasTool.ERASER),
                    )
                    self._refresh_mask_pixmap()
                    event.accept()
                    return

            # 选择呼吸圆点热区 / 平移模式
            if self._tool == CanvasTool.SELECT_PAN:
                if self._bboxes and self._show_bboxes and not self._is_comparing_original:
                    norm_x = scene_pos.x() / max(1, self._base_image.width())
                    norm_y = scene_pos.y() / max(1, self._base_image.height())
                    rx, ry = dot_hit_radii_norm(
                        self._base_image.width(),
                        self._base_image.height(),
                        self._zoom_factor,
                        screen_px=24.0,
                    )
                    hit_idx = hit_test_bboxes(self._bboxes, norm_x, norm_y, rx, ry)
                    if hit_idx is not None:
                        multi = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                        clicked_box = self._bboxes[hit_idx]
                        if multi:
                            clicked_box.selected = not clicked_box.selected
                        else:
                            # 单选逻辑：点击当前已单独选中的热区则保持选中，点击其他热区切换选中
                            for i, b in enumerate(self._bboxes):
                                b.selected = (i == hit_idx)
                        self._bbox_overlay.set_bboxes(self._bboxes)
                        self.region_clicked.emit(clicked_box if clicked_box.selected else None)
                        self.selection_changed.emit(self.selected_bboxes)
                        event.accept()
                        return

                # 未点中热区时允许直接左键拖动画布平移，提升交互直觉
                self._is_panning = True
                self._pan_last_pos = event.position()
                self._update_cursor()
                event.accept()
                return

        super().mousePressEvent(event)

    def _begin_annotation_edit(self, index: int, point: QPointF) -> None:
        self.select_annotation(index)
        self._annotation_drag_index = index
        self._annotation_drag_start = point
        self._annotation_drag_original = self._annotations[index]
        self._annotation_drag_moved = False
        handle = self._annotation_handle_index(point, index)
        self._annotation_drag_mode = str(handle) if handle is not None else "move"

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        scene_pos = self.mapToScene(event.position().toPoint())
        self._cursor_scene_pos = scene_pos

        if self._is_panning:
            delta = event.position() - self._pan_last_pos
            self._pan_last_pos = event.position()
            hbar = self.horizontalScrollBar()
            vbar = self.verticalScrollBar()
            hbar.setValue(int(hbar.value() - delta.x()))
            vbar.setValue(int(vbar.value() - delta.y()))
            event.accept()
            return

        if self._is_drawing_annotation and self._annotation_start is not None:
            current = self._clamp_scene_pos(scene_pos)
            if self._annotation_shape == "ellipse":
                current = self._square_endpoint(self._annotation_start, current)
            if self._annotation_shape == "polygon" and self._polygon_points:
                self._annotation_overlay.set_preview_points(self._polygon_points + [current])
            else:
                self._annotation_overlay.set_preview_rect(QRectF(self._annotation_start, current), self._annotation_shape)
            event.accept()
            return

        if self._tool == CanvasTool.ANNOTATE and self._annotation_shape == "polygon" and self._polygon_points:
            self._annotation_overlay.set_preview_points(self._polygon_points + [self._clamp_scene_pos(scene_pos)])
            event.accept()
            return

        if self._annotation_drag_index is not None:
            current = self._clamp_scene_pos(scene_pos)
            threshold = 3.0 / max(0.15, self._zoom_factor)
            if math.hypot(current.x() - self._annotation_drag_start.x(), current.y() - self._annotation_drag_start.y()) >= threshold:
                self._annotation_drag_moved = True
                self._update_annotation_geometry(self._annotation_drag_index, self._annotation_drag_start, current)
            event.accept()
            return

        if self._is_drawing and self._mask_image is not None:
            paint_stroke_on_mask(
                self._mask_image,
                self._last_draw_point.x(),
                self._last_draw_point.y(),
                scene_pos.x(),
                scene_pos.y(),
                self._brush_size,
                erase=(self._tool == CanvasTool.ERASER),
            )
            self._last_draw_point = scene_pos
            self._stroke_modified = True
            self._refresh_mask_pixmap()
            self.viewport().update()
            event.accept()
            return

        # 悬停呼吸圆点热区检测
        if self.has_image and self._tool == CanvasTool.SELECT_PAN and self._bboxes and self._show_bboxes:
            norm_x = scene_pos.x() / max(1, self._base_image.width())
            norm_y = scene_pos.y() / max(1, self._base_image.height())
            rx, ry = dot_hit_radii_norm(
                self._base_image.width(),
                self._base_image.height(),
                self._zoom_factor,
                screen_px=24.0,
            )
            hit_idx = hit_test_bboxes(self._bboxes, norm_x, norm_y, rx, ry)
            self._bbox_overlay.set_hovered_index(hit_idx)
            if hit_idx is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self._update_cursor()

        if self._tool in (CanvasTool.BRUSH, CanvasTool.ERASER):
            self.viewport().update()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._is_panning:
            self._is_panning = False
            self._update_cursor()
            event.accept()
            return

        if self._is_drawing_annotation and self._annotation_start is not None:
            end = self._clamp_scene_pos(self.mapToScene(event.position().toPoint()))
            if self._annotation_shape == "ellipse":
                end = self._square_endpoint(self._annotation_start, end)
            rect = QRectF(self._annotation_start, end).normalized()
            self._is_drawing_annotation = False
            self._annotation_start = None
            self._annotation_overlay.set_preview_rect(None)
            min_edge = 8.0 / max(0.1, self._zoom_factor)
            if rect.width() >= min_edge and rect.height() >= min_edge:
                width = max(1, self._base_image.width())
                height = max(1, self._base_image.height())
                self.annotation_created.emit(
                    SpatialAnnotation(
                        rect.left() / width, rect.top() / height,
                        rect.right() / width, rect.bottom() / height,
                        "", "", shape=self._annotation_shape,
                    )
                )
            event.accept()
            return

        if self._annotation_drag_index is not None:
            index = self._annotation_drag_index
            original = self._annotation_drag_original
            final = self._annotations[index]
            moved = self._annotation_drag_moved
            self._annotation_drag_index = None
            self._annotation_drag_original = None
            self._annotation_drag_moved = False
            if moved and final != original:
                self.annotation_geometry_changed.emit()
            elif not moved:
                self.annotation_edit_requested.emit(index)
            event.accept()
            return

        if self._is_drawing:
            self._is_drawing = False
            if self._stroke_modified:
                self._stroke_modified = False
                self.mask_stroke_finished.emit()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._tool == CanvasTool.ANNOTATE:
            point = self._clamp_scene_pos(self.mapToScene(event.position().toPoint()))
            if self._annotation_shape == "polygon" and len(self._polygon_points) >= 2:
                duplicate_last = math.hypot(point.x() - self._polygon_points[-1].x(), point.y() - self._polygon_points[-1].y()) <= 4 / max(0.1, self._zoom_factor)
                if not duplicate_last:
                    self._polygon_points.append(point)
                self._finish_polygon_annotation()
            else:
                pass
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _finish_polygon_annotation(self) -> None:
        points = self._polygon_points
        self._polygon_points = []
        self._annotation_overlay.set_preview_points([])
        if len(points) < 3:
            return
        width, height = max(1, self._base_image.width()), max(1, self._base_image.height())
        normalized = tuple((p.x() / width, p.y() / height) for p in points)
        xs, ys = [p[0] for p in normalized], [p[1] for p in normalized]
        self.annotation_created.emit(
            SpatialAnnotation(min(xs), min(ys), max(xs), max(ys), "", "", shape="polygon", points=normalized)
        )

    def _clamp_scene_pos(self, point: QPointF) -> QPointF:
        width = max(1, self._base_image.width()) if self._base_image is not None else 1
        height = max(1, self._base_image.height()) if self._base_image is not None else 1
        return QPointF(max(0.0, min(float(width), point.x())), max(0.0, min(float(height), point.y())))

    def _square_endpoint(self, start: QPointF, end: QPointF) -> QPointF:
        width, height = self._base_image.width(), self._base_image.height()
        dx, dy = end.x() - start.x(), end.y() - start.y()
        sx, sy = (1.0 if dx >= 0 else -1.0), (1.0 if dy >= 0 else -1.0)
        limit_x = width - start.x() if sx > 0 else start.x()
        limit_y = height - start.y() if sy > 0 else start.y()
        side = min(max(abs(dx), abs(dy)), limit_x, limit_y)
        return QPointF(start.x() + sx * side, start.y() + sy * side)

    def _annotation_rect(self, annotation: SpatialAnnotation) -> QRectF:
        xmin, ymin, xmax, ymax = annotation.normalized_rect()
        return QRectF(xmin * self._base_image.width(), ymin * self._base_image.height(),
                      (xmax - xmin) * self._base_image.width(), (ymax - ymin) * self._base_image.height())

    def _annotation_hit_index(self, point: QPointF) -> Optional[int]:
        tolerance = 10.0 / max(0.15, self._zoom_factor)
        for index in range(len(self._annotations) - 1, -1, -1):
            item = self._annotations[index]
            if index == self._selected_annotation_index and any(
                math.hypot(point.x() - handle.x(), point.y() - handle.y()) <= tolerance
                for handle in _annotation_handle_points(self._annotation_rect(item))
            ):
                return index
            rect = self._annotation_rect(item).adjusted(-tolerance, -tolerance, tolerance, tolerance)
            if item.shape == "ellipse":
                rx, ry = max(1.0, rect.width() / 2), max(1.0, rect.height() / 2)
                dx, dy = (point.x() - rect.center().x()) / rx, (point.y() - rect.center().y()) / ry
                if dx * dx + dy * dy <= 1.0:
                    return index
            elif item.shape == "polygon" and len(item.points) >= 3:
                poly = [(x * self._base_image.width(), y * self._base_image.height()) for x, y in item.normalized_points()]
                inside = False
                j = len(poly) - 1
                for i, (xi, yi) in enumerate(poly):
                    xj, yj = poly[j]
                    if ((yi > point.y()) != (yj > point.y())) and point.x() < (xj - xi) * (point.y() - yi) / ((yj - yi) or 1e-9) + xi:
                        inside = not inside
                    j = i
                if inside or rect.contains(point):
                    return index
            elif rect.contains(point):
                return index
        return None

    def _annotation_handle_index(self, point: QPointF, index: int) -> Optional[int]:
        threshold = 11.0 / max(0.15, self._zoom_factor)
        for handle_index, handle in enumerate(_annotation_handle_points(self._annotation_rect(self._annotations[index]))):
            if math.hypot(point.x() - handle.x(), point.y() - handle.y()) <= threshold:
                return handle_index
        return None

    def _update_annotation_geometry(self, index: int, start: QPointF, current: QPointF) -> None:
        if self._annotation_drag_original is None:
            return
        original = self._annotation_drag_original
        rect = self._annotation_rect(original)
        width, height = self._base_image.width(), self._base_image.height()
        if self._annotation_drag_mode == "move":
            dx = current.x() - start.x()
            dy = current.y() - start.y()
            dx = max(-rect.left(), min(float(width) - rect.right(), dx))
            dy = max(-rect.top(), min(float(height) - rect.bottom(), dy))
            new_rect = rect.translated(dx, dy)
        else:
            handle = int(self._annotation_drag_mode)
            left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
            if handle in (0, 6, 7): left = current.x()
            if handle in (2, 3, 4): right = current.x()
            if handle in (0, 1, 2): top = current.y()
            if handle in (4, 5, 6): bottom = current.y()
            left = max(0.0, min(float(width) - 2, left))
            right = max(left + 2, min(float(width), right))
            top = max(0.0, min(float(height) - 2, top))
            bottom = max(top + 2, min(float(height), bottom))
            new_rect = QRectF(QPointF(left, top), QPointF(right, bottom))

        if original.shape == "ellipse" and self._annotation_drag_mode != "move":
            side = min(float(width), float(height), max(new_rect.width(), new_rect.height()))
            cx, cy = new_rect.center().x(), new_rect.center().y()
            left = max(0.0, min(float(width) - side, cx - side / 2))
            top = max(0.0, min(float(height) - side, cy - side / 2))
            new_rect = QRectF(left, top, side, side)

        xmin, ymin = new_rect.left() / width, new_rect.top() / height
        xmax, ymax = new_rect.right() / width, new_rect.bottom() / height
        points: Tuple[Tuple[float, float], ...] = ()
        if original.shape == "polygon":
            old_points = original.normalized_points()
            points = tuple((xmin + ((x * width - rect.left()) / max(1, rect.width())) * (xmax - xmin),
                            ymin + ((y * height - rect.top()) / max(1, rect.height())) * (ymax - ymin)) for x, y in old_points)
        self._annotations[index] = replace(original, xmin=xmin, ymin=ymin, xmax=xmax, ymax=ymax, points=points)
        self._annotation_overlay.set_annotations(self._annotations)

    def leaveEvent(self, event) -> None:
        self._cursor_scene_pos = None
        self._bbox_overlay.set_hovered_index(None)
        self.viewport().update()
        super().leaveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in {
                    ".png", ".jpg", ".jpeg", ".webp", ".bmp"
                }:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if Path(path).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                    self.image_dropped.emit(path)
                    event.acceptProposedAction()
                    return
