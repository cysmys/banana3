# -*- coding: utf-8 -*-
"""智能热区命中检测与呼吸圆点坐标辅助计算逻辑。"""

from typing import List, Optional, Tuple

from app.core.models import BBoxItem


def hit_test_bboxes(
    bboxes: List[BBoxItem],
    norm_x: float,
    norm_y: float,
    dot_radius_nx: float = 0.03,
    dot_radius_ny: float = 0.03,
) -> Optional[int]:
    """
    根据归一化坐标 `(norm_x, norm_y)` 查找命中的部位索引：
    仅命中中心白色呼吸圆点周围的交互区域，避免不可见的边界框继续拦截画布操作。
    """
    if not bboxes or norm_x < 0.0 or norm_x > 1.0 or norm_y < 0.0 or norm_y > 1.0:
        return None

    # 1. 优先匹配呼吸圆点点击范围
    rx = max(1e-4, dot_radius_nx)
    ry = max(1e-4, dot_radius_ny)
    dot_hits: List[Tuple[float, int]] = []
    for idx, box in enumerate(bboxes):
        cx, cy = box.center_norm
        dx = (norm_x - cx) / rx
        dy = (norm_y - cy) / ry
        dist_sq = dx * dx + dy * dy
        # 选中状态下圆点更大，相应放大点击容差
        limit = 1.65 if box.selected else 1.0
        if dist_sq <= limit * limit:
            dot_hits.append((dist_sq, idx))

    if dot_hits:
        dot_hits.sort(key=lambda pair: pair[0])
        return dot_hits[0][1]

    return None


def dot_hit_radii_norm(width: int, height: int, zoom_factor: float, screen_px: float = 22.0) -> Tuple[float, float]:
    """将屏幕像素点击半径换算为图像归一化点击容差。"""
    scene_px = screen_px / max(0.1, zoom_factor)
    return scene_px / max(1, width), scene_px / max(1, height)
