import multiprocessing
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager, get_bundle_dir, get_project_root
from ui.main_window import MainWindow
from ui.styles import DARK_THEME_QSS


def main():
    multiprocessing.freeze_support()
    # Enable High DPI scaling
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Scrcpy Studio")
    app.setOrganizationName("ScrcpyUI")

    # Single-instance guard: focus/restore existing window if already running
    server_name = f"ScrcpyStudio_SingleInstance_{os.environ.get('USERNAME', 'default')}"
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if probe.waitForConnected(250):
        wants_minimized = ("--minimized" in sys.argv or "-m" in sys.argv) and ("--show" not in sys.argv)
        probe.write(b"PING\n" if wants_minimized else b"SHOW\n")
        probe.flush()
        probe.waitForBytesWritten(250)
        probe.disconnectFromServer()
        sys.exit(0)

    QLocalServer.removeServer(server_name)
    instance_server = QLocalServer(app)
    instance_server.listen(server_name)

    # Set modern default font
    font = QFont("Segoe UI", 10)
    font.setStyleHint(QFont.SansSerif)
    app.setFont(font)

    # Apply Dark Fluent Stylesheet
    app.setStyleSheet(DARK_THEME_QSS)

    # Load App Icon if exists
    icon_path = get_bundle_dir() / "ui" / "assets" / "icon.ico"
    if not icon_path.exists():
        icon_path = get_bundle_dir() / "ui" / "assets" / "icon.png"
    if not icon_path.exists():
        icon_path = get_project_root() / "assets" / "icons" / "app_icon_option_2_minimal_emblem.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    config = ConfigManager()
    window = MainWindow(config)

    def _on_new_instance_connection():
        sock = instance_server.nextPendingConnection()
        if not sock:
            return
        sock.waitForReadyRead(200)
        payload = bytes(sock.readAll())
        sock.disconnectFromServer()
        sock.deleteLater()
        if b"SHOW" in payload:
            window._restore_from_tray()

    instance_server.newConnection.connect(_on_new_instance_connection)

    start_min = (
        "--minimized" in sys.argv
        or "-m" in sys.argv
        or config.get("start_minimized", False)
    ) and ("--show" not in sys.argv)

    if start_min:
        # Start minimized to system tray
        if config.get("tray_notifications_enabled", False) and hasattr(window, "tray_icon") and window.tray_icon.isVisible():
            window.tray_icon.showMessage(
                "Scrcpy Studio",
                "Started minimized to system tray.",
                window.tray_icon.MessageIcon.Information,
                2500,
            )
    else:
        window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
