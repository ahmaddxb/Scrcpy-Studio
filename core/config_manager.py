import base64
import ctypes
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class _DPAPIBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def protect_secret(plaintext: str) -> str:
    """Encrypt a secret string using current-user Windows DPAPI and return a base64 token."""
    if not plaintext or os.name != "nt":
        return ""
    raw = plaintext.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DPAPIBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DPAPIBlob()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob), "ScrcpyStudio", None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        return ""
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(out_blob.pbData)


def unprotect_secret(token: str) -> str:
    """Decrypt a Windows DPAPI token produced by protect_secret()."""
    if not token or not token.startswith("dpapi:") or os.name != "nt":
        return ""
    try:
        raw = base64.b64decode(token[6:].encode("ascii"))
    except Exception:
        return ""
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DPAPIBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DPAPIBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        return ""
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
    finally:
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(out_blob.pbData)


def get_project_root() -> Path:
    """Return project directory where executable or script lives (for bundled read-only resources)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent.resolve()
    return Path(__file__).parent.parent.resolve()


def _is_dir_writable(path: Path) -> bool:
    """Return True if path (or its nearest existing ancestor) allows creating files."""
    check_dir = path
    while not check_dir.exists() and check_dir != check_dir.parent:
        check_dir = check_dir.parent
    if not check_dir.exists() or not check_dir.is_dir():
        return False
    probe = check_dir / f".scrcpy_studio_write_test_{os.getpid()}.tmp"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _is_installed_in_protected_dir(path: Path) -> bool:
    """Return True if path resides inside Windows Program Files (read-only for normal users)."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "ProgramW6432"):
        pf = os.environ.get(env_key)
        if not pf:
            continue
        try:
            if resolved.is_relative_to(Path(pf).resolve()):
                return True
        except (ValueError, OSError):
            pass
    return False


