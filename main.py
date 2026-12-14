# -*- coding: utf-8 -*-
"""Nano Banana 3 桌面端主入口。"""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.config_manager import ConfigManager
from app.ui.main_window import MainWindow
from app.ui.theme import APP_STYLESHEET


def main() -> int:
    """初始化 Qt 应用、加载全局暗黑极简主题并启动工作台主窗口。"""
    # 确保在以不同工作目录启动时也能定位到项目根目录下的 config.json / outputs
    project_root = Path(__file__).resolve().parent
    config_path = project_root / "config.json"

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Nano Banana 3")
    app.setStyleSheet(APP_STYLESHEET)

    cfg_mgr = ConfigManager(config_path=config_path)
    # 若 outputs_dir 为相对路径，固定到项目根目录，避免双击脚本路径偏移
    out_path = Path(cfg_mgr.config.outputs_dir)
    if not out_path.is_absolute():
        cfg_mgr.config.outputs_dir = str((project_root / out_path).resolve())

    window = MainWindow(config_manager=cfg_mgr)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
