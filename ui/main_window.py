import ctypes
import ctypes.wintypes
import os
import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QRect, QThread, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbDevice, AdbDeviceScanner, AdbManager, EnableTcpipWorker
from core.config_manager import ConfigManager
from core.icon_manager import IconManager
from core.process_manager import ProcessManager
from ui.components.app_launcher import AppLauncherWidget
from ui.components.command_injector import CommandInjectorWidget
from ui.components.device_card import DeviceCard
from ui.components.drop_zone import DropZoneWidget
from ui.components.favorites_bar import FavoriteAppsBar
from ui.components.file_explorer import FileExplorerWidget
from ui.components.log_viewer import LogViewer
from ui.components.quick_actions import QuickActionBar
from ui.components.settings_panel import SettingsPanel
from ui.components.stream_panel import StreamPanel
from ui.components.wireless_dialog import WirelessDialog
from ui.components.companion_bar import CompanionToolBar
from ui.components.device_profile_dialog import DeviceProfileDialog
from ui.components.app_updater_dialog import AppUpdaterDialog
from ui.components.secure_view_window import SecureViewWindow
from core.app_updater import APP_VERSION, AppUpdateChecker
from core.hotkey_manager import GlobalHotkeyManager


class AdbScanWorker(QThread):
    devices_ready = Signal(list)

    def __init__(self, adb: AdbManager, parent=None):
        super().__init__(parent)
        self.adb = adb

    def run(self):
        try:
            devs = self.adb.list_devices()
            self.devices_ready.emit(devs)
        except Exception:
            self.devices_ready.emit([])


class AutoReconnectWorker(QThread):
    finished_reconnect = Signal(int)

    def __init__(self, adb: AdbManager, serials: List[str], parent=None):
        super().__init__(parent)
        self.adb = adb
        self.serials = serials

    def run(self):
        connected_count = 0
        for s in self.serials:
            try:
                ok, _ = self.adb.connect_wireless(s)
                if ok:
                    connected_count += 1
            except Exception:
                pass
        self.finished_reconnect.emit(connected_count)


