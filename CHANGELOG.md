# Changelog

All notable changes to **Scrcpy Studio** are documented in this file.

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
