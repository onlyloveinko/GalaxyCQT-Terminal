"""GalaxyCQT Terminal 入口。先设定 WebEngine 需要的环境，再创建界面。"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> None:
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    from galaxy_cqt.core.config import AppConfig
    from galaxy_cqt.core.secrets import load_dotenv
    from galaxy_cqt.ui.main_window import MainWindow
    from galaxy_cqt.ui.session import Session
    from galaxy_cqt.ui.theme import apply_theme, load_fonts, sans

    load_dotenv(Path.cwd() / ".env")
    app = QApplication(sys.argv)
    app.setApplicationName("GalaxyCQT Terminal")
    app.setOrganizationName("GalaxyCQT")
    load_fonts()
    app.setFont(sans(12))
    apply_theme(app)
    window = MainWindow(Session(AppConfig.load()))
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
