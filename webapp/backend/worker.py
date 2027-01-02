"""Persistent queue supervisor. Each dispatched job runs once in a child process."""

import io
import json
import multiprocessing
import sqlite3
import threading
import time

from PIL import Image, ImageChops, ImageDraw
from app.core.models import EditMode, GenerateParams, SpatialAnnotation
from webapp.backend.camera_settings import camera_prompt
from webapp.backend.analysis_settings import analysis_prompt
from webapp.backend.assets import AssetStore
from webapp.backend.database import Database
from webapp.backend.errors import ServiceError
from webapp.backend.generation_settings import MAX_CONCURRENCY, GenerationSettings
from webapp.backend.jobs import BoxAnnotation, GenerationBody, JobStore
from webapp.backend.layout import layout_messages
from webapp.backend.provider import ImageProvider, ProviderError
from webapp.backend.settings import WebSettings


def annotation_guide(raw: bytes, annotations: list[SpatialAnnotation]):
    from app.api.image_codec import pil_to_qimage

    with Image.open(io.BytesIO(raw)) as image:
        base = image.convert("RGBA")
    width, height = base.size
    scale = max(1.0, max(width, height) / 1500)
    overlay = Image.new("RGBA", base.size)
    draw = ImageDraw.Draw(overlay)
    line = max(3, round(3 * scale))
    badge = max(24, round(34 * scale))
    for index, item in enumerate(annotations, 1):
        x1, y1, x2, y2 = (item.xmin * width, item.ymin * height, item.xmax * width, item.ymax * height)
        box = (x1, y1, x2, y2)
        if item.shape == "polygon":
            points = [(x * width, y * height) for x, y in item.points]
            draw.polygon(points, fill=(255, 230, 0, 22))
            draw.line(points + [points[0]], fill=(255, 230, 0, 255), width=line)
        elif item.shape == "ellipse":
            draw.ellipse(box, fill=(255, 230, 0, 22), outline=(255, 230, 0, 255), width=line)
        else:
            draw.rectangle(box, fill=(255, 230, 0, 22), outline=(255, 230, 0, 255), width=line)
        label = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
        label_draw = ImageDraw.Draw(label)
        label_draw.ellipse((0, 0, 23, 23), fill=(240, 68, 82, 255))
        label_draw.text((8 if index < 10 else 5, 5), str(index), fill="white")
        overlay.alpha_composite(label.resize((badge, badge)), (round(x1), round(y1)))
    return pil_to_qimage(Image.alpha_composite(base, overlay))


def load_canvas_image(raw: bytes, code: str, detail: str):
    from PySide6.QtGui import QImage
    from app.api.image_codec import bytes_to_qimage

    image = QImage.fromData(raw)
    if not image.isNull():
        return image
    # Some headless Qt installations lack the WebP decoder.
    try:
        image = bytes_to_qimage(raw)
        if not image.isNull():
            return image
    except (OSError, ValueError):
        pass
    raise ServiceError(400, code, detail)


def build_messages(body: GenerationBody, owner: str, assets: AssetStore, preview_labels=None) -> list[dict]:
    # Reuse the desktop prompt rules. Qt is used only for off-screen QImage operations.
    from app.api.image_codec import pil_to_qimage, qimage_to_data_url
    from app.api.prompt_builder import build_generation_messages

    source = mask = None
    source_bytes = None
    if body.source_asset_id:
        source_bytes = assets.read(owner, str(body.source_asset_id))
        if any(isinstance(item, BoxAnnotation) for item in body.annotations):
            return layout_messages(body, owner, assets, source_bytes, preview_labels)
        source = load_canvas_image(source_bytes, "invalid_source", "原图不可用")
    if body.mask_asset_id:
        with Image.open(io.BytesIO(assets.read(owner, str(body.mask_asset_id)))) as image:
            gray = image.convert("L")
            if "A" in image.getbands():
                gray = ImageChops.multiply(gray, image.getchannel("A"))
            gray = gray.point(lambda value: 255 if value > 10 else 0)
            if not gray.getbbox():
                raise ServiceError(400, "invalid_mask", "蒙版没有选中区域")
            rgba = Image.new("RGBA", gray.size, (255, 42, 42, 0))
            rgba.putalpha(gray)
            mask = pil_to_qimage(rgba)
    annotations = [SpatialAnnotation(**item.model_dump(exclude={"points", "reference_asset_id"}),
                                     points=tuple(item.points)) for item in body.annotations]
    guide = annotation_guide(source_bytes, annotations) if annotations and source_bytes else None
    if preview_labels is not None:
        preview_labels.extend(f"{i}. {item.name} {item.description}" for i, item in enumerate(annotations, 1))
    params = GenerateParams(prompt=body.prompt, mode=EditMode(body.mode),
                            aspect_ratio=body.aspect_ratio, resolution=body.resolution,
                            prompt_style_name=body.prompt_style_name, prompt_style_prompt=body.prompt_style_prompt,
                            style_name=body.style_name, style_prompt=body.style_prompt)
    if body.camera_view:
        params.camera_direction = body.camera_view.direction
        params.camera_angle = body.camera_view.angle
        return build_generation_messages(params, source, None, [],
                                         camera_prompt_template=camera_prompt(assets.db),
                                         camera_subject=body.camera_view.subject, compact=True)
    reference = (load_canvas_image(assets.read(owner, str(body.reference_asset_id)), "invalid_reference", "参考图不可用")
                 if body.reference_asset_id else None)
    references = {}
    for index, item in enumerate(body.annotations, 1):
        if item.reference_asset_id:
            references[index] = load_canvas_image(assets.read(owner, str(item.reference_asset_id)),
                                                  "invalid_reference", "参考图不可用")
    messages = build_generation_messages(params, source, mask, [], annotations=annotations,
                                         annotation_guide_image=guide, annotation_reference_image=reference,
                                         annotation_references=references, compact=True)
    # Annotated edits already include the overall reference in the shared builder.
    if reference is not None and not annotations:
        content = messages[0]["content"]
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
            messages[0]["content"] = content
        scope = "只应用于蒙版内指定的物品，保留其余画面。" if mask is not None else "按用户要求应用于目标内容。"
        content.extend([
            {"type": "text", "text": "下图为参考图，仅参考主体的造型、材质、色彩和细节，忽略背景和构图。" + scope},
            {"type": "image_url", "image_url": {"url": qimage_to_data_url(reference, max_edge=800, fmt="JPEG", quality=82)}},
        ])
    return messages


