from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, QThread, Signal

from core.adb_manager import AdbManager


class FileTransferWorker(QThread):
    """Background worker for installing APKs or pushing files without freezing the GUI."""

    progress = Signal(str)  # status message
    finished = Signal(bool, str)  # success, message

    def __init__(self, adb: AdbManager, serial: str, file_path: str, is_apk: bool = False, remote_dir: str = "/sdcard/Download/", parent=None):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.file_path = file_path
        self.is_apk = is_apk
        self.remote_dir = remote_dir

    def run(self):
        p = Path(self.file_path)
        if not p.exists():
            self.finished.emit(False, f"File does not exist: {self.file_path}")
            return

        if self.is_apk or p.suffix.lower() == ".apk":
            self.progress.emit(f"Installing {p.name} on {self.serial}...")
            ok, msg = self.adb.install_apk(self.serial, self.file_path)
            if ok:
                self.finished.emit(True, f"Successfully installed {p.name}")
            else:
                self.finished.emit(False, f"Installation failed: {msg}")
        else:
            self.progress.emit(f"Pushing {p.name} to {self.remote_dir}...")
            ok, msg = self.adb.push_file(self.serial, self.file_path, self.remote_dir)
            if ok:
                self.finished.emit(True, f"Successfully pushed {p.name} to {self.remote_dir}")
            else:
                self.finished.emit(False, f"File push failed: {msg}")


class DirListWorker(QThread):
    """Background worker to list an Android device directory without blocking the GUI."""

    loaded = Signal(str, list, str)  # (remote_path, entries, error_msg)

    def __init__(self, adb: AdbManager, serial: str, remote_path: str, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.remote_path = remote_path

    def run(self):
        try:
            ok, entries, err = self.adb.list_remote_dir(self.serial, self.remote_path)
            if ok:
                self.loaded.emit(self.remote_path, entries, "")
            else:
                self.loaded.emit(self.remote_path, [], err or "Failed to list directory")
        except Exception as e:
            self.loaded.emit(self.remote_path, [], str(e))


class BatchTransferWorker(QThread):
    """Background worker for uploading or downloading multiple files with progress."""

    progress_updated = Signal(int, int, str)  # (completed, total, status_text)
    finished = Signal(bool, str)  # (success, summary_message)

    def __init__(
        self,
        adb: AdbManager,
        serial: str,
        mode: str,
        sources: List[str],
        destination: str,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.mode = mode  # "upload" or "download"
        self.sources = list(sources)
        self.destination = destination

    def run(self):
        total = len(self.sources)
        if total == 0:
            self.finished.emit(False, "No files selected.")
            return

        ok_count = 0
        errors: List[str] = []

        for idx, src in enumerate(self.sources, start=1):
            name = Path(src).name if self.mode == "upload" else src.rstrip("/").split("/")[-1]
            action = "Uploading" if self.mode == "upload" else "Downloading"
            self.progress_updated.emit(idx - 1, total, f"{action} {name} ({idx}/{total})...")

            if self.mode == "upload":
                dest_dir = self.destination.rstrip("/") + "/"
                ok, msg = self.adb.push_file(self.serial, src, dest_dir)
            else:
                ok, msg = self.adb.pull_file(self.serial, src, self.destination)

            if ok:
                ok_count += 1
            else:
                errors.append(f"{name}: {msg or 'failed'}")
            self.progress_updated.emit(idx, total, f"Processed {idx}/{total}")

        verb = "Uploaded" if self.mode == "upload" else "Downloaded"
        if ok_count == total:
            self.finished.emit(True, f"{verb} {ok_count} item(s) successfully.")
        elif ok_count > 0:
            self.finished.emit(False, f"{verb} {ok_count}/{total} item(s). Errors: {'; '.join(errors[:2])}")
        else:
            self.finished.emit(False, f"Transfer failed: {'; '.join(errors[:2])}")
