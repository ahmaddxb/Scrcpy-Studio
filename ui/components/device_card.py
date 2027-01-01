from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbDevice


class DeviceCard(QFrame):
    """Card widget representing a connected or pinned Android device."""

    selected = Signal(str)  # serial
    launch_requested = Signal(str)  # serial
    otg_requested = Signal(str)  # serial
    stop_requested = Signal(str)  # serial
    disconnect_requested = Signal(str)  # serial
    tcpip_requested = Signal(str)  # serial (enable TCP/IP 5555 & auto-connect)
    remove_requested = Signal(str)  # serial (unpins and removes from list)
    connect_requested = Signal(str)  # serial (for offline pinned devices)
    pin_toggled = Signal(str, bool)  # serial, is_pinned
    profile_requested = Signal(str)  # serial
    move_up_requested = Signal(str)  # serial
    move_down_requested = Signal(str)  # serial
    screen_timeout_requested = Signal(str, int)  # serial, timeout_ms

    def __init__(
        self,
        device: AdbDevice,
        alias: str = "",
        is_active: bool = False,
        is_running: bool = False,
        is_pinned: bool = False,
        is_offline: bool = False,
        parent=None
    ):
        super().__init__(parent)
        self.device = device
        self.alias = alias or device.display_name
        self.is_active = is_active
        self.is_running = is_running
        self.is_pinned = is_pinned
        self.is_offline = is_offline
        self._can_move_up = False
        self._can_move_down = False

        self.setObjectName("deviceCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(95)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._setup_ui()
        self.update_state(self.is_active, self.is_running, self.is_pinned, self.is_offline)

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 10, 12, 10)
        main_layout.setSpacing(6)

        # 1. Top Row: Status Dot, Device Name, Badges, Gear Profile, Pin Button, Close Button
        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        self.status_dot = QLabel()
        self.status_dot.setFixedSize(10, 10)
        top_row.addWidget(self.status_dot)

        self.name_label = QLabel(self.alias)
        self.name_label.setStyleSheet("font-weight: bold; font-size: 13px; color: #FFFFFF;")
        top_row.addWidget(self.name_label, 1)

        # Move Up / Down Reorder buttons
        self.btn_move_up = QPushButton("▲")
        self.btn_move_up.setFixedSize(22, 22)
        self.btn_move_up.setToolTip("Move device up in list")
        self.btn_move_up.setStyleSheet(
            "QPushButton { background: transparent; color: #64748B; border: 1px solid #282C37; border-radius: 4px; font-size: 8px; font-weight: bold; padding: 0px; }"
            "QPushButton:hover { color: #38BDF8; border-color: #38BDF8; background: #38BDF811; }"
            "QPushButton:disabled { color: #232734; border-color: #1A1D26; background: transparent; }"
        )
        self.btn_move_up.clicked.connect(lambda: self.move_up_requested.emit(self.device.serial))
        top_row.addWidget(self.btn_move_up)

        self.btn_move_down = QPushButton("▼")
        self.btn_move_down.setFixedSize(22, 22)
        self.btn_move_down.setToolTip("Move device down in list")
        self.btn_move_down.setStyleSheet(
            "QPushButton { background: transparent; color: #64748B; border: 1px solid #282C37; border-radius: 4px; font-size: 8px; font-weight: bold; padding: 0px; }"
            "QPushButton:hover { color: #38BDF8; border-color: #38BDF8; background: #38BDF811; }"
            "QPushButton:disabled { color: #232734; border-color: #1A1D26; background: transparent; }"
        )
        self.btn_move_down.clicked.connect(lambda: self.move_down_requested.emit(self.device.serial))
        top_row.addWidget(self.btn_move_down)

        # Device Profile / Settings Override button
        self.btn_profile = QPushButton("⚙️")
        self.btn_profile.setFixedSize(22, 22)
        self.btn_profile.setToolTip("Configure per-device profile & custom overrides")
        self.btn_profile.setStyleSheet(
            "QPushButton { background: transparent; color: #94A3B8; border: 1px solid #282C37; border-radius: 4px; font-size: 10px; padding: 0px; }"
            "QPushButton:hover { color: #38BDF8; border-color: #38BDF8; background: #38BDF811; }"
        )
        self.btn_profile.clicked.connect(lambda: self.profile_requested.emit(self.device.serial))
        top_row.addWidget(self.btn_profile)

        # Pin button
        self.btn_pin = QPushButton("📍")
        self.btn_pin.setFixedSize(22, 22)
        self.btn_pin.setToolTip("Pin device to remember across restarts")
        self.btn_pin.clicked.connect(self._toggle_pin)
        top_row.addWidget(self.btn_pin)

        # Connection badge (USB vs WiFi vs LAN/Ethernet)
        is_wireless = self.device.is_wireless or (":" in self.device.serial) or ("._tcp" in self.device.serial)
        conn_type = getattr(self.device, "connection_type", "")
        if not conn_type:
            conn_type = "wifi" if is_wireless else "usb"

        if not is_wireless and conn_type == "usb":
            conn_text = "🔌 USB"
            conn_color = "#6366F1"
        elif conn_type == "ethernet":
            conn_text = "🌐 LAN"
            conn_color = "#10B981"
        else:
            conn_text = "📶 WiFi"
            conn_color = "#0284C7"

        self.conn_badge = QLabel(conn_text)
        self.conn_badge.setStyleSheet(
            f"background-color: {conn_color}33; color: {conn_color}; "
            f"border: 1px solid {conn_color}66; border-radius: 4px; padding: 2px 6px; font-size: 10px; font-weight: 600;"
        )
        top_row.addWidget(self.conn_badge)

        # Remove / Close icon button
        self.btn_close = QPushButton("✕")
        self.btn_close.setToolTip("Remove / Unpin device from sidebar")
        self.btn_close.setFixedSize(20, 20)
        self.btn_close.setStyleSheet(
            "QPushButton { background: transparent; color: #64748B; border: none; font-weight: bold; font-size: 11px; padding: 0px; }"
            "QPushButton:hover { color: #EF4444; background: #EF444422; border-radius: 4px; }"
        )
        self.btn_close.clicked.connect(lambda: self.remove_requested.emit(self.device.serial))
        self.btn_close.setVisible(True)
        top_row.addWidget(self.btn_close)

        main_layout.addLayout(top_row)

        # 2. Middle Row: Serial Number, Screen Timeout & Battery Indicator
        mid_row = QHBoxLayout()
        mid_row.setSpacing(8)

        self.serial_label = QLabel(self.device.serial)
        self.serial_label.setStyleSheet("color: #64748B; font-size: 11px; font-family: monospace;")
        mid_row.addWidget(self.serial_label, 1)

        self.timeout_label = QPushButton()
        self.timeout_label.setCursor(Qt.PointingHandCursor)
        self.timeout_label.setFlat(True)
        self.timeout_label.clicked.connect(self._show_timeout_menu)
        mid_row.addWidget(self.timeout_label)

        self.bat_label = QLabel()
        mid_row.addWidget(self.bat_label)

        main_layout.addLayout(mid_row)

        # 2b. Compact Device Health Strip (battery temp, RAM %, Wi-Fi link speed)
        self.health_label = QLabel("")
        self.health_label.setStyleSheet("color: #64748B; font-size: 10px;")
        self.health_label.setVisible(False)
        main_layout.addWidget(self.health_label)

        # 3. Bottom Row: Control Buttons
        self.btn_row = QHBoxLayout()
        self.btn_row.setSpacing(6)

        # Offline Reconnect button
        self.btn_reconnect = QPushButton("⚡ Reconnect")
        self.btn_reconnect.setObjectName("primaryBtn")
        self.btn_reconnect.setFixedHeight(28)
        self.btn_reconnect.clicked.connect(lambda: self.connect_requested.emit(self.device.serial))
        self.btn_row.addWidget(self.btn_reconnect)

        # Launch Mirror button
        self.btn_launch = QPushButton("🚀 Mirror")
        self.btn_launch.setObjectName("primaryBtn")
        self.btn_launch.setFixedHeight(28)
        self.btn_launch.clicked.connect(lambda: self.launch_requested.emit(self.device.serial))
        self.btn_row.addWidget(self.btn_launch)

        # OTG Mode button
        self.btn_otg = QPushButton("🎮 OTG")
        self.btn_otg.setToolTip("Control with PC keyboard/mouse (no video)")
        self.btn_otg.setFixedHeight(28)
        self.btn_otg.clicked.connect(lambda: self.otg_requested.emit(self.device.serial))
        self.btn_row.addWidget(self.btn_otg)

        # Disconnect button on card
        self.btn_card_disc = QPushButton("🔌 Disconnect")
        self.btn_card_disc.setFixedHeight(28)
        self.btn_card_disc.setStyleSheet("font-size: 11px; padding: 4px 8px; color: #94A3B8;")
        self.btn_card_disc.clicked.connect(lambda: self.disconnect_requested.emit(self.device.serial))
        self.btn_card_disc.setVisible(is_wireless and not self.is_offline)
        self.btn_row.addWidget(self.btn_card_disc)

        # Enable TCP/IP 5555 & Auto-Connect button (USB devices only)
        self.btn_tcpip = QPushButton("📡 TCP 5555")
        self.btn_tcpip.setFixedHeight(28)
        self.btn_tcpip.setToolTip("Enable wireless ADB on port 5555 and auto-connect over Wi-Fi")
        self.btn_tcpip.setStyleSheet(
            "QPushButton { font-size: 11px; padding: 4px 8px; color: #38BDF8; border: 1px solid #38BDF866; background: #38BDF818; border-radius: 4px; }"
            "QPushButton:hover { background: #38BDF830; border-color: #38BDF8; }"
            "QPushButton:disabled { color: #64748B; border-color: #282C37; background: transparent; }"
        )
        self.btn_tcpip.clicked.connect(lambda: self.tcpip_requested.emit(self.device.serial))
        self.btn_tcpip.setVisible((not is_wireless) and (not self.is_offline) and (self.device.state == "device"))
        self.btn_row.addWidget(self.btn_tcpip)

        # Stop Session button
        self.btn_stop = QPushButton("⏹ Stop Mirroring")
        self.btn_stop.setObjectName("stopBtn")
        self.btn_stop.setFixedHeight(28)
        self.btn_stop.clicked.connect(lambda: self.stop_requested.emit(self.device.serial))
        self.btn_row.addWidget(self.btn_stop)

        # Unauthorized / Offline warning label
        self.unauth_label = QLabel()
        self.unauth_label.setStyleSheet("color: #F59E0B; font-size: 11px; font-style: italic;")
        self.btn_row.addWidget(self.unauth_label)

        main_layout.addLayout(self.btn_row)

    def set_health_stats(self, temp_c=None, ram_pct=None, wifi_mbps=None):
        """Update compact device telemetry line (hidden if offline or empty)."""
        if self.is_offline or self.device.state != "device":
            self.health_label.setVisible(False)
            return
        parts = []
        if temp_c is not None:
            parts.append(f"🌡 {temp_c:.1f}°C")
        if ram_pct is not None:
            parts.append(f"RAM {ram_pct}%")
        if wifi_mbps is not None:
            parts.append(f"📶 {wifi_mbps} Mbps")
        if parts:
            self.health_label.setText("  ·  ".join(parts))
            self.health_label.setVisible(True)
        else:
            self.health_label.setVisible(False)

    def _show_timeout_menu(self):
        """Show a dropdown menu of selectable Android screen timeouts."""
        if self.is_offline or self.device.state != "device":
            return

        presets = [
            ("15 seconds", 15000),
            ("30 seconds", 30000),
            ("1 minute", 60000),
            ("2 minutes", 120000),
            ("5 minutes", 300000),
            ("10 minutes", 600000),
            ("30 minutes", 1800000),
            None,
            ("24 hours (Keep Awake)", 86400000),
        ]

        current_ms = getattr(self.device, "screen_off_timeout", None)
        menu = QMenu(self)
        for item in presets:
            if item is None:
                menu.addSeparator()
                continue
            label, ms = item
            act = menu.addAction(label)
            act.setCheckable(True)
            if current_ms == ms:
                act.setChecked(True)
            act.triggered.connect(lambda checked=False, val=ms: self._on_timeout_selected(val))

        menu.exec(self.timeout_label.mapToGlobal(self.timeout_label.rect().bottomLeft()))

    def _on_timeout_selected(self, timeout_ms: int):
        """Emit timeout selection and optimistically refresh the badge."""
        self.device.screen_off_timeout = timeout_ms
        self.update_state(self.is_active, self.is_running, self.is_pinned, self.is_offline)
        self.screen_timeout_requested.emit(self.device.serial, timeout_ms)

    def _toggle_pin(self):
        self.is_pinned = not self.is_pinned
        self._update_pin_button_style()
        self.pin_toggled.emit(self.device.serial, self.is_pinned)

    def _update_pin_button_style(self):
        if self.is_pinned:
            self.btn_pin.setText("📌")
            self.btn_pin.setToolTip("Device is pinned across restarts (Click to unpin)")
            self.btn_pin.setStyleSheet(
                "QPushButton { background: #F59E0B22; color: #F59E0B; border: 1px solid #F59E0B66; border-radius: 4px; font-size: 11px; padding: 0px; }"
                "QPushButton:hover { background: #F59E0B44; }"
            )
        else:
            self.btn_pin.setText("📍")
            self.btn_pin.setToolTip("Pin device to remember across restarts")
            self.btn_pin.setStyleSheet(
                "QPushButton { background: transparent; color: #64748B; border: 1px solid #282C37; border-radius: 4px; font-size: 11px; padding: 0px; }"
                "QPushButton:hover { color: #F59E0B; border-color: #F59E0B; background: #F59E0B11; }"
            )

    def set_alias(self, alias: str):
        self.alias = alias or self.device.display_name
        self.name_label.setText(self.alias)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.selected.emit(self.device.serial)
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)

        act_up = menu.addAction("⬆️ Move Up in List")
        act_up.setEnabled(getattr(self, "_can_move_up", False))
        act_up.triggered.connect(lambda: self.move_up_requested.emit(self.device.serial))

        act_down = menu.addAction("⬇️ Move Down in List")
        act_down.setEnabled(getattr(self, "_can_move_down", False))
        act_down.triggered.connect(lambda: self.move_down_requested.emit(self.device.serial))

        menu.addSeparator()

        act_profile = menu.addAction("⚙️ Device Profile & Custom Settings...")
        act_profile.triggered.connect(lambda: self.profile_requested.emit(self.device.serial))

        menu.addSeparator()

        pin_label = "📌 Unpin Device" if self.is_pinned else "📍 Pin Device to Sidebar"
        act_pin = menu.addAction(pin_label)
        act_pin.triggered.connect(self._toggle_pin)

        is_wireless = self.device.is_wireless or (":" in self.device.serial)
        if is_wireless and not self.is_offline:
            act_disc = menu.addAction("🔌 Disconnect Wireless")
            act_disc.triggered.connect(lambda: self.disconnect_requested.emit(self.device.serial))
        elif self.is_offline:
            act_rec = menu.addAction("⚡ Reconnect Device")
            act_rec.triggered.connect(lambda: self.connect_requested.emit(self.device.serial))
        elif self.device.state == "device":
            act_tcp = menu.addAction("📡 Enable Wireless (TCP 5555)")
            act_tcp.triggered.connect(lambda: self.tcpip_requested.emit(self.device.serial))

        act_rem = menu.addAction("✕ Remove Device from Sidebar")
        act_rem.triggered.connect(lambda: self.remove_requested.emit(self.device.serial))

        menu.exec(event.globalPos())

    def set_active(self, active: bool):
        self.is_active = active
        self.update_state(self.is_active, self.is_running, self.is_pinned, self.is_offline)

    def set_reorder_enabled(self, can_move_up: bool, can_move_down: bool):
        """Enable or disable move up/down controls depending on list position."""
        self._can_move_up = can_move_up
        self._can_move_down = can_move_down
        if hasattr(self, "btn_move_up"):
            self.btn_move_up.setEnabled(can_move_up)
        if hasattr(self, "btn_move_down"):
            self.btn_move_down.setEnabled(can_move_down)

    def set_tcpip_busy(self, busy: bool):
        """Show busy state while enabling TCP/IP 5555 and auto-connecting wirelessly."""
        if hasattr(self, "btn_tcpip"):
            self.btn_tcpip.setEnabled(not busy)
            self.btn_tcpip.setText("⏳ Enabling..." if busy else "📡 TCP 5555")

    def set_running(self, running: bool):
        self.is_running = running
        self.update_state(self.is_active, self.is_running, self.is_pinned, self.is_offline)

    def update_device(self, device: AdbDevice, alias: str = "", is_active: bool = False, is_running: bool = False, is_pinned: bool = False, is_offline: bool = False):
        """Update existing card widget in place without destroying layout or recreating window handles."""
        self.device = device
        self.alias = alias or device.display_name
        self.name_label.setText(self.alias)
        self.serial_label.setText(self.device.serial)
        self.update_state(is_active, is_running, is_pinned, is_offline)

    def update_state(self, is_active: bool, is_running: bool, is_pinned: bool = False, is_offline: bool = False):
        self.is_active = is_active
        self.is_running = is_running
        self.is_pinned = is_pinned
        self.is_offline = is_offline

        self._update_pin_button_style()

        # 1. Update status dot color & connection badge
        if self.is_offline:
            dot_color = "#64748B"  # gray
        elif self.device.state == "device":
            dot_color = "#10B981"  # green
        elif self.device.state == "unauthorized":
            dot_color = "#F59E0B"  # yellow
        else:
            dot_color = "#EF4444"  # red
        self.status_dot.setStyleSheet(f"background-color: {dot_color}; border-radius: 5px;")

        is_wireless = self.device.is_wireless or (":" in self.device.serial) or ("._tcp" in self.device.serial)
        conn_type = getattr(self.device, "connection_type", "")
        if not conn_type:
            conn_type = "wifi" if is_wireless else "usb"

        if not is_wireless and conn_type == "usb":
            conn_text = "🔌 USB"
            conn_color = "#6366F1"
        elif conn_type == "ethernet":
            conn_text = "🌐 LAN"
            conn_color = "#10B981"
        else:
            conn_text = "📶 WiFi"
            conn_color = "#0284C7"

        self.conn_badge.setText(conn_text)
        self.conn_badge.setStyleSheet(
            f"background-color: {conn_color}33; color: {conn_color}; "
            f"border: 1px solid {conn_color}66; border-radius: 4px; padding: 2px 6px; font-size: 10px; font-weight: 600;"
        )

        # 2. Update screen timeout badge & battery info
        timeout_ms = getattr(self.device, "screen_off_timeout", None)
        if not self.is_offline and timeout_ms is not None:
            ms = timeout_ms
            if ms >= 86400000 or ms >= 2000000000:
                t_str = "⏱️ 24h (Awake)"
                t_color = "#38BDF8"  # Cyan/Blue
            elif ms >= 3600000:
                h = ms // 3600000
                t_str = f"⏱️ {h}h"
                t_color = "#94A3B8"
            elif ms >= 60000:
                m = ms // 60000
                t_str = f"⏱️ {m}m"
                t_color = "#94A3B8"
            else:
                s = ms // 1000
                t_str = f"⏱️ {s}s"
                t_color = "#F59E0B" if s <= 30 else "#94A3B8"
            self.timeout_label.setText(t_str)
            self.timeout_label.setToolTip(f"Screen sleep timeout: {ms // 1000}s ({ms} ms) — Click to change")
            self.timeout_label.setStyleSheet(
                f"QPushButton {{ background: transparent; border: 1px solid transparent; border-radius: 4px; "
                f"color: {t_color}; font-size: 11px; font-weight: 500; padding: 1px 4px; }}"
                "QPushButton:hover { background: #282C37; border-color: #3B82F666; }"
            )
            self.timeout_label.setVisible(True)
        else:
            self.timeout_label.setVisible(False)

        bat_level = getattr(self.device, "battery_level", None)
        if not self.is_offline and bat_level is not None:
            is_charging = getattr(self.device, "is_charging", False)
            bat_icon = "⚡" if is_charging else "🔋"
            bat_color = "#10B981" if bat_level > 20 else "#EF4444"
            self.bat_label.setText(f"{bat_icon} {bat_level}%")
            self.bat_label.setStyleSheet(f"color: {bat_color}; font-size: 11px; font-weight: 600;")
            self.bat_label.setVisible(True)
        else:
            self.bat_label.setVisible(False)

        # 3. Toggle button visibility based on device state
        show_disconnect = is_wireless and not self.is_offline
        show_tcpip = (not is_wireless) and (not self.is_offline) and (self.device.state == "device")
        self.btn_close.setVisible(True)
        self.btn_card_disc.setVisible(show_disconnect)
        if hasattr(self, "btn_tcpip"):
            self.btn_tcpip.setVisible(show_tcpip)

        if self.is_offline:
            self.btn_reconnect.setVisible(True)
            self.btn_launch.setVisible(False)
            self.btn_otg.setVisible(False)
            self.btn_stop.setVisible(False)
            self.unauth_label.setText("⚪ Disconnected (Click Reconnect)")
            self.unauth_label.setStyleSheet("color: #64748B; font-size: 11px;")
            self.unauth_label.setVisible(True)
        else:
            self.btn_reconnect.setVisible(False)
            is_device_ok = (self.device.state == "device")
            if is_device_ok:
                self.unauth_label.setVisible(False)
                if is_running:
                    self.btn_stop.setVisible(True)
                    self.btn_launch.setVisible(False)
                    self.btn_otg.setVisible(False)
                else:
                    self.btn_stop.setVisible(False)
                    self.btn_launch.setVisible(True)
                    self.btn_otg.setVisible(True)
            else:
                self.unauth_label.setText(f"Status: {self.device.state.upper()} (Check phone screen)")
                self.unauth_label.setStyleSheet("color: #F59E0B; font-size: 11px; font-style: italic;")
                self.unauth_label.setVisible(True)
                self.btn_stop.setVisible(False)
                self.btn_launch.setVisible(False)
                self.btn_otg.setVisible(False)

        # 4. Apply border styling
        if self.is_active:
            border = "2px solid #3B82F6"
            bg = "#1F2432"
        elif self.is_running:
            border = "1px solid #10B981"
            bg = "#1A222A"
        elif self.is_offline:
            border = "1px dashed #2E3342"
            bg = "#15171E"
        else:
            border = "1px solid #282C37"
            bg = "#191B22"

        self.setStyleSheet(f"""
            QFrame#deviceCard {{
                background-color: {bg};
                border: {border};
                border-radius: 8px;
            }}
            QFrame#deviceCard:hover {{
                border-color: #3B82F6;
                background-color: #202636;
            }}
        """)
