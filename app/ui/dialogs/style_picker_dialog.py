# -*- coding: utf-8 -*-
"""无边框风格预设选择面板。"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)


PROJECT_DIR = Path(__file__).resolve().parents[3]
STYLE_PRESET_DIR = PROJECT_DIR / "style_presets"
PROMPT_STYLE_DIR = PROJECT_DIR / "prompt_styles"


@dataclass
class StylePreset:
    name: str
    prompt: str
    image_path: str = ""
    preset_id: str = ""
    category: str = "为你推荐"


def load_style_presets(presets_dir: Path = STYLE_PRESET_DIR) -> List[StylePreset]:
    path = presets_dir / "styles.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} 格式错误：第 {exc.lineno} 行，第 {exc.colno} 列。字符串中的换行需写成 \\n。") from exc
    except OSError as exc:
        raise ValueError(f"无法读取 {path.name}：{exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("styles", []), list):
        raise ValueError(f"{path.name} 格式错误：顶层必须包含 styles 数组。")
    result = []
    for item in payload.get("styles", []):
        if not isinstance(item, dict) or not item.get("name") or not item.get("prompt"):
            continue
        image = str(item.get("image", "")).strip()
        image_path = str((presets_dir / image).resolve()) if image else ""
        result.append(StylePreset(
            name=str(item["name"]), prompt=str(item["prompt"]), image_path=image_path,
            preset_id=str(item.get("id", "")), category=str(item.get("category") or "为你推荐"),
        ))
    return result


def _rounded_icon(path: str, size: int = 84) -> QIcon:
    source = QPixmap(path) if path else QPixmap()
    if source.isNull():
        return QIcon()
    scaled = source.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
    x, y = (scaled.width() - size) // 2, (scaled.height() - size) // 2
    cropped = scaled.copy(x, y, size, size)
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, 14, 14)
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return QIcon(result)


class StylePickerDialog(QDialog):
    def __init__(self, parent=None, presets_dir: Path = STYLE_PRESET_DIR, title: str = "调整风格") -> None:
        super().__init__(parent)
        self.presets_dir = Path(presets_dir)
        self.title_text = title
        self.selected_preset: Optional[StylePreset] = None
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(360, 620)
        self.setMinimumSize(330, 460)
        self.setStyleSheet("QDialog { background: transparent; }")

        shell = QFrame(self)
        shell.setObjectName("shell")
        shell.setStyleSheet("""
            QFrame#shell { background: rgba(24, 24, 23, 246); border-radius: 24px; }
            QLabel { color: #f5f3ef; background: transparent; }
            QLabel#title { font-size: 23px; font-weight: 700; }
            QLabel#category { color: #a6a39d; font-size: 14px; padding-left: 4px; }
            QPushButton#close { color:#ddd; border:0; background:transparent; font-size:25px; }
            QPushButton#close:hover { color:white; }
            QScrollArea { border:0; background:transparent; }
            QScrollArea QWidget#scrollContent { background:transparent; }
            QScrollBar:vertical { background:transparent; width:6px; margin:4px 0; }
            QScrollBar::handle:vertical { background:#585650; border-radius:3px; min-height:32px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
            QPushButton#styleCard { text-align:left; color:#f4f2ee; background:rgba(255,255,255,0.12);
                border:1px solid rgba(255,255,255,0.025); border-radius:22px; padding:8px; }
            QPushButton#styleCard:hover { background:rgba(255,255,255,0.2); }
            QPushButton#openFolder { color:#aaa69f; background:transparent; border:1px solid #44413c;
                border-radius:12px; padding:10px; }
            QPushButton#openFolder:hover { color:#fff; background:#302e2a; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(22, 18, 18, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel(self.title_text)
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch(1)
        close = QPushButton("×")
        close.setObjectName("close")
        close.setFixedSize(34, 34)
        close.clicked.connect(self.reject)
        header.addWidget(close)
        layout.addLayout(header)

        self.category_label = QLabel("为你推荐")
        self.category_label.setObjectName("category")
        layout.addWidget(self.category_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setStyleSheet("background:transparent;")
        self.scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        content.setObjectName("scrollContent")
        self.cards_layout = QVBoxLayout(content)
        self.cards_layout.setContentsMargins(2, 2, 6, 6)
        self.cards_layout.setSpacing(10)
        self.scroll.setWidget(content)
        layout.addWidget(self.scroll, 1)

        self.folder_button = QPushButton("打开风格素材文件夹")
        self.folder_button.setObjectName("openFolder")
        self.folder_button.clicked.connect(self._open_folder)
        layout.addWidget(self.folder_button)
        self._populate()

    def _populate(self) -> None:
        try:
            presets = load_style_presets(self.presets_dir)
        except ValueError as exc:
            error = QLabel(str(exc))
            error.setWordWrap(True)
            error.setAlignment(Qt.AlignmentFlag.AlignCenter)
            error.setStyleSheet("color:#f0a28f; padding:24px; font-size:13px;")
            self.cards_layout.addStretch(1)
            self.cards_layout.addWidget(error)
            self.cards_layout.addStretch(1)
            return
        if not presets:
            empty = QLabel(f"风格库还没有内容\n将图片和提示词添加到 {self.presets_dir.name}/styles.json")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color:#918e87; line-height:1.5; padding:24px;")
            self.cards_layout.addStretch(1)
            self.cards_layout.addWidget(empty)
            self.cards_layout.addStretch(1)
            return
        last_category = None
        for preset in presets:
            if preset.category != last_category:
                category = QLabel(preset.category)
                category.setStyleSheet("color:#85817a; font-size:14px; padding:4px 4px 0;")
                self.cards_layout.addWidget(category)
                last_category = preset.category
            card = QPushButton()
            card.setObjectName("styleCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setFixedHeight(104)
            card.setIcon(_rounded_icon(preset.image_path))
            card.setIconSize(QSize(84, 84))
            card.setText("   " + preset.name)
            card.setToolTip(preset.name)
            card.clicked.connect(lambda checked=False, p=preset: self._select(p))
            self.cards_layout.addWidget(card)
        self.cards_layout.addStretch(1)

    def _select(self, preset: StylePreset) -> None:
        self.selected_preset = preset
        self.accept()

    def _open_folder(self) -> None:
        import os
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.presets_dir))
