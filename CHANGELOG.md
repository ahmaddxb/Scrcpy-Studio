# Changelog

All notable changes to **Scrcpy Studio** are documented in this file.

## [v1.0.27] - 2027-01-01

### Fixed
- **Secure View Low-Latency H.264 Decoding**: Switched PyAV's `CodecContext.thread_type` from `"AUTO"` (which enabled frame-level threading buffering 4–12 frames) to `"SLICE"` with `{"flags": "low_delay", "flags2": "fast"}` in `ui/components/secure_view_window.py`, eliminating ~150–400 ms of artificial decoder lag while maintaining **60+ FPS**.
- **Secure View JPEG Fallback Quality Guard**: Prevented H.264 bitrate integers (e.g., `10` Mbps) from being passed as JPEG quality (`10%`) when falling back to JPEG mode if PyAV is unavailable—now defaults to crisp `85%` quality and shows `Streaming (JPEG · no PyAV)` with the import error tooltip.

## [v1.0.26] - 2027-01-01

### Changed
- **Android 13+ Non-Deprecated `Parcel.readParcelable` API**: Updated `readScreenCaptureResult()` in `core/assets/SecureCapture.java` to call `readParcelable(ClassLoader, Class)` and recompiled `core/assets/secureview.dex` with zero `-Xlint:deprecation` warnings.

## [v1.0.25] - 2027-01-01

### Fixed
- **Secure View Video & Control Dual-Channel Fix**: Replaced `adb shell -T` (which corrupted binary H.264 bytes) and unidirectional `adb exec-out` `stdin` (which dropped touch/key input) with a dedicated dual-channel transport matching Scrcpy's architecture: bit-exact `adb exec-out` for **60+ FPS H.264 video** and `adb forward` → `LocalServerSocket` (`scrcpy_sv_<displayId>`) with `TCP_NODELAY` for instant zero-latency clicks, drags, scrolls, typing, and **`Ctrl+V`** paste (`core/assets/SecureCapture.java` → `secureview.dex` + `ui/components/secure_view_window.py`). Cleans up forwarded ports automatically on close.

## [v1.0.24] - 2027-01-01

### Added
- **Wireless ADB Pairing by QR Code**: Added a **`📷 QR Pairing`** tab in `WirelessDialog` (`ui/components/wireless_dialog.py`, `qrcode>=7.4`) rendering standard Android 11+ `WIFI:T:ADB` QR codes via `QPainter`, polling `adb mdns services` off-thread, and automatically pairing and connecting once scanned.
- **1-Click Desktop / DeX Mode Launcher (`🖥️ DeX`)**: Added a **`🖥️ DeX`** button in Quick Actions launching `1920x1080/240` landscape virtual displays (`--window-width 1280 --window-height 720`) with `allow_dex_decorations=True` (omits `--vd-desktop-mode` and `--no-vd-system-decorations` even on Android 17+).
- **Graphics Renderer, Buffer, Encoders & View-Only Mode**: Added `--render-driver`, `--video-buffer`, `--video-encoder`, `--audio-encoder`, and **`👁️ View-Only Mode (--no-control)`** controls under **⚙️ Special Modes** (`ui/components/stream_panel.py`, `core/process_manager.py`).
- **Live Scrcpy CLI Preview + Copy / Export `.bat`**: Added a live monospace command preview bar above the Launch button with 1-click **`📋 Copy`** and **`💾 .bat`** export buttons.
- **Zero-Latency Input Injection in Secure View**: Upgraded `core/assets/SecureCapture.java` → `secureview.dex` (`25.8 KB`) with a persistent `stdin` command thread injecting `tap`, `swipe`, `key`, and Base64 `text` directly via `InputManager.injectInputEvent()`, enabling instant touch, drag, keyboard typing, and **`Ctrl+V`** clipboard paste inside `SecureViewWindow`.
- **Auto-Detect `FLAG_SECURE` Screens**: Added `AdbManager.is_secure_window_active()` checking the `0x2000` (`FLAG_SECURE`) hex bitmask on the focused window from `dumpsys window displays` + `dumpsys window windows`, with a **`🛡️ Auto-open Secure View`** toggle in **Settings** (`auto_open_secure_view`).
- **Phone Notification Mirroring (No Phone App Required)**: Added `AdbManager.get_active_notifications()` (`dumpsys notification --noredact`) with optional 5-second background polling (`notification_mirror_enabled` toggle in **Settings**) forwarding new phone notifications to Windows toasts and the **Logs** tab.
- **Live Device Health & Stats Strip**: Added `AdbManager.get_device_health()` displaying battery temperature (`°C`), RAM usage (`%`), and Wi-Fi link speed (`Mbps`) directly on `DeviceCard`.

