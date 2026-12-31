# -*- coding: utf-8 -*-
"""针对文生图、局部涂抹重绘、智能分析、抠图拆解与超清放大的提示词工程构造器。"""

from typing import Dict, List, Optional

from PySide6.QtGui import QImage

from app.api.camera_prompt import DEFAULT_CAMERA_PROMPT
from app.api.pillow_codec import PHOTO_QUALITY, GUIDE_QUALITY
from app.api.image_codec import (
    MAX_API_IMAGE_EDGE,
    compose_guided_and_bw_mask,
    compose_spatial_annotation_guide,
    has_effective_mask,
    infer_aspect_ratio_label,
    qimage_to_data_url,
)
from app.core.models import BBoxItem, EditMode, GenerateParams, MaskSendStrategy, SpatialAnnotation

# 分辨率档位对应的画质与像素描述约束
_RESOLUTION_GUIDE: Dict[str, str] = {
    "1K": "输出清晰锐利的标准高清图像（约 1024px 长边规格）",
    "2K": "输出 2K 高清分辨率图像（约 2048px 长边规格），纹理细腻清晰",
    "4K": "输出 4K 超高清分辨率图像（约 3840px 长边规格），呈现极致微表面细节与专业摄影级锐度",
}


def build_ratio_and_res_constraint(
    aspect_ratio: str,
    resolution: str,
    base_image: Optional[QImage] = None,
) -> str:
    """构建画幅比例与输出分辨率约束短语。"""
    ratio_text = aspect_ratio
    if aspect_ratio == "原图比例":
        if base_image is not None and not base_image.isNull():
            ratio_text = infer_aspect_ratio_label(base_image.width(), base_image.height())
        else:
            ratio_text = "1:1"
    res_desc = _RESOLUTION_GUIDE.get(resolution, _RESOLUTION_GUIDE["1K"])
    return f"画面比例严格保持 {ratio_text}，{res_desc}。"


DEFAULT_ANALYSIS_PROMPT = "请仔细分析这张图片中的主要物体、背景元素以及可独立修改的局部区域/部位。"


ANALYSIS_PROMPT_SUFFIX = (
    "\n严格仅返回一个合法的 JSON 数组（不要输出任何额外解释文字或 Markdown 注释），"
    "列出 5 到 10 个最有代表性的物体或部位。\n"
    "每个元素必须严格遵循如下格式：\n"
    '[{"name": "橱柜", "desc": "浅米色现代定制厨房橱柜组，包括吊柜与地柜", "bbox": [ymin, xmin, ymax, xmax]}]\n'
    "其中：\n"
    "1. `name` 使用简洁准确的中文名称；\n"
    "2. `desc` 用一句简洁中文概括该部位当前的颜色、材质与外观特征；\n"
    "3. `bbox` 为 [ymin, xmin, ymax, xmax]，采用 0 到 1000 的整数归一化坐标（左上角为 [0,0]，右下角为 [1000,1000]）。"
)


def _model_image(image: QImage, compact: bool, *, guide: bool = False) -> str:
    if not compact:
        return qimage_to_data_url(image, max_edge=MAX_API_IMAGE_EDGE)
    return qimage_to_data_url(image, max_edge=MAX_API_IMAGE_EDGE, fmt="JPEG",
                              quality=GUIDE_QUALITY if guide else PHOTO_QUALITY,
                              sharp_edges=guide, preserve_alpha=True)


def build_analyze_messages(base_image: QImage, *, prompt: str = DEFAULT_ANALYSIS_PROMPT,
                           compact: bool = False) -> List[dict]:
    """构造【智能分析画面物体与部位】的多模态消息列表（含部位名称、简短外观描述与 0~1000 归一化框）。"""
    data_url = _model_image(base_image, compact)
    instruction = prompt + ANALYSIS_PROMPT_SUFFIX
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": instruction},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }
    ]


