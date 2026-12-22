"""Borderless PyQt6 Single-File Desktop App for Omni Flash 1.2 Video Preparer & Reverser."""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, QObject, QRect, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.ffmpeg_runner import JobCancelledError, prepare_video, reverse_video
from core.frame_math import calc_speed_frames, calc_target_frames, parse_fps, parse_speed
from core.history import HistoryStore, write_sidecar
from core.probe import VideoInfo, probe_video
from ui.overlays import CloseMorphOverlay, LaunchMorphOverlay, RenderingOverlay
from ui.queue_cards import (
    AMBER_VALUE,
    BOUNCE_DISPLAY,
    HistoryPanel,
    SingleFileDropCard,
    control_qss,
    format_inverse_speed,
    small_btn_qss,
)
from ui.theme import ThemeManager, ThemePalette
from ui.widgets import (
    APP_FONT,
    AnimatedStrokeRadio,
    DotsBackgroundRoot,
    DraggableHeader,
    FullWindowDropOverlay,
    ModeSwitch,
    TactileActionButton,
    load_app_font,
    set_window_topmost,
)

APP_ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
FONTS_DIR = APP_ROOT / "fonts"
DATA_DIR = APP_ROOT / "data"
DEFAULT_OUTPUTS_DIR = APP_ROOT / "outputs"
CONFIG_PATH = DATA_DIR / "config.json"
BUILD_DATE = "2026.12.18"

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv",
    ".flv", ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".mxf",
}


def load_config() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    cfg = {
        "output_dir": str(DEFAULT_OUTPUTS_DIR),
        "save_next_to_source": True,
        "write_sidecar": True,
        "theme": "emerald",
    }
    if CONFIG_PATH.is_file():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def first_supported_video(paths: list[Path]) -> Optional[Path]:
    for p in paths:
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS:
            return p
        if p.is_dir():
            try:
                for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                    if child.is_file() and child.suffix.lower() in VIDEO_EXTENSIONS:
                        return child
            except OSError:
                continue
    return None


def resolve_unique_output(out_dir: Path, filename: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = out_dir / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    idx = 2
    while True:
        alt = out_dir / f"{stem}_v{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def reveal_in_explorer(target: Path) -> None:
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target.resolve())])
        else:
            target.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer", str(target.resolve())])


class SingleProbeWorker(QThread):
    probed = pyqtSignal(str, Path, object, object, str)  # kind, path, VideoInfo|None, match|None, err

    def __init__(self, kind: str, path: Path, history_store: HistoryStore):
        super().__init__()
        self._kind = kind
        self._path = path
        self._history = history_store

    def run(self) -> None:
        try:
            info = probe_video(self._path)
            match = self._history.find_match(self._path.name, self._path) if self._kind == "rev" else None
            self.probed.emit(self._kind, self._path, info, match, "")
        except Exception as exc:
            self.probed.emit(self._kind, self._path, None, None, str(exc))


class SingleProcessWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_job = pyqtSignal(str, str, object, str)  # kind, status ('done'|'cancelled'|'error'), out_path|None, msg

    def __init__(self, kind: str, params: dict, history_store: HistoryStore):
        super().__init__()
        self._kind = kind
        self._params = params
        self._history = history_store
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            src: Path = self._params["path"]
            info: VideoInfo = self._params["info"]
            out_dir: Path = self._params["out_dir"]

            def on_prog(pct: float, done: int, tot: int) -> None:
                self.progress.emit(int(pct), f"Processing {src.name} — {done}/{tot}f ({pct:.0f}%)")

            if self._kind == "prep":
                sp = parse_speed(self._params["speed"])
                bounce_mode = self._params["bounce_mode"]
                add_extra = self._params["add_extra"]
                custom_val = self._params["custom_target"]
                write_meta = self._params["write_sidecar"]

                speed_frames = calc_speed_frames(info.frame_count, sp)
                target = calc_target_frames(speed_frames, add_extra, custom_val)
                pad = max(0, target - speed_frames)
                out_path = resolve_unique_output(out_dir, f"{src.stem}_prep_24fps_{target}f.mp4")

                prepare_video(
                    src,
                    out_path,
                    bounce_mode=bounce_mode,
                    add_extra_second=add_extra,
                    custom_target_frames=custom_val,
                    speed=sp,
                    video_info=info,
                    on_progress=on_prog,
                    cancel_event=self._cancel_event,
                )

                fx_parts: list[str] = []
                if abs(sp - 1.0) >= 1e-6:
                    fx_parts.append(f"speed {sp:g}x")
                fx_parts.append(BOUNCE_DISPLAY.get(bounce_mode, bounce_mode))
                if pad > 0:
                    fx_parts.append(f"+{pad}f bounce")
                elif target < speed_frames:
                    fx_parts.append(f"-{speed_frames - target}f trim")

                rec = self._history.add_record(
                    source_filename=src.name,
                    source_frames=info.frame_count,
                    source_fps_rational=info.fps_rational,
                    source_fps_display=info.fps_display,
                    target_frames=target,
                    bounce_mode=bounce_mode,
                    output_filename=out_path.name,
                    output_path=str(out_path.resolve()),
                    speed=sp,
                    speed_frames=speed_frames,
                    kind="prep",
                    target_fps_display="24",
                    effects_summary=" · ".join(fx_parts),
                )
                if write_meta:
                    write_sidecar(out_path, rec)
                self.progress.emit(100, f"Saved: {out_path.name}")
                self.finished_job.emit("prep", "done", out_path, f"Saved to {out_path.name}")

            else:
                target_fps = self._params["target_fps"]
                fps_num, fps_den = parse_fps(target_fps)
                fps_label = str(fps_num) if fps_den == 1 else f"{fps_num / fps_den:.3f}"
                sp = parse_speed(self._params["speed"])
                del_pad = self._params["delete_padding"]
                keep_f = self._params["keep_frames"]
                trim_k = self._params["trim_last_frames"]

                post_trim = info.frame_count
                if del_pad:
                    if keep_f is not None:
                        post_trim = max(1, min(keep_f, info.frame_count))
                    elif trim_k is not None:
                        post_trim = max(1, info.frame_count - trim_k)
                exp_f = calc_speed_frames(post_trim, sp)
                trimmed = info.frame_count - post_trim
                out_path = resolve_unique_output(out_dir, f"{src.stem}_rev_{fps_label}fps_{exp_f}f.mp4")

                res = reverse_video(
                    src,
                    out_path,
                    target_fps=target_fps,
                    delete_padding=del_pad,
                    keep_frames=keep_f,
                    trim_last_frames=trim_k,
                    speed=sp,
                    video_info=info,
                    on_progress=on_prog,
                    cancel_event=self._cancel_event,
                )

                fx_parts = []
                if abs(sp - 1.0) >= 1e-6:
                    fx_parts.append(f"speed {sp:g}x")
                if trimmed > 0:
                    fx_parts.append(f"-{trimmed}f trim")
                else:
                    fx_parts.append("FPS only")

                self._history.add_record(
                    source_filename=src.name,
                    source_frames=info.frame_count,
                    source_fps_rational=info.fps_rational,
                    source_fps_display=info.fps_display,
                    target_frames=res["output"]["frame_count"],
                    bounce_mode="",
                    output_filename=out_path.name,
                    output_path=str(out_path.resolve()),
                    speed=sp,
                    speed_frames=post_trim,
                    kind="rev",
                    target_fps_display=fps_label,
                    effects_summary=" · ".join(fx_parts),
                )
                self.progress.emit(100, f"Saved: {out_path.name}")
                self.finished_job.emit("rev", "done", out_path, f"Saved to {out_path.name}")

        except JobCancelledError:
            self.progress.emit(0, "Cancelled.")
            self.finished_job.emit(self._kind, "cancelled", None, "Cancelled.")
        except Exception as exc:
            self.progress.emit(0, f"Error: {exc}")
            self.finished_job.emit(self._kind, "error", None, str(exc))