def build_analysis_messages(body: GenerationBody, owner: str, assets: AssetStore):
    from app.api.prompt_builder import build_analyze_messages

    image = load_canvas_image(assets.read(owner, str(body.source_asset_id)), "invalid_source", "原图不可用")
    return build_analyze_messages(image, prompt=analysis_prompt(assets.db), compact=True), image.width(), image.height()


def run_claimed(job: dict, jobs: JobStore, assets: AssetStore, provider) -> None:
    usage = None
    started = None
    try:
        body = GenerationBody.model_validate_json(job["request_json"])
        if body.mode == "analyze":
            messages, width, height = build_analysis_messages(body, job["owner_id"], assets)
            if not jobs.dispatch_once(job):
                jobs.reject_undispatched(job)
                return
            started = time.monotonic()
            regions, usage = provider.analyze(messages, width, height)
            jobs.finish_analysis(job, regions, usage)
            return
        messages = build_messages(body, job["owner_id"], assets)
        if not jobs.dispatch_once(job):
            jobs.reject_undispatched(job)
            return
        started = time.monotonic()
        images, usage = provider.generate(messages)
        if not images:
            raise ProviderError("invalid_response", usage)
        try:
            assets.save_results(job["owner_id"], job["id"], job["run_token"], images, usage)
        except ServiceError as exc:
            code = {"missing_credit": "settlement_failed", "insufficient_credit": "settlement_failed",
                    "job_expired": "job_timeout"}.get(exc.code, "invalid_result")
            jobs.fail(job, code, usage, timed_out=code == "job_timeout", provider=provider)
        except sqlite3.Error:
            jobs.fail(job, "database_failed", usage, provider=provider)
        except Exception:
            jobs.fail(job, "save_failed", usage, provider=provider)
    except ProviderError as exc:
        jobs.fail(job, exc.code, exc.usage, timed_out=exc.code == "api_timeout", provider=provider)
    except ServiceError:
        jobs.fail(job, "invalid_input")
    except Exception:
        jobs.fail(job, "worker_failed", usage, provider=provider if started is not None else None)
    finally:
        if started is not None:
            # Logging must not change the generation result.
            try:
                with jobs.db.transaction() as conn:
                    conn.execute("""UPDATE generation_jobs SET duration_seconds=?
                        WHERE id=? AND run_token=? AND duration_seconds IS NULL""",
                        (time.monotonic() - started, job["id"], job["run_token"]))
            except Exception:
                pass


def _child_run(web: WebSettings, config: GenerationSettings, job: dict, r2_target: str | None = None) -> None:
    db = Database(web.data_dir / "accounts.sqlite3")
    assets = AssetStore(db, web.data_dir / "assets", config, r2_target)
    run_claimed(job, JobStore(db, assets, config), assets, ImageProvider(config))


class Supervisor:
    def __init__(self, web: WebSettings, config: GenerationSettings, jobs: JobStore, config_source=None):
        self.web, self.config, self.jobs = web, config, jobs
        self.config_source = config_source or (lambda job: self.config)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="generation-supervisor", daemon=True)
        self.context = multiprocessing.get_context("spawn")
        self.active: dict[str, tuple[object, dict]] = {}

    def start(self):
        self.thread.start()

    @staticmethod
    def _terminate(process):
        if process.is_alive():
            process.terminate()
            process.join(timeout=3)
        if process.is_alive():
            process.kill()
            process.join(timeout=3)
        process.close()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=20)

    def _loop(self):
        try:
            while not self.stop_event.is_set():
                try:
                    for key, (process, job) in list(self.active.items()):
                        if not process.is_alive():
                            process.join()
                            process.close()
                            del self.active[key]
                            self.jobs.fail(job, "worker_failed")  # Only changes still-running jobs.
                        elif time.time() >= job["local_deadline"]:
                            self._terminate(process)
                            del self.active[key]
                            self.jobs.fail(job, "job_timeout", timed_out=True)
                    # claim() enforces the live site and account limits inside its transaction.
                    while len(self.active) < MAX_CONCURRENCY and not self.stop_event.is_set():
                        job = self.jobs.claim()
                        if not job:
                            break
                        job["local_deadline"] = time.time() + self.config.timeout_seconds
                        current = self.config_source(job)
                        if not current.configured:
                            self.jobs.fail(job, "provider_unconfigured")
                            continue
                        process = self.context.Process(
                            target=_child_run, args=(self.web, current, job, self.jobs.assets.r2_target), daemon=True)
                        try:
                            process.start()
                            self.active[job["id"]] = (process, job)
                        except Exception:
                            self.jobs.fail(job, "worker_start_failed")
                except Exception:
                    # Keep the supervisor alive on transient database errors. Never requeue running jobs.
                    pass
                self.stop_event.wait(0.5)
        finally:
            for process, job in self.active.values():
                try:
                    self._terminate(process)
                    self.jobs.fail(job, "worker_stopped")
                except Exception:
                    pass
            self.active.clear()
