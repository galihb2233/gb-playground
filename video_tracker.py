"""Live Video Tracker drawer powered by bundled Voidtools Everything CLI (bin/es.exe)."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve,
    QMimeData,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QDrag,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import theme

BASE_DIR = Path(__file__).resolve().parent
ES_EXE = BASE_DIR / "bin" / "es.exe"
PREFS_FILE = BASE_DIR / "data" / "tracker_prefs.json"
DEFAULT_WATCH_DIR = r"D:\Dropbox"
DRAWER_WIDTH = 320
MAX_ITEMS = 10
POLL_INTERVAL_MS = 2000


@dataclass(frozen=True)
class TrackedVideo:
    path: Path
    name: str
    folder_label: str
    size_bytes: int
    modified_ts: float
    is_new: bool = False


def load_tracker_watch_dir() -> str:
    if PREFS_FILE.is_file():
        try:
            data = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            val = str(data.get("watch_dir", "")).strip()
            if val:
                return val
        except Exception:
            pass
    return DEFAULT_WATCH_DIR


def save_tracker_watch_dir(val: str) -> None:
    try:
        PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        PREFS_FILE.write_text(json.dumps({"watch_dir": val.strip()}, indent=2), encoding="utf-8")
    except OSError:
        pass


def format_size(num_bytes: int) -> str:
    if num_bytes < 0:
        return "—"
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024.0
    if kb < 1024:
        return f"{kb:.0f} KB"
    mb = kb / 1024.0
    if mb < 1024:
        return f"{mb:.0f} MB" if mb >= 100 else f"{mb:.1f} MB"
    return f"{mb / 1024.0:.2f} GB"


def format_age(mtime_ts: float, now_ts: float | None = None) -> str:
    if mtime_ts <= 0:
        return "—"
    now = now_ts if now_ts is not None else time.time()
    delta = max(0, int(now - mtime_ts))
    if delta < 10:
        return "now"
    if delta < 60:
        return f"{delta}s"
    mins = delta // 60
    if mins < 60:
        return f"{mins}m"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs}h"
    days = hrs // 24
    return f"{days}d"


def short_folder_label(path: Path, watch_root: Path) -> str:
    try:
        rel_parts = path.parent.relative_to(watch_root).parts
    except Exception:
        rel_parts = path.parent.parts
    if not rel_parts:
        return watch_root.name or str(watch_root)
    if len(rel_parts) <= 2:
        return "\\".join(rel_parts)
    return "…\\" + "\\".join(rel_parts[-2:])


def reveal_in_explorer(path: Path) -> None:
    if sys.platform == "win32":
        try:
            if path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif path.parent.exists():
                subprocess.Popen(["explorer", str(path.parent)])
        except Exception:
            pass


def parse_es_paths(raw_output: str) -> list[Path]:
    """Parse es.exe CSV single-column path output safely (handles spaces, commas, quotes)."""
    paths: list[Path] = []
    reader = csv.reader(io.StringIO(raw_output))
    for row in reader:
        if not row:
            continue
        p_str = row[0].strip()
        if not p_str:
            continue
        paths.append(Path(p_str))
    return paths


def row_opacity_for_rank(rank: int, total: int = MAX_ITEMS) -> float:
    """Progressive opacity fade from newest (rank 0 = 1.0) down to oldest (~0.28)."""
    if rank <= 0:
        return 1.0
    span = max(1, total - 1)
    t = min(1.0, rank / float(span))
    # Smooth exponential-like falloff matching YouTube-Music lyric feel
    return max(0.28, 1.0 - 0.72 * (t ** 0.85))


class VideoTrackerWorker(QThread):
    """Non-blocking one-shot Everything CLI query worker."""

    result_ready = pyqtSignal(str, list, str)  # status ("ok" | error key), list[TrackedVideo], watch_dir

    def __init__(self, watch_dir: str, limit: int = MAX_ITEMS, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._watch_dir = watch_dir
        self._limit = limit

    def run(self) -> None:
        watch_path = Path(self._watch_dir)
        if not ES_EXE.is_file():
            self.result_ready.emit("es_missing", [], self._watch_dir)
            return
        if not watch_path.exists():
            self.result_ready.emit("folder_missing", [], self._watch_dir)
            return

        cmd = [
            str(ES_EXE),
            "-n", str(self._limit),
            "-sort", "date-modified-descending",
            "-dm",
            "-size",
            "-csv",
            "-full-path-and-name",
            "-no-header",
            "-path", str(watch_path),
            "ext:mp4;mov",
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=4.0,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            self.result_ready.emit("timeout", [], self._watch_dir)
            return
        except OSError:
            self.result_ready.emit("es_error", [], self._watch_dir)
            return

        if proc.returncode != 0:
            # es.exe returns non-zero (typically 8) when Everything IPC service isn't running
            self.result_ready.emit("everything_not_running", [], self._watch_dir)
            return

        raw = proc.stdout.decode("utf-8", errors="replace")
        rows = list(csv.reader(io.StringIO(raw)))
        items: list[TrackedVideo] = []
        for row in rows:
            if len(items) >= self._limit:
                break
            if len(row) < 3:
                continue
            _dm_str, sz_str, p_str = row[0].strip(), row[1].strip(), row[2].strip()
            if not p_str:
                continue
            p = Path(p_str)
            stat_path = p_str
            if sys.platform == "win32" and len(stat_path) >= 240 and not stat_path.startswith("\\\\?\\"):
                stat_path = "\\\\?\\" + stat_path
            try:
                st = os.stat(stat_path)
                sz = int(st.st_size)
                mt = float(st.st_mtime)
            except OSError:
                # Fallback to Everything's indexed size (works for cloud placeholders / locked files)
                try:
                    sz = int(sz_str)
                except ValueError:
                    sz = -1
                mt = 0.0
            items.append(
                TrackedVideo(
                    path=p,
                    name=p.name,
                    folder_label=short_folder_label(p, watch_path),
                    size_bytes=sz,
                    modified_ts=mt,
                )
            )
        self.result_ready.emit("ok", items, self._watch_dir)


class _MiniActionBtn(QPushButton):
    """Tiny pill action button inside a TrackerRowWidget."""

    def __init__(self, text: str, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(20)
        self.setFont(QFont(theme.APP_FONT_FAMILY, 8, QFont.Weight.DemiBold))
        self._apply_palette(theme.PALETTES[0])

    def _apply_palette(self, pal: theme.TabPalette) -> None:
        a = pal.accent_mid
        self.setStyleSheet(
            f"""
            QPushButton {{
                background-color: rgba(255, 255, 255, 16);
                color: #d8e4de;
                border: 1px solid rgba(255, 255, 255, 26);
                border-radius: 5px;
                padding: 0 6px;
            }}
            QPushButton:hover {{
                background-color: rgba({a.red()}, {a.green()}, {a.blue()}, 215);
                color: {pal.thumb_text.name()};
                border-color: transparent;
            }}
            QPushButton:disabled {{
                color: rgba(150, 165, 158, 95);
                background-color: rgba(255, 255, 255, 6);
                border-color: rgba(255, 255, 255, 10);
            }}
            """
        )


class TrackerRowWidget(QWidget):
    """Single video row with progressive rank opacity fade, quick actions, and native drag-out."""

    send_prep = pyqtSignal(Path)
    send_rev = pyqtSignal(Path)
    send_upscale = pyqtSignal(Path)
    reveal_requested = pyqtSignal(Path)

    def __init__(
        self,
        item: TrackedVideo,
        rank: int,
        total: int,
        palette: theme.TabPalette,
        upscaler_enabled: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self._rank = rank
        self._base_opacity = row_opacity_for_rank(rank, total)
        self._palette = palette
        self._upscaler_enabled = upscaler_enabled
        self._hovered = False
        self._drag_start: QPoint | None = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(str(item.path))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(11, 7, 9, 6)
        outer.setSpacing(3)

        # Row 1: Filename + Age · Size
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self._name_lbl = QLabel(item.name, self)
        self._name_lbl.setFont(
            QFont(theme.APP_FONT_FAMILY, 9, QFont.Weight.Bold if rank == 0 else QFont.Weight.DemiBold)
        )
        self._name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        top_row.addWidget(self._name_lbl, stretch=1)

        meta_str = f"{format_age(item.modified_ts)} · {format_size(item.size_bytes)}"
        self._meta_lbl = QLabel(meta_str, self)
        self._meta_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        self._meta_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        top_row.addWidget(self._meta_lbl)
        outer.addLayout(top_row)

        # Row 2: Folder label + mini quick-send actions
        bot_row = QHBoxLayout()
        bot_row.setContentsMargins(0, 0, 0, 0)
        bot_row.setSpacing(4)

        self._folder_lbl = QLabel(item.folder_label, self)
        self._folder_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        self._folder_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        bot_row.addWidget(self._folder_lbl, stretch=1)

        self._actions_wrap = QWidget(self)
        self._actions_wrap.setStyleSheet("background: transparent;")
        act_lay = QHBoxLayout(self._actions_wrap)
        act_lay.setContentsMargins(0, 0, 0, 0)
        act_lay.setSpacing(3)

        self._btn_prep = _MiniActionBtn("Prep", "Send to Omni Prep (Preparer)", self._actions_wrap)
        self._btn_rev = _MiniActionBtn("Rev", "Send to Omni Prep (Reverser)", self._actions_wrap)
        self._btn_up = _MiniActionBtn("Up", "Send to Upscaler", self._actions_wrap)
        self._btn_dir = _MiniActionBtn("Dir", "Reveal in Explorer", self._actions_wrap)
        self._btn_up.setEnabled(upscaler_enabled)

        self._btn_prep.clicked.connect(lambda: self.send_prep.emit(self.item.path))
        self._btn_rev.clicked.connect(lambda: self.send_rev.emit(self.item.path))
        self._btn_up.clicked.connect(lambda: self.send_upscale.emit(self.item.path))
        self._btn_dir.clicked.connect(lambda: self.reveal_requested.emit(self.item.path))

        for b in (self._btn_prep, self._btn_rev, self._btn_up, self._btn_dir):
            act_lay.addWidget(b)
        bot_row.addWidget(self._actions_wrap)
        outer.addLayout(bot_row)

        self._actions_wrap.setVisible(rank == 0)
        self._apply_colors()

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self._apply_colors()
        self.update()

    def _effective_alpha(self) -> float:
        return 1.0 if self._hovered else self._base_opacity

    def _apply_colors(self) -> None:
        a = self._effective_alpha()
        name_alpha = int(245 * a)
        meta_alpha = int(175 * a)
        folder_alpha = int(140 * a)
        if self._rank == 0 or self._hovered:
            name_col = QColor(238, 248, 243, name_alpha)
        else:
            name_col = QColor(208, 222, 215, name_alpha)
        self._name_lbl.setStyleSheet(
            f"color: rgba({name_col.red()}, {name_col.green()}, {name_col.blue()}, {name_col.alpha()}); background: transparent;"
        )
        sc = self._palette.subtitle_color
        self._meta_lbl.setStyleSheet(
            f"color: rgba({sc.red()}, {sc.green()}, {sc.blue()}, {meta_alpha}); background: transparent;"
        )
        self._folder_lbl.setStyleSheet(
            f"color: rgba({sc.red()}, {sc.green()}, {sc.blue()}, {folder_alpha}); background: transparent;"
        )
        for b in (self._btn_prep, self._btn_rev, self._btn_up, self._btn_dir):
            b._apply_palette(self._palette)
        self._elide_labels()

    def _elide_labels(self) -> None:
        avail_name = max(60, self.width() - self._meta_lbl.sizeHint().width() - 30)
        nf = self._name_lbl.fontMetrics()
        self._name_lbl.setText(nf.elidedText(self.item.name, Qt.TextElideMode.ElideMiddle, avail_name))
        avail_folder = max(40, self.width() - (132 if self._actions_wrap.isVisible() else 20) - 22)
        ff = self._folder_lbl.fontMetrics()
        self._folder_lbl.setText(ff.elidedText(self.item.folder_label, Qt.TextElideMode.ElideLeft, avail_folder))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide_labels()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._actions_wrap.setVisible(True)
        self._apply_colors()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._actions_wrap.setVisible(self._rank == 0)
        self._apply_colors()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if (event.position().toPoint() - self._drag_start).manhattanLength() >= 6:
                self._drag_start = None
                self.setCursor(Qt.CursorShape.OpenHandCursor)
                if self.item.path.exists():
                    drag = QDrag(self)
                    mime = QMimeData()
                    mime.setUrls([QUrl.fromLocalFile(str(self.item.path))])
                    drag.setMimeData(mime)
                    drag.exec(Qt.DropAction.CopyAction)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_start = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        a = self._effective_alpha()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        pal = self._palette

        if self._hovered:
            bg = QColor(pal.accent_start)
            bg.setAlpha(38)
            border = QColor(pal.accent_mid)
            border.setAlpha(155)
        elif self._rank == 0:
            bg = QColor(pal.accent_start)
            bg.setAlpha(30)
            border = QColor(pal.accent_mid)
            border.setAlpha(110)
        else:
            bg = QColor(255, 255, 255, int(10 * a))
            border = QColor(255, 255, 255, int(18 * a))

        if self.item.is_new and not self._hovered:
            border = QColor(pal.accent_end)
            border.setAlpha(int(215 * a))

        p.setPen(QPen(border, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 10.0, 10.0)

        # Crisp left accent bar on newest row (or hovered row)
        if self._rank == 0 or self._hovered:
            bar_grad = QLinearGradient(0, rect.top() + 8, 0, rect.bottom() - 8)
            bar_grad.setColorAt(0.0, pal.accent_start)
            bar_grad.setColorAt(1.0, pal.accent_end)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_grad)
            p.drawRoundedRect(QRectF(2.5, rect.top() + 10, 3.0, rect.height() - 20), 1.5, 1.5)


class LiveVideoTrackerDrawer(QWidget):
    """Right-side 320px live drawer showing the 10 newest .mp4 / .mov files with fade."""

    send_prep = pyqtSignal(Path)
    send_rev = pyqtSignal(Path)
    send_upscale = pyqtSignal(Path)
    new_files_detected = pyqtSignal(int)

    def __init__(
        self,
        palette: theme.TabPalette,
        upscaler_enabled: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._upscaler_enabled = upscaler_enabled
        self._watch_dir = load_tracker_watch_dir()
        self._worker: VideoTrackerWorker | None = None
        self._seen_paths: set[str] | None = None
        self._items: list[TrackedVideo] = []
        self._rows: list[TrackerRowWidget] = []
        self._status = "loading"
        self._pulse = 0.0

        self.setFixedWidth(DRAWER_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._build_ui()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self.poll_now)
        self._poll_timer.start()

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(60)
        self._pulse_timer.timeout.connect(self._on_pulse)
        self._pulse_timer.start()

        # Immediate first fetch
        QTimer.singleShot(150, self.poll_now)

    def _build_ui(self) -> None:
        main = QVBoxLayout(self)
        main.setContentsMargins(14, 12, 16, 12)
        main.setSpacing(8)

        # Header row: Title + live dot
        hdr = QHBoxLayout()
        hdr.setContentsMargins(2, 2, 2, 0)
        hdr.setSpacing(6)

        self._dot_lbl = _StatusDot(self._palette, self)
        hdr.addWidget(self._dot_lbl)

        self._title_lbl = QLabel("Live Video Tracker", self)
        self._title_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 12, QFont.Weight.Bold))
        hdr.addWidget(self._title_lbl, stretch=1)

        self._refresh_btn = _RefreshIconBtn(self._palette, self)
        self._refresh_btn.setToolTip("Refresh now")
        self._refresh_btn.clicked.connect(self.poll_now)
        hdr.addWidget(self._refresh_btn)
        main.addLayout(hdr)

        # Clickable folder chip (default D:\Dropbox)
        self._dir_btn = QPushButton(self._watch_dir, self)
        self._dir_btn.setFixedHeight(26)
        self._dir_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._dir_btn.setToolTip("Click to change watched folder")
        self._dir_btn.setFont(QFont(theme.APP_FONT_FAMILY, 8, QFont.Weight.Medium))
        self._dir_btn.clicked.connect(self._pick_watch_dir)
        main.addWidget(self._dir_btn)

        # Scroll area for up to 10 rows (no scrollbar clutter when height fits)
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            """
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical { background: transparent; width: 5px; margin: 2px 0; }
            QScrollBar::handle:vertical { background: rgba(180, 200, 190, 60); border-radius: 2px; min-height: 20px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            """
        )

        self._feed_host = QWidget()
        self._feed_host.setStyleSheet("background: transparent;")
        self._feed_lay = QVBoxLayout(self._feed_host)
        self._feed_lay.setContentsMargins(0, 2, 2, 2)
        self._feed_lay.setSpacing(6)
        self._feed_lay.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self._feed_lay.addStretch(1)
        self._scroll.setWidget(self._feed_host)
        main.addWidget(self._scroll, stretch=1)

        # Unavailable / empty status card
        self._state_box = QWidget(self)
        self._state_box.setStyleSheet("background: transparent;")
        sb_lay = QVBoxLayout(self._state_box)
        sb_lay.setContentsMargins(12, 24, 12, 24)
        sb_lay.setSpacing(8)
        sb_lay.addStretch(1)

        self._state_title = QLabel("Scanning…", self._state_box)
        self._state_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._state_title.setFont(QFont(theme.APP_FONT_FAMILY, 11, QFont.Weight.Bold))
        sb_lay.addWidget(self._state_title)

        self._state_sub = QLabel("", self._state_box)
        self._state_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._state_sub.setWordWrap(True)
        self._state_sub.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        sb_lay.addWidget(self._state_sub)

        self._state_action_btn = QPushButton("Choose Folder", self._state_box)
        self._state_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._state_action_btn.setFixedHeight(30)
        self._state_action_btn.clicked.connect(self._pick_watch_dir)
        self._state_action_btn.hide()
        sb_lay.addWidget(self._state_action_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        sb_lay.addStretch(1)
        self._state_box.hide()
        main.addWidget(self._state_box, stretch=1)

        # Compact footer
        self._footer_lbl = QLabel("Live · 2s   ·   MP4 / MOV   ·   10 latest", self)
        self._footer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._footer_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        main.addWidget(self._footer_lbl)

        self.set_palette(self._palette)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self._dot_lbl.set_palette(palette)
        self._title_lbl.setStyleSheet(f"color: {palette.accent_end.name()}; background: transparent;")
        sc = palette.subtitle_color
        tb = palette.track_border
        self._refresh_btn.set_palette(palette)
        self._dir_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: rgba(10, 14, 12, 140);
                color: #cbd8d2;
                border: 1px solid {tb.name()};
                border-radius: 7px;
                padding: 0 9px;
                text-align: left;
            }}
            QPushButton:hover {{
                border-color: {palette.accent_mid.name()};
                color: #ffffff;
            }}
            """
        )
        self._state_title.setStyleSheet("color: #d1ddd7; background: transparent;")
        self._state_sub.setStyleSheet(f"color: {sc.name()}; background: transparent;")
        self._state_action_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {palette.accent_start.name()};
                color: {palette.thumb_text.name()};
                border: none;
                border-radius: 7px;
                padding: 0 14px;
                font-weight: 700;
                font-size: 11px;
            }}
            QPushButton:hover {{
                background: {palette.accent_end.name()};
            }}
            """
        )
        fc = palette.footer_color
        self._footer_lbl.setStyleSheet(
            f"color: rgba({fc.red()}, {fc.green()}, {fc.blue()}, {fc.alpha()}); background: transparent;"
        )
        for row in self._rows:
            row.set_palette(palette)
        self.update()

    def _on_pulse(self) -> None:
        self._pulse = (self._pulse + 0.12) % (2.0 * math.pi)
        self._dot_lbl.set_pulse(self._pulse, active=(self._status == "ok"))

    def _pick_watch_dir(self) -> None:
        start = self._watch_dir if Path(self._watch_dir).exists() else "D:\\"
        picked = QFileDialog.getExistingDirectory(self, "Choose Folder to Track", start)
        if picked:
            self._watch_dir = str(Path(picked))
            save_tracker_watch_dir(self._watch_dir)
            self._dir_btn.setText(self._watch_dir)
            self._seen_paths = None  # reset new-item diff for fresh root
            self.poll_now()

    def poll_now(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = VideoTrackerWorker(self._watch_dir, MAX_ITEMS, self)
        self._worker.result_ready.connect(self._on_poll_result)
        self._worker.start()

    def _on_poll_result(self, status: str, items: list, watch_dir: str) -> None:
        if watch_dir != self._watch_dir:
            return
        self._status = status

        if status != "ok":
            self._show_state_message(status)
            return

        if not items:
            self._clear_rows()
            self._scroll.hide()
            self._state_box.show()
            self._state_title.setText("No Videos Found")
            self._state_sub.setText(f"No .mp4 or .mov files indexed in:\n{self._watch_dir}")
            self._state_action_btn.show()
            return

        # Detect newly arrived paths (skip initial load burst)
        cur_keys = [str(it.path) for it in items]
        new_count = 0
        new_set: set[str] = set()
        if self._seen_paths is not None:
            for k in cur_keys:
                if k not in self._seen_paths:
                    new_set.add(k)
            new_count = len(new_set)
        self._seen_paths = set(cur_keys)

        tagged = [
            TrackedVideo(
                path=it.path,
                name=it.name,
                folder_label=it.folder_label,
                size_bytes=it.size_bytes,
                modified_ts=it.modified_ts,
                is_new=(str(it.path) in new_set),
            )
            for it in items
        ]

        # Skip redundant DOM rebuild if exact same list + timestamps (saves CPU & keeps hover crisp)
        sig = [(str(it.path), it.modified_ts, it.size_bytes) for it in tagged]
        prev_sig = [(str(it.path), it.modified_ts, it.size_bytes) for it in self._items]
        self._items = tagged
        self._state_box.hide()
        self._scroll.show()

        if sig != prev_sig:
            self._rebuild_rows(tagged)
        if new_count > 0:
            self.new_files_detected.emit(new_count)

    def _show_state_message(self, status: str) -> None:
        self._clear_rows()
        self._scroll.hide()
        self._state_box.show()
        self._state_action_btn.hide()
        if status == "everything_not_running":
            self._state_title.setText("Everything Not Running")
            self._state_sub.setText("Start the Voidtools Everything app\nto enable instant live video tracking.")
        elif status == "folder_missing":
            self._state_title.setText("Folder Not Found")
            self._state_sub.setText(f"{self._watch_dir}\ndoes not exist on this PC.")
            self._state_action_btn.show()
        elif status == "es_missing":
            self._state_title.setText("es.exe Missing")
            self._state_sub.setText("Expected bundled CLI at:\nbin\\es.exe")
        else:
            self._state_title.setText("Tracker Unavailable")
            self._state_sub.setText("Retrying automatically every 2 seconds…")

    def _clear_rows(self) -> None:
        for row in self._rows:
            row.hide()
            self._feed_lay.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()

    def _rebuild_rows(self, items: list[TrackedVideo]) -> None:
        self._clear_rows()
        total = len(items)
        for rank, it in enumerate(items):
            row = TrackerRowWidget(
                item=it,
                rank=rank,
                total=total,
                palette=self._palette,
                upscaler_enabled=self._upscaler_enabled,
                parent=self._feed_host,
            )
            row.send_prep.connect(self.send_prep.emit)
            row.send_rev.connect(self.send_rev.emit)
            row.send_upscale.connect(self.send_upscale.emit)
            row.reveal_requested.connect(reveal_in_explorer)
            self._feed_lay.insertWidget(rank, row)
            self._rows.append(row)

    def shutdown(self) -> None:
        self._poll_timer.stop()
        self._pulse_timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(800)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Subtle vertical divider on left separating drawer from main tool area
        col = QColor(self._palette.track_border)
        col.setAlpha(185)
        p.setPen(QPen(col, 1.0))
        p.drawLine(QPointF(0.5, 16.0), QPointF(0.5, self.height() - 16.0))


class _RefreshIconBtn(QPushButton):
    """Crisp vector refresh icon button (zero missing font glyph issues)."""

    def __init__(self, palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._palette = palette
        self._hovered = False
        self.setFixedSize(26, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._palette
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if self._hovered:
            bg = QColor(pal.accent_start)
            bg.setAlpha(48)
            bd = QColor(pal.accent_mid)
        else:
            bg = QColor(255, 255, 255, 14)
            bd = QColor(pal.track_border)
        p.setPen(QPen(bd, 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 7.0, 7.0)

        fg = QColor("#ffffff") if self._hovered else QColor(pal.subtitle_color)
        pen = QPen(fg, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc_rect = QRectF(rect.center().x() - 5.2, rect.center().y() - 5.2, 10.4, 10.4)
        p.drawArc(arc_rect, 45 * 16, 275 * 16)
        # Arrow head at top-right of arc
        ax, ay = rect.center().x() + 3.6, rect.center().y() - 3.6
        arrow = QPainterPath()
        arrow.moveTo(ax - 3.4, ay - 0.1)
        arrow.lineTo(ax + 0.5, ay + 0.2)
        arrow.lineTo(ax + 0.1, ay - 3.6)
        p.drawPath(arrow)


class _StatusDot(QWidget):
    def __init__(self, palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._pulse = 0.0
        self._active = False
        self.setFixedSize(10, 10)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def set_pulse(self, phase: float, active: bool) -> None:
        self._pulse = phase
        self._active = active
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() * 0.5, self.height() * 0.5
        if self._active:
            glow = 0.55 + 0.45 * math.sin(self._pulse)
            halo = QColor(self._palette.accent_end)
            halo.setAlpha(int(95 * glow))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(cx, cy), 4.6, 4.6)
            p.setBrush(self._palette.accent_end)
            p.drawEllipse(QPointF(cx, cy), 2.7, 2.7)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#64746c"))
            p.drawEllipse(QPointF(cx, cy), 2.6, 2.6)


class TrackerEdgeHandle(QWidget):
    """Thin vertical right-edge handle: hover (140ms) or click to open; click to close."""

    open_requested = pyqtSignal()
    toggle_requested = pyqtSignal()

    def __init__(self, palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._is_open = False
        self._hovered = False
        self._has_unread = False
        self._pulse = 0.0
        self.setFixedWidth(14)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Live Video Tracker (Ctrl+T)")

        self._hover_open_timer = QTimer(self)
        self._hover_open_timer.setSingleShot(True)
        self._hover_open_timer.setInterval(140)
        self._hover_open_timer.timeout.connect(self._on_hover_open)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(60)
        self._pulse_timer.timeout.connect(self._on_pulse)
        self._pulse_timer.start()

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def set_drawer_open(self, opened: bool) -> None:
        self._is_open = opened
        if opened:
            self._has_unread = False
            self._hover_open_timer.stop()
        self.update()

    def mark_unread(self) -> None:
        if not self._is_open:
            self._has_unread = True
            self.update()

    def _on_pulse(self) -> None:
        if self._has_unread:
            self._pulse = (self._pulse + 0.14) % (2.0 * math.pi)
            self.update()

    def _on_hover_open(self) -> None:
        if self._hovered and not self._is_open:
            self.open_requested.emit()

    def enterEvent(self, event) -> None:
        self._hovered = True
        if not self._is_open:
            self._hover_open_timer.start()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_open_timer.stop()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._hover_open_timer.stop()
            self.toggle_requested.emit()
            event.accept()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() * 0.5, self.height() * 0.5
        pal = self._palette

        # Subtle centered vertical capsule grip
        gh = 96.0 if self._hovered else 72.0
        gw = 4.6 if self._hovered else 3.4
        grip_rect = QRectF(cx - gw * 0.5, cy - gh * 0.5, gw, gh)

        if self._hovered or self._is_open:
            grad = QLinearGradient(0, grip_rect.top(), 0, grip_rect.bottom())
            grad.setColorAt(0.0, pal.accent_start)
            grad.setColorAt(1.0, pal.accent_end)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.setOpacity(0.95 if self._hovered else 0.58)
            p.drawRoundedRect(grip_rect, gw * 0.5, gw * 0.5)
        else:
            col = QColor(pal.accent_mid)
            col.setAlpha(95)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(grip_rect, gw * 0.5, gw * 0.5)

        # Notification dot when brand-new video lands while closed
        if self._has_unread and not self._is_open:
            glow = 0.55 + 0.45 * math.sin(self._pulse)
            dc = QColor(pal.accent_end)
            dc.setAlpha(int(175 + 80 * glow))
            p.setOpacity(1.0)
            p.setBrush(dc)
            p.drawEllipse(QPointF(cx, grip_rect.top() - 12.0), 3.3 + glow * 0.6, 3.3 + glow * 0.6)