class FramelessResizeFilter(QObject):
    """Enables native 8-edge and corner resizing on a FramelessWindowHint window."""

    MARGIN = 8

    def __init__(self, window: QMainWindow):
        super().__init__(window)
        self._win = window
        self._resizing_edges = Qt.Edge(0)
        self._start_global = None
        self._start_geom = QRect()
        self._cursor_overridden = False

    def _edges_at(self, local_pos) -> Qt.Edge:
        x, y = local_pos.x(), local_pos.y()
        w, h = self._win.width(), self._win.height()
        m = self.MARGIN
        edges = Qt.Edge(0)
        if x <= m:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - m:
            edges |= Qt.Edge.RightEdge
        if y <= m:
            edges |= Qt.Edge.TopEdge
        elif y >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _cursor_for_edges(self, edges: Qt.Edge) -> Optional[Qt.CursorShape]:
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, obj, event) -> bool:
        if not isinstance(obj, QWidget) or obj.window() is not self._win:
            return False
        etype = event.type()

        if etype == QEvent.Type.MouseMove:
            if self._resizing_edges != Qt.Edge(0) and self._start_global is not None:
                delta = event.globalPosition().toPoint() - self._start_global
                g = QRect(self._start_geom)
                min_w, min_h = self._win.minimumWidth(), self._win.minimumHeight()
                if self._resizing_edges & Qt.Edge.RightEdge:
                    g.setRight(g.left() + max(min_w, self._start_geom.width() + delta.x()) - 1)
                if self._resizing_edges & Qt.Edge.BottomEdge:
                    g.setBottom(g.top() + max(min_h, self._start_geom.height() + delta.y()) - 1)
                if self._resizing_edges & Qt.Edge.LeftEdge:
                    new_left = min(self._start_geom.right() - min_w + 1, self._start_geom.left() + delta.x())
                    g.setLeft(new_left)
                if self._resizing_edges & Qt.Edge.TopEdge:
                    new_top = min(self._start_geom.bottom() - min_h + 1, self._start_geom.top() + delta.y())
                    g.setTop(new_top)
                self._win.setGeometry(g)
                return True

            if event.buttons() == Qt.MouseButton.NoButton:
                local = self._win.mapFromGlobal(event.globalPosition().toPoint())
                cursor = self._cursor_for_edges(self._edges_at(local))
                if cursor is not None:
                    self._win.setCursor(cursor)
                    self._cursor_overridden = True
                elif self._cursor_overridden:
                    self._win.unsetCursor()
                    self._cursor_overridden = False
            return False

        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            local = self._win.mapFromGlobal(event.globalPosition().toPoint())
            edges = self._edges_at(local)
            if edges != Qt.Edge(0):
                handle = self._win.windowHandle()
                if handle is not None and handle.startSystemResize(edges):
                    return True
                self._resizing_edges = edges
                self._start_global = event.globalPosition().toPoint()
                self._start_geom = QRect(self._win.geometry())
                return True

        if etype == QEvent.Type.MouseButtonRelease and self._resizing_edges != Qt.Edge(0):
            self._resizing_edges = Qt.Edge(0)
            self._start_global = None
            return True

        return False


