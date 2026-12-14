# -*- coding: utf-8 -*-
"""OpenAI 兼容接口响应多格式解析器（图像提取与画面部位 BBox 解析）。"""

import base64
import json
import re
from dataclasses import dataclass
from typing import Any, List, Set

from app.core.models import BBoxItem

# 匹配 Markdown 图片语法：![描述](URL或DataURL)
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)", re.IGNORECASE)
# 匹配 HTML <img src="..."> 标签
_HTML_IMG_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
# 匹配标准 Data URL Base64 图片
_DATA_URL_RE = re.compile(
    r"(data:image/[a-zA-Z0-9+.\-]+;base64,[A-Za-z0-9+/=\r\n]+)",
    re.IGNORECASE,
)
# 匹配纯 HTTP(S) 图片链接
_PLAIN_IMAGE_URL_RE = re.compile(
    r"(https?://[^\s<>\"'()]+?\.(?:png|jpe?g|webp|gif|bmp)(?:\?[^\s<>\"'()]*)?)",
    re.IGNORECASE,
)
# 清理模型推理思维链标签
_THINK_BLOCK_RE = re.compile(r"<(?:think|thought)>.*?</(?:think|thought)>", re.DOTALL | re.IGNORECASE)


@dataclass
class ExtractedImage:
    """从接口响应中提取出的单张图像引用或编码数据。"""

    kind: str   # "data_url" | "url" | "b64"
    value: str  # URL、Data URL 或纯 Base64 字符串


def decode_data_url_or_b64(value: str) -> bytes:
    """将 Data URL 或纯 Base64 字符串解码为二进制图片字节。"""
    cleaned = value.strip()
    if cleaned.startswith("data:"):
        comma_idx = cleaned.find(",")
        if comma_idx == -1:
            raise ValueError("无效的 Data URL 格式（缺少逗号分隔符）")
        b64_part = cleaned[comma_idx + 1 :]
    else:
        b64_part = cleaned
    b64_part = re.sub(r"\s+", "", b64_part)
    return base64.b64decode(b64_part)


def _add_unique(results: List[ExtractedImage], seen: Set[str], kind: str, raw_val: str) -> None:
    """按顺序添加提取结果并去重。"""
    val = raw_val.strip()
    if not val:
        return
    if kind == "data_url":
        val = re.sub(r"\s+", "", val)
    if val not in seen:
        seen.add(val)
        results.append(ExtractedImage(kind=kind, value=val))


def _scan_text_for_images(text: str, results: List[ExtractedImage], seen: Set[str]) -> None:
    """从文本字符串中按优先级提取 Markdown、HTML、Data URL 与裸图片 URL。"""
    if not text:
        return

    for match in _MD_IMAGE_RE.finditer(text):
        target = match.group(1).strip()
        if target.startswith("data:image/"):
            _add_unique(results, seen, "data_url", target)
        elif target.startswith(("http://", "https://")):
            _add_unique(results, seen, "url", target)

    for match in _HTML_IMG_RE.finditer(text):
        target = match.group(1).strip()
        if target.startswith("data:image/"):
            _add_unique(results, seen, "data_url", target)
        elif target.startswith(("http://", "https://")):
            _add_unique(results, seen, "url", target)

    for match in _DATA_URL_RE.finditer(text):
        _add_unique(results, seen, "data_url", match.group(1))

    for match in _PLAIN_IMAGE_URL_RE.finditer(text):
        _add_unique(results, seen, "url", match.group(1))


def extract_text_from_response(payload: dict) -> str:
    """从 chat/completions JSON 响应中提取合并后的纯文本内容。"""
    if not isinstance(payload, dict):
        return ""
    texts: List[str] = []
    choices = payload.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message") or choice.get("delta") or {}
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        txt = block.get("text")
                        if isinstance(txt, str):
                            texts.append(txt)
    return "\n".join(texts).strip()


