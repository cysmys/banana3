# -*- coding: utf-8 -*-
"""图像格式转换、Base64 Data URL 编解码以及局部修图引导图/黑白 Mask 合成。"""

import base64
import io
import math
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from app.core.models import BBoxItem, SpatialAnnotation


MAX_API_IMAGE_EDGE = 1500


def qimage_to_pil(qimg: QImage) -> Image.Image:
    """将 Qt QImage 安全转换为 Pillow RGBA Image（避免内存视图生命周期问题）。"""
    if qimg.isNull():
        raise ValueError("无法转换空 QImage 对象")
    converted = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    width = converted.width()
    height = converted.height()
    bytes_per_line = converted.bytesPerLine()
    ptr = converted.constBits()
    raw_bytes = bytes(ptr)
    # 使用 stride 处理 Qt 行对齐填充
    return Image.frombuffer("RGBA", (width, height), raw_bytes, "raw", "RGBA", bytes_per_line, 1).copy()


def pil_to_qimage(pil_img: Image.Image) -> QImage:
    """将 Pillow Image 安全转换为独立的 Qt RGBA8888 QImage。"""
    rgba = pil_img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    # 必须 copy()，确保 QImage 拥有独立像素缓冲区，不依赖临时 bytes 对象
    return qimg.copy()


def bytes_to_qimage(raw_bytes: bytes) -> QImage:
    """将二进制图片字节流（PNG/JPEG/WEBP/BMP 等）解码为独立 QImage。"""
    if not raw_bytes:
        raise ValueError("图片字节流为空")
    with Image.open(io.BytesIO(raw_bytes)) as img:
        return pil_to_qimage(img)


def pil_to_data_url(pil_img: Image.Image, fmt: str = "PNG", quality: int = 85) -> str:
    """将 Pillow Image 编码为标准 Base64 Data URL。"""
    buf = io.BytesIO()
    fmt_upper = fmt.upper()
    save_img = pil_img
    if fmt_upper in ("JPEG", "JPG") and pil_img.mode not in ("RGB", "L"):
        save_img = pil_img.convert("RGB")
    if fmt_upper in ("JPEG", "JPG"):
        save_img.save(buf, format="JPEG", quality=max(1, min(100, quality)), optimize=True)
    else:
        save_img.save(buf, format=fmt_upper)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    mime = "image/jpeg" if fmt_upper in ("JPEG", "JPG") else f"image/{fmt.lower()}"
    return f"data:{mime};base64,{b64}"


def qimage_to_data_url(qimg: QImage, max_edge: int = 0, fmt: str = "PNG", quality: int = 85) -> str:
    """
    将 QImage 编码为标准图片 Data URL，默认使用 PNG。
    若指定 `max_edge > 0` 且图像最长边超过该阈值，则按比例缩放以控制请求载荷大小。
    """
    pil_img = qimage_to_pil(qimg)
    if max_edge > 0 and max(pil_img.size) > max_edge:
        pil_img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return pil_to_data_url(pil_img, fmt=fmt, quality=quality)


def has_effective_mask(mask_qimg: Optional[QImage]) -> bool:
    """检测画笔蒙版图层中是否包含有效非透明涂抹像素。"""
    if mask_qimg is None or mask_qimg.isNull():
        return False
    pil_mask = qimage_to_pil(mask_qimg)
    alpha_band = pil_mask.getchannel("A")
    extrema = alpha_band.getextrema()
    return extrema is not None and extrema[1] > 10


def compose_spatial_annotation_guide(
    base_qimg: QImage,
    annotations: List[SpatialAnnotation],
) -> QImage:
    """在原图副本上叠加编号位置框，用于模型定位，不改动用户底图或局部蒙版。"""
    if base_qimg is None or base_qimg.isNull():
        raise ValueError("位置标注引导图需要有效底图")
    guide = base_qimg.convertToFormat(QImage.Format.Format_ARGB32).copy()
    width, height = guide.width(), guide.height()
    scale = max(1.0, max(width, height) / MAX_API_IMAGE_EDGE)
    painter = QPainter(guide)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(max(16, int(round(22 * scale))))
    painter.setFont(font)
    line_width = max(3.0, 3.0 * scale)
    badge_size = 34.0 * scale

    for index, item in enumerate(annotations, start=1):
        xmin, ymin, xmax, ymax = item.normalized_rect()
        rect = QRectF(xmin * width, ymin * height, (xmax - xmin) * width, (ymax - ymin) * height)
        painter.setPen(QPen(QColor("#FFE600"), line_width))
        painter.setBrush(QColor(255, 230, 0, 22))
        if item.shape == "ellipse":
            painter.drawEllipse(rect)
        elif item.shape == "polygon" and len(item.points) >= 3:
            path = QPainterPath()
            for point_index, (px, py) in enumerate(item.normalized_points()):
                point = QPointF(px * width, py * height)
                path.moveTo(point) if point_index == 0 else path.lineTo(point)
            path.closeSubpath()
            painter.drawPath(path)
        else:
            painter.drawRect(rect)

        badge = QRectF(rect.left(), rect.top(), badge_size, badge_size)
        painter.setPen(QPen(QColor("#171A20"), max(1.0, scale)))
        painter.setBrush(QColor("#F04452"))
        painter.drawEllipse(badge)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(index))

    painter.end()
    return guide


