# -*- coding: utf-8 -*-
"""核心配置、历史栈、响应解析与蒙版编解码单元测试。"""

import base64
import io
from pathlib import Path

from PIL import Image
from PySide6.QtGui import QColor, QImage

from app.api.image_codec import (
    compose_guided_and_bw_mask,
    create_blank_qimage,
    has_effective_mask,
    infer_aspect_ratio_label,
    paint_stroke_on_mask,
    pil_to_data_url,
    qimage_to_pil,
)
from app.api.prompt_builder import build_analyze_messages, build_generation_messages
from app.api.response_parser import (
    decode_data_url_or_b64,
    extract_images_from_response,
    parse_bboxes_from_text,
)
from app.canvas.mask_overlay import hit_test_bboxes
from app.core.config_manager import ConfigManager, normalize_base_url
from app.core.history_manager import CanvasSnapshot, SessionHistoryManager, UndoRedoStack
from app.core.models import BBoxItem, EditMode, GenerateParams, MaskSendStrategy


def _make_sample_png_b64(color=(30, 120, 210), size=(64, 64)) -> str:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_normalize_base_url_variants():
    assert normalize_base_url("https://yuangeluyou.com") == "https://yuangeluyou.com/v1"
    assert normalize_base_url("https://yuangeluyou.com/") == "https://yuangeluyou.com/v1"
    assert normalize_base_url("https://yuangeluyou.com/v1") == "https://yuangeluyou.com/v1"
    assert normalize_base_url("https://yuangeluyou.com/v1/") == "https://yuangeluyou.com/v1"
    assert normalize_base_url("https://yuangeluyou.com/v1/chat/completions") == "https://yuangeluyou.com/v1"
    assert normalize_base_url("") == "https://yuangeluyou.com/v1"


def test_config_manager_persistence(tmp_path: Path):
    cfg_file = tmp_path / "config.json"
    mgr = ConfigManager(cfg_file)
    assert mgr.config.base_url == "https://yuangeluyou.com/v1"
    assert mgr.config.model == "gemini-nano-banana-3"

    mgr.config.base_url = "https://custom.example.com/"
    mgr.config.api_key = "sk-test-12345"
    mgr.config.model = "custom-banana-pro"
    mgr.save()

    reloaded = ConfigManager(cfg_file)
    assert reloaded.config.base_url == "https://custom.example.com/v1"
    assert reloaded.config.api_key == "sk-test-12345"
    assert reloaded.config.model == "custom-banana-pro"
    assert "custom-banana-pro" in reloaded.config.cached_models


def test_undo_redo_stack_and_session_history(tmp_path: Path):
    stack = UndoRedoStack(max_steps=5)
    img1 = create_blank_qimage(64, 64, QColor("#111111"))
    img2 = create_blank_qimage(64, 64, QColor("#222222"))
    mask1 = create_blank_qimage(64, 64, QColor(0, 0, 0, 0))

    stack.reset(CanvasSnapshot(img1, img1, mask1, [], EditMode.INPAINT, "基线"))
    assert not stack.can_undo
    assert not stack.can_redo

    stack.push(CanvasSnapshot(img2, img1, mask1, [], EditMode.INPAINT, "步骤2"))
    assert stack.can_undo
    assert not stack.can_redo

    undone = stack.undo()
    assert undone is not None
    assert undone.description == "基线"
    assert stack.can_redo

    redone = stack.redo()
    assert redone is not None
    assert redone.description == "步骤2"

    # 测试本地生成历史持久化
    hist = SessionHistoryManager(tmp_path / "outputs")
    entry = hist.save_generated_image(
        img2,
        prompt="赛博朋克客厅",
        mode=EditMode.TEXT_TO_IMAGE.value,
        aspect_ratio="16:9",
        resolution="2K",
    )
    assert Path(entry.image_path).exists()
    reloaded_hist = SessionHistoryManager(tmp_path / "outputs")
    assert len(reloaded_hist.entries) == 1
    assert reloaded_hist.entries[0].prompt == "赛博朋克客厅"


def test_extract_images_multi_formats():
    b64 = _make_sample_png_b64()
    data_url = f"data:image/png;base64,{b64}"

    # 1. Markdown URL + Base64 Data URL 混合
    payload1 = {
        "choices": [
            {
                "message": {
                    "content": f"生成好了：\n![img1](https://cdn.example.com/a.png)\n![img2]({data_url})"
                }
            }
        ]
    }
    imgs1 = extract_images_from_response(payload1)
    assert len(imgs1) == 2
    assert imgs1[0].kind == "url" and imgs1[0].value == "https://cdn.example.com/a.png"
    assert imgs1[1].kind == "data_url"
    assert len(decode_data_url_or_b64(imgs1[1].value)) > 20

    # 2. 标准 data[].b64_json & url
    payload2 = {"data": [{"b64_json": b64}, {"url": "https://cdn.example.com/b.webp"}]}
    imgs2 = extract_images_from_response(payload2)
    assert len(imgs2) == 2
    assert imgs2[0].kind == "b64"
    assert imgs2[1].kind == "url"

    # 3. 多模态 list content + inline_data
    payload3 = {
        "choices": [
            {
                "message": {
                    "content": [
                        {"type": "text", "text": "结果如下"},
                        {"type": "image_url", "image_url": {"url": "https://cdn.example.com/c.jpg"}},
                        {"inline_data": {"mime_type": "image/png", "data": b64}},
                    ]
                }
            }
        ]
    }
    imgs3 = extract_images_from_response(payload3)
    assert len(imgs3) == 2


