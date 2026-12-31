"""Build the same room composite and numbered guide for preview and dispatch."""
import io
import math

from PIL import Image, ImageChops, ImageDraw

from app.api.pillow_codec import GUIDE_QUALITY, pil_to_data_url
from webapp.backend.jobs import BoxAnnotation
from webapp.backend.room import room_vertices

DEFAULT_LAYOUT_PROMPT = (
    "第一张图是毛坯房与立体家具素模的合成底图，第二张图是同一布局的编号引导图。"
    "严格保留房间结构、门窗、通道、拍摄视角和透视关系。将灰色素模替换为真实家具，"
    "保持其位置、体积、朝向和遮挡关系。同一立方体的各面属于同一件家具，保持交界连续。"
    "按编号落实平面区域和各面的要求，隐藏面仅作结构参考，勿改变机位展示隐藏面。"
    "不要保留素模、编号或辅助线。输出真实自然的完整室内效果图。"
)


def layout_prompt(db):
    with db.connection() as conn:
        row = conn.execute("SELECT template FROM layout_prompt_settings WHERE id=1").fetchone()
    return row[0] if row else DEFAULT_LAYOUT_PROMPT


# Vertex order and camera convention match frontend/src/box.ts.
FACES = {
    "正面": ([0, 1, 2, 3], 215), "背面": ([5, 4, 7, 6], 193),
    "左侧面": ([4, 0, 3, 7], 161), "右侧面": ([1, 5, 6, 2], 175),
    "顶面": ([4, 5, 1, 0], 238), "底面": ([3, 2, 6, 7], 135),
}


def legacy_vertices(box, width, height):
    angle = math.radians(box.yaw)
    c, s = math.cos(angle), math.sin(angle)
    center = (box.xmin + box.xmax) * width / 2
    half = (box.xmax - box.xmin) * width / 2
    depth = box.depth * min(width, height) / 2
    focal = 1.45 * max(width, height)
    vertices = []
    for z in (depth, -depth):
        for x, y in ((-half, box.ymin), (half, box.ymin), (half, box.ymax), (-half, box.ymax)):
            scale = focal / (focal - z * c + x * s)
            vertices.append((width / 2 + (center - width / 2 + x * c + z * s) * scale,
                             height * (box.horizon + (y - box.horizon) * scale)))
    return vertices


def project(box, width, height):
    vertices = room_vertices(box, width, height) if box.room else legacy_vertices(box, width, height)
    for name, (indices, shade) in FACES.items():
        points = [vertices[i] for i in indices]
        (x, y), (a, b), (u, v) = points[:3]
        if (a - x) * (v - y) > (b - y) * (u - x):
            yield name, points, shade


