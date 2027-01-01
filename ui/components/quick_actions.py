import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbManager
from core.config_manager import ConfigManager

# Vector SVG Nav Icons from Iconify (lsicon/menu-endways-filled, akar-icons/square, akar-icons/chevron-left)
SVG_NAV_ICONS = {
    "recents": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path fill="{color}" fill-rule="evenodd" d="M3 14V2h1v12zm3 0V2h1v12zm3 0V2h1v12zm3 0V2h1v12z" clip-rule="evenodd"/></svg>""",
    "home": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="18" height="18" x="3" y="3" fill="none" stroke="{color}" stroke-width="2.2" rx="3"/></svg>""",
    "back": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="{color}" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4" d="m15 4l-8 8l8 8"/></svg>""",
}


def create_svg_icon(svg_template: str, color: str = "#CBD5E1", size: int = 14) -> QIcon:
    """Render crisp High-DPI QIcon from SVG path template."""
    svg_data = svg_template.replace("{color}", color).encode("utf-8")
    renderer = QSvgRenderer(QByteArray(svg_data))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)


class QuickActionBar(QFrame):
    """Dock widget for sending instant physical key events, screenshots, and device utilities."""

    action_triggered = Signal(str, str)  # action_name, message
    open_apps_requested = Signal()
    pull_active_app_requested = Signal(str)  # serial
    secure_view_requested = Signal(str)  # serial
    desktop_mode_requested = Signal(str)  # serial

    def __init__(self, adb: AdbManager, config: Optional[ConfigManager] = None, process_manager=None, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.config = config
        self.process_manager = process_manager
        self.selected_serial: Optional[str] = None

        self.setObjectName("quickActionsCard")
        self.setStyleSheet(
            "QFrame#quickActionsCard { background-color: #171922; border: 1px solid #2B303E; border-radius: 8px; }"
        )

        pinned_map = self.config.get("pinned_sidebar_sections", {}) if self.config else {}
        self.is_pinned_expanded = pinned_map.get("quick_actions", True)

        self._setup_ui()
        self._update_expanded_state()

    def _update_pin_style(self):
        if self.is_pinned_expanded:
            self.btn_pin.setText("📌")
            self.btn_pin.setToolTip("Section is Pinned Open (Click to auto-collapse on mouse hover)")
            self.btn_pin.setStyleSheet(
                "QPushButton { background: #38BDF822; color: #38BDF8; border: 1px solid #38BDF855; border-radius: 4px; font-size: 10px; padding: 0px; }"
                "QPushButton:hover { background: #38BDF844; }"
            )
        else:
            self.btn_pin.setText("📍")
            self.btn_pin.setToolTip("Auto-collapsing on hover (Click to pin permanently expanded)")
            self.btn_pin.setStyleSheet(
                "QPushButton { background: transparent; color: #64748B; border: 1px solid #282C37; border-radius: 4px; font-size: 10px; padding: 0px; }"
                "QPushButton:hover { color: #38BDF8; border-color: #38BDF8; background: #38BDF811; }"
            )

    def _toggle_pin(self):
        self.is_pinned_expanded = not self.is_pinned_expanded
        self._update_pin_style()
        if self.config:
            pinned_map = self.config.get("pinned_sidebar_sections", {})
            pinned_map["quick_actions"] = self.is_pinned_expanded
            self.config.set("pinned_sidebar_sections", pinned_map)
        self._update_expanded_state()

    def _update_expanded_state(self):
        should_show = self.is_pinned_expanded or self.underMouse()
        self.body_widget.setVisible(should_show)

    def enterEvent(self, event):
        if not self.is_pinned_expanded:
            self.body_widget.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.is_pinned_expanded:
            self.body_widget.setVisible(False)
        super().leaveEvent(event)

    def set_device(self, serial: Optional[str]):
        self.selected_serial = serial
        self.setEnabled(bool(serial))

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 10, 12, 10)
        main_layout.setSpacing(8)

        # Header Row
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        lbl_title = QLabel("⚡ Quick Actions & Device Controls")
        lbl_title.setStyleSheet("font-size: 12px; font-weight: bold; color: #38BDF8; border: none;")
        header_row.addWidget(lbl_title)
        header_row.addStretch(1)

        self.btn_pin = QPushButton("📌" if self.is_pinned_expanded else "📍")
        self.btn_pin.setFixedSize(22, 22)
        self.btn_pin.setCursor(Qt.PointingHandCursor)
        self._update_pin_style()
        self.btn_pin.clicked.connect(self._toggle_pin)
        header_row.addWidget(self.btn_pin)

        main_layout.addLayout(header_row)

        # Body Widget containing Grid
        self.body_widget = QWidget()
        self.body_widget.setStyleSheet("background: transparent;")
        grid = QGridLayout(self.body_widget)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setSpacing(6)

        # Row 0: Screen & Power State (Unlock, Wake Up, Screen On, Screen Off)
        self.btn_unlock = self._create_btn("🔓 Unlock", self._unlock_device)
        self.btn_unlock.setToolTip("Wake screen and unlock (uses saved encrypted PIN if set in Device Profile)")
        self.btn_wake = self._create_btn("⚡ Wake Up", self._wake_up_device)
        self.btn_screen_on = self._create_btn("📱 Screen On", self._turn_screen_on)
        self.btn_screen_on.setToolTip("Scrcpy: Turn physical device display ON (Alt+Shift+O)")
        self.btn_screen_off = self._create_btn("💤 Screen Off", self._turn_screen_off)
        self.btn_screen_off.setToolTip("Scrcpy: Turn physical device display OFF while keeping mirroring active (Alt+O)")

        grid.addWidget(self.btn_unlock, 0, 0)
        grid.addWidget(self.btn_wake, 0, 1)
        grid.addWidget(self.btn_screen_on, 0, 2)
        grid.addWidget(self.btn_screen_off, 0, 3)

        # Row 1: Navigation Keys (Vector SVG Icons)
        self.btn_app_switch = self._create_btn(" Recents", lambda: self._send_key(187, "App Switch"), icon=create_svg_icon(SVG_NAV_ICONS["recents"], size=13))
        self.btn_home = self._create_btn(" Home", lambda: self._send_key(3, "Home"), icon=create_svg_icon(SVG_NAV_ICONS["home"], size=13))
        self.btn_back = self._create_btn(" Back", lambda: self._send_key(4, "Back"), icon=create_svg_icon(SVG_NAV_ICONS["back"], size=13))
        self.btn_notif = self._create_btn("🔔 Notifs", lambda: self._send_key(83, "Notifications"))

        grid.addWidget(self.btn_app_switch, 1, 0)
        grid.addWidget(self.btn_home, 1, 1)
        grid.addWidget(self.btn_back, 1, 2)
        grid.addWidget(self.btn_notif, 1, 3)

        # Row 2: Hardware & Utilities (Power, Screenshot, Vol +, Vol -)
        self.btn_power = self._create_btn("⏻ Power", lambda: self._send_key(26, "Power Button"))
        self.btn_screenshot = self._create_btn("📸 Screenshot", self._take_screenshot)
        self.btn_screenshot.setToolTip("Capture screenshot, copy to clipboard, and save to Pictures")
        self.btn_vol_up = self._create_btn("🔊 Vol +", lambda: self._send_key(24, "Volume Up"))
        self.btn_vol_down = self._create_btn("🔉 Vol -", lambda: self._send_key(25, "Volume Down"))

        grid.addWidget(self.btn_power, 2, 0)
        grid.addWidget(self.btn_screenshot, 2, 1)
        grid.addWidget(self.btn_vol_up, 2, 2)
        grid.addWidget(self.btn_vol_down, 2, 3)

        # Row 3: Advanced Actions (Move to PC, Secure View, DeX / Desktop, Restart ADB)
        self.btn_pull_app = self._create_btn("🔀 Move to PC", self._pull_active_app)
        self.btn_pull_app.setToolTip("Detect whatever app is open on the phone and move it to a PC Virtual Display window")
        self.btn_secure_view = self._create_btn("🛡️ Secure View", self._open_secure_view)
        self.btn_secure_view.setToolTip("Open 60 FPS interactive viewer for FLAG_SECURE apps that show black in Scrcpy (Android 14+)")
        self.btn_desktop_mode = self._create_btn("🖥️ DeX", self._open_desktop_mode)
        self.btn_desktop_mode.setToolTip("Launch a 1920×1080/240 landscape Desktop / DeX virtual display")
        self.btn_restart_adb = self._create_btn("🔄 Restart ADB", self._restart_adb)
        self.btn_restart_adb.setToolTip("Restart the local ADB server daemon")

        grid.addWidget(self.btn_pull_app, 3, 0)
        grid.addWidget(self.btn_secure_view, 3, 1)
        grid.addWidget(self.btn_desktop_mode, 3, 2)
        grid.addWidget(self.btn_restart_adb, 3, 3)

        main_layout.addWidget(self.body_widget)

    def _wake_up_device(self):
        if not self.selected_serial:
            return
        ok = self.adb.wake_up(self.selected_serial)
        if ok:
            self.action_triggered.emit("Wake Up", f"Sent wake up keyevent to {self.selected_serial}")

    def _pull_active_app(self):
        if not self.selected_serial:
            return
        self.pull_active_app_requested.emit(self.selected_serial)

    def _open_secure_view(self):
        if not self.selected_serial:
            return
        self.secure_view_requested.emit(self.selected_serial)

    def _open_desktop_mode(self):
        if not self.selected_serial:
            return
        self.desktop_mode_requested.emit(self.selected_serial)

    def _turn_screen_on(self):
        if not self.selected_serial:
            return
        scrcpy_ok = False
        if self.process_manager:
            scrcpy_ok = self.process_manager.send_scrcpy_shortcut(self.selected_serial, "screen_on")
        
        if scrcpy_ok:
            self.action_triggered.emit("Screen On", f"Sent Scrcpy Screen On command (Alt+Shift+O) to {self.selected_serial}")
        else:
            self.action_triggered.emit("Screen On", f"No active Scrcpy session found for {self.selected_serial}. Start mirroring to control screen state via Scrcpy.")

    def _turn_screen_off(self):
        if not self.selected_serial:
            return
        scrcpy_ok = False
        if self.process_manager:
            scrcpy_ok = self.process_manager.send_scrcpy_shortcut(self.selected_serial, "screen_off")
        
        if scrcpy_ok:
            self.action_triggered.emit("Screen Off", f"Sent Scrcpy Screen Off command (Alt+O) to {self.selected_serial}")
        else:
            self.action_triggered.emit("Screen Off", f"No active Scrcpy session found for {self.selected_serial}. Start mirroring to control screen state via Scrcpy.")

    def _unlock_device(self):
        if not self.selected_serial:
            return
        serial = self.selected_serial
        pin, press_enter = self.config.get_device_unlock_pin(serial) if self.config else ("", True)

        def _worker():
            ok, status_msg = self.adb.unlock_device_smart(serial, pin=pin, press_enter=press_enter)
            if ok:
                self.action_triggered.emit("Unlock", f"{status_msg} ({serial})")

        threading.Thread(target=_worker, daemon=True).start()

    def _create_btn(self, text: str, callback, icon: Optional[QIcon] = None) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("class", "quickAction")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(28)
        if icon and not icon.isNull():
            btn.setIcon(icon)
            btn.setIconSize(QSize(14, 14))
        btn.clicked.connect(callback)
        return btn

    def _send_key(self, keycode: int, name: str):
        if not self.selected_serial:
            return
        ok = self.adb.send_keyevent(self.selected_serial, keycode)
        if ok:
            self.action_triggered.emit(name, f"Sent keyevent {keycode} ({name}) to {self.selected_serial}")
        else:
            self.action_triggered.emit(name, f"Failed to send keyevent to {self.selected_serial}")

    def _take_screenshot(self):
        if not self.selected_serial:
            return

        png_bytes = self.adb.capture_screenshot_png(self.selected_serial)
        if not png_bytes:
            self.action_triggered.emit("Screenshot", f"Failed to capture screenshot from {self.selected_serial}")
            return

        pics_dir = Path.home() / "Pictures" / "Scrcpy_Screenshots"
        pics_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filepath = pics_dir / f"screenshot_{self.selected_serial}_{timestamp}.png"

        try:
            filepath.write_bytes(png_bytes)
            img = QImage.fromData(png_bytes, "PNG")
            if not img.isNull():
                QApplication.clipboard().setImage(img)
                self.action_triggered.emit("Screenshot", f"Copied to clipboard & saved to {filepath}")
            else:
                self.action_triggered.emit("Screenshot", f"Saved screenshot to {filepath}")
        except Exception as e:
            self.action_triggered.emit("Screenshot", f"Failed to save screenshot: {e}")

    def _restart_adb(self):
        ok, msg = self.adb.restart_server()
        status = "Success" if ok else "Error"
        self.action_triggered.emit("Restart ADB", f"ADB Server Restarted: {status}")