def test_parse_bboxes_three_coordinate_systems():
    # 0~1000 坐标系 + think 干扰 + 代码块
    text_1000 = """
    <thought>先分析画面...</thought>
    ```json
    [
      {"name": "橱柜", "bbox": [100, 200, 500, 800]},
      {"name": "台灯", "bbox": [300, 150, 200, 100]}
    ]
    ```
    """
    boxes = parse_bboxes_from_text(text_1000, 1920, 1080)
    assert len(boxes) == 2
    assert boxes[0].name == "橱柜"
    assert abs(boxes[0].ymin - 0.1) < 1e-6
    assert abs(boxes[0].xmax - 0.8) < 1e-6
    # 倒置坐标已自动修正
    assert boxes[1].ymin < boxes[1].ymax and boxes[1].xmin < boxes[1].xmax

    # 0~1 小数坐标系
    text_unit = '[{"name": "沙发", "bbox": [0.25, 0.1, 0.75, 0.9]}]'
    boxes_unit = parse_bboxes_from_text(text_unit, 1000, 1000)
    assert len(boxes_unit) == 1
    assert abs(boxes_unit[0].ymax - 0.75) < 1e-6

    # 像素坐标系
    text_px = '[{"name": "窗户", "bbox": [108, 192, 540, 1536]}]'
    boxes_px = parse_bboxes_from_text(text_px, 1920, 1080)
    assert len(boxes_px) == 1
    assert abs(boxes_px[0].ymin - 0.1) < 1e-4
    assert abs(boxes_px[0].xmax - 0.8) < 1e-4

    # 真实模型偶发局部语法畸形（缺失括号/混入 ymin_ 前缀/box 别名/末尾截断）容错抢救
    broken_real_sample = (
        '[{"name": "吊柜", "bbox": [254, 107, 477, 703]}, '
        '{"name": "水龙头", "bbox": {"ymin_556, "xmin_821, "ymax_681, "xmax_902]}, '
        '{"name": "电水壶", "box": [576, 584, 622, 625]}, '
        '{"name": "调料架", "bbox": [550'
    )
    salvaged = parse_bboxes_from_text(broken_real_sample, 1000, 1000)
    assert [b.name for b in salvaged] == ["吊柜", "水龙头", "电水壶"]
    assert abs(salvaged[1].ymin - 0.556) < 1e-6
    assert abs(salvaged[1].xmax - 0.902) < 1e-6
    assert abs(salvaged[2].xmin - 0.584) < 1e-6


def test_compose_guided_and_bw_mask_and_prompt_builder():
    base = create_blank_qimage(200, 200, QColor("#204060"))
    mask = create_blank_qimage(200, 200, QColor(0, 0, 0, 0))
    assert not has_effective_mask(mask)

    paint_stroke_on_mask(mask, 20, 20, 60, 60, brush_size=24, erase=False)
    assert has_effective_mask(mask)

    box = BBoxItem(name="橱柜", ymin=0.5, xmin=0.5, ymax=0.9, xmax=0.9, selected=True)
    guided, bw = compose_guided_and_bw_mask(base, mask, [box])

    bw_pil = qimage_to_pil(bw)
    guided_pil = qimage_to_pil(guided)
    # 画笔区域与选中 BBox 区域在黑白 Mask 中均为纯白，未选中角落为纯黑
    assert bw_pil.getpixel((40, 40))[0] == 255
    assert bw_pil.getpixel((140, 140))[0] == 255
    assert bw_pil.getpixel((195, 5))[0] == 0
    # 视觉引导图在选中点位明显呈现红色高亮叠加
    r, g, b, _ = guided_pil.getpixel((40, 40))
    assert r > b

    params = GenerateParams(
        prompt="换成原木色极简面板",
        mode=EditMode.INPAINT,
        aspect_ratio="原图比例",
        resolution="2K",
    )
    msgs = build_generation_messages(
        params=params,
        base_image=base,
        brush_mask=mask,
        bboxes=[box],
        mask_strategy=MaskSendStrategy.DUAL_GUIDED,
    )
    content = msgs[0]["content"]
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    assert "严格保持原图中未标记区域" in content[0]["text"]
    assert "橱柜" in content[0]["text"]
    assert "2K" in content[0]["text"]
    # 双图引导应包含两张 image_url
    img_blocks = [c for c in content if c["type"] == "image_url"]
    assert len(img_blocks) == 2
    assert img_blocks[0]["image_url"]["url"].startswith("data:image/png;base64,")

    # 智能分析消息构造
    analyze_msgs = build_analyze_messages(base)
    assert len(analyze_msgs[0]["content"]) == 2
    assert infer_aspect_ratio_label(1920, 1080) == "16:9"


def test_hit_test_bboxes_only_center_dots():
    outer = BBoxItem(name="整面橱柜", ymin=0.1, xmin=0.1, ymax=0.9, xmax=0.9)
    inner = BBoxItem(name="水龙头", ymin=0.4, xmin=0.4, ymax=0.5, xmax=0.5)
    idx = hit_test_bboxes([outer, inner], 0.45, 0.45)
    assert idx == 1
    idx_outer = hit_test_bboxes([outer, inner], 0.5, 0.5)
    assert idx_outer == 0
    assert hit_test_bboxes([outer, inner], 0.2, 0.2) is None
    assert hit_test_bboxes([outer, inner], 0.99, 0.99) is None