class MainWindow(QMainWindow):
    """Frameless, translucent, single-file Omni Flash 1.2 Studio Window."""

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.history = HistoryStore(DATA_DIR / "history.json")
        self.theme_mgr = ThemeManager(self.cfg.get("theme", "emerald"))
        self.theme_mgr.theme_changed.connect(self._on_theme_changed)

        self.setWindowTitle("OMNI PREPARER")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.setMinimumSize(560, 620)
        self.resize(740, 820)
        icon_path = APP_ROOT / "icon.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))

        # Single active file state per mode
        self.prep_path: Optional[Path] = None
        self.prep_info: Optional[VideoInfo] = None
        self.prep_last_out: Optional[Path] = None

        self.rev_path: Optional[Path] = None
        self.rev_info: Optional[VideoInfo] = None
        self.rev_last_out: Optional[Path] = None
        self.rev_match_label: str = "Manual / Unmatched"

        self.probe_worker: Optional[SingleProbeWorker] = None
        self.worker: Optional[SingleProcessWorker] = None
        self._launch_played = False
        self._closing_anim_active = False
        self._allow_immediate_close = False

        self._setup_ui()
        self._apply_theme_styles(self.theme_mgr.palette)
        self._refresh_history()
        self._update_primary_button()
        self._restore_window_geometry()

    def _setup_ui(self) -> None:
        self.setMouseTracking(True)
        self.root = DotsBackgroundRoot(self.theme_mgr)
        self.root.setMouseTracking(True)
        self.setCentralWidget(self.root)

        main_lay = QVBoxLayout(self.root)
        main_lay.setContentsMargins(18, 12, 18, 14)
        main_lay.setSpacing(10)

        # 1. Integrated Frameless Header
        self.header = DraggableHeader(
            self,
            self.theme_mgr,
            title="OMNI PREPARER",
            subtitle=f"Omni Flash 1.2 · AE 1:1 24fps + Speed + Bounce · MP4 20 Mbps · build {BUILD_DATE}",
        )
        main_lay.addWidget(self.header)

        # 2. Fluid 500ms Mode Switch
        self.mode_switch = ModeSwitch(("1. Preparer (Pre-Omni)", "2. Reverser (Post-Omni)"), self.theme_mgr)
        self.mode_switch.mode_changed.connect(self._on_mode_changed)
        main_lay.addWidget(self.mode_switch)

        # 3. Stacked Mode Pages (Single-File Card + Direct Live Controls)
        self.pages = QStackedWidget()
        self.pages.setStyleSheet("background: transparent;")
        self.pages.addWidget(self._build_preparer_page())
        self.pages.addWidget(self._build_reverser_page())
        main_lay.addWidget(self.pages)

        # 4. Output Location Bar (Default: Same folder as source)
        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        self.same_dir_cb = QCheckBox("Output next to source")
        self.same_dir_cb.setChecked(bool(self.cfg.get("save_next_to_source", True)))
        self.same_dir_cb.toggled.connect(self._on_same_dir_toggled)

        self.out_edit = QLineEdit(self.cfg.get("output_dir", str(DEFAULT_OUTPUTS_DIR)))
        self.out_edit.editingFinished.connect(self._save_output_dir)

        self.browse_out_btn = QPushButton("Browse")
        self.browse_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_out_btn.clicked.connect(self._pick_output_dir)

        self.sidecar_cb = QCheckBox("Sidecar JSON")
        self.sidecar_cb.setChecked(bool(self.cfg.get("write_sidecar", True)))
        self.sidecar_cb.toggled.connect(self._on_sidecar_toggled)

        out_row.addWidget(self.same_dir_cb)
        out_row.addWidget(self.out_edit, stretch=1)
        out_row.addWidget(self.browse_out_btn)
        out_row.addWidget(self.sidecar_cb)
        main_lay.addLayout(out_row)
        self._sync_output_bar_enabled()

        # 5. Inline History Panel (replaces log)
        self.history_panel = HistoryPanel(self.theme_mgr)
        self.history_panel.reveal_requested.connect(reveal_in_explorer)
        self.history_panel.load_in_reverser_requested.connect(self._send_to_reverser)
        self.history_panel.delete_requested.connect(self._delete_history_record)
        self.history_panel.clear_requested.connect(self._clear_history)
        main_lay.addWidget(self.history_panel, stretch=1)

        # 6. Status + Progress + Tactile Primary Action
        self.status_lbl = QLabel("Drop a video anywhere to start")
        self.status_lbl.setFont(QFont(APP_FONT, 9))
        main_lay.addWidget(self.status_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        main_lay.addWidget(self.progress_bar)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.action_btn = TactileActionButton("Prepare Video", self.theme_mgr)
        self.action_btn.clicked.connect(self._on_primary_action)
        bottom_row.addWidget(self.action_btn, stretch=1)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        bottom_row.addWidget(grip, alignment=Qt.AlignmentFlag.AlignBottom)
        main_lay.addLayout(bottom_row)

        self.drop_overlay = FullWindowDropOverlay(self.root, self.theme_mgr)

        # Signature motion choreography overlays
        self.render_overlay = RenderingOverlay(self.root, self, self.theme_mgr)
        self.render_overlay.cancel_requested.connect(self._on_cancel_requested)
        self.render_overlay.ok_requested.connect(self._on_overlay_ok)
        self.render_overlay.minimize_requested.connect(self.showMinimized)
        self.render_overlay.close_requested.connect(self.close)

        self.launch_overlay = LaunchMorphOverlay(self.root, self.theme_mgr)
        self.close_overlay = CloseMorphOverlay(self.root, self.theme_mgr)
        self.close_overlay.finished.connect(self._on_close_morph_done)

    def _build_preparer_page(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.prep_card = SingleFileDropCard(
            "+",
            "Drop a source video here, or click to browse\nAny FPS & duration → Speed → 1:1 24 fps + bounce padding",
            self.theme_mgr,
            show_timeline=True,
        )
        self.prep_card.pick_requested.connect(lambda: self._browse_video("prep"))
        self.prep_card.clear_requested.connect(self._clear_prep_file)
        self.prep_card.reveal_requested.connect(reveal_in_explorer)
        self.prep_card.send_to_reverser_requested.connect(self._send_to_reverser)
        lay.addWidget(self.prep_card)

        # Orbiting-stroke Bounce Mode Radios (live)
        radio_row = QHBoxLayout()
        radio_row.setSpacing(8)
        self.bounce_group = QButtonGroup(self)
        self.rb_mirror = AnimatedStrokeRadio("Mirror Repeat", self.theme_mgr)
        self.rb_ping = AnimatedStrokeRadio("Smooth Ping-Pong", self.theme_mgr)
        self.rb_freeze = AnimatedStrokeRadio("Freeze Last", self.theme_mgr)
        self.rb_mirror.setChecked(True)
        for rb in (self.rb_mirror, self.rb_ping, self.rb_freeze):
            self.bounce_group.addButton(rb)
            rb.toggled.connect(self._refresh_prep_card)
            radio_row.addWidget(rb)
        lay.addLayout(radio_row)

        # Speed + Presets + +1s + Custom Target (live)
        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        self.prep_speed_lbl = QLabel("Speed")
        self.prep_speed_edit = QLineEdit("1")
        self.prep_speed_edit.setFixedWidth(54)
        self.prep_speed_edit.textChanged.connect(self._refresh_prep_card)
        ctrl.addWidget(self.prep_speed_lbl)
        ctrl.addWidget(self.prep_speed_edit)

        self.prep_speed_chips: list[QPushButton] = []
        for sp_txt in ("0.5", "0.75", "1", "1.5", "2"):
            btn = QPushButton(f"{sp_txt}x")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, v=sp_txt: self.prep_speed_edit.setText(v))
            self.prep_speed_chips.append(btn)
            ctrl.addWidget(btn)

        self.prep_extra_cb = QCheckBox("+1s (+24f)")
        self.prep_extra_cb.toggled.connect(self._refresh_prep_card)
        ctrl.addWidget(self.prep_extra_cb)

        self.prep_custom_lbl = QLabel("Custom f")
        self.prep_custom_edit = QLineEdit("")
        self.prep_custom_edit.setFixedWidth(60)
        self.prep_custom_edit.setPlaceholderText("Auto")
        self.prep_custom_edit.textChanged.connect(self._refresh_prep_card)
        ctrl.addWidget(self.prep_custom_lbl)
        ctrl.addWidget(self.prep_custom_edit)
        ctrl.addStretch(1)
        lay.addLayout(ctrl)

        return page

    def _build_reverser_page(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.rev_card = SingleFileDropCard(
            "↺",
            "Drop a generated Omni video here, or click to browse\nAuto-matches History / Sidecar JSON, or pick Original Video below",
            self.theme_mgr,
            show_timeline=False,
        )
        self.rev_card.pick_requested.connect(lambda: self._browse_video("rev"))
        self.rev_card.clear_requested.connect(self._clear_rev_file)
        self.rev_card.reveal_requested.connect(reveal_in_explorer)
        lay.addWidget(self.rev_card)

        # Match row: History dropdown + Pick Original Video + match label
        match_row = QHBoxLayout()
        match_row.setSpacing(8)
        self.rev_match_lbl = QLabel("Match")
        self.rev_hist_combo = QComboBox()
        self.rev_hist_combo.setMinimumWidth(210)
        self.rev_hist_combo.currentIndexChanged.connect(self._on_rev_history_picked)

        self.rev_ref_btn = QPushButton("Pick Original Video")
        self.rev_ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rev_ref_btn.clicked.connect(self._pick_reference_video)

        self.rev_match_badge = QLabel("")
        self.rev_match_badge.setFont(QFont(APP_FONT, 8, QFont.Weight.Medium))

        match_row.addWidget(self.rev_match_lbl)
        match_row.addWidget(self.rev_hist_combo)
        match_row.addWidget(self.rev_ref_btn)
        match_row.addWidget(self.rev_match_badge, stretch=1)
        lay.addLayout(match_row)

        # Target FPS + presets
        fps_row = QHBoxLayout()
        fps_row.setSpacing(6)
        self.rev_fps_lbl = QLabel("Target FPS")
        self.rev_fps_edit = QLineEdit("25")
        self.rev_fps_edit.setFixedWidth(60)
        self.rev_fps_edit.textChanged.connect(self._refresh_rev_card)
        fps_row.addWidget(self.rev_fps_lbl)
        fps_row.addWidget(self.rev_fps_edit)

        self.rev_fps_chips: list[QPushButton] = []
        for fps_txt in ("23.976", "24", "25", "29.97", "30", "50", "60"):
            btn = QPushButton(fps_txt)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, v=fps_txt: self.rev_fps_edit.setText(v))
            self.rev_fps_chips.append(btn)
            fps_row.addWidget(btn)
        fps_row.addStretch(1)
        lay.addLayout(fps_row)

        # Speed + Delete Padding + Keep N / Trim K
        sp_row = QHBoxLayout()
        sp_row.setSpacing(6)
        self.rev_speed_lbl = QLabel("Speed")
        self.rev_speed_edit = QLineEdit("1")
        self.rev_speed_edit.setFixedWidth(54)
        self.rev_speed_edit.textChanged.connect(self._refresh_rev_card)
        sp_row.addWidget(self.rev_speed_lbl)
        sp_row.addWidget(self.rev_speed_edit)

        self.rev_speed_chips: list[QPushButton] = []
        for sp_txt, lbl in (("1", "1x"), ("1.3333", "1.33x"), ("1.5", "1.5x"), ("2", "2x")):
            btn = QPushButton(lbl)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, v=sp_txt: self.rev_speed_edit.setText(v))
            self.rev_speed_chips.append(btn)
            sp_row.addWidget(btn)

        self.rev_del_pad_cb = QCheckBox("Delete Padding")
        self.rev_del_pad_cb.setChecked(True)
        self.rev_del_pad_cb.toggled.connect(self._on_rev_del_pad_toggled)
        sp_row.addWidget(self.rev_del_pad_cb)

        self.rev_trim_combo = QComboBox()
        self.rev_trim_combo.addItem("Keep first N", "keep")
        self.rev_trim_combo.addItem("Trim last K", "trim_last")
        self.rev_trim_combo.currentIndexChanged.connect(self._refresh_rev_card)
        sp_row.addWidget(self.rev_trim_combo)

        self.rev_trim_edit = QLineEdit("")
        self.rev_trim_edit.setFixedWidth(60)
        self.rev_trim_edit.setPlaceholderText("Auto")
        self.rev_trim_edit.textChanged.connect(self._refresh_rev_card)
        sp_row.addWidget(self.rev_trim_edit)
        sp_row.addStretch(1)
        lay.addLayout(sp_row)

        return page

    # ---------- Theme & Config ----------
    def _on_theme_changed(self, pal: ThemePalette) -> None:
        self.cfg["theme"] = pal.key
        save_config(self.cfg)
        self._apply_theme_styles(pal)

    def _apply_theme_styles(self, pal: ThemePalette) -> None:
        self.root.setStyleSheet(control_qss(pal))
        for lbl in (
            self.prep_speed_lbl,
            self.prep_custom_lbl,
            self.rev_match_lbl,
            self.rev_fps_lbl,
            self.rev_speed_lbl,
            self.status_lbl,
        ):
            lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")
        self.rev_match_badge.setStyleSheet(f"color: {AMBER_VALUE}; background: transparent;")

        for btn in (
            self.browse_out_btn,
            self.rev_ref_btn,
            *self.prep_speed_chips,
            *self.rev_fps_chips,
            *self.rev_speed_chips,
        ):
            btn.setStyleSheet(small_btn_qss(pal))

        self.progress_bar.setStyleSheet(
            f"""
            QProgressBar {{
                background-color: {pal.surface_bg};
                border: 1px solid {pal.border_hex};
                border-radius: 3px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {pal.grad_0}, stop:1 {pal.grad_2});
                border-radius: 3px;
            }}
            """
        )

    def _sync_output_bar_enabled(self) -> None:
        same = self.same_dir_cb.isChecked()
        self.out_edit.setEnabled(not same)
        self.browse_out_btn.setEnabled(not same)

    def _on_same_dir_toggled(self, checked: bool) -> None:
        self.cfg["save_next_to_source"] = checked
        save_config(self.cfg)
        self._sync_output_bar_enabled()

    def _save_output_dir(self) -> None:
        val = self.out_edit.text().strip()
        if val:
            Path(val).mkdir(parents=True, exist_ok=True)
            self.cfg["output_dir"] = str(Path(val).resolve())
            save_config(self.cfg)

    def _pick_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Output Folder", self.out_edit.text().strip())
        if chosen:
            self.out_edit.setText(chosen)
            self._save_output_dir()

    def _on_sidecar_toggled(self, checked: bool) -> None:
        self.cfg["write_sidecar"] = checked
        save_config(self.cfg)

    # ---------- History ----------
    def _refresh_history(self) -> None:
        records = self.history.list_records()
        self.history_panel.set_records(records)

        prep_records = [r for r in records if r.get("kind", "prep") == "prep"]
        self.rev_hist_combo.blockSignals(True)
        self.rev_hist_combo.clear()
        self.rev_hist_combo.addItem("— Select prepared source —", "")
        for rec in prep_records:
            lbl = f"{rec.get('source_filename', '?')} ({rec.get('source_frames', 0)}f @ {rec.get('source_fps_display', '?')}fps)"
            self.rev_hist_combo.addItem(lbl, rec.get("id", ""))
        self.rev_hist_combo.blockSignals(False)

    def _delete_history_record(self, rec_id: str) -> None:
        self.history.delete_record(rec_id)
        self._refresh_history()

    def _clear_history(self) -> None:
        self.history.clear()
        self._refresh_history()

    # ---------- Single-File Loading & Live Card Refresh ----------
    def _current_kind(self) -> str:
        return "prep" if self.mode_switch.current_index() == 0 else "rev"

    def _selected_bounce_mode(self) -> str:
        if self.rb_ping.isChecked():
            return "smooth_ping_pong"
        if self.rb_freeze.isChecked():
            return "freeze_last"
        return "mirror_repeat"

    def _on_mode_changed(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)
        self._update_primary_button()

    def _browse_video(self, kind: str) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Video File",
            "",
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mxf);;All Files (*.*)",
        )
        if file_path:
            self._load_video(kind, Path(file_path))

    def _load_video(self, kind: str, path: Path) -> None:
        if kind == "prep":
            self.prep_path = path
            self.prep_info = None
            self.prep_last_out = None
            self.prep_card.set_loaded(
                filename=path.name,
                full_path=str(path),
                res_text="Probing…",
                rows=[("source:", "Inspecting video metadata…")],
                animate=True,
            )
        else:
            self.rev_path = path
            self.rev_info = None
            self.rev_last_out = None
            self.rev_match_label = "Searching history…"
            self.rev_match_badge.setText(self.rev_match_label)
            self.rev_card.set_loaded(
                filename=path.name,
                full_path=str(path),
                res_text="Probing…",
                rows=[("input:", "Inspecting video metadata…")],
                animate=True,
            )

        self.probe_worker = SingleProbeWorker(kind, path, self.history)
        self.probe_worker.probed.connect(self._on_probed)
        self.probe_worker.start()
        self._update_primary_button()

    def _on_probed(self, kind: str, path: Path, info: Optional[VideoInfo], match: Optional[dict], err: str) -> None:
        if kind == "prep":
            if path != self.prep_path:
                return
            if info is None:
                self.prep_card.set_loaded(
                    filename=path.name,
                    full_path=str(path),
                    res_text="Error",
                    rows=[("error:", err or "Could not probe video")],
                    note_text=err,
                    note_is_error=True,
                )
            else:
                self.prep_info = info
                self._refresh_prep_card()
        else:
            if path != self.rev_path:
                return
            if info is None:
                self.rev_card.set_loaded(
                    filename=path.name,
                    full_path=str(path),
                    res_text="Error",
                    rows=[("error:", err or "Could not probe video")],
                    note_text=err,
                    note_is_error=True,
                )
            else:
                self.rev_info = info
                if match and match.get("record"):
                    rec = match["record"]
                    self._apply_history_record_to_rev(rec, prefix=str(match.get("match_type") or "Matched"))
                else:
                    self.rev_match_label = "Manual / Unmatched"
                    self.rev_match_badge.setText(self.rev_match_label)
                self._refresh_rev_card()
        self._update_primary_button()

    def _refresh_prep_card(self) -> None:
        if self.prep_path is None or self.prep_info is None:
            return
        info = self.prep_info
        custom_txt = self.prep_custom_edit.text().strip()
        self.prep_extra_cb.setEnabled(not bool(custom_txt))
        bmode = self._selected_bounce_mode()

        try:
            sp = parse_speed(self.prep_speed_edit.text().strip() or "1")
            speed_frames = calc_speed_frames(info.frame_count, sp)
            custom_val = int(custom_txt) if custom_txt.isdigit() else None
            target = calc_target_frames(speed_frames, self.prep_extra_cb.isChecked(), custom_val)
            pad = max(0, target - speed_frames)

            speed_str = f"{sp:g}x ({speed_frames}f)" if abs(sp - 1.0) >= 1e-6 else "1x"
            if pad > 0:
                bounce_str = f"+{pad}f ({BOUNCE_DISPLAY.get(bmode, bmode)})"
            elif target < speed_frames:
                bounce_str = f"-{speed_frames - target}f trim"
            else:
                bounce_str = "0f (exact 24×)"

            rows = [
                ("source:", f"{info.frame_count}f ({info.fps_display} fps)"),
                ("speed:", speed_str),
                ("bounce:", bounce_str),
                ("output:", f"{target}f @ 24 fps ({target / 24:.2f}s)"),
            ]
            note = ""
            if target < 72 or target % 24 != 0:
                note = "Warning: Omni 1.2 expects multiples of 24 frames (min 72f)"
            ratio = min(1.0, speed_frames / max(1, target))
            self.prep_card.set_loaded(
                filename=self.prep_path.name,
                full_path=str(self.prep_path),
                res_text=f"{info.width}×{info.height}",
                rows=rows,
                timeline_ratio=ratio,
                note_text=note,
                last_output=self.prep_last_out,
                allow_send_rev=True,
            )
        except Exception as exc:
            self.prep_card.set_loaded(
                filename=self.prep_path.name,
                full_path=str(self.prep_path),
                res_text=f"{info.width}×{info.height}",
                rows=[("source:", f"{info.frame_count}f ({info.fps_display} fps)"), ("error:", str(exc))],
                note_text="Check speed or custom target value",
                note_is_error=True,
                last_output=self.prep_last_out,
                allow_send_rev=True,
            )
        self._update_primary_button()

    def _on_rev_del_pad_toggled(self, checked: bool) -> None:
        self.rev_trim_combo.setVisible(checked)
        self.rev_trim_edit.setVisible(checked)
        self._refresh_rev_card()

    def _apply_history_record_to_rev(self, rec: dict, prefix: str = "History") -> None:
        pre_pad = int(rec.get("speed_frames") or rec.get("source_frames") or 0)
        self.rev_match_label = f"{prefix}: {rec.get('source_filename')}"
        self.rev_match_badge.setText(self.rev_match_label)

        for w in (self.rev_fps_edit, self.rev_speed_edit, self.rev_del_pad_cb, self.rev_trim_combo, self.rev_trim_edit):
            w.blockSignals(True)
        self.rev_fps_edit.setText(str(rec.get("source_fps_display") or "25"))
        self.rev_speed_edit.setText(format_inverse_speed(float(rec.get("speed") or 1.0)))
        self.rev_del_pad_cb.setChecked(pre_pad > 0)
        self.rev_trim_combo.setCurrentIndex(0)
        self.rev_trim_edit.setText(str(pre_pad) if pre_pad > 0 else "")
        self.rev_trim_combo.setVisible(pre_pad > 0)
        self.rev_trim_edit.setVisible(pre_pad > 0)
        for w in (self.rev_fps_edit, self.rev_speed_edit, self.rev_del_pad_cb, self.rev_trim_combo, self.rev_trim_edit):
            w.blockSignals(False)

        idx = self.rev_hist_combo.findData(rec.get("id", ""))
        if idx >= 0:
            self.rev_hist_combo.blockSignals(True)
            self.rev_hist_combo.setCurrentIndex(idx)
            self.rev_hist_combo.blockSignals(False)

    def _on_rev_history_picked(self) -> None:
        rec_id = str(self.rev_hist_combo.currentData() or "")
        if not rec_id:
            return
        rec = next((r for r in self.history.list_records() if r.get("id") == rec_id), None)
        if rec:
            self._apply_history_record_to_rev(rec, prefix="History")
            self._refresh_rev_card()

    def _pick_reference_video(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Original Source Video to Match",
            "",
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mxf);;All Files (*.*)",
        )
        if not file_path:
            return
        try:
            ref_info = probe_video(file_path)
            self.rev_match_label = f"Ref: {Path(file_path).name} ({ref_info.frame_count}f @ {ref_info.fps_display}fps)"
            self.rev_match_badge.setText(self.rev_match_label)
            for w in (self.rev_fps_edit, self.rev_del_pad_cb, self.rev_trim_combo, self.rev_trim_edit):
                w.blockSignals(True)
            self.rev_fps_edit.setText(ref_info.fps_display)
            self.rev_del_pad_cb.setChecked(True)
            self.rev_trim_combo.setCurrentIndex(0)
            self.rev_trim_edit.setText(str(ref_info.frame_count))
            self.rev_trim_combo.setVisible(True)
            self.rev_trim_edit.setVisible(True)
            for w in (self.rev_fps_edit, self.rev_del_pad_cb, self.rev_trim_combo, self.rev_trim_edit):
                w.blockSignals(False)
            self._refresh_rev_card()
        except Exception as exc:
            self.status_lbl.setText(f"Reference probe error: {exc}")

    def _refresh_rev_card(self) -> None:
        if self.rev_path is None or self.rev_info is None:
            return
        info = self.rev_info
        fps_txt = self.rev_fps_edit.text().strip()
        del_pad = self.rev_del_pad_cb.isChecked()
        trim_mode = str(self.rev_trim_combo.currentData())
        trim_txt = self.rev_trim_edit.text().strip()

        try:
            num, den = parse_fps(fps_txt)
            fps_val = num / den
            sp = parse_speed(self.rev_speed_edit.text().strip() or "1")
            post_trim = info.frame_count
            if del_pad and trim_txt.isdigit():
                val = int(trim_txt)
                post_trim = max(1, min(info.frame_count, val)) if trim_mode == "keep" else max(1, info.frame_count - val)
            trimmed = info.frame_count - post_trim
            out_frames = calc_speed_frames(post_trim, sp)

            trim_str = f"-{trimmed}f (keep {post_trim}f)" if trimmed > 0 else "off (FPS only)"
            rows = [
                ("input:", f"{info.frame_count}f ({info.fps_display} fps)"),
                ("trim:", trim_str),
                ("speed:", f"{sp:g}x"),
                ("output:", f"{out_frames}f @ {fps_txt} fps ({out_frames / fps_val:.2f}s)"),
            ]
            self.rev_card.set_loaded(
                filename=self.rev_path.name,
                full_path=str(self.rev_path),
                res_text=f"{info.width}×{info.height}",
                rows=rows,
                last_output=self.rev_last_out,
            )
        except Exception as exc:
            self.rev_card.set_loaded(
                filename=self.rev_path.name,
                full_path=str(self.rev_path),
                res_text=f"{info.width}×{info.height}",
                rows=[("input:", f"{info.frame_count}f ({info.fps_display} fps)"), ("error:", str(exc))],
                note_text="Check Target FPS or Speed",
                note_is_error=True,
                last_output=self.rev_last_out,
            )
        self._update_primary_button()

    def _clear_prep_file(self) -> None:
        self.prep_path = None
        self.prep_info = None
        self.prep_last_out = None
        self.prep_card.set_empty()
        self._update_primary_button()

    def _clear_rev_file(self) -> None:
        self.rev_path = None
        self.rev_info = None
        self.rev_last_out = None
        self.rev_match_label = ""
        self.rev_match_badge.setText("")
        self.rev_card.set_empty()
        self._update_primary_button()

    def _send_to_reverser(self, out_path: Path) -> None:
        if out_path.is_file():
            self.mode_switch.set_index(1)
            self._load_video("rev", out_path)

    # ---------- Execution ----------
    def _update_primary_button(self) -> None:
        running = self.worker is not None and self.worker.isRunning()
        if running:
            self.action_btn.set_mode("running")
            self.action_btn.setEnabled(False)
            self.action_btn.setText("Processing…")
            return
        self.action_btn.set_mode("idle")
        kind = self._current_kind()
        if kind == "prep":
            ready = self.prep_path is not None and self.prep_info is not None
            self.action_btn.setEnabled(ready)
            self.action_btn.setText("Prepare Video")
        else:
            ready = self.rev_path is not None and self.rev_info is not None
            self.action_btn.setEnabled(ready)
            self.action_btn.setText("Reverse Video")

    def _set_locked(self, locked: bool) -> None:
        self.mode_switch.setEnabled(not locked)
        self.prep_card.set_locked(locked)
        self.rev_card.set_locked(locked)
        self._update_primary_button()

    def _resolve_output_dir(self, src_path: Path) -> Path:
        if self.same_dir_cb.isChecked():
            return src_path.parent
        self._save_output_dir()
        return Path(self.out_edit.text().strip() or DEFAULT_OUTPUTS_DIR)

    def _on_primary_action(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return

        kind = self._current_kind()
        if kind == "prep":
            if not self.prep_path or not self.prep_info:
                return
            custom_txt = self.prep_custom_edit.text().strip()
            params = {
                "path": self.prep_path,
                "info": self.prep_info,
                "out_dir": self._resolve_output_dir(self.prep_path),
                "bounce_mode": self._selected_bounce_mode(),
                "speed": self.prep_speed_edit.text().strip() or "1",
                "add_extra": self.prep_extra_cb.isChecked(),
                "custom_target": int(custom_txt) if custom_txt.isdigit() else None,
                "write_sidecar": self.sidecar_cb.isChecked(),
            }
        else:
            if not self.rev_path or not self.rev_info:
                return
            del_pad = self.rev_del_pad_cb.isChecked()
            trim_mode = str(self.rev_trim_combo.currentData())
            trim_txt = self.rev_trim_edit.text().strip()
            keep_f = int(trim_txt) if (del_pad and trim_mode == "keep" and trim_txt.isdigit()) else None
            trim_k = int(trim_txt) if (del_pad and trim_mode == "trim_last" and trim_txt.isdigit()) else None
            params = {
                "path": self.rev_path,
                "info": self.rev_info,
                "out_dir": self._resolve_output_dir(self.rev_path),
                "target_fps": self.rev_fps_edit.text().strip(),
                "speed": self.rev_speed_edit.text().strip() or "1",
                "delete_padding": del_pad,
                "keep_frames": keep_f,
                "trim_last_frames": trim_k,
            }

        self.progress_bar.setValue(0)
        self.worker = SingleProcessWorker(kind, params, self.history)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_job.connect(self._on_finished_job)
        self._set_locked(True)

        verb = "Preparing" if kind == "prep" else "Reversing"
        meta = f"{params['path'].name}  •  {'24fps Bounce' if kind == 'prep' else params['target_fps'] + 'fps'}"
        self.render_overlay.show_running(verb, meta, f"Starting FFmpeg for {params['path'].name}…")
        self.worker.start()

    def _on_cancel_requested(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self.render_overlay.action_btn.setEnabled(False)
            self.render_overlay.action_btn.setText("Cancelling…")
            self.render_overlay.sub_status.setText("Stopping FFmpeg…")

    def _on_overlay_ok(self) -> None:
        set_window_topmost(self, False)
        self.render_overlay.hide_overlay()

    def _on_progress(self, pct: int, text: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(text)
        self.render_overlay.set_progress(pct, text)

    def _on_finished_job(self, kind: str, status: str, out_path: Optional[Path], msg: str) -> None:
        self._set_locked(False)
        self.status_lbl.setText(msg)
        if status == "cancelled":
            set_window_topmost(self, False)
            self.render_overlay.hide_overlay()
            return

        if status == "done" and out_path is not None:
            if kind == "prep":
                self.prep_last_out = out_path
                self._refresh_prep_card()
            else:
                self.rev_last_out = out_path
                self._refresh_rev_card()
            self._refresh_history()
            self.render_overlay.show_finished("success", "Done!", f"Saved: {out_path.name}")
        else:
            self.render_overlay.show_finished("error", "Failed", msg)

        set_window_topmost(self, True)
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)

    # ---------- Window Lifecycle & Signature Morphs ----------
    def _restore_window_geometry(self) -> None:
        w = self.cfg.get("window_w")
        h = self.cfg.get("window_h")
        if isinstance(w, (int, float)) and isinstance(h, (int, float)):
            self.resize(max(self.minimumWidth(), int(w)), max(self.minimumHeight(), int(h)))

        x = self.cfg.get("window_x")
        y = self.cfg.get("window_y")
        if not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
            return
        tx, ty = int(x), int(y)
        screens = QApplication.screens()
        if not screens:
            self.move(tx, ty)
            return

        # Keep window visible if a previous monitor was disconnected
        win_w, win_h = self.width(), self.height()
        visible = any(
            s.availableGeometry().intersects(self.frameGeometry().translated(tx - self.x(), ty - self.y()))
            for s in screens
        )
        if visible:
            self.move(tx, ty)
        else:
            avail = QApplication.primaryScreen().availableGeometry()
            cx = max(avail.left(), min(tx, avail.right() - win_w))
            cy = max(avail.top(), min(ty, avail.bottom() - win_h))
            self.move(cx, cy)

    def _save_window_geometry(self) -> None:
        if self.isMinimized():
            return
        pos = self.frameGeometry().topLeft()
        self.cfg["window_x"] = int(pos.x())
        self.cfg["window_y"] = int(pos.y())
        self.cfg["window_w"] = int(self.width())
        self.cfg["window_h"] = int(self.height())
        save_config(self.cfg)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._launch_played:
            self._launch_played = True
            QTimer.singleShot(0, self.launch_overlay.play)

    def closeEvent(self, event) -> None:
        if self._allow_immediate_close:
            event.accept()
            return
        if self._closing_anim_active:
            event.ignore()
            return

        event.ignore()
        self._closing_anim_active = True
        self._save_window_geometry()
        set_window_topmost(self, False)
        if self.launch_overlay.isVisible():
            self.launch_overlay.cancel_and_restore()
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(1500)
        self.close_overlay.play()

    def _on_close_morph_done(self) -> None:
        self._allow_immediate_close = True
        self.close()

    # ---------- Full-Window Drag & Drop ----------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            valid = first_supported_video(paths) is not None
            mode_label = "Preparer" if self._current_kind() == "prep" else "Reverser"
            self.drop_overlay.show_drag(valid, mode_label)
            if valid:
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.drop_overlay.hide_drag()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.drop_overlay.hide_drag()
        if event.mimeData().hasUrls():
            paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            vid = first_supported_video(paths)
            if vid is not None:
                self._load_video(self._current_kind(), vid)
                event.acceptProposedAction()
                return
        event.ignore()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        for ov in (self.drop_overlay, self.render_overlay, self.launch_overlay, self.close_overlay):
            if ov.isVisible():
                ov.setGeometry(self.root.rect())


def main() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OmniVideoPreparer.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    load_app_font(app, FONTS_DIR)
    icon_path = APP_ROOT / "icon.ico"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    win = MainWindow()
    resize_filter = FramelessResizeFilter(win)
    app.installEventFilter(resize_filter)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