### Fixed
- **Companion Toolbar Navigation on Virtual / DeX Displays**: Updated `CompanionToolBar._send_key()` (`ui/components/companion_bar.py`) to pass `-d <displayId>` when targeting a virtual display, so **Recents**, **Home**, and **Back** control the DeX / virtual display window instead of Display 0.

## [v1.0.23] - 2027-01-01

### Added
- **Secure View — 60 FPS Hardware H.264 `FLAG_SECURE` Viewer**: Added a zero-root, zero-Shizuku, zero-APK viewer (`core/assets/SecureCapture.java` → `core/assets/secureview.dex` `21.8 KB` + `ui/components/secure_view_window.py`) that uses Android 14–17+ `IWindowManager` capture APIs over `adb exec-out app_process` to display apps that go black in Scrcpy (such as banking/2FA screens). Streams zero-copy `HardwareBuffer` → `lockHardwareCanvas` → hardware **`MediaCodec` H.264 (`SVH1`)** decoded via PyAV (`av>=12.0.0`, zero `numpy` dependency) reaching **60+ FPS** over Wi-Fi on Android 17, with automatic JPEG fallback (`SV01`), quality/FPS presets (`540p/60`, `720p/30`, `720p/60`, `1080p/30`), interactive touch/drag/scroll forwarding, clipboard screenshots, and 1-click **`🛡️ Secure View`** buttons in **Quick Actions** and the **Companion Toolbar**.
- **Live Fingerprint / Biometric Prompt Detection**: Added `AdbManager.get_biometric_prompt_state()` (`dumpsys biometric`) and 2-second off-thread polling (`_biometric_timer` in `ui/main_window.py`) while mirroring or Secure View is active. Logs and notifies on active fingerprint requests, displays a live amber banner inside **Secure View**, automatically turns the physical phone screen **ON** (`Alt+Shift+O`) when *Turn Phone Screen Off* is enabled, and turns it back **OFF** (`Alt+O`) 500 ms after authentication completes.

### Fixed
- **Secure View PyInstaller Compatibility & Error Reporting**: Replaced `frame.to_ndarray()` with `frame.reformat(format="rgb24")` + `planes[0]` so H.264 decoding has zero `numpy` dependency inside packaged executables, added real exception reporting in `SecureViewStreamWorker.run()`, and added `av>=12.0.0` to `requirements.txt`.

## [v1.0.22] - 2026-12-28

### Fixed
- **Silent Monitor Wake / High-DPI Desync Watchdog**: Added a lightweight 2-second Qt/Win32 sync watchdog (`_dpi_sync_timer` → `_check_display_dpi_sync()` in `ui/main_window.py`) comparing Win32 `GetClientRect(hwnd)` and `GetDpiForWindow(hwnd) / 96.0` against Qt's scaled size and `devicePixelRatioF()`, so post-sleep white-fill / 80%-scaled UI glitches recover automatically within 2 seconds even when Windows drops wake messages.
- **Expanded Display Wake Listeners & Accurate DPR Logging**: Added `screen.availableGeometryChanged`, `WM_SETTINGCHANGE` (`0x001A`), and `WM_DEVICECHANGE` (`0x0219`) listeners, stopped `_dpi_sync_timer` cleanly on quit, and changed recovery log DPR formatting from `:.2g` to `:.2f` so `1.25x` displays accurately instead of `1.2x`.

## [v1.0.21] - 2026-12-26

### Added
- **Background Auto-Reconnect for Pinned Wireless Devices**: Added a periodic 15-second background reconnect timer (`_bg_reconnect_timer` in `ui/main_window.py`) that silently reconnects offline pinned wireless endpoints without overlapping workers or noisy logs. Upgraded `AutoReconnectWorker` to emit the count of reconnected devices and skip endpoints whose hardware serial is already connected wirelessly.
- **File Explorer Breadcrumb Bar & Quick Download**: Added a clickable path breadcrumb bar (`_update_breadcrumbs()` in `ui/components/file_explorer.py`) for 1-click navigation to parent directories (e.g., `/ › sdcard › DCIM › Camera`), plus a **`📥 Save to Downloads`** button and context menu action (`_quick_download_selected()`) that saves selected items directly to `~/Downloads`.
- **Companion Toolbar Upgrades**: Added **`🔄 Rotate Screen`** (Scrcpy `Alt+R` via `send_scrcpy_shortcut(..., "rotate")` in `core/process_manager.py`), **`📌 Always On Top`** checkable toggle (Win32 `HWND_TOPMOST` synced with the target Scrcpy window), and **`⇄ Switch Dock Side`** (left/right edge docking persisted in `config.json` as `companion_dock_side` with automatic collapse arrow flipping) to `ui/components/companion_bar.py`.

