# -*- coding: utf-8 -*-
"""暗黑极简设计系统：全局色板、QSS 样式表与高分屏矢量图标绘制工厂。"""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

# 暗黑极简专业工作台配色规范
PALETTE = {
    "bg_canvas": "#0B0D11",
    "bg_surface": "#14171F",
    "bg_elevated": "#1B1F2A",
    "bg_input": "#12151C",
    "bg_hover": "#252A38",
    "border": "#2A3040",
    "border_focus": "#F5C451",
    "text_primary": "#E6EDF3",
    "text_secondary": "#8B949E",
    "text_muted": "#6E7681",
    "accent": "#F5C451",         # Nano Banana 科技琥珀金
    "accent_hover": "#FFD46B",
    "accent_text": "#111318",
    "info": "#58A6FF",
    "danger": "#FF5555",
    "success": "#3FB950",
}

APP_STYLESHEET = f"""
QMainWindow, QDialog {{
    background-color: {PALETTE["bg_canvas"]};
    color: {PALETTE["text_primary"]};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}

QWidget {{
    color: {PALETTE["text_primary"]};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}}

/* 顶部工作栏 */
#TopBar {{
    background-color: {PALETTE["bg_surface"]};
    border-bottom: 1px solid {PALETTE["border"]};
}}

/* 悬浮面板通用样式 */
.FloatingPanel {{
    background-color: rgba(20, 23, 31, 238);
    border: 1px solid {PALETTE["border"]};
    border-radius: 16px;
}}

#BottomConsole {{
    background-color: rgba(22, 26, 35, 245);
    border: 1px solid {PALETTE["border"]};
    border-radius: 22px;
}}

#BrushPopup {{
    background-color: rgba(22, 26, 35, 245);
    border: 1px solid {PALETTE["border"]};
    border-radius: 14px;
}}

/* 右侧历史栏 */
#HistoryPanel {{
    background-color: {PALETTE["bg_surface"]};
    border-left: 1px solid {PALETTE["border"]};
}}

/* 按钮体系 */
QPushButton {{
    background-color: {PALETTE["bg_elevated"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
}}
QPushButton:hover {{
    background-color: {PALETTE["bg_hover"]};
    border-color: #3D455C;
}}
QPushButton:pressed {{
    background-color: #161922;
}}
QPushButton:disabled {{
    color: {PALETTE["text_muted"]};
    background-color: #151820;
    border-color: #202532;
}}

QPushButton[variant="ghost"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 5px 10px;
}}
QPushButton[variant="ghost"]:hover {{
    background-color: {PALETTE["bg_hover"]};
    border-color: {PALETTE["border"]};
}}

QPushButton[variant="accent"] {{
    background-color: {PALETTE["accent"]};
    color: {PALETTE["accent_text"]};
    border: none;
    border-radius: 14px;
    font-weight: 600;
    padding: 7px 16px;
}}
QPushButton[variant="accent"]:hover {{
    background-color: {PALETTE["accent_hover"]};
}}
QPushButton[variant="accent"]:disabled {{
    background-color: #3A3525;
    color: #887D5A;
}}

QPushButton[variant="danger"] {{
    background-color: rgba(255, 85, 85, 0.16);
    color: #FF7B7B;
    border: 1px solid rgba(255, 85, 85, 0.45);
    border-radius: 14px;
    font-weight: 600;
    padding: 7px 14px;
}}
QPushButton[variant="danger"]:hover {{
    background-color: rgba(255, 85, 85, 0.28);
}}

QToolButton {{
    background-color: transparent;
    color: {PALETTE["text_secondary"]};
    border: 1px solid transparent;
    border-radius: 11px;
    padding: 6px;
}}
QToolButton:hover {{
    background-color: {PALETTE["bg_hover"]};
    color: {PALETTE["text_primary"]};
}}
QToolButton:checked {{
    background-color: rgba(245, 196, 81, 0.18);
    color: {PALETTE["accent"]};
    border: 1px solid rgba(245, 196, 81, 0.65);
}}
QToolButton:disabled {{
    color: {PALETTE["text_muted"]};
}}

/* 输入框与下拉框 */
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 9px;
    padding: 6px 10px;
    selection-background-color: rgba(245, 196, 81, 0.35);
}}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {PALETTE["border_focus"]};
}}

QPlainTextEdit#PromptInput {{
    background-color: transparent;
    border: none;
    padding: 4px 6px;
    font-size: 13.5px;
}}

QComboBox[pill="true"] {{
    background-color: {PALETTE["bg_elevated"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 12px;
    min-height: 22px;
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background-color: {PALETTE["bg_elevated"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    selection-background-color: rgba(245, 196, 81, 0.25);
    outline: none;
}}

/* 滑块 */
QSlider::groove:horizontal {{
    height: 4px;
    background: {PALETTE["border"]};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {PALETTE["accent"]};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {PALETTE["accent"]};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}

/* 列表与滚动条 */
QListWidget {{
    background-color: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    background-color: {PALETTE["bg_elevated"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 10px;
    margin: 4px 8px;
    padding: 4px;
}}
QListWidget::item:hover {{
    border-color: #46506A;
    background-color: {PALETTE["bg_hover"]};
}}
QListWidget::item:selected {{
    border-color: {PALETTE["accent"]};
    background-color: rgba(245, 196, 81, 0.12);
}}

QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 4px 0;
}}
QScrollBar::handle:vertical {{
    background: #303748;
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #47526B;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QMenu {{
    background-color: {PALETTE["bg_elevated"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 10px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 14px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: rgba(245, 196, 81, 0.2);
    color: {PALETTE["accent"]};
}}
"""