class MainWindow(QMainWindow):
    """Main application window for Scrcpy Studio."""

    auto_unlock_log = Signal(str)
    biometric_state_changed = Signal(str, bool, bool, str)  # serial, active, is_fp, pkg
    secure_window_detected = Signal(str, str)  # serial, pkg
    device_health_ready = Signal(str, object)  # serial, health_dict
    mirrored_notification_ready = Signal(str, str, str)  # serial, title, body

    def __init__(self, config_manager: ConfigManager, parent=None):
        super().__init__(parent)
        self.auto_unlock_log.connect(lambda msg: self._append_log("Unlock", msg))
        self.biometric_state_changed.connect(self._on_biometric_state_changed)
        self.secure_window_detected.connect(self._on_secure_window_detected)
        self.device_health_ready.connect(self._on_device_health_ready)
        self.mirrored_notification_ready.connect(self._on_mirrored_notification)
        self.config = config_manager
        self.adb = AdbManager(self.config.get_scrcpy_bin_dir())
        self.process_manager = ProcessManager(self.config.get_scrcpy_bin_dir(), adb=self.adb, parent=self)
        self.icon_manager = IconManager.get_instance(str(self.config.get_scrcpy_bin_dir() / "adb.exe"))
        self.icon_manager.icon_ready.connect(self._on_icon_ready_log)

        self.devices: Dict[str, AdbDevice] = {}
        self.selected_serial: Optional[str] = None
        self.card_widgets: Dict[str, DeviceCard] = {}
        self.companion_bars: Dict[str, CompanionToolBar] = {}
        self.secure_view_windows: Dict[str, SecureViewWindow] = {}
        self._biometric_active_state: Dict[str, bool] = {}
        self._biometric_woke_screen: Dict[str, bool] = {}
        self._biometric_poll_busy: bool = False
        self._secure_window_state: Dict[str, bool] = {}
        self._seen_notifications: Dict[str, set] = {}
        self._notif_poll_busy: bool = False
        self._health_poll_busy: bool = False
        self.pending_app_transfers: Dict[str, Tuple[str, str, str]] = {}

        self.setWindowTitle(f"Scrcpy Studio {APP_VERSION} — Android Control & Mirroring")
        self.setMinimumSize(1180, 720)

        # Match native window palette to dark theme so display-wake redraws never flash white
        dark_palette = self.palette()
        dark_palette.setColor(QPalette.Window, QColor("#121318"))
        dark_palette.setColor(QPalette.Base, QColor("#121318"))
        self.setPalette(dark_palette)
        self.setAutoFillBackground(True)

        # Responsive larger default size & load remembered window size
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        max_avail_w = (avail.width() - 40) if avail else 1920
        max_avail_h = (avail.height() - 60) if avail else 1080

        default_w = min(1380, max(1180, max_avail_w))
        default_h = min(900, max(720, max_avail_h))

        saved_w = self.config.get("main_window_width", default_w)
        saved_h = self.config.get("main_window_height", default_h)
        saved_x = self.config.get("main_window_x", None)
        saved_y = self.config.get("main_window_y", None)
        saved_max = self.config.get("main_window_maximized", False)

        target_w = max(1180, min(saved_w, max_avail_w if avail else saved_w))
        target_h = max(720, min(saved_h, max_avail_h if avail else saved_h))

        self.resize(target_w, target_h)
        if isinstance(saved_x, int) and isinstance(saved_y, int):
            target_rect = QRect(saved_x, saved_y, target_w, target_h)
            on_screen = False
            for scr in QApplication.screens():
                inter = scr.availableGeometry().intersected(target_rect)
                if inter.width() >= 100 and inter.height() >= 60:
                    on_screen = True
                    break
            if on_screen:
                self.move(saved_x, saved_y)

        self._last_normal_width = target_w
        self._last_normal_height = target_h
        self._last_normal_x = self.x()
        self._last_normal_y = self.y()

        self._geom_save_timer = QTimer(self)
        self._geom_save_timer.setSingleShot(True)
        self._geom_save_timer.setInterval(1000)
        self._geom_save_timer.timeout.connect(self._save_window_geometry)

        # Display-wake / High-DPI backing-store recovery (fixes small UI + white fill after monitor sleep)
        self._recovering_display = False
        self._window_handle_connected = False
        self._connected_screens = set()
        self._pending_display_reason = ""
        self._display_recovery_logged = False
        self._display_recovery_timer = QTimer(self)
        self._display_recovery_timer.setSingleShot(True)
        self._display_recovery_timer.setInterval(350)
        self._display_recovery_timer.timeout.connect(self._perform_display_recovery)
        self._display_recovery_followup = QTimer(self)
        self._display_recovery_followup.setSingleShot(True)
        self._display_recovery_followup.setInterval(1200)
        self._display_recovery_followup.timeout.connect(self._perform_display_recovery)
        # Lightweight watchdog: catches Qt/Win32 DPR or client-rect desync even when Windows drops wake messages
        self._dpi_sync_timer = QTimer(self)
        self._dpi_sync_timer.setInterval(2000)
        self._dpi_sync_timer.timeout.connect(self._check_display_dpi_sync)
        self._dpi_sync_timer.start()

        if saved_max:
            self.showMaximized()

        self._setup_ui()
        self._setup_display_recovery()
        self._update_header_runtime_status()
        self._setup_tray_icon()
        self._wire_signals()
        self._setup_hotkeys()
        # Immediately render initial pinned offline devices
        self._on_devices_updated([])
        self._start_scanner()
        # Lightweight background biometric/fingerprint prompt watcher (runs only while mirroring)
        self._biometric_timer = QTimer(self)
        self._biometric_timer.setInterval(2000)
        self._biometric_timer.timeout.connect(self._poll_biometric_prompts)
        self._biometric_timer.start()

        # Lightweight device health telemetry (temp, RAM, Wi-Fi Mbps) every 12s
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(12000)
        self._health_timer.timeout.connect(self._poll_device_health)
        self._health_timer.start()

        # Optional ADB phone notification mirroring every 5s
        self._notif_timer = QTimer(self)
        self._notif_timer.setInterval(5000)
        self._notif_timer.timeout.connect(self._poll_phone_notifications)
        self._notif_timer.start()

        # Attempt auto-connecting to pinned wireless devices on startup & periodically in background
        self._reconnect_worker: Optional[AutoReconnectWorker] = None
        QTimer.singleShot(500, self._auto_connect_pinned_devices)
        self._bg_reconnect_timer = QTimer(self)
        self._bg_reconnect_timer.setInterval(15000)
        self._bg_reconnect_timer.timeout.connect(lambda: self._auto_connect_pinned_devices(silent=True))
        self._bg_reconnect_timer.start()
        # Check if scrcpy is downloaded on first launch
        QTimer.singleShot(800, self._check_startup_scrcpy_status)
        # Check for Scrcpy Studio app updates in background (and re-check every 3 hours)
        QTimer.singleShot(2500, self._check_app_updates_in_background)
        self._app_update_timer = QTimer(self)
        self._app_update_timer.setInterval(3 * 60 * 60 * 1000)
        self._app_update_timer.timeout.connect(self._check_app_updates_in_background)
        self._app_update_timer.start()

    def _setup_ui(self):
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(16, 14, 16, 12)
        root_layout.setSpacing(12)

        # 1. Modern Top Header Bar
        header = QFrame()
        header.setStyleSheet("background-color: #161820; border-radius: 10px; border: 1px solid #282C37;")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 16, 10)
        header_layout.setSpacing(12)

        # App Logo & Title
        title_box = QHBoxLayout()
        title_box.setSpacing(8)
        lbl_icon = QLabel("⚡")
        lbl_icon.setStyleSheet("font-size: 20px;")
        title_box.addWidget(lbl_icon)

        lbl_title = QLabel("Scrcpy Studio")
        lbl_title.setObjectName("headingLabel")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #38BDF8; letter-spacing: 0.5px;")
        lbl_title.setMinimumWidth(110)
        title_box.addWidget(lbl_title)

        self.lbl_app_ver = QLabel(APP_VERSION)
        self.lbl_app_ver.setObjectName("badge")
        self.lbl_app_ver.setToolTip(f"Scrcpy Studio {APP_VERSION} (Click to check for Studio updates)")
        self.lbl_app_ver.setStyleSheet(
            "background-color: #1E293B; color: #94A3B8; padding: 2px 8px; border-radius: 4px; font-weight: 600; font-size: 11px; border: 1px solid #334155;"
        )
        self.lbl_app_ver.setCursor(Qt.PointingHandCursor)
        self.lbl_app_ver.mousePressEvent = lambda event: self._open_app_updater_dialog()
        title_box.addWidget(self.lbl_app_ver)

        self.lbl_ver = QLabel("Checking...")
        self.lbl_ver.setObjectName("badge")
        self.lbl_ver.mousePressEvent = lambda event: self._open_updater_dialog()
        title_box.addWidget(self.lbl_ver)

        header_layout.addLayout(title_box)

        header_layout.addSpacing(16)

        # Top Navigation Segmented Tab Bar
        nav_box = QFrame()
        nav_box.setStyleSheet("background-color: #111319; border-radius: 8px; border: 1px solid #232734; padding: 2px;")
        nav_layout = QHBoxLayout(nav_box)
        nav_layout.setContentsMargins(4, 2, 4, 2)
        nav_layout.setSpacing(4)

        self.nav_btn_mirror = QPushButton("🎮 Mirroring")
        self.nav_btn_mirror.setProperty("class", "navPill")
        self.nav_btn_mirror.setCursor(Qt.PointingHandCursor)
        self.nav_btn_mirror.clicked.connect(lambda: self._switch_page(0))
        nav_layout.addWidget(self.nav_btn_mirror)

        self.nav_btn_apps = QPushButton("📱 App Launcher")
        self.nav_btn_apps.setProperty("class", "navPill")
        self.nav_btn_apps.setCursor(Qt.PointingHandCursor)
        self.nav_btn_apps.clicked.connect(lambda: self._switch_page(1))
        nav_layout.addWidget(self.nav_btn_apps)

        self.nav_btn_files = QPushButton("📂 Files")
        self.nav_btn_files.setProperty("class", "navPill")
        self.nav_btn_files.setCursor(Qt.PointingHandCursor)
        self.nav_btn_files.clicked.connect(lambda: self._switch_page(2))
        nav_layout.addWidget(self.nav_btn_files)

        self.nav_btn_console = QPushButton("💻 ADB Console")
        self.nav_btn_console.setProperty("class", "navPill")
        self.nav_btn_console.setCursor(Qt.PointingHandCursor)
        self.nav_btn_console.clicked.connect(lambda: self._switch_page(3))
        nav_layout.addWidget(self.nav_btn_console)

        self.nav_btn_logs = QPushButton("📋 Logs")
        self.nav_btn_logs.setProperty("class", "navPill")
        self.nav_btn_logs.setCursor(Qt.PointingHandCursor)
        self.nav_btn_logs.clicked.connect(lambda: self._switch_page(4))
        nav_layout.addWidget(self.nav_btn_logs)

        self.nav_btn_settings = QPushButton("⚙️ Settings")
        self.nav_btn_settings.setProperty("class", "navPill")
        self.nav_btn_settings.setCursor(Qt.PointingHandCursor)
        self.nav_btn_settings.clicked.connect(lambda: self._switch_page(5))
        nav_layout.addWidget(self.nav_btn_settings)

        header_layout.addWidget(nav_box)

        header_layout.addStretch(1)

        # Header Action Buttons
        self.btn_wireless = QPushButton("🔍 Scan & Wireless ADB")
        self.btn_wireless.setObjectName("primaryBtn")
        self.btn_wireless.setCursor(Qt.PointingHandCursor)
        self.btn_wireless.clicked.connect(self._open_wireless_dialog)
        header_layout.addWidget(self.btn_wireless)

        self.btn_refresh = QPushButton("🔄 Refresh")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setFixedWidth(110)
        self.btn_refresh.clicked.connect(self._manual_refresh)
        header_layout.addWidget(self.btn_refresh)

        root_layout.addWidget(header)

        # ====================================================
        # 2. Main Stacked Pages View
        # ====================================================
        self.main_stack = QStackedWidget()

        # --- PAGE 0: 🎮 MIRRORING STUDIO ---
        page_mirror = QWidget()
        l_page_mirror = QVBoxLayout(page_mirror)
        l_page_mirror.setContentsMargins(0, 0, 0, 0)
        l_page_mirror.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setStyleSheet("QSplitter::handle { background-color: #21242D; width: 2px; }")

        # Left Column: Devices & Quick Controls
        left_container = QWidget()
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        dev_header = QHBoxLayout()
        lbl_devs = QLabel("CONNECTED DEVICES")
        lbl_devs.setStyleSheet("font-size: 12px; font-weight: bold; color: #94A3B8; letter-spacing: 0.5px;")
        dev_header.addWidget(lbl_devs)

        self.lbl_dev_count = QLabel("(0)")
        self.lbl_dev_count.setStyleSheet("color: #64748B; font-size: 11px;")
        dev_header.addWidget(self.lbl_dev_count)
        dev_header.addStretch(1)
        left_layout.addLayout(dev_header)

        # Scroll area for device cards
        self.device_scroll = QScrollArea()
        self.device_scroll.setWidgetResizable(True)
        self.device_scroll.setMinimumHeight(200)
        self.device_scroll.setMaximumHeight(520)

        self.device_container = QWidget()
        self.device_list_layout = QVBoxLayout(self.device_container)
        self.device_list_layout.setContentsMargins(6, 6, 6, 6)
        self.device_list_layout.setSpacing(10)
        self.device_list_layout.setAlignment(Qt.AlignTop)

        # Polished Empty State Widget
        self.empty_state_widget = QFrame()
        self.empty_state_widget.setMinimumHeight(160)
        self.empty_state_widget.setStyleSheet(
            "QFrame { background-color: #161820; border: 1px dashed #2E3342; border-radius: 8px; }"
        )
        empty_layout = QVBoxLayout(self.empty_state_widget)
        empty_layout.setContentsMargins(16, 20, 16, 20)
        empty_layout.setSpacing(12)

        lbl_empty_title = QLabel("📱 No Devices Connected")
        lbl_empty_title.setAlignment(Qt.AlignCenter)
        lbl_empty_title.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 14px; border: none;")
        empty_layout.addWidget(lbl_empty_title)

        lbl_empty_desc = QLabel("Connect phone via USB with USB Debugging enabled, or scan your Wi-Fi network below.")
        lbl_empty_desc.setAlignment(Qt.AlignCenter)
        lbl_empty_desc.setWordWrap(True)
        lbl_empty_desc.setStyleSheet("color: #94A3B8; font-size: 12px; border: none;")
        empty_layout.addWidget(lbl_empty_desc)

        btn_empty_scan = QPushButton("🔍 Auto-Scan Wi-Fi")
        btn_empty_scan.setObjectName("primaryBtn")
        btn_empty_scan.setFixedHeight(32)
        btn_empty_scan.setFixedWidth(160)
        btn_empty_scan.setCursor(Qt.PointingHandCursor)
        btn_empty_scan.clicked.connect(self._open_wireless_dialog)
        empty_layout.addWidget(btn_empty_scan, 0, Qt.AlignCenter)

        self.device_list_layout.addWidget(self.empty_state_widget)

        self.device_scroll.setWidget(self.device_container)
        left_layout.addWidget(self.device_scroll, 1)

        # ⭐ Favorite Apps Bar (Placed directly above Quick Actions)
        self.favorites_bar = FavoriteAppsBar(self.config, self.adb)
        left_layout.addWidget(self.favorites_bar, 0)

        # Quick Actions Bar
        self.quick_actions = QuickActionBar(self.adb, self.config, self.process_manager)
        left_layout.addWidget(self.quick_actions, 0)

        # Drag & Drop Zone
        self.drop_zone = DropZoneWidget(self.adb, self.config)
        left_layout.addWidget(self.drop_zone, 0)

        splitter.addWidget(left_container)

        # Right Column: Stream Configuration & Logs
        right_container = QWidget()
        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(10)

        # Stream Panel
        self.stream_panel = StreamPanel(self.config)
        right_layout.addWidget(self.stream_panel, 1)

        # Quick Log Preview on Mirroring Page
        self.log_viewer_mini = LogViewer()
        self.log_viewer_mini.setMinimumHeight(150)
        right_layout.addWidget(self.log_viewer_mini, 0)

        splitter.addWidget(right_container)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        splitter.setSizes([480, 780])

        l_page_mirror.addWidget(splitter)
        self.main_stack.addWidget(page_mirror)

        # --- PAGE 1: 📱 FULL-SIZE APP LAUNCHER ---
        self.app_launcher = AppLauncherWidget(self.adb, self.config)
        self.main_stack.addWidget(self.app_launcher)

        # --- PAGE 2: 📂 TWO-WAY ANDROID FILE EXPLORER ---
        self.file_explorer = FileExplorerWidget(self.adb, self.config)
        self.main_stack.addWidget(self.file_explorer)

        # --- PAGE 3: 💻 FULL-SIZE ADB COMMAND INJECTOR & CONSOLE ---
        page_console = QWidget()
        l_page_console = QVBoxLayout(page_console)
        l_page_console.setContentsMargins(0, 0, 0, 0)
        self.command_injector = CommandInjectorWidget(self.adb)
        l_page_console.addWidget(self.command_injector)
        self.main_stack.addWidget(page_console)

        # --- PAGE 3: 📋 DEDICATED SYSTEM LOGS VIEWER ---
        page_logs = QWidget()
        l_page_logs = QVBoxLayout(page_logs)
        l_page_logs.setContentsMargins(0, 0, 0, 0)
        self.log_viewer = LogViewer()
        l_page_logs.addWidget(self.log_viewer)
        self.main_stack.addWidget(page_logs)

        # --- PAGE 4: ⚙️ SETTINGS PANEL ---
        self.settings_panel = SettingsPanel(self.config)
        self.main_stack.addWidget(self.settings_panel)

        root_layout.addWidget(self.main_stack, 1)

        # Initialize active nav button
        self._switch_page(0)

        # 3. Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.lbl_status_device = QLabel("No device selected")
        self.lbl_status_engine = QLabel(f"Scrcpy Engine: {self.adb.adb_dir}")
        self.lbl_status_engine.setStyleSheet("color: #475569;")
        self.status_bar.addWidget(self.lbl_status_device, 1)
        self.status_bar.addPermanentWidget(self.lbl_status_engine)

    def _switch_page(self, index: int):
        self.main_stack.setCurrentIndex(index)
        buttons = [
            self.nav_btn_mirror,
            self.nav_btn_apps,
            self.nav_btn_files,
            self.nav_btn_console,
            self.nav_btn_logs,
            self.nav_btn_settings,
        ]
        for i, b in enumerate(buttons):
            b.setProperty("selected", str(i == index).lower())
            b.style().unpolish(b)
            b.style().polish(b)

    def _append_log(self, source: str, msg: str):
        self.log_viewer_mini.append_log(source, msg)
        self.log_viewer.append_log(source, msg)

    def _wire_signals(self):
        # Stream panel buttons
        self.stream_panel.launch_requested.connect(self._on_launch_current)
        self.stream_panel.stop_requested.connect(self._on_stop_current)
        self.stream_panel.settings_changed.connect(self._save_settings)

        # Favorite Apps Bar
        self.favorites_bar.active_stream_getter = lambda: self.stream_panel.get_settings()
        self.favorites_bar.launch_app_requested.connect(self._on_favorite_app_launch)
        self.favorites_bar.pull_active_app_requested.connect(self._on_pull_active_phone_app)
        self.favorites_bar.open_apps_manager_requested.connect(lambda: self._switch_page(1))

        # Quick actions
        self.quick_actions.action_triggered.connect(
            lambda act, msg: self._append_log(act, msg)
        )
        self.quick_actions.open_apps_requested.connect(lambda: self._switch_page(1))
        self.quick_actions.pull_active_app_requested.connect(self._on_pull_active_phone_app)
        self.quick_actions.secure_view_requested.connect(lambda s: self._open_secure_view(s, 0))
        self.quick_actions.desktop_mode_requested.connect(self._launch_desktop_mode)

        # Drop zone
        self.drop_zone.status_message.connect(
            lambda msg: self._append_log("FileTransfer", msg)
        )

        # File explorer
        self.file_explorer.status_message.connect(
            lambda msg: self._append_log("Files", msg)
        )

        # Command injector
        self.command_injector.command_executed.connect(
            lambda cmd, res: self._append_log(f"ADB:{cmd}", res[:120].replace('\n', ' '))
        )

        # App Launcher
        self.app_launcher.app_launched.connect(
            lambda pkg, msg: self._append_log("AppLauncher", msg)
        )
        self.app_launcher.action_completed.connect(
            lambda act, msg: self._append_log(act, msg)
        )
        self.app_launcher.app_display_launch_requested.connect(self._on_app_display_launch)
        self.app_launcher.favorite_toggled.connect(self.favorites_bar.refresh_favorites)

        # Settings panel
        self.settings_panel.runtime_update_requested.connect(self._open_updater_dialog)
        self.settings_panel.app_update_requested.connect(self._open_app_updater_dialog)
        self.settings_panel.refresh_rate_changed.connect(self._on_refresh_rate_changed)
        self.settings_panel.settings_changed.connect(self._save_settings)
        self.settings_panel.shortcuts_changed.connect(self._apply_hotkeys)

        # Process manager signals
        self.process_manager.session_started.connect(self._on_session_started)
        self.process_manager.session_stopped.connect(self._on_session_stopped)
        self.process_manager.display_id_ready.connect(self._on_virtual_display_id_ready)
        self.process_manager.log_output.connect(
            lambda serial, msg: self._append_log(f"Scrcpy:{serial}", msg)
        )
        self.process_manager.error_occurred.connect(
            lambda serial, err: self._append_log(f"Error:{serial}", err)
        )

    def _on_favorite_app_launch(self, serial: str, package: str, name: str, display_res: str = ""):
        if not self._check_runtime_installed():
            return
        if not serial:
            serial = self.selected_serial or next(
                (s for s, d in self.devices.items() if getattr(d, "state", getattr(d, "status", "")) == "device"),
                ""
            )
        if not serial:
            if hasattr(self, "tray_icon") and self.tray_icon.isVisible():
                self._notify(
                    "Favorite App",
                    "No connected Android device found.",
                    QSystemTrayIcon.MessageIcon.Warning,
                    3000,
                )
            else:
                QMessageBox.warning(self, "No Device", "Please connect an Android device first.")
            return
        session_id = f"{serial}::{package}"
        title = f"[{name}] {serial}"

        # Per-app customization from favorite apps configuration
        fav_entry = next((f for f in self.config.get_favorite_apps() if f.get("package") == package), {})
        active_stream = self.stream_panel.get_settings() if hasattr(self, "stream_panel") else {}

        # Use specific preset configured for this favorite app, or fallback to global launcher preset
        res = display_res if display_res else fav_entry.get("display_res", "")
        if not res:
            res = self.config.get("app_launcher_disp_res", "")

        ime_policy = fav_entry.get("display_ime_policy") or self.config.get("display_ime_policy", "local")

        settings = {
            "start_app": package,
            "new_display": True,
            "new_display_res": res,
            "bitrate": fav_entry.get("bitrate") or active_stream.get("bitrate", "8M"),
            "max_fps": fav_entry.get("max_fps") or active_stream.get("max_fps", "0"),
            "video_codec": fav_entry.get("video_codec") or active_stream.get("video_codec", "h264"),
            "rotation": fav_entry.get("rotation") or active_stream.get("rotation", "0"),
            "audio_enabled": fav_entry.get("audio_enabled", active_stream.get("audio_enabled", True)),
            "audio_codec": fav_entry.get("audio_codec") or active_stream.get("audio_codec", "opus"),
            "audio_dup": fav_entry.get("audio_dup", active_stream.get("audio_dup", False)),
            "no_vd_system_decorations": fav_entry.get("no_vd_system_decorations", False),
            "always_on_top": fav_entry.get("always_on_top", False),
            "borderless": fav_entry.get("borderless", False),
            "turn_screen_off": fav_entry.get("turn_screen_off", False),
            "stay_awake": fav_entry.get("stay_awake", True),
            "show_touches": fav_entry.get("show_touches", False),
            "display_ime_policy": ime_policy,
            "custom_args": fav_entry.get("custom_args", ""),
            "sync_clipboard": True,
            "force_stay_awake": True,
        }
        if res:
            preset = self.config.get_preset_by_value(res)
            if preset:
                if preset.get("win_w"):
                    settings["window_width"] = preset["win_w"]
                if preset.get("win_h"):
                    settings["window_height"] = preset["win_h"]

        res_info = f" ({res})" if res else " (Native)"
        clean_info = " (Clean)" if settings.get("no_vd_system_decorations") else ""
        fps_info = f" {settings.get('max_fps')}fps" if settings.get("max_fps") and settings.get("max_fps") != "0" else ""
        bit_info = f" {settings.get('bitrate')}" if settings.get("bitrate") else ""
        self._append_log("FavoriteApps", f"Launching favorite app '{name}' in virtual display window{res_info}{clean_info}{fps_info}{bit_info}...")
        self.process_manager.start_session(serial, settings, title, session_id=session_id)

    def _on_move_favorite_app_to_display(self, serial: str, package: str, name: str, display_res: str = ""):
        if not self._check_runtime_installed():
            return

        session_id = f"{serial}::{package}"
        # Check if a dedicated virtual display window is ALREADY running specifically for this app
        active_disp_id = self.process_manager.get_active_display_id(session_id)

        if active_disp_id is not None:
            ok, msg = self.adb.move_app_to_display(serial, package, active_disp_id)
            status = "Success" if ok else "Notice"
            self._append_log("AppTransfer", f"[{status}] {msg}")
        else:
            # Always open a new, independent dedicated Virtual Display window for this app
            self._append_log("AppTransfer", f"Opening dedicated Virtual Display window for '{name}' (awaiting display ID)...")
            self.pending_app_transfers[session_id] = (serial, package, name)

            fav_entry = next((f for f in self.config.get_favorite_apps() if f.get("package") == package), {})
            active_stream = self.stream_panel.get_settings() if hasattr(self, "stream_panel") else {}
            res = display_res if display_res else fav_entry.get("display_res", "")
            if not res:
                res = self.config.get("app_launcher_disp_res", "")

            ime_policy = fav_entry.get("display_ime_policy") or self.config.get("display_ime_policy", "local")
            title = f"[{name}] {serial}"
            settings = {
                "new_display": True,
                "new_display_res": res,
                "bitrate": fav_entry.get("bitrate") or active_stream.get("bitrate", "8M"),
                "max_fps": fav_entry.get("max_fps") or active_stream.get("max_fps", "0"),
                "video_codec": fav_entry.get("video_codec") or active_stream.get("video_codec", "h264"),
                "rotation": fav_entry.get("rotation") or active_stream.get("rotation", "0"),
                "audio_enabled": fav_entry.get("audio_enabled", active_stream.get("audio_enabled", True)),
                "audio_codec": fav_entry.get("audio_codec") or active_stream.get("audio_codec", "opus"),
                "audio_dup": fav_entry.get("audio_dup", active_stream.get("audio_dup", False)),
                "no_vd_system_decorations": fav_entry.get("no_vd_system_decorations", False),
                "always_on_top": fav_entry.get("always_on_top", False),
                "borderless": fav_entry.get("borderless", False),
                "turn_screen_off": fav_entry.get("turn_screen_off", False),
                "stay_awake": fav_entry.get("stay_awake", True),
                "show_touches": fav_entry.get("show_touches", False),
                "display_ime_policy": ime_policy,
                "custom_args": fav_entry.get("custom_args", ""),
                "sync_clipboard": True,
                "force_stay_awake": True,
                # Explicitly NO start_app so it pulls the existing task!
            }
            if res:
                preset = self.config.get_preset_by_value(res)
                if preset:
                    if preset.get("win_w"):
                        settings["window_width"] = preset["win_w"]
                    if preset.get("win_h"):
                        settings["window_height"] = preset["win_h"]

            self.process_manager.start_session(serial, settings, title, session_id=session_id)

    def _on_virtual_display_id_ready(self, session_key: str, display_id: int):
        if session_key in self.pending_app_transfers:
            serial, package, name = self.pending_app_transfers.pop(session_key)
            self._append_log("AppTransfer", f"Virtual Display #{display_id} is ready! Moving live authenticated '{name}' from phone...")
            # 200ms delay to let SurfaceFlinger finish window composition
            QTimer.singleShot(200, lambda: self._do_transfer(serial, package, name, display_id))

    def _do_transfer(self, serial: str, package: str, name: str, display_id: int):
        ok, msg = self.adb.move_app_to_display(serial, package, display_id)
        status = "Success" if ok else "Notice"
        self._append_log("AppTransfer", f"[{status}] {msg}")

    def _on_pull_active_phone_app(self, serial: Optional[str] = None):
        """Auto-detect whichever app is currently open on the phone and transfer it to PC Virtual Display."""
        if not serial:
            serial = self.selected_serial or next(
                (s for s, d in self.devices.items() if getattr(d, "state", getattr(d, "status", "")) == "device"),
                None
            )
        if not serial:
            self._append_log("AppTransfer", "[Notice] No connected Android device found to move apps from.")
            self._notify(
                "Move to PC",
                "No connected Android device found.",
                QSystemTrayIcon.MessageIcon.Warning,
                3000,
            )
            return

        if not self._check_runtime_installed():
            return

        pkg = self.adb.get_current_focused_package(serial)
        if not pkg or "launcher" in pkg.lower() or "systemui" in pkg.lower():
            self._append_log("AppTransfer", "[Notice] No active foreground app found open on phone screen.")
            if not self.isVisible():
                self._notify(
                    "Move to PC",
                    "No active foreground app open on phone screen.",
                    QSystemTrayIcon.MessageIcon.Warning,
                    3000,
                )
            return

        # Check if we have a friendly name or custom resolution preset in favorites
        name = pkg.split(".")[-1].capitalize()
        preset_res = ""
        favorites = self.config.get_favorite_apps()
        fav = next((f for f in favorites if f.get("package") == pkg), None)
        if fav:
            name = fav.get("name", name)
            preset_res = fav.get("display_res", "")

        self._append_log("AppTransfer", f"Detected active app '{name}' ({pkg}) on phone. Transferring to PC...")
        if not self.isVisible():
            self._notify(
                "Move to PC",
                f"Transferring '{name}' to PC Virtual Display...",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
        self._on_move_favorite_app_to_display(serial, pkg, name, preset_res)

    def _on_app_display_launch(self, serial: str, settings: Dict, package: str, title: str):
        if not self._check_runtime_installed():
            return
        session_id = f"{serial}::{package}"

        # Merge with active global stream defaults (framerate, bitrate, codecs, etc.)
        active_stream = self.stream_panel.get_settings() if hasattr(self, "stream_panel") else {}
        fav_entry = next((f for f in self.config.get_favorite_apps() if f.get("package") == package), {})

        final_settings = {
            "bitrate": fav_entry.get("bitrate") or active_stream.get("bitrate", "8M"),
            "max_fps": fav_entry.get("max_fps") or active_stream.get("max_fps", "0"),
            "video_codec": fav_entry.get("video_codec") or active_stream.get("video_codec", "h264"),
            "rotation": fav_entry.get("rotation") or active_stream.get("rotation", "0"),
            "audio_enabled": fav_entry.get("audio_enabled", active_stream.get("audio_enabled", True)),
            "audio_codec": fav_entry.get("audio_codec") or active_stream.get("audio_codec", "opus"),
            "audio_dup": fav_entry.get("audio_dup", active_stream.get("audio_dup", False)),
            "no_vd_system_decorations": fav_entry.get("no_vd_system_decorations", False),
            "always_on_top": fav_entry.get("always_on_top", False),
            "borderless": fav_entry.get("borderless", False),
            "turn_screen_off": fav_entry.get("turn_screen_off", active_stream.get("turn_screen_off", False)),
            "stay_awake": fav_entry.get("stay_awake", active_stream.get("stay_awake", True)),
            "show_touches": fav_entry.get("show_touches", active_stream.get("show_touches", False)),
            "display_ime_policy": fav_entry.get("display_ime_policy") or self.config.get("display_ime_policy", "local"),
            "custom_args": fav_entry.get("custom_args", ""),
            "sync_clipboard": True,
            "force_stay_awake": True,
        }
        # Overlay settings provided by launcher (start_app, new_display, new_display_res, window_width, window_height)
        final_settings.update({k: v for k, v in settings.items() if v is not None and v != ""})

        fps_info = f" {final_settings.get('max_fps')}fps" if final_settings.get("max_fps") and final_settings.get("max_fps") != "0" else ""
        bit_info = f" {final_settings.get('bitrate')}" if final_settings.get("bitrate") else ""
        codec_info = f" {final_settings.get('video_codec', '').upper()}" if final_settings.get("video_codec") else ""
        self._append_log("AppLauncher", f"Launching '{package}' in virtual display window{fps_info}{bit_info}{codec_info}...")
        self.process_manager.start_session(serial, final_settings, title, session_id=session_id)

    def _on_icon_ready_log(self, pkg: str, path: str, source: str, detail: str):
        if source == "adb":
            self._append_log("IconManager", f"Extracted '{pkg}' icon directly from device APK ({detail}) via ADB")
        else:
            self._append_log("IconManager", f"Retrieved '{pkg}' icon from {detail} metadata")

    def _start_scanner(self):
        if hasattr(self, "scanner") and self.scanner:
            try:
                self.scanner.devices_updated.disconnect()
            except Exception:
                pass
            if self.scanner.isRunning():
                self.scanner.stop()
        interval = self.config.get("auto_refresh_interval_ms", 2000)
        self.scanner = AdbDeviceScanner(self.adb, interval_ms=interval, parent=self)
        self.scanner.devices_updated.connect(self._on_devices_updated)
        self.scanner.start()

    def _auto_connect_pinned_devices(self, silent: bool = False):
        if not self.config.get("auto_reconnect_pinned", True):
            return
        if self._reconnect_worker and self._reconnect_worker.isRunning():
            return

        pinned = self.config.get_pinned_devices()
        connected_hw = {
            getattr(d, "hardware_serial", "")
            for d in self.devices.values()
            if getattr(d, "is_wireless", False) and getattr(d, "hardware_serial", "")
        }
        to_connect = []
        for p in pinned:
            serial = p.get("serial", "")
            hw = p.get("hardware_serial", "")
            # Only connect to wireless endpoints not already connected
            if serial and (":" in serial or p.get("is_wireless", False)):
                if serial not in self.devices and (not hw or hw not in connected_hw):
                    to_connect.append(serial)

        if not to_connect:
            return

        if not silent:
            self._append_log("System", f"Auto-reconnecting {len(to_connect)} pinned wireless device(s)...")

        worker = AutoReconnectWorker(self.adb, to_connect, self)
        self._reconnect_worker = worker
        worker.finished_reconnect.connect(
            lambda count, is_silent=silent: self._on_auto_reconnect_done(count, is_silent)
        )
        worker.finished.connect(lambda w=worker: self._clear_reconnect_worker(w))
        worker.start()

    def _clear_reconnect_worker(self, worker: AutoReconnectWorker):
        if self._reconnect_worker is worker:
            self._reconnect_worker = None
        worker.deleteLater()

    def _on_auto_reconnect_done(self, connected_count: int, silent: bool = False):
        if connected_count > 0:
            if silent:
                self._append_log("System", f"Background auto-reconnected {connected_count} pinned wireless device(s).")
            self._manual_refresh()
        elif not silent:
            self._manual_refresh()

    def _create_device_card(
        self,
        dev: AdbDevice,
        alias: str,
        is_active: bool = False,
        is_running: bool = False,
        is_pinned: bool = False,
        is_offline: bool = False
    ) -> DeviceCard:
        card = DeviceCard(
            dev,
            alias=alias,
            is_active=is_active,
            is_running=is_running,
            is_pinned=is_pinned,
            is_offline=is_offline,
            parent=self
        )
        card.selected.connect(self._on_device_selected)
        card.launch_requested.connect(lambda s=dev.serial: self._launch_device(s))
        card.otg_requested.connect(lambda s=dev.serial: self._launch_device_otg(s))
        card.stop_requested.connect(lambda s=dev.serial: self._stop_device(s))
        card.disconnect_requested.connect(lambda s=dev.serial: self._on_disconnect_device(s))
        card.tcpip_requested.connect(lambda s=dev.serial: self._on_enable_tcpip_device(s))
        card.remove_requested.connect(lambda s=dev.serial: self._on_remove_device(s))
        card.connect_requested.connect(self._on_reconnect_pinned_device)
        card.pin_toggled.connect(self._on_pin_toggled)
        card.profile_requested.connect(self._open_device_profile_dialog)
        card.move_up_requested.connect(self._on_move_device_up)
        card.move_down_requested.connect(self._on_move_device_down)
        card.screen_timeout_requested.connect(self._on_set_screen_timeout)
        return card

    def _on_move_device_up(self, serial: str):
        self._reorder_device(serial, direction=-1)

    def _on_move_device_down(self, serial: str):
        self._reorder_device(serial, direction=1)

    def _reorder_device(self, serial: str, direction: int):
        if not hasattr(self, "_ordered_serials") or serial not in self._ordered_serials:
            return
        idx = self._ordered_serials.index(serial)
        target_idx = idx + direction
        if 0 <= target_idx < len(self._ordered_serials):
            # Swap in memory list
            self._ordered_serials[idx], self._ordered_serials[target_idx] = (
                self._ordered_serials[target_idx],
                self._ordered_serials[idx],
            )
            # Re-position cards in the layout and update button states
            for i, s in enumerate(self._ordered_serials):
                c = self.card_widgets.get(s)
                if c:
                    self.device_list_layout.insertWidget(i, c)
                    c.set_reorder_enabled(
                        can_move_up=(i > 0),
                        can_move_down=(i < len(self._ordered_serials) - 1),
                    )

            # Persist order using hardware serials (or serials as fallback)
            persisted_order = []
            for s in self._ordered_serials:
                dev = self.devices.get(s)
                hw = getattr(dev, "hardware_serial", "")
                if not hw:
                    for p in self.config.get_pinned_devices():
                        if p.get("serial") == s and p.get("hardware_serial"):
                            hw = p.get("hardware_serial")
                            break
                persisted_order.append(hw or s)

            self.config.set_device_order(persisted_order)
            alias = self.config.get_device_alias(serial)
            dir_str = "up" if direction < 0 else "down"
            self._append_log("System", f"Rearranged devices: moved '{alias}' {dir_str}")

    def _on_devices_updated(self, device_list: List[AdbDevice]):
        self.devices = {d.serial: d for d in device_list}
        pinned_list = self.config.get_pinned_devices()
        pinned_map = {p["serial"]: p for p in pinned_list}

        # Count total active
        self.lbl_dev_count.setText(f"({len(device_list)})")

        if not device_list and not pinned_list:
            for card in list(self.card_widgets.values()):
                self.device_list_layout.removeWidget(card)
                card.setParent(None)
                card.deleteLater()
            self.card_widgets.clear()
            self._ordered_serials = []
            self.empty_state_widget.setVisible(True)
            self.selected_serial = None
            self.quick_actions.set_device(None)
            self.favorites_bar.set_device(None)
            self.drop_zone.set_device(None)
            self.command_injector.set_device(None)
            self.app_launcher.set_device(None)
            self.lbl_status_device.setText("No device connected")
            self._update_tray_menu()
            return

        self.empty_state_widget.setVisible(False)

        # Preserve selection or pick first active device
        last_serial = self.config.get("last_selected_serial", "")
        if self.selected_serial not in self.devices:
            if last_serial in self.devices:
                self.selected_serial = last_serial
            elif device_list:
                self.selected_serial = device_list[0].serial

        rendered_serials = set()
        valid_serials = set(self.devices.keys()) | set(pinned_map.keys())

        # Determine all candidate devices to display
        # List of tuples: (serial, AdbDevice, alias, is_active, is_running, is_pinned, is_offline)
        candidates = []

        # 1. Update existing or render new currently connected devices
        for dev in device_list:
            rendered_serials.add(dev.serial)
            is_active = (dev.serial == self.selected_serial)
            is_running = self.process_manager.is_running(dev.serial)
            is_pinned = self.config.is_pinned(dev.serial, hardware_serial=dev.hardware_serial)
            alias = self.config.get_device_alias(dev.serial, fallback=dev.display_name, hardware_serial=dev.hardware_serial)

            if is_pinned:
                cur_pinfo = pinned_map.get(dev.serial)
                if not cur_pinfo and dev.hardware_serial:
                    for p in pinned_list:
                        if p.get("hardware_serial") == dev.hardware_serial:
                            cur_pinfo = p
                            break
                if cur_pinfo and (cur_pinfo.get("connection_type") != dev.connection_type or not cur_pinfo.get("hardware_serial")):
                    cur_pinfo["connection_type"] = dev.connection_type
                    if dev.hardware_serial:
                        cur_pinfo["hardware_serial"] = dev.hardware_serial
                    self.config.pin_device(
                        dev.serial,
                        alias,
                        is_wireless=dev.is_wireless or (":" in dev.serial),
                        connection_type=dev.connection_type,
                        hardware_serial=dev.hardware_serial
                    )
            candidates.append((dev.serial, dev, alias, is_active, is_running, is_pinned, False))

        # 2. Update existing or render pinned devices that are currently offline / disconnected
        for serial, pinfo in pinned_map.items():
            if serial not in rendered_serials:
                hw_s = pinfo.get("hardware_serial", "")
                alias = self.config.get_device_alias(serial, fallback=pinfo.get("name", serial), hardware_serial=hw_s)
                is_wireless = pinfo.get("is_wireless", (":" in serial))
                conn_type = pinfo.get("connection_type", "wifi" if is_wireless else "usb")
                offline_dev = AdbDevice(
                    serial=serial,
                    state="offline",
                    model=alias,
                    is_wireless=is_wireless,
                    connection_type=conn_type,
                    hardware_serial=hw_s
                )
                candidates.append((serial, offline_dev, alias, False, False, True, True))

        # Sort candidates according to stored device_order
        device_order = self.config.get_device_order()
        def get_sort_key(item):
            s, d, _, _, _, _, _ = item
            hw = getattr(d, "hardware_serial", "")
            if hw and hw in device_order:
                return device_order.index(hw)
            if s in device_order:
                return device_order.index(s)
            return 9999

        candidates.sort(key=get_sort_key)
        self._ordered_serials = [c[0] for c in candidates]

        # Render or update cards in sorted order
        for idx, (serial, dev, alias, is_active, is_running, is_pinned, is_offline) in enumerate(candidates):
            if serial in self.card_widgets:
                card = self.card_widgets[serial]
                card.update_device(
                    dev,
                    alias=alias,
                    is_active=is_active,
                    is_running=is_running,
                    is_pinned=is_pinned,
                    is_offline=is_offline
                )
            else:
                card = self._create_device_card(
                    dev,
                    alias=alias,
                    is_active=is_active,
                    is_running=is_running,
                    is_pinned=is_pinned,
                    is_offline=is_offline
                )
                self.card_widgets[serial] = card

            # Position in layout and update reorder controls
            self.device_list_layout.insertWidget(idx, card)
            card.set_reorder_enabled(
                can_move_up=(idx > 0),
                can_move_down=(idx < len(candidates) - 1)
            )

        # Clean up stale cards
        for serial in list(self.card_widgets.keys()):
            if serial not in valid_serials:
                card = self.card_widgets.pop(serial)
                self.device_list_layout.removeWidget(card)
                card.setParent(None)
                card.deleteLater()

        self._update_selected_device_state()

    def _open_device_profile_dialog(self, serial: str):
        from ui.components.device_profile_dialog import DeviceProfileDialog
        dev = self.devices.get(serial)
        dlg = DeviceProfileDialog(serial, self.config, dev, self)
        dlg.profile_saved.connect(self._on_device_profile_saved)
        dlg.exec()

    def _on_device_profile_saved(self, serial: str):
        alias = self.config.get_device_alias(serial)
        if serial in self.card_widgets:
            self.card_widgets[serial].set_alias(alias)
        if serial == self.selected_serial:
            self._update_selected_device_state()
        self._update_tray_menu()
        self._manual_refresh()

    def _on_pin_toggled(self, serial: str, is_pinned: bool):
        if is_pinned:
            dev_name = self.config.get_device_alias(serial, serial)
            is_wireless = ":" in serial
            conn_type = "wifi" if is_wireless else "usb"
            if serial in self.devices:
                dev = self.devices[serial]
                is_wireless = dev.is_wireless or (":" in serial)
                conn_type = getattr(dev, "connection_type", "wifi" if is_wireless else "usb")
            self.config.pin_device(serial, dev_name, is_wireless, connection_type=conn_type)
            self._append_log("System", f"Pinned device {dev_name} ({serial})")
        else:
            self.config.unpin_device(serial)
            self._append_log("System", f"Unpinned device {serial}")

        # Refresh device list view
        self._manual_refresh()

    def _on_reconnect_pinned_device(self, serial: str):
        self._append_log("System", f"Connecting to pinned device: {serial}...")
        ok, msg = self.adb.connect_wireless(serial)
        if ok:
            self._append_log("ADB", f"Successfully reconnected to {serial}")
            self.config.add_recent_ip(serial)
        else:
            self._append_log("ADB", f"Failed to reconnect to {serial}: {msg}")
        self._manual_refresh()

    def _on_device_selected(self, serial: str):
        self.selected_serial = serial
        self.config.set("last_selected_serial", serial)
        for s, card in self.card_widgets.items():
            card.set_active(s == serial)
        self._update_selected_device_state()

    def _update_selected_device_state(self):
        if not self.selected_serial or self.selected_serial not in self.devices:
            self.stream_panel.set_active_device(None)
            self.quick_actions.set_device(None)
            self.favorites_bar.set_device(None)
            self.drop_zone.set_device(None)
            self.command_injector.set_device(None)
            self.app_launcher.set_device(None)
            self.file_explorer.set_device(None)
            self.lbl_status_device.setText("No device selected")
            self._update_tray_menu()
            return

        dev = self.devices[self.selected_serial]
        alias = self.config.get_device_alias(dev.serial, dev.display_name)
        self.stream_panel.set_active_device(dev.serial, alias)
        self.quick_actions.set_device(dev.serial)
        self.favorites_bar.set_device(dev.serial)
        self.drop_zone.set_device(dev.serial)
        self.command_injector.set_device(dev.serial)
        self.app_launcher.set_device(dev.serial)
        self.file_explorer.set_device(dev.serial)
        self.lbl_status_device.setText(f"Active Device: {alias} ({dev.serial})")
        self._update_tray_menu()

    def _setup_hotkeys(self):
        """Initialize global Windows hotkey manager and in-app shortcuts."""
        self.hotkey_manager = GlobalHotkeyManager(int(self.winId()), self)
        self.hotkey_manager.mirror_triggered.connect(self._on_hotkey_mirror)
        self.hotkey_manager.move_to_pc_triggered.connect(lambda: self._on_pull_active_phone_app(None))
        self.hotkey_manager.show_app_triggered.connect(self._restore_from_tray)
        self.hotkey_manager.status_changed.connect(self._on_hotkey_status_changed)
        self._in_app_shortcuts = []
        self._apply_hotkeys()

    def _apply_hotkeys(self):
        if not hasattr(self, "hotkey_manager"):
            return
        sc = self.config.get_shortcuts()
        self.hotkey_manager.apply_config(sc)

        # Update in-app QShortcut instances for when window is focused
        for s in getattr(self, "_in_app_shortcuts", []):
            s.setEnabled(False)
            s.deleteLater()
        self._in_app_shortcuts = []

        m_seq = sc.get("mirror_screen", "")
        if m_seq:
            sc_m = QShortcut(QKeySequence(m_seq), self)
            sc_m.activated.connect(self._on_hotkey_mirror)
            self._in_app_shortcuts.append(sc_m)

        p_seq = sc.get("move_to_pc", "")
        if p_seq:
            sc_p = QShortcut(QKeySequence(p_seq), self)
            sc_p.activated.connect(lambda: self._on_pull_active_phone_app(None))
            self._in_app_shortcuts.append(sc_p)

        self._update_tray_menu()

    def _on_hotkey_mirror(self):
        target = self.selected_serial or next(
            (s for s, d in self.devices.items() if getattr(d, "state", getattr(d, "status", "")) == "device"),
            None
        )
        if target:
            self._launch_device(target)
        else:
            self._notify(
                "Mirror Screen",
                "No connected Android device found.",
                QSystemTrayIcon.MessageIcon.Warning,
                3000,
            )

    def _on_hotkey_status_changed(self, msg: str):
        if hasattr(self, "settings_panel"):
            self.settings_panel.set_hotkey_status(msg)
        self._append_log("Hotkeys", msg)

    def _on_launch_current(self):
        if not self.selected_serial:
            QMessageBox.warning(self, "No Device", "Please select a connected device first.")
            return
        self._launch_device(self.selected_serial)

    def _on_stop_current(self):
        if not self.selected_serial:
            return
        self._stop_device(self.selected_serial)

    def _on_disconnect_device(self, serial: str):
        if not serial:
            return
        # Stop active mirroring session first if running
        if self.process_manager.is_running(serial):
            self.process_manager.stop_session(serial)

        self._append_log("System", f"Disconnecting {serial}...")
        ok, msg = self.adb.disconnect_wireless(serial)
        self._append_log("ADB", f"Disconnected {serial}: {msg or ('OK' if ok else 'Failed')}")
        self._manual_refresh()

    def _on_enable_tcpip_device(self, serial: str):
        if not serial:
            return
        if not hasattr(self, "_tcpip_workers"):
            self._tcpip_workers: Dict[str, EnableTcpipWorker] = {}
        existing = self._tcpip_workers.get(serial)
        if existing and existing.isRunning():
            return

        if serial in self.card_widgets:
            self.card_widgets[serial].set_tcpip_busy(True)

        self._append_log("System", f"Enabling TCP/IP port 5555 and auto-connecting wirelessly for {serial}...")
        worker = EnableTcpipWorker(self.adb, serial, port=5555, parent=self)
        self._tcpip_workers[serial] = worker
        worker.finished_result.connect(self._on_tcpip_finished)
        worker.start()

    def _on_tcpip_finished(self, serial: str, success: bool, endpoint: str, message: str):
        worker = getattr(self, "_tcpip_workers", {}).pop(serial, None)
        if worker is not None:
            worker.deleteLater()

        if serial in self.card_widgets:
            self.card_widgets[serial].set_tcpip_busy(False)

        self._append_log("ADB", message)
        if endpoint:
            self.config.add_recent_ip(endpoint)

        self._manual_refresh()

        title = "Wireless ADB Ready" if success else "Wireless ADB Notice"
        icon = QSystemTrayIcon.Information if success else QSystemTrayIcon.Warning
        self._notify(title, message, icon, 4000)

    def _on_set_screen_timeout(self, serial: str, timeout_ms: int):
        if not serial:
            return
        if timeout_ms >= 3600000:
            label = f"{timeout_ms // 3600000}h"
        elif timeout_ms >= 60000:
            label = f"{timeout_ms // 60000}m"
        else:
            label = f"{timeout_ms // 1000}s"

        ok = self.adb.set_screen_off_timeout(serial, timeout_ms)
        if ok:
            self._append_log("ADB", f"Set screen timeout for {serial} to {label} ({timeout_ms} ms)")
        else:
            self._append_log("ADB", f"Failed to set screen timeout for {serial} to {label}")
        self._manual_refresh()

    def _on_remove_device(self, serial: str):
        if not serial:
            return
        # Stop active mirroring session first if running
        if self.process_manager.is_running(serial):
            self.process_manager.stop_session(serial)

        # Unpin device from persistent config
        if self.config.is_pinned(serial):
            self.config.unpin_device(serial)
            self._append_log("System", f"Removed and unpinned device {serial}")

        # If it is a wireless endpoint, disconnect it
        if ":" in serial or (serial in self.devices and self.devices[serial].is_wireless):
            self.adb.disconnect_wireless(serial)

        self._manual_refresh()

    def _open_device_profile_dialog(self, serial: str):
        dev = self.devices.get(serial)
        dlg = DeviceProfileDialog(serial, self.config, device=dev, parent=self)
        dlg.profile_saved.connect(lambda s: self._manual_refresh())
        dlg.exec()

    def _update_header_runtime_status(self):
        """Update header version badge styling based on runtime availability."""
        if self.config.is_scrcpy_installed():
            scrcpy_version = self.config.get_scrcpy_version(force_refresh=True)
            self.lbl_ver.setText(f"Scrcpy {scrcpy_version}")
            self.lbl_ver.setToolTip(f"Bundled Scrcpy Binary Engine: {scrcpy_version} (Up to Date • Click to manage)")
            self.lbl_ver.setStyleSheet(
                "background-color: #1E222D; color: #94A3B8; padding: 2px 8px; border-radius: 4px; font-weight: 600; font-size: 11px; border: 1px solid #334155;"
            )
            self.lbl_ver.setCursor(Qt.PointingHandCursor)
        else:
            self.lbl_ver.setText("Scrcpy: Not Installed ⬇")
            self.lbl_ver.setToolTip("Scrcpy runtime binaries are not downloaded yet. Click to download.")
            self.lbl_ver.setStyleSheet(
                "background-color: #7F1D1D; color: #FCA5A5; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px; border: 1px solid #EF4444;"
            )
            self.lbl_ver.setCursor(Qt.PointingHandCursor)

    def _check_startup_scrcpy_status(self):
        """Prompt if missing or quietly check for updates in background if installed."""
        if not self.config.is_scrcpy_installed():
            res = QMessageBox.question(
                self,
                "Download Scrcpy Runtime",
                "Scrcpy runtime binaries were not found.\n\n"
                "Would you like to download the official 64-bit Scrcpy binaries from GitHub now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if res == QMessageBox.Yes:
                self._open_updater_dialog()
        else:
            # Quiet background check for new releases
            current_ver = self.config.get_scrcpy_version()
            from core.scrcpy_updater import ScrcpyUpdateChecker
            self._bg_checker = ScrcpyUpdateChecker(current_ver, self)
            self._bg_checker.check_finished.connect(self._on_bg_update_check_finished)
            self._bg_checker.start()

    def _check_app_updates_in_background(self):
        """Quiet background check for Scrcpy Studio releases on GitHub."""
        existing = getattr(self, "_bg_app_checker", None)
        if existing is not None:
            try:
                if existing.isRunning():
                    return
            except RuntimeError:
                pass
        self._bg_app_checker = AppUpdateChecker(APP_VERSION, self)
        self._bg_app_checker.check_finished.connect(self._on_bg_app_update_checked)
        self._bg_app_checker.finished.connect(self._on_bg_app_checker_done)
        self._bg_app_checker.start()

    def _on_bg_app_checker_done(self):
        checker = getattr(self, "_bg_app_checker", None)
        self._bg_app_checker = None
        if checker is not None:
            checker.deleteLater()

    def _on_bg_app_update_checked(self, has_update: bool, release_info: dict, message: str, notify: bool = True):
        """If a newer Scrcpy Studio version is available on GitHub, highlight the Studio badge."""
        if has_update and release_info:
            tag = release_info.get("tag", "")
            self.lbl_app_ver.setText(f"{APP_VERSION} ⬆ {tag}")
            self.lbl_app_ver.setToolTip(f"A newer version of Scrcpy Studio ({tag}) is available on GitHub! Click to update.")
            self.lbl_app_ver.setStyleSheet(
                "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284C7, stop:1 #38BDF8); "
                "color: #FFFFFF; font-weight: 800; font-size: 11px; padding: 2px 9px; border-radius: 4px; border: 1px solid #7DD3FC;"
            )
            if notify and tag != getattr(self, "_notified_app_update_tag", ""):
                self._notified_app_update_tag = tag
                self._notify(
                    "Scrcpy Studio Update Available",
                    f"Scrcpy Studio {tag} is available on GitHub with new features and improvements!",
                    QSystemTrayIcon.Information,
                    5000,
                )
        else:
            self.lbl_app_ver.setText(APP_VERSION)
            self.lbl_app_ver.setToolTip(f"Scrcpy Studio {APP_VERSION} (Up to Date • Click to check for updates)")
            self.lbl_app_ver.setStyleSheet(
                "background-color: #1E293B; color: #94A3B8; padding: 2px 8px; border-radius: 4px; font-weight: 600; font-size: 11px; border: 1px solid #334155;"
            )

    def _open_app_updater_dialog(self):
        dlg = AppUpdaterDialog(self)
        dlg.update_checked.connect(lambda has_upd, info, msg: self._on_bg_app_update_checked(has_upd, info, msg, notify=False))
        dlg.exec()

    def _on_bg_update_check_finished(self, has_update: bool, release_info: dict, message: str):
        """If a newer Scrcpy version is available on GitHub, highlight the runtime badge."""
        if has_update and release_info:
            tag = release_info.get("tag", "")
            curr_ver = self.config.get_scrcpy_version()
            self.lbl_ver.setText(f"Scrcpy {curr_ver} ⬆ {tag}")
            self.lbl_ver.setToolTip(f"Official Scrcpy runtime {tag} is available on GitHub! Click to update.")
            self.lbl_ver.setStyleSheet(
                "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #D97706, stop:1 #F59E0B); "
                "color: #0F172A; font-weight: 800; font-size: 11px; padding: 2px 9px; border-radius: 4px; border: 1px solid #FCD34D;"
            )
        else:
            self._update_header_runtime_status()

    def _check_runtime_installed(self) -> bool:
        """Verify Scrcpy runtime is available before attempting to launch mirroring or ADB actions."""
        if not self.config.is_scrcpy_installed():
            res = QMessageBox.question(
                self,
                "Scrcpy Runtime Required",
                "Official Scrcpy runtime binaries are required to perform this action.\n\n"
                "Would you like to download Scrcpy from GitHub now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if res == QMessageBox.Yes:
                self._open_updater_dialog()
            return False
        return True

    def _launch_device(self, serial: str, extra_override: Optional[Dict] = None):
        if not self._check_runtime_installed():
            return

        if serial == self.selected_serial:
            settings = self.stream_panel.get_settings()
        else:
            settings = self.config.get_device_settings(serial).copy()

        if extra_override:
            settings.update(extra_override)

        dev_name = self.config.get_device_alias(serial)
        if not dev_name and serial in self.devices:
            dev_name = self.devices[serial].display_name

        self._append_log("System", f"Starting mirroring session for {dev_name} ({serial})...")
        if not settings.get("otg_mode", False) and not settings.get("no_video", False):
            self._maybe_auto_unlock(serial)
        self.process_manager.start_session(serial, settings, dev_name)

    def _maybe_auto_unlock(self, serial: str):
        """If enabled in the device profile, run smart unlock asynchronously when mirroring starts."""
        dev = self.devices.get(serial)
        hw_serial = dev.hardware_serial if dev and getattr(dev, "hardware_serial", "") else ""
        if not self.config.get_device_auto_unlock(serial, hardware_serial=hw_serial):
            return
        pin, press_enter = self.config.get_device_unlock_pin(serial, hardware_serial=hw_serial)

        def _worker():
            try:
                ok, status_msg = self.adb.unlock_device_smart(
                    serial, pin=pin, press_enter=press_enter, wake_if_unlocked=False
                )
                self.auto_unlock_log.emit(f"[Auto-Unlock] {status_msg} ({serial})")
            except Exception as e:
                self.auto_unlock_log.emit(f"[Auto-Unlock] Failed for {serial}: {e}")

        threading.Thread(target=_worker, daemon=True).start()

    def _launch_device_otg(self, serial: str):
        self._launch_device(serial, extra_override={"otg_mode": True})

    def _stop_device(self, serial: str):
        self._append_log("System", f"Stopping session for {serial}...")
        self.process_manager.stop_session(serial)

    def _on_session_started(self, serial: str):
        real_serial = serial.split("::")[0]
        if real_serial in self.card_widgets:
            self.card_widgets[real_serial].set_running(True)
        if serial in self.card_widgets:
            self.card_widgets[serial].set_running(True)

        # Spawn magnetic companion toolbar if enabled
        if self.config.get("enable_companion_toolbar", True):
            if serial not in self.companion_bars:
                try:
                    bar = CompanionToolBar(
                        session_key=serial,
                        process_manager=self.process_manager,
                        adb=self.adb,
                        config=self.config,
                        on_pull_app=self._on_pull_active_phone_app,
                        on_secure_view=self._open_secure_view,
                        parent=None,
                    )
                    bar.action_triggered.connect(
                        lambda act, msg: self._append_log(f"Toolbar:{act}", msg)
                    )
                    self.companion_bars[serial] = bar
                    bar.show()
                except Exception as e:
                    self._append_log("Toolbar", f"Failed to initialize companion bar: {e}")

    def _on_session_stopped(self, serial: str, exit_code: int):
        real_serial = serial.split("::")[0]
        if real_serial in self.card_widgets:
            self.card_widgets[real_serial].set_running(False)
        if serial in self.card_widgets:
            self.card_widgets[serial].set_running(False)

        # Close and cleanup companion bar
        if serial in self.companion_bars:
            bar = self.companion_bars.pop(serial)
            try:
                bar.close()
                bar.deleteLater()
            except Exception:
                pass

    def _save_settings(self):
        current = self.stream_panel.get_settings()
        self.config.set("current_settings", current)

    def _manual_refresh(self):
        self._append_log("System", "Refreshing devices...")
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("🔄 Refreshing...")

        self._refresh_worker = AdbScanWorker(self.adb, self)
        self._refresh_worker.devices_ready.connect(self._on_manual_refresh_done)
        self._refresh_worker.finished.connect(self._refresh_worker.deleteLater)
        self._refresh_worker.start()

    def _on_manual_refresh_done(self, devs: List[AdbDevice]):
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("🔄 Refresh")
        self._on_devices_updated(devs)

    def _open_wireless_dialog(self):
        if not self._check_runtime_installed():
            return
        dlg = WirelessDialog(self.adb, self.config, self.selected_serial, self)
        dlg.connection_successful.connect(lambda ip: self._manual_refresh())
        dlg.exec()

    def _setup_tray_icon(self):
        """Create and configure the Windows System Tray icon with dynamic quick actions."""
        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(self.windowIcon() if not self.windowIcon().isNull() else self.style().standardIcon(self.style().StandardPixmap.SP_ComputerIcon))
        self.tray_icon.setToolTip("Scrcpy Studio — Android Control & Mirroring")

        self.tray_menu = QMenu()
        self.tray_menu.aboutToShow.connect(self._update_tray_menu)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self._update_tray_menu()
        self.tray_icon.show()

    def _update_tray_menu(self):
        """Rebuild the system tray context menu with live device & favorite apps."""
        if not hasattr(self, "tray_menu") or self.tray_menu is None:
            return

        self.tray_menu.clear()

        # Determine target device (selected or first online connected device)
        online_serials = [
            s for s, d in self.devices.items()
            if getattr(d, "state", getattr(d, "status", "")) == "device"
        ]
        target_serial = (
            self.selected_serial
            if (self.selected_serial and self.selected_serial in self.devices and getattr(self.devices[self.selected_serial], "state", getattr(self.devices[self.selected_serial], "status", "")) == "device")
            else (online_serials[0] if online_serials else None)
        )

        # Title / Device Header & Actions
        shortcuts = self.config.get_shortcuts()
        sc_mirror = shortcuts.get("mirror_screen", "")
        sc_pull = shortcuts.get("move_to_pc", "")
        lbl_mirror = f"🚀 Mirror Phone Screen\t({sc_mirror})" if sc_mirror else "🚀 Mirror Phone Screen"
        lbl_pull = f"🔀 Move to PC (Active App)\t({sc_pull})" if sc_pull else "🔀 Move to PC (Active App)"

        if target_serial:
            dev = self.devices.get(target_serial)
            dev_name = self.config.get_device_alias(target_serial, dev.display_name if dev else target_serial)
            header_act = self.tray_menu.addAction(f"📱 {dev_name}")
            header_act.setEnabled(False)
            font = header_act.font()
            font.setBold(True)
            header_act.setFont(font)

            act_mirror = self.tray_menu.addAction(lbl_mirror)
            act_mirror.triggered.connect(lambda _, s=target_serial: self._launch_device(s))

            act_pull = self.tray_menu.addAction(lbl_pull)
            act_pull.setToolTip(f"Detect active app open on phone screen and transfer to PC Virtual Display ({sc_pull})")
            act_pull.triggered.connect(lambda _, s=target_serial: self._on_pull_active_phone_app(s))

            # Multi-device switcher if multiple devices are online
            if len(online_serials) > 1:
                dev_menu = self.tray_menu.addMenu("🔄 Switch Active Device")
                for s in online_serials:
                    d = self.devices.get(s)
                    d_alias = self.config.get_device_alias(s, d.display_name if d else s)
                    prefix = "✓ " if s == target_serial else "   "
                    dev_act = dev_menu.addAction(f"{prefix}{d_alias}")
                    dev_act.triggered.connect(lambda _, sel=s: self._on_device_selected(sel))
        else:
            header_act = self.tray_menu.addAction("📱 No Device Connected")
            header_act.setEnabled(False)

            act_pull = self.tray_menu.addAction(lbl_pull)
            act_pull.setToolTip(f"No connected device detected. Connect a device or click Refresh Devices ({sc_pull}).")
            act_pull.triggered.connect(lambda: self._on_pull_active_phone_app(None))

        self.tray_menu.addSeparator()

        # ⭐ Favorite Apps Quick-Launch Submenu
        favs = self.config.get_favorite_apps()
        if favs:
            menu_favs = self.tray_menu.addMenu("⭐ Quick-Launch Favorite Apps")
            for fav in favs:
                pkg = fav.get("package", "")
                name = fav.get("name", pkg)
                res = fav.get("display_res", "")
                app_icon = self.icon_manager.get_icon(pkg, target_serial) if target_serial else None
                if app_icon:
                    act_fav = menu_favs.addAction(app_icon, name)
                else:
                    act_fav = menu_favs.addAction(f"{fav.get('icon', '📱')} {name}")
                act_fav.triggered.connect(
                    lambda _, p=pkg, n=name, r=res, s=target_serial: self._on_favorite_app_launch(s or "", p, n, r)
                )

        self.tray_menu.addSeparator()

        # Window Controls
        act_show = self.tray_menu.addAction("🪟 Show Scrcpy Studio")
        act_show.triggered.connect(self._restore_from_tray)

        act_refresh = self.tray_menu.addAction("🔄 Refresh Devices")
        act_refresh.triggered.connect(self._manual_refresh)

        act_update = self.tray_menu.addAction("🔄 Check / Download Scrcpy...")
        act_update.triggered.connect(self._open_updater_dialog)

        self.tray_menu.addSeparator()
        act_quit = self.tray_menu.addAction("❌ Quit Scrcpy Studio")
        act_quit.triggered.connect(self._force_quit)

    def _open_updater_dialog(self):
        from ui.components.scrcpy_updater_dialog import ScrcpyUpdaterDialog

        # Remember currently connected wireless devices to restore after ADB restart
        self._pre_update_wireless_serials = [
            s for s, d in self.devices.items() if (":" in s or getattr(d, "is_wireless", False))
        ]

        dlg = ScrcpyUpdaterDialog(self.config, self)
        dlg.scrcpy_updated.connect(self._on_scrcpy_updated)
        dlg.exec()

    def _on_scrcpy_updated(self, new_version: str):
        self._update_header_runtime_status()
        bin_dir = self.config.get_scrcpy_bin_dir()
        self.adb = AdbManager(bin_dir)
        self.process_manager.scrcpy_dir = bin_dir
        self.process_manager.scrcpy_bin = str(bin_dir / "scrcpy.exe")
        self.process_manager.adb = self.adb
        self.icon_manager.adb_bin = str(bin_dir / "adb.exe")

        # Propagate refreshed AdbManager to all child components
        if hasattr(self, "favorites_bar"):
            self.favorites_bar.adb = self.adb
        if hasattr(self, "quick_actions"):
            self.quick_actions.adb = self.adb
        if hasattr(self, "drop_zone"):
            self.drop_zone.adb = self.adb
        if hasattr(self, "app_launcher"):
            self.app_launcher.adb = self.adb
        if hasattr(self, "command_injector"):
            self.command_injector.adb = self.adb
        if hasattr(self, "file_explorer"):
            self.file_explorer.adb = self.adb

        self._append_log("Updater", f"Scrcpy runtime successfully deployed ({new_version})!")
        self._start_scanner()

        # Restore wireless connections severed when ADB daemon was killed during update
        to_reconnect = list(getattr(self, "_pre_update_wireless_serials", []))
        for p in self.config.get_pinned_devices():
            s = p.get("serial", "")
            if s and (":" in s or p.get("is_wireless", False)) and s not in to_reconnect:
                to_reconnect.append(s)

        if to_reconnect:
            self._append_log("System", f"Auto-reconnecting {len(to_reconnect)} wireless device(s) after Scrcpy update...")
            self._reconnect_worker = AutoReconnectWorker(self.adb, to_reconnect, self)
            self._reconnect_worker.finished_reconnect.connect(self._manual_refresh)
            self._reconnect_worker.finished.connect(self._reconnect_worker.deleteLater)
            self._reconnect_worker.start()
        else:
            self._manual_refresh()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._restore_from_tray()

    def _setup_display_recovery(self):
        """Connect Qt screen/DPI change signals to recover from Windows monitor sleep desync."""
        app = QApplication.instance()
        if not app:
            return
        app.screenAdded.connect(self._on_screen_added)
        app.primaryScreenChanged.connect(lambda _scr: self._schedule_display_recovery("primaryScreenChanged"))
        for scr in app.screens():
            self._watch_screen(scr)

    def _watch_screen(self, screen):
        if screen is None:
            return
        sid = id(screen)
        if sid in self._connected_screens:
            return
        self._connected_screens.add(sid)
        try:
            screen.logicalDotsPerInchChanged.connect(lambda _dpi: self._schedule_display_recovery("DPI changed"))
            screen.physicalDotsPerInchChanged.connect(lambda _dpi: self._schedule_display_recovery("physical DPI changed"))
            screen.geometryChanged.connect(lambda _geo: self._schedule_display_recovery("screen geometry changed"))
            screen.availableGeometryChanged.connect(lambda _geo: self._schedule_display_recovery("available geometry changed"))
            screen.destroyed.connect(lambda _obj=None, k=sid: self._connected_screens.discard(k))
        except Exception:
            pass

    def _on_screen_added(self, screen):
        self._watch_screen(screen)
        self._schedule_display_recovery("screenAdded")

    def _check_display_dpi_sync(self):
        """Detect silent Qt/Win32 backing-store or DPI desync after monitor sleep."""
        if (
            sys.platform != "win32"
            or self._recovering_display
            or not self.isVisible()
            or self.isMinimized()
            or self._display_recovery_timer.isActive()
        ):
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            rect = ctypes.wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
                return
            client_w = rect.right - rect.left
            client_h = rect.bottom - rect.top
            if client_w <= 0 or client_h <= 0:
                return

            qt_dpr = float(self.devicePixelRatioF() or 1.0)
            exp_w = round(self.width() * qt_dpr)
            exp_h = round(self.height() * qt_dpr)

            dpi_mismatch = False
            win_dpr = qt_dpr
            get_dpi = getattr(user32, "GetDpiForWindow", None)
            if get_dpi is not None:
                win_dpi = get_dpi(hwnd)
                if win_dpi > 0:
                    win_dpr = win_dpi / 96.0
                    dpi_mismatch = abs(win_dpr - qt_dpr) > 0.02

            size_mismatch = abs(client_w - exp_w) > 4 or abs(client_h - exp_h) > 4
            if dpi_mismatch or size_mismatch:
                self._schedule_display_recovery(
                    f"sync mismatch client={client_w}x{client_h} vs qt={exp_w}x{exp_h}, win_dpr={win_dpr:.2f} vs qt_dpr={qt_dpr:.2f}"
                )
        except Exception:
            pass

    def _schedule_display_recovery(self, reason: str = "display change"):
        """Debounce backing-store/DPI recovery after monitor wake or display topology changes."""
        if not self.isVisible() or self.isMinimized():
            return
        self._pending_display_reason = reason
        self._display_recovery_logged = False
        self._display_recovery_timer.start()
        self._display_recovery_followup.start()

    def _perform_display_recovery(self):
        """Force Qt QBackingStore & Win32 frame to re-sync DPI and size after monitor wake."""
        if self._recovering_display or not self.isVisible() or self.isMinimized():
            return

        self._recovering_display = True
        scheduled_nudge = False
        try:
            self._ensure_healthy_window_geometry()
            if not self._display_recovery_logged and hasattr(self, "log_viewer"):
                self._display_recovery_logged = True
                reason = self._pending_display_reason or "display change"
                dpr = self.devicePixelRatioF()
                self._append_log(
                    "Display",
                    f"Display/DPI recovery triggered ({reason}) — refreshed window ({self.width()}x{self.height()} @ {dpr:.2f}x)",
                )

            if sys.platform == "win32":
                try:
                    hwnd = int(self.winId())
                    user32 = ctypes.windll.user32
                    SWP_NOMOVE = 0x0002
                    SWP_NOSIZE = 0x0001
                    SWP_NOZORDER = 0x0004
                    SWP_NOACTIVATE = 0x0010
                    SWP_FRAMECHANGED = 0x0020
                    user32.SetWindowPos(
                        hwnd, 0, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                    )
                    RDW_INVALIDATE = 0x0001
                    RDW_ERASE = 0x0004
                    RDW_ALLCHILDREN = 0x0080
                    RDW_UPDATENOW = 0x0100
                    RDW_FRAME = 0x0400
                    user32.RedrawWindow(
                        hwnd, None, None,
                        RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN | RDW_UPDATENOW,
                    )
                except Exception:
                    pass

            if not self.isMaximized():
                orig_w, orig_h = self.width(), self.height()
                if orig_w >= 1180 and orig_h >= 720:
                    # 1px resize nudge forces Qt 6 to recreate its QBackingStore at the restored DPI
                    self.resize(orig_w + 1, orig_h)
                    QTimer.singleShot(30, lambda w=orig_w, h=orig_h: self._finish_display_nudge(w, h))
                    scheduled_nudge = True
                    return

            if self.centralWidget():
                self.centralWidget().updateGeometry()
            if self.layout():
                self.layout().invalidate()
                self.layout().activate()
            self.update()
            self.repaint()
        finally:
            if not scheduled_nudge:
                self._recovering_display = False

    def _finish_display_nudge(self, orig_w: int, orig_h: int):
        try:
            if self.isVisible() and not self.isMaximized() and not self.isMinimized():
                self.resize(orig_w, orig_h)
            if self.centralWidget():
                self.centralWidget().updateGeometry()
            if self.layout():
                self.layout().invalidate()
                self.layout().activate()
            self.update()
            self.repaint()
        finally:
            self._recovering_display = False

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and bytes(eventType) == b"windows_generic_MSG":
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                # WM_DISPLAYCHANGE (0x007E), WM_DPICHANGED (0x02E0), WM_WTSSESSION_CHANGE (0x02B1)
                if msg.message == 0x007E:
                    self._schedule_display_recovery("WM_DISPLAYCHANGE")
                elif msg.message == 0x02E0:
                    self._schedule_display_recovery("WM_DPICHANGED")
                elif msg.message == 0x02B1:
                    self._schedule_display_recovery("WM_WTSSESSION_CHANGE")
                # WM_SETTINGCHANGE (0x001A) / WM_DEVICECHANGE (0x0219) on monitor reconnect
                elif msg.message == 0x001A:
                    self._schedule_display_recovery("WM_SETTINGCHANGE")
                elif msg.message == 0x0219:
                    self._schedule_display_recovery("WM_DEVICECHANGE")
                # WM_POWERBROADCAST (0x0218): resume or monitor power state change
                elif msg.message == 0x0218 and msg.wParam in (0x0007, 0x0012, 0x8013):
                    self._schedule_display_recovery("WM_POWERBROADCAST")
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def _ensure_healthy_window_geometry(self):
        """Guard against Windows DPMS sleep/display-disconnect resizing the window to squashed dimensions."""
        if self.isMaximized():
            return

        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        max_avail_w = (avail.width() - 40) if avail else 1920
        max_avail_h = (avail.height() - 60) if avail else 1080

        saved_w = self.config.get("main_window_width", 1380)
        saved_h = self.config.get("main_window_height", 900)

        # Target healthy dimensions
        target_w = max(1180, min(saved_w, max_avail_w))
        target_h = max(720, min(saved_h, max_avail_h))

        if self.width() < 1180 or self.height() < 720:
            self.resize(target_w, target_h)
            self._last_normal_width = target_w
            self._last_normal_height = target_h

    def showEvent(self, event):
        super().showEvent(event)
        if not self._window_handle_connected and self.windowHandle() is not None:
            self._window_handle_connected = True
            try:
                self.windowHandle().screenChanged.connect(lambda _scr: self._schedule_display_recovery("window screenChanged"))
            except Exception:
                pass
        self._ensure_healthy_window_geometry()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            if not self.isMinimized() and self.isVisible():
                self._ensure_healthy_window_geometry()

    def _restore_from_tray(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self._ensure_healthy_window_geometry()
        self.activateWindow()
        self.raise_()

    def _on_refresh_rate_changed(self, interval_ms: int):
        if hasattr(self, "scanner"):
            self.scanner.interval_ms = interval_ms
            self._append_log("System", f"Device scan interval updated to {interval_ms} ms")

    def moveEvent(self, event):
        super().moveEvent(event)
        if getattr(self, "_recovering_display", False):
            return
        if not self.isMaximized() and not self.isMinimized() and self.isVisible():
            self._last_normal_x = self.x()
            self._last_normal_y = self.y()
            if hasattr(self, "_geom_save_timer"):
                self._geom_save_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_recovering_display", False):
            return
        # Only record user-chosen dimensions that are healthy, ignoring temporary sleep/DPMS collapsing
        if not self.isMaximized() and not self.isMinimized() and self.isVisible():
            if self.width() >= 1180 and self.height() >= 720:
                self._last_normal_width = self.width()
                self._last_normal_height = self.height()
                if hasattr(self, "_geom_save_timer"):
                    self._geom_save_timer.start()

    def _save_window_geometry(self):
        try:
            is_max = self.isMaximized()
            self.config.set("main_window_maximized", is_max)
            w = getattr(self, "_last_normal_width", None) or self.width()
            h = getattr(self, "_last_normal_height", None) or self.height()
            x = getattr(self, "_last_normal_x", None)
            y = getattr(self, "_last_normal_y", None)
            if not is_max:
                w = self.width()
                h = self.height()
                x = self.x()
                y = self.y()
            if w >= 1180 and h >= 720:
                self.config.set("main_window_width", w)
                self.config.set("main_window_height", h)
            if isinstance(x, int) and isinstance(y, int):
                self.config.set("main_window_x", x)
                self.config.set("main_window_y", y)
        except Exception:
            pass

    def _notify(
        self,
        title: str,
        message: str,
        icon=QSystemTrayIcon.Information,
        duration_ms: int = 3500,
        category: str = "general",
    ):
        """Show a tray notification only when its configured category is enabled."""
        if not hasattr(self, "tray_icon") or not self.tray_icon.isVisible():
            return
        if category == "tray":
            if not self.config.get("tray_notifications_enabled", False):
                return
        elif not self.config.get("notifications_enabled", True):
            return
        self.tray_icon.showMessage(title, message, icon, duration_ms)

    def _launch_desktop_mode(self, serial: str):
        """Launch a 1920x1080/240 landscape DeX/Desktop virtual display without --vd-desktop-mode."""
        if not self._check_runtime_installed() or not serial:
            return
        alias = self.config.get_device_alias(serial) or serial
        settings = dict(self.config.get_device_settings(serial))
        settings["new_display"] = True
        settings["new_display_res"] = "1920x1080/240"
        settings["no_vd_system_decorations"] = False
        settings["allow_dex_decorations"] = True
        settings["window_width"] = "1280"
        settings["window_height"] = "720"
        settings["otg_mode"] = False
        settings["no_video"] = False
        settings.pop("start_app", None)
        session_id = f"{serial}::desktop"
        self._append_log("System", f"Launching Desktop / DeX mode for {alias} (1920x1080/240)...")
        self.process_manager.start_session(serial, settings, device_name=f"{alias} [DeX]", session_id=session_id)

    def _open_secure_view(self, serial: str, display_id: int = 0):
        """Open (or focus) an interactive low-FPS Secure View window for FLAG_SECURE displays."""
        if not serial:
            return
        key = f"{serial}::{display_id}"
        existing = self.secure_view_windows.get(key)
        if existing is not None:
            try:
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                self.secure_view_windows.pop(key, None)

        alias = self.config.get_device_alias(serial) or serial
        win = SecureViewWindow(
            adb=self.adb,
            serial=serial,
            display_name=alias,
            display_id=int(display_id),
            parent=None,
        )
        win.log_message.connect(lambda msg: self._append_log("SecureView", msg))
        win.destroyed.connect(lambda _obj=None, k=key: self.secure_view_windows.pop(k, None))
        self.secure_view_windows[key] = win
        win.show()
        self._append_log("SecureView", f"Opened Secure View for {alias} (display #{display_id})")

    def _poll_biometric_prompts(self):
        """Check active mirroring/Secure View devices off-thread for fingerprint prompts."""
        if self._biometric_poll_busy:
            return
        targets = set()
        for k, sess in list(self.process_manager.sessions.items()):
            dev = getattr(sess, "device_serial", "") or k.split("::")[0]
            if dev:
                targets.add(dev)
        for k in list(self.secure_view_windows.keys()):
            dev = k.split("::")[0]
            if dev:
                targets.add(dev)
        if not targets:
            return

        self._biometric_poll_busy = True

        def _worker():
            try:
                for serial in targets:
                    try:
                        st = self.adb.get_biometric_prompt_state(serial)
                        is_active = bool(st.get("active"))
                        is_fp = bool(st.get("fingerprint"))
                        pkg = str(st.get("package", "") or "")
                        self.biometric_state_changed.emit(serial, is_active, is_fp, pkg)

                        # Also check FLAG_SECURE focused window while mirroring
                        if self.process_manager.is_running(serial):
                            is_sec, sec_pkg = self.adb.is_secure_window_active(serial)
                            prev_sec = self._secure_window_state.get(serial, False)
                            self._secure_window_state[serial] = is_sec
                            if is_sec and not prev_sec:
                                self.secure_window_detected.emit(serial, sec_pkg)
                    except Exception:
                        pass
            finally:
                self._biometric_poll_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_biometric_state_changed(self, serial: str, is_active: bool, is_fp: bool, pkg: str):
        prev = self._biometric_active_state.get(serial, False)
        if is_active == prev:
            return
        self._biometric_active_state[serial] = is_active
        alias = self.config.get_device_alias(serial) or serial

        # Update any open Secure View windows for this device
        for k, win in list(self.secure_view_windows.items()):
            if k.split("::")[0] == serial:
                try:
                    win.set_biometric_prompt(is_active, is_fp, pkg)
                except RuntimeError:
                    pass

        if is_active:
            kind = "Fingerprint" if is_fp else "Biometric"
            src = f" ({pkg})" if pkg else ""
            self._append_log("Biometric", f"👆 {kind} requested on {alias}{src}")
            self._notify(
                f"{kind} Required",
                f"Scan your {'fingerprint' if is_fp else 'biometrics'} on {alias}{src}",
                QSystemTrayIcon.Information,
                4000,
                category="general",
            )
            # If the user mirrors with Screen Off, wake the physical screen so they can see the sensor
            dev_settings = self.config.get_device_settings(serial)
            if dev_settings.get("turn_screen_off", False) and self.process_manager.is_running(serial):
                self._biometric_woke_screen[serial] = True
                threading.Thread(
                    target=lambda s=serial: self.process_manager.send_scrcpy_shortcut(s, "screen_on"),
                    daemon=True,
                ).start()
                self._append_log("Biometric", f"Turned physical screen ON for {alias} to authenticate")
        else:
            self._append_log("Biometric", f"Biometric prompt cleared on {alias}")
            if self._biometric_woke_screen.pop(serial, False) and self.process_manager.is_running(serial):
                QTimer.singleShot(
                    500,
                    lambda s=serial, a=alias: self._restore_screen_off_after_biometric(s, a),
                )

    def _restore_screen_off_after_biometric(self, serial: str, alias: str):
        if not self.process_manager.is_running(serial):
            return
        if self._biometric_active_state.get(serial, False):
            return  # Another biometric prompt appeared during the delay
        threading.Thread(
            target=lambda s=serial: self.process_manager.send_scrcpy_shortcut(s, "screen_off"),
            daemon=True,
        ).start()
        self._append_log("Biometric", f"Turned physical screen back OFF for {alias}")

    def _on_secure_window_detected(self, serial: str, pkg: str):
        alias = self.config.get_device_alias(serial) or serial
        src = f" ({pkg})" if pkg else ""
        self._append_log("SecureView", f"🛡️ FLAG_SECURE window detected on {alias}{src}")
        key = f"{serial}::0"
        if key in self.secure_view_windows:
            return
        if self.config.get("auto_open_secure_view", False):
            self._open_secure_view(serial, 0)
        else:
            self._notify(
                "Protected App Detected",
                f"{alias}{src} blocks Scrcpy. Click '🛡️ Secure View' to view it at 60 FPS.",
                QSystemTrayIcon.Information,
                4000,
                category="general",
            )

    def _poll_device_health(self):
        if self._health_poll_busy:
            return
        online = [s for s, d in list(self.devices.items()) if getattr(d, "state", "") == "device"]
        if not online:
            return
        self._health_poll_busy = True

        def _worker():
            try:
                for serial in online:
                    try:
                        stats = self.adb.get_device_health(serial)
                        self.device_health_ready.emit(serial, stats)
                    except Exception:
                        pass
            finally:
                self._health_poll_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_device_health_ready(self, serial: str, stats: dict):
        card = self.card_widgets.get(serial)
        if card is not None and hasattr(card, "set_health_stats"):
            try:
                card.set_health_stats(
                    temp_c=stats.get("temp_c"),
                    ram_pct=stats.get("ram_pct"),
                    wifi_mbps=stats.get("wifi_mbps"),
                )
            except RuntimeError:
                pass

    def _poll_phone_notifications(self):
        if not self.config.get("notification_mirror_enabled", False) or self._notif_poll_busy:
            return
        online = [s for s, d in list(self.devices.items()) if getattr(d, "state", "") == "device"]
        if not online:
            return
        self._notif_poll_busy = True

        def _worker():
            try:
                for serial in online:
                    try:
                        notifs = self.adb.get_active_notifications(serial)
                        current_keys = {n["key"] for n in notifs}
                        if serial not in self._seen_notifications:
                            # Seed initial keys without spamming existing notifications
                            self._seen_notifications[serial] = current_keys
                            continue
                        prev = self._seen_notifications[serial]
                        for n in notifs:
                            if n["key"] not in prev:
                                pkg_short = n["pkg"].split(".")[-1].capitalize()
                                title = f"{pkg_short}: {n['title']}" if n["title"] else pkg_short
                                body = n["text"] or n["title"]
                                self.mirrored_notification_ready.emit(serial, title, body)
                        self._seen_notifications[serial] = current_keys
                    except Exception:
                        pass
            finally:
                self._notif_poll_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_mirrored_notification(self, serial: str, title: str, body: str):
        alias = self.config.get_device_alias(serial) or serial
        self._append_log("Notif", f"[{alias}] {title} — {body}")
        self._notify(title, body, QSystemTrayIcon.Information, 4500, category="general")

    def _force_quit(self):
        self._append_log("System", "Quitting Scrcpy Studio...")
        self._save_window_geometry()
        if hasattr(self, "_bg_reconnect_timer"):
            self._bg_reconnect_timer.stop()
        if hasattr(self, "_dpi_sync_timer"):
            self._dpi_sync_timer.stop()
        if hasattr(self, "_biometric_timer"):
            self._biometric_timer.stop()
        if hasattr(self, "_health_timer"):
            self._health_timer.stop()
        if hasattr(self, "_notif_timer"):
            self._notif_timer.stop()
        for win in list(getattr(self, "secure_view_windows", {}).values()):
            try:
                win.close()
            except Exception:
                pass
        self.secure_view_windows.clear()
        if hasattr(self, "hotkey_manager"):
            self.hotkey_manager.cleanup()
        self.tray_icon.hide()
        self.scanner.stop()
        self.command_injector.stop()
        self.process_manager.stop_all()
        self._save_settings()
        QApplication.quit()

    def closeEvent(self, event):
        self._save_window_geometry()
        close_to_tray = self.config.get("close_to_tray", True)
        if close_to_tray and self.tray_icon.isVisible():
            event.ignore()
            self.hide()
            if not getattr(self, "_tray_notified", False):
                self._tray_notified = True
                self._notify(
                    "Scrcpy Studio",
                    "Running in background. Click tray icon to restore or launch favorite apps.",
                    QSystemTrayIcon.Information,
                    3000,
                    category="tray",
                )
        else:
            self._force_quit()
            super().closeEvent(event)