## [v1.0.20] - 2026-12-26

### Fixed
- **Monitor Sleep / High-DPI White-Fill Rendering Bug**: Added a display-wake and High-DPI backing-store recovery handler in `ui/main_window.py` (`_setup_display_recovery`, `_perform_display_recovery`, `nativeEvent`) that hooks Qt screen/DPI signals (`screenAdded`, `primaryScreenChanged`, `screenChanged`, `logicalDotsPerInchChanged`, `geometryChanged`) and Win32 display/power messages (`WM_DISPLAYCHANGE`, `WM_DPICHANGED`, `WM_WTSSESSION_CHANGE`, `WM_POWERBROADCAST`), forces a debounced Win32 frame redraw + 1 px resize nudge (without touching saved geometry) so Qt 6 rebuilds its `QBackingStore` cleanly after monitor deep sleep, sets a matching `#121318` dark window palette to avoid white flashes, and logs recovery events in the **Logs** tab.

## [v1.0.19] - 2026-12-12

### Added
- **Auto-Unlock on Mirror**: Added a per-device **`🔓 Auto-unlock device when mirroring starts`** option in **⚙️ Device Profile** (`auto_unlock_on_mirror` in `core/config_manager.py` & `ui/components/device_profile_dialog.py`), triggered asynchronously via `MainWindow._maybe_auto_unlock()` using `unlock_device_smart(..., wake_if_unlocked=False)` so already-unlocked phones are not woken unnecessarily.
- **Smart 1-Click Encrypted PIN / Password Unlock**: Added per-device lockscreen PIN/password storage encrypted with current-user Windows DPAPI (`protect_secret` / `unprotect_secret` in `core/config_manager.py`), configurable inside **⚙️ Device Profile** (`DeviceProfileDialog`) with an optional *Press Enter* toggle. `AdbManager.get_lock_state()` inspects `dumpsys window policy` and `dumpsys trust` so **`🔓 Unlock`** wakes only if already unlocked, swipes only for Extend Unlock / swipe screens, and re-verifies `deviceLocked=1` before sending numeric keyevents (`KEYCODE_0`–`KEYCODE_9` + optional `ENTER`).
- **File Explorer Clickable Column Sorting**: Click `Name`, `Size`, `Modified`, or `Type` headers to sort with true numeric byte size, chronological date order, folder-first grouping, and **Modified (Newest First)** as the default sort.

### Fixed
- **Android 17 (API 37) + Scrcpy v5.1 Virtual Display Cloning**: Added cached `get_android_sdk()` in `core/adb_manager.py` and automatically pass `--no-vd-system-decorations` for `--new-display` sessions on Android 17+ in `core/process_manager.py`, preventing scrcpy v5.1 (`#7055`) from creating `canHostTasks false` mirrored windows instead of independent virtual displays.
- **File Explorer UI Hangs (`Application Hang`)**: Moved multi-file deletes to async `BatchTransferWorker(mode="delete")`, added 250 ms selection preview debouncing, moved JPEG decoding/downscaling (`480×480`) off the GUI thread in `PreviewLoadWorker`, and launched PC file previews via background daemon threads.

## [v1.0.18] - 2026-12-09

### Added
- **File Explorer Side Image Preview Pane**: Added a collapsible **`🖼️ Preview`** panel in `ui/components/file_explorer.py` backed by `PreviewLoadWorker` that caches selected phone images, displays pixel dimensions and metadata, and provides **`👁️ Open`** and **`📋 Copy Image`** to clipboard.
- **File Explorer Folder Upload & Rename**: Added **`📁 Upload Folder`** and **`✏️ Rename` (`F2`)** (`adb.rename_remote_path()`).
- **Real Changelog Release Notes**: Updated `.github/workflows/build.yml` to extract matching sections from `CHANGELOG.md` into GitHub Releases, and added `_markdown_to_html()` in `AppUpdaterDialog` so release notes render cleanly with headings, bold labels, code pills, and bullet points.

