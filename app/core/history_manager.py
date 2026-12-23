# -*- coding: utf-8 -*-
"""撤销/重做历史快照栈与本地生成输出管理器。"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtGui import QImage

from app.core.models import BBoxItem, EditMode, HistoryEntry, SpatialAnnotation


@dataclass
class CanvasSnapshot:
    """
    画布状态快照，用于实现完整的撤销 (Undo) 与重做 (Redo)。

    说明：当仅进行画笔涂抹或热区切换时，底层图像 `base_image` 若未发生变化
    可以直接共享引用（只深拷贝 `mask_image`），避免连续涂抹造成内存暴涨。
    """

    base_image: Optional[QImage]
    original_image: Optional[QImage]
    mask_image: Optional[QImage]
    bboxes: List[BBoxItem] = field(default_factory=list)
    mode: EditMode = EditMode.TEXT_TO_IMAGE
    description: str = ""
    annotations: List[SpatialAnnotation] = field(default_factory=list)

    def clone(self) -> "CanvasSnapshot":
        """生成独立的状态拷贝，防止外部修改污染栈内历史。"""
        cloned_bboxes = [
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
            for b in self.bboxes
        ]
        return CanvasSnapshot(
            base_image=self.base_image,  # 底图是只读替换的，共享引用安全高效
            original_image=self.original_image,
            mask_image=self.mask_image.copy() if self.mask_image is not None else None,
            bboxes=cloned_bboxes,
            annotations=list(self.annotations),
            mode=self.mode,
            description=self.description,
        )


class UndoRedoStack:
    """支持上限控制的撤销 / 重做历史栈。"""

    def __init__(self, max_steps: int = 40) -> None:
        self.max_steps = max(5, max_steps)
        self._undo_stack: List[CanvasSnapshot] = []
        self._redo_stack: List[CanvasSnapshot] = []

    @property
    def can_undo(self) -> bool:
        """当前是否存在可撤销的历史步骤（至少需保留一个基线状态用于回退）。"""
        return len(self._undo_stack) > 1

    @property
    def can_redo(self) -> bool:
        """当前是否存在可重做的步骤。"""
        return len(self._redo_stack) > 0

    @property
    def step_count(self) -> int:
        """返回撤销栈内记录的总状态数。"""
        return len(self._undo_stack)

    def reset(self, initial_snapshot: CanvasSnapshot) -> None:
        """重置历史栈并写入初始基线状态。"""
        self._undo_stack = [initial_snapshot.clone()]
        self._redo_stack.clear()

    def push(self, snapshot: CanvasSnapshot) -> None:
        """压入新的状态快照，并清空重做栈。"""
        self._undo_stack.append(snapshot.clone())
        if len(self._undo_stack) > self.max_steps:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> Optional[CanvasSnapshot]:
        """回退一步并返回回退后的当前快照；无法撤销时返回 None。"""
        if not self.can_undo:
            return None
        current = self._undo_stack.pop()
        self._redo_stack.append(current)
        return self._undo_stack[-1].clone()

    def redo(self) -> Optional[CanvasSnapshot]:
        """前进一步并返回恢复的快照；无法重做时返回 None。"""
        if not self.can_redo:
            return None
        restored = self._redo_stack.pop()
        self._undo_stack.append(restored)
        return restored.clone()


class SessionHistoryManager:
    """管理本地 `./outputs/` 生成图片持久化保存与右侧历史记录条目。"""

    def __init__(self, outputs_dir: Path | str = "outputs") -> None:
        self.outputs_dir = Path(outputs_dir)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self._index_file = self.outputs_dir / "session_history.json"
        self._entries: List[HistoryEntry] = []
        self._load_index()

    @property
    def entries(self) -> List[HistoryEntry]:
        """按时间倒序（最新在前）返回历史条目列表。"""
        return list(self._entries)

    def set_outputs_dir(self, outputs_dir: Path | str) -> None:
        """动态更新输出目录并重新加载索引。"""
        self.outputs_dir = Path(outputs_dir)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self._index_file = self.outputs_dir / "session_history.json"
        self._load_index()

    def save_generated_image(
        self,
        image: QImage,
        prompt: str,
        mode: str,
        aspect_ratio: str,
        resolution: str,
        note: str = "",
        batch_index: int = 0,
    ) -> HistoryEntry:
        """将生成的 QImage 按时间戳保存为本地 PNG 文件并记录到历史列表。"""
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        ts_filename = now.strftime("%Y%m%d_%H%M%S_%f")[:19]
        suffix = f"_{batch_index + 1}" if batch_index > 0 else ""
        filename = f"nb3_{ts_filename}{suffix}.png"
        target_path = self.outputs_dir / filename
        # 避免极短时间同微秒文件名冲突
        counter = 1
        while target_path.exists():
            filename = f"nb3_{ts_filename}_{counter}.png"
            target_path = self.outputs_dir / filename
            counter += 1

        if not image.save(str(target_path), "PNG"):
            raise IOError(f"无法将生成图片保存到磁盘：{target_path}")

        entry = HistoryEntry(
            entry_id=uuid.uuid4().hex[:12],
            timestamp=now.strftime("%Y-%m-%d %H:%M:%S"),
            image_path=str(target_path.resolve()),
            prompt=prompt,
            mode=mode,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            width=image.width(),
            height=image.height(),
            note=note,
        )
        self._entries.insert(0, entry)
        self._save_index()
        return entry

    def save_source_image(self, image: QImage, source_name: str) -> HistoryEntry:
        """将用户打开的原图保存为独立历史版本，避免原文件移动后无法回溯。"""
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        stem = now.strftime("%Y%m%d_%H%M%S_%f")[:19]
        target_path = self.outputs_dir / f"nb3_source_{stem}.png"
        counter = 1
        while target_path.exists():
            target_path = self.outputs_dir / f"nb3_source_{stem}_{counter}.png"
            counter += 1
        if not image.save(str(target_path), "PNG"):
            raise IOError(f"无法保存原始图片到历史记录：{target_path}")
        entry = HistoryEntry(
            entry_id=uuid.uuid4().hex[:12],
            timestamp=now.strftime("%Y-%m-%d %H:%M:%S"),
            image_path=str(target_path.resolve()),
            prompt="原始图片",
            mode="source",
            aspect_ratio="原图比例",
            resolution="原图",
            width=image.width(),
            height=image.height(),
            note=source_name,
        )
        self._entries.insert(0, entry)
        self._save_index()
        return entry

    def update_annotations(self, image_path: str, annotations: List[SpatialAnnotation]) -> bool:
        """将当前画布标注写回对应历史图片。"""
        target = Path(image_path).resolve()
        entry = next((item for item in self._entries if Path(item.image_path).resolve() == target), None)
        if entry is None:
            return False
        entry.annotations = list(annotations)
        self._save_index()
        return True

    def remove_entry(self, entry_id: str) -> None:
        """从历史列表中移除指定记录（不删除磁盘原文件，避免误删用户成果）。"""
        self._entries = [e for e in self._entries if e.entry_id != entry_id]
        self._save_index()

    def clear_entries(self) -> None:
        """清空历史记录栏索引（保留 `./outputs/` 下已生成文件）。"""
        self._entries.clear()
        self._save_index()

    def _load_index(self) -> None:
        """读取持久化的会话历史索引，并过滤掉磁盘文件已不存在的失效条目。"""
        self._entries.clear()
        if self._index_file.exists():
            try:
                raw = json.loads(self._index_file.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for item in raw:
                        if not isinstance(item, dict):
                            continue
                        image_path = str(item.get("image_path", ""))
                        if not image_path or not Path(image_path).exists():
                            continue
                        self._entries.append(
                            HistoryEntry(
                                entry_id=str(item.get("entry_id", uuid.uuid4().hex[:12])),
                                timestamp=str(item.get("timestamp", "")),
                                image_path=image_path,
                                prompt=str(item.get("prompt", "")),
                                mode=str(item.get("mode", "")),
                                aspect_ratio=str(item.get("aspect_ratio", "1:1")),
                                resolution=str(item.get("resolution", "1K")),
                                width=int(item.get("width", 0)),
                                height=int(item.get("height", 0)),
                                note=str(item.get("note", "")),
                                annotations=[
                                    SpatialAnnotation(
                                        xmin=float(annotation.get("xmin", 0)),
                                        ymin=float(annotation.get("ymin", 0)),
                                        xmax=float(annotation.get("xmax", 1)),
                                        ymax=float(annotation.get("ymax", 1)),
                                        name=str(annotation.get("name", "")),
                                        description=str(annotation.get("description", "")),
                                        shape=str(annotation.get("shape", "rect")),
                                        points=tuple(
                                            (float(point[0]), float(point[1]))
                                            for point in annotation.get("points", [])
                                            if isinstance(point, (list, tuple)) and len(point) >= 2
                                        ),
                                    )
                                    for annotation in (item.get("annotations") or [])
                                    if isinstance(annotation, dict)
                                ],
                            )
                        )
            except Exception:
                self._entries.clear()

        # 旧版索引只写入最近 100 条，但图片文件仍在 outputs 中；将未登记的
        # Nano Banana 文件补回历史，避免升级后用户看不到旧结果。
        known_paths = {Path(entry.image_path).resolve() for entry in self._entries}
        recovered = False
        for image_path in self.outputs_dir.glob("nb3_*.png"):
            resolved = image_path.resolve()
            if resolved in known_paths:
                continue
            image = QImage(str(image_path))
            if image.isNull():
                continue
            modified = datetime.fromtimestamp(image_path.stat().st_mtime)
            is_source = image_path.name.startswith("nb3_source_")
            self._entries.append(
                HistoryEntry(
                    entry_id=uuid.uuid4().hex[:12],
                    timestamp=modified.strftime("%Y-%m-%d %H:%M:%S"),
                    image_path=str(resolved),
                    prompt="原始图片" if is_source else "历史图片（已恢复旧记录）",
                    mode="source" if is_source else EditMode.IMAGE_TO_IMAGE.value,
                    aspect_ratio="原图比例",
                    resolution="原图" if is_source else "1K",
                    width=image.width(),
                    height=image.height(),
                )
            )
            known_paths.add(resolved)
            recovered = True
        if recovered:
            self._entries.sort(key=lambda entry: entry.timestamp, reverse=True)
            self._save_index()

    def _save_index(self) -> None:
        """将所有历史索引写入 JSON 文件；文件清理由用户明确操作。"""
        payload = [
            {
                "entry_id": e.entry_id,
                "timestamp": e.timestamp,
                "image_path": e.image_path,
                "prompt": e.prompt,
                "mode": e.mode,
                "aspect_ratio": e.aspect_ratio,
                "resolution": e.resolution,
                "width": e.width,
                "height": e.height,
                "note": e.note,
                "annotations": [
                    {
                        "xmin": annotation.xmin,
                        "ymin": annotation.ymin,
                        "xmax": annotation.xmax,
                        "ymax": annotation.ymax,
                        "name": annotation.name,
                        "description": annotation.description,
                        "shape": annotation.shape,
                        "points": [list(point) for point in annotation.points],
                    }
                    for annotation in e.annotations
                ],
            }
            for e in self._entries
        ]
        self._index_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
