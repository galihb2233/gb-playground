import ctypes
import json
import math
import os
import random
import subprocess
import sys
import threading
import winreg
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QVariantAnimation,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QConicalGradient,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
STATE_FILE = APP_DIR / "window_state.json"
APP_ICON_ICO = APP_DIR / "tq_icon.ico"
APP_ICON_SVG = APP_DIR / "tq_icon.svg"

_PORTABLE_BIN = APP_DIR / "bin"
_PORTABLE_MODELS = APP_DIR / "models"

TOPAZ_DIR = _PORTABLE_BIN if (_PORTABLE_BIN / "ffmpeg.exe").exists() else Path(r"C:\Program Files\Topaz Labs LLC\Topaz Video")
TOPAZ_MODELS_DIR = _PORTABLE_MODELS if _PORTABLE_MODELS.exists() else Path(r"C:\ProgramData\Topaz Labs LLC\Topaz Video\models")
FFMPEG_EXE = TOPAZ_DIR / "ffmpeg.exe"
FFPROBE_EXE = TOPAZ_DIR / "ffprobe.exe"

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv",
    ".flv", ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp",
}

APP_FONT = "Google Sans"
BUILD_DATE = "2026.12.15"
MODEL_MAP = {
    "Rhea": "rhea-1",
    "Proteus": "prob-4",
}


def load_app_font(app: QApplication) -> str:
    """Load bundled Google Sans TTF weights from fonts/ and set as default app font."""
    global APP_FONT
    fonts_dir = APP_DIR / "fonts"
    loaded_family = None
    if fonts_dir.exists():
        for ttf in sorted(fonts_dir.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(ttf))
            if fid != -1 and loaded_family is None:
                families = QFontDatabase.applicationFontFamilies(fid)
                if families:
                    loaded_family = families[0]
    APP_FONT = loaded_family or "Segoe UI"
    app.setFont(QFont(APP_FONT, 10))
    return APP_FONT


def prefers_reduced_motion() -> bool:
    """Respect Windows 'Show animations in Windows' accessibility setting."""
    if sys.platform != "win32":
        return False
    try:
        enabled = ctypes.c_bool(True)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        if ok:
            return not enabled.value
    except OSError:
        pass
    return False


def anim_duration(ms: int) -> int:
    return 0 if prefers_reduced_motion() else ms


def ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) * 0.5


def ease_in_out_quart(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 8.0 * t * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 4) * 0.5


def set_window_topmost(window: QWidget, topmost: bool):
    """Toggle always-on-top via Win32 SetWindowPos without flickering or recreating HWND."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
        HWND_TOPMOST = -1
        HWND_NOTOPMOST = -2
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040
        SWP_NOACTIVATE = 0x0010
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
        if not topmost:
            flags |= SWP_NOACTIVATE
        ctypes.windll.user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST if topmost else HWND_NOTOPMOST,
            0, 0, 0, 0,
            flags,
        )
    except Exception:
        pass


def get_topaz_data_dir() -> Path:
    """Use portable models/ if present, otherwise read Topaz Video's configured folder from registry."""
    if _PORTABLE_MODELS.exists():
        return _PORTABLE_MODELS
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Topaz Labs LLC\Topaz Video") as key:
            val, _ = winreg.QueryValueEx(key, "veaiDataFolder")
            if val and Path(val).exists():
                return Path(val)
    except OSError:
        pass
    return TOPAZ_MODELS_DIR


def build_topaz_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{TOPAZ_DIR}{os.pathsep}{env.get('PATH', '')}"
    env["TVAI_MODEL_DIR"] = str(TOPAZ_MODELS_DIR)
    env["TVAI_MODEL_DATA_DIR"] = str(get_topaz_data_dir())
    return env


