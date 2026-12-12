import hashlib
import tempfile
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QImage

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
        self.mode = mode  # "upload", "download", or "delete"
        self.sources = list(sources)
        self.destination = destination

    def run(self):
        total = len(self.sources)
        if total == 0:
            self.finished.emit(False, "No files selected.")
            return

        ok_count = 0
        errors: List[str] = []
        action_labels = {"upload": "Uploading", "download": "Downloading", "delete": "Deleting"}
        verb_labels = {"upload": "Uploaded", "download": "Downloaded", "delete": "Deleted"}
        action = action_labels.get(self.mode, "Processing")
        verb = verb_labels.get(self.mode, "Processed")

        for idx, src in enumerate(self.sources, start=1):
            name = Path(src).name if self.mode == "upload" else src.rstrip("/").split("/")[-1]
            self.progress_updated.emit(idx - 1, total, f"{action} {name} ({idx}/{total})...")

            if self.mode == "upload":
                dest_dir = self.destination.rstrip("/") + "/"
                ok, msg = self.adb.push_file(self.serial, src, dest_dir)
            elif self.mode == "delete":
                ok, msg = self.adb.delete_remote_path(self.serial, src)
            else:
                ok, msg = self.adb.pull_file(self.serial, src, self.destination)

            if ok:
                ok_count += 1
            else:
                errors.append(f"{name}: {msg or 'failed'}")
            self.progress_updated.emit(idx, total, f"Processed {idx}/{total}")

        if ok_count == total:
            self.finished.emit(True, f"{verb} {ok_count} item(s) successfully.")
        elif ok_count > 0:
            self.finished.emit(False, f"{verb} {ok_count}/{total} item(s). Errors: {'; '.join(errors[:2])}")
        else:
            self.finished.emit(False, f"Operation failed: {'; '.join(errors[:2])}")


class PreviewLoadWorker(QThread):
    """Background worker to pull and downscale a remote image off the UI thread."""

    preview_ready = Signal(str, str, object, int, int, str)  # (remote_path, local_path, scaled_qimage, orig_w, orig_h, error_msg)

    def __init__(
        self,
        adb: AdbManager,
        serial: str,
        remote_path: str,
        size: int = 0,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.remote_path = remote_path
        self.size = size

    def _emit_image(self, local_file: Path):
        img = QImage(str(local_file))
        if img.isNull():
            self.preview_ready.emit(self.remote_path, str(local_file), None, 0, 0, "Could not decode image")
            return
        orig_w, orig_h = img.width(), img.height()
        scaled = img.scaled(480, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation) if (orig_w > 480 or orig_h > 480) else img
        self.preview_ready.emit(self.remote_path, str(local_file), scaled, orig_w, orig_h, "")

    def run(self):
        try:
            cache_dir = Path(tempfile.gettempdir()) / "scrcpy_studio_preview"
            cache_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha1(f"{self.serial}:{self.remote_path}".encode("utf-8")).hexdigest()[:10]
            filename = self.remote_path.rstrip("/").split("/")[-1] or "preview"
            local_file = cache_dir / f"{digest}_{filename}"

            if local_file.exists() and self.size > 0 and local_file.stat().st_size == self.size:
                self._emit_image(local_file)
                return

            ok, msg = self.adb.pull_file(self.serial, self.remote_path, str(local_file))
            if ok and local_file.exists():
                self._emit_image(local_file)
            else:
                self.preview_ready.emit(self.remote_path, "", None, 0, 0, msg or "Failed to load preview")
        except Exception as e:
            self.preview_ready.emit(self.remote_path, "", None, 0, 0, str(e))
