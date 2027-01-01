import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QThread, Signal

from core.config_manager import get_project_root


@dataclass
class AdbDevice:
    serial: str
    state: str  # 'device', 'unauthorized', 'offline', etc.
    model: str = "Unknown"
    product: str = "Unknown"
    device: str = "Unknown"
    transport_id: str = ""
    is_wireless: bool = False
    ip_port: str = ""
    connection_type: str = "usb"  # 'usb', 'wifi', 'ethernet'
    battery_level: Optional[int] = None
    battery_status: str = ""
    is_charging: bool = False
    screen_off_timeout: Optional[int] = None
    wifi_ip: str = ""
    hardware_serial: str = ""

    @property
    def display_name(self) -> str:
        if self.model and self.model != "Unknown":
            # Format model nicely (e.g. Pixel_8_Pro -> Pixel 8 Pro)
            clean_model = self.model.replace("_", " ")
            return clean_model
        return self.serial


class AdbManager:
    """Interface to execute ADB commands and query device information."""

    def __init__(self, adb_dir: Optional[Path] = None):
        if adb_dir is None:
            project_root = get_project_root()
            adb_dir = project_root / "scrcpy"
            if not adb_dir.exists():
                candidates = sorted(project_root.glob("scrcpy-win64-*"), reverse=True)
                adb_dir = candidates[0] if candidates else project_root / "scrcpy"
        self.adb_dir = Path(adb_dir)
        self.adb_bin = self.adb_dir / "adb.exe"
        if not self.adb_bin.exists():
            # Fallback to system adb
            self.adb_bin = "adb"
        else:
            self.adb_bin = str(self.adb_bin)
        self._sdk_cache: Dict[str, int] = {}

    @property
    def adb_path(self) -> str:
        return str(self.adb_bin)

    def get_android_sdk(self, serial: str) -> int:
        """Query and cache Android SDK API level (ro.build.version.sdk) for a device."""
        if not serial:
            return 0
        if serial in self._sdk_cache:
            return self._sdk_cache[serial]
        code, out, _ = self._run_cmd(["-s", serial, "shell", "getprop", "ro.build.version.sdk"], timeout=4)
        if code == 0 and out:
            try:
                sdk = int(out.strip())
                if sdk > 0:
                    self._sdk_cache[serial] = sdk
                    return sdk
            except ValueError:
                pass
        return 0

    def _run_cmd(self, args: List[str], timeout: int = 10) -> Tuple[int, str, str]:
        """Execute an ADB command quietly with startupinfo to hide Windows console popup."""
        cmd = [self.adb_bin] + args
        try:
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
                creationflags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                startupinfo=startupinfo,
                creationflags=creationflags,
                cwd=str(self.adb_dir) if Path(self.adb_bin).is_file() else None
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except subprocess.TimeoutExpired:
            return -1, "", "Command timed out"
        except Exception as e:
            return -1, "", str(e)

    def list_devices(self) -> List[AdbDevice]:
        """Parse `adb devices -l` to return a list of connected AdbDevice objects."""
        code, out, _ = self._run_cmd(["devices", "-l"])
        if code != 0 or not out:
            return []

        devices: List[AdbDevice] = []
        lines = out.splitlines()
        for line in lines[1:]:  # Skip 'List of devices attached'
            line = line.strip()
            if not line:
                continue

            parts = re.split(r"\s+", line)
            if len(parts) < 2:
                continue

            serial = parts[0]
            state = parts[1]

            # Detect network endpoint (IP:PORT format or mDNS TLS format)
            is_net = bool(re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+$", serial)) or ("._tcp" in serial) or ("_adb-tls" in serial) or ("_adb._tcp" in serial)
            ip_port = serial if is_net else ""

            # Parse key-value metadata (e.g. model:Pixel_8 transport_id:1)
            meta: Dict[str, str] = {}
            for token in parts[2:]:
                if ":" in token:
                    k, v = token.split(":", 1)
                    meta[k] = v

            model = meta.get("model", "Android Device")
            product = meta.get("product", "Unknown")
            device_name = meta.get("device", "Unknown")
            transport_id = meta.get("transport_id", "")

            dev = AdbDevice(
                serial=serial,
                state=state,
                model=model,
                product=product,
                device=device_name,
                transport_id=transport_id,
                is_wireless=is_net,
                ip_port=ip_port
            )

            # Query battery, hardware serial, and screen timeout if device is authorized
            if state == "device":
                dev.connection_type = self.get_network_interface_type(serial)
                dev.is_wireless = (dev.connection_type == "wifi")
                dev.hardware_serial = self.get_hardware_serial(serial)
                bat, charging = self.get_battery_info(serial)
                dev.battery_level = bat
                dev.is_charging = charging
                dev.screen_off_timeout = self.get_screen_off_timeout(serial)

            devices.append(dev)

        return devices

    def get_hardware_serial(self, serial: str) -> str:
        """Query permanent physical hardware serial number (ro.serialno / ro.boot.serialno)."""
        # Check if mDNS serial format has embedded hardware serial
        m = re.match(r"^adb-([a-zA-Z0-9_-]+?)-", serial)
        if m:
            return m.group(1)
        # If serial is already a direct hardware serial (not an IP:port or mDNS)
        is_net = bool(re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+$", serial)) or ("._tcp" in serial) or ("_adb-tls" in serial) or ("_adb._tcp" in serial)
        if not is_net:
            return serial
        code, out, _ = self._run_cmd(["-s", serial, "shell", "getprop", "ro.serialno"], timeout=2)
        if code == 0 and out.strip() and out.strip().lower() != "unknown":
            return out.strip()
        code2, out2, _ = self._run_cmd(["-s", serial, "shell", "getprop", "ro.boot.serialno"], timeout=2)
        if code2 == 0 and out2.strip() and out2.strip().lower() != "unknown":
            return out2.strip()
        return serial

    def get_network_interface_type(self, serial: str) -> str:
        """Detect whether connected via 'ethernet', 'wifi', or 'usb'."""
        is_net = bool(re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+$", serial)) or ("._tcp" in serial) or ("_adb-tls" in serial) or ("_adb._tcp" in serial)
        if not is_net:
            return "usb"
        code, out, _ = self._run_cmd(["-s", serial, "shell", "ip", "route"], timeout=2)
        if code == 0:
            if re.search(r"\b(?:wlan\d*|swlan\d*|wifi\d*)\b", out):
                return "wifi"
            elif re.search(r"\b(?:eth\d*|rndis\d*)\b", out):
                return "ethernet"
        return "wifi"

    def get_battery_info(self, serial: str) -> Tuple[Optional[int], bool]:
        """Fetch battery level percentage and charging status."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "battery"], timeout=4)
        if code != 0:
            return None, False

        level = None
        charging = False
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("level:"):
                try:
                    level = int(line.split(":")[1].strip())
                except ValueError:
                    pass
            elif line.startswith("status:"):
                # 2 = CHARGING, 5 = FULL
                val = line.split(":")[1].strip()
                charging = (val in ("2", "5"))

        return level, charging

    def connect_wireless(self, ip_port: str) -> Tuple[bool, str]:
        """Connect to wireless ADB endpoint (e.g. 192.168.1.50:5555)."""
        code, out, err = self._run_cmd(["connect", ip_port], timeout=10)
        msg = out if out else err
        success = "connected to" in msg.lower() and "failed" not in msg.lower()
        return success, msg

    def pair_wireless(self, ip_port: str, pairing_code: str) -> Tuple[bool, str]:
        """Pair Android 11+ device using `adb pair <ip:port> <code>`."""
        code, out, err = self._run_cmd(["pair", ip_port, pairing_code], timeout=15)
        msg = out if out else err
        success = "successfully paired" in msg.lower()
        return success, msg

    def enable_tcpip(self, serial: str, port: int = 5555) -> Tuple[bool, str]:
        """Switch USB device to TCP/IP mode on specified port."""
        code, out, err = self._run_cmd(["-s", serial, "tcpip", str(port)], timeout=8)
        msg = out if out else err
        success = (code == 0) and ("restarting in tcp" in msg.lower() or not msg)
        return success, msg

    def disconnect_wireless(self, ip_port: str = "") -> Tuple[bool, str]:
        """Disconnect wireless device (or all wireless devices if ip_port is empty)."""
        args = ["disconnect"]
        if ip_port:
            args.append(ip_port)
        code, out, err = self._run_cmd(args, timeout=5)
        msg = out if out else err
        return code == 0, msg

    def get_device_ip(self, serial: str) -> Optional[str]:
        """Try to discover device Wi-Fi or LAN IP address via shell."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"], timeout=4)
        if code == 0 and out:
            match = re.search(r"inet\s+(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})", out)
            if match and match.group(1) != "127.0.0.1":
                return match.group(1)

        # Fallback: inspect routing table for Wi-Fi or Ethernet source IP
        code, out, _ = self._run_cmd(["-s", serial, "shell", "ip", "route"], timeout=4)
        if code == 0 and out:
            for match in re.finditer(r"\bsrc\s+(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})", out):
                ip = match.group(1)
                if ip != "127.0.0.1":
                    return ip
        return None

    def send_keyevent(self, serial: str, keycode: int) -> bool:
        """Send Android keyevent code."""
        code, _, _ = self._run_cmd(["-s", serial, "shell", "input", "keyevent", str(keycode)], timeout=3)
        return code == 0

    def send_text(self, serial: str, text: str) -> bool:
        """Send alphanumeric text/PIN to active focused window via ADB."""
        if not text:
            return False
        escaped_text = (
            text.replace(" ", "%s")
            .replace("&", "\\&")
            .replace("<", "\\<")
            .replace(">", "\\>")
            .replace("(", "\\(")
            .replace(")", "\\)")
        )
        code, _, _ = self._run_cmd(["-s", serial, "shell", "input", "text", escaped_text], timeout=4)
        return code == 0

    def wake_up(self, serial: str) -> bool:
        """Wake up device screen (KEYCODE_WAKEUP = 224)."""
        return self.send_keyevent(serial, 224)

    def turn_off_screen(self, serial: str) -> bool:
        """Turn off device screen / sleep (KEYCODE_SLEEP = 223)."""
        return self.send_keyevent(serial, 223)

    def get_show_soft_keyboard(self, serial: str) -> bool:
        """Check if software on-screen keyboard is enabled when typing on PC."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "settings", "get", "secure", "show_ime_with_hard_keyboard"], timeout=3)
        return code == 0 and out.strip() == "1"

    def set_show_soft_keyboard(self, serial: str, show: bool) -> bool:
        """Toggle showing the software on-screen keyboard when physical/PC keyboard is active."""
        val = "1" if show else "0"
        code, _, _ = self._run_cmd(["-s", serial, "shell", "settings", "put", "secure", "show_ime_with_hard_keyboard", val], timeout=3)
        return code == 0

    def get_current_focused_package(self, serial: str) -> Optional[str]:
        """Get the package name of the active app specifically on the physical phone screen (Display 0)."""
        # 1. Query Display 0 topResumedActivity from dumpsys activity activities (exact for multi-display)
        code, out, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "activity", "activities"], timeout=4)
        if code == 0:
            sections = re.split(r"Display #(\d+)", out)
            if "0" in sections:
                d0_idx = sections.index("0")
                d0_content = sections[d0_idx + 1]
                m = re.search(r"topResumedActivity=ActivityRecord\{[^\}]*\s+([a-zA-Z0-9_\.]+)/", d0_content)
                if m:
                    return m.group(1)
                m2 = re.search(r"mResumedActivity:\s*ActivityRecord\{[^\}]*\s+([a-zA-Z0-9_\.]+)/", d0_content)
                if m2:
                    return m2.group(1)
                m3 = re.search(r"ActivityRecord\{[^\}]*\s+([a-zA-Z0-9_\.]+)/", d0_content)
                if m3:
                    return m3.group(1)

        # 2. Fallback to dumpsys window
        code2, out2, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "window"], timeout=3)
        if code2 == 0:
            m = re.search(r"mFocusedApp=ActivityRecord\{[^\}]*\s+([a-zA-Z0-9_\.]+)/", out2)
            if m:
                return m.group(1)
            m2 = re.search(r"mCurrentFocus=Window\{[^\}]*\s+([a-zA-Z0-9_\.]+)/", out2)
            if m2:
                return m2.group(1)
        return None

    def get_virtual_display_ids(self, serial: str) -> List[int]:
        """Query all active virtual display IDs from dumpsys display."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "display"], timeout=4)
        if code == 0:
            found = re.findall(r'DisplayInfo\{[^\}]*?displayId\s+(\d+)[^\}]*?(?:scrcpy|VIRTUAL)', out, re.DOTALL)
            if not found:
                found = re.findall(r'displayId\s+(\d+)[^\n]*?(?:VIRTUAL|scrcpy)', out)
            if not found:
                found = re.findall(r'\(id=(\d+)\)', out)
            ids = [int(x) for x in found if int(x) > 0 and int(x) not in (720, 1080, 1440, 1544, 2316, 2340, 3120)]
            return list(dict.fromkeys(ids))
        return []

    def get_app_main_activity(self, serial: str, package: str) -> Optional[str]:
        """Query the launchable main activity for a given package."""
        code, out, _ = self._run_cmd(
            ["-s", serial, "shell", "cmd", "package", "resolve-activity", "--brief", package],
            timeout=4
        )
        if code == 0:
            lines = [line.strip() for line in out.splitlines() if "/" in line and not line.startswith("priority=")]
            if lines:
                parts = lines[-1].split("/")
                if len(parts) == 2:
                    return parts[1]
        return None

    def move_app_to_display(self, serial: str, package: str, display_id: int) -> Tuple[bool, str]:
        """Move / launch an active app directly onto a specific display ID."""
        if not display_id or display_id <= 0:
            return False, "Invalid display ID"

        # 1. Try launching with resolved main activity component (most reliable on Android 14/15)
        act = self.get_app_main_activity(serial, package)
        if act:
            comp = f"{package}/{act}"
            code, out, err = self._run_cmd(
                ["-s", serial, "shell", "am", "start", "--display", str(display_id), "-n", comp],
                timeout=5
            )
            if code == 0 and "error" not in (out + err).lower():
                return True, f"Transferred '{package}' ({act}) to Display #{display_id}"

        # 2. Try intent start with MAIN action on target display
        code, out, err = self._run_cmd(
            ["-s", serial, "shell", "am", "start", "--display", str(display_id), "-a", "android.intent.action.MAIN", "-p", package],
            timeout=5
        )
        if code == 0 and "error" not in (out + err).lower():
            return True, f"Transferred '{package}' to Display #{display_id}"

        # 3. Fallback to monkey launch with display flag
        code2, out2, err2 = self._run_cmd(
            ["-s", serial, "shell", "monkey", "-p", package, "--display", str(display_id), "-c", "android.intent.category.LAUNCHER", "1"],
            timeout=5
        )
        if code2 == 0:
            return True, f"Transferred '{package}' to Display #{display_id}"

        return False, out or err or "Failed to transfer app to display"

    def get_lock_state(self, serial: str) -> Dict[str, bool]:
        """Inspect Android keyguard & trust state via ADB (`keyguard_showing`, `device_locked`)."""
        keyguard_showing = False
        device_locked = False

        # 1. Check whether lockscreen/keyguard is currently displayed
        code_pol, out_pol, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "window", "policy"], timeout=4)
        if code_pol == 0 and out_pol:
            m_legacy = re.search(r"(?:mShowingLockscreen|isStatusBarKeyguard)=(true|false)", out_pol, re.IGNORECASE)
            if m_legacy:
                keyguard_showing = m_legacy.group(1).lower() == "true"
            else:
                in_kg_block = False
                kg_indent = 0
                for line in out_pol.splitlines():
                    stripped = line.lstrip()
                    indent = len(line) - len(stripped)
                    if stripped.startswith("KeyguardServiceDelegate"):
                        in_kg_block = True
                        kg_indent = indent
                        continue
                    if in_kg_block:
                        if stripped and indent <= kg_indent:
                            break
                        m_show = re.match(r"^showing=(true|false)", stripped, re.IGNORECASE)
                        if m_show:
                            keyguard_showing = m_show.group(1).lower() == "true"
                            break

        # 2. Check whether the active user currently requires credential/PIN unlock
        code_tr, out_tr, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "trust"], timeout=4)
        if code_tr == 0 and out_tr:
            user_lines = [l for l in out_tr.splitlines() if "User " in l and ("(current)" in l or "(id=0" in l)]
            target_line = next((l for l in user_lines if "(current)" in l), user_lines[0] if user_lines else "")
            if target_line:
                m_locked = re.search(r"deviceLocked=([01])", target_line)
                if m_locked:
                    device_locked = m_locked.group(1) == "1"
                else:
                    m_trust = re.search(r"trustState=([A-Z_]+)", target_line)
                    if m_trust:
                        device_locked = m_trust.group(1) != "TRUSTED"

        return {"keyguard_showing": keyguard_showing, "device_locked": device_locked}

    def get_biometric_prompt_state(self, serial: str) -> Dict[str, object]:
        """Inspect `dumpsys biometric` to detect an active BiometricPrompt / fingerprint request."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "biometric"], timeout=4)
        if code != 0 or not out:
            return {"active": False, "fingerprint": False, "package": ""}

        # Map sensor ID -> modality (2 = fingerprint, 8 = face)
        fp_sensor_ids = set()
        for m in re.finditer(r"ID\((\d+)\).*?modality\s+(\d+)", out):
            if m.group(2) == "2":
                fp_sensor_ids.add(m.group(1))

        active = False
        fingerprint = False
        pkg = ""

        # Check CurrentSession line
        m_sess = re.search(r"CurrentSession:\s*(.+)", out)
        if m_sess:
            line = m_sess.group(1)
            if "cancelled: false" in line and "BiometricRequested: true" in line:
                active = True
                m_elig = re.search(r"Eligible:\{([^}]*)\}", line)
                if m_elig:
                    elig_ids = re.findall(r"\d+", m_elig.group(1))
                    fingerprint = any(eid in fp_sensor_ids for eid in elig_ids) or not fp_sensor_ids
                else:
                    fingerprint = bool(fp_sensor_ids)

        # Extract in-progress requesting package
        m_prog = re.search(r"\[\s*in progress client\s*\]\s*\r?\n\s*-\s*[A-Z]+,\s*([^,\s]+),\s*[^,]+,\s*-+", out)
        if m_prog:
            active = True
            pkg = m_prog.group(1).strip()

        return {"active": active, "fingerprint": fingerprint, "package": pkg}

    def is_secure_window_active(self, serial: str, display_id: int = 0) -> Tuple[bool, str]:
        """Check whether the currently focused app window has FLAG_SECURE (0x2000) set."""
        # Android prints window flags as a hex bitmask (`fl=81812100`), not the word "SECURE".
        code, out, _ = self._run_cmd(
            ["-s", serial, "shell", "dumpsys window displays | grep -m2 'mCurrentFocus=Window'; echo ---WIN---; dumpsys window windows"],
            timeout=4,
        )
        if code != 0 or not out:
            return False, ""

        head, _, win_out = out.partition("---WIN---")
        # Extract non-null focused window token (e.g. "com.emiratesnbd.android/...MainActivity")
        focus_tokens = re.findall(r"mCurrentFocus=Window\{[^\s]+\s+u\d+\s+([^\s}]+)\}", head)
        focus_token = focus_tokens[0] if focus_tokens else ""
        focus_pkg = focus_token.split("/", 1)[0] if "/" in focus_token else ""

        FLAG_SECURE = 0x2000
        blocks = re.split(r"(?=\s*Window #\d+ Window\{)", win_out)
        for blk in blocks:
            if not blk.strip().startswith("Window #"):
                continue
            if "isOnScreen=true" not in blk:
                continue
            # Match focused token if available, otherwise fall back to topmost visible app window
            if focus_token:
                if focus_token not in blk:
                    continue
            elif "ty=BASE_APPLICATION" not in blk:
                continue

            m_fl = re.search(r"\bfl=([0-9a-fA-F]+)", blk)
            if m_fl:
                try:
                    flags = int(m_fl.group(1), 16)
                    if flags & FLAG_SECURE:
                        m_pkg = re.search(r"package=([^\s]+)", blk)
                        return True, (m_pkg.group(1) if m_pkg else focus_pkg)
                except ValueError:
                    pass
            if focus_token:
                break

        return False, focus_pkg

    def get_active_notifications(self, serial: str) -> List[Dict[str, str]]:
        """Parse recent active user notifications via `dumpsys notification --noredact`."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "dumpsys", "notification", "--noredact"], timeout=5)
        if code != 0 or not out:
            return []

        ignore_pkgs = {
            "android",
            "com.android.systemui",
            "com.samsung.android.app.aodservice",
            "com.samsung.android.mdx",
            "com.google.android.gms",
        }
        results: List[Dict[str, str]] = []
        blocks = re.split(r"(?=\s*NotificationRecord\()", out)
        for blk in blocks[1:]:
            m_head = re.search(r"NotificationRecord\([^:]+:\s*pkg=([^\s]+).*?key=([^\s)]+)", blk, re.DOTALL)
            if not m_head:
                continue
            pkg = m_head.group(1).strip()
            key = m_head.group(2).strip()
            if pkg in ignore_pkgs or "FOREGROUND_SERVICE" in blk[:600]:
                continue

            m_title = re.search(r"android\.title=(?:String|SpannableString)\s*\((.*?)\)", blk)
            m_text = re.search(r"android\.text=(?:String|SpannableString)\s*\((.*?)\)", blk)
            title = (m_title.group(1).strip() if m_title else "").replace("\n", " ")
            text = (m_text.group(1).strip() if m_text else "").replace("\n", " ")
            if not title and not text:
                continue
            results.append({"key": key, "pkg": pkg, "title": title[:80], "text": text[:160]})
        return results[:25]

    def get_device_health(self, serial: str) -> Dict[str, Optional[float]]:
        """Fetch lightweight device telemetry: battery temp (C), RAM used %, Wi-Fi link Mbps."""
        cmd = (
            "dumpsys battery | grep -i temperature; "
            "echo ---MEM---; "
            "grep -E 'MemTotal|MemAvailable' /proc/meminfo; "
            "echo ---WIFI---; "
            "dumpsys wifi | grep -m1 'Link speed' || true"
        )
        code, out, _ = self._run_cmd(["-s", serial, "shell", cmd], timeout=4)
        temp_c: Optional[float] = None
        ram_pct: Optional[int] = None
        wifi_mbps: Optional[int] = None
        if code == 0 and out:
            m_temp = re.search(r"temperature:\s*(\d+)", out, re.IGNORECASE)
            if m_temp:
                temp_c = int(m_temp.group(1)) / 10.0
            m_tot = re.search(r"MemTotal:\s*(\d+)", out)
            m_avl = re.search(r"MemAvailable:\s*(\d+)", out)
            if m_tot and m_avl:
                tot = int(m_tot.group(1))
                avl = int(m_avl.group(1))
                if tot > 0:
                    ram_pct = int(round(((tot - avl) / tot) * 100))
            m_wifi = re.search(r"Link speed:\s*(\d+)\s*Mbps", out, re.IGNORECASE)
            if m_wifi:
                wifi_mbps = int(m_wifi.group(1))
        return {"temp_c": temp_c, "ram_pct": ram_pct, "wifi_mbps": wifi_mbps}

    def unlock_device_smart(
        self,
        serial: str,
        pin: str = "",
        press_enter: bool = True,
        wake_if_unlocked: bool = True,
    ) -> Tuple[bool, str]:
        """Wake screen (if needed), inspect lock state, and swipe or enter PIN only when actually needed."""
        state = self.get_lock_state(serial)
        if not wake_if_unlocked and not state["keyguard_showing"] and not state["device_locked"]:
            return True, "Already unlocked"

        self.send_keyevent(serial, 224)  # KEYCODE_WAKEUP
        time.sleep(0.25)

        if wake_if_unlocked:
            state = self.get_lock_state(serial)
        keyguard_showing = state["keyguard_showing"]
        device_locked = state["device_locked"]

        if not keyguard_showing and not device_locked:
            return True, "Already unlocked (screen woken)"

        if keyguard_showing and not device_locked:
            self._run_cmd(["-s", serial, "shell", "wm", "dismiss-keyguard"], timeout=3)
            self._run_cmd(["-s", serial, "shell", "input", "swipe", "500", "1500", "500", "400", "200"], timeout=3)
            return True, "Dismissed swipe / Extend Unlock screen"

        # device_locked is True: reveal PIN pad first
        self._run_cmd(["-s", serial, "shell", "wm", "dismiss-keyguard"], timeout=3)
        self._run_cmd(["-s", serial, "shell", "input", "swipe", "500", "1500", "500", "400", "200"], timeout=3)

        if not pin:
            return True, "Device requires PIN (set one in Device Profile)"

        time.sleep(0.45)

        # Re-check in case face/smart unlock unlocked the phone while waking
        post_state = self.get_lock_state(serial)
        if not post_state["device_locked"]:
            return True, "Unlocked automatically before PIN entry"

        if pin.isdigit():
            # KEYCODE_0 = 7 .. KEYCODE_9 = 16; reliable on Samsung One UI & stock lockscreens
            codes = [str(7 + int(d)) for d in pin]
            if press_enter:
                codes.append("66")  # KEYCODE_ENTER
            code, _, _ = self._run_cmd(["-s", serial, "shell", "input", "keyevent", *codes], timeout=6)
            ok = code == 0
            return ok, "Sent encrypted PIN unlock" if ok else "Failed to send PIN unlock"

        ok = self.send_text(serial, pin)
        if ok and press_enter:
            self.send_keyevent(serial, 66)
        return ok, "Sent encrypted password unlock" if ok else "Failed to send password unlock"

    def unlock_device(self, serial: str, pin: str = "", press_enter: bool = True) -> bool:
        """Wake up device and intelligently unlock (swipe or encrypted PIN based on lock state)."""
        ok, _ = self.unlock_device_smart(serial, pin=pin, press_enter=press_enter)
        return ok

    def install_apk(self, serial: str, apk_path: str) -> Tuple[bool, str]:
        """Install APK with replace (-r) option."""
        code, out, err = self._run_cmd(["-s", serial, "install", "-r", apk_path], timeout=60)
        msg = out if out else err
        return "Success" in msg, msg

    def push_file(self, serial: str, local_path: str, remote_dest: str = "/sdcard/Download/") -> Tuple[bool, str]:
        """Push file/folder to device storage."""
        code, out, err = self._run_cmd(["-s", serial, "push", local_path, remote_dest], timeout=60)
        msg = out if out else err
        return code == 0, msg

    def pull_file(self, serial: str, remote_path: str, local_dest: str) -> Tuple[bool, str]:
        """Pull file/folder from device storage to local PC path."""
        code, out, err = self._run_cmd(["-s", serial, "pull", remote_path, local_dest], timeout=120)
        msg = out if out else err
        return code == 0, msg

    @staticmethod
    def _sh_quote(path: str) -> str:
        """POSIX single-quote escaping for remote Android shell paths."""
        return "'" + path.replace("'", "'\"'\"'") + "'"

    def list_remote_dir(self, serial: str, remote_path: str = "/sdcard") -> Tuple[bool, List[Dict], str]:
        """List files and subdirectories in remote_path using `adb shell ls -la`."""
        clean_base = remote_path.strip() or "/sdcard"
        list_target = clean_base if clean_base == "/" else clean_base.rstrip("/") + "/"
        code, out, err = self._run_cmd(["-s", serial, "shell", f"ls -la {self._sh_quote(list_target)}"], timeout=10)
        if code != 0 and not out:
            return False, [], err or "Failed to list directory"

        entries: List[Dict] = []
        pattern = re.compile(
            r"^([dlcbps-])([rwxstST-]{9})\S*\s+\d+\s+\S+\s+\S+\s+(\d+(?:,\s*\d+)?)\s+"
            r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}|[A-Z][a-z]{2}\s+\d+\s+[\d:]+)\s+(.+)$"
        )
        norm_base = "/" if clean_base == "/" else clean_base.rstrip("/")

        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("total "):
                continue
            m = pattern.match(line)
            if not m:
                continue
            ftype, _, size_str, date_str, raw_name = m.groups()
            is_link = ftype == "l"
            name = raw_name.split(" -> ", 1)[0] if (is_link and " -> " in raw_name) else raw_name
            if name in (".", "..", ""):
                continue
            is_dir = ftype in ("d", "l")
            try:
                size_val = int(size_str) if not is_dir else 0
            except ValueError:
                size_val = 0
            full_path = f"/{name}" if norm_base == "/" else f"{norm_base}/{name}"
            entries.append(
                {
                    "name": name,
                    "is_dir": is_dir,
                    "is_link": is_link,
                    "size": size_val,
                    "date": date_str.strip(),
                    "path": full_path,
                }
            )

        if not entries and err and ("no such file" in err.lower() or "permission denied" in err.lower() or "not a directory" in err.lower()):
            return False, [], err

        entries.sort(key=lambda e: (0 if e["is_dir"] else 1, e["name"].lower()))
        return True, entries, ""

    def delete_remote_path(self, serial: str, remote_path: str) -> Tuple[bool, str]:
        """Delete a file or directory on the Android device."""
        if not remote_path or remote_path.strip() in ("/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0"):
            return False, "Refusing to delete protected root directory."
        code, out, err = self._run_cmd(["-s", serial, "shell", f"rm -rf {self._sh_quote(remote_path)}"], timeout=30)
        msg = out if out else err
        return code == 0, msg

    def create_remote_dir(self, serial: str, remote_path: str) -> Tuple[bool, str]:
        """Create a directory on the Android device."""
        code, out, err = self._run_cmd(["-s", serial, "shell", f"mkdir -p {self._sh_quote(remote_path)}"], timeout=10)
        msg = out if out else err
        return code == 0, msg

    def rename_remote_path(self, serial: str, old_path: str, new_path: str) -> Tuple[bool, str]:
        """Rename or move a file or directory on the Android device."""
        protected = {"", "/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0"}
        if not old_path or not new_path or old_path.strip() in protected or new_path.strip() in protected:
            return False, "Invalid or protected path."
        code, out, err = self._run_cmd(
            ["-s", serial, "shell", f"mv {self._sh_quote(old_path)} {self._sh_quote(new_path)}"],
            timeout=15,
        )
        msg = out if out else err
        return code == 0, msg

    def capture_screenshot_png(self, serial: str) -> Optional[bytes]:
        """Capture device screen as raw PNG bytes via `adb exec-out screencap -p`."""
        try:
            cmd = [self.adb_bin, "-s", serial, "exec-out", "screencap", "-p"]
            startupinfo = None
            creationflags = 0
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 0
                creationflags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
                startupinfo=startupinfo,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout and proc.stdout.startswith(b"\x89PNG"):
                return proc.stdout
            return None
        except Exception:
            return None

    def take_screenshot(self, serial: str, save_path: str) -> bool:
        """Take screenshot and save to local PC path."""
        png_bytes = self.capture_screenshot_png(serial)
        if not png_bytes:
            return False
        try:
            with open(save_path, "wb") as f:
                f.write(png_bytes)
            return True
        except Exception:
            return False

    def restart_server(self) -> Tuple[bool, str]:
        """Kill and restart ADB server."""
        self._run_cmd(["kill-server"], timeout=5)
        code, out, err = self._run_cmd(["start-server"], timeout=10)
        return code == 0, out or err

    def list_packages(self, serial: str, third_party_only: bool = True) -> List[str]:
        """List package names on device (optionally filter to 3rd-party)."""
        args = ["-s", serial, "shell", "pm", "list", "packages"]
        if third_party_only:
            args.append("-3")
        code, out, _ = self._run_cmd(args, timeout=10)
        if code != 0 or not out:
            return []

        packages = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("package:"):
                pkg = line.replace("package:", "").strip()
                if pkg:
                    packages.append(pkg)
        packages.sort()
        return packages

    def launch_app(self, serial: str, package_name: str) -> Tuple[bool, str]:
        """Launch the main launcher activity of a package using monkey intent."""
        package_name = package_name.strip()
        if not package_name:
            return False, "Package name is empty"

        # Monkey tool launches default CATEGORY_LAUNCHER activity without needing activity name
        code, out, err = self._run_cmd(
            ["-s", serial, "shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1"],
            timeout=5
        )
        msg = out or err
        if code == 0 or "Events injected: 1" in msg:
            return True, f"Launched {package_name}"
        
        # Fallback to am start
        code2, out2, err2 = self._run_cmd(
            ["-s", serial, "shell", "monkey", "-p", package_name, "1"],
            timeout=5
        )
        if code2 == 0:
            return True, f"Launched {package_name}"
        return False, msg

    def force_stop_app(self, serial: str, package_name: str) -> bool:
        """Force stop a package."""
        code, _, _ = self._run_cmd(["-s", serial, "shell", "am", "force-stop", package_name.strip()], timeout=4)
        return code == 0

    def uninstall_package(self, serial: str, package_name: str) -> Tuple[bool, str]:
        """Uninstall a package from device."""
        code, out, err = self._run_cmd(["-s", serial, "uninstall", package_name.strip()], timeout=15)
        msg = out or err
        return "Success" in msg or code == 0, msg

    def open_app_info(self, serial: str, package_name: str) -> bool:
        """Open System App Info settings page for a package."""
        code, _, _ = self._run_cmd(
            ["-s", serial, "shell", "am", "start", "-a", "android.settings.APPLICATION_DETAILS_SETTINGS", "-d", f"package:{package_name.strip()}"],
            timeout=4
        )
        return code == 0

    def clear_app_data(self, serial: str, package_name: str) -> bool:
        """Clear data & cache for a package."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "pm", "clear", package_name.strip()], timeout=6)
        return "Success" in out or code == 0

    def get_screen_off_timeout(self, serial: str) -> Optional[int]:
        """Get the current screen_off_timeout in milliseconds."""
        code, out, _ = self._run_cmd(["-s", serial, "shell", "settings", "get", "system", "screen_off_timeout"], timeout=4)
        if code == 0:
            val = out.strip()
            if val.isdigit():
                return int(val)
        return None

    def set_screen_off_timeout(self, serial: str, timeout_ms: int) -> bool:
        """Set screen_off_timeout in milliseconds."""
        code, _, _ = self._run_cmd(["-s", serial, "shell", "settings", "put", "system", "screen_off_timeout", str(timeout_ms)], timeout=4)
        return code == 0

    def exec_custom_command(self, command_str: str, serial: Optional[str] = None, timeout: int = 30) -> Tuple[int, str, str]:
        """Execute an arbitrary ADB command string (with or without target device serial)."""
        command_str = command_str.strip()
        if not command_str:
            return 0, "", ""

        # Remove leading 'adb' if user typed it
        if command_str.lower().startswith("adb "):
            command_str = command_str[4:].strip()

        # Build argument list using shlex or regex to handle quotes properly
        import shlex
        try:
            tokens = shlex.split(command_str, posix=False)
        except Exception:
            tokens = command_str.split()

        # If serial is specified and not already in tokens, prepend -s <serial>
        args = []
        if serial and "-s" not in tokens:
            args.extend(["-s", serial])
        args.extend(tokens)

        return self._run_cmd(args, timeout=timeout)


class AdbCommandWorker(QThread):
    """Background worker for running custom injected ADB commands."""

    finished = Signal(int, str, str)  # returncode, stdout, stderr

    def __init__(self, adb: AdbManager, command_str: str, serial: Optional[str] = None, timeout: int = 30, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.command_str = command_str
        self.serial = serial
        self.timeout = timeout

    def run(self):
        code, out, err = self.adb.exec_custom_command(self.command_str, self.serial, self.timeout)
        self.finished.emit(code, out, err)



class AdbDeviceScanner(QThread):
    """Background worker thread to continuously poll ADB devices."""

    devices_updated = Signal(list)  # List[AdbDevice]
    error_occurred = Signal(str)

    def __init__(self, adb_manager: AdbManager, interval_ms: int = 2000, parent=None):
        super().__init__(parent)
        self.adb = adb_manager
        self.interval_ms = interval_ms
        self._running = True
        self._last_devices_fingerprint = "__INITIAL__"

    def run(self):
        while self._running:
            try:
                devices = self.adb.list_devices()
                # Create a fingerprint to only emit when status or devices change
                fingerprint = "|".join(
                    f"{d.serial}:{d.state}:{d.connection_type}:{d.battery_level}:{d.is_charging}:{d.screen_off_timeout}" for d in devices
                )
                if fingerprint != self._last_devices_fingerprint:
                    self._last_devices_fingerprint = fingerprint
                    self.devices_updated.emit(devices)
            except Exception as e:
                self.error_occurred.emit(str(e))

            # Sleep in short increments for responsive thread termination
            steps = max(1, self.interval_ms // 100)
            for _ in range(steps):
                if not self._running:
                    break
                self.msleep(100)

    def stop(self):
        self._running = False
        self.wait(1000)


class AdbAppListWorker(QThread):
    """Background worker to query installed packages asynchronously."""

    packages_loaded = Signal(str, list)  # serial, List[str]
    error_occurred = Signal(str, str)  # serial, error_msg

    def __init__(self, adb: AdbManager, serial: str, third_party_only: bool = True, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.third_party_only = third_party_only

    def run(self):
        try:
            packages = self.adb.list_packages(self.serial, self.third_party_only)
            self.packages_loaded.emit(self.serial, packages)
        except Exception as e:
            self.error_occurred.emit(self.serial, str(e))


class EnableTcpipWorker(QThread):
    """Background worker to enable ADB TCP/IP on a USB device and auto-connect wirelessly."""

    finished_result = Signal(str, bool, str, str)  # (usb_serial, success, endpoint, message)

    def __init__(self, adb: AdbManager, serial: str, port: int = 5555, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.port = port

    def run(self):
        try:
            ip = self.adb.get_device_ip(self.serial)
            ok, tcp_msg = self.adb.enable_tcpip(self.serial, self.port)
            if not ok:
                self.finished_result.emit(
                    self.serial,
                    False,
                    "",
                    f"Failed to enable TCP/IP {self.port}: {tcp_msg or 'Unknown error'}",
                )
                return

            time.sleep(1.2)

            if not ip:
                ip = self.adb.get_device_ip(self.serial)

            if ip:
                endpoint = f"{ip}:{self.port}"
                conn_ok, conn_msg = self.adb.connect_wireless(endpoint)
                if not conn_ok:
                    time.sleep(1.0)
                    conn_ok, conn_msg = self.adb.connect_wireless(endpoint)

                if conn_ok:
                    self.finished_result.emit(
                        self.serial,
                        True,
                        endpoint,
                        f"Connected wirelessly to {endpoint} — you can unplug USB now.",
                    )
                else:
                    self.finished_result.emit(
                        self.serial,
                        False,
                        "",
                        f"TCP/IP port {self.port} enabled, but auto-connect to {endpoint} failed: {conn_msg}",
                    )
            else:
                self.finished_result.emit(
                    self.serial,
                    False,
                    "",
                    f"TCP/IP port {self.port} enabled, but could not detect device IP. Connect manually to <phone-ip>:{self.port}.",
                )
        except Exception as e:
            self.finished_result.emit(self.serial, False, "", f"Failed to enable wireless ADB: {e}")