def make_icon(name: str, color: str = "#E6EDF3", size: int = 20) -> QIcon:
    """使用 QPainter 动态绘制高清矢量图标，保证各种 Windows DPI 下锐利清晰。"""
    dpr = 2
    px = QPixmap(size * dpr, size * dpr)
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)

    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color), 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    s = float(size)
    u = s / 24.0  # 基于 24x24 标准网格坐标缩放

    if name == "logo":
        p.setPen(QPen(QColor(PALETTE["accent"]), 2.0))
        path = QPainterPath()
        path.moveTo(12 * u, 3 * u)
        path.lineTo(14.5 * u, 9.5 * u)
        path.lineTo(21 * u, 12 * u)
        path.lineTo(14.5 * u, 14.5 * u)
        path.lineTo(12 * u, 21 * u)
        path.lineTo(9.5 * u, 14.5 * u)
        path.lineTo(3 * u, 12 * u)
        path.lineTo(9.5 * u, 9.5 * u)
        path.closeSubpath()
        p.fillPath(path, QColor(PALETTE["accent"]))
    elif name == "new_file":
        p.drawRoundedRect(QRectF(5 * u, 3 * u, 14 * u, 18 * u), 2 * u, 2 * u)
        p.drawLine(QPointF(12 * u, 8 * u), QPointF(12 * u, 16 * u))
        p.drawLine(QPointF(8 * u, 12 * u), QPointF(16 * u, 12 * u))
    elif name == "open":
        p.drawRoundedRect(QRectF(3 * u, 6 * u, 18 * u, 13 * u), 2 * u, 2 * u)
        p.drawLine(QPointF(3 * u, 10 * u), QPointF(21 * u, 10 * u))
        p.drawLine(QPointF(8 * u, 6 * u), QPointF(10 * u, 4 * u))
        p.drawLine(QPointF(10 * u, 4 * u), QPointF(14 * u, 4 * u))
    elif name == "clear":
        p.drawLine(QPointF(5 * u, 6 * u), QPointF(19 * u, 6 * u))
        p.drawRoundedRect(QRectF(7 * u, 6 * u, 10 * u, 14 * u), 1.5 * u, 1.5 * u)
        p.drawLine(QPointF(10 * u, 4 * u), QPointF(14 * u, 4 * u))
    elif name == "undo":
        p.drawArc(QRectF(6 * u, 7 * u, 13 * u, 11 * u), 0, 180 * 16)
        p.drawLine(QPointF(6 * u, 12 * u), QPointF(6 * u, 7 * u))
        p.drawLine(QPointF(6 * u, 12 * u), QPointF(11 * u, 12 * u))
    elif name == "redo":
        p.drawArc(QRectF(5 * u, 7 * u, 13 * u, 11 * u), 0, 180 * 16)
        p.drawLine(QPointF(18 * u, 12 * u), QPointF(18 * u, 7 * u))
        p.drawLine(QPointF(18 * u, 12 * u), QPointF(13 * u, 12 * u))
    elif name == "compare":
        p.drawRoundedRect(QRectF(4 * u, 5 * u, 16 * u, 14 * u), 2 * u, 2 * u)
        p.drawLine(QPointF(12 * u, 3 * u), QPointF(12 * u, 21 * u))
    elif name == "export":
        p.drawLine(QPointF(12 * u, 4 * u), QPointF(12 * u, 15 * u))
        p.drawLine(QPointF(8 * u, 11 * u), QPointF(12 * u, 15 * u))
        p.drawLine(QPointF(16 * u, 11 * u), QPointF(12 * u, 15 * u))
        p.drawLine(QPointF(5 * u, 19 * u), QPointF(19 * u, 19 * u))
    elif name == "settings":
        p.drawEllipse(QPointF(12 * u, 12 * u), 4 * u, 4 * u)
        p.drawEllipse(QPointF(12 * u, 12 * u), 8.2 * u, 8.2 * u)
    elif name == "cursor":
        path = QPainterPath()
        path.moveTo(6 * u, 4 * u)
        path.lineTo(18 * u, 12 * u)
        path.lineTo(12.5 * u, 13.5 * u)
        path.lineTo(15 * u, 19 * u)
        path.lineTo(12.5 * u, 20 * u)
        path.lineTo(10 * u, 14.5 * u)
        path.lineTo(6 * u, 17.5 * u)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "brush":
        p.drawLine(QPointF(17 * u, 5 * u), QPointF(9 * u, 13 * u))
        p.drawLine(QPointF(19 * u, 7 * u), QPointF(11 * u, 15 * u))
        p.drawEllipse(QRectF(5 * u, 13 * u, 6 * u, 6 * u))
    elif name == "eraser":
        p.drawRoundedRect(QRectF(6 * u, 7 * u, 12 * u, 10 * u), 2 * u, 2 * u)
        p.drawLine(QPointF(10 * u, 7 * u), QPointF(10 * u, 17 * u))
    elif name == "analyze":
        p.drawRoundedRect(QRectF(4 * u, 4 * u, 6 * u, 6 * u), 1.5 * u, 1.5 * u)
        p.drawRoundedRect(QRectF(14 * u, 14 * u, 6 * u, 6 * u), 1.5 * u, 1.5 * u)
        p.drawLine(QPointF(15 * u, 6 * u), QPointF(19 * u, 6 * u))
        p.drawLine(QPointF(17 * u, 4 * u), QPointF(17 * u, 8 * u))
        p.drawLine(QPointF(5 * u, 18 * u), QPointF(9 * u, 18 * u))
    elif name == "annotate":
        p.drawRect(QRectF(4 * u, 5 * u, 16 * u, 14 * u))
        p.drawLine(QPointF(7 * u, 15 * u), QPointF(11 * u, 11 * u))
        p.drawLine(QPointF(11 * u, 11 * u), QPointF(14 * u, 14 * u))
        p.drawEllipse(QPointF(16 * u, 9 * u), 1.4 * u, 1.4 * u)
    elif name == "style":
        p.drawEllipse(QPointF(12 * u, 12 * u), 2.2 * u, 2.2 * u)
        p.drawLine(QPointF(12 * u, 2.5 * u), QPointF(12 * u, 7 * u))
        p.drawLine(QPointF(12 * u, 17 * u), QPointF(12 * u, 21.5 * u))
        p.drawLine(QPointF(2.5 * u, 12 * u), QPointF(7 * u, 12 * u))
        p.drawLine(QPointF(17 * u, 12 * u), QPointF(21.5 * u, 12 * u))
        p.drawLine(QPointF(5.3 * u, 5.3 * u), QPointF(8.5 * u, 8.5 * u))
        p.drawLine(QPointF(15.5 * u, 15.5 * u), QPointF(18.7 * u, 18.7 * u))
        p.drawLine(QPointF(18.7 * u, 5.3 * u), QPointF(15.5 * u, 8.5 * u))
        p.drawLine(QPointF(8.5 * u, 15.5 * u), QPointF(5.3 * u, 18.7 * u))
    elif name == "camera_angle":
        p.drawRoundedRect(QRectF(7 * u, 8 * u, 10 * u, 8 * u), 1.5 * u, 1.5 * u)
        p.drawLine(QPointF(9 * u, 8 * u), QPointF(10.5 * u, 5.5 * u))
        p.drawLine(QPointF(10.5 * u, 5.5 * u), QPointF(14 * u, 5.5 * u))
        p.drawEllipse(QPointF(12 * u, 12 * u), 2.1 * u, 2.1 * u)
        p.drawArc(QRectF(3.5 * u, 2.5 * u, 17 * u, 19 * u), 210 * 16, 120 * 16)
        p.drawEllipse(QPointF(5.2 * u, 17.3 * u), 1.6 * u, 1.6 * u)
        p.drawEllipse(QPointF(18.8 * u, 17.3 * u), 1.6 * u, 1.6 * u)
    elif name == "mode_switch":
        p.drawRoundedRect(QRectF(4 * u, 5 * u, 11 * u, 11 * u), 2 * u, 2 * u)
        p.drawRoundedRect(QRectF(9 * u, 9 * u, 11 * u, 10 * u), 2 * u, 2 * u)
    elif name == "cutout":
        p.drawEllipse(QPointF(8 * u, 17 * u), 2.8 * u, 2.8 * u)
        p.drawEllipse(QPointF(16 * u, 17 * u), 2.8 * u, 2.8 * u)
        p.drawLine(QPointF(9.5 * u, 14.5 * u), QPointF(17 * u, 5 * u))
        p.drawLine(QPointF(14.5 * u, 14.5 * u), QPointF(7 * u, 5 * u))
    elif name == "upscale":
        p.drawRoundedRect(QRectF(4 * u, 4 * u, 16 * u, 16 * u), 2.5 * u, 2.5 * u)
        p.drawLine(QPointF(8 * u, 16 * u), QPointF(16 * u, 8 * u))
        p.drawLine(QPointF(11 * u, 8 * u), QPointF(16 * u, 8 * u))
        p.drawLine(QPointF(16 * u, 8 * u), QPointF(16 * u, 13 * u))
    elif name == "broom":
        p.drawLine(QPointF(6 * u, 18 * u), QPointF(18 * u, 6 * u))
        p.drawLine(QPointF(6 * u, 6 * u), QPointF(18 * u, 18 * u))
    elif name == "send":
        path = QPainterPath()
        path.moveTo(4 * u, 12 * u)
        path.lineTo(20 * u, 5 * u)
        path.lineTo(15 * u, 20 * u)
        path.lineTo(11 * u, 13.5 * u)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "collapse":
        p.drawLine(QPointF(9 * u, 6 * u), QPointF(15 * u, 12 * u))
        p.drawLine(QPointF(15 * u, 12 * u), QPointF(9 * u, 18 * u))
    elif name == "expand":
        p.drawLine(QPointF(15 * u, 6 * u), QPointF(9 * u, 12 * u))
        p.drawLine(QPointF(9 * u, 12 * u), QPointF(15 * u, 18 * u))

    p.end()
    return QIcon(px)
