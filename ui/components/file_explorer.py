import os
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbManager
from core.config_manager import ConfigManager
from core.file_manager import BatchTransferWorker, DirListWorker


def _format_size(num_bytes: int) -> str:
    """Format byte size into human-readable string."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    for unit in ("KB", "MB", "GB", "TB"):
        num_bytes /= 1024.0
        if num_bytes < 1024.0:
            return f"{num_bytes:.1f} {unit}"
    return f"{num_bytes:.1f} PB"


class FileExplorerWidget(QWidget):
    """Two-way Android device file explorer supporting browsing, drag-and-drop upload, download, and preview."""

    status_message = Signal(str)

    QUICK_PATHS = [
        ("🏠 /sdcard", "/sdcard"),
        ("⬇️ Download", "/sdcard/Download"),
        ("📷 Camera", "/sdcard/DCIM/Camera"),
        ("🖼️ Pictures", "/sdcard/Pictures"),
        ("📄 Documents", "/sdcard/Documents"),
        ("🎵 Music", "/sdcard/Music"),
    ]

    def __init__(self, adb: AdbManager, config: Optional[ConfigManager] = None, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.config = config
        self.selected_serial: Optional[str] = None
        self.current_path: str = "/sdcard"
        self._entries: List[Dict] = []
        self._needs_refresh: bool = False
        self._list_worker: Optional[DirListWorker] = None
        self._transfer_worker: Optional[BatchTransferWorker] = None
        self._pending_preview_file: Optional[Path] = None

        self.setAcceptDrops(True)
        self._setup_ui()
        self.set_device(None)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # 1. Top Toolbar: Quick Shortcuts & Device Path
        top_card = QFrame()
        top_card.setStyleSheet("QFrame { background-color: #171922; border: 1px solid #2B303E; border-radius: 8px; }")
        top_layout = QVBoxLayout(top_card)
        top_layout.setContentsMargins(12, 10, 12, 10)
        top_layout.setSpacing(8)

        # Quick path buttons row
        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        lbl_quick = QLabel("Quick Places:")
        lbl_quick.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: bold; border: none;")
        quick_row.addWidget(lbl_quick)

        for label, remote_path in self.QUICK_PATHS:
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(26)
            btn.setStyleSheet(
                "QPushButton { background: #1E2230; color: #CBD5E1; border: 1px solid #2E3446; border-radius: 5px; padding: 2px 10px; font-size: 11px; }"
                "QPushButton:hover { border-color: #38BDF8; color: #FFFFFF; background: #262C3E; }"
            )
            btn.clicked.connect(lambda checked=False, p=remote_path: self.navigate_to(p))
            quick_row.addWidget(btn)

        quick_row.addStretch(1)
        self.lbl_device_hint = QLabel("No device selected")
        self.lbl_device_hint.setStyleSheet("color: #64748B; font-size: 11px; border: none;")
        quick_row.addWidget(self.lbl_device_hint)
        top_layout.addLayout(quick_row)

        # Navigation & search row
        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)

        self.btn_up = QPushButton("⬆️ Up")
        self.btn_up.setFixedHeight(30)
        self.btn_up.setCursor(Qt.PointingHandCursor)
        self.btn_up.setToolTip("Go to parent directory")
        self.btn_up.clicked.connect(self._go_up)
        nav_row.addWidget(self.btn_up)

        self.path_edit = QLineEdit(self.current_path)
        self.path_edit.setFixedHeight(30)
        self.path_edit.setPlaceholderText("/sdcard/...")
        self.path_edit.returnPressed.connect(lambda: self.navigate_to(self.path_edit.text().strip()))
        nav_row.addWidget(self.path_edit, 1)

        self.filter_edit = QLineEdit()
        self.filter_edit.setFixedHeight(30)
        self.filter_edit.setFixedWidth(210)
        self.filter_edit.setPlaceholderText("🔍 Filter current folder...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._render_entries)
        nav_row.addWidget(self.filter_edit)

        self.btn_refresh = QPushButton("🔄 Refresh")
        self.btn_refresh.setFixedHeight(30)
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refresh)
        nav_row.addWidget(self.btn_refresh)

        self.btn_mkdir = QPushButton("📁 New Folder")
        self.btn_mkdir.setFixedHeight(30)
        self.btn_mkdir.setCursor(Qt.PointingHandCursor)
        self.btn_mkdir.clicked.connect(self._create_folder)
        nav_row.addWidget(self.btn_mkdir)

        top_layout.addLayout(nav_row)

        # Transfer actions row
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.btn_upload = QPushButton("⬆️ Upload Files")
        self.btn_upload.setObjectName("primaryBtn")
        self.btn_upload.setFixedHeight(30)
        self.btn_upload.setCursor(Qt.PointingHandCursor)
        self.btn_upload.clicked.connect(self._upload_files_dialog)
        action_row.addWidget(self.btn_upload)

        self.btn_download = QPushButton("⬇️ Download Selected")
        self.btn_download.setFixedHeight(30)
        self.btn_download.setCursor(Qt.PointingHandCursor)
        self.btn_download.clicked.connect(self._download_selected)
        action_row.addWidget(self.btn_download)

        self.btn_delete = QPushButton("🗑️ Delete Selected")
        self.btn_delete.setFixedHeight(30)
        self.btn_delete.setCursor(Qt.PointingHandCursor)
        self.btn_delete.setStyleSheet(
            "QPushButton { color: #FCA5A5; border: 1px solid #7F1D1D; background: #450A0A66; border-radius: 5px; padding: 4px 12px; }"
            "QPushButton:hover { background: #7F1D1D; color: #FFFFFF; }"
            "QPushButton:disabled { color: #475569; border-color: #282C37; background: transparent; }"
        )
        self.btn_delete.clicked.connect(self._delete_selected)
        action_row.addWidget(self.btn_delete)

        action_row.addStretch(1)
        lbl_drop = QLabel("💡 Tip: Drag & drop PC files anywhere here to upload into the active folder")
        lbl_drop.setStyleSheet("color: #64748B; font-size: 11px; border: none;")
        action_row.addWidget(lbl_drop)
        top_layout.addLayout(action_row)

        layout.addWidget(top_card)

        # 2. File Table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Size", "Modified", "Type"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)

        self.table.setStyleSheet(
            "QTableWidget { background-color: #14161F; alternate-background-color: #181B26; "
            "border: 1px solid #2B303E; border-radius: 8px; color: #E2E8F0; font-size: 12px; }"
            "QTableWidget::item { padding: 6px 10px; }"
            "QTableWidget::item:selected { background-color: #1D4ED855; color: #FFFFFF; }"
            "QHeaderView::section { background-color: #1B1E29; color: #94A3B8; font-weight: bold; "
            "border: none; border-bottom: 1px solid #2B303E; padding: 8px 10px; }"
        )
        layout.addWidget(self.table, 1)

        # 3. Bottom Status & Progress Bar
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.lbl_status = QLabel("Connect and select a device to browse its files.")
        self.lbl_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        status_row.addWidget(self.lbl_status, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(220)
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setVisible(False)
        status_row.addWidget(self.progress_bar)
        layout.addLayout(status_row)

    def showEvent(self, event):
        super().showEvent(event)
        if self._needs_refresh and self.selected_serial:
            self.refresh()

    def set_device(self, serial: Optional[str]):
        changed = serial != self.selected_serial
        self.selected_serial = serial
        has_device = bool(serial)

        for w in (
            self.btn_up,
            self.path_edit,
            self.filter_edit,
            self.btn_refresh,
            self.btn_mkdir,
            self.btn_upload,
            self.btn_download,
            self.btn_delete,
            self.table,
        ):
            w.setEnabled(has_device)

        if not has_device:
            self.lbl_device_hint.setText("No device selected")
            self.lbl_status.setText("Connect and select a device to browse its files.")
            self._entries = []
            self.table.setRowCount(0)
            self._needs_refresh = False
            return

        self.lbl_device_hint.setText(f"Device: {serial}")
        if changed:
            self._needs_refresh = True
            if self.isVisible():
                self.refresh()

    def navigate_to(self, remote_path: str):
        if not self.selected_serial:
            return
        clean = (remote_path or "/sdcard").strip()
        if not clean.startswith("/"):
            clean = "/" + clean
        if clean != "/" and clean.endswith("/"):
            clean = clean.rstrip("/")
        self.current_path = clean
        self.path_edit.setText(clean)
        self.refresh()

    def _go_up(self):
        if self.current_path == "/":
            return
        parent = self.current_path.rsplit("/", 1)[0] or "/"
        self.navigate_to(parent)

    def refresh(self):
        if not self.selected_serial:
            return
        if self._list_worker and self._list_worker.isRunning():
            return

        self._needs_refresh = False
        self.lbl_status.setText(f"Loading {self.current_path}...")
        self.btn_refresh.setEnabled(False)

        self._list_worker = DirListWorker(self.adb, self.selected_serial, self.current_path, self)
        self._list_worker.loaded.connect(self._on_dir_loaded)
        self._list_worker.finished.connect(self._list_worker.deleteLater)
        self._list_worker.start()

    def _on_dir_loaded(self, remote_path: str, entries: List[Dict], error_msg: str):
        self._list_worker = None
        self.btn_refresh.setEnabled(bool(self.selected_serial))
        if error_msg:
            self._entries = []
            self.table.setRowCount(0)
            self.lbl_status.setText(f"Error loading {remote_path}: {error_msg}")
            self.status_message.emit(f"Failed to browse {remote_path}: {error_msg}")
            return

        self._entries = entries
        self._render_entries()

    def _render_entries(self):
        query = self.filter_edit.text().strip().lower()
        filtered = [e for e in self._entries if not query or query in e["name"].lower()]

        self.table.setRowCount(len(filtered))
        for row, entry in enumerate(filtered):
            icon = "📁" if entry["is_dir"] else "📄"
            name_item = QTableWidgetItem(f"{icon}  {entry['name']}")
            name_item.setData(Qt.UserRole, entry)

            size_text = "—" if entry["is_dir"] else _format_size(entry["size"])
            size_item = QTableWidgetItem(size_text)
            size_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

            date_item = QTableWidgetItem(entry.get("date", ""))
            kind_text = "Shortcut" if entry.get("is_link") else ("Folder" if entry["is_dir"] else "File")
            kind_item = QTableWidgetItem(kind_text)

            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, size_item)
            self.table.setItem(row, 2, date_item)
            self.table.setItem(row, 3, kind_item)

        self.lbl_status.setText(f"{len(filtered)} item(s) in {self.current_path}")

    def _get_selected_entries(self) -> List[Dict]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        entries = []
        for r in rows:
            item = self.table.item(r, 0)
            if item:
                data = item.data(Qt.UserRole)
                if data:
                    entries.append(data)
        return entries

    def _on_row_double_clicked(self, row: int, _col: int):
        item = self.table.item(row, 0)
        if not item:
            return
        entry = item.data(Qt.UserRole)
        if not entry:
            return
        if entry["is_dir"]:
            self.navigate_to(entry["path"])
        else:
            self._preview_file(entry)

    def _preview_file(self, entry: Dict):
        if not self.selected_serial:
            return
        preview_dir = Path(tempfile.gettempdir()) / "scrcpy_studio_preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        local_file = preview_dir / entry["name"]
        self._pending_preview_file = local_file
        self._start_transfer("download", [entry["path"]], str(local_file), open_after=True)

    def _upload_files_dialog(self):
        if not self.selected_serial:
            return
        files, _ = QFileDialog.getOpenFileNames(self, f"Upload Files to {self.current_path}")
        if files:
            self._start_transfer("upload", files, self.current_path)

    def _download_selected(self):
        if not self.selected_serial:
            return
        selected = self._get_selected_entries()
        if not selected:
            QMessageBox.information(self, "Download", "Select one or more files/folders to download.")
            return
        dest_dir = QFileDialog.getExistingDirectory(self, "Select Destination Folder on PC")
        if dest_dir:
            sources = [e["path"] for e in selected]
            self._start_transfer("download", sources, dest_dir)

    def _create_folder(self):
        if not self.selected_serial:
            return
        name, ok = QInputDialog.getText(self, "New Folder", f"Create folder inside {self.current_path}:")
        if not ok or not name.strip():
            return
        clean_name = name.strip().replace("/", "_")
        target = f"/{clean_name}" if self.current_path == "/" else f"{self.current_path}/{clean_name}"
        success, msg = self.adb.create_remote_dir(self.selected_serial, target)
        if success:
            self.status_message.emit(f"Created folder {target}")
            self.refresh()
        else:
            QMessageBox.warning(self, "Create Folder Failed", msg or "Could not create folder.")

    def _delete_selected(self):
        if not self.selected_serial:
            return
        selected = self._get_selected_entries()
        if not selected:
            return
        names = ", ".join(e["name"] for e in selected[:4])
        if len(selected) > 4:
            names += f", ... (+{len(selected) - 4} more)"
        reply = QMessageBox.question(
            self,
            "Delete on Device",
            f"Permanently delete {len(selected)} item(s) from your Android device?\n\n{names}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        errors = []
        for entry in selected:
            ok, msg = self.adb.delete_remote_path(self.selected_serial, entry["path"])
            if not ok:
                errors.append(f"{entry['name']}: {msg}")

        if errors:
            QMessageBox.warning(self, "Delete Error", "\n".join(errors[:5]))
        else:
            self.status_message.emit(f"Deleted {len(selected)} item(s) from {self.current_path}")
        self.refresh()

    def _start_transfer(self, mode: str, sources: List[str], destination: str, open_after: bool = False):
        if not self.selected_serial:
            return
        if self._transfer_worker and self._transfer_worker.isRunning():
            QMessageBox.information(self, "Transfer in Progress", "Please wait for the current file transfer to finish.")
            return

        self._open_after_transfer = open_after
        self.progress_bar.setRange(0, len(sources))
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.lbl_status.setText("Starting transfer...")

        self._transfer_worker = BatchTransferWorker(self.adb, self.selected_serial, mode, sources, destination, self)
        self._transfer_worker.progress_updated.connect(self._on_transfer_progress)
        self._transfer_worker.finished.connect(self._on_transfer_finished)
        self._transfer_worker.finished.connect(self._transfer_worker.deleteLater)
        self._transfer_worker.start()

    def _on_transfer_progress(self, completed: int, total: int, text: str):
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(completed)
        self.lbl_status.setText(text)

    def _on_transfer_finished(self, success: bool, message: str):
        self._transfer_worker = None
        self.progress_bar.setVisible(False)
        self.lbl_status.setText(message)
        self.status_message.emit(message)

        if success and getattr(self, "_open_after_transfer", False) and self._pending_preview_file:
            try:
                os.startfile(str(self._pending_preview_file))
            except Exception as e:
                QMessageBox.warning(self, "Open Failed", f"Downloaded file but could not open it:\n{e}")
        self._open_after_transfer = False
        self._pending_preview_file = None
        self.refresh()

    def _show_context_menu(self, pos):
        selected = self._get_selected_entries()
        if not selected:
            return
        menu = QMenu(self)
        if len(selected) == 1:
            entry = selected[0]
            if entry["is_dir"]:
                act_open = menu.addAction("📂 Open Folder")
                act_open.triggered.connect(lambda: self.navigate_to(entry["path"]))
            else:
                act_open = menu.addAction("👁️ Open / Preview on PC")
                act_open.triggered.connect(lambda: self._preview_file(entry))

        act_dl = menu.addAction("⬇️ Download to PC...")
        act_dl.triggered.connect(self._download_selected)

        if len(selected) == 1:
            act_copy = menu.addAction("📋 Copy Android Path")
            act_copy.triggered.connect(lambda: QApplication.clipboard().setText(selected[0]["path"]))

        menu.addSeparator()
        act_del = menu.addAction("🗑️ Delete on Device")
        act_del.triggered.connect(self._delete_selected)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self.selected_serial and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        if not self.selected_serial or not event.mimeData().hasUrls():
            return
        local_files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile() and Path(u.toLocalFile()).exists()]
        if local_files:
            self._start_transfer("upload", local_files, self.current_path)