def get_data_dir() -> Path:
    """Return writable directory for user config, cached icons, and user-updated binaries."""
    root = get_project_root()
    if not getattr(sys, "frozen", False):
        return root
    if not _is_installed_in_protected_dir(root) and _is_dir_writable(root):
        return root

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        data_dir = Path(local_app_data) / "Scrcpy Studio"
    else:
        data_dir = Path.home() / ".scrcpy_studio"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_bundle_dir() -> Path:
    """Return internal bundled assets directory (supports PyInstaller --onefile and --onedir)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).resolve()
    return get_project_root()


DEFAULT_CONFIG: Dict[str, Any] = {
    "scrcpy_path": str(get_project_root() / "scrcpy"),
    "theme": "dark",
    "auto_refresh_interval_ms": 2000,
    "last_selected_serial": "",
    "recent_wireless_ips": [],
    "pinned_devices": [],
    "device_order": [],
    "main_window_width": 1380,
    "main_window_height": 900,
    "main_window_x": None,
    "main_window_y": None,
    "main_window_maximized": False,
    "close_to_tray": True,
    "start_minimized": False,
    "enable_companion_toolbar": True,
    "notifications_enabled": True,
    "tray_notifications_enabled": False,
    "auto_reconnect_pinned": False,
    "smart_screen_awake": False,
    "shortcuts": {
        "global_hotkeys_enabled": True,
        "mirror_screen": "Ctrl+Shift+M",
        "move_to_pc": "Ctrl+Shift+P",
        "show_app": "Ctrl+Shift+S"
    },
    "active_preset": "Balanced (1080p 60fps 8M)",
    "presets": {
        "Balanced (1080p 60fps 8M)": {
            "max_size": "1920",
            "bitrate": "8M",
            "max_fps": "60",
            "video_codec": "h264",
            "audio_enabled": True,
            "audio_codec": "opus",
            "audio_dup": False,
            "stay_awake": True,
            "turn_screen_off": False,
            "show_touches": False,
            "always_on_top": False,
            "fullscreen": False,
            "borderless": False,
            "record": False,
            "record_format": "mp4",
            "sync_clipboard": True,
            "otg_mode": False,
            "camera_mode": False
        },
        "High Quality (1440p 60fps 16M)": {
            "max_size": "2560",
            "bitrate": "16M",
            "max_fps": "60",
            "video_codec": "h265",
            "audio_enabled": True,
            "audio_codec": "opus",
            "audio_dup": False,
            "stay_awake": True,
            "turn_screen_off": False,
            "show_touches": False,
            "always_on_top": False,
            "fullscreen": False,
            "borderless": False,
            "record": False,
            "record_format": "mp4",
            "sync_clipboard": True,
            "otg_mode": False,
            "camera_mode": False
        },
        "Low Latency / Gaming (720p 90fps 6M)": {
            "max_size": "1280",
            "bitrate": "6M",
            "max_fps": "90",
            "video_codec": "h264",
            "audio_enabled": True,
            "audio_codec": "raw",
            "audio_dup": False,
            "stay_awake": True,
            "turn_screen_off": True,
            "show_touches": False,
            "always_on_top": True,
            "fullscreen": False,
            "borderless": False,
            "record": False,
            "record_format": "mp4",
            "sync_clipboard": True,
            "otg_mode": False,
            "camera_mode": False
        },
        "Audio Only Stream": {
            "max_size": "0",
            "bitrate": "0",
            "max_fps": "0",
            "video_codec": "h264",
            "audio_enabled": True,
            "audio_codec": "opus",
            "audio_dup": False,
            "stay_awake": False,
            "turn_screen_off": False,
            "show_touches": False,
            "always_on_top": False,
            "fullscreen": False,
            "borderless": False,
            "record": False,
            "record_format": "mp4",
            "sync_clipboard": False,
            "otg_mode": False,
            "camera_mode": False,
            "no_video": True
        }
    },
    "current_settings": {
        "max_size": "1920",
        "bitrate": "8M",
        "max_fps": "60",
        "video_codec": "h264",
        "audio_enabled": True,
        "audio_codec": "opus",
        "audio_dup": False,
        "stay_awake": True,
        "force_stay_awake": True,
        "turn_screen_off": False,
        "show_touches": False,
        "always_on_top": False,
        "fullscreen": False,
        "borderless": False,
        "record": False,
        "record_format": "mp4",
        "record_path": "",
        "sync_clipboard": True,
        "otg_mode": False,
        "camera_mode": False,
        "no_video": False,
        "rotation": "0",
        "window_width": "",
        "window_height": "",
        "window_x": "",
        "window_y": "",
        "custom_args": ""
    }
}


class ConfigManager:
    """Manages application configuration, presets, and path resolution."""

    def __init__(self, config_file: str = "config.json"):
        self.config_path = get_data_dir() / config_file
        self.data: Dict[str, Any] = {}
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    saved_data = json.load(f)
                    self.data = DEFAULT_CONFIG.copy()
                    self._deep_update(self.data, saved_data)
            except Exception as e:
                print(f"Error loading config, falling back to defaults: {e}")
                self.data = DEFAULT_CONFIG.copy()
        else:
            self.data = DEFAULT_CONFIG.copy()
            self.save()
        return self.data

    def save(self) -> None:
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=4)
        except Exception as e:
            print(f"Error saving config: {e}")

    def _deep_update(self, target: dict, source: dict):
        for k, v in source.items():
            if isinstance(v, dict) and k in target and isinstance(target[k], dict):
                self._deep_update(target[k], v)
            else:
                target[k] = v

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def get_preset(self, name: str) -> Dict[str, Any]:
        return self.data.get("presets", {}).get(name, DEFAULT_CONFIG["presets"]["Balanced (1080p 60fps 8M)"])

    def save_preset(self, name: str, settings: Dict[str, Any]) -> None:
        if "presets" not in self.data:
            self.data["presets"] = {}
        self.data["presets"][name] = settings
        self.save()

    def delete_preset(self, name: str) -> bool:
        if "presets" in self.data and name in self.data["presets"]:
            del self.data["presets"][name]
            self.save()
            return True
        return False

    def add_recent_ip(self, ip: str) -> None:
        recent = self.data.get("recent_wireless_ips", [])
        if ip in recent:
            recent.remove(ip)
        recent.insert(0, ip)
        self.data["recent_wireless_ips"] = recent[:10]
        self.save()

    def get_pinned_devices(self) -> list:
        return self.data.get("pinned_devices", [])

    def pin_device(self, serial: str, name: str = "", is_wireless: bool = False, connection_type: str = "", hardware_serial: str = "") -> None:
        pinned = self.get_pinned_devices()
        clean_name = name.strip() if (name and name.strip() != serial) else serial
        # Update existing if serial or hardware_serial already pinned
        for p in pinned:
            if p.get("serial") == serial or (hardware_serial and p.get("hardware_serial") == hardware_serial):
                p["serial"] = serial
                if clean_name and clean_name != serial:
                    p["name"] = clean_name
                p["is_wireless"] = is_wireless
                if connection_type:
                    p["connection_type"] = connection_type
                if hardware_serial:
                    p["hardware_serial"] = hardware_serial
                self.data["pinned_devices"] = pinned
                self.save()
                return
        pinned.append({
            "serial": serial,
            "name": clean_name,
            "is_wireless": is_wireless,
            "connection_type": connection_type or ("wifi" if is_wireless else "usb"),
            "hardware_serial": hardware_serial
        })
        self.data["pinned_devices"] = pinned
        self.save()

    def unpin_device(self, serial: str) -> None:
        pinned = self.get_pinned_devices()
        self.data["pinned_devices"] = [p for p in pinned if p.get("serial") != serial and p.get("hardware_serial") != serial]
        self.save()

    def is_pinned(self, serial: str, hardware_serial: str = "") -> bool:
        return any(
            p.get("serial") == serial or (hardware_serial and p.get("hardware_serial") == hardware_serial)
            for p in self.get_pinned_devices()
        )

    # === DEVICE ORDERING ===

    def get_device_order(self) -> List[str]:
        """Return user-configured order of device identifiers (hardware serials or serials)."""
        return list(self.data.get("device_order", []))

    def set_device_order(self, order: List[str]) -> None:
        """Persist user-configured order of device identifiers and sync pinned_devices relative ordering."""
        self.data["device_order"] = list(order)
        pinned = self.get_pinned_devices()
        if pinned:
            def sort_key(p):
                hw = p.get("hardware_serial", "")
                s = p.get("serial", "")
                if hw and hw in order:
                    return order.index(hw)
                if s and s in order:
                    return order.index(s)
                return 9999
            pinned.sort(key=sort_key)
            self.data["pinned_devices"] = pinned
        self.save()

    # === GLOBAL SHORTCUTS ===

    def get_shortcuts(self) -> Dict[str, Any]:
        """Return global hotkeys & shortcuts configuration dictionary."""
        default_sc = DEFAULT_CONFIG.get("shortcuts", {})
        saved_sc = self.data.get("shortcuts", {})
        merged = default_sc.copy()
        merged.update(saved_sc)
        return merged

    def set_shortcut(self, action: str, key_sequence: str) -> None:
        """Set key sequence for an action and save config."""
        if "shortcuts" not in self.data:
            self.data["shortcuts"] = DEFAULT_CONFIG.get("shortcuts", {}).copy()
        self.data["shortcuts"][action] = key_sequence
        self.save()

    def set_global_hotkeys_enabled(self, enabled: bool) -> None:
        """Toggle system-wide global hotkeys on/off."""
        if "shortcuts" not in self.data:
            self.data["shortcuts"] = DEFAULT_CONFIG.get("shortcuts", {}).copy()
        self.data["shortcuts"]["global_hotkeys_enabled"] = enabled
        self.save()

    # === PER-CONNECTED DEVICE PROFILES ===

    def get_device_profiles(self) -> Dict[str, Any]:
        """Return the dictionary of all saved per-device profiles."""
        return self.data.get("device_profiles", {})

    def get_device_profile(self, serial: str, hardware_serial: str = "") -> Dict[str, Any]:
        """Return profile data for a specific device, keyed preferentially by hardware serial."""
        if not serial and not hardware_serial:
            return {}
        profiles = self.get_device_profiles()

        # 1. Try to extract hardware serial if not passed
        hw = hardware_serial
        if not hw and serial:
            m = re.match(r"^adb-([a-zA-Z0-9_-]+?)-", serial)
            if m:
                hw = m.group(1)
            if not hw:
                for p in self.get_pinned_devices():
                    if p.get("serial") == serial and p.get("hardware_serial"):
                        hw = p.get("hardware_serial")
                        break

        # 2. Direct hardware serial lookup
        if hw and hw in profiles:
            return profiles[hw]

        # 3. Direct serial lookup (e.g. IP:PORT or USB serial)
        if serial and serial in profiles:
            prof = profiles[serial]
            if hw and hw != serial:
                self.save_device_profile(serial, prof, hardware_serial=hw)
            return prof

        # 4. Match against profile metadata fields or base IP
        for k, p in profiles.items():
            if not isinstance(p, dict):
                continue
            if hw and p.get("hardware_serial") == hw:
                return p
            if serial and p.get("serial") == serial:
                return p
            if serial and ":" in serial and ":" in k:
                if serial.split(":")[0] == k.split(":")[0]:
                    if hw:
                        self.save_device_profile(serial, p, hardware_serial=hw)
                    return p
            if hw and k.startswith("adb-") and hw in k:
                return p

        return {}

    def save_device_profile(self, serial: str, profile_data: Dict[str, Any], hardware_serial: str = "") -> None:
        """Save or update profile dictionary for a device, strictly keyed by permanent hardware serial."""
        if not serial and not hardware_serial:
            return
        if "device_profiles" not in self.data:
            self.data["device_profiles"] = {}

        # 1. Resolve hardware serial if not explicitly passed
        hw = hardware_serial or profile_data.get("hardware_serial", "")
        if not hw and serial:
            m = re.match(r"^adb-([a-zA-Z0-9_-]+?)-", serial)
            if m:
                hw = m.group(1)
            if not hw:
                for p in self.get_pinned_devices():
                    if p.get("serial") == serial and p.get("hardware_serial"):
                        hw = p.get("hardware_serial")
                        break
            if not hw:
                for k, p in self.data["device_profiles"].items():
                    if p.get("hardware_serial") and (p.get("last_seen_serial") == serial or k == serial):
                        hw = p.get("hardware_serial")
                        break

        key = hw if (hw and hw.lower() != "unknown") else serial
        if hw:
            profile_data["hardware_serial"] = hw
        if serial:
            profile_data["last_seen_serial"] = serial

        # Save to canonical key
        self.data["device_profiles"][key] = profile_data

        # Clean up any stale duplicate keys for the same device
        for k in list(self.data["device_profiles"].keys()):
            if k != key:
                if k == serial:
                    del self.data["device_profiles"][k]
                elif ":" in k and ":" in serial and k.split(":")[0] == serial.split(":")[0]:
                    del self.data["device_profiles"][k]
                elif k.startswith("adb-") and hw and hw in k:
                    del self.data["device_profiles"][k]

        self.save()

    def get_device_alias(self, serial: str, fallback: str = "", hardware_serial: str = "") -> str:
        """Get custom friendly alias for a device if set, else fallback to model / display name."""
        if not serial and not hardware_serial:
            return fallback or ""
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        alias = profile.get("alias", "").strip()
        if alias and alias != serial and alias != hardware_serial:
            return alias
        # Also check pinned_devices
        for p in self.get_pinned_devices():
            if (serial and p.get("serial") == serial) or (hardware_serial and p.get("hardware_serial") == hardware_serial):
                p_name = p.get("name", "").strip()
                if p_name and p_name != serial and p_name != hardware_serial:
                    return p_name
        return fallback or serial

    def set_device_alias(self, serial: str, alias: str, hardware_serial: str = "") -> None:
        """Set a friendly name/alias for a device."""
        if not serial and not hardware_serial:
            return
        clean_alias = alias.strip()
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        if clean_alias and clean_alias != serial and clean_alias != hardware_serial:
            profile["alias"] = clean_alias
        elif "alias" in profile:
            del profile["alias"]
        self.save_device_profile(serial, profile, hardware_serial=hardware_serial)
        # Also update pinned devices if pinned
        pinned = self.get_pinned_devices()
        for p in pinned:
            if (serial and p.get("serial") == serial) or (hardware_serial and p.get("hardware_serial") == hardware_serial):
                p["name"] = clean_alias or serial
                if hardware_serial:
                    p["hardware_serial"] = hardware_serial
                self.data["pinned_devices"] = pinned
                self.save()
                break

    def get_device_settings(self, serial: str, hardware_serial: str = "") -> Dict[str, Any]:
        """Return device-specific mirroring settings if custom settings are enabled, else global settings."""
        if not serial and not hardware_serial:
            return self.data.get("current_settings", {})
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        if profile.get("use_custom_settings", False) and "settings" in profile:
            return profile["settings"]
        if profile.get("active_preset"):
            preset_name = profile["active_preset"]
            if preset_name in self.data.get("presets", {}):
                return self.data["presets"][preset_name]
        return self.data.get("current_settings", {})

    def set_device_settings(self, serial: str, settings: Dict[str, Any], hardware_serial: str = "") -> None:
        """Save current stream settings specifically for a device."""
        if not serial and not hardware_serial:
            return
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        profile["settings"] = settings
        profile["use_custom_settings"] = True
        self.save_device_profile(serial, profile, hardware_serial=hardware_serial)

    def is_device_custom_settings(self, serial: str, hardware_serial: str = "") -> bool:
        """Check if a device has custom settings enabled."""
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        return bool(profile.get("use_custom_settings", False))

    def has_device_unlock_pin(self, serial: str, hardware_serial: str = "") -> bool:
        """Return True if an encrypted unlock PIN/password is stored for this device."""
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        return bool(profile.get("unlock_pin_dpapi", ""))

    def get_device_unlock_pin(self, serial: str, hardware_serial: str = "") -> Tuple[str, bool]:
        """Return (decrypted_pin, press_enter) for a device."""
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        token = profile.get("unlock_pin_dpapi", "")
        press_enter = bool(profile.get("unlock_pin_press_enter", True))
        return unprotect_secret(token), press_enter

    def set_device_unlock_pin(
        self,
        serial: str,
        pin: Optional[str],
        press_enter: bool = True,
        hardware_serial: str = "",
    ) -> None:
        """Store or clear a DPAPI-encrypted lockscreen PIN/password for a device."""
        if not serial and not hardware_serial:
            return
        profile = dict(self.get_device_profile(serial, hardware_serial=hardware_serial))
        if pin is not None:
            if pin:
                token = protect_secret(pin)
                if token:
                    profile["unlock_pin_dpapi"] = token
            else:
                profile.pop("unlock_pin_dpapi", None)
        profile["unlock_pin_press_enter"] = bool(press_enter)
        self.save_device_profile(serial, profile, hardware_serial=hardware_serial)

    def get_device_auto_unlock(self, serial: str, hardware_serial: str = "") -> bool:
        """Return True if auto-unlock on mirror is enabled for this device."""
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        return bool(profile.get("auto_unlock_on_mirror", False))

    def set_device_auto_unlock(self, serial: str, enabled: bool, hardware_serial: str = "") -> None:
        """Enable or disable automatic smart unlock when starting mirroring for this device."""
        if not serial and not hardware_serial:
            return
        profile = dict(self.get_device_profile(serial, hardware_serial=hardware_serial))
        profile["auto_unlock_on_mirror"] = bool(enabled)
        self.save_device_profile(serial, profile, hardware_serial=hardware_serial)

    def set_device_custom_settings(self, serial: str, enabled: bool, hardware_serial: str = "") -> None:
        """Toggle whether a device uses custom overrides vs global settings."""
        if not serial and not hardware_serial:
            return
        profile = self.get_device_profile(serial, hardware_serial=hardware_serial)
        profile["use_custom_settings"] = enabled
        self.save_device_profile(serial, profile, hardware_serial=hardware_serial)

    def get_favorite_apps(self) -> list:
        default_favs = [
            {"name": "YouTube", "package": "com.google.android.youtube", "icon": "▶️"},
            {"name": "Chrome", "package": "com.android.chrome", "icon": "🌐"},
            {"name": "Settings", "package": "com.android.settings", "icon": "⚙️"},
            {"name": "Camera", "package": "com.sec.android.app.camera", "icon": "📷"},
            {"name": "Files", "package": "com.google.android.documentsui", "icon": "📁"},
            {"name": "Play Store", "package": "com.android.vending", "icon": "🛍️"},
        ]
        return self.data.get("favorite_apps", default_favs)

    def add_favorite_app(
        self,
        package: str,
        name: str = "",
        icon: str = "📱",
        display_res: str = "",
        bitrate: str = "",
        max_fps: str = "",
        video_codec: str = "",
        rotation: str = "",
        audio_enabled: bool = True,
        audio_codec: str = "",
        audio_dup: bool = False,
        no_vd_system_decorations: bool = False,
        always_on_top: bool = False,
        borderless: bool = False,
        turn_screen_off: bool = False,
        stay_awake: bool = True,
        show_touches: bool = False,
        custom_args: str = "",
        display_ime_policy: str = "",
    ) -> None:
        favs = self.get_favorite_apps()
        for f in favs:
            if f.get("package") == package:
                if name:
                    f["name"] = name
                if icon:
                    f["icon"] = icon
                if display_res is not None:
                    f["display_res"] = display_res
                f["bitrate"] = bitrate
                f["max_fps"] = max_fps
                f["video_codec"] = video_codec
                f["rotation"] = rotation
                f["audio_enabled"] = audio_enabled
                f["audio_codec"] = audio_codec
                f["audio_dup"] = audio_dup
                f["no_vd_system_decorations"] = no_vd_system_decorations
                f["always_on_top"] = always_on_top
                f["borderless"] = borderless
                f["turn_screen_off"] = turn_screen_off
                f["stay_awake"] = stay_awake
                f["show_touches"] = show_touches
                f["custom_args"] = custom_args
                f["display_ime_policy"] = display_ime_policy
                self.data["favorite_apps"] = favs
                self.save()
                return
        favs.append({
            "name": name or package.split(".")[-1].capitalize(),
            "package": package,
            "icon": icon,
            "display_res": display_res,
            "bitrate": bitrate,
            "max_fps": max_fps,
            "video_codec": video_codec,
            "rotation": rotation,
            "audio_enabled": audio_enabled,
            "audio_codec": audio_codec,
            "audio_dup": audio_dup,
            "no_vd_system_decorations": no_vd_system_decorations,
            "always_on_top": always_on_top,
            "borderless": borderless,
            "turn_screen_off": turn_screen_off,
            "stay_awake": stay_awake,
            "show_touches": show_touches,
            "custom_args": custom_args,
            "display_ime_policy": display_ime_policy,
        })
        self.data["favorite_apps"] = favs
        self.save()

    def update_favorite_app(
        self,
        package: str,
        name: str,
        icon: str = "📱",
        display_res: str = "",
        bitrate: str = "",
        max_fps: str = "",
        video_codec: str = "",
        rotation: str = "",
        audio_enabled: bool = True,
        audio_codec: str = "",
        audio_dup: bool = False,
        no_vd_system_decorations: bool = False,
        always_on_top: bool = False,
        borderless: bool = False,
        turn_screen_off: bool = False,
        stay_awake: bool = True,
        show_touches: bool = False,
        custom_args: str = "",
        display_ime_policy: str = "",
    ) -> None:
        self.add_favorite_app(
            package=package,
            name=name,
            icon=icon,
            display_res=display_res,
            bitrate=bitrate,
            max_fps=max_fps,
            video_codec=video_codec,
            rotation=rotation,
            audio_enabled=audio_enabled,
            audio_codec=audio_codec,
            audio_dup=audio_dup,
            no_vd_system_decorations=no_vd_system_decorations,
            always_on_top=always_on_top,
            borderless=borderless,
            turn_screen_off=turn_screen_off,
            stay_awake=stay_awake,
            show_touches=show_touches,
            custom_args=custom_args,
            display_ime_policy=display_ime_policy,
        )

    def remove_favorite_app(self, package: str) -> None:
        favs = self.get_favorite_apps()
        self.data["favorite_apps"] = [f for f in favs if f.get("package") != package]
        self.save()

    def is_favorite_app(self, package: str) -> bool:
        return any(f.get("package") == package for f in self.get_favorite_apps())

    def get_virtual_display_presets(self) -> list:
        default_presets = [
            {"label": "📱 Native Resolution (Auto)", "value": ""},
            {"label": "📱 1080x1920 (FHD Portrait Phone)", "value": "1080x1920"},
            {"label": "💻 1920x1080 (FHD Landscape / DeX)", "value": "1920x1080"},
            {"label": "📱 720x1280 (Compact Portrait)", "value": "720x1280"},
            {"label": "💻 1280x720 (Compact Landscape)", "value": "1280x720"},
            {"label": "📱 1440x2560 (2K Ultra Portrait)", "value": "1440x2560"},
            {"label": "💻 2560x1440 (2K Ultra Landscape)", "value": "2560x1440"},
        ]
        return self.data.get("virtual_display_presets", default_presets)

    def add_virtual_display_preset(self, label: str, value: str, win_w: str = "", win_h: str = "") -> None:
        presets = self.get_virtual_display_presets()
        for p in presets:
            if p.get("value") == value:
                p["label"] = label
                p["win_w"] = win_w
                p["win_h"] = win_h
                self.data["virtual_display_presets"] = presets
                self.save()
                return
        presets.append({"label": label, "value": value, "win_w": win_w, "win_h": win_h})
        self.data["virtual_display_presets"] = presets
        self.save()

    def update_virtual_display_preset(self, old_value: str, new_label: str, new_value: str, win_w: str = "", win_h: str = "") -> None:
        presets = self.get_virtual_display_presets()
        for p in presets:
            if p.get("value") == old_value:
                p["label"] = new_label
                p["value"] = new_value
                p["win_w"] = win_w
                p["win_h"] = win_h
                self.data["virtual_display_presets"] = presets
                self.save()
                return
        self.add_virtual_display_preset(new_label, new_value, win_w, win_h)

    def get_preset_by_value(self, value: str) -> Optional[dict]:
        for p in self.get_virtual_display_presets():
            if p.get("value") == value:
                return p
        return None

    def remove_virtual_display_preset(self, value: str) -> None:
        presets = self.get_virtual_display_presets()
        self.data["virtual_display_presets"] = [p for p in presets if p.get("value") != value]
        self.save()

    def is_scrcpy_installed(self) -> bool:
        """Check whether scrcpy.exe and adb.exe binaries exist and are runnable."""
        bin_dir = self.get_scrcpy_bin_dir()
        return (bin_dir / "scrcpy.exe").exists() and (bin_dir / "adb.exe").exists()

    def get_scrcpy_bin_dir(self) -> Path:
        project_root = get_project_root()
        data_dir = get_data_dir()
        user_scrcpy_dir = data_dir / "scrcpy"
        bundled_scrcpy_dir = project_root / "scrcpy"

        custom_path = self.data.get("scrcpy_path", "")
        if custom_path and Path(custom_path).exists() and (Path(custom_path) / "scrcpy.exe").exists():
            custom_resolved = Path(custom_path).resolve()
            # Prefer user-updated scrcpy in data_dir over the read-only default bundled copy
            if (
                custom_resolved == bundled_scrcpy_dir.resolve()
                and user_scrcpy_dir.resolve() != bundled_scrcpy_dir.resolve()
                and (user_scrcpy_dir / "scrcpy.exe").exists()
            ):
                return user_scrcpy_dir
            return Path(custom_path)

        # 1. Prefer user-local scrcpy folder (e.g. %LOCALAPPDATA%\Scrcpy Studio\scrcpy)
        if user_scrcpy_dir.exists() and (user_scrcpy_dir / "scrcpy.exe").exists():
            return user_scrcpy_dir

        # 2. Look for bundled scrcpy folder next to executable or project root
        if bundled_scrcpy_dir.exists() and (bundled_scrcpy_dir / "scrcpy.exe").exists():
            return bundled_scrcpy_dir

        # 3. Look for any bundled scrcpy-win64-* directory
        candidates = sorted(project_root.glob("scrcpy-win64-*"), reverse=True)
        if candidates and candidates[0].is_dir() and (candidates[0] / "scrcpy.exe").exists():
            return candidates[0]

        # Default destination for downloads
        return user_scrcpy_dir

    def get_writable_scrcpy_dir(self) -> Path:
        """Return a writable target directory for Scrcpy binary downloads/updates."""
        project_root = get_project_root()
        if not _is_installed_in_protected_dir(project_root) and _is_dir_writable(project_root):
            current = self.get_scrcpy_bin_dir()
            if not _is_installed_in_protected_dir(current) and _is_dir_writable(current):
                return current
            return project_root / "scrcpy"
        return get_data_dir() / "scrcpy"

    _cached_scrcpy_version: Optional[str] = None

    def get_scrcpy_version(self, force_refresh: bool = False) -> str:
        """Query real Scrcpy version directly from the scrcpy.exe binary (cached in memory for instantaneous lookup)."""
        if not force_refresh and self._cached_scrcpy_version:
            return self._cached_scrcpy_version

        bin_dir = self.get_scrcpy_bin_dir()
        scrcpy_exe = bin_dir / "scrcpy.exe"
        if scrcpy_exe.exists():
            try:
                creationflags = 0
                startupinfo = None
                if os.name == "nt":
                    startupinfo = subprocess.STARTUPINFO()
                    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startupinfo.wShowWindow = 0
                    creationflags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                r = subprocess.run(
                    [str(scrcpy_exe), "--version"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=2,
                    startupinfo=startupinfo,
                    creationflags=creationflags,
                )
                m = re.search(r"scrcpy\s+([0-9\.]+)", r.stdout, re.IGNORECASE)
                if m:
                    self._cached_scrcpy_version = f"v{m.group(1)}"
                    return self._cached_scrcpy_version
            except Exception:
                pass

            m_dir = re.search(r"v([0-9\.]+)", bin_dir.name)
            if m_dir:
                self._cached_scrcpy_version = f"v{m_dir.group(1)}"
                return self._cached_scrcpy_version
            self._cached_scrcpy_version = "Unknown"
            return "Unknown"

        return "Not Downloaded"