def build_generation_messages(
    params: GenerateParams,
    base_image: Optional[QImage],
    brush_mask: Optional[QImage],
    bboxes: List[BBoxItem],
    mask_strategy: MaskSendStrategy = MaskSendStrategy.DUAL_GUIDED,
    annotations: Optional[List[SpatialAnnotation]] = None,
    annotation_guide_image: Optional[QImage] = None,
    annotation_reference_image: Optional[QImage] = None,
    annotation_references: Optional[dict[int, QImage]] = None,
    camera_prompt_template: str = DEFAULT_CAMERA_PROMPT,
    camera_subject: str = "",
    compact: bool = False,
) -> List[dict]:
    """
    根据当前工作模式、画布底图、画笔涂抹层和智能点选部位，构造精准的 OpenAI 兼容多模态消息体。
    """
    user_text = params.prompt.strip()
    if params.prompt_style_prompt:
        style_note = f"风格要求（{params.prompt_style_name or '已选风格'}）：{params.prompt_style_prompt.strip()}"
        user_text = f"{user_text}\n{style_note}".strip() if user_text else style_note
    constraint = build_ratio_and_res_constraint(params.aspect_ratio, params.resolution, base_image)

    # 场景 1：无底图或显式文生图模式
    if base_image is None or base_image.isNull() or params.mode == EditMode.TEXT_TO_IMAGE:
        full_prompt = (
            f"{user_text}\n"
            f"生成要求：{constraint} 请直接生成并输出最终完整高质量图像。"
        )
        return [{"role": "user", "content": full_prompt}]

    selected_bboxes = [b for b in bboxes if b.selected]
    has_brush = has_effective_mask(brush_mask)
    has_local_target = has_brush or bool(selected_bboxes)

    # 定位区域文字描述
    region_parts: List[str] = []
    if has_brush:
        region_parts.append("红色高亮涂抹区域")
    if selected_bboxes:
        names = "、".join(f'"{b.name}"' for b in selected_bboxes)
        region_parts.append(f"指定的{names}部位")
    elif params.selected_region_name:
        region_parts.append(f'指定的"{params.selected_region_name}"部位')
    region_label = "及".join(region_parts) if region_parts else "目标局部区域"

    base_url = _model_image(base_image, compact)

    # 水平机位改视角：只改变左右方位，不要求俯仰变化或局部蒙版编辑。
    if params.camera_direction in ("左侧", "右侧") and 1 <= params.camera_angle <= 90:
        direction = params.camera_direction
        if "{subject}" in camera_prompt_template:
            direction = direction.removesuffix("侧")
        angle_prompt = camera_prompt_template.replace("{direction}", direction).replace(
            "{angle}", str(params.camera_angle))
        if "{subject}" in angle_prompt:
            angle_prompt = angle_prompt.replace("{subject}", camera_subject.strip() or "房间整体")
        elif camera_subject.strip():
            angle_prompt += f"拍摄主体为{camera_subject.strip()}。"
        extra_note = f"用户补充要求：{user_text}。" if user_text else ""
        return [{
            "role": "user",
            "content": [{
                "type": "text",
                "text": f"{angle_prompt}{extra_note}{constraint} 请直接输出改变机位后的完整室内效果图。",
            }, {
                "type": "image_url",
                "image_url": {"url": base_url},
            }],
        }]

    # 调整风格预设图片只用于界面展示，请求仅发送风格提示词。
    if params.style_prompt or params.style_name:
        style_description = params.style_prompt.strip() or f"采用“{params.style_name}”风格。"
        user_extra = f"用户补充要求：{user_text}。" if user_text else ""
        style_prompt = (
            "请将第一张当前室内照片转换为指定的装修视觉风格。\n"
            f"目标风格：{style_description}\n"
            "严格保留原图的房间结构、墙体、门窗、开口、相机视角、空间比例与家具位置；"
            "只调整装修风格、表面材质、配色、软装细节与光影氛围。"
            f"{user_extra}{constraint} 请直接输出完整效果图，不要保留参考图或标记，不要输出说明文字。"
        )
        content = [
            {"type": "text", "text": style_prompt},
            {"type": "image_url", "image_url": {"url": base_url}},
        ]
        return [{"role": "user", "content": content}]

    # 场景 2：全图增强 / 细节放大 (Upscale 2K/4K)
    if params.mode == EditMode.UPSCALE:
        extra_note = f"补充要求：{user_text}。" if user_text else ""
        upscale_prompt = (
            "请对这张原图进行全图画质增强与超清细节重绘放大。"
            "严格保持原图的构图、人物/物体形态、色彩基调和所有语义内容完全一致，"
            "显著提升图像清晰度、材质纹理真实感、光影层次与边缘锐度，消除模糊与噪点。"
            f"{extra_note}{constraint} 请直接输出增强后的完整高清图片。"
        )
        return [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": upscale_prompt},
                    {"type": "image_url", "image_url": {"url": base_url}},
                ],
            }
        ]

    # 场景 3：一键拆解部位 / 抠图模式
    if params.mode == EditMode.CUTOUT:
        if has_local_target:
            guided_qimg, bw_qimg = compose_guided_and_bw_mask(base_image, brush_mask, selected_bboxes)
            guided_url = qimage_to_data_url(guided_qimg, max_edge=MAX_API_IMAGE_EDGE)
            bw_url = qimage_to_data_url(bw_qimg, max_edge=MAX_API_IMAGE_EDGE)
            target_desc = region_label
            user_extra = f"用户补充要求：{user_text}。" if user_text else ""
            cutout_prompt = (
                f"任务：精准主体抠图与部位拆解。\n"
                f"第一张图是原始图像，第二张图标记了需要单独提取的[{target_desc}]。\n"
                f"请将[{target_desc}]完整、干净地从原图中拆解抠出，保持该主体的原有材质、光影和完整轮廓细节，"
                f"去除所有无关背景与遮挡杂物，置于纯净简洁的纯白或浅灰工作室背景中居中呈现，"
                f"绝对不要保留红色标记或框线。{user_extra}{constraint} 请直接输出拆解后的高清图片。"
            )
            second_url = bw_url if mask_strategy == MaskSendStrategy.DUAL_BW_MASK else guided_url
            content_blocks = [
                {"type": "text", "text": cutout_prompt},
                {"type": "image_url", "image_url": {"url": base_url}},
                {"type": "image_url", "image_url": {"url": second_url}},
            ]
            if mask_strategy == MaskSendStrategy.SINGLE_GUIDED:
                content_blocks = [
                    {"type": "text", "text": cutout_prompt},
                    {"type": "image_url", "image_url": {"url": guided_url}},
                ]
            return [{"role": "user", "content": content_blocks}]

        # 未局部选中时的整图主体拆解/去背
        target_subject = user_text or "画面中的核心主体对象"
        cutout_prompt = (
            f"任务：一键拆解与主体抠图。请精确识别并提取原图中的[{target_subject}]，"
            "完整保留主体边缘毛发、材质与原有光影细节，彻底剥离背景并置于纯净纯白背景上单独展示。"
            f"{constraint} 请直接输出拆解后的高清图片。"
        )
        return [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": cutout_prompt},
                    {"type": "image_url", "image_url": {"url": base_url}},
                ],
            }
        ]

    # 空间标注：原图与编号框引导图成对发送，所有标注仅存在于引导副本。
    if annotations:
        guide_qimg = annotation_guide_image if annotation_guide_image is not None else compose_spatial_annotation_guide(base_image, annotations)
        guide_url = _model_image(guide_qimg, compact, guide=True)
        reference_qimg = (annotation_reference_image if annotation_reference_image is not None
                          else QImage(params.annotation_reference_path) if params.annotation_reference_path else QImage())
        reference_url = (
            qimage_to_data_url(reference_qimg, max_edge=800, fmt="JPEG", quality=82)
            if not reference_qimg.isNull() else ""
        )
        annotation_lines = []
        for index, item in enumerate(annotations, start=1):
            detail = item.description.strip() or "按该区域尺寸和现场结构自然布置"
            annotation_lines.append(f"{index}. {item.name.strip() or '家具/软装'}：{detail}")
        annotation_requirements = "\n".join(annotation_lines)
        global_requirement = user_text or "根据编号标注在对应位置添加家具、软装与室内装饰，生成真实自然的装修效果图。"
        spatial_prompt = (
            "请基于第一张未标注的原始房间照片，生成真实自然的室内布置效果图。\n"
            "第二张图是同一张照片的空间位置引导副本，黄色形状只表示需要布置物品的大致区域，"
            "红色圆形数字用于对应下面的文字说明；这些框和数字不是房间中的实体，请勿保留到成图。\n"
            + ("第三张图是裁剪后的物品参考图，只用于参考物品本身的款式、轮廓、材质和颜色；请忽略其中的背景与摆放环境，并将相应设计应用到匹配的标注位置。\n" if reference_url else "")
            + f"位置与物品要求：\n{annotation_requirements}\n"
            + f"整体要求：{global_requirement}\n"
            + "请将每件物品放在对应编号框内并适配现场透视、比例和地面/墙面关系。"
            + "保留原房间的墙体、门窗、梁柱、开口位置和相机视角，不要改动建筑结构；"
            + "家具和软装可以覆盖标注区域，但不能遮挡不合理或漂浮。"
            + f"{constraint} 请直接输出完整最终效果图，不要输出说明文字。"
        )
        annotation_content = [
            {"type": "text", "text": spatial_prompt},
            {"type": "image_url", "image_url": {"url": base_url}},
            {"type": "image_url", "image_url": {"url": guide_url}},
        ]
        if reference_url:
            annotation_content.append({"type": "image_url", "image_url": {"url": reference_url}})
        for index, image in (annotation_references or {}).items():
            annotation_content.append({"type": "text", "text": f"以下参考图仅用于标注 {index} 的物品款式、材质和颜色。"})
            annotation_content.append({"type": "image_url", "image_url": {
                "url": qimage_to_data_url(image, max_edge=800, fmt="JPEG", quality=82)}})
        return [{"role": "user", "content": annotation_content}]

    # 场景 4：局部重绘（有画笔涂抹或点选部位，或处于 INPAINT 模式且存在目标）
    if (params.mode == EditMode.INPAINT and has_local_target) or has_local_target:
        guided_qimg, bw_qimg = compose_guided_and_bw_mask(base_image, brush_mask, selected_bboxes)
        if mask_strategy == MaskSendStrategy.DUAL_BW_MASK:
            bw_url = qimage_to_data_url(bw_qimg, max_edge=MAX_API_IMAGE_EDGE)
            image_guide_note = (
                "图片说明：第一张图是原始完整底图；第二张图是黑白二值遮罩 Mask 图，其中白色区域代表允许修改的目标选区，黑色区域必须完全锁定保持不变。\n"
            )
            image_blocks = [
                {"type": "image_url", "image_url": {"url": base_url}},
                {"type": "image_url", "image_url": {"url": bw_url}},
            ]
        elif mask_strategy == MaskSendStrategy.SINGLE_GUIDED:
            guided_url = _model_image(guided_qimg, compact, guide=True)
            image_guide_note = (
                "图片说明：附图是带半透明红色高亮区域的视觉引导图，红色标记仅用于指示需要局部重绘的目标位置。\n"
            )
            image_blocks = [
                {"type": "image_url", "image_url": {"url": guided_url}},
            ]
        else:
            # 默认 DUAL_GUIDED：原图 + 半透明红色视觉引导图
            guided_url = _model_image(guided_qimg, compact, guide=True)
            image_guide_note = (
                "图片说明：第一张图是原始无遮挡高清底图；第二张图是视觉引导图，其中半透明红色高亮区域（含红框范围）仅用于精确定位需要局部修改的目标区域。\n"
            )
            image_blocks = [
                {"type": "image_url", "image_url": {"url": base_url}},
                {"type": "image_url", "image_url": {"url": guided_url}},
            ]

        color_target = params.recolor_name or params.recolor_hex
        if color_target and user_text:
            action_desc = (
                f"同时执行以下两项修改：1）内容与外观调整：{user_text}；"
                f"2）重新着色：将该目标区域的表面主色调精准重新着色为【{color_target}】，保持自然真实的光影明暗过渡与材质肌理"
            )
        elif color_target:
            action_desc = (
                f"将其表面主色调精准重新着色为【{color_target}】，"
                "严格保留原有造型结构、真实材质纹理与自然光影反光效果"
            )
        else:
            action_desc = user_text

        inpaint_prompt = (
            f"{image_guide_note}"
            f"请严格保持原图中未标记区域的构图、光影、透视和所有细节完全一致，"
            f"绝对不要在输出图片中残留任何红色高亮颜色或红框线条，仅针对图中[{region_label}]进行如下修改：{action_desc}。"
            f"{constraint} 请直接输出修改后的完整高清图片。"
        )
        return [
            {
                "role": "user",
                "content": [{"type": "text", "text": inpaint_prompt}, *image_blocks],
            }
        ]

    # 场景 5：全图图生图 / 全局编辑（IMAGE_TO_IMAGE，或 INPAINT 模式下用户未涂抹且未点选部位）
    edit_prompt = (
        f"请以原图为基础进行编辑修改：{user_text}。"
        f"在满足修改需求的同时，保持整体画面质感协调自然、光影真实。{constraint} 请直接输出修改后的完整高清图片。"
    )
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": edit_prompt},
                {"type": "image_url", "image_url": {"url": base_url}},
            ],
        }
    ]
