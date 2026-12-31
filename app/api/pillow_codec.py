"""Qt 无关的图片编码，供桌面适配层和 Web 服务共享。"""

import base64
import io

from PIL import Image


PHOTO_QUALITY = 90
GUIDE_QUALITY = 92


def pil_to_data_url(pil_img: Image.Image, fmt: str = "PNG", quality: int = 85, *, sharp_edges: bool = False) -> str:
    """将 Pillow 图片编码为 Data URL，不修改输入图片。"""
    buf = io.BytesIO()
    fmt_upper = fmt.upper()
    save_img = pil_img
    if fmt_upper in ("JPEG", "JPG") and pil_img.mode not in ("RGB", "L"):
        save_img = pil_img.convert("RGB")
    if fmt_upper in ("JPEG", "JPG"):
        # Keep full colour resolution for thin outlines and numbered labels.
        save_img.save(buf, format="JPEG", quality=max(1, min(100, quality)), optimize=True,
                      subsampling=0 if sharp_edges else -1)
    else:
        save_img.save(buf, format=fmt_upper)
    mime = "image/jpeg" if fmt_upper in ("JPEG", "JPG") else f"image/{fmt.lower()}"
    return f"data:{mime};base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"
