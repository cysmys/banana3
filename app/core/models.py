# -*- coding: utf-8 -*-
"""应用核心数据模型与枚举定义。"""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple


class EditMode(str, Enum):
    """修图与生成工作模式。"""

    TEXT_TO_IMAGE = "text_to_image"      # 文生图（空白画布）
    IMAGE_TO_IMAGE = "image_to_image"    # 全图图生图 / 全局修改
    INPAINT = "inpaint"                  # 局部涂抹 / 点选部位局部重绘
    CUTOUT = "cutout"                    # 一键拆解部位 / 抠图模式
    UPSCALE = "upscale"                  # 全图增强 / 细节放大 (2K/4K)


class CanvasTool(str, Enum):
    """画布交互工具枚举。"""

    SELECT_PAN = "select_pan"  # 选择热区 / 拖拽平移
    BRUSH = "brush"            # 局部涂抹画笔
    ERASER = "eraser"          # 选区橡皮擦
    ANNOTATE = "annotate"      # 家具/软装空间位置标注


class MaskSendStrategy(str, Enum):
    """局部修图图像引导发送策略。"""

    DUAL_GUIDED = "dual_guided"      # 原图 + 半透明红色高亮视觉引导图（默认，最稳妥）
    DUAL_BW_MASK = "dual_bw_mask"    # 原图 + 黑白二值遮罩 Mask 图
    SINGLE_GUIDED = "single_guided"  # 仅发送带半透明红色高亮的引导图


@dataclass
class AppConfig:
    """应用持久化配置模型。"""

    base_url: str = "https://yuangeluyou.com/v1"
    api_key: str = ""
    model: str = "gemini-nano-banana-3"
    vision_model: str = ""  # 智能分析与点选部位专用多模态识别模型（留空时自动优选非生图模型）
    cached_models: List[str] = field(default_factory=lambda: ["gemini-nano-banana-3"])
    timeout_seconds: int = 180
    mask_strategy: str = MaskSendStrategy.DUAL_GUIDED.value
    send_extra_params: bool = False
    outputs_dir: str = "outputs"
    quota_warning_threshold_cny: float = 20.0


@dataclass
class BBoxItem:
    """智能画面分析识别出的部位边界框（采用 0.0~1.0 归一化坐标）。"""

    name: str
    ymin: float
    xmin: float
    ymax: float
    xmax: float
    selected: bool = False
    description: str = ""
    dominant_colors: List[str] = field(default_factory=list)

    @property
    def center_norm(self) -> Tuple[float, float]:
        """返回该部位在画布上的归一化中心点坐标 (cx, cy)。"""
        return (self.xmin + self.xmax) * 0.5, (self.ymin + self.ymax) * 0.5

    def to_pixel_rect(self, width: int, height: int) -> Tuple[int, int, int, int]:
        """将归一化坐标转换为图像像素矩形 (x, y, w, h)。"""
        x1 = max(0, min(width, int(round(self.xmin * width))))
        y1 = max(0, min(height, int(round(self.ymin * height))))
        x2 = max(0, min(width, int(round(self.xmax * width))))
        y2 = max(0, min(height, int(round(self.ymax * height))))
        return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


@dataclass(frozen=True)
class SpatialAnnotation:
    """用于在原图上规划家具/软装位置的归一化形状标注。"""

    xmin: float
    ymin: float
    xmax: float
    ymax: float
    name: str
    description: str
    shape: str = "rect"  # rect | ellipse | polygon
    points: Tuple[Tuple[float, float], ...] = ()

    def normalized_rect(self) -> Tuple[float, float, float, float]:
        return (
            max(0.0, min(1.0, self.xmin)),
            max(0.0, min(1.0, self.ymin)),
            max(0.0, min(1.0, self.xmax)),
            max(0.0, min(1.0, self.ymax)),
        )

    def normalized_points(self) -> Tuple[Tuple[float, float], ...]:
        if self.shape != "polygon" or not self.points:
            xmin, ymin, xmax, ymax = self.normalized_rect()
            return ((xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax))
        return tuple((max(0.0, min(1.0, x)), max(0.0, min(1.0, y))) for x, y in self.points)


@dataclass
class GenerateParams:
    """单次 AI 生图/修图请求参数。"""

    prompt: str
    mode: EditMode = EditMode.TEXT_TO_IMAGE
    aspect_ratio: str = "1:1"      # 支持 1:1, 16:9, 9:16, 4:3, 3:4, 原图比例
    resolution: str = "1K"         # 支持 1K, 2K, 4K
    count: int = 1                 # 生成数量 1~4
    selected_region_name: str = "" # 智能点选选中的部位名称
    recolor_hex: str = ""          # 重新着色目标色值 (#RRGGBB)
    recolor_name: str = ""         # 重新着色中文语义描述
    style_name: str = ""           # 选中的风格预设名称
    style_prompt: str = ""          # 风格预设提示词
    style_image_path: str = ""      # 风格参考图本地路径
    prompt_style_name: str = ""      # 输入框下方风格预设名称（仅提示词）
    prompt_style_prompt: str = ""    # 输入框下方风格预设提示词
    camera_direction: str = ""       # 左侧 / 右侧
    camera_angle: int = 0              # 水平视角档位：25 / 45 / 70 度
    annotation_reference_path: str = "" # 空间标注物品参考图（本地临时 JPG）


@dataclass
class HistoryEntry:
    """右侧历史记录栏展示的会话输出条目。"""

    entry_id: str
    timestamp: str
    image_path: str
    prompt: str
    mode: str
    aspect_ratio: str
    resolution: str
    width: int = 0
    height: int = 0
    note: str = ""
    annotations: List[SpatialAnnotation] = field(default_factory=list)
