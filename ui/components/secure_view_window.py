import base64
import os
import socket
import struct
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QThread, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.adb_manager import AdbManager
from core.config_manager import get_bundle_dir

FRAME_MAGIC = b"SV01"
H264_MAGIC = b"SVH1"
REMOTE_DEX_PATH = "/data/local/tmp/secureview.dex"

PYAV_IMPORT_ERR = ""
try:
    import av as _pyav
    HAS_PYAV = True
except Exception as _e:
    _pyav = None
    HAS_PYAV = False
    PYAV_IMPORT_ERR = f"{type(_e).__name__}: {_e}"

# (label, mode, max_width, param[bitrateMbps or jpegQuality], target_fps)
QUALITY_PRESETS = [
    ("H.264 Fast (540p · 60 fps)", "h264", 540, 4, 60),
    ("H.264 Balanced (720p · 30 fps)", "h264", 720, 6, 30),
    ("H.264 Smooth (720p · 60 fps)", "h264", 720, 8, 60),
    ("H.264 Sharp (1080p · 30 fps)", "h264", 1080, 10, 30),
    ("JPEG Fallback (720p · 15 fps)", "stream", 720, 74, 15),
]


def _win_creation_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


class SecureViewStreamWorker(QThread):
    """Pushes secureview.dex to /data/local/tmp and streams SV01 length-prefixed JPEG frames."""

    frame_ready = Signal(QImage, int, int, float)  # image, orig_w, orig_h, fps
    status_changed = Signal(str)
    error_occurred = Signal(str)

    def __init__(
        self,
        adb_bin: str,
        serial: str,
        display_id: int = 0,
        max_width: int = 720,
        quality: int = 74,
        target_fps: int = 30,
        mode: str = "h264",
        parent=None,
    ):
        super().__init__(parent)
        self.adb_bin = adb_bin
        self.serial = serial
        self.display_id = display_id
        self.max_width = max_width
        self.target_fps = target_fps
        if mode == "h264" and HAS_PYAV:
            self.mode = "h264"
            self.quality = quality  # bitrateMbps for H.264
        else:
            self.mode = "stream"
            # Never pass an H.264 bitrate integer (e.g. 4..10 Mbps) as JPEG quality (would be 4..10%!)
            self.quality = quality if (mode == "stream" and quality >= 20) else 85
        self._stop_flag = False
        self._proc: Optional[subprocess.Popen] = None
        self._ctrl_sock: Optional[socket.socket] = None
        self._ctrl_port: Optional[int] = None
        self._stdin_lock = threading.Lock()

    def _connect_control_socket(self):
        """Forward a local TCP port to the DEX LocalServerSocket for zero-latency control."""
        sock_name = f"scrcpy_sv_{self.display_id}"
        try:
            r = subprocess.run(
                [self.adb_bin, "-s", self.serial, "forward", "tcp:0", f"localabstract:{sock_name}"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                creationflags=_win_creation_flags(),
                timeout=5,
            )
            if r.returncode != 0 or not r.stdout.strip().isdigit():
                return
            port = int(r.stdout.strip())
            self._ctrl_port = port
            for _ in range(15):
                if self._stop_flag:
                    return
                try:
                    s = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self._ctrl_sock = s
                    return
                except Exception:
                    time.sleep(0.08)
        except Exception:
            pass

    def _close_control_socket(self):
        s = self._ctrl_sock
        self._ctrl_sock = None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
        port = self._ctrl_port
        self._ctrl_port = None
        if port is not None:
            try:
                subprocess.run(
                    [self.adb_bin, "-s", self.serial, "forward", "--remove", f"tcp:{port}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=_win_creation_flags(),
                    timeout=3,
                )
            except Exception:
                pass

    def send_command(self, line: str) -> bool:
        """Send a zero-latency input command over the forwarded LocalServerSocket control channel."""
        s = self._ctrl_sock
        if s is None:
            return False
        payload = (line.strip() + "\n").encode("utf-8")
        try:
            with self._stdin_lock:
                s.sendall(payload)
            return True
        except Exception:
            return False

    def stop(self):
        self._stop_flag = True
        self._close_control_socket()
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass

    def _read_exact(self, stream, n: int) -> Optional[bytes]:
        buf = bytearray()
        while len(buf) < n and not self._stop_flag:
            chunk = stream.read(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        if len(buf) != n:
            return None
        return bytes(buf)

    def _sync_magic(self, stream, magic: bytes = FRAME_MAGIC) -> bool:
        """Scan stream until the expected 4-byte magic header is found."""
        matched = 0
        while not self._stop_flag:
            b = stream.read(1)
            if not b:
                return False
            if b[0] == magic[matched]:
                matched += 1
                if matched == len(magic):
                    return True
            else:
                matched = 1 if b[0] == magic[0] else 0
        return False

    def run(self):
        dex_local = get_bundle_dir() / "core" / "assets" / "secureview.dex"
        if not dex_local.exists():
            self.error_occurred.emit(f"Missing helper binary: {dex_local}")
            return

        # 1. Push helper DEX to /data/local/tmp
        self.status_changed.emit("Pushing helper to device...")
        try:
            push = subprocess.run(
                [self.adb_bin, "-s", self.serial, "push", str(dex_local), REMOTE_DEX_PATH],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                creationflags=_win_creation_flags(),
                timeout=15,
            )
            if push.returncode != 0:
                self.error_occurred.emit(f"Failed to push secureview.dex: {push.stderr.strip() or push.stdout.strip()}")
                return
        except Exception as e:
            self.error_occurred.emit(f"Failed to push secureview.dex: {e}")
            return

        if self._stop_flag:
            return

        # 2. Launch persistent app_process stream over bit-exact `adb exec-out`
        #    (control commands use a separate `adb forward` LocalServerSocket channel)
        cmd = [
            self.adb_bin,
            "-s",
            self.serial,
            "exec-out",
            f"CLASSPATH={REMOTE_DEX_PATH}",
            "app_process",
            "/data/local/tmp",
            "SecureCapture",
            self.mode,
            str(self.display_id),
            str(self.max_width),
            str(self.quality),
            str(self.target_fps),
        ]
        label = "H.264" if self.mode == "h264" else "JPEG"
        self.status_changed.emit(f"Starting {label} Secure View (display #{self.display_id})...")
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                bufsize=0,
                creationflags=_win_creation_flags(),
            )
        except Exception as e:
            self.error_occurred.emit(f"Failed to launch stream: {e}")
            return

        threading.Thread(target=self._connect_control_socket, daemon=True).start()

        stream = self._proc.stdout
        if stream is None:
            self.error_occurred.emit("Could not open stream stdout")
            return

        frame_count = 0
        fps_window_start = time.monotonic()
        current_fps = 0.0
        first_frame = True

        stream_error = ""
        try:
            if self.mode == "h264":
                codec_ctx = _pyav.CodecContext.create("h264", "r")
                # Disable frame-level threading (which buffers 4-12 frames and causes lag!)
                codec_ctx.thread_type = "SLICE"
                codec_ctx.options = {"flags": "low_delay", "flags2": "fast"}
                while not self._stop_flag:
                    if not self._sync_magic(stream, H264_MAGIC):
                        break
                    header = self._read_exact(stream, 16)
                    if header is None:
                        break
                    orig_w, orig_h, flags, pkt_len = struct.unpack(">IIII", header)
                    if pkt_len <= 0 or pkt_len > 20 * 1024 * 1024:
                        continue
                    pkt_bytes = self._read_exact(stream, pkt_len)
                    if pkt_bytes is None:
                        break
                    try:
                        packet = _pyav.Packet(pkt_bytes)
                        decoded_frames = codec_ctx.decode(packet)
                    except Exception:
                        continue
                    for frame in decoded_frames:
                        rgb_frame = frame.reformat(format="rgb24")
                        plane = rgb_frame.planes[0]
                        img = QImage(
                            bytes(plane),
                            rgb_frame.width,
                            rgb_frame.height,
                            plane.line_size,
                            QImage.Format_RGB888,
                        ).copy()

                        frame_count += 1
                        now = time.monotonic()
                        dt = now - fps_window_start
                        if dt >= 0.75:
                            current_fps = frame_count / dt
                            frame_count = 0
                            fps_window_start = now
                        elif first_frame:
                            current_fps = 1.0

                        if first_frame:
                            first_frame = False
                            self.status_changed.emit("Streaming (H.264 HW)")

                        self.frame_ready.emit(img, orig_w, orig_h, current_fps)
            else:
                while not self._stop_flag:
                    if not self._sync_magic(stream, FRAME_MAGIC):
                        break
                    header = self._read_exact(stream, 12)
                    if header is None:
                        break
                    orig_w, orig_h, jpg_len = struct.unpack(">III", header)
                    if jpg_len <= 0 or jpg_len > 20 * 1024 * 1024:
                        continue
                    jpg_bytes = self._read_exact(stream, jpg_len)
                    if jpg_bytes is None:
                        break

                    img = QImage.fromData(jpg_bytes, "JPEG")
                    if img.isNull():
                        continue

                    frame_count += 1
                    now = time.monotonic()
                    dt = now - fps_window_start
                    if dt >= 0.75:
                        current_fps = frame_count / dt
                        frame_count = 0
                        fps_window_start = now
                    elif first_frame:
                        current_fps = 1.0

                    if first_frame:
                        first_frame = False
                        if not HAS_PYAV and PYAV_IMPORT_ERR:
                            self.status_changed.emit("Streaming (JPEG · no PyAV)")
                        else:
                            self.status_changed.emit("Streaming (JPEG)")

                    self.frame_ready.emit(img, orig_w, orig_h, current_fps)
        except Exception as e:
            stream_error = f"{type(e).__name__}: {e}"
        finally:
            self._close_control_socket()
            stderr_text = ""
            proc = self._proc
            self._proc = None
            if proc:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                try:
                    if proc.stderr:
                        stderr_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                except Exception:
                    pass

            if not self._stop_flag and first_frame:
                err_msg = stream_error or stderr_text or "Stream ended before receiving any frame (screen may be locked or blocked by OEM)."
                self.error_occurred.emit(err_msg)


class SecureViewCanvas(QLabel):
    """Aspect-ratio preserving canvas that maps clicks, drags, and scroll events to device coordinates."""

    tap_requested = Signal(int, int)
    swipe_requested = Signal(int, int, int, int, int)  # x1, y1, x2, y2, duration_ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background-color: #0B0D12; color: #64748B; font-size: 12px;")
        self.setMinimumSize(280, 480)
        self.setMouseTracking(False)

        self._current_image: Optional[QImage] = None
        self._orig_w: int = 1080
        self._orig_h: int = 2340
        self._draw_rect: QRect = QRect()
        self._press_pos: Optional[QPoint] = None
        self._press_time: float = 0.0

    def set_frame(self, img: QImage, orig_w: int, orig_h: int):
        self._current_image = img
        if orig_w > 0 and orig_h > 0:
            self._orig_w = orig_w
            self._orig_h = orig_h
        self._render_pixmap()

    def _render_pixmap(self):
        if self._current_image is None or self._current_image.isNull():
            self._draw_rect = QRect()
            return
        w, h = self.width(), self.height()
        if w <= 1 or h <= 1:
            return
        pix = QPixmap.fromImage(self._current_image).scaled(
            w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        dx = (w - pix.width()) // 2
        dy = (h - pix.height()) // 2
        self._draw_rect = QRect(dx, dy, pix.width(), pix.height())
        self.setPixmap(pix)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render_pixmap()

    def _map_to_device(self, pos: QPoint) -> Optional[Tuple[int, int]]:
        r = self._draw_rect
        if r.width() <= 0 or r.height() <= 0:
            return None
        rx = (pos.x() - r.left()) / float(r.width())
        ry = (pos.y() - r.top()) / float(r.height())
        if rx < 0.0 or rx > 1.0 or ry < 0.0 or ry > 1.0:
            return None
        dev_x = int(round(rx * (self._orig_w - 1)))
        dev_y = int(round(ry * (self._orig_h - 1)))
        return max(0, dev_x), max(0, dev_y)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self._press_time = time.monotonic()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            start = self._press_pos
            end = event.position().toPoint()
            elapsed_ms = int(max(60, min(1500, (time.monotonic() - self._press_time) * 1000)))
            self._press_pos = None

            p1 = self._map_to_device(start)
            p2 = self._map_to_device(end)
            if p1 is not None and p2 is not None:
                dist = ((end.x() - start.x()) ** 2 + (end.y() - start.y()) ** 2) ** 0.5
                if dist < 10:
                    self.tap_requested.emit(p1[0], p1[1])
                else:
                    self.swipe_requested.emit(p1[0], p1[1], p2[0], p2[1], elapsed_ms)
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent):
        delta = event.angleDelta().y()
        if delta == 0:
            return
        pt = self._map_to_device(event.position().toPoint())
        if pt is None:
            pt = (self._orig_w // 2, self._orig_h // 2)
        cx, cy = pt
        step = max(180, int(self._orig_h * 0.18))
        if delta > 0:
            # Scroll up -> drag finger downward
            y1 = max(20, cy - step // 2)
            y2 = min(self._orig_h - 20, cy + step // 2)
        else:
            # Scroll down -> drag finger upward
            y1 = min(self._orig_h - 20, cy + step // 2)
            y2 = max(20, cy - step // 2)
        self.swipe_requested.emit(cx, y1, cx, y2, 180)
        event.accept()


class SecureViewWindow(QWidget):
    """Interactive low-FPS viewer for FLAG_SECURE screens using ADB shell ScreenCapture."""

    log_message = Signal(str)

    def __init__(
        self,
        adb: AdbManager,
        serial: str,
        display_name: str = "",
        display_id: int = 0,
        parent=None,
    ):
        super().__init__(parent)
        self.adb = adb
        self.serial = serial
        self.display_name = display_name or serial
        self.display_id = display_id
        self._worker: Optional[SecureViewStreamWorker] = None
        self._last_image: Optional[QImage] = None
        self._sized_once = False

        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle(f"🛡️ Secure View — {self.display_name} (Display #{self.display_id})")
        self.resize(440, 880)
        self.setStyleSheet(
            """
            QWidget {
                background-color: #121318;
                color: #E2E8F0;
                font-family: "Segoe UI", sans-serif;
            }
            QPushButton {
                background-color: #1E2230;
                color: #CBD5E1;
                border: 1px solid #2E3446;
                border-radius: 6px;
                padding: 5px 10px;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #262C3E;
                border-color: #38BDF8;
                color: #FFFFFF;
            }
            QComboBox {
                background-color: #1E2230;
                color: #CBD5E1;
                border: 1px solid #2E3446;
                border-radius: 5px;
                padding: 3px 8px;
                font-size: 11px;
            }
            """
        )

        self._setup_ui()
        self._start_stream()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Top Bar
        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        self.lbl_status = QLabel("Connecting...")
        self.lbl_status.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: bold;")
        if not HAS_PYAV and PYAV_IMPORT_ERR:
            self.lbl_status.setToolTip(f"PyAV unavailable (using crisp 85% JPEG fallback): {PYAV_IMPORT_ERR}")
        top_row.addWidget(self.lbl_status, 1)

        self.lbl_fps = QLabel("0.0 FPS")
        self.lbl_fps.setStyleSheet(
            "background-color: #0F172A; color: #7DD3FC; border: 1px solid #38BDF855; "
            "border-radius: 4px; padding: 2px 7px; font-size: 10px; font-weight: bold;"
        )
        top_row.addWidget(self.lbl_fps)

        self.combo_preset = QComboBox()
        for label, _, _, _, _ in QUALITY_PRESETS:
            self.combo_preset.addItem(label)
        self.combo_preset.setCurrentIndex(2 if HAS_PYAV else 4)  # Default: H.264 Smooth (720p · 60 fps)
        self.combo_preset.currentIndexChanged.connect(lambda _i: self._start_stream())
        top_row.addWidget(self.combo_preset)

        layout.addLayout(top_row)

        # Live Biometric / Fingerprint Prompt Banner (hidden unless active)
        self.lbl_bio_banner = QLabel("👆 Waiting for fingerprint on phone...")
        self.lbl_bio_banner.setVisible(False)
        self.lbl_bio_banner.setStyleSheet(
            "background-color: #78350F55; color: #FDE68A; border: 1px solid #F59E0B88; "
            "border-radius: 5px; padding: 4px 10px; font-size: 11px; font-weight: bold;"
        )
        layout.addWidget(self.lbl_bio_banner)

        # Canvas
        self.canvas = SecureViewCanvas(self)
        self.canvas.setText("Starting Secure View stream...")
        self.canvas.tap_requested.connect(self._send_tap)
        self.canvas.swipe_requested.connect(self._send_swipe)
        layout.addWidget(self.canvas, 1)

        # Bottom Controls Bar
        bot_row = QHBoxLayout()
        bot_row.setSpacing(6)

        btn_back = QPushButton("◀ Back")
        btn_back.clicked.connect(lambda: self._send_key(4))
        btn_home = QPushButton("⬜ Home")
        btn_home.clicked.connect(lambda: self._send_key(3))
        btn_recents = QPushButton("☰ Recents")
        btn_recents.clicked.connect(lambda: self._send_key(187))
        btn_shot = QPushButton("📸 Copy Screenshot")
        btn_shot.clicked.connect(self._copy_screenshot)
        btn_restart = QPushButton("🔄")
        btn_restart.setFixedWidth(34)
        btn_restart.setToolTip("Restart Secure View stream")
        btn_restart.clicked.connect(self._start_stream)

        bot_row.addWidget(btn_back)
        bot_row.addWidget(btn_home)
        bot_row.addWidget(btn_recents)
        bot_row.addStretch(1)
        bot_row.addWidget(btn_shot)
        bot_row.addWidget(btn_restart)
        layout.addLayout(bot_row)

    def _start_stream(self):
        self._stop_stream()
        idx = self.combo_preset.currentIndex()
        _, mode, max_w, param, target_fps = QUALITY_PRESETS[idx if 0 <= idx < len(QUALITY_PRESETS) else 1]

        adb_bin = str(getattr(self.adb, "adb_bin", "adb"))
        worker = SecureViewStreamWorker(
            adb_bin=adb_bin,
            serial=self.serial,
            display_id=self.display_id,
            max_width=max_w,
            quality=param,
            target_fps=target_fps,
            mode=mode,
            parent=self,
        )
        worker.frame_ready.connect(self._on_frame_ready)
        worker.status_changed.connect(self._on_status_changed)
        worker.error_occurred.connect(self._on_error)
        self._worker = worker
        worker.start()

    def _stop_stream(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            try:
                worker.frame_ready.disconnect()
                worker.status_changed.disconnect()
                worker.error_occurred.disconnect()
            except Exception:
                pass
            worker.stop()
            worker.wait(1500)

    def _on_frame_ready(self, img: QImage, orig_w: int, orig_h: int, fps: float):
        self._last_image = img
        self.canvas.set_frame(img, orig_w, orig_h)
        self.lbl_fps.setText(f"{fps:.1f} FPS")
        if not self._sized_once and orig_w > 0 and orig_h > 0:
            self._sized_once = True
            aspect = orig_w / float(orig_h)
            target_h = 840 if aspect < 1.0 else 640
            target_w = max(320, min(1150, int(round(target_h * aspect)) + 16))
            self.resize(target_w, target_h + 76)

    def set_biometric_prompt(self, active: bool, is_fingerprint: bool = True, package: str = ""):
        """Show or hide the live fingerprint/biometric prompt banner."""
        if not active:
            self.lbl_bio_banner.setVisible(False)
            return
        kind = "fingerprint" if is_fingerprint else "biometrics"
        src = f" ({package})" if package else ""
        self.lbl_bio_banner.setText(f"👆 Scan your {kind} on phone{src}")
        self.lbl_bio_banner.setVisible(True)

    def _on_status_changed(self, text: str):
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet("color: #38BDF8; font-size: 11px; font-weight: bold;")

    def _on_error(self, msg: str):
        self.lbl_status.setText("Stream error")
        self.lbl_status.setStyleSheet("color: #F87171; font-size: 11px; font-weight: bold;")
        self.canvas.setText(f"Secure View unavailable:\n\n{msg}")
        self.log_message.emit(f"Secure View error ({self.serial}): {msg}")

    def _run_input_async(self, args: list):
        adb_bin = str(getattr(self.adb, "adb_bin", "adb"))
        serial = self.serial
        disp_args = ["-d", str(self.display_id)] if self.display_id > 0 else []
        cmd = [adb_bin, "-s", serial, "shell", "input", *disp_args, *args]

        def _worker():
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=_win_creation_flags(),
                    timeout=5,
                )
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _send_command(self, line: str, fallback_args: list):
        """Send command via zero-latency stdin pipe; fall back to `adb shell input` if unavailable."""
        if self._worker is not None and self._worker.send_command(line):
            return
        self._run_input_async(fallback_args)

    def _send_tap(self, x: int, y: int):
        self._send_command(f"tap {x} {y} {self.display_id}", ["tap", str(x), str(y)])

    def _send_swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int):
        self._send_command(
            f"swipe {x1} {y1} {x2} {y2} {duration_ms} {self.display_id}",
            ["swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)],
        )

    def _send_key(self, keycode: int):
        self._send_command(f"key {keycode} {self.display_id}", ["keyevent", str(keycode)])

    def _send_text(self, text: str):
        if not text:
            return
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        self._send_command(f"text {b64} {self.display_id}", ["text", text.replace(" ", "%s")])

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        mods = event.modifiers()
        # Ctrl+V: paste clipboard text into the focused field on the phone
        if (mods & Qt.ControlModifier) and key == Qt.Key_V:
            clip = QApplication.clipboard().text()
            if clip:
                self._send_text(clip)
            event.accept()
            return
        key_map = {
            Qt.Key_Return: 66,
            Qt.Key_Enter: 66,
            Qt.Key_Backspace: 67,
            Qt.Key_Delete: 112,
            Qt.Key_Tab: 61,
            Qt.Key_Escape: 4,      # Back
            Qt.Key_Left: 21,
            Qt.Key_Right: 22,
            Qt.Key_Up: 19,
            Qt.Key_Down: 20,
            Qt.Key_Home: 122,
            Qt.Key_End: 123,
        }
        if key in key_map:
            self._send_key(key_map[key])
            event.accept()
            return
        txt = event.text()
        if txt and not (mods & (Qt.ControlModifier | Qt.AltModifier)):
            self._send_text(txt)
            event.accept()
            return
        super().keyPressEvent(event)

    def _copy_screenshot(self):
        if self._last_image is None or self._last_image.isNull():
            return
        QApplication.clipboard().setImage(self._last_image)
        pics_dir = Path.home() / "Pictures" / "Scrcpy_Screenshots"
        pics_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = pics_dir / f"secure_{self.serial.replace(':', '_')}_{ts}.png"
        try:
            self._last_image.save(str(out_path), "PNG")
            self.lbl_status.setText("Copied & saved screenshot!")
            self.log_message.emit(f"Secure screenshot copied & saved to {out_path}")
        except Exception:
            self.lbl_status.setText("Copied screenshot to clipboard!")

    def closeEvent(self, event):
        self._stop_stream()
        super().closeEvent(event)