def compose_guided_and_bw_mask(
    base_qimg: QImage,
    brush_mask_qimg: Optional[QImage],
    selected_bboxes: List[BBoxItem],
) -> Tuple[QImage, QImage]:
    """
    根据底图、画笔涂抹层和智能点选热区，在后台自动合成：
    1. 带半透明红色高亮标记的视觉引导图 (`guided_qimg`)
    2. 黑底白区的二值遮罩 Mask 图 (`bw_mask_qimg`)

    说明：若用户同时点选了部位和进行了画笔涂抹，二者会共同合并进引导区域。
    """
    if base_qimg.isNull():
        raise ValueError("底图不能为空")

    width = base_qimg.width()
    height = base_qimg.height()

    # 1. 初始化视觉引导图（底图复制）和黑白 Mask 图（纯黑底）
    guided_pil = qimage_to_pil(base_qimg).convert("RGBA")
    mask_alpha_canvas = Image.new("L", (width, height), 0)

    # 2. 叠加画笔涂抹区域（提取 Alpha 通道二值化）
    if brush_mask_qimg is not None and not brush_mask_qimg.isNull():
        brush_pil = qimage_to_pil(brush_mask_qimg)
        if brush_pil.size != (width, height):
            brush_pil = brush_pil.resize((width, height), Image.Resampling.BILINEAR)
        brush_alpha = brush_pil.getchannel("A")
        # 只要画笔 Alpha > 10 即视为有效选区
        brush_binary = brush_alpha.point(lambda p: 255 if p > 10 else 0)
        mask_alpha_canvas = Image.composite(
            Image.new("L", (width, height), 255),
            mask_alpha_canvas,
            brush_binary,
        )

    # 3. 叠加智能点选部位的边界框区域
    selected_items = [b for b in selected_bboxes if b.selected]
    if selected_items:
        bbox_draw = ImageDraw.Draw(mask_alpha_canvas)
        for item in selected_items:
            x, y, w, h = item.to_pixel_rect(width, height)
            bbox_draw.rectangle([x, y, x + w, y + h], fill=255)

    # 4. 生成标准黑白二值 Mask 图（RGB 黑底白区）
    bw_mask_pil = Image.merge(
        "RGB",
        (mask_alpha_canvas, mask_alpha_canvas, mask_alpha_canvas),
    )

    # 5. 生成半透明红色视觉引导图（统一半透明亮红色叠加 + 边界描边增强可见度）
    red_fill_alpha = mask_alpha_canvas.point(lambda p: 130 if p > 127 else 0)
    red_overlay = Image.new("RGBA", (width, height), (255, 42, 42, 0))
    red_overlay.putalpha(red_fill_alpha)
    guided_pil = Image.alpha_composite(guided_pil, red_overlay)

    # 若存在选中热区，额外绘制清晰的亮红色边框增强定位提示
    if selected_items:
        guided_draw = ImageDraw.Draw(guided_pil)
        stroke_w = max(2, min(8, int(round(max(width, height) * 0.004))))
        for item in selected_items:
            x, y, w, h = item.to_pixel_rect(width, height)
            guided_draw.rectangle(
                [x, y, x + w, y + h],
                outline=(255, 50, 50, 235),
                width=stroke_w,
            )

    return pil_to_qimage(guided_pil), pil_to_qimage(bw_mask_pil)