def extract_images_from_response(payload: dict) -> List[ExtractedImage]:
    """
    兼容多种 OpenAI 中转站返回格式的图片提取器：
    1. 标准 `/v1/images/generations` 的 `data[].url` / `data[].b64_json`
    2. `/v1/chat/completions` 的 `choices[].message.content`（Markdown 图片、Data URL、HTML `<img>`、多模态列表、`inline_data`）
    3. 网关扩展字段 `choices[].message.images`
    """
    results: List[ExtractedImage] = []
    seen: Set[str] = set()
    if not isinstance(payload, dict):
        return results

    # 1. 兼容标准 images/generations 响应中的 data 数组
    data_list = payload.get("data")
    if isinstance(data_list, list):
        for item in data_list:
            if not isinstance(item, dict):
                continue
            if item.get("b64_json"):
                _add_unique(results, seen, "b64", str(item["b64_json"]))
            if item.get("url"):
                url_val = str(item["url"])
                kind = "data_url" if url_val.startswith("data:image/") else "url"
                _add_unique(results, seen, kind, url_val)

    # 2. 兼容 chat/completions 的 choices 数组
    choices = payload.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message") or {}
            if not isinstance(message, dict):
                continue

            # 2a. 扩展字段 message.images
            images_field = message.get("images")
            if isinstance(images_field, list):
                for img_item in images_field:
                    if isinstance(img_item, str):
                        kind = "data_url" if img_item.startswith("data:image/") else "url"
                        _add_unique(results, seen, kind, img_item)
                    elif isinstance(img_item, dict):
                        if img_item.get("b64_json"):
                            _add_unique(results, seen, "b64", str(img_item["b64_json"]))
                        elif isinstance(img_item.get("image_url"), dict) and img_item["image_url"].get("url"):
                            u = str(img_item["image_url"]["url"])
                            _add_unique(results, seen, "data_url" if u.startswith("data:") else "url", u)
                        elif img_item.get("url"):
                            u = str(img_item["url"])
                            _add_unique(results, seen, "data_url" if u.startswith("data:") else "url", u)

            # 2b. 标准 message.content（字符串或块列表）
            content = message.get("content")
            if isinstance(content, str):
                _scan_text_for_images(content, results, seen)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    b_type = str(block.get("type", ""))
                    if b_type == "image_url":
                        img_obj = block.get("image_url")
                        if isinstance(img_obj, dict) and img_obj.get("url"):
                            u = str(img_obj["url"])
                            _add_unique(results, seen, "data_url" if u.startswith("data:") else "url", u)
                        elif isinstance(img_obj, str):
                            _add_unique(results, seen, "data_url" if img_obj.startswith("data:") else "url", img_obj)
                    elif b_type in ("image", "output_image"):
                        if block.get("b64_json"):
                            _add_unique(results, seen, "b64", str(block["b64_json"]))
                        elif block.get("url"):
                            u = str(block["url"])
                            _add_unique(results, seen, "data_url" if u.startswith("data:") else "url", u)
                    elif "inline_data" in block and isinstance(block["inline_data"], dict):
                        b64_data = block["inline_data"].get("data")
                        if b64_data:
                            _add_unique(results, seen, "b64", str(b64_data))
                    elif isinstance(block.get("text"), str):
                        _scan_text_for_images(block["text"], results, seen)

    return results


def _salvage_bbox_items_from_broken_text(cleaned: str) -> List[dict]:
    """
    容错抢救器：当模型输出的 JSON 存在局部语法错误（如缺失引号、把 `[` 错写成 `{`、
    混入 `ymin_556` 等前缀，或末尾被截断）时，逐段扫描并抢救出所有有效物体与四坐标。
    """
    name_pattern = re.compile(
        r'["\']?(?:name|label|part|object|title)["\']?\s*:\s*["\']([^"\'\r\n]+)["\']',
        re.IGNORECASE,
    )
    box_key_pattern = re.compile(
        r'["\']?(?:bbox|box_2d|box|coordinates|rect)["\']?\s*:',
        re.IGNORECASE,
    )
    matches = list(name_pattern.finditer(cleaned))
    if not matches:
        return []

    salvaged: List[dict] = []
    desc_pattern = re.compile(
        r'["\']?(?:desc|description|detail)["\']?\s*:\s*["\']([^"\'\r\n]+)["\']',
        re.IGNORECASE,
    )
    for idx, m in enumerate(matches):
        seg_start = m.start()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(cleaned)
        segment = cleaned[seg_start:seg_end]
        name = m.group(1).strip()
        if not name:
            continue

        desc_match = desc_pattern.search(segment)
        desc_text = desc_match.group(1).strip() if desc_match else ""

        box_match = box_key_pattern.search(segment)
        search_area = segment[box_match.end() :] if box_match else segment[m.end() - seg_start :]
        nums = re.findall(r"-?\d+(?:\.\d+)?", search_area)
        if len(nums) >= 4:
            try:
                coords = [float(nums[0]), float(nums[1]), float(nums[2]), float(nums[3])]
                salvaged.append({"name": name, "desc": desc_text, "bbox": coords})
            except ValueError:
                continue
    return salvaged