def marker_center(mask):
    """Find an exposed segment, including on concave or partially covered faces."""
    rect = mask.getbbox()
    if not rect:
        return None
    left, top, right, bottom = rect
    for y in ((top + bottom) // 2, top):
        row = mask.crop((left, y, right, y + 1)).tobytes()
        run = max(row.split(b"\0"), key=len)
        if run:
            return left + row.find(run) + len(run) / 2, y


def compose(raw, items, max_edge):
    with Image.open(io.BytesIO(raw)) as image:
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        base = image.convert("RGB")
    w, h = base.size
    draw = ImageDraw.Draw(base)
    visible = Image.new("L", base.size)
    ids = ImageDraw.Draw(visible)
    labels = []
    hidden = []
    # Later boxes are drawn in front, as in the editor.
    for index, item in enumerate(items, 1):
        if not isinstance(item, BoxAnnotation):
            continue
        group = f"立方体{index}·{item.name or '家具'}"
        surfaces = set()
        for side, points, shade in project(item, w, h):
            surfaces.add(side)
            draw.polygon(points, fill=(shade,) * 3, outline="#494e55", width=max(1, round(max(w, h)/1100)))
            labels.append((group, side, item.faces.get(side), points))
            ids.polygon(points, fill=len(labels))
        for side, design in item.faces.items():
            if side not in surfaces:
                hidden.append((group, side, design))

    guide = base.copy()
    draw = ImageDraw.Draw(guide)
    line = max(2, round(max(w, h) / 550))
    entries = []

    def mark(position, title, design):
        entries.append((title, design))
        size = max(20, round(max(w, h) / 45))
        badge = Image.new("RGBA", (32, 32))
        pen = ImageDraw.Draw(badge)
        pen.ellipse((0, 0, 31, 31), fill="#e53442")
        pen.text((16, 16), str(len(entries)), anchor="mm", fill="white")
        x, y = position
        badge = badge.resize((size, size))
        guide.paste(badge, (round(x-size/2), round(y-size/2)), badge)

    for number, (group, side, design, points) in enumerate(labels, 1):
        mask = visible.point(lambda value: 255 if value == number else 0)
        position = marker_center(mask)
        if not position:
            hidden.append((group, side, design))
            continue
        edge = Image.new("L", base.size)
        ImageDraw.Draw(edge).polygon(points, outline=255, width=line)
        guide.paste("#ffe600", (0, 0, w, h), ImageChops.multiply(edge, mask))
        mark(position, f"{group}·{side}", design)

    for index, item in enumerate(items, 1):
        if isinstance(item, BoxAnnotation):
            continue
        box = (item.xmin*w, item.ymin*h, item.xmax*w, item.ymax*h)
        if item.shape == "polygon":
            points = [(x*w, y*h) for x, y in item.points]
            draw.line(points + points[:1], fill="#ffe600", width=line)
            mask = Image.new("L", base.size)
            ImageDraw.Draw(mask).polygon(points, fill=255)
            position = marker_center(mask) or points[0]
        else:
            shape = draw.ellipse if item.shape == "ellipse" else draw.rectangle
            shape(box, outline="#ffe600", width=line)
            position = ((box[0]+box[2])/2, (box[1]+box[3])/2)
        mark(position, f"平面标注{index}", item)
    for group, side, design in hidden:
        if design and (design.name or design.description or design.reference_asset_id):
            entries.append((f"{group}·{side}（不可见）", design))
    return base, guide, entries


def layout_messages(body, owner, assets, raw, preview_labels=None):
    from app.api.image_codec import MAX_API_IMAGE_EDGE, pil_to_qimage
    from app.api.prompt_builder import build_ratio_and_res_constraint

    base, guide, entries = compose(raw, body.annotations, MAX_API_IMAGE_EDGE)
    source = pil_to_qimage(base)
    details = []
    references = []
    for index, (title, design) in enumerate(entries, 1):
        note = " ".join(filter(None, (design.name, design.description))) if design else ""
        details.append(f"{index}. {title} {note}".strip())
        if design and design.reference_asset_id:
            references.append((index, design.reference_asset_id))
    if body.reference_asset_id:
        references.insert(0, ("整体", body.reference_asset_id))
    if preview_labels is not None:
        preview_labels.extend(details)
    requirements = [layout_prompt(assets.db), *details, body.prompt, body.prompt_style_prompt,
                    body.style_prompt, build_ratio_and_res_constraint(body.aspect_ratio, body.resolution, source)]
    content = [{"type": "text", "text": "\n".join(filter(None, requirements))}]
    for image in (base, guide):
        url = pil_to_data_url(image, fmt="JPEG", quality=GUIDE_QUALITY, sharp_edges=True)
        content.append({"type": "image_url", "image_url": {"url": url}})
    for index, asset_id in references:
        with Image.open(io.BytesIO(assets.read(owner, str(asset_id)))) as photo:
            photo.thumbnail((800, 800), Image.Resampling.LANCZOS)
            url = pil_to_data_url(photo, fmt="JPEG", quality=82)
        content.append({"type": "text", "text": f"标注 {index} 的参考图，仅参考款式、颜色和材质。"})
        content.append({"type": "image_url", "image_url": {"url": url}})
    return [{"role": "user", "content": content}]