### Improved
- **Faster Parallel Network Scanner**: Rebuilt `NetworkScannerWorker` (`core/network_scanner.py`) with lightweight `_get_connected_serials()` (`adb devices`), concurrent Phase 0 priority + mDNS probing, and a fast `250 ms` subnet sweep so `/24` scans finish without stalling at `0%`.
- **Wider Wireless ADB Dialog & Fixed Table Layout**: Expanded `WirelessDialog` (`ui/components/wireless_dialog.py`) to `780×560` so all 4 tabs fit without scroll arrows, fixed truncated IP/Status columns and clipped `Disconnect` buttons, and removed nested double borders from the Enterprise Wi-Fi tip banner.
- **Single CI Release Build**: Removed `branches: - main` from `.github/workflows/build.yml` `on.push` triggers so tag pushes no longer trigger duplicate workflow runs.

## [v1.0.17] - 2026-12-09

### Changed
- Maintenance release to verify in-app self-update, `%LOCALAPPDATA%\Scrcpy Studio` config preservation, and non-elevated restart behavior.

## [v1.0.16] - 2026-12-09

### Fixed
- Fixed in-app self-update in `C:\Program Files\Scrcpy Studio` resetting settings after UAC restart by always routing `Program Files` installs to `%LOCALAPPDATA%\Scrcpy Studio` (`_is_installed_in_protected_dir()`) even when elevated, and relaunching `ScrcpyStudio.exe` non-elevated via `explorer.exe`.

### Improved
- Synced `AppUpdaterDialog` check results (`update_checked` signal) immediately back to the top header version badge (`lbl_app_ver`).
- Added a 3-hour periodic background update check (`_app_update_timer`) with once-per-version toast deduplication.

## [v1.0.15] - 2026-12-09

### Added
- **Windows Installer (Inno Setup 6)**: Added `installer/ScrcpyStudio.iss` installing system-wide to `C:\Program Files\Scrcpy Studio` with automatic `%LOCALAPPDATA%\Scrcpy Studio` writable user-data separation (`get_data_dir()`), UAC-aware self-updates, and CI auto-bundling of the latest official Scrcpy runtime (`ScrcpyStudio-Setup-v1.0.15.exe`).
- **Two-Way Android File Explorer (`📂 Files` Tab)**: New `FileExplorerWidget` (`ui/components/file_explorer.py`) with quick-access shortcuts (`/sdcard`, `Download`, `DCIM/Camera`, `Pictures`, `Documents`, `Music`), path bar, live folder filter, drag-and-drop PC-to-Android upload, batch download/delete with progress bar, folder creation, right-click actions, and double-click PC file preview (`DirListWorker`, `BatchTransferWorker`).
- **1-Click USB to Wireless (`📡 TCP 5555`)**: Added a button and context menu action on USB device cards (`EnableTcpipWorker`) that detects the device's Wi-Fi/LAN IP (with `ip route` fallback), enables TCP/IP port `5555`, and auto-connects wirelessly so USB can be unplugged immediately.
- **Clickable Screen Timeout Menu (`⏱️`)**: Made the device card timeout badge a clickable dropdown (`15s`, `30s`, `1m`, `2m`, `5m`, `10m`, `30m`, `24h Keep Awake`) that updates Android `screen_off_timeout` directly.
- **1-Click Clipboard Screenshots**: Capturing a screenshot from Quick Actions or the Companion Toolbar now streams raw PNG bytes (`capture_screenshot_png()`), copies the image directly to the Windows clipboard, and saves to `Pictures\Scrcpy_Screenshots`.
- **Single-Instance App Guard**: Added `QLocalServer` / `QLocalSocket` IPC in `app.py` to focus and restore an already-running Scrcpy Studio instance instead of launching duplicate windows.
- **Granular Tray Notification Controls**: Added `tray_notifications_enabled` toggle in Settings (off by default) and unified all tray notifications through `MainWindow._notify()`.

### Changed
- Expanded default window size to `1380×900` and added `(x, y)` multi-monitor-validated position persistence with a 1-second debounced save (`_geom_save_timer`).
- Safeguarded `AppUpdateChecker` in `core/app_updater.py` to skip installer binaries (`setup`/`installer`) when selecting the portable `.exe` for in-app self-updates.

### Fixed
- Fixed `AdbManager.enable_tcpip()` success detection to match ADB's actual `"restarting in TCP mode port: 5555"` output.