def _extract_json_candidate(raw_text: str) -> Any:
    """从模型文本中容错提取 JSON 数组或对象；整体解析失败时自动降级为逐段容错抢救。"""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()

    # 优先匹配 ```json ... ``` 代码块
    code_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if code_match:
        snippet = code_match.group(1).strip()
        try:
            return json.loads(snippet)
        except Exception:
            pass

    # 直接尝试整体解析
    try:
        return json.loads(cleaned)
    except Exception:
        pass

    # 截取第一个 `[` 到最后一个 `]`
    arr_start = cleaned.find("[")
    arr_end = cleaned.rfind("]")
    if arr_start != -1 and arr_end > arr_start:
        try:
            return json.loads(cleaned[arr_start : arr_end + 1])
        except Exception:
            pass

    # 截取第一个 `{` 到最后一个 `}`
    obj_start = cleaned.find("{")
    obj_end = cleaned.rfind("}")
    if obj_start != -1 and obj_end > obj_start:
        try:
            return json.loads(cleaned[obj_start : obj_end + 1])
        except Exception:
            pass

    # 兜底：逐段抢救残缺或含个别畸形语法的条目
    salvaged = _salvage_bbox_items_from_broken_text(cleaned)
    if salvaged:
        return salvaged

    raise ValueError("未能从模型返回内容中解析出有效的 JSON 结构")


def parse_bboxes_from_text(
    raw_text: str,
    image_width: int = 1000,
    image_height: int = 1000,
) -> List[BBoxItem]:
    """
    解析智能分析返回的物体/部位 JSON 列表，自动兼容三种坐标系：
    1. 0.0 ~ 1.0 比例坐标
    2. 0 ~ 1000 Gemini 标准归一化坐标
    3. 原图像素坐标
    """
    parsed = _extract_json_candidate(raw_text)
    if isinstance(parsed, dict):
        # 兼容 {"items": [...]} / {"objects": [...]} / {"regions": [...]} / 单体对象
        for key in ("items", "objects", "regions", "parts", "elements", "data"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
        else:
            parsed = [parsed]

    if not isinstance(parsed, list):
        raise ValueError("模型返回的部位数据不是列表格式")

    raw_items: List[tuple[str, str, List[float]]] = []
    max_coord = 0.0
    has_fraction = False

    for elem in parsed:
        if not isinstance(elem, dict):
            continue
        name = ""
        for nk in ("name", "label", "part", "object", "title"):
            if elem.get(nk):
                name = str(elem[nk]).strip()
                break
        if not name:
            continue

        desc = ""
        for dk in ("desc", "description", "detail"):
            if elem.get(dk):
                desc = str(elem[dk]).strip()
                break

        coords = None
        for bk in ("bbox", "box_2d", "box", "coordinates", "rect"):
            val = elem.get(bk)
            if isinstance(val, (list, tuple)) and len(val) == 4:
                coords = val
                break
        if coords is None:
            continue

        try:
            nums = [float(c) for c in coords]
        except (TypeError, ValueError):
            continue

        for n in nums:
            max_coord = max(max_coord, abs(n))
            if 0.0 < abs(n) < 1.0:
                has_fraction = True
        raw_items.append((name, desc, nums))

    if not raw_items:
        return []

    # 自动判定坐标系模式
    if max_coord <= 1.0 and (has_fraction or max_coord <= 1.0):
        mode = "unit"
    elif max_coord <= 1000.0:
        mode = "thousand"
    else:
        mode = "pixel"

    results: List[BBoxItem] = []
    w_safe = max(1, image_width)
    h_safe = max(1, image_height)

    for name, desc, nums in raw_items:
        ymin, xmin, ymax, xmax = nums
        if mode == "unit":
            ny1, nx1, ny2, nx2 = ymin, xmin, ymax, xmax
        elif mode == "thousand":
            ny1, nx1, ny2, nx2 = ymin / 1000.0, xmin / 1000.0, ymax / 1000.0, xmax / 1000.0
        else:
            ny1, nx1, ny2, nx2 = ymin / h_safe, xmin / w_safe, ymax / h_safe, xmax / w_safe

        # 纠正可能倒置的坐标，并严格裁剪到 [0, 1]
        y_low = max(0.0, min(1.0, min(ny1, ny2)))
        y_high = max(0.0, min(1.0, max(ny1, ny2)))
        x_low = max(0.0, min(1.0, min(nx1, nx2)))
        x_high = max(0.0, min(1.0, max(nx1, nx2)))

        if (x_high - x_low) * (y_high - y_low) < 0.0004:
            continue

        results.append(
            BBoxItem(
                name=name,
                ymin=y_low,
                xmin=x_low,
                ymax=y_high,
                xmax=x_high,
                selected=False,
                description=desc,
            )
        )

    return results