def infer_aspect_ratio_label(width: int, height: int) -> str:
    """根据给定图像像素宽高推算最接近的标准比例或最简整数比字符串。"""
    if width <= 0 or height <= 0:
        return "1:1"
    ratio = width / height
    known = [
        ("1:1", 1.0),
        ("16:9", 16 / 9),
        ("9:16", 9 / 16),
        ("4:3", 4 / 3),
        ("3:4", 3 / 4),
        ("3:2", 3 / 2),
        ("2:3", 2 / 3),
        ("21:9", 21 / 9),
    ]
    for label, target in known:
        if abs(ratio - target) / target <= 0.03:
            return label
    divisor = math.gcd(width, height)
    rw = max(1, width // divisor)
    rh = max(1, height // divisor)
    if rw > 30 or rh > 30:
        return f"{width}:{height}"
    return f"{rw}:{rh}"


def create_blank_qimage(width: int, height: int, fill_color: QColor) -> QImage:
    """创建指定尺寸和底色的独立空白 QImage。"""
    img = QImage(max(16, width), max(16, height), QImage.Format.Format_RGBA8888)
    img.fill(fill_color)
    return img


def paint_stroke_on_mask(
    mask_qimg: QImage,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    brush_size: int,
    erase: bool = False,
) -> None:
    """在透明涂抹层 QImage 上绘制单段平滑圆形笔触（供画布与测试复用）。"""
    painter = QPainter(mask_qimg)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if erase:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        pen = QPen(QColor(0, 0, 0, 0), max(1, brush_size))
    else:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        # 内部涂抹层使用统一半透明高亮红色，避免同一区域重复涂抹导致透明度叠加过深
        pen = QPen(QColor(255, 68, 68, 135), max(1, brush_size))
    pen.setCapStyle(pen.capStyle().RoundCap)
    pen.setJoinStyle(pen.joinStyle().RoundJoin)
    painter.setPen(pen)
    if abs(x1 - x2) < 0.01 and abs(y1 - y2) < 0.01:
        painter.drawPoint(int(round(x1)), int(round(y1)))
    else:
        painter.drawLine(int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2)))
    painter.end()


def extract_region_dominant_colors(
    base_qimg: Optional[QImage],
    box: BBoxItem,
    count: int = 2,
) -> List[str]:
    """
    从底图对应部位矩形范围内提取最具代表性的主色调 `#RRGGBB` 列表，
    用于在左侧“重新着色”面板中直接展示物体原色圆点。
    """
    defaults = ["#CFCBC4", "#E2DFD7"][:count]
    if base_qimg is None or base_qimg.isNull():
        return defaults

    try:
        pil_img = qimage_to_pil(base_qimg).convert("RGB")
        x, y, w, h = box.to_pixel_rect(pil_img.width, pil_img.height)
        # 内缩 15% 避开边缘背景干扰，聚焦物体主体中心色彩
        pad_x = int(w * 0.15)
        pad_y = int(h * 0.15)
        cx1 = max(0, min(pil_img.width - 1, x + pad_x))
        cy1 = max(0, min(pil_img.height - 1, y + pad_y))
        cx2 = max(cx1 + 1, min(pil_img.width, x + w - pad_x))
        cy2 = max(cy1 + 1, min(pil_img.height, y + h - pad_y))
        crop = pil_img.crop((cx1, cy1, cx2, cy2))
        crop.thumbnail((64, 64), Image.Resampling.BILINEAR)

        quantized = crop.quantize(colors=max(4, count + 2), method=Image.Quantize.MEDIANCUT)
        palette = quantized.getpalette() or []
        color_counts = sorted(quantized.getcolors() or [], key=lambda item: item[0], reverse=True)

        picked: List[str] = []
        picked_rgb: List[Tuple[int, int, int]] = []
        for _, color_idx in color_counts:
            base = color_idx * 3
            if base + 2 >= len(palette):
                continue
            r, g, b = palette[base], palette[base + 1], palette[base + 2]
            # 过滤掉视觉上过于接近的重复色调，保证圆点色块有清晰区分度
            if any(abs(r - pr) + abs(g - pg) + abs(b - pb) < 28 for pr, pg, pb in picked_rgb):
                continue
            picked_rgb.append((r, g, b))
            picked.append(f"#{r:02X}{g:02X}{b:02X}")
            if len(picked) >= count:
                break

        while len(picked) < count:
            picked.append(defaults[len(picked) % len(defaults)])
        return picked
    except Exception:
        return defaults


def describe_color_zh(color: QColor) -> str:
    """将 QColor 转换为自然精准的中文颜色描述（供生图模型准确变色）。"""
    h = color.hue()        # -1 表示无彩色（黑白灰），0~359 表示色相
    s = color.saturation() # 0~255
    v = color.value()      # 0~255

    if s < 22 or h < 0:
        if v >= 235:
            tone = "纯白色"
        elif v >= 195:
            tone = "浅灰白色"
        elif v >= 120:
            tone = "中性灰色"
        elif v >= 55:
            tone = "深炭灰色"
        else:
            tone = "纯黑色"
        return f"{tone} ({color.name().upper()})"

    # 根据色相判断基础色名
    if h < 15 or h >= 345:
        hue_name = "红色"
    elif h < 42:
        hue_name = "橙色" if s > 90 else "浅米棕色"
    elif h < 66:
        hue_name = "黄色" if s > 95 else "米白色"
    elif h < 155:
        hue_name = "绿色"
    elif h < 195:
        hue_name = "青色"
    elif h < 250:
        hue_name = "蓝色"
    elif h < 290:
        hue_name = "紫色"
    else:
        hue_name = "洋红色"

    prefix = ""
    if v < 90:
        prefix = "深"
    elif v > 205 and s < 110:
        prefix = "浅"
    elif s < 85:
        prefix = "莫兰迪灰"

    return f"{prefix}{hue_name} ({color.name().upper()})"
