# ⚡ Scrcpy Studio

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/GUI-PySide6%20%2F%20Qt6-41CD52?logo=qt&logoColor=white)](https://pypi.org/project/PySide6/)
[![Scrcpy](https://img.shields.io/badge/Scrcpy-v5.0+-blue?logo=android)](https://github.com/Genymobile/scrcpy)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?logo=windows&logoColor=white)](https://microsoft.com/windows)
[![License](https://img.shields.io/badge/License-Apache%202.0-orange)](LICENSE.txt)

**Scrcpy Studio** is a modern, high-performance desktop GUI manager for [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy) and Android Debug Bridge (ADB), designed for power users, developers, and multi-app multitasking on Windows.

---

## ✨ Features & Highlights

### 🔀 1. Universal 1-Click "Move to PC" Live App Migration
* **Bypass Virtual Display Authentication Barriers**: Log in to banking or biometric-protected apps on your physical phone, then click **`🔀 Move to PC`** to instantly migrate the active authenticated task into a standalone PC Virtual Display window without restarting or re-authenticating.
* **Auto-Detect Focused App**: Zero configuration required—Scrcpy Studio automatically inspects the phone's physical screen (Display 0), resolves the running activity, and routes it to your PC.
* **Smart Multi-Window Isolation**: Each transferred app automatically claims its own dedicated Virtual Display window (`#180`, `#181`, `#182`) side-by-side on your desktop without collisions.

### 🪟 2. Independent Virtual Displays & PC Window Geometry
* **Dedicated Standalone Windows**: Launch any installed Android app in an independent virtual display window (`--new-display=...`) with custom PC window dimensions (`--window-width`, `--window-height`) without interrupting the physical phone screen.
* **Android 17 (API 37) + Scrcpy v5.1 Compatibility**: Automatically enforces `--no-vd-system-decorations` on Android 17+ virtual displays so `VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY` (`canHostTasks`) stays active instead of cloning Display 0.
* **Resolution & DPI Presets**: Pre-configured and customizable display profiles (`1080x2316`, `1080x1920`, `1920x1080 DeX`, etc.).

### 🧲 3. Magnetic Companion Toolbar (QtScrcpy Style)
* **Floating Window Attachment**: Frameless companion toolbar that magnetically tracks and attaches flush to the outer edge of any active Scrcpy mirror or Virtual Display window.
* **Natural Win32 Z-Order**: Bound via `GWLP_HWNDPARENT` so the toolbar naturally matches Scrcpy's exact Z-order and never hovers over other desktop applications.
* **High-DPI Vector Navigation Icons**: Crisp SVG icons for **Recents** (`lsicon:menu-endways-filled`), **Home** (`akar-icons:square`), and **Back** (`akar-icons:chevron-left`).
* **Smooth Fade-In Tooltips**: 1.0s hover delay with smooth cubic opacity fade-in transition next to each button.
* **1-Click Controls**: Screen on/off, smart encrypted PIN unlock, wake, power, instant clipboard screenshots, volume, **rotate screen** (`Alt+R`), **always-on-top pin toggle**, **left/right edge docking**, app pull, and collapsible handle.

### ⭐ 4. Favorite Apps Dock & Live Icon Extraction
* **Authentic App Logos**: Dual-engine extractor pulls launcher icons directly from device APKs via ADB (`exec-out unzip`) with HD Google Play Store metadata fallback.
* **Batch ADB Scraper**: Multi-threaded parallel icon scraper extracts all installed app icons in seconds without installing any helper APKs on the phone.
* **Provenances & Tooltips**: Inspect exact icon origins (`📱 Device APK` vs `🌐 Online HD`) and force re-extraction anytime.

### 💡 5. Native Scrcpy Screen Power Controls
* **Live Display Mode Control**: Turn off your phone's physical display via native Scrcpy live shortcuts (<kbd>Alt</kbd> + <kbd>O</kbd> / `POWER_MODE_OFF`) so nobody can see your phone screen while you continue mirroring and multitasking from PC.
* **Wake On Demand**: Instantly restore the physical screen (<kbd>Alt</kbd> + <kbd>Shift</kbd> + <kbd>O</kbd>) directly from the Quick Actions dock.

### 🌐 6. Intelligent Network & Device Detection
* **Real Network Interface Inspection**: Accurately differentiates between **`🌐 LAN`** (Wired Ethernet `eth0`, e.g. Android TV), **`📶 WiFi`** (`wlan0`), and **`🔌 USB`**, including Android 11+ mDNS TLS wireless debugging.
* **Hardware Serial Profile Persistence**: All custom settings, presets, and friendly aliases are strictly tied to permanent hardware serials (`ro.serialno`), preventing lost configurations across IP/port changes.
* **Subnet & mDNS Network Scanner**: High-speed parallel priority + mDNS discovery and 250ms subnet sweeps across `/24` or `/22` networks.
* **1-Click USB to Wireless (`📡 TCP 5555`)**: Switch any USB-connected device to wireless ADB port `5555` and auto-connect over Wi-Fi/LAN in one click so you can unplug USB immediately.
* **Persistent Pinned Devices & Background Auto-Reconnect**: Pin frequently used USB/Wi-Fi/LAN devices with permanent offline badge memory, startup reconnect, and a quiet 15-second background reconnect loop (`_bg_reconnect_timer`) that automatically reconnects offline pinned wireless endpoints without duplicate workers.

### ↕️ 7. Dynamic Device Cards Ordering & Reordering
* **In-Place Reordering Controls**: Move connected and pinned device cards up or down instantly using dedicated `▲` / `▼` header buttons or right-click context menu actions (`⬆️ Move Up in List`, `⬇️ Move Down in List`).
* **Boundary-Aware State**: Quick reorder buttons dynamically enable and disable at the top and bottom of the device list.
* **Permanent Hardware Serial Ordering**: Custom order is stored in `config.json` under `device_order` prioritizing permanent hardware serials (`ro.serialno`), ensuring devices retain their user-configured order across wireless IP and port changes.
* **Automatic Pinned Synchronization**: Relative order of pinned devices automatically stays in lockstep with the custom device ordering.

### 📐 8. Spacious Geometry & Window Size/Position Memory
* **Generous Default Dimensions**: Default launch size set to `1380×900` with automatic screen boundary safety clamping for high-DPI scaling and compact laptop displays.
* **Uncramped Device Scroll Area**: Maximum scroll height expanded from 360px to 520px, displaying up to 4 devices simultaneously with zero unnecessary vertical scrollbars.
* **Window State & Position Persistence**: Automatically records user-resized window width, height, `(x, y)` screen position (validated across multi-monitor setups), and maximized state in `config.json` with debounced saving and restores them upon restart.
* **Monitor Sleep / High-DPI Recovery**: Hooks Qt screen/DPI change signals and Win32 display/power messages (`WM_DISPLAYCHANGE`, `WM_DPICHANGED`, `WM_WTSSESSION_CHANGE`, `WM_POWERBROADCAST`) to rebuild Qt's `QBackingStore` cleanly after monitor deep sleep—eliminating small-UI + white-fill redraw bugs without touching saved geometry.

### 🔔 9. Windows System Tray, Single-Instance Guard & Desktop Shortcuts
* **Single-Instance App Guard**: Launching Scrcpy Studio while already running in the tray or desktop automatically focuses and restores the existing window instead of opening duplicate instances.
* **Taskbar System Tray (`QSystemTrayIcon`)**: Minimizes to tray on close/minimize with background execution and independent `tray_notifications_enabled` toggle in Settings.
* **Simplified Tray Header & Quick Migration**: Displays clean device status (e.g. `📱 Samsung S25 Ultra`) with instant 1-click **`🔀 Move to PC (Active App)`** and screen mirroring.
* **Tray Quick-Launch**: Right-click the system tray icon to 1-click launch favorite apps directly into standalone virtual display windows without opening the main window.
* **1-Click Desktop Shortcuts (`.lnk`)**: Automatically converts app logos to `.ico` and creates desktop shortcuts on your Windows desktop.
* **Silent Background Startup**: Configurable `Start minimized to System Tray` preference in Settings.

### ⌨️ 10. System-Wide Global Hotkeys & In-App Shortcuts
* **Win32 Background Hotkeys**: Control your phone from anywhere with global shortcuts that work even when Scrcpy Studio is minimized to the system tray or gaming in another application:
  * <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>M</kbd>: **🚀 Mirror Phone Screen**
  * <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>P</kbd>: **🔀 Move to PC (Active App)**
  * <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>S</kbd>: **🪟 Show / Focus Scrcpy Studio**
* **Custom Keybinding Hub**: Record custom key combinations in **Settings** via interactive `QKeySequenceEdit` with real-time Win32 conflict detection and live tray menu hints.

### 🔄 11. Dual Interactive Badges & Auto-Updaters
* **Interactive Header Version Badges**: Clearly distinguishes between the **Scrcpy Studio Version** (`v1.0.14`) and the **Bundled Scrcpy Engine Version** (`Scrcpy v5.0`) with zero layout clutter. Badges dynamically transform into glowing update pills (`v1.0.13 ⬆ v1.0.14`, `Scrcpy v4.1 ⬆ v5.0`) when releases are available.
* **Scrcpy Studio Self-Updater**: Automatically checks the official Scrcpy Studio GitHub releases in the background (and every 3 hours), displays interactive header badges, and renders Markdown release notes from `CHANGELOG.md` inside the 1-click updater modal.
* **Scrcpy Binary Downloader**: Automatically checks for official [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy) 64-bit Windows releases and extracts runtime binaries directly to `scrcpy/` with zero manual setup.
* **Zero-Restart Scrcpy Upgrades & Seamless Reconnection**: Releases Windows file locks during runtime binary replacement by terminating background processes, instantly snapshots and re-establishes severed wireless ADB TCP links post-deployment, and refreshes child widgets with 0 required app restarts.

### 🔋 12. Smart PIN Unlock, Screen Timeout Safety & Clipboard Screenshots
* **Smart 1-Click Encrypted PIN Unlock (`🔓`)**: Optionally store a per-device lockscreen PIN/password encrypted with **Windows DPAPI** in **⚙️ Device Profile**. Clicking **`🔓 Unlock`** inspects `dumpsys window policy` and `dumpsys trust` first—waking only if already unlocked, swiping only for Extend Unlock / swipe screens, and sending encrypted PIN keyevents only when `deviceLocked=1`.
* **Optional Auto-Unlock on Mirror**: Enable **`🔓 Auto-unlock device when mirroring starts`** per device in **⚙️ Device Profile** to run smart unlock automatically when starting a mirror session (without waking the physical display if already unlocked).
* **Clickable Screen Timeout Selector (`⏱️`)**: Click the timeout badge on any device card to switch Android's screen sleep timeout (`15s`, `30s`, `1m`, `2m`, `5m`, `10m`, `30m`, or `24h Keep Awake`) on the fly.
* **24-Hour Timeout Boost**: Automatically extends phone screen timeout during mirroring sessions to prevent unwanted sleep and restores your original timeout when the last session closes.
* **1-Click Clipboard Screenshots**: Capturing a screenshot from Quick Actions or the Companion Toolbar copies the PNG straight to the Windows clipboard and saves a copy to `Pictures\Scrcpy_Screenshots`.
* **Flicker-Free Windows Subprocess Engine**: Uses `DETACHED_PROCESS` and asynchronous Qt worker threads to eliminate pseudo-console flashes and maintain 60 FPS smooth GUI performance.

### 📂 13. Two-Way Android File Explorer (`📂 Files` Tab)
* **Integrated Storage Browser**: Navigate `/sdcard`, `Download`, `DCIM/Camera`, `Pictures`, `Documents`, and `Music` with a **clickable breadcrumb bar** (`/ › sdcard › DCIM › Camera`), editable path bar, live folder filter, folder creation, `F2` rename, and clickable column sorting (`Name`, `Size`, `Modified`, `Type`, defaulting to **Modified — Newest First**).
* **Drag-and-Drop & Non-Blocking Batch Transfers**: Drag files/folders from Windows Explorer directly onto the tab to upload, use **`📁 Upload Folder`**, 1-click **`📥 Save to Downloads`** (saves directly to `~/Downloads`), and run async batch downloads and deletes (`BatchTransferWorker`) with a live progress bar.
* **Live Side Image Preview**: Collapsible **`🖼️ Preview`** pane debounces selection changes, decodes/downscales thumbnails off the UI thread (`PreviewLoadWorker`), displays pixel dimensions and metadata, and offers non-blocking **`👁️ Open`** and **`📋 Copy Image`** to clipboard.

### 🛡️ 14. Secure View (60 FPS Hardware H.264 `FLAG_SECURE` Viewer) & Biometric Detection
* **Zero-Setup `FLAG_SECURE` Viewer**: Bundled `core/assets/secureview.dex` (`21.8 KB`) runs via `adb exec-out app_process` (no root, no Shizuku, no APK installed) using Android 14–17+ `IWindowManager` capture APIs to display banking/2FA screens that turn black in Scrcpy.
* **Hardware `MediaCodec` H.264 Streaming**: Zero-copy `HardwareBuffer` → `lockHardwareCanvas()` → hardware H.264 (`SVH1`) decoded via PyAV (`av>=12.0.0`, zero `numpy` dependency) reaching **~60+ FPS** over Wi-Fi on Android 17, with automatic JPEG fallback (`SV01`) and quality presets (`540p/60`, `720p/30`, `720p/60`, `1080p/30`).
* **Interactive Touch & Controls**: Click → `tap`, drag → `swipe`, mouse wheel → scroll, plus **Back**, **Home**, **Recents**, **📸 Copy Screenshot**, and 1-click launch buttons in **Quick Actions** and the **Companion Toolbar**.
* **Live Fingerprint Prompt Detection**: Background `dumpsys biometric` polling detects active fingerprint/biometric requests, logs & notifies the user, displays a live amber banner inside **Secure View**, automatically turns the physical phone screen **ON** when *Turn Phone Screen Off* is enabled, and turns it back **OFF** 500 ms after authentication completes.

---

## 🚀 Getting Started

### 1. Requirements
* Windows 10 / 11 (64-bit)
* Python 3.10+ (Python 3.13 recommended)

### 2. Quick Start
```bash
# Clone the repository
git clone https://github.com/ahmaddxb/Scrcpy-Studio.git
cd Scrcpy-Studio

# Install Python dependencies
pip install -r requirements.txt

# Launch application
python app.py
```
*Or simply double-click **`run.bat`**.*

### 3. Build Standalone Portable Executable (`.exe`)
To compile a single portable `.exe` bundle:
```bash
python scripts/build_exe.py
```
*Outputs a standalone **`dist/ScrcpyStudio.exe`** ready to run anywhere without Python installed.*

### 4. Build Windows Installer (Inno Setup 6) & Quick Local Swap
To compile a full Windows Setup installer (`dist/ScrcpyStudio-Setup-vX.Y.Z.exe`) that installs to `C:\Program Files\Scrcpy Studio` (with user data stored in `%LOCALAPPDATA%\Scrcpy Studio`):
```bash
python scripts/build_installer.py
```
*Or double-click **`scripts/build_installer.bat`**.*

To quickly rebuild `dist/ScrcpyStudio.exe` and swap it directly into your `C:\Program Files\Scrcpy Studio` installation:
```bash
python scripts/quick_update.py
```
*Or double-click **`scripts/quick_update.bat`**.*

---

## 📁 Project Architecture

```
z:/Github/Scrcpy-UI/
├── app.py                      # Main application entry point & theme initialization
├── run.bat                     # 1-click launcher batch script
├── backup.bat / backup.py      # Timestamped project backup utility
├── requirements.txt            # Python dependencies (PySide6)
├── TODO.md                     # Roadmap and completed feature checklist
├── AGENTS.md                   # AI developer blueprint & codebase context
│
├── scrcpy/                     # Official Scrcpy & ADB Windows runtime
│   ├── scrcpy.exe              # Scrcpy client binary
│   ├── adb.exe                 # Android Debug Bridge binary
│   └── scrcpy-server           # Android server JAR
│
├── installer/                  # Windows installer configuration
│   └── ScrcpyStudio.iss        # Inno Setup 6 installer script (Program Files + user data isolation)
│
├── scripts/                    # Local build, installer, backup & swap helpers
│   ├── build_exe.py / .bat     # PyInstaller single-file .exe builder
│   ├── build_installer.py/.bat # Inno Setup installer builder
│   └── quick_update.py / .bat  # Quick rebuild & UAC-aware swap into Program Files
│
├── data/                       # Application cache & user persistence (or %LOCALAPPDATA%\Scrcpy Studio)
│   ├── config.json             # Presets, pinned devices & favorite apps
│   └── icons/                  # High-density cached icon assets & manifest
│
├── core/                       # Backend controllers & background workers
│   ├── adb_manager.py          # ADB execution interface, AdbDevice dataclass & workers
│   ├── network_scanner.py      # Enterprise CIDR subnet sweep & Priority Phase 0 probe
│   ├── config_manager.py       # Thread-safe JSON config manager & writable data dir resolver
│   ├── file_manager.py         # Async directory listing & batch upload/download workers
│   ├── process_manager.py      # Scrcpy supervisor & screen timeout ref-counter
│   ├── icon_manager.py         # Dual-engine on-device & web icon scraper
│   ├── hotkey_manager.py       # Win32 RegisterHotKey & native event filter
│   ├── scrcpy_updater.py       # GitHub release checker & binary downloader
│   ├── app_updater.py          # Scrcpy Studio in-app self-updater engine (UAC-aware)
│   └── shortcut_manager.py     # Windows .lnk shortcut generator with ICO converter
│
└── ui/                         # Presentation layer (PySide6 Qt6 widgets)
    ├── main_window.py          # Main dashboard, top header & system tray
    └── components/
        ├── companion_bar.py    # Magnetic floating companion toolbar (QtScrcpy style)
        ├── device_card.py      # Device tile (battery %, timeout selector, TCP 5555, state badges)
        ├── favorites_bar.py    # Favorite apps dock with dynamic scroll grid
        ├── app_launcher.py     # Package manager & virtual display presets
        ├── file_explorer.py    # Two-way Android file explorer tab
        ├── stream_panel.py     # Scrcpy parameters (bitrate, fps, encoders)
        ├── command_injector.py # Keystroke simulator & custom shell CLI
        ├── settings_panel.py   # Settings hub, Windows startup, notifications & global hotkeys
        ├── scrcpy_updater_dialog.py # Official Scrcpy binary manager dialog
        ├── app_updater_dialog.py    # Scrcpy Studio self-updater modal
        ├── device_profile_dialog.py # Per-device custom profiles & hardware serials
        ├── drop_zone.py        # Drag-and-drop APK installer & file pusher
        └── log_viewer.py       # Real-time color-coded diagnostics terminal
```

---

## 📄 License
Distributed under the Apache License 2.0. See [`LICENSE.txt`](LICENSE.txt) for more information.
