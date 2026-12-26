import os
import tempfile
import threading
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage, QKeySequence, QPixmap, QShortcut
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
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbManager
from core.config_manager import ConfigManager
from core.file_manager import BatchTransferWorker, DirListWorker, PreviewLoadWorker

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MAX_PREVIEW_BYTES = 25 * 1024 * 1024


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
        self._preview_worker: Optional[PreviewLoadWorker] = None
        self._pending_preview_file: Optional[Path] = None
        self._active_preview_remote: str = ""
        self._active_preview_entry: Optional[Dict] = None
        self._current_preview_local: Optional[Path] = None
        self._current_preview_image: Optional[QImage] = None
        self._sort_col: int = 2
        self._sort_order: Qt.SortOrder = Qt.DescendingOrder

        self._preview_debounce_timer = QTimer(self)
        self._preview_debounce_timer.setSingleShot(True)
        self._preview_debounce_timer.setInterval(250)
        self._preview_debounce_timer.timeout.connect(self._load_debounced_preview)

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

        # Clickable Breadcrumb Bar
        self.breadcrumb_widget = QWidget()
        self.breadcrumb_widget.setStyleSheet("background: transparent; border: none;")
        self.breadcrumb_layout = QHBoxLayout(self.breadcrumb_widget)
        self.breadcrumb_layout.setContentsMargins(2, 0, 2, 0)
        self.breadcrumb_layout.setSpacing(4)
        top_layout.addWidget(self.breadcrumb_widget)
        self._update_breadcrumbs()

        # Transfer actions row
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.btn_upload = QPushButton("⬆️ Upload Files")
        self.btn_upload.setObjectName("primaryBtn")
        self.btn_upload.setFixedHeight(30)
        self.btn_upload.setCursor(Qt.PointingHandCursor)
        self.btn_upload.clicked.connect(self._upload_files_dialog)
        action_row.addWidget(self.btn_upload)

        self.btn_upload_folder = QPushButton("📁 Upload Folder")
        self.btn_upload_folder.setFixedHeight(30)
        self.btn_upload_folder.setCursor(Qt.PointingHandCursor)
        self.btn_upload_folder.clicked.connect(self._upload_folder_dialog)
        action_row.addWidget(self.btn_upload_folder)

        self.btn_download = QPushButton("⬇️ Download Selected")
        self.btn_download.setFixedHeight(30)
        self.btn_download.setCursor(Qt.PointingHandCursor)
        self.btn_download.clicked.connect(self._download_selected)
        action_row.addWidget(self.btn_download)

        self.btn_quick_download = QPushButton("📥 Save to Downloads")
        self.btn_quick_download.setFixedHeight(30)
        self.btn_quick_download.setCursor(Qt.PointingHandCursor)
        self.btn_quick_download.setToolTip("1-click download selected item(s) directly to your PC Downloads folder")
        self.btn_quick_download.clicked.connect(self._quick_download_selected)
        action_row.addWidget(self.btn_quick_download)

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
        lbl_drop = QLabel("💡 Drag & drop files/folders here")
        lbl_drop.setStyleSheet("color: #64748B; font-size: 11px; border: none;")
        action_row.addWidget(lbl_drop)

        self.btn_toggle_preview = QPushButton("🖼️ Preview")
        self.btn_toggle_preview.setCheckable(True)
        self.btn_toggle_preview.setChecked(True)
        self.btn_toggle_preview.setFixedHeight(28)
        self.btn_toggle_preview.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_preview.setStyleSheet(
            "QPushButton { background: #1E2230; color: #CBD5E1; border: 1px solid #2E3446; border-radius: 5px; padding: 2px 10px; font-size: 11px; }"
            "QPushButton:checked { background: #0369A144; color: #7DD3FC; border-color: #38BDF8; }"
        )
        self.btn_toggle_preview.toggled.connect(self._toggle_preview_pane)
        action_row.addWidget(self.btn_toggle_preview)
        top_layout.addLayout(action_row)

        layout.addWidget(top_card)

        # 2. File Table + Side Preview Splitter
        splitter = QSplitter(Qt.Horizontal)
        splitter.setStyleSheet("QSplitter::handle { background-color: #21242D; width: 3px; }")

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
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        self.shortcut_rename = QShortcut(QKeySequence(Qt.Key_F2), self.table, context=Qt.WidgetWithChildrenShortcut)
        self.shortcut_rename.activated.connect(self._rename_selected)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_col, self._sort_order)
        header.sectionClicked.connect(self._on_header_clicked)

        self.table.setStyleSheet(
            "QTableWidget { background-color: #14161F; alternate-background-color: #181B26; "
            "border: 1px solid #2B303E; border-radius: 8px; color: #E2E8F0; font-size: 12px; }"
            "QTableWidget::item { padding: 6px 10px; }"
            "QTableWidget::item:selected { background-color: #1D4ED855; color: #FFFFFF; }"
            "QHeaderView::section { background-color: #1B1E29; color: #94A3B8; font-weight: bold; "
            "border: none; border-bottom: 1px solid #2B303E; padding: 8px 10px; }"
            "QHeaderView::section:hover { background-color: #232736; color: #FFFFFF; }"
        )
        splitter.addWidget(self.table)

        # Side Preview Panel
        self.preview_panel = QFrame()
        self.preview_panel.setMinimumWidth(240)
        self.preview_panel.setStyleSheet("QFrame { background-color: #14161F; border: 1px solid #2B303E; border-radius: 8px; }")
        prev_layout = QVBoxLayout(self.preview_panel)
        prev_layout.setContentsMargins(12, 12, 12, 12)
        prev_layout.setSpacing(10)

        lbl_prev_hdr = QLabel("👁️ File Preview")
        lbl_prev_hdr.setStyleSheet("color: #38BDF8; font-size: 12px; font-weight: bold; border: none;")
        prev_layout.addWidget(lbl_prev_hdr)

        self.lbl_preview_img = QLabel("Select an image or file\nto preview details")
        self.lbl_preview_img.setAlignment(Qt.AlignCenter)
        self.lbl_preview_img.setMinimumHeight(200)
        self.lbl_preview_img.setWordWrap(True)
        self.lbl_preview_img.setStyleSheet(
            "QLabel { background-color: #0F1117; border: 1px dashed #282C37; border-radius: 6px; color: #64748B; font-size: 11px; padding: 8px; }"
        )
        prev_layout.addWidget(self.lbl_preview_img, 1)

        self.lbl_preview_meta = QLabel("No file selected")
        self.lbl_preview_meta.setWordWrap(True)
        self.lbl_preview_meta.setStyleSheet("color: #94A3B8; font-size: 11px; border: none;")
        prev_layout.addWidget(self.lbl_preview_meta)

        prev_btn_row = QHBoxLayout()
        prev_btn_row.setSpacing(6)
        self.btn_preview_open = QPushButton("👁️ Open")
        self.btn_preview_open.setFixedHeight(28)
        self.btn_preview_open.setCursor(Qt.PointingHandCursor)
        self.btn_preview_open.setVisible(False)
        self.btn_preview_open.clicked.connect(self._open_current_preview)
        prev_btn_row.addWidget(self.btn_preview_open)

        self.btn_preview_copy = QPushButton("📋 Copy Image")
        self.btn_preview_copy.setFixedHeight(28)
        self.btn_preview_copy.setCursor(Qt.PointingHandCursor)
        self.btn_preview_copy.setVisible(False)
        self.btn_preview_copy.clicked.connect(self._copy_current_preview_image)
        prev_btn_row.addWidget(self.btn_preview_copy)
        prev_layout.addLayout(prev_btn_row)

        splitter.addWidget(self.preview_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([760, 280])
        layout.addWidget(splitter, 1)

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
            self.breadcrumb_widget,
            self.filter_edit,
            self.btn_refresh,
            self.btn_mkdir,
            self.btn_upload,
            self.btn_upload_folder,
            self.btn_download,
            self.btn_quick_download,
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
            self._clear_preview("Connect and select a device")
            return

        self.lbl_device_hint.setText(f"Device: {serial}")
        if changed:
            self._needs_refresh = True
            if self.isVisible():
                self.refresh()

    def _update_breadcrumbs(self):
        """Rebuild clickable breadcrumb buttons for self.current_path."""
        while self.breadcrumb_layout.count():
            item = self.breadcrumb_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        parts = [p for p in self.current_path.split("/") if p]
        crumbs = [("/", "/")]
        running = ""
        for part in parts:
            running = f"{running}/{part}"
            crumbs.append((part, running))

        for idx, (label, target_path) in enumerate(crumbs):
            is_last = idx == len(crumbs) - 1
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(22)
            if is_last:
                btn.setStyleSheet(
                    "QPushButton { background: #0369A133; color: #38BDF8; border: 1px solid #38BDF866; "
                    "border-radius: 4px; padding: 1px 8px; font-size: 11px; font-weight: bold; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: transparent; color: #CBD5E1; border: 1px solid transparent; "
                    "border-radius: 4px; padding: 1px 6px; font-size: 11px; }"
                    "QPushButton:hover { background: #262C3E; color: #FFFFFF; border-color: #38BDF855; }"
                )
            btn.clicked.connect(lambda checked=False, p=target_path: self.navigate_to(p))
            self.breadcrumb_layout.addWidget(btn)

            if not is_last:
                sep = QLabel("›")
                sep.setStyleSheet("color: #64748B; font-size: 12px; border: none; padding: 0 1px;")
                self.breadcrumb_layout.addWidget(sep)

        self.breadcrumb_layout.addStretch(1)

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
        self._update_breadcrumbs()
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
        self._clear_preview("Select an image or file\nto preview details")

    def _on_header_clicked(self, col: int):
        """Sort entries by clicked column (defaulting Size/Modified to descending)."""
        if col == self._sort_col:
            self._sort_order = (
                Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder else Qt.AscendingOrder
            )
        else:
            self._sort_col = col
            self._sort_order = Qt.DescendingOrder if col in (1, 2) else Qt.AscendingOrder
        self.table.horizontalHeader().setSortIndicator(self._sort_col, self._sort_order)
        self._render_entries()

    def _sort_key(self, entry: Dict):
        name_l = entry["name"].lower()
        if self._sort_col == 1:
            return (entry.get("size", 0), name_l)
        if self._sort_col == 2:
            return (entry.get("date", ""), name_l)
        if self._sort_col == 3:
            ext = "" if entry["is_dir"] else Path(entry["name"]).suffix.lower()
            return (ext, name_l)
        return name_l

    def _render_entries(self):
        query = self.filter_edit.text().strip().lower()
        filtered = [e for e in self._entries if not query or query in e["name"].lower()]
        reverse = self._sort_order == Qt.DescendingOrder
        dirs = sorted((e for e in filtered if e["is_dir"]), key=self._sort_key, reverse=reverse)
        files = sorted((e for e in filtered if not e["is_dir"]), key=self._sort_key, reverse=reverse)
        filtered = dirs + files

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

    def _upload_folder_dialog(self):
        if not self.selected_serial:
            return
        folder = QFileDialog.getExistingDirectory(self, f"Select Folder to Upload to {self.current_path}")
        if folder:
            self._start_transfer("upload", [folder], self.current_path)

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

    def _quick_download_selected(self):
        if not self.selected_serial:
            return
        selected = self._get_selected_entries()
        if not selected:
            QMessageBox.information(self, "Quick Download", "Select one or more files/folders to save to Downloads.")
            return
        downloads_dir = Path.home() / "Downloads"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        sources = [e["path"] for e in selected]
        self._start_transfer("download", sources, str(downloads_dir))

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

    def _rename_selected(self):
        if not self.selected_serial:
            return
        selected = self._get_selected_entries()
        if len(selected) != 1:
            return
        entry = selected[0]
        old_name = entry["name"]
        new_name, ok = QInputDialog.getText(self, "Rename", "Enter new name:", text=old_name)
        if not ok:
            return
        clean = new_name.strip()
        if not clean or clean == old_name or "/" in clean:
            if "/" in clean:
                QMessageBox.warning(self, "Invalid Name", "Name cannot contain '/' characters.")
            return

        parent = entry["path"].rsplit("/", 1)[0]
        new_path = f"/{clean}" if not parent else f"{parent}/{clean}"
        success, msg = self.adb.rename_remote_path(self.selected_serial, entry["path"], new_path)
        if success:
            self.status_message.emit(f"Renamed {old_name} -> {clean}")
            self.refresh()
        else:
            QMessageBox.warning(self, "Rename Failed", msg or "Could not rename item.")

    def _toggle_preview_pane(self, visible: bool):
        self.preview_panel.setVisible(visible)
        if visible:
            self._on_selection_changed()

    def _clear_preview(self, placeholder: str = "Select an image or file\nto preview details"):
        self._active_preview_remote = ""
        self._active_preview_entry = None
        self._current_preview_local = None
        self._current_preview_image = None
        self.lbl_preview_img.setPixmap(QPixmap())
        self.lbl_preview_img.setText(placeholder)
        self.lbl_preview_meta.setText("")
        self.btn_preview_open.setVisible(False)
        self.btn_preview_copy.setVisible(False)

    def _on_selection_changed(self):
        if not hasattr(self, "preview_panel") or not self.preview_panel.isVisible():
            return
        self._preview_debounce_timer.stop()
        selected = self._get_selected_entries()
        if len(selected) != 1:
            msg = f"{len(selected)} items selected" if len(selected) > 1 else "Select an image or file\nto preview details"
            self._clear_preview(msg)
            return

        entry = selected[0]
        self._active_preview_entry = entry
        self._active_preview_remote = entry["path"]
        self._current_preview_local = None
        self._current_preview_image = None
        self.btn_preview_copy.setVisible(False)

        if entry["is_dir"]:
            self.lbl_preview_img.setPixmap(QPixmap())
            self.lbl_preview_img.setText("📁 Folder")
            self.lbl_preview_meta.setText(f"Name: {entry['name']}\nModified: {entry.get('date', '')}\nDouble-click to open")
            self.btn_preview_open.setVisible(False)
            return

        ext = Path(entry["name"]).suffix.lower()
        size = entry.get("size", 0)
        self.btn_preview_open.setVisible(True)

        if ext in IMAGE_EXTENSIONS and size <= MAX_PREVIEW_BYTES and self.selected_serial:
            self.lbl_preview_img.setPixmap(QPixmap())
            self.lbl_preview_img.setText("⏳ Loading image preview...")
            self.lbl_preview_meta.setText(f"Name: {entry['name']}\nSize: {_format_size(size)}\nModified: {entry.get('date', '')}")
            self._preview_debounce_timer.start()
        else:
            note = "Image too large (>25 MB)" if ext in IMAGE_EXTENSIONS else f"Type: {ext or 'File'}"
            self.lbl_preview_img.setPixmap(QPixmap())
            self.lbl_preview_img.setText(f"📄 {entry['name']}")
            self.lbl_preview_meta.setText(f"{note}\nSize: {_format_size(size)}\nModified: {entry.get('date', '')}")

    def _load_debounced_preview(self):
        """Start pulling & decoding the selected image after brief selection debounce."""
        entry = self._active_preview_entry
        if not entry or entry["is_dir"] or not self.selected_serial or not self.preview_panel.isVisible():
            return
        if entry["path"] != self._active_preview_remote:
            return
        worker = PreviewLoadWorker(
            self.adb,
            self.selected_serial,
            entry["path"],
            size=entry.get("size", 0),
            parent=self,
        )
        self._preview_worker = worker
        worker.preview_ready.connect(self._on_preview_ready)
        worker.finished.connect(lambda w=worker: self._on_preview_worker_done(w))
        worker.start()

    def _on_preview_worker_done(self, worker: PreviewLoadWorker):
        if self._preview_worker is worker:
            self._preview_worker = None
        worker.deleteLater()

    def _on_preview_ready(self, remote_path: str, local_path: str, scaled_img, orig_w: int, orig_h: int, error_msg: str):
        if remote_path != self._active_preview_remote or not self._active_preview_entry:
            return
        entry = self._active_preview_entry
        if error_msg or scaled_img is None or scaled_img.isNull():
            self.lbl_preview_img.setPixmap(QPixmap())
            self.lbl_preview_img.setText(f"Preview unavailable\n{error_msg}")
            return

        self._current_preview_local = Path(local_path) if local_path else None
        self._current_preview_image = scaled_img
        pix = QPixmap.fromImage(scaled_img)
        target_w = max(180, self.lbl_preview_img.width() - 12)
        target_h = max(180, self.lbl_preview_img.height() - 12)
        if pix.width() > target_w or pix.height() > target_h:
            pix = pix.scaled(target_w, target_h, Qt.KeepAspectRatio, Qt.FastTransformation)
        self.lbl_preview_img.setPixmap(pix)
        self.lbl_preview_meta.setText(
            f"Name: {entry['name']}\nDimensions: {orig_w} × {orig_h} px\n"
            f"Size: {_format_size(entry.get('size', 0))}\nModified: {entry.get('date', '')}"
        )
        self.btn_preview_copy.setVisible(True)

    def _open_local_file_async(self, path: Path):
        """Launch local file via Windows ShellExecute on a background thread so UI never stalls."""
        def _launch():
            try:
                os.startfile(str(path))
            except Exception as e:
                self.status_message.emit(f"Could not open {path.name}: {e}")

        threading.Thread(target=_launch, daemon=True).start()

    def _open_current_preview(self):
        if self._current_preview_local and self._current_preview_local.exists():
            self._open_local_file_async(self._current_preview_local)
        elif self._active_preview_entry and not self._active_preview_entry["is_dir"]:
            self._preview_file(self._active_preview_entry)

    def _copy_current_preview_image(self):
        img = None
        if self._current_preview_local and self._current_preview_local.exists():
            full_img = QImage(str(self._current_preview_local))
            if not full_img.isNull():
                img = full_img
        if img is None:
            img = self._current_preview_image
        if img and not img.isNull():
            QApplication.clipboard().setImage(img)
            self.status_message.emit("Copied preview image to clipboard.")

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

        self._start_transfer("delete", [e["path"] for e in selected], self.current_path)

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

        open_after = getattr(self, "_open_after_transfer", False)
        if success and open_after and self._pending_preview_file:
            self._open_local_file_async(self._pending_preview_file)
        self._open_after_transfer = False
        self._pending_preview_file = None
        if not open_after:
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

        act_quick_dl = menu.addAction("📥 Quick Download to Downloads")
        act_quick_dl.triggered.connect(self._quick_download_selected)

        act_dl = menu.addAction("⬇️ Download to PC...")
        act_dl.triggered.connect(self._download_selected)

        if len(selected) == 1:
            act_rename = menu.addAction("✏️ Rename (F2)")
            act_rename.triggered.connect(self._rename_selected)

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