def select_h264_encoder(env: dict[str, str]) -> list[str]:
    """Use h264_nvenc if an NVIDIA GPU is available, otherwise fall back to h264_mf."""
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        test = subprocess.run(
            [
                str(FFMPEG_EXE), "-hide_banner", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.04",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            env=env,
            creationflags=creationflags,
            timeout=8,
        )
        if test.returncode == 0:
            return [
                "-c:v", "h264_nvenc",
                "-profile:v", "high",
                "-pix_fmt", "yuv420p",
                "-g", "30",
                "-preset", "p7",
                "-tune", "hq",
                "-rc", "constqp",
                "-qp", "18",
                "-rc-lookahead", "20",
                "-spatial_aq", "1",
                "-aq-strength", "15",
                "-b:v", "0",
            ]
    except Exception:
        pass
    return ["-c:v", "h264_mf", "-pix_fmt", "yuv420p", "-b:v", "25M"]


def probe_video(path: Path) -> dict:
    """Return duration (seconds), width, height, and audio codec."""
    cmd = [
        str(FFPROBE_EXE),
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    info = {"duration": 0.0, "width": 0, "height": 0, "audio_codec": None}
    if res.returncode != 0 or not res.stdout.strip():
        return info

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return info

    fmt = data.get("format", {})
    if fmt.get("duration"):
        try:
            info["duration"] = float(fmt["duration"])
        except ValueError:
            pass

    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and info["width"] == 0:
            info["width"] = int(stream.get("width") or 0)
            info["height"] = int(stream.get("height") or 0)
            if info["duration"] == 0.0 and stream.get("duration"):
                try:
                    info["duration"] = float(stream["duration"])
                except ValueError:
                    pass
        elif stream.get("codec_type") == "audio" and info["audio_codec"] is None:
            info["audio_codec"] = stream.get("codec_name")

    return info


@dataclass
class QueueItem:
    path: Path
    width: int = 0
    height: int = 0
    duration: float = 0.0
    status: str = "pending"  # pending | running | done | failed | cancelled
    output_path: Path | None = None
    error_msg: str = ""
    rendered_model: str = ""
    rendered_res: str = ""


def expand_video_inputs(paths: list[Path]) -> tuple[list[Path], int]:
    """Expand files and top-level folders into sorted video files, returning (videos, skipped_count)."""
    videos: list[Path] = []
    seen: set[Path] = set()
    skipped = 0

    for p in paths:
        if p.is_file():
            if p.suffix.lower() in VIDEO_EXTENSIONS:
                resolved = p.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    videos.append(p)
            else:
                skipped += 1
        elif p.is_dir():
            try:
                children = sorted(
                    (c for c in p.iterdir() if c.is_file() and c.suffix.lower() in VIDEO_EXTENSIONS),
                    key=lambda x: x.name.lower(),
                )
            except OSError:
                skipped += 1
                continue
            if not children:
                skipped += 1
                continue
            for child in children:
                resolved = child.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    videos.append(child)
        else:
            skipped += 1

    return videos, skipped


def has_supported_video_input(paths: list[Path]) -> bool:
    """Fast check for dragEnterEvent to see if any file or top-level folder contains a video."""
    for p in paths:
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS:
            return True
        if p.is_dir():
            try:
                if any(c.is_file() and c.suffix.lower() in VIDEO_EXTENSIONS for c in p.iterdir()):
                    return True
            except OSError:
                continue
    return False


def unique_output_path(source: Path, suffix: str = "rhea_4k") -> Path:
    """Return <source_dir>/<stem>_<suffix>.mp4 without overwriting existing files."""
    candidate = source.with_name(f"{source.stem}_{suffix}.mp4")
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = source.with_name(f"{source.stem}_{suffix}_{idx}.mp4")
        if not candidate.exists():
            return candidate
        idx += 1


class BatchProbeWorker(QThread):
    """Non-blocking sequential metadata probe across a batch of videos."""
    probed = pyqtSignal(Path, dict)

    def __init__(self, paths: list[Path]):
        super().__init__()
        self.paths = list(paths)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        for p in self.paths:
            if self._cancelled:
                return
            info = probe_video(p)
            if not self._cancelled:
                self.probed.emit(p, info)


class UpscaleWorker(QThread):
    progress = pyqtSignal(int, int, int, str)       # overall_pct, file_idx (1-based), file_pct, status text
    file_started = pyqtSignal(int, int, str)        # index (1-based), total, filename
    file_finished = pyqtSignal(int, bool, str, object)  # index (1-based), success, message, output_path|None
    log_line = pyqtSignal(str)                      # live ffmpeg stderr/status line
    finished_all = pyqtSignal(bool, str, list)      # success, summary_msg, output_paths

    def __init__(self, files: list[Path], target_res: str = "4K", model_name: str = "Rhea"):
        super().__init__()
        self.files = list(files)
        self.target_res = target_res
        self.model_name = model_name
        self.model_id = MODEL_MAP.get(model_name, "rhea-1")
        self._cancelled = False
        self._process: subprocess.Popen | None = None

    def cancel(self):
        self._cancelled = True
        if self._process and self._process.poll() is None:
            try:
                self._process.terminate()
            except OSError:
                pass

    def run(self):
        if not FFMPEG_EXE.exists():
            self.finished_all.emit(
                False,
                f"Topaz ffmpeg.exe not found at:\n{FFMPEG_EXE}",
                [],
            )
            return

        target_w, target_h = (1920, 1080) if self.target_res == "1080p" else (3840, 2160)
        res_tag = "1080p" if self.target_res == "1080p" else "4k"
        model_tag = self.model_name.lower()

        env = build_topaz_env()
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        outputs: list[Path] = []
        failed_count = 0
        last_error = ""
        total_files = len(self.files)

        self.log_line.emit(f"TVAI_MODEL_DATA_DIR={env['TVAI_MODEL_DATA_DIR']}")
        video_enc_args = select_h264_encoder(env)
        self.log_line.emit(f"Encoder: {video_enc_args[1]} | Model: {self.model_name} ({self.model_id})")

        for idx, src in enumerate(self.files, start=1):
            if self._cancelled:
                self.finished_all.emit(False, "Cancelled.", outputs)
                return

            self.file_started.emit(idx, total_files, src.name)
            info = probe_video(src)
            duration = info["duration"]
            out_path = unique_output_path(src, f"{model_tag}_{res_tag}")
            self.log_line.emit(f"[{idx}/{total_files}] {src.name} -> {out_path.name} ({self.model_name} • {self.target_res})")

            # Topaz Video automatic preset (4K / 1080p) + Rhea (rhea-1) or Proteus (prob-4)
            vf = (
                f"tvai_up=model={self.model_id}:scale=0:w={target_w}:h={target_h}:"
                "preblur=0:noise=0:details=0:halo=0:blur=0:compression=0:"
                "estimate=8:blend=0.2:device=-2:vram=1:instances=1:download=1,"
                f"scale=w={target_w}:h={target_h}:force_original_aspect_ratio=decrease:flags=lanczos:threads=0,"
                "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            )

            audio_codec = (info["audio_codec"] or "").lower()
            if audio_codec in {"aac", "mp3", "ac3", "eac3"}:
                audio_args = ["-c:a", "copy"]
            else:
                audio_args = ["-c:a", "aac", "-b:a", "320k"]

            cmd = [
                str(FFMPEG_EXE),
                "-hide_banner",
                "-nostdin",
                "-y",
                "-i", str(src),
                "-sws_flags", "spline+accurate_rnd+full_chroma_int",
                "-map", "0:v:0",
                "-map", "0:a?",
                "-vf", vf,
                *video_enc_args,
                *audio_args,
                "-movflags", "+faststart",
                "-progress", "pipe:1",
                "-nostats",
                str(out_path),
            ]

            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=creationflags,
            )

            stderr_tail: deque[str] = deque(maxlen=40)

            def _drain_stderr():
                assert self._process is not None and self._process.stderr is not None
                for err_line in self._process.stderr:
                    cleaned = err_line.strip()
                    if cleaned:
                        stderr_tail.append(cleaned)
                        self.log_line.emit(cleaned)

            stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
            stderr_thread.start()

            last_speed = ""
            assert self._process.stdout is not None
            for raw_line in self._process.stdout:
                if self._cancelled:
                    self._process.terminate()
                    break

                line = raw_line.strip()
                if line.startswith("speed="):
                    val = line.split("=", 1)[1].strip()
                    if val and val != "N/A":
                        last_speed = val
                elif line.startswith("out_time_us="):
                    val = line.split("=", 1)[1].strip()
                    try:
                        out_sec = int(val) / 1_000_000.0
                    except ValueError:
                        continue
                    if duration > 0:
                        file_pct = min(99, max(0, int((out_sec / duration) * 100)))
                        overall_pct = int(((idx - 1 + file_pct / 100.0) / total_files) * 100)
                        speed_txt = f"  •  {last_speed}" if last_speed else ""
                        prefix = f"[{idx}/{total_files}] " if total_files > 1 else ""
                        self.progress.emit(
                            overall_pct,
                            idx,
                            file_pct,
                            f"{prefix}Upscaling to {self.target_res}… {file_pct}%{speed_txt}",
                        )
                elif line == "progress=end":
                    overall_pct = int((idx / total_files) * 100)
                    self.progress.emit(overall_pct, idx, 100, f"Finishing {src.name}…")

            stderr_thread.join(timeout=2)
            rc = self._process.wait()

            if self._cancelled:
                if out_path.exists():
                    try:
                        out_path.unlink()
                    except OSError:
                        pass
                self.file_finished.emit(idx, False, "Cancelled.", None)
                self.finished_all.emit(False, "Cancelled.", outputs)
                return

            if rc != 0:
                failed_count += 1
                tail = "\n".join(list(stderr_tail)[-6:]) if stderr_tail else f"ffmpeg exited with code {rc}"
                last_error = tail
                self.log_line.emit(f"[{idx}/{total_files}] FAILED: {src.name} (exit code {rc})")
                if out_path.exists():
                    try:
                        out_path.unlink()
                    except OSError:
                        pass
                self.file_finished.emit(idx, False, tail, None)
                continue

            outputs.append(out_path)
            self.file_finished.emit(idx, True, f"Saved: {out_path.name}", out_path)

        if failed_count == 0:
            msg = "Export complete!" if total_files == 1 else f"Exported {len(outputs)} videos"
            self.finished_all.emit(True, msg, outputs)
        elif outputs:
            self.finished_all.emit(
                False,
                f"Exported {len(outputs)}/{total_files} • {failed_count} failed",
                outputs,
            )
        else:
            self.finished_all.emit(False, last_error or "Export failed.", outputs)


class DotsBackgroundRoot(QWidget):
    """Frameless rounded window root with twinkling dots grid and orbiting outer stroke."""

    def __init__(self):
        super().__init__()
        self._spacing = 20
        self._border_angle = 0.0
        self._suppress_paint = False
        self._dots_fade = 1.0
        self._dots_fade_anim = QPropertyAnimation(self, b"dotsFade", self)
        self._dots: dict[tuple[int, int], list[float]] = {}
        self._palette = [
            QColor("#22c55e"),
            QColor("#4ade80"),
            QColor("#a3e635"),
            QColor("#bef264"),
            QColor("#10b981"),
        ]
        self._reduced = prefers_reduced_motion()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        if not self._reduced:
            self._timer.start()

    @pyqtProperty(float)
    def dotsFade(self) -> float:
        return self._dots_fade

    @dotsFade.setter
    def dotsFade(self, val: float):
        self._dots_fade = max(0.0, min(1.0, float(val)))
        self.update()

    def start_dots_fade_in(self, ms: int = 560):
        """Softly fade in the dot grid and twinkling dots so launch never cuts abruptly."""
        self._dots.clear()
        dur = anim_duration(ms)
        self._dots_fade_anim.stop()
        if dur == 0:
            self._dots_fade = 1.0
            self.update()
            return
        self._dots_fade = 0.0
        self._dots_fade_anim.setDuration(dur)
        self._dots_fade_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._dots_fade_anim.setStartValue(0.0)
        self._dots_fade_anim.setEndValue(1.0)
        self._dots_fade_anim.start()

    def _tick(self):
        self._border_angle = (self._border_angle + 1.8) % 360.0
        cols = max(1, self.width() // self._spacing)
        rows = max(1, self.height() // self._spacing)

        # Spawn 1-2 new twinkling dots randomly
        if len(self._dots) < max(14, (cols * rows) // 16) and random.random() < 0.55:
            gx = random.randint(0, cols)
            gy = random.randint(0, rows)
            key = (gx, gy)
            if key not in self._dots:
                # [alpha (0..1), direction (+1 or -1), speed, color_idx]
                self._dots[key] = [0.02, 1.0, random.uniform(0.025, 0.055), random.randrange(len(self._palette))]

        expired = []
        for key, state in self._dots.items():
            state[0] += state[1] * state[2]
            if state[0] >= 1.0:
                state[0] = 1.0
                state[1] = -1.0
            elif state[0] <= 0.0:
                expired.append(key)

        for key in expired:
            del self._dots[key]

        self.update()

    def paintEvent(self, event):
        if self._suppress_paint:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, 15.0, 15.0)
        painter.setClipPath(clip_path)

        # ~80% opacity charcoal-emerald base so background softly shows through
        painter.fillRect(self.rect(), QColor(9, 11, 10, 204))

        # Subtle static grid + random iridescent lit dots (multiplied by _dots_fade)
        if self._dots_fade > 0.005:
            base_dot = QColor(42, 54, 47, int(115 * self._dots_fade))
            painter.setPen(Qt.PenStyle.NoPen)

            cols = (self.width() // self._spacing) + 1
            rows = (self.height() // self._spacing) + 1
            offset_x = (self.width() % self._spacing) * 0.5 + 8
            offset_y = (self.height() % self._spacing) * 0.5 + 8

            for gx in range(cols):
                x = offset_x + gx * self._spacing
                for gy in range(rows):
                    y = offset_y + gy * self._spacing
                    lit = self._dots.get((gx, gy))
                    if lit is not None:
                        alpha = lit[0]
                        c = QColor(self._palette[int(lit[3])])
                        # Soft outer glow
                        glow = QColor(c)
                        glow.setAlpha(int(alpha * 55 * self._dots_fade))
                        painter.setBrush(glow)
                        painter.drawEllipse(QPointF(x, y), 4.2, 4.2)

                        c.setAlpha(int((90 + alpha * 165) * self._dots_fade))
                        painter.setBrush(c)
                        r = 1.3 + alpha * 0.9
                        painter.drawEllipse(QPointF(x, y), r, r)
                    else:
                        painter.setBrush(base_dot)
                        painter.drawEllipse(QPointF(x, y), 1.15, 1.15)

        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Subtle outer emerald aura + orbiting iridescent green->lime border stroke
        aura_grad = QConicalGradient(rect.center(), self._border_angle)
        aura_grad.setColorAt(0.0, QColor(16, 185, 129, 15))
        aura_grad.setColorAt(0.35, QColor(74, 222, 128, 45))
        aura_grad.setColorAt(0.55, QColor(190, 242, 100, 65))
        aura_grad.setColorAt(0.75, QColor(34, 197, 94, 35))
        aura_grad.setColorAt(1.0, QColor(16, 185, 129, 15))
        painter.setPen(QPen(aura_grad, 3.6))
        painter.drawPath(clip_path)

        stroke_grad = QConicalGradient(rect.center(), self._border_angle)
        stroke_grad.setColorAt(0.0, QColor("#183829"))
        stroke_grad.setColorAt(0.25, QColor("#10b981"))
        stroke_grad.setColorAt(0.45, QColor("#4ade80"))
        stroke_grad.setColorAt(0.60, QColor("#bef264"))
        stroke_grad.setColorAt(0.78, QColor("#22c55e"))
        stroke_grad.setColorAt(1.0, QColor("#183829"))
        painter.setPen(QPen(stroke_grad, 1.8))
        painter.drawPath(clip_path)

        # Subtle bottom-right resize grip indicator (fades in with dots)
        if self._dots_fade > 0.005:
            w, h = float(self.width()), float(self.height())
            grip_pen = QPen(
                QColor(134, 239, 172, int(95 * self._dots_fade)),
                1.4,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
            painter.setPen(grip_pen)
            painter.drawLine(QPointF(w - 15.5, h - 8.5), QPointF(w - 8.5, h - 15.5))
            painter.drawLine(QPointF(w - 11.2, h - 8.5), QPointF(w - 8.5, h - 11.2))


class IridescentTitleLabel(QWidget):
    """Large 'Rhea 4K' title with a subtly animated green -> yellow-green iridescent gradient."""

    def __init__(self, text: str = "Rhea 4K"):
        super().__init__()
        self._text = text
        self._phase = 0.0
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._font = QFont(APP_FONT, 20, QFont.Weight.Bold)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(4500)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_tick)
        if not prefers_reduced_motion():
            self._anim.start()

    def _on_tick(self, val: float):
        self._phase = val
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self._font)

        fm = painter.fontMetrics()
        w = max(140.0, float(fm.horizontalAdvance(self._text)))

        # Seamless looping gradient shift
        shift = self._phase * w * 2.0
        grad = QLinearGradient(-w + shift, 0.0, w + shift, float(self.height()))
        grad.setSpread(QLinearGradient.Spread.ReflectSpread)
        grad.setColorAt(0.0, QColor("#10b981"))
        grad.setColorAt(0.28, QColor("#4ade80"))
        grad.setColorAt(0.55, QColor("#bef264"))
        grad.setColorAt(0.8, QColor("#a3e635"))
        grad.setColorAt(1.0, QColor("#22c55e"))

        painter.setPen(QPen(grad, 1.0))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)


class TitleBarButton(QPushButton):
    """Interactive frameless window control button with >= 44px hit target and smooth hover."""

    def __init__(self, symbol: str, is_close: bool = False):
        super().__init__(symbol)
        self.is_close = is_close
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._bg_alpha = 0.0
        self._scale = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_tick)
        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)

    @pyqtProperty(float)
    def btnScale(self) -> float:
        return self._scale

    @btnScale.setter
    def btnScale(self, val: float):
        self._scale = val
        self.update()

    def _on_anim_tick(self, val: float):
        self._bg_alpha = val
        self.update()

    def _animate_bg(self, target: float, ms: int):
        dur = anim_duration(ms)
        if dur == 0:
            self._bg_alpha = target
            self.update()
            return
        self._anim.stop()
        self._anim.setDuration(dur)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(self._bg_alpha)
        self._anim.setEndValue(target)
        self._anim.start()

    def _animate_scale(self, target: float, ms: int, easing):
        dur = anim_duration(ms)
        if dur == 0:
            self._scale = target
            self.update()
            return
        self._scale_anim.stop()
        self._scale_anim.setDuration(dur)
        self._scale_anim.setEasingCurve(easing)
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def enterEvent(self, event):
        self._animate_bg(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_bg(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._animate_scale(0.9, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._animate_scale(1.0, 180, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        if self._bg_alpha > 0.01:
            bg = QColor("#dc2626") if self.is_close else QColor("#1f2923")
            bg.setAlpha(int(self._bg_alpha * 255))
            path = QPainterPath()
            path.addRoundedRect(rect, 10.0, 10.0)
            painter.fillPath(path, bg)

        fg = QColor("#ffffff") if (self.is_close and self._bg_alpha > 0.5) else QColor("#9ca3af")
        if not self.is_close and self._bg_alpha > 0.5:
            fg = QColor("#ecfdf5")
        painter.setPen(fg)
        painter.setFont(QFont(APP_FONT, 12, QFont.Weight.Medium))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class DraggableHeader(QWidget):
    """Custom frameless titlebar with TOPAZ QUICK title, build credit, and interactive controls."""

    def __init__(self, window: QMainWindow):
        super().__init__(window)
        self._win = window
        self._drag_pos = None
        self.setFixedHeight(64)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 0, 2)
        layout.setSpacing(6)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)

        self.title_label = IridescentTitleLabel("TOPAZ QUICK")
        self.title_label.setMinimumHeight(32)
        title_col.addWidget(self.title_label)

        self.credit_label = QLabel(f"Quick Topaz Video Upscaler by Galih@2026 - build {BUILD_DATE}")
        self.credit_label.setFont(QFont(APP_FONT, 8))
        self.credit_label.setStyleSheet("color: #718078; background: transparent;")
        self.credit_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title_col.addWidget(self.credit_label)

        layout.addLayout(title_col, stretch=1)

        self.min_btn = TitleBarButton("—", is_close=False)
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(window.showMinimized)
        layout.addWidget(self.min_btn, alignment=Qt.AlignmentFlag.AlignTop)

        self.close_btn = TitleBarButton("✕", is_close=True)
        self.close_btn.setToolTip("Close")
        self.close_btn.clicked.connect(window.close)
        layout.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignTop)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class ModelSwitch(QWidget):
    """Full-width pill switch (Rhea | Proteus) with fluid 500ms sliding thumb & mid-flight stretch."""
    model_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._options = ("Rhea", "Proteus")
        self._index = 0
        self._thumb_pos = 0.0
        self._hover_side = -1

        self._anim = QPropertyAnimation(self, b"thumbPos", self)

    @pyqtProperty(float)
    def thumbPos(self) -> float:
        return self._thumb_pos

    @thumbPos.setter
    def thumbPos(self, val: float):
        self._thumb_pos = val
        self.update()

    def current_model(self) -> str:
        return self._options[self._index]

    def set_index(self, idx: int):
        idx = max(0, min(1, idx))
        if idx == self._index:
            return
        self._index = idx
        dur = anim_duration(500)
        if dur == 0:
            self._thumb_pos = float(idx)
            self.update()
        else:
            self._anim.stop()
            self._anim.setDuration(dur)
            self._anim.setEasingCurve(QEasingCurve.Type.InOutQuint)
            self._anim.setStartValue(self._thumb_pos)
            self._anim.setEndValue(float(idx))
            self._anim.start()
        self.model_changed.emit(self.current_model())

    def mouseMoveEvent(self, event):
        side = 0 if event.position().x() < self.width() * 0.5 else 1
        if side != self._hover_side:
            self._hover_side = side
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_side = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            clicked_side = 0 if event.position().x() < self.width() * 0.5 else 1
            if clicked_side != self._index:
                self.set_index(clicked_side)
            else:
                self.set_index(1 - self._index)
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        outer = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        outer_r = outer.height() * 0.5
        outer_path = QPainterPath()
        outer_path.addRoundedRect(outer, outer_r, outer_r)

        painter.fillPath(outer_path, QColor(13, 17, 15, 165))
        painter.setPen(QPen(QColor("#243029"), 1.5))
        painter.drawPath(outer_path)

        # Sliding pill thumb with subtle mid-flight squash/stretch
        pad = 4.0
        inner_h = outer.height() - pad * 2
        half_w = (outer.width() - pad * 2) * 0.5
        travel = half_w
        stretch = math.sin(math.pi * self._thumb_pos) * (half_w * 0.08)
        thumb_w = half_w + stretch
        thumb_x = outer.left() + pad + self._thumb_pos * travel - stretch * 0.5
        thumb_rect = QRectF(thumb_x, outer.top() + pad, thumb_w, inner_h)
        thumb_r = inner_h * 0.5

        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(thumb_rect, thumb_r, thumb_r)

        grad = QLinearGradient(thumb_rect.left(), thumb_rect.top(), thumb_rect.right(), thumb_rect.bottom())
        if self.isEnabled():
            grad.setColorAt(0.0, QColor("#10b981"))
            grad.setColorAt(0.55, QColor("#22c55e"))
            grad.setColorAt(1.0, QColor("#a3e635"))
        else:
            grad.setColorAt(0.0, QColor("#1a382b"))
            grad.setColorAt(1.0, QColor("#2a4220"))
        painter.fillPath(thumb_path, grad)

        # Blend text colors smoothly based on thumb position
        painter.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
        for i, label in enumerate(self._options):
            slot = QRectF(outer.left() + pad + i * half_w, outer.top() + pad, half_w, inner_h)
            active_amt = max(0.0, min(1.0, 1.0 - abs(self._thumb_pos - i)))
            if not self.isEnabled():
                tc = QColor("#6b7280") if active_amt < 0.5 else QColor("#9ca3af")
            else:
                # Interpolate between muted gray (#9ca3af) and deep emerald (#052e16)
                r = int(156 + (5 - 156) * active_amt)
                g = int(163 + (46 - 163) * active_amt)
                b = int(175 + (22 - 175) * active_amt)
                if active_amt < 0.2 and self._hover_side == i:
                    r, g, b = 220, 235, 225
                tc = QColor(r, g, b)
            painter.setPen(tc)
            painter.drawText(slot, Qt.AlignmentFlag.AlignCenter, label)


class AnimatedStrokeRadio(QRadioButton):
    """Radio button with a dark clean fill and an orbiting green->lime outer stroke when selected."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._angle = 0.0
        self._hover_t = 0.0
        self._scale = 1.0

        self._orbit_anim = QVariantAnimation(self)
        self._orbit_anim.setStartValue(0.0)
        self._orbit_anim.setEndValue(360.0)
        self._orbit_anim.setDuration(2600)
        self._orbit_anim.setLoopCount(-1)
        self._orbit_anim.valueChanged.connect(self._on_orbit_tick)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)
        self._scale_anim = QPropertyAnimation(self, b"radioScale", self)

        self.toggled.connect(self._on_toggled)

    @pyqtProperty(float)
    def radioScale(self) -> float:
        return self._scale

    @radioScale.setter
    def radioScale(self, val: float):
        self._scale = val
        self.update()

    def _on_orbit_tick(self, val: float):
        self._angle = val
        self.update()

    def _on_hover_tick(self, val: float):
        self._hover_t = val
        self.update()

    def _on_toggled(self, checked: bool):
        if checked and not prefers_reduced_motion():
            if self._orbit_anim.state() != QVariantAnimation.State.Running:
                self._orbit_anim.start()
        else:
            self._orbit_anim.stop()
        self.update()

    def _animate_hover(self, target: float, ms: int):
        dur = anim_duration(ms)
        if dur == 0:
            self._hover_t = target
            self.update()
            return
        self._hover_anim.stop()
        self._hover_anim.setDuration(dur)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _animate_scale(self, target: float, ms: int, easing):
        dur = anim_duration(ms)
        if dur == 0:
            self._scale = target
            self.update()
            return
        self._scale_anim.stop()
        self._scale_anim.setDuration(dur)
        self._scale_anim.setEasingCurve(easing)
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def enterEvent(self, event):
        self._animate_hover(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._animate_scale(0.965, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.isEnabled():
            self._animate_scale(1.0, 200, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 11.0, 11.0)

        # Keep background dark & clean even when checked (stroke-only highlight)
        bg = QColor(17, 21, 19, 165) if self.isChecked() else QColor(15, 18, 16, 155)
        if self._hover_t > 0.01 and self.isEnabled():
            bg = QColor(
                int(bg.red() + self._hover_t * 6),
                int(bg.green() + self._hover_t * 8),
                int(bg.blue() + self._hover_t * 6),
                bg.alpha(),
            )
        painter.fillPath(path, bg)

        if self.isChecked():
            # Soft outer aura + orbiting green->yellow-green stroke
            aura = QPen(QColor(74, 222, 128, 45), 4.0)
            painter.setPen(aura)
            painter.drawPath(path)

            grad = QConicalGradient(rect.center(), self._angle)
            grad.setColorAt(0.0, QColor("#10b981"))
            grad.setColorAt(0.25, QColor("#4ade80"))
            grad.setColorAt(0.5, QColor("#bef264"))
            grad.setColorAt(0.75, QColor("#a3e635"))
            grad.setColorAt(1.0, QColor("#10b981"))
            painter.setPen(QPen(grad, 2.0))
            painter.drawPath(path)
        else:
            border_c = QColor("#222b26")
            if self._hover_t > 0.01 and self.isEnabled():
                border_c = QColor(
                    int(34 + self._hover_t * 20),
                    int(43 + self._hover_t * 28),
                    int(38 + self._hover_t * 20),
                )
            painter.setPen(QPen(border_c, 1.2))
            painter.drawPath(path)

        # Clean centered label + subtle radio dot indicator
        text_color = QColor("#52525b") if not self.isEnabled() else (
            QColor("#ecfdf5") if self.isChecked() else QColor("#9ca3af")
        )
        painter.setFont(QFont(APP_FONT, 11, QFont.Weight.DemiBold))
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(self.text())
        dot_r = 4.5
        gap = 8.0
        total_w = dot_r * 2 + gap + tw
        start_x = cx - total_w * 0.5

        dot_center = QPointF(start_x + dot_r, cy)
        if self.isChecked():
            dot_grad = QLinearGradient(dot_center.x() - dot_r, dot_center.y() - dot_r, dot_center.x() + dot_r, dot_center.y() + dot_r)
            dot_grad.setColorAt(0.0, QColor("#4ade80"))
            dot_grad.setColorAt(1.0, QColor("#bef264"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_grad)
            painter.drawEllipse(dot_center, dot_r, dot_r)
        else:
            painter.setPen(QPen(QColor("#4b5563"), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(dot_center, dot_r, dot_r)

        painter.setPen(text_color)
        text_rect = QRectF(start_x + dot_r * 2 + gap, rect.top(), tw + 4, rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())


def reveal_in_explorer(target: Path):
    """Open Explorer highlighting target file, or open its parent directory."""
    if sys.platform == "win32" and target.exists():
        subprocess.Popen(["explorer", "/select,", str(target)])
    else:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        folder = target.parent if target.is_file() or not target.exists() else target
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


class QueueRowWidget(QWidget):
    """Single queued video item showing filename, metadata/progress status, and actions."""
    remove_requested = pyqtSignal(Path)
    reveal_requested = pyqtSignal(Path)

    def __init__(self, item: QueueItem, target_res: str, model_name: str, locked: bool = False):
        super().__init__()
        self.item = item
        self._locked = locked
        self.setFixedHeight(60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(8)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.name_label = QLabel()
        self.name_label.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        self.name_label.setToolTip(str(item.path))
        self.name_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.meta_label = QLabel()
        self.meta_label.setFont(QFont(APP_FONT, 9))
        self.meta_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        text_col.addWidget(self.name_label)
        text_col.addWidget(self.meta_label)
        layout.addLayout(text_col, stretch=1)

        self.reveal_btn = QPushButton("Reveal")
        self.reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reveal_btn.setMinimumHeight(36)
        self.reveal_btn.setStyleSheet("""
            QPushButton {
                background-color: #132219;
                color: #bef264;
                border: 1px solid #2d4a3a;
                border-radius: 8px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1b3124;
                border-color: #4ade80;
            }
        """)
        self.reveal_btn.clicked.connect(self._on_reveal)
        layout.addWidget(self.reveal_btn)

        self.remove_btn = QPushButton("✕")
        self.remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_btn.setFixedSize(36, 36)
        self.remove_btn.setToolTip("Remove from queue")
        self.remove_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #718078;
                border: none;
                border-radius: 8px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2a1215;
                color: #fca5a5;
            }
        """)
        self.remove_btn.clicked.connect(lambda: self.remove_requested.emit(self.item.path))
        layout.addWidget(self.remove_btn)

        self.refresh(target_res, model_name, locked)

    def _on_reveal(self):
        if self.item.output_path is not None:
            self.reveal_requested.emit(self.item.output_path)

    def _update_elided_name(self):
        avail = max(120, self.name_label.width() - 4)
        elided = self.name_label.fontMetrics().elidedText(
            self.item.path.name, Qt.TextElideMode.ElideMiddle, avail
        )
        self.name_label.setText(elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elided_name()

    def refresh(self, target_res: str, model_name: str, locked: bool, active_pct: int | None = None):
        self._locked = locked
        self._update_elided_name()

        st = self.item.status
        if st == "running":
            txt = f"Upscaling… {active_pct}%" if active_pct is not None and active_pct > 0 else f"Loading {model_name}…"
            meta_color = "#bef264"
            self.setToolTip(str(self.item.path))
        elif st == "done" and self.item.output_path:
            spec = f"{self.item.rendered_model} {self.item.rendered_res}".strip()
            spec_prefix = f"{spec} • " if spec else ""
            txt = f"{spec_prefix}Saved: {self.item.output_path.name}"
            meta_color = "#4ade80"
            self.setToolTip(str(self.item.output_path))
        elif st == "failed":
            txt = "Failed — hover for error details"
            meta_color = "#fca5a5"
            self.setToolTip(self.item.error_msg or "Upscale failed")
        elif st == "cancelled":
            txt = "Cancelled"
            meta_color = "#9ca3af"
            self.setToolTip(str(self.item.path))
        else:
            if self.item.width > 0:
                txt = f"{self.item.width}×{self.item.height} → {target_res} ({model_name})"
            else:
                txt = f"Probing… → {target_res} ({model_name})"
            meta_color = "#86efac" if self.item.width > 0 else "#718078"
            self.setToolTip(str(self.item.path))

        self.meta_label.setText(txt)
        self.meta_label.setStyleSheet(f"color: {meta_color}; background: transparent;")
        self.name_label.setStyleSheet("color: #ecfdf5; background: transparent;")

        self.reveal_btn.setVisible(st == "done" and self.item.output_path is not None)
        self.remove_btn.setVisible(not locked)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 11.0, 11.0)

        st = self.item.status
        if st == "running":
            bg, border = QColor(18, 32, 24, 185), QColor("#4ade80")
        elif st == "done":
            bg, border = QColor(14, 25, 19, 175), QColor("#2d5a3f")
        elif st == "failed":
            bg, border = QColor(34, 15, 17, 175), QColor("#7f1d1d")
        else:
            bg, border = QColor(13, 18, 15, 165), QColor("#1f2b24")

        painter.fillPath(path, bg)
        painter.setPen(QPen(border, 1.2))
        painter.drawPath(path)


class DropZoneCard(QWidget):
    """Giant '+' empty drop card that switches into queue or render history lists."""
    clicked = pyqtSignal()
    clear_requested = pyqtSignal()
    clear_history_requested = pyqtSignal()
    remove_requested = pyqtSignal(Path)
    reveal_requested = pyqtSignal(Path)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._has_files = False
        self._showing_history = False
        self._locked = False
        self._hovered = False
        self._pressed = False
        self._scale = 1.0
        self._bg_color = QColor(15, 19, 17, 145)
        self._border_color = QColor("#243029")
        self._row_widgets: dict[Path, QueueRowWidget] = {}
        self._history_widgets: list[QueueRowWidget] = []

        self._scale_anim = QPropertyAnimation(self, b"cardScale", self)
        self._bg_anim = QVariantAnimation(self)
        self._bg_anim.valueChanged.connect(self._on_bg_tick)
        self._border_anim = QVariantAnimation(self)
        self._border_anim.valueChanged.connect(self._on_border_tick)

        self._setup_ui()

    @pyqtProperty(float)
    def cardScale(self) -> float:
        return self._scale

    @cardScale.setter
    def cardScale(self, val: float):
        self._scale = val
        self.update()

    def _on_bg_tick(self, color: QColor):
        self._bg_color = color
        self.update()

    def _on_border_tick(self, color: QColor):
        self._border_color = color
        self.update()

    def _setup_ui(self):
        self.stack = QStackedLayout(self)
        self.stack.setContentsMargins(0, 0, 0, 0)

        pill_btn_style = """
            QPushButton {
                background-color: rgba(19, 26, 22, 210);
                color: #a7f3d0;
                border: 1px solid #243029;
                border-radius: 8px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1b2821;
                border-color: #4ade80;
                color: #ecfdf5;
            }
            QPushButton:disabled {
                color: #52525b;
                border-color: #1b221e;
            }
        """

        danger_btn_style = """
            QPushButton {
                background-color: rgba(19, 26, 22, 210);
                color: #9ca3af;
                border: 1px solid #243029;
                border-radius: 8px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2a1215;
                border-color: #ef4444;
                color: #fca5a5;
            }
            QPushButton:disabled {
                color: #52525b;
                border-color: #1b221e;
            }
        """

        scroll_style = """
            QScrollArea { background: transparent; border: none; }
            QScrollArea > QWidget > QWidget { background: transparent; }
            QScrollBar:vertical {
                background: transparent;
                width: 6px;
                margin: 2px 0;
            }
            QScrollBar::handle:vertical {
                background: #243029;
                border-radius: 3px;
                min-height: 24px;
            }
            QScrollBar::handle:vertical:hover { background: #34d399; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
        """

        # Page 0: Empty '+' drop state (with subtle top-right History pill when available)
        empty_page = QWidget()
        empty_page.setStyleSheet("background: transparent;")
        empty_outer = QVBoxLayout(empty_page)
        empty_outer.setContentsMargins(12, 10, 12, 18)
        empty_outer.setSpacing(0)

        empty_top = QHBoxLayout()
        empty_top.setContentsMargins(4, 0, 4, 0)
        empty_top.addStretch(1)
        self.empty_history_btn = QPushButton("History")
        self.empty_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_history_btn.setMinimumHeight(32)
        self.empty_history_btn.setStyleSheet(pill_btn_style)
        self.empty_history_btn.setVisible(False)
        self.empty_history_btn.clicked.connect(lambda: self.show_history(True))
        empty_top.addWidget(self.empty_history_btn)
        empty_outer.addLayout(empty_top)

        empty_center = QVBoxLayout()
        empty_center.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_center.setContentsMargins(16, 8, 16, 20)
        empty_center.setSpacing(10)

        self.plus_label = QLabel("+")
        self.plus_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.plus_label.setWordWrap(True)
        self.plus_label.setFont(QFont(APP_FONT, 64, QFont.Weight.Light))
        self.plus_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self.sub_label = QLabel("Drop videos or folders anywhere, or click to add")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_label.setWordWrap(True)
        self.sub_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        empty_center.addWidget(self.plus_label)
        empty_center.addWidget(self.sub_label)
        empty_outer.addLayout(empty_center, stretch=1)
        self.stack.addWidget(empty_page)

        # Page 1: Scrollable multi-file queue list
        queue_page = QWidget()
        queue_page.setStyleSheet("background: transparent;")
        queue_layout = QVBoxLayout(queue_page)
        queue_layout.setContentsMargins(12, 10, 12, 10)
        queue_layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(4, 0, 4, 0)
        header_row.setSpacing(6)

        self.count_label = QLabel("0 videos queued")
        self.count_label.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        self.count_label.setStyleSheet("color: #d9f99d; background: transparent;")
        header_row.addWidget(self.count_label, stretch=1)

        self.queue_history_btn = QPushButton("History")
        self.queue_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.queue_history_btn.setMinimumHeight(34)
        self.queue_history_btn.setStyleSheet(pill_btn_style)
        self.queue_history_btn.setVisible(False)
        self.queue_history_btn.clicked.connect(lambda: self.show_history(True))
        header_row.addWidget(self.queue_history_btn)

        self.add_more_btn = QPushButton("+ Add")
        self.add_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_more_btn.setMinimumHeight(34)
        self.add_more_btn.setStyleSheet(pill_btn_style)
        self.add_more_btn.clicked.connect(self.clicked.emit)
        header_row.addWidget(self.add_more_btn)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setMinimumHeight(34)
        self.clear_btn.setStyleSheet(danger_btn_style)
        self.clear_btn.clicked.connect(self.clear_requested.emit)
        header_row.addWidget(self.clear_btn)
        queue_layout.addLayout(header_row)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet(scroll_style)

        self.list_container = QWidget()
        self.list_container.setStyleSheet("background: transparent;")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.list_layout.setContentsMargins(0, 0, 2, 0)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch(1)

        self.scroll_area.setWidget(self.list_container)
        queue_layout.addWidget(self.scroll_area, stretch=1)
        self.stack.addWidget(queue_page)

        # Page 2: Render History list
        history_page = QWidget()
        history_page.setStyleSheet("background: transparent;")
        history_layout = QVBoxLayout(history_page)
        history_layout.setContentsMargins(12, 10, 12, 10)
        history_layout.setSpacing(8)

        hist_header = QHBoxLayout()
        hist_header.setContentsMargins(4, 0, 4, 0)
        hist_header.setSpacing(6)

        self.hist_count_label = QLabel("History")
        self.hist_count_label.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        self.hist_count_label.setStyleSheet("color: #bef264; background: transparent;")
        hist_header.addWidget(self.hist_count_label, stretch=1)

        self.back_btn = QPushButton("← Back")
        self.back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_btn.setMinimumHeight(34)
        self.back_btn.setStyleSheet(pill_btn_style)
        self.back_btn.clicked.connect(lambda: self.show_history(False))
        hist_header.addWidget(self.back_btn)

        self.clear_hist_btn = QPushButton("Clear")
        self.clear_hist_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_hist_btn.setMinimumHeight(34)
        self.clear_hist_btn.setStyleSheet(danger_btn_style)
        self.clear_hist_btn.clicked.connect(self.clear_history_requested.emit)
        hist_header.addWidget(self.clear_hist_btn)
        history_layout.addLayout(hist_header)

        self.hist_scroll = QScrollArea()
        self.hist_scroll.setWidgetResizable(True)
        self.hist_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.hist_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hist_scroll.setStyleSheet(scroll_style)

        self.hist_container = QWidget()
        self.hist_container.setStyleSheet("background: transparent;")
        self.hist_layout = QVBoxLayout(self.hist_container)
        self.hist_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.hist_layout.setContentsMargins(0, 0, 2, 0)
        self.hist_layout.setSpacing(6)
        self.hist_layout.addStretch(1)

        self.hist_scroll.setWidget(self.hist_container)
        history_layout.addWidget(self.hist_scroll, stretch=1)
        self.stack.addWidget(history_page)

        self.stack.setCurrentIndex(0)
        self._update_label_colors()

    def show_history(self, show: bool):
        self._showing_history = show and len(self._history_widgets) > 0
        if self._showing_history:
            self.stack.setCurrentIndex(2)
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif self._has_files:
            self.stack.setCurrentIndex(1)
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.stack.setCurrentIndex(0)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_label_colors()
        self._animate_colors(160)

    def sync_history(self, history_items: list[QueueItem], target_res: str, model_name: str):
        for hw in self._history_widgets:
            hw.hide()
            self.hist_layout.removeWidget(hw)
            hw.setParent(None)
            hw.deleteLater()
        self._history_widgets.clear()

        count = len(history_items)
        has_hist = count > 0
        self.empty_history_btn.setVisible(has_hist)
        self.queue_history_btn.setVisible(has_hist)
        self.empty_history_btn.setText(f"History ({count})")
        self.queue_history_btn.setText(f"History ({count})")
        self.hist_count_label.setText(f"Rendered ({count})")

        for item in history_items:
            rw = QueueRowWidget(item, target_res, model_name, locked=True)
            rw.reveal_requested.connect(self.reveal_requested.emit)
            self.hist_layout.insertWidget(self.hist_layout.count() - 1, rw)
            self._history_widgets.append(rw)

        if not has_hist and self._showing_history:
            self.show_history(False)

    def _target_colors(self) -> tuple[QColor, QColor]:
        if self._hovered:
            if self._has_files:
                return QColor(16, 24, 20, 165), QColor("#34d399")
            return QColor(18, 26, 22, 170), QColor("#34d399")
        if self._has_files:
            return QColor(14, 20, 17, 155), QColor("#2d4a3a")
        return QColor(15, 19, 17, 145), QColor("#243029")

    def _animate_colors(self, ms: int = 160):
        target_bg, target_border = self._target_colors()
        dur = anim_duration(ms)
        if dur == 0:
            self._bg_color = target_bg
            self._border_color = target_border
            self.update()
            return

        self._bg_anim.stop()
        self._bg_anim.setDuration(dur)
        self._bg_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._bg_anim.setStartValue(self._bg_color)
        self._bg_anim.setEndValue(target_bg)
        self._bg_anim.start()

        self._border_anim.stop()
        self._border_anim.setDuration(dur)
        self._border_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._border_anim.setStartValue(self._border_color)
        self._border_anim.setEndValue(target_border)
        self._border_anim.start()

    def _animate_scale(self, target: float, ms: int = 180, easing=QEasingCurve.Type.OutCubic):
        dur = anim_duration(ms)
        if dur == 0:
            self._scale = target
            self.update()
            return
        self._scale_anim.stop()
        self._scale_anim.setDuration(dur)
        self._scale_anim.setEasingCurve(easing)
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def _update_label_colors(self):
        if self._hovered and not self._has_files:
            plus_color, sub_color = "#bef264", "#a7f3d0"
        else:
            plus_color, sub_color = "#d9f99d", "#718078"
        self.plus_label.setStyleSheet(f"color: {plus_color}; background: transparent;")
        self.sub_label.setStyleSheet(f"color: {sub_color}; font-size: 13px; background: transparent;")

    def sync_queue(
        self,
        items: list[QueueItem],
        target_res: str,
        model_name: str,
        locked: bool = False,
        animate_settle: bool = False,
    ):
        self._locked = locked
        had_files = self._has_files
        self._has_files = len(items) > 0
        self._showing_history = False

        # Clear existing row widgets immediately so removed rows never linger as ghosts
        for rw in self._row_widgets.values():
            rw.hide()
            self.list_layout.removeWidget(rw)
            rw.setParent(None)
            rw.deleteLater()
        self._row_widgets.clear()

        if not items:
            self.stack.setCurrentIndex(0)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.stack.setCurrentIndex(1)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            noun = "video" if len(items) == 1 else "videos"
            self.count_label.setText(f"{len(items)} {noun} queued")
            self.add_more_btn.setEnabled(not locked)
            self.clear_btn.setEnabled(not locked)

            for item in items:
                rw = QueueRowWidget(item, target_res, model_name, locked=locked)
                rw.remove_requested.connect(self.remove_requested.emit)
                rw.reveal_requested.connect(self.reveal_requested.emit)
                self.list_layout.insertWidget(self.list_layout.count() - 1, rw)
                self._row_widgets[item.path] = rw

        self._update_label_colors()
        self._animate_colors(180)

        if animate_settle and (not had_files or len(items) > 0):
            self._scale = 0.97
            self._animate_scale(1.0, ms=220, easing=QEasingCurve.Type.OutBack)

    def update_item(
        self,
        item: QueueItem,
        target_res: str,
        model_name: str,
        locked: bool,
        active_pct: int | None = None,
        scroll_into_view: bool = False,
    ):
        rw = self._row_widgets.get(item.path)
        if rw is not None:
            rw.refresh(target_res, model_name, locked, active_pct=active_pct)
            if scroll_into_view:
                self.scroll_area.ensureWidgetVisible(rw, 0, 12)

    def set_locked(self, items: list[QueueItem], target_res: str, model_name: str, locked: bool):
        self._locked = locked
        self.add_more_btn.setEnabled(not locked)
        self.clear_btn.setEnabled(not locked)
        for item in items:
            self.update_item(item, target_res, model_name, locked)

    def refresh_all_items(self, items: list[QueueItem], target_res: str, model_name: str):
        for item in items:
            self.update_item(item, target_res, model_name, self._locked)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 18.0, 18.0)
        painter.fillPath(path, self._bg_color)

        pen = QPen(self._border_color, 1.8, Qt.PenStyle.DashLine)
        pen.setDashPattern([6.0, 5.0])
        painter.setPen(pen)
        painter.drawPath(path)

    def enterEvent(self, event):
        self._hovered = True
        self._update_label_colors()
        self._animate_colors(140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self._update_label_colors()
        self._animate_colors(160)
        self._animate_scale(1.0, ms=160)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self._has_files and not self._showing_history and not self._locked:
            self._pressed = True
            self._animate_scale(0.975, ms=90, easing=QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self._animate_scale(1.0, ms=180, easing=QEasingCurve.Type.OutBack)
            if not self._has_files and not self._showing_history and not self._locked and self.rect().contains(event.pos()):
                self.clicked.emit()
        super().mouseReleaseEvent(event)


class TactileExportButton(QPushButton):
    """Primary Export/Cancel button with custom-painted iridescent green gradient and spring press."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setFixedHeight(52)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode = "idle"
        self._hover_t = 0.0
        self._scale = 1.0

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)
        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)

    @pyqtProperty(float)
    def btnScale(self) -> float:
        return self._scale

    @btnScale.setter
    def btnScale(self, val: float):
        self._scale = val
        self.update()

    def set_mode(self, mode: str):
        self._mode = mode
        self.update()

    def _on_hover_tick(self, val: float):
        self._hover_t = val
        self.update()

    def _animate_hover(self, target: float, ms: int):
        dur = anim_duration(ms)
        if dur == 0:
            self._hover_t = target
            self.update()
            return
        self._hover_anim.stop()
        self._hover_anim.setDuration(dur)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.setStartValue(self._hover_t)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _animate_scale(self, target: float, ms: int, easing):
        dur = anim_duration(ms)
        if dur == 0:
            self._scale = target
            self.update()
            return
        self._scale_anim.stop()
        self._scale_anim.setDuration(dur)
        self._scale_anim.setEasingCurve(easing)
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(target)
        self._scale_anim.start()

    def enterEvent(self, event):
        if self.isEnabled():
            self._animate_hover(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._animate_scale(0.97, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.isEnabled():
            self._animate_scale(1.0, 200, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)

        if not self.isEnabled():
            painter.fillPath(path, QColor("#141916"))
            painter.setPen(QPen(QColor("#1f2923"), 1.0))
            painter.drawPath(path)
            painter.setPen(QColor("#4b5563"))
            painter.setFont(QFont(APP_FONT, 12, QFont.Weight.DemiBold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
            return

        if self._mode == "running":
            c1 = QColor("#dc2626") if self._hover_t < 0.5 else QColor("#ef4444")
            painter.fillPath(path, c1)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(QFont(APP_FONT, 12, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
            return

        # Clean green -> yellow-green iridescent gradient
        grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        if self._hover_t > 0.01:
            grad.setColorAt(0.0, QColor("#34d399"))
            grad.setColorAt(0.55, QColor("#4ade80"))
            grad.setColorAt(1.0, QColor("#bef264"))
        else:
            grad.setColorAt(0.0, QColor("#10b981"))
            grad.setColorAt(0.55, QColor("#22c55e"))
            grad.setColorAt(1.0, QColor("#a3e635"))

        painter.fillPath(path, grad)
        painter.setPen(QColor("#052e16"))
        painter.setFont(QFont(APP_FONT, 12, QFont.Weight.Bold))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class FullWindowDropOverlay(QWidget):
    """Full-window overlay shown while dragging files anywhere over the window."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._valid = True
        self._shake_x = 0.0

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity)

        self._fade_anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._shake_anim = QPropertyAnimation(self, b"shakeOffset", self)

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(8)

        self.title_label = QLabel("Drop video here")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setFont(QFont(APP_FONT, 20, QFont.Weight.DemiBold))

        self.sub_label = QLabel("Upscale with Rhea")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_label.setWordWrap(True)
        self.sub_label.setFont(QFont(APP_FONT, 13))

        layout.addWidget(self.title_label)
        layout.addWidget(self.sub_label)
        self.hide()

    @pyqtProperty(float)
    def shakeOffset(self) -> float:
        return self._shake_x

    @shakeOffset.setter
    def shakeOffset(self, val: float):
        self._shake_x = val
        self.update()

    def show_drag(self, valid: bool, target_res: str = "4K", model_name: str = "Rhea", has_existing: bool = False):
        self._valid = valid
        if valid:
            self.title_label.setText("Drop to add to queue" if has_existing else "Drop video(s) here")
            self.sub_label.setText(f"Upscale to {target_res} with {model_name}")
            self.title_label.setStyleSheet("color: #ecfdf5; background: transparent;")
            self.sub_label.setStyleSheet("color: #bef264; background: transparent;")
        else:
            self.title_label.setText("No videos found")
            self.sub_label.setText("Drop video files or folders with videos (.mp4, .mov, .mkv, …)")
            self.title_label.setStyleSheet("color: #fef2f2; background: transparent;")
            self.sub_label.setStyleSheet("color: #fca5a5; background: transparent;")

        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()

        dur = anim_duration(140)
        if dur == 0:
            self._opacity.setOpacity(1.0)
        else:
            self._fade_anim.stop()
            self._fade_anim.setDuration(dur)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.setStartValue(self._opacity.opacity())
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()

        if not valid:
            self._trigger_shake()

    def hide_drag(self):
        dur = anim_duration(120)
        if dur == 0:
            self._opacity.setOpacity(0.0)
            self.hide()
            return
        self._fade_anim.stop()
        self._fade_anim.setDuration(dur)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.setStartValue(self._opacity.opacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.finished.connect(self._on_fade_out_done)
        self._fade_anim.start()

    def _on_fade_out_done(self):
        try:
            self._fade_anim.finished.disconnect(self._on_fade_out_done)
        except TypeError:
            pass
        if self._opacity.opacity() == 0.0:
            self.hide()

    def _trigger_shake(self):
        dur = anim_duration(260)
        if dur == 0:
            return
        self._shake_anim.stop()
        self._shake_anim.setDuration(dur)
        self._shake_anim.setKeyValueAt(0.0, 0.0)
        self._shake_anim.setKeyValueAt(0.2, -8.0)
        self._shake_anim.setKeyValueAt(0.45, 7.0)
        self._shake_anim.setKeyValueAt(0.7, -4.0)
        self._shake_anim.setKeyValueAt(0.88, 2.0)
        self._shake_anim.setKeyValueAt(1.0, 0.0)
        self._shake_anim.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = QColor(6, 20, 14, 246) if self._valid else QColor(36, 13, 16, 246)
        border = QColor("#4ade80") if self._valid else QColor("#ef4444")

        outer = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        outer_path = QPainterPath()
        outer_path.addRoundedRect(outer, 16.0, 16.0)
        painter.fillPath(outer_path, bg)

        rect = QRectF(self.rect()).adjusted(14 + self._shake_x, 14, -14 + self._shake_x, -14)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        pen = QPen(border, 2.5, Qt.PenStyle.DashLine)
        pen.setDashPattern([8.0, 6.0])
        painter.setPen(pen)
        painter.drawPath(path)


class RenderingOverlay(QWidget):
    """Full-window takeover morphing directly from the vector 'TOPAZ QUICK' title glyphs."""
    cancel_requested = pyqtSignal()
    ok_requested = pyqtSignal()
    minimize_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent: QWidget, window: QMainWindow):
        super().__init__(parent)
        self._win = window
        self._drag_pos = None
        self._phase = 0.0
        self._pct = 0
        self._indeterminate = True
        self._done_mode = False
        self._tone = "running"  # running | success | partial | error
        self._reduced = prefers_reduced_motion()

        # Vector glyph morph state (0.0 = exact 'TOPAZ QUICK' glyphs, 1.0 = full window)
        self._reveal = 0.0
        self._title_path = QPainterPath()
        self._anchor = QPointF(110.0, 28.0)
        self._anchor_clearance = 3.0
        self._content_snapshot = None

        self._reveal_anim = QPropertyAnimation(self, b"revealProgress", self)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_tick)

        self._setup_ui()
        self.hide()

    @pyqtProperty(float)
    def revealProgress(self) -> float:
        return self._reveal

    @revealProgress.setter
    def revealProgress(self, val: float):
        self._reveal = max(0.0, min(1.0, float(val)))
        is_full = self._reveal >= 0.999
        if is_full:
            if not self._content.isVisible():
                self._content.show()
            self._content_snapshot = None
        else:
            if self._content.isVisible():
                self._content.hide()
        # Keep real title visible underneath near t=0 so open/close crossfades with zero pop
        if hasattr(self._win, "header") and hasattr(self._win.header, "title_label"):
            self._win.header.title_label.setVisible(self._reveal < 0.26)
        self.update()

    def _capture_content_snapshot(self):
        """Render inner overlay controls to an offscreen pixmap for crisp vector matte clipping."""
        if self.width() <= 0 or self.height() <= 0:
            self._content_snapshot = None
            return
        self._content.setGeometry(self.rect())
        self._content.layout().activate()
        self._content_snapshot = self._content.grab()

    def _build_title_vector(self):
        """Build exact vector QPainterPath of 'TOPAZ QUICK' and locate its thickest solid stem."""
        try:
            title = self._win.header.title_label
            title_font = getattr(title, "_font", title.font())
            title_text = getattr(title, "_text", "TOPAZ QUICK")
            fm = QFontMetrics(title_font, title)
            top_left = title.mapTo(self.parentWidget(), QPointF(0.0, 0.0).toPoint())
            baseline_x = float(top_left.x())
            baseline_y = float(top_left.y()) + (title.height() + fm.ascent() - fm.descent()) * 0.5

            path = QPainterPath()
            path.setFillRule(Qt.FillRule.WindingFill)
            path.addText(QPointF(baseline_x, baseline_y), title_font, title_text)
            # Simplify merges overlapping variable-font contours (like the 'Q' tail)
            # into clean single-boundary vector outlines with zero internal crossing lines.
            path = path.simplified()
            path.setFillRule(Qt.FillRule.WindingFill)
            self._title_path = path

            br = path.boundingRect()
            if br.isEmpty():
                self._anchor = QPointF(110.0, 28.0)
                self._anchor_clearance = 3.0
                return

            # Find a guaranteed interior point inside the thickest solid letter stem
            # so exponential scaling floods the entire window without hitting a counter hole.
            mid_x = br.center().x()
            best_pt = br.center()
            best_score = (-1.0, -1e9)
            dirs = (
                (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0),
                (0.707, 0.707), (-0.707, 0.707), (0.707, -0.707), (-0.707, -0.707),
            )
            x_start = int(br.left() + br.width() * 0.12)
            x_end = int(br.right() - br.width() * 0.12)
            y_start = int(br.top() + br.height() * 0.15)
            y_end = int(br.bottom() - br.height() * 0.15)

            for y in range(y_start, y_end + 1, 2):
                for x in range(x_start, x_end + 1, 2):
                    pt = QPointF(float(x), float(y))
                    if not path.contains(pt):
                        continue
                    clearance = 0.0
                    for r in (1.0, 2.0, 2.6, 3.2, 3.8, 4.5, 5.2, 6.0):
                        if all(path.contains(QPointF(x + dx * r, y + dy * r)) for dx, dy in dirs):
                            clearance = r
                        else:
                            break
                    score = (clearance, -abs(x - mid_x))
                    if score > best_score:
                        best_score = score
                        best_pt = pt

            self._anchor = best_pt
            self._anchor_clearance = max(1.8, best_score[0])
        except Exception:
            self._title_path = QPainterPath()
            self._anchor = QPointF(110.0, 28.0)
            self._anchor_clearance = 3.0

    def _setup_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self._content = QWidget(self)
        self._content.setStyleSheet("background: transparent;")
        outer_layout.addWidget(self._content)

        layout = QVBoxLayout(self._content)
        layout.setContentsMargins(20, 12, 20, 20)
        layout.setSpacing(12)

        # Minimal top bar: clip/model pill + integrated window controls
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(6)

        self.meta_pill = QLabel("Rhea • 4K")
        self.meta_pill.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        self.meta_pill.setStyleSheet("""
            QLabel {
                background-color: rgba(4, 33, 17, 36);
                color: #032010;
                border: 1px solid rgba(4, 33, 17, 45);
                border-radius: 10px;
                padding: 6px 12px;
            }
        """)
        self.meta_pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top_bar.addWidget(self.meta_pill)
        top_bar.addStretch(1)

        ctrl_style = """
            QPushButton {
                background-color: transparent;
                color: #032010;
                border: none;
                border-radius: 10px;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(4, 33, 17, 32);
            }
        """
        close_style = """
            QPushButton {
                background-color: transparent;
                color: #032010;
                border: none;
                border-radius: 10px;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #dc2626;
                color: #ffffff;
            }
        """

        self.min_btn = QPushButton("—")
        self.min_btn.setFixedSize(44, 44)
        self.min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.min_btn.setStyleSheet(ctrl_style)
        self.min_btn.clicked.connect(self.minimize_requested.emit)
        top_bar.addWidget(self.min_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(44, 44)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setStyleSheet(close_style)
        self.close_btn.clicked.connect(self.close_requested.emit)
        top_bar.addWidget(self.close_btn)
        layout.addLayout(top_bar)

        layout.addStretch(1)

        # Big center status headline
        self.hero_label = QLabel("Rendering 0%")
        self.hero_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_label.setFont(QFont(APP_FONT, 36, QFont.Weight.Bold))
        self.hero_label.setStyleSheet("color: #032010; background: transparent;")
        self.hero_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.hero_label)

        self.sub_status = QLabel("Initializing…")
        self.sub_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_status.setWordWrap(True)
        self.sub_status.setFont(QFont(APP_FONT, 11, QFont.Weight.Medium))
        self.sub_status.setStyleSheet("color: #05331a; background: transparent;")
        self.sub_status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.sub_status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        self.bar.setStyleSheet("""
            QProgressBar {
                background-color: rgba(4, 33, 17, 45);
                border-radius: 2px;
                border: none;
            }
            QProgressBar::chunk {
                background-color: #032010;
                border-radius: 2px;
            }
        """)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(32, 6, 32, 0)
        bar_row.addWidget(self.bar)
        layout.addLayout(bar_row)

        layout.addStretch(1)

        # High-contrast frosted live log panel below status
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(400)
        self.log_box.setFixedHeight(175)
        self.log_box.setPlaceholderText("Live log…")
        self.log_box.setFont(QFont("Consolas", 9))
        self.log_box.setStyleSheet("""
            QPlainTextEdit {
                background-color: rgba(7, 15, 11, 224);
                color: #a7f3d0;
                border: 1px solid rgba(4, 33, 17, 80);
                border-radius: 12px;
                padding: 10px;
            }
        """)
        layout.addWidget(self.log_box)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedHeight(44)
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setFont(QFont(APP_FONT, 11, QFont.Weight.DemiBold))
        self._apply_action_btn_style(done=False)
        self.cancel_btn.clicked.connect(self._on_action_clicked)
        layout.addWidget(self.cancel_btn)

    def _on_action_clicked(self):
        if self._done_mode:
            self.ok_requested.emit()
        else:
            self.cancel_requested.emit()

    def _apply_action_btn_style(self, done: bool, tone: str = "success"):
        if done:
            text_color = "#bef264" if tone == "success" else ("#fde68a" if tone == "partial" else "#fecaca")
            self.cancel_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: #032010;
                    color: {text_color};
                    border: 1px solid rgba(3, 32, 16, 120);
                    border-radius: 12px;
                    font-weight: 700;
                }}
                QPushButton:hover {{
                    background-color: #07381c;
                    color: #ffffff;
                }}
            """)
        else:
            self.cancel_btn.setStyleSheet("""
                QPushButton {
                    background-color: rgba(4, 33, 17, 34);
                    color: #032010;
                    border: 1px solid rgba(4, 33, 17, 50);
                    border-radius: 12px;
                }
                QPushButton:hover {
                    background-color: #dc2626;
                    border-color: #dc2626;
                    color: #ffffff;
                }
                QPushButton:disabled {
                    color: rgba(3, 32, 16, 120);
                }
            """)

    def _apply_tone_text_colors(self, tone: str):
        if tone == "error":
            hero_c, sub_c = "#2a0808", "#450a0a"
            bar_bg, bar_chunk = "rgba(42, 8, 8, 45)", "#2a0808"
        elif tone == "partial":
            hero_c, sub_c = "#291802", "#451a03"
            bar_bg, bar_chunk = "rgba(41, 24, 2, 45)", "#291802"
        else:
            hero_c, sub_c = "#032010", "#05331a"
            bar_bg, bar_chunk = "rgba(4, 33, 17, 45)", "#032010"

        self.hero_label.setStyleSheet(f"color: {hero_c}; background: transparent;")
        self.sub_status.setStyleSheet(f"color: {sub_c}; background: transparent;")
        self.bar.setStyleSheet(f"""
            QProgressBar {{
                background-color: {bar_bg};
                border-radius: 2px;
                border: none;
            }}
            QProgressBar::chunk {{
                background-color: {bar_chunk};
                border-radius: 2px;
            }}
        """)

    def _on_tick(self):
        self._phase = (self._phase + 0.014) % (2.0 * math.pi)
        self.update()

    def show_rendering(self, model_name: str, target_res: str, total_files: int):
        self.log_box.clear()
        self._pct = 0
        self._indeterminate = True
        self._done_mode = False
        self._tone = "running"
        self._apply_tone_text_colors("running")
        self._apply_action_btn_style(done=False)
        self.bar.setRange(0, 0)
        self.hero_label.setText("Rendering 0%")
        noun = "video" if total_files == 1 else "videos"
        self.sub_status.setText(f"Preparing {total_files} {noun}…")
        self.meta_pill.setText(f"{model_name} • {target_res}")
        self.cancel_btn.setText("Cancel")
        self.cancel_btn.setEnabled(True)

        self.setGeometry(self.parentWidget().rect())
        self._build_title_vector()
        self.raise_()
        self.show()

        if not self._reduced and not self._anim_timer.isActive():
            self._anim_timer.start()

        dur = anim_duration(580)
        self._reveal_anim.stop()
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        if dur == 0:
            self.revealProgress = 1.0
        else:
            self._capture_content_snapshot()
            self.revealProgress = 0.0
            self._reveal_anim.setDuration(dur)
            self._reveal_anim.setEasingCurve(QEasingCurve.Type.InOutQuart)
            self._reveal_anim.setStartValue(0.0)
            self._reveal_anim.setEndValue(1.0)
            self._reveal_anim.start()

    def show_finished(self, tone: str, title: str, subtitle: str):
        """Keep full-window takeover active in completion state with a single OK button."""
        self._done_mode = True
        self._tone = tone
        self._anim_timer.stop()
        self._apply_tone_text_colors(tone)
        self._apply_action_btn_style(done=True, tone=tone)

        self.hero_label.setText(title)
        self.sub_status.setText(subtitle)
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if tone == "success" else self._pct)
        self.cancel_btn.setText("OK")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setDefault(True)

        # Ensure overlay is fully expanded even if a short clip finished mid-reveal
        self._reveal_anim.stop()
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        self.setGeometry(self.parentWidget().rect())
        self._build_title_vector()
        self._win.header.title_label.setVisible(False)
        self.revealProgress = 1.0
        self.raise_()
        self.show()
        self.cancel_btn.setFocus()
        self.update()

    def hide_rendering(self):
        self._build_title_vector()
        dur = anim_duration(580)
        self._reveal_anim.stop()
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        if dur == 0:
            self._anim_timer.stop()
            self._content_snapshot = None
            self.revealProgress = 0.0
            self._win.header.title_label.setVisible(True)
            self.hide()
            return
        self._capture_content_snapshot()
        self._content.hide()
        start_r = min(0.998, max(0.0, self._reveal))
        self._reveal = start_r
        self._reveal_anim.setDuration(dur)
        self._reveal_anim.setEasingCurve(QEasingCurve.Type.InOutQuart)
        self._reveal_anim.setStartValue(start_r)
        self._reveal_anim.setEndValue(0.0)
        self._reveal_anim.finished.connect(self._on_collapse_done)
        self._reveal_anim.start()

    def _on_collapse_done(self):
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        if self._reveal <= 0.001:
            self._anim_timer.stop()
            self._content_snapshot = None
            self._win.header.title_label.setVisible(True)
            self.hide()

    def set_file_loading(self, idx: int, total: int, filename: str, model_name: str, target_res: str):
        prefix = f"{idx}/{total} • " if total > 1 else ""
        self.meta_pill.setText(f"{prefix}{filename}  •  {model_name} {target_res}")
        if idx == 1:
            self.bar.setRange(0, 0)
            self.hero_label.setText("Rendering 0%")
        self.sub_status.setText(f"Loading {model_name} model for {filename}…")

    def set_progress(self, overall_pct: int, sub_text: str):
        self._pct = overall_pct
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 100)
        self.bar.setValue(overall_pct)
        self.hero_label.setText(f"Rendering {overall_pct}%")
        self.sub_status.setText(sub_text)

    def set_cancelling(self):
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText("Cancelling…")
        self.sub_status.setText("Stopping ffmpeg…")

    def append_log(self, text: str):
        self.log_box.appendPlainText(text)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        event.accept()

    def paintEvent(self, event):
        if self._reveal <= 0.001:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        window_path = QPainterPath()
        window_path.addRoundedRect(rect, 15.0, 15.0)

        # Build gradient matching active / completion tone
        shift = math.sin(self._phase) * (rect.width() * 0.25)
        grad = QLinearGradient(rect.left() + shift, rect.top(), rect.right() - shift, rect.bottom())
        if self._tone == "error":
            grad.setColorAt(0.0, QColor("#ef4444"))
            grad.setColorAt(0.5, QColor("#f87171"))
            grad.setColorAt(1.0, QColor("#fb923c"))
            border_c = QColor(254, 202, 202, 180)
            edge_glow = QColor(254, 226, 226, 200)
        elif self._tone == "partial":
            grad.setColorAt(0.0, QColor("#f59e0b"))
            grad.setColorAt(0.5, QColor("#fbbf24"))
            grad.setColorAt(1.0, QColor("#bef264"))
            border_c = QColor(254, 240, 138, 180)
            edge_glow = QColor(254, 249, 195, 200)
        else:
            grad.setColorAt(0.0, QColor("#10b981"))
            grad.setColorAt(0.5, QColor("#22c55e"))
            grad.setColorAt(1.0, QColor("#a3e635"))
            border_c = QColor(190, 242, 100, 180)
            edge_glow = QColor(217, 249, 157, 210)

        # Full expanded state: fast direct paint
        if self._reveal >= 0.999 or self._title_path.isEmpty():
            painter.fillPath(window_path, grad)
            painter.setPen(QPen(border_c, 1.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(window_path)
            return

        t = self._reveal
        # Smooth overall wave opacity fade near t=0 so open & close melt cleanly into the title
        wave_opacity = ease_in_out_cubic(min(1.0, t / 0.24))

        # Center of the radial wave sits on the exact vector center of 'TOPAZ QUICK'
        br = self._title_path.boundingRect() if not self._title_path.isEmpty() else QRectF(22, 17, 182, 22)
        ox, oy = br.center().x(), br.center().y()
        max_dx = max(ox, rect.right() - ox)
        max_dy = max(oy, rect.bottom() - oy)
        max_radius = math.hypot(max_dx, max_dy) + 12.0

        # Smooth radial circle starts blooming from inside the glowing title glyphs
        circle_t = max(0.0, min(1.0, (t - 0.06) / 0.94))
        circle_r = max_radius * (circle_t ** 1.15)
        circle_path = QPainterPath()
        circle_path.addEllipse(QPointF(ox, oy), circle_r, circle_r)
        active_path = window_path.intersected(circle_path)

        painter.save()
        painter.setClipPath(window_path)

        # Subtle backdrop veil fading smoothly with the wave
        veil_alpha = int(min(1.0, t / 0.50) * 115 * wave_opacity)
        if veil_alpha > 0:
            painter.fillPath(window_path, QColor(6, 12, 9, veil_alpha))

        # Draw clean, notch-free radial gradient wave
        painter.save()
        painter.setOpacity(wave_opacity)
        painter.fillPath(active_path, grad)

        # Draw clipped overlay content (Rendering **% / Done!) cleanly inside the radial wave
        if self._content_snapshot is not None and t > 0.42:
            content_alpha = ease_in_out_cubic(min(1.0, (t - 0.42) / 0.40))
            painter.save()
            painter.setClipPath(active_path, Qt.ClipOperation.IntersectClip)
            painter.setOpacity(content_alpha * wave_opacity)
            painter.drawPixmap(0, 0, self._content_snapshot)
            painter.restore()

        # Subtle glowing leading-edge ring along the expanding/collapsing circle
        if 0.08 < t < 0.97:
            ring_alpha = int(math.sin(math.pi * circle_t) * 185 * wave_opacity)
            if ring_alpha > 0:
                glow_c = QColor(edge_glow)
                glow_c.setAlpha(ring_alpha)
                painter.setPen(QPen(glow_c, 2.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(circle_path)
        painter.restore()

        # Hybrid vector 'TOPAZ QUICK' glyphs gently swell & melt into/out of the radial wave
        if not self._title_path.isEmpty() and t < 0.44:
            glyph_t = max(0.0, min(1.0, t / 0.44))
            glyph_scale = 1.0 + 1.15 * ease_in_out_cubic(glyph_t)
            glyph_alpha = (1.0 - ease_in_out_cubic(max(0.0, (t - 0.10) / 0.34))) * wave_opacity
            if glyph_alpha > 0.01:
                xf = QTransform()
                xf.translate(ox, oy)
                xf.scale(glyph_scale, glyph_scale)
                xf.translate(-ox, -oy)
                morphed_glyphs = xf.map(self._title_path)
                morphed_glyphs.setFillRule(Qt.FillRule.WindingFill)

                painter.save()
                painter.setOpacity(glyph_alpha)
                painter.fillPath(morphed_glyphs, grad)
                rim_c = QColor(edge_glow)
                rim_c.setAlpha(int(glyph_alpha * 170))
                painter.setPen(QPen(rim_c, 1.4))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(morphed_glyphs)
                painter.restore()

        painter.restore()

        painter.setPen(QPen(border_c, 1.6 * wave_opacity))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(window_path)


class LaunchMorphOverlay(QWidget):
    """3-stage launch morph: circle -> hold -> horizontal pill -> hold -> vertical window.

    Every motion stage uses ease-in-out timing with a deliberate micro-hold between poses.
    """
    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot):
        super().__init__(root)
        self._root = root
        self._progress = 0.0
        self._ui_snapshot = None
        self._saved_children: list[QWidget] = []
        self._anim = QPropertyAnimation(self, b"morphProgress", self)
        self._anim.finished.connect(self._on_finished)
        self.hide()

    @pyqtProperty(float)
    def morphProgress(self) -> float:
        return self._progress

    @morphProgress.setter
    def morphProgress(self, val: float):
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play(self, targets: list[QWidget]):
        if prefers_reduced_motion():
            self.finished.emit()
            return

        self.setGeometry(self._root.rect())
        self._root.layout().activate()
        # Keep dots hidden during snapshot & launch morph so they fade in softly after handoff
        self._root._dots_fade_anim.stop()
        self._root._dots.clear()
        self._root._dots_fade = 0.0

        # Render into an explicit ARGB32_Premultiplied image so the real 80% window
        # alpha and transparent rounded corners are preserved identically (grab() forces alpha=255!).
        dpr = float(self.devicePixelRatioF() or 1.0)
        img_w = max(1, int(round(self._root.width() * dpr)))
        img_h = max(1, int(round(self._root.height() * dpr)))
        snap = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
        snap.setDevicePixelRatio(dpr)
        snap.fill(Qt.GlobalColor.transparent)
        sp = QPainter(snap)
        self._root.window().render(sp)
        sp.end()
        self._ui_snapshot = snap

        self._saved_children = [w for w in targets if w.isVisible()]
        for w in self._saved_children:
            w.hide()
        self._root._suppress_paint = True
        self._root.update()

        self._progress = 0.0
        self.raise_()
        self.show()

        self._anim.stop()
        self._anim.setDuration(1080)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)  # per-stage ease-in-out inside paintEvent
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def cancel_and_restore(self):
        self._anim.stop()
        self._restore_ui(fade_dots=False)
        self.hide()

    def _restore_ui(self, fade_dots: bool = True):
        self._root._suppress_paint = False
        for w in self._saved_children:
            w.show()
        self._saved_children.clear()
        self._ui_snapshot = None
        if fade_dots:
            self._root.start_dots_fade_in(560)
        else:
            self._root._dots_fade = 1.0
        self._root.update()

    def _on_finished(self):
        self._restore_ui()
        self.hide()
        self.finished.emit()

    def _shape_for_progress(self, p: float) -> tuple[QRectF, float, float]:
        """Return (rect, corner_radius, ui_reveal_alpha) for normalized progress p in [0, 1]."""
        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5
        base = 56.0
        full_w = max(base, w - 3.0)
        full_h = max(base, h - 3.0)

        if p < 0.14:
            # Stage 1: Circle ease-in-out pop (flows straight into horizontal stretch)
            t = ease_in_out_cubic(p / 0.14)
            d = 4.0 + (base - 4.0) * t
            return QRectF(cx - d * 0.5, cy - d * 0.5, d, d), d * 0.5, 0.0
        elif p < 0.44:
            # Stage 2: Immediately stretch horizontally into full-width pill (ease-in-out)
            t = ease_in_out_quart((p - 0.14) / 0.30)
            cur_w = base + (full_w - base) * t
            return QRectF(cx - cur_w * 0.5, cy - base * 0.5, cur_w, base), base * 0.5, 0.0
        elif p < 0.56:
            # Hold: Horizontal pill pause
            return QRectF(cx - full_w * 0.5, cy - base * 0.5, full_w, base), base * 0.5, 0.0
        elif p < 0.88:
            # Stage 3: Stretch vertically into full window (ease-in-out) & immediately crossfade to alpha UI
            t = ease_in_out_quart((p - 0.56) / 0.32)
            cur_h = base + (full_h - base) * t
            radius = (base * 0.5) + (15.0 - base * 0.5) * t
            # Use t directly (already ease_in_out_quart) so alpha crossfades immediately with zero double-ease lag
            ui_alpha = t
            return QRectF(cx - full_w * 0.5, cy - cur_h * 0.5, full_w, cur_h), radius, ui_alpha
        else:
            # Settle: Crisp full window hold
            return QRectF(cx - full_w * 0.5, cy - full_h * 0.5, full_w, full_h), 15.0, 1.0

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        shape_rect, radius, ui_alpha = self._shape_for_progress(self._progress)
        shape_path = QPainterPath()
        shape_path.addRoundedRect(shape_rect, radius, radius)

        painter.save()
        painter.setClipPath(shape_path)

        # Draw real translucent UI snapshot (exact 80% alpha) inside the morphing shape
        if self._ui_snapshot is not None and ui_alpha > 0.001:
            painter.setOpacity(ui_alpha)
            painter.drawImage(self.rect(), self._ui_snapshot)
            painter.setOpacity(1.0)

        # Theme emerald -> bright green -> lime fill smoothly dissolving out into the alpha UI
        fill_alpha = int((1.0 - ui_alpha) * 255)
        if fill_alpha > 0:
            grad = QLinearGradient(shape_rect.left(), shape_rect.top(), shape_rect.right(), shape_rect.bottom())
            c1, c2, c3 = QColor("#10b981"), QColor("#22c55e"), QColor("#a3e635")
            for c in (c1, c2, c3):
                c.setAlpha(fill_alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.55, c2)
            grad.setColorAt(1.0, c3)
            painter.fillPath(shape_path, grad)

        painter.restore()

        # Subtle luminous rim around the morphing circle/pill/window
        rim_alpha = int(60 + (1.0 - ui_alpha) * 140)
        painter.setPen(QPen(QColor(190, 242, 100, rim_alpha), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape_path)


class CloseMorphOverlay(QWidget):
    """Liquidy, bouncy close morph: window -> solid circle -> swell pop -> implode to zero."""
    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot):
        super().__init__(root)
        self._root = root
        self._progress = 0.0
        self._ui_snapshot = None
        self._hidden_children: list[QWidget] = []
        self._anim = QPropertyAnimation(self, b"closeProgress", self)
        self._anim.finished.connect(self._on_finished)
        self.hide()

    @pyqtProperty(float)
    def closeProgress(self) -> float:
        return self._progress

    @closeProgress.setter
    def closeProgress(self, val: float):
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play(self):
        if prefers_reduced_motion():
            self.finished.emit()
            return

        self.setGeometry(self._root.rect())
        # Capture the exact visible ARGB32 window (including 80% alpha or active overlay!)
        dpr = float(self.devicePixelRatioF() or 1.0)
        img_w = max(1, int(round(self._root.width() * dpr)))
        img_h = max(1, int(round(self._root.height() * dpr)))
        snap = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
        snap.setDevicePixelRatio(dpr)
        snap.fill(Qt.GlobalColor.transparent)
        sp = QPainter(snap)
        self._root.window().render(sp)
        sp.end()
        self._ui_snapshot = snap

        self._hidden_children = [
            child for child in self._root.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if child is not self and child.isVisible()
        ]
        for child in self._hidden_children:
            child.hide()
        self._root._suppress_paint = True
        self._root.update()

        self._progress = 0.0
        self.raise_()
        self.show()

        self._anim.stop()
        self._anim.setDuration(780)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)  # custom per-beat easing in paintEvent
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self):
        self._ui_snapshot = None
        self.hide()
        self.finished.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        p = self._progress
        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5
        base_d = 58.0
        swell_d = 116.0

        ripple_r = 0.0
        ripple_alpha = 0
        overall_alpha = 1.0

        if p < 0.44:
            # Beat 1: Liquid window collapse into solid theme circle (offset x/y curves for squash!)
            raw_t = p / 0.44
            tx = ease_in_out_quart(raw_t)
            ty = ease_in_out_cubic(raw_t)
            cur_w = (w - 3.0) + (base_d - (w - 3.0)) * tx
            cur_h = (h - 3.0) + (base_d - (h - 3.0)) * ty
            min_dim = min(cur_w, cur_h)
            radius = min(min_dim * 0.5, 15.0 + (base_d * 0.5 - 15.0) * ease_in_out_cubic(raw_t))
            ui_alpha = 1.0 - ease_in_out_cubic(min(1.0, raw_t / 0.85))
            shape_rect = QRectF(cx - cur_w * 0.5, cy - cur_h * 0.5, cur_w, cur_h)
        elif p < 0.68:
            # Beat 2: Bouncy anticipation swell with gentle liquid wobble
            raw_t = (p - 0.44) / 0.24
            # Slight elastic overshoot up past swell_d and settle back nicely
            bounce = ease_in_out_cubic(raw_t) + math.sin(raw_t * math.pi) * 0.14
            d = base_d + (swell_d - base_d) * bounce
            wobble = math.sin(raw_t * math.pi * 2.0) * 0.07 * (1.0 - raw_t * 0.4)
            cur_w = d * (1.0 + wobble)
            cur_h = d * (1.0 - wobble)
            radius = min(cur_w, cur_h) * 0.5
            ui_alpha = 0.0
            shape_rect = QRectF(cx - cur_w * 0.5, cy - cur_h * 0.5, cur_w, cur_h)
        else:
            # Beat 3: Implode smoothly to infinity (0px) + delicate expanding halo ring
            raw_t = (p - 0.68) / 0.32
            implode = ease_in_out_quart(raw_t)
            d = max(0.0, swell_d * (1.0 - implode))
            # Subtle vertical stretch as it pinches inward
            stretch = math.sin(raw_t * math.pi) * 0.06
            cur_w = d * (1.0 - stretch)
            cur_h = d * (1.0 + stretch)
            radius = min(cur_w, cur_h) * 0.5
            ui_alpha = 0.0
            overall_alpha = 1.0 - ease_in_out_cubic(max(0.0, (raw_t - 0.35) / 0.65))
            ripple_r = (swell_d * 0.5) + raw_t * 42.0
            ripple_alpha = int((1.0 - raw_t) * 120)
            shape_rect = QRectF(cx - cur_w * 0.5, cy - cur_h * 0.5, cur_w, cur_h)

        # Optional faint trailing halo ring while imploding
        if ripple_alpha > 1:
            painter.setPen(QPen(QColor(190, 242, 100, ripple_alpha), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), ripple_r, ripple_r)

        if shape_rect.width() <= 0.5 or shape_rect.height() <= 0.5 or overall_alpha <= 0.005:
            return

        shape_path = QPainterPath()
        shape_path.addRoundedRect(shape_rect, radius, radius)

        painter.save()
        painter.setOpacity(overall_alpha)
        painter.setClipPath(shape_path)

        if self._ui_snapshot is not None and ui_alpha > 0.001:
            painter.setOpacity(ui_alpha * overall_alpha)
            painter.drawImage(self.rect(), self._ui_snapshot)
            painter.setOpacity(overall_alpha)

        fill_alpha = int((1.0 - ui_alpha) * 255)
        if fill_alpha > 0:
            grad = QLinearGradient(shape_rect.left(), shape_rect.top(), shape_rect.right(), shape_rect.bottom())
            c1, c2, c3 = QColor("#10b981"), QColor("#22c55e"), QColor("#a3e635")
            for c in (c1, c2, c3):
                c.setAlpha(fill_alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.55, c2)
            grad.setColorAt(1.0, c3)
            painter.fillPath(shape_path, grad)

        painter.restore()

        rim_alpha = int((65 + (1.0 - ui_alpha) * 145) * overall_alpha)
        if rim_alpha > 1:
            painter.setPen(QPen(QColor(217, 249, 157, rim_alpha), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape_path)


class MainWindow(QMainWindow):
    RESIZE_MARGIN = 8
    CORNER_GRIP_MARGIN = 15

    def __init__(self):
        super().__init__()
        self.setWindowTitle("TOPAZ QUICK")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setMinimumSize(430, 620)
        self.resize(470, 680)
        self.queue_items: list[QueueItem] = []
        self.history_items: list[QueueItem] = []
        self.worker: UpscaleWorker | None = None
        self.probe_worker: BatchProbeWorker | None = None
        self.last_outputs: list[Path] = []
        self._closing_done = False
        self._closing_anim_active = False
        self._active_resize_cursor: Qt.CursorShape | None = None

        self._setup_ui()
        self._load_window_position()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

    def _clear_resize_cursor(self):
        if self._active_resize_cursor is not None:
            QApplication.restoreOverrideCursor()
            self._active_resize_cursor = None

    def _set_resize_cursor(self, cursor: Qt.CursorShape | None):
        if cursor is None:
            self._clear_resize_cursor()
        elif self._active_resize_cursor is None:
            QApplication.setOverrideCursor(cursor)
            self._active_resize_cursor = cursor
        elif self._active_resize_cursor != cursor:
            QApplication.changeOverrideCursor(cursor)
            self._active_resize_cursor = cursor

    def _resize_edges_at(self, pos: QPoint) -> Qt.Edge:
        """Return Qt.Edge flags for 8-way frameless resizing at window-local pos."""
        w, h = self.width(), self.height()
        x, y = pos.x(), pos.y()
        if x < -2 or y < -2 or x > w + 2 or y > h + 2:
            return Qt.Edge(0)

        m = self.RESIZE_MARGIN
        edges = Qt.Edge(0)

        # Slightly larger diagonal hit-target matching the visible bottom-right grip
        if x >= w - self.CORNER_GRIP_MARGIN and y >= h - self.CORNER_GRIP_MARGIN:
            return Qt.Edge.RightEdge | Qt.Edge.BottomEdge

        if x <= m:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - m:
            edges |= Qt.Edge.RightEdge

        if y <= m:
            edges |= Qt.Edge.TopEdge
        elif y >= h - m:
            edges |= Qt.Edge.BottomEdge

        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
        if not edges:
            return None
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

    def _can_resize_now(self) -> bool:
        if self.isMaximized() or self.isMinimized() or self._closing_anim_active:
            return False
        if hasattr(self, "launch_overlay") and self.launch_overlay.isVisible():
            return False
        if hasattr(self, "rendering_overlay") and self.rendering_overlay.isVisible():
            return False
        return True

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QEvent.Type.WindowDeactivate and obj is self:
            self._clear_resize_cursor()
            return False
        if etype == QEvent.Type.Leave and obj is self:
            self._clear_resize_cursor()
            return False

        if etype not in (QEvent.Type.MouseMove, QEvent.Type.HoverMove, QEvent.Type.MouseButtonPress):
            return False
        if obj is not self and not (isinstance(obj, QWidget) and self.isAncestorOf(obj)):
            return False

        if not self._can_resize_now():
            self._clear_resize_cursor()
            return False

        if hasattr(event, "globalPosition"):
            global_pt = event.globalPosition().toPoint()
        elif obj is self:
            global_pt = self.mapToGlobal(event.position().toPoint())
        else:
            return False

        local_pt = self.mapFromGlobal(global_pt)
        edges = self._resize_edges_at(local_pt)

        if etype in (QEvent.Type.MouseMove, QEvent.Type.HoverMove):
            if hasattr(event, "buttons") and event.buttons() != Qt.MouseButton.NoButton:
                return False
            self._set_resize_cursor(self._cursor_for_edges(edges))
            return False

        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton and edges:
            self._clear_resize_cursor()
            handle = self.windowHandle()
            if handle is not None and handle.startSystemResize(edges):
                return True
        return False

    def _load_window_position(self):
        """Restore last closed window size and position if reachable on a connected screen."""
        if not STATE_FILE.exists():
            return
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return

        # Pick matching screen for clamping size (fallback to primary screen)
        screens = QApplication.screens()
        target_screen = QApplication.primaryScreen()
        try:
            sx, sy = int(data["x"]), int(data["y"])
            probe_pt = QPoint(sx + 40, sy + 40)
            for scr in screens:
                if scr.availableGeometry().contains(probe_pt):
                    target_screen = scr
                    break
        except (ValueError, KeyError, TypeError):
            sx = sy = None

        # Restore size if present (backwards compatible with older x/y-only state files)
        try:
            raw_w = int(data["w"])
            raw_h = int(data["h"])
            max_w = target_screen.availableGeometry().width() if target_screen else 3840
            max_h = target_screen.availableGeometry().height() if target_screen else 2160
            w = max(self.minimumWidth(), min(raw_w, max_w))
            h = max(self.minimumHeight(), min(raw_h, max_h))
            self.resize(w, h)
        except (ValueError, KeyError, TypeError):
            pass

        if sx is None or sy is None:
            return

        # Keep window reachable if a secondary monitor was disconnected
        test_rect = QRectF(float(sx), float(sy), float(self.width()), float(self.height())).toRect()
        center = test_rect.center()
        on_screen = any(
            scr.availableGeometry().contains(center) or scr.availableGeometry().intersects(test_rect)
            for scr in screens
        )
        if on_screen:
            self.move(sx, sy)

    def _save_window_position(self):
        """Persist current window position and size for next launch."""
        if self.isMinimized():
            return
        try:
            pos = self.frameGeometry().topLeft()
            STATE_FILE.write_text(
                json.dumps({
                    "x": int(pos.x()),
                    "y": int(pos.y()),
                    "w": int(self.width()),
                    "h": int(self.height()),
                }),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _setup_ui(self):
        root = DotsBackgroundRoot()
        root.setObjectName("windowRoot")
        root.setStyleSheet("color: #ecfdf5; font-family: 'Google Sans', 'Segoe UI';")
        self.setCentralWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 10, 16, 18)
        layout.setSpacing(12)

        self.header = DraggableHeader(self)
        layout.addWidget(self.header)

        self.drop_zone = DropZoneCard()
        self.drop_zone.clicked.connect(self._pick_files)
        self.drop_zone.clear_requested.connect(self._clear_queue)
        self.drop_zone.clear_history_requested.connect(self._clear_history)
        self.drop_zone.remove_requested.connect(self._remove_file)
        self.drop_zone.reveal_requested.connect(reveal_in_explorer)
        layout.addWidget(self.drop_zone, stretch=1)

        # Model switch (Rhea | Proteus) above resolution options, full safe-zone width
        self.model_switch = ModelSwitch()
        self.model_switch.model_changed.connect(self._on_model_or_res_changed)
        layout.addWidget(self.model_switch)

        # Resolution radio selector (1080p / 4K, default 4K) with orbiting outer stroke
        res_row = QHBoxLayout()
        res_row.setContentsMargins(0, 0, 0, 0)
        res_row.setSpacing(10)

        self.res_group = QButtonGroup(self)
        self.radio_1080 = AnimatedStrokeRadio("1080p")
        self.radio_4k = AnimatedStrokeRadio("4K")
        self.radio_4k.setChecked(True)
        self.res_group.addButton(self.radio_1080)
        self.res_group.addButton(self.radio_4k)

        for rb in (self.radio_1080, self.radio_4k):
            rb.toggled.connect(self._on_model_or_res_changed)
            res_row.addWidget(rb, stretch=1)

        layout.addLayout(res_row)

        # Live log output
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(400)
        self.log_box.setFixedHeight(105)
        self.log_box.setPlaceholderText("Live log will appear here…")
        self.log_box.setFont(QFont("Consolas", 9))
        self.log_box.setStyleSheet("""
            QPlainTextEdit {
                background-color: rgba(11, 14, 12, 160);
                color: #a7f3d0;
                border: 1px solid #1f2923;
                border-radius: 10px;
                padding: 8px;
            }
        """)
        layout.addWidget(self.log_box)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setVisible(False)
        self._style_progress(state="active")
        self._progress_anim = QPropertyAnimation(self.progress_bar, b"value", self)
        layout.addWidget(self.progress_bar)

        self.status_row = QWidget()
        self.status_row.setStyleSheet("background: transparent;")
        self.status_row.setVisible(False)
        status_layout = QHBoxLayout(self.status_row)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)

        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #9ca3af; font-size: 12px; background: transparent;")
        status_layout.addWidget(self.status_label, stretch=1)

        self.open_folder_btn = QPushButton("Show in Folder")
        self.open_folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_btn.setMinimumHeight(44)
        self.open_folder_btn.setVisible(False)
        self.open_folder_btn.clicked.connect(self._open_output_folder)
        self.open_folder_btn.setStyleSheet("""
            QPushButton {
                background-color: #131a16;
                color: #d9f99d;
                border: 1px solid #2d4a3a;
                border-radius: 10px;
                padding: 0 14px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1b2821;
                border-color: #4ade80;
            }
        """)
        status_layout.addWidget(self.open_folder_btn)
        layout.addWidget(self.status_row)

        self.export_btn = TactileExportButton("Export")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self._on_export_clicked)
        layout.addWidget(self.export_btn)

        self.drop_overlay = FullWindowDropOverlay(root)
        self.rendering_overlay = RenderingOverlay(root, self)
        self.rendering_overlay.cancel_requested.connect(self._on_export_clicked)
        self.rendering_overlay.ok_requested.connect(self._on_render_ok_clicked)
        self.rendering_overlay.minimize_requested.connect(self.showMinimized)
        self.rendering_overlay.close_requested.connect(self.close)
        self.launch_overlay = LaunchMorphOverlay(root)
        self.close_overlay = CloseMorphOverlay(root)
        self.close_overlay.finished.connect(self._finalize_close)
        self._launch_targets = [
            self.header,
            self.drop_zone,
            self.model_switch,
            self.radio_1080,
            self.radio_4k,
            self.log_box,
            self.export_btn,
        ]

    def play_launch_morph(self):
        self.launch_overlay.play(self._launch_targets)

    def _bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        set_window_topmost(self, True)
        self.raise_()
        self.activateWindow()
        QApplication.alert(self, 0)

    def _on_render_ok_clicked(self):
        set_window_topmost(self, False)
        self.rendering_overlay.hide_rendering()

    def _finalize_close(self):
        self._closing_done = True
        self._closing_anim_active = False
        self.close()

    def closeEvent(self, event):
        if self._closing_anim_active and not self._closing_done:
            event.ignore()
            return
        self._save_window_position()
        if not self._closing_done and not prefers_reduced_motion():
            if hasattr(self, "launch_overlay") and self.launch_overlay.isVisible():
                self.launch_overlay.cancel_and_restore()
            set_window_topmost(self, False)
            if self.probe_worker and self.probe_worker.isRunning():
                self.probe_worker.cancel()
                self.probe_worker.wait(800)
            if self.worker and self.worker.isRunning():
                self.worker.cancel()
                self.worker.wait(1500)
            self._closing_anim_active = True
            event.ignore()
            self.close_overlay.play()
            return

        if hasattr(self, "launch_overlay") and self.launch_overlay.isVisible():
            self.launch_overlay.cancel_and_restore()
        set_window_topmost(self, False)
        if self.probe_worker and self.probe_worker.isRunning():
            self.probe_worker.cancel()
            self.probe_worker.wait(800)
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(1500)
        self._clear_resize_cursor()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.removeEventFilter(self)
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cw = self.centralWidget()
        if cw is None:
            return
        rect = cw.rect()
        if hasattr(self, "drop_overlay") and self.drop_overlay.isVisible():
            self.drop_overlay.setGeometry(rect)
        if hasattr(self, "rendering_overlay") and self.rendering_overlay.isVisible():
            self.rendering_overlay.setGeometry(rect)
        if hasattr(self, "launch_overlay") and self.launch_overlay.isVisible():
            self.launch_overlay.setGeometry(rect)
        if hasattr(self, "close_overlay") and self.close_overlay.isVisible():
            self.close_overlay.setGeometry(rect)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self.worker and self.worker.isRunning():
            event.ignore()
            return
        if event.mimeData().hasUrls():
            urls = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
            has_video = has_supported_video_input(urls)
            self.drop_overlay.show_drag(
                valid=has_video,
                target_res=self._target_res(),
                model_name=self.model_switch.current_model(),
                has_existing=bool(self.queue_items),
            )
            if has_video:
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_overlay.hide_drag()

    def dropEvent(self, event: QDropEvent):
        self.drop_overlay.hide_drag()
        if self.worker and self.worker.isRunning():
            event.ignore()
            return
        paths = [
            Path(u.toLocalFile())
            for u in event.mimeData().urls()
            if u.isLocalFile()
        ]
        if paths:
            added = self._add_files(paths)
            if added:
                event.acceptProposedAction()

    def _style_progress(self, state: str):
        if state == "done":
            chunk = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:1 #bef264)"
        else:
            chunk = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:0.6 #4ade80, stop:1 #a3e635)"
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                background-color: #141916;
                border-radius: 3px;
                border: none;
            }}
            QProgressBar::chunk {{
                background: {chunk};
                border-radius: 3px;
            }}
        """)

    def _target_res(self) -> str:
        return "1080p" if self.radio_1080.isChecked() else "4K"

    def _on_model_or_res_changed(self, *_args):
        if not self.queue_items:
            return
        self.drop_zone.refresh_all_items(
            self.queue_items,
            self._target_res(),
            self.model_switch.current_model(),
        )

    def _append_log(self, text: str):
        self.log_box.appendPlainText(text)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())
        if hasattr(self, "rendering_overlay") and self.rendering_overlay.isVisible():
            self.rendering_overlay.append_log(text)

    def _update_export_button_state(self):
        count = len(self.queue_items)
        self.export_btn.setEnabled(count > 0)
        self.export_btn.setText("Export" if count <= 1 else f"Export ({count})")
        self.export_btn.set_mode("idle")

    def _pick_files(self):
        if self.worker and self.worker.isRunning():
            return
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Videos",
            "",
            f"Video Files ({exts});;All Files (*.*)",
        )
        if paths:
            self._add_files([Path(p) for p in paths])

    def _start_probe_for(self, new_paths: list[Path]):
        if not new_paths:
            return
        pending_paths = list(new_paths)
        if self.probe_worker and self.probe_worker.isRunning():
            # Append unprobed items so nothing is missed when dropping rapidly
            unprobed = [it.path for it in self.queue_items if it.width == 0 and it.path not in pending_paths]
            pending_paths = unprobed + pending_paths
            self.probe_worker.cancel()
            self.probe_worker.wait(500)
        self.probe_worker = BatchProbeWorker(pending_paths)
        self.probe_worker.probed.connect(self._on_probed)
        self.probe_worker.start()

    def _add_files(self, raw_paths: list[Path]) -> int:
        if self.worker and self.worker.isRunning():
            return 0
        videos, skipped_non_video = expand_video_inputs(raw_paths)
        existing_resolved = {it.path.resolve() for it in self.queue_items}

        added_items: list[QueueItem] = []
        dup_count = 0
        for v in videos:
            res_path = v.resolve()
            if res_path in existing_resolved:
                dup_count += 1
                continue
            existing_resolved.add(res_path)
            item = QueueItem(path=v)
            self.queue_items.append(item)
            added_items.append(item)

        if dup_count:
            self._append_log(f"Skipped {dup_count} duplicate file(s)")
        if skipped_non_video and not added_items:
            self._append_log("No supported video files found in selection")

        if not added_items:
            return 0

        self.last_outputs = []
        self.progress_bar.setVisible(False)
        self.status_row.setVisible(False)
        self.open_folder_btn.setVisible(False)

        self.drop_zone.sync_queue(
            self.queue_items,
            self._target_res(),
            self.model_switch.current_model(),
            locked=False,
            animate_settle=True,
        )
        self._update_export_button_state()
        self._start_probe_for([it.path for it in added_items])
        return len(added_items)

    def _remove_file(self, path: Path):
        if self.worker and self.worker.isRunning():
            return
        self.queue_items = [it for it in self.queue_items if it.path != path]
        self.drop_zone.sync_queue(
            self.queue_items,
            self._target_res(),
            self.model_switch.current_model(),
            locked=False,
            animate_settle=False,
        )
        self._update_export_button_state()
        if not self.queue_items:
            self.progress_bar.setVisible(False)
            self.status_row.setVisible(False)
            self.open_folder_btn.setVisible(False)

    def _clear_queue(self):
        if self.worker and self.worker.isRunning():
            return
        if self.probe_worker and self.probe_worker.isRunning():
            self.probe_worker.cancel()
            self.probe_worker.wait(500)
        self.queue_items.clear()
        self.last_outputs = []
        self.progress_bar.setVisible(False)
        self.status_row.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.drop_zone.sync_queue(
            self.queue_items,
            self._target_res(),
            self.model_switch.current_model(),
            locked=False,
            animate_settle=True,
        )
        self._update_export_button_state()

    def _clear_history(self):
        self.history_items.clear()
        self.drop_zone.sync_history(
            self.history_items,
            self._target_res(),
            self.model_switch.current_model(),
        )

    def _on_probed(self, path: Path, info: dict):
        for item in self.queue_items:
            if item.path == path:
                item.width = info.get("width", 0)
                item.height = info.get("height", 0)
                item.duration = info.get("duration", 0.0)
                self.drop_zone.update_item(
                    item,
                    self._target_res(),
                    self.model_switch.current_model(),
                    locked=bool(self.worker and self.worker.isRunning()),
                )
                break

    def _animate_progress(self, target: int):
        if self.progress_bar.maximum() == 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
        dur = anim_duration(160)
        if dur == 0:
            self.progress_bar.setValue(target)
            return
        self._progress_anim.stop()
        self._progress_anim.setDuration(dur)
        self._progress_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._progress_anim.setStartValue(self.progress_bar.value())
        self._progress_anim.setEndValue(target)
        self._progress_anim.start()

    def _on_export_clicked(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.export_btn.setEnabled(False)
            self.status_label.setText("Cancelling…")
            self.rendering_overlay.set_cancelling()
            return

        if not self.queue_items:
            return

        res = self._target_res()
        model = self.model_switch.current_model()
        for item in self.queue_items:
            item.status = "pending"
            item.output_path = None
            item.error_msg = ""

        self.drop_zone.set_locked(self.queue_items, res, model, locked=True)
        self.model_switch.setEnabled(False)
        self.radio_1080.setEnabled(False)
        self.radio_4k.setEnabled(False)
        self.log_box.clear()
        self._style_progress(state="active")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_row.setVisible(True)
        self.open_folder_btn.setVisible(False)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet("color: #9ca3af; font-size: 12px; background: transparent;")
        self.status_label.setText(f"Starting {model} {res}…")

        self.export_btn.setText("Cancel")
        self.export_btn.set_mode("running")

        self.rendering_overlay.show_rendering(model, res, len(self.queue_items))

        self.worker = UpscaleWorker([it.path for it in self.queue_items], target_res=res, model_name=model)
        self.worker.file_started.connect(self._on_file_started)
        self.worker.progress.connect(self._on_progress)
        self.worker.file_finished.connect(self._on_file_finished)
        self.worker.log_line.connect(self._append_log)
        self.worker.finished_all.connect(self._on_finished)
        self.worker.start()

    def _on_file_started(self, idx: int, total: int, name: str):
        prefix = f"[{idx}/{total}] " if total > 1 else ""
        model = self.model_switch.current_model()
        res = self._target_res()
        self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"{prefix}Loading {model} model for {name}…")
        self.rendering_overlay.set_file_loading(idx, total, name, model, res)
        if 1 <= idx <= len(self.queue_items):
            item = self.queue_items[idx - 1]
            item.status = "running"
            self.drop_zone.update_item(item, res, model, locked=True, active_pct=0, scroll_into_view=True)

    def _on_progress(self, overall_pct: int, file_idx: int, file_pct: int, msg: str):
        self._animate_progress(overall_pct)
        self.status_label.setText(msg)
        self.rendering_overlay.set_progress(overall_pct, msg)
        if 1 <= file_idx <= len(self.queue_items):
            item = self.queue_items[file_idx - 1]
            if item.status == "running":
                self.drop_zone.update_item(
                    item,
                    self._target_res(),
                    self.model_switch.current_model(),
                    locked=True,
                    active_pct=file_pct,
                )

    def _on_file_finished(self, idx: int, success: bool, msg: str, output_path: object):
        if 1 <= idx <= len(self.queue_items):
            item = self.queue_items[idx - 1]
            if success:
                item.status = "done"
                item.output_path = output_path if isinstance(output_path, Path) else None
                item.error_msg = ""
                item.rendered_model = self.model_switch.current_model()
                item.rendered_res = self._target_res()
            elif msg == "Cancelled.":
                item.status = "cancelled"
            else:
                item.status = "failed"
                item.error_msg = msg
            self.drop_zone.update_item(
                item,
                self._target_res(),
                self.model_switch.current_model(),
                locked=True,
            )

    def _on_finished(self, success: bool, msg: str, outputs: list):
        res = self._target_res()
        model = self.model_switch.current_model()

        # Move completed items out of active queue into History (newest first)
        done_items = [it for it in self.queue_items if it.status == "done"]
        remaining_items = [it for it in self.queue_items if it.status != "done"]
        if done_items:
            for it in reversed(done_items):
                self.history_items.insert(0, it)
            self.queue_items = remaining_items

        self.drop_zone.sync_history(self.history_items, res, model)
        self.drop_zone.sync_queue(self.queue_items, res, model, locked=False, animate_settle=False)
        self.model_switch.setEnabled(True)
        self.radio_1080.setEnabled(True)
        self.radio_4k.setEnabled(True)
        self._update_export_button_state()

        self.last_outputs = outputs
        if success:
            self._style_progress(state="done")
            self._animate_progress(100)
            self.status_label.setStyleSheet("color: #bef264; font-size: 12px; font-weight: 500; background: transparent;")
            summary = f"Saved: {outputs[0].name}" if len(outputs) == 1 else msg
            self.status_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.status_label.setText(summary)
            self.open_folder_btn.setVisible(bool(outputs))
            self.rendering_overlay.show_finished("success", "Done!", summary)
            self._bring_to_front()
        elif msg == "Cancelled.":
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setVisible(False)
            self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.status_label.setStyleSheet("color: #f87171; font-size: 12px; background: transparent;")
            self.status_label.setText(msg)
            self.open_folder_btn.setVisible(bool(outputs))
            set_window_topmost(self, False)
            self.rendering_overlay.hide_rendering()
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setVisible(False)
            self.status_label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter if outputs else Qt.AlignmentFlag.AlignCenter
            )
            self.status_label.setStyleSheet(
                "color: #fbbf24; font-size: 12px; background: transparent;"
                if outputs
                else "color: #f87171; font-size: 12px; background: transparent;"
            )
            self.status_label.setText(msg)
            self.open_folder_btn.setVisible(bool(outputs))
            if outputs:
                self.rendering_overlay.show_finished("partial", "Finished", msg)
            else:
                short_err = msg.splitlines()[-1].strip() if msg else "Export failed."
                self.rendering_overlay.show_finished("error", "Failed", short_err)
            self._bring_to_front()

    def _open_output_folder(self):
        if not self.last_outputs:
            return
        reveal_in_explorer(self.last_outputs[0])


def load_app_icon() -> QIcon:
    """Load the TQ vector icon from ICO (preferred for Windows taskbar) or SVG fallback."""
    if APP_ICON_ICO.exists():
        icon = QIcon(str(APP_ICON_ICO))
        if not icon.isNull():
            return icon
    if APP_ICON_SVG.exists():
        return QIcon(str(APP_ICON_SVG))
    return QIcon()


def main():
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Galih.TopazQuick.1")
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    load_app_font(app)
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    win = MainWindow()
    if not icon.isNull():
        win.setWindowIcon(icon)
    win.show()
    win.play_launch_morph()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
