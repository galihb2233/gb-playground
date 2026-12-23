"""Adapters that embed Omni Video Preparer, PromptDrop, and Topaz Quick cleanly inside GB Playground."""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Callable

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication, QMainWindow, QSizeGrip, QWidget

BASE_DIR = Path(__file__).resolve().parent
APPS_DIR = BASE_DIR / "apps"
OMNI_DIR = APPS_DIR / "omni-video-preparer"
PROMPT_DIR = APPS_DIR / "prompt-drop"
TOPAZ_DIR = APPS_DIR / "rhea-4k-upscaler"


def detect_topaz(mod: ModuleType) -> bool:
    """Return True if Topaz Video AI ffmpeg.exe and models directory exist on this PC."""
    if os.environ.get("GB_FORCE_NO_TOPAZ") == "1":
        return False
    ff = Path(getattr(mod, "FFMPEG_EXE", ""))
    models = Path(getattr(mod, "TOPAZ_MODELS_DIR", ""))
    return ff.is_file() and models.is_dir()


def _ensure_sys_path(path: Path) -> None:
    s = str(path)
    if s not in sys.path:
        sys.path.insert(0, s)


def _load_module_from_file(mod_name: str, file_path: Path) -> ModuleType:
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {mod_name} from {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _silence_root_widget(root: QWidget | None) -> None:
    """Stop a nested DotsBackgroundRoot from painting duplicate borders/dots/timers."""
    if root is None:
        return
    # Stop any QTimers owned directly by the nested root (dots/orbit animation ticks)
    for timer in root.findChildren(QTimer):
        if timer.parent() is root:
            timer.stop()
    # Replace paintEvent with a clean no-op so outer GB Playground shell draws the frame & dots
    root.paintEvent = lambda _event: None  # type: ignore[method-assign]
    root.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    lay = root.layout()
    if lay is not None:
        lay.setContentsMargins(0, 2, 0, 0)


def _apply_ease_out_curves(win: QWidget) -> None:
    """Convert embedded animations to snappy Ease-Out (instant takeoff, smooth settle)."""
    from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QVariantAnimation

    curve_map = {
        QEasingCurve.Type.InCubic: QEasingCurve.Type.OutCubic,
        QEasingCurve.Type.InOutCubic: QEasingCurve.Type.OutCubic,
        QEasingCurve.Type.InQuart: QEasingCurve.Type.OutQuart,
        QEasingCurve.Type.InOutQuart: QEasingCurve.Type.OutQuart,
        QEasingCurve.Type.InQuint: QEasingCurve.Type.OutQuint,
        QEasingCurve.Type.InOutQuint: QEasingCurve.Type.OutQuint,
        QEasingCurve.Type.InQuad: QEasingCurve.Type.OutQuad,
        QEasingCurve.Type.InOutQuad: QEasingCurve.Type.OutQuad,
        QEasingCurve.Type.InBack: QEasingCurve.Type.OutQuart,
        QEasingCurve.Type.InOutBack: QEasingCurve.Type.OutQuart,
        QEasingCurve.Type.OutBack: QEasingCurve.Type.OutQuart,
        QEasingCurve.Type.InSine: QEasingCurve.Type.OutSine,
        QEasingCurve.Type.InOutSine: QEasingCurve.Type.OutSine,
        QEasingCurve.Type.InExpo: QEasingCurve.Type.OutExpo,
        QEasingCurve.Type.InOutExpo: QEasingCurve.Type.OutExpo,
    }
    for anim in win.findChildren((QPropertyAnimation, QVariantAnimation)):
        try:
            cur = anim.easingCurve().type()
            if cur in curve_map:
                anim.setEasingCurve(QEasingCurve(curve_map[cur]))
            dur = anim.duration()
            if dur > 120:
                anim.setDuration(max(110, int(dur * 0.72)))
        except Exception:
            pass


def _strip_window_chrome(win: QMainWindow, host_window: QMainWindow | None = None) -> None:
    """Convert an embedded QMainWindow into a seamless borderless child widget."""
    win.setWindowFlags(Qt.WindowType.Widget)
    win.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    win.setMinimumSize(0, 0)
    win._launch_played = True  # type: ignore[attr-defined]
    win._closing_anim_active = False  # type: ignore[attr-defined]

    # Hide nested header (title, minimize, close)
    header = getattr(win, "header", None)
    if header is not None:
        header.hide()

    # Silence nested launch/close morph overlays so only GB Playground's morphs run
    for attr in ("launch_overlay", "close_overlay"):
        ov = getattr(win, attr, None)
        if ov is not None:
            try:
                ov.hide()
                ov.setEnabled(False)
            except Exception:
                pass

    # Remove any frameless resize eventFilter the child installed on QApplication
    app_inst = QApplication.instance()
    if app_inst is not None:
        try:
            app_inst.removeEventFilter(win)
        except Exception:
            pass
        rf = getattr(win, "_resize_filter", None)
        if rf is not None:
            try:
                app_inst.removeEventFilter(rf)
            except Exception:
                pass
            try:
                win.removeEventFilter(rf)
            except Exception:
                pass

    # Silence nested DotsBackgroundRoot
    root = win.centralWidget()
    _silence_root_widget(root)

    # Also route nested minimize/close actions on overlays to the host window
    if host_window is not None:
        ro = getattr(win, "rendering_overlay", None)
        if ro is not None:
            for sig_name, slot in (
                ("minimize_requested", host_window.showMinimized),
                ("close_requested", host_window.close),
            ):
                sig = getattr(ro, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except Exception:
                        pass
                    sig.connect(slot)

    # Avoid double QSizeGrip inside embedded tabs
    for grip in win.findChildren(QSizeGrip):
        grip.hide()

    # Enforce snappy Ease-Out (instant launch, smooth settle) across embedded controls
    _apply_ease_out_curves(win)


class EmbeddedTool:
    """Wrapper holding an embedded app window plus clean status & shutdown hooks."""

    def __init__(
        self,
        key: str,
        label: str,
        subtitle: str,
        window: QMainWindow,
        progress_fn: Callable[[], tuple[bool, int]] | None = None,
        shutdown_fn: Callable[[], None] | None = None,
    ) -> None:
        self.key = key
        self.label = label
        self.subtitle = subtitle
        self.window = window
        self._progress_fn = progress_fn
        self._shutdown_fn = shutdown_fn

    def get_progress(self) -> tuple[bool, int]:
        if self._progress_fn is None:
            return (False, 0)
        try:
            return self._progress_fn()
        except Exception:
            return (False, 0)

    def shutdown(self) -> None:
        if self._shutdown_fn is None:
            return
        try:
            self._shutdown_fn()
        except Exception:
            pass


def _redirect_topmost(mod: ModuleType, host_window: QMainWindow) -> None:
    """Redirect set_window_topmost to the outer shell so child widgets NEVER call winId().

    Calling winId() on a child widget inside a frameless WA_TranslucentBackground window
    creates a native Win32 child HWND, which corrupts Qt's software backing store on Windows.
    """
    import theme

    if hasattr(mod, "set_window_topmost"):
        mod.set_window_topmost = lambda _w, topmost: theme.set_window_topmost(host_window, bool(topmost))  # type: ignore[attr-defined]


def load_omni_tool(host_window: QMainWindow) -> EmbeddedTool:
    """Load and embed Omni Video Preparer & Reverser."""
    _ensure_sys_path(OMNI_DIR)
    mod = _load_module_from_file("_gb_omni_desktop", OMNI_DIR / "desktop_app.py")
    _redirect_topmost(mod, host_window)
    omni_widgets = sys.modules.get("ui.widgets")
    if omni_widgets is not None:
        _redirect_topmost(omni_widgets, host_window)
    for m_obj in (mod, omni_widgets, sys.modules.get("ui.overlays")):
        if m_obj is None:
            continue
        for fn_name, new_fn in (
            ("ease_in_out_cubic", lambda t: 1.0 - (1.0 - t) ** 3),
            ("ease_in_out_quart", lambda t: 1.0 - (1.0 - t) ** 4),
        ):
            if hasattr(m_obj, fn_name):
                setattr(m_obj, fn_name, new_fn)
    win = mod.MainWindow()
    _strip_window_chrome(win, host_window)

    # Match GB Playground's signature Blue tab identity for Omni Prep on every PC
    tm = getattr(win, "theme_mgr", None)
    if tm is not None and hasattr(tm, "set_theme"):
        try:
            tm.set_theme("blue")
        except Exception:
            pass

    # Override closeEvent so closing happens cleanly without nested morphs
    def _progress() -> tuple[bool, int]:
        w = getattr(win, "worker", None)
        if w is not None and w.isRunning():
            pb = getattr(win, "progress_bar", None)
            pct = int(pb.value()) if pb is not None else 0
            return (True, max(0, min(100, pct)))
        return (False, 0)

    def _shutdown() -> None:
        for attr in ("worker", "probe_worker"):
            w = getattr(win, attr, None)
            if w is not None and w.isRunning():
                if hasattr(w, "cancel"):
                    try:
                        w.cancel()
                    except Exception:
                        pass
                w.wait(1200)

    return EmbeddedTool(
        key="omni",
        label="Omni Prep",
        subtitle="Omni Flash 1.2 · AE 1:1 24fps + Speed + Bounce · MP4 20 Mbps",
        window=win,
        progress_fn=_progress,
        shutdown_fn=_shutdown,
    )


def load_prompt_tool(host_window: QMainWindow) -> EmbeddedTool:
    """Load and embed PromptDrop with warm Amber-Gold palette matching GB Playground tab."""
    _ensure_sys_path(PROMPT_DIR)
    gui_mod = importlib.import_module("promptdrop.gui")
    _redirect_topmost(gui_mod, host_window)
    for fn_name, new_fn in (
        ("ease_in_out_cubic", lambda t: 1.0 - (1.0 - t) ** 3),
        ("ease_in_out_quart", lambda t: 1.0 - (1.0 - t) ** 4),
    ):
        if hasattr(gui_mod, fn_name):
            setattr(gui_mod, fn_name, new_fn)

    # Apply warm amber-gold theme in-memory (original prompt-drop files stay untouched)
    gui_mod.BG_CARD = "rgba(24, 19, 12, 178)"
    gui_mod.BG_CARD_LATEST = "rgba(42, 30, 12, 198)"
    gui_mod.BG_INPUT = "rgba(20, 16, 10, 178)"
    gui_mod.BG_BTN_DARK = "rgba(42, 33, 20, 188)"
    gui_mod.BG_BTN_DARK_HOVER = "rgba(58, 45, 25, 222)"
    gui_mod.BORDER_SUBTLE = "rgba(104, 82, 46, 145)"
    gui_mod.BORDER_EMERALD = "#F59E0B"
    gui_mod.ACCENT = "#F59E0B"
    gui_mod.ACCENT_HOVER = "#D97706"
    gui_mod.ACCENT_COPIED = "#EAB308"

    # Also theme VectorCopyButton's icon strokes to amber-gold
    from PyQt6.QtCore import QPoint as _QP, QRectF as _QRF
    from PyQt6.QtGui import QColor as _QC, QPainter as _QPt, QPainterPath as _QPP, QPen as _QPen

    def _amber_copy_paint(self, _event) -> None:
        painter = _QPt(self)
        painter.setRenderHint(_QPt.RenderHint.Antialiasing)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        painter.translate(cx, cy)
        scale = 0.90 if self._pressed else (1.06 if self._hovered else 1.0)
        painter.scale(scale, scale)
        if self._is_copied:
            color = _QC("#FBBF24")
            pen = _QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            check = _QPP()
            check.moveTo(-12, 1)
            check.lineTo(-4, 10)
            check.lineTo(13, -10)
            painter.drawPath(check)
            return
        if self._is_latest:
            color = _QC("#FCD34D") if self._hovered else _QC("#F59E0B")
            fill_front = _QC(245, 158, 11, 38 if self._hovered else 20)
        else:
            color = _QC("#FCD34D") if self._hovered else _QC("#9CA3AF")
            fill_front = _QC(255, 255, 255, 16 if self._hovered else 0)
        pen = _QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        back_path = _QPP()
        back_path.moveTo(-14.5, 6.0)
        back_path.lineTo(-14.5, -13.0)
        back_path.quadTo(-14.5, -18.0, -9.5, -18.0)
        back_path.lineTo(6.5, -18.0)
        painter.drawPath(back_path)
        painter.setBrush(fill_front)
        painter.drawRoundedRect(_QRF(-6.5, -10.0, 22.0, 28.0), 5.0, 5.0)
        painter.setPen(_QPen(_QC(color.red(), color.green(), color.blue(), 195), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(_QP(-1, -1), _QP(10, -1))
        painter.drawLine(_QP(-1, 5), _QP(8, 5))
        painter.drawLine(_QP(-1, 11), _QP(5, 11))

    gui_mod.VectorCopyButton.paintEvent = _amber_copy_paint

    win = gui_mod.MainWindow()
    _strip_window_chrome(win, host_window)

    # Ensure primary Import button text reads crisply on amber
    import_btn = getattr(win, "import_btn", None)
    if import_btn is not None:
        import_btn.setStyleSheet(
            "QPushButton { background-color: #F59E0B; color: #241502; border: none; "
            "border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FBBF24; color: #1C1001; }"
        )

    # Rewire PromptDrop's Pin button to pin the outer GB Playground window (amber active state)
    pin_btn = getattr(win, "pin_btn", None)
    if pin_btn is not None:
        import theme

        try:
            pin_btn.toggled.disconnect()
        except Exception:
            pass

        def _update_amber_pin_style() -> None:
            if getattr(win, "_is_pinned", False):
                pin_btn.setStyleSheet(
                    "QPushButton { background-color: rgba(245, 158, 11, 0.22); color: #FBBF24; "
                    "border: 1px solid #F59E0B; border-radius: 8px; padding: 6px 11px; "
                    "font-size: 12px; font-weight: 700; }"
                )
            else:
                pin_btn.setStyleSheet(
                    "QPushButton { background-color: rgba(42, 33, 20, 188); color: #E6EDF3; "
                    "border: 1px solid rgba(104, 82, 46, 145); border-radius: 8px; padding: 6px 11px; "
                    "font-size: 12px; font-weight: 600; }"
                    "QPushButton:hover { background-color: rgba(58, 45, 25, 222); }"
                )

        def _on_host_pin(checked: bool) -> None:
            win._is_pinned = checked  # type: ignore[attr-defined]
            _update_amber_pin_style()
            theme.set_window_topmost(host_window, checked)

        win._update_pin_style = _update_amber_pin_style  # type: ignore[attr-defined]
        _update_amber_pin_style()
        pin_btn.toggled.connect(_on_host_pin)
        pin_btn.setToolTip("Keep GB Playground on top of other windows")

    # PromptDrop doesn't have a long render worker; clean up timers on close
    def _shutdown() -> None:
        for attr in ("_poll_timer", "_heartbeat_timer", "_watcher_timer"):
            t = getattr(win, attr, None)
            if t is not None and isinstance(t, QTimer):
                t.stop()

    return EmbeddedTool(
        key="prompt",
        label="PromptDrop",
        subtitle="Drop .txt or paste prompts · Live inbox watcher · Instant copy",
        window=win,
        progress_fn=None,
        shutdown_fn=_shutdown,
    )


def _enhance_upscaler_overlay(ro: QWidget) -> None:
    """Replace Upscaler's boxed log with a YouTube-Music-style fading log & big squircle OK button."""
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap
    from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy

    class _LyricFadeLog(QWidget):
        """Boxless, scrollbar-free live log that fades upward like YouTube Music lyrics."""

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self._lines: list[str] = []
            self._base_color = QColor("#1f2622")  # dark grey (not pure black)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setFixedHeight(170)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        def set_tone(self, tone: str) -> None:
            if tone == "error":
                self._base_color = QColor("#381a1a")
            elif tone == "partial":
                self._base_color = QColor("#382814")
            else:
                self._base_color = QColor("#1f2622")
            self.update()

        def clear(self) -> None:
            self._lines.clear()
            self.update()

        def append_line(self, text: str) -> None:
            for raw in text.splitlines():
                cleaned = raw.strip()
                if cleaned:
                    self._lines.append(cleaned)
            if len(self._lines) > 24:
                self._lines = self._lines[-24:]
            self.update()

        def paintEvent(self, _event) -> None:
            if not self._lines or self.width() < 20 or self.height() < 20:
                return
            w, h = self.width(), self.height()
            dpr = self.devicePixelRatioF() or 1.0

            # Render lines onto offscreen ARGB image, then mask top with alpha gradient
            pm = QPixmap(int(w * dpr), int(h * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)

            tp = QPainter(pm)
            tp.setRenderHint(QPainter.RenderHint.Antialiasing)
            tp.setRenderHint(QPainter.RenderHint.TextAntialiasing)

            line_h = 22
            max_lines = max(1, (h // line_h) + 1)
            visible = self._lines[-max_lines:]
            bottom_y = h - 6
            n = len(visible)

            for i, line in enumerate(reversed(visible)):
                y = bottom_y - i * line_h
                if y + line_h < 0:
                    break
                # Newest line (i=0): crisp, bold, most opaque dark grey
                if i == 0:
                    f = QFont("Google Sans", 10, QFont.Weight.DemiBold)
                    alpha = 235
                else:
                    f = QFont("Google Sans", 9, QFont.Weight.Normal)
                    # Smooth progressive falloff upward
                    ratio = max(0.0, 1.0 - (i / max(1.0, max_lines * 0.92)))
                    alpha = int(190 * (ratio ** 1.45))
                if alpha <= 4:
                    continue

                tp.setFont(f)
                fm = tp.fontMetrics()
                elided = fm.elidedText(line, Qt.TextElideMode.ElideMiddle, max(40, w - 36))
                col = QColor(self._base_color)
                col.setAlpha(alpha)
                tp.setPen(col)
                tp.drawText(QRectF(18, y - line_h, w - 36, line_h), Qt.AlignmentFlag.AlignCenter, elided)

            # Soft vertical fade mask to transparent at the top (true fade-out like YM lyrics)
            tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            mask = QLinearGradient(0, 0, 0, h)
            mask.setColorAt(0.00, QColor(0, 0, 0, 0))
            mask.setColorAt(0.38, QColor(0, 0, 0, 125))
            mask.setColorAt(0.75, QColor(0, 0, 0, 235))
            mask.setColorAt(1.00, QColor(0, 0, 0, 255))
            tp.fillRect(0, 0, w, h, mask)
            tp.end()

            p = QPainter(self)
            p.drawPixmap(0, 0, pm)

    content = getattr(ro, "_content", None)
    if content is None or content.layout() is None:
        return
    lay = content.layout()

    # Hide the old boxed log widget and drop our fading lyric log in its place
    old_log = getattr(ro, "log_box", None)
    lyric_log = _LyricFadeLog(content)
    ro._gb_lyric_log = lyric_log  # type: ignore[attr-defined]
    if old_log is not None:
        idx = lay.indexOf(old_log)
        old_log.hide()
        if idx >= 0:
            lay.insertWidget(idx, lyric_log)
        else:
            lay.addWidget(lyric_log)
    else:
        lay.addWidget(lyric_log)

    # Create a centered big squircle-circle OK button right below Done!/progress bar
    ok_row = QWidget(content)
    ok_row.setStyleSheet("background: transparent;")
    ok_lay = QHBoxLayout(ok_row)
    ok_lay.setContentsMargins(0, 32, 0, 0)
    ok_lay.addStretch(1)

    big_ok = QPushButton("OK", ok_row)
    big_ok.setFixedSize(156, 92)
    big_ok.setCursor(Qt.CursorShape.PointingHandCursor)
    big_ok.setFont(QFont("Google Sans", 18, QFont.Weight.Bold))
    big_ok.clicked.connect(ro.ok_requested.emit)  # type: ignore[attr-defined]
    ok_lay.addWidget(big_ok)
    ok_lay.addStretch(1)
    ok_row.hide()

    ro._gb_ok_row = ok_row  # type: ignore[attr-defined]
    ro._gb_big_ok = big_ok  # type: ignore[attr-defined]

    # Hide redundant nested window controls inside the overlay (outer GB Playground header owns them)
    for btn_attr in ("min_btn", "close_btn"):
        btn = getattr(ro, btn_attr, None)
        if btn is not None:
            btn.hide()

    # Insert right after the progress bar row (BEFORE the bottom stretch) so OK sits directly below Done!
    bar_obj = getattr(ro, "bar", None)
    bar_row_idx = -1
    if bar_obj is not None:
        for i in range(lay.count()):
            item = lay.itemAt(i)
            sub = item.layout() if item is not None else None
            if sub is not None and sub.indexOf(bar_obj) >= 0:
                bar_row_idx = i
                break
    if bar_row_idx >= 0:
        lay.insertWidget(bar_row_idx + 1, ok_row)
    else:
        insert_at = lay.indexOf(lyric_log)
        if insert_at > 0:
            lay.insertWidget(insert_at, ok_row)
        else:
            lay.addWidget(ok_row)

    def _style_big_ok(tone: str) -> None:
        if tone == "error":
            bg, bg_h, fg = "#2a0a0a", "#451010", "#fecaca"
        elif tone == "partial":
            bg, bg_h, fg = "#291802", "#452905", "#fde68a"
        else:
            bg, bg_h, fg = "#042614", "#084023", "#bef264"
        big_ok.setStyleSheet(f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: 2px solid rgba(255, 255, 255, 42);
                border-radius: 42px;
                font-weight: 700;
                letter-spacing: 1px;
            }}
            QPushButton:hover {{
                background-color: {bg_h};
                color: #ffffff;
                border-color: rgba(255, 255, 255, 95);
            }}
            QPushButton:pressed {{
                background-color: {bg};
            }}
        """)

    _style_big_ok("success")

    # Patch append_log, show_rendering, and show_finished cleanly
    orig_show_rendering = ro.show_rendering  # type: ignore[attr-defined]
    orig_show_finished = ro.show_finished  # type: ignore[attr-defined]

    def _patched_append_log(text: str) -> None:
        lyric_log.append_line(text)
        if old_log is not None:
            old_log.appendPlainText(text)

    def _patched_show_rendering(model_name: str, target_res: str, total_files: int) -> None:
        lyric_log.clear()
        lyric_log.set_tone("running")
        lyric_log.show()
        ok_row.hide()
        if hasattr(ro, "cancel_btn"):
            ro.cancel_btn.show()  # type: ignore[attr-defined]
        orig_show_rendering(model_name, target_res, total_files)
        if old_log is not None:
            old_log.hide()

    def _patched_show_finished(tone: str, title: str, subtitle: str) -> None:
        orig_show_finished(tone, title, subtitle)
        if old_log is not None:
            old_log.hide()
        lyric_log.hide()
        if hasattr(ro, "cancel_btn"):
            ro.cancel_btn.hide()  # type: ignore[attr-defined]
        _style_big_ok(tone)
        ok_row.show()
        big_ok.setDefault(True)
        big_ok.setFocus()
        ro.update()

    ro.append_log = _patched_append_log  # type: ignore[attr-defined]
    ro.show_rendering = _patched_show_rendering  # type: ignore[attr-defined]
    ro.show_finished = _patched_show_finished  # type: ignore[attr-defined]


def _enhance_upscaler_main_ui(win: QMainWindow, mod: ModuleType) -> None:
    """Hide main log box, add Source/Custom output dir (auto D:\\Upscale\\MMDDYY), MP4/MOV radios, and enlarge Export."""
    import json
    import re
    from datetime import datetime
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QButtonGroup, QFileDialog, QHBoxLayout, QLineEdit, QPushButton, QRadioButton, QWidget

    root = win.centralWidget()
    lay = root.layout() if root is not None else None
    if lay is None:
        return

    # 1. Hide live log box on the main window (keep object alive so appendPlainText never fails)
    log_box = getattr(win, "log_box", None)
    if log_box is not None:
        log_box.hide()

    def _today_default_custom_dir() -> str:
        return f"D:\\Upscale\\{datetime.now().strftime('%m%d%y')}"

    prefs_path = BASE_DIR / "data" / "upscaler_prefs.json"

    def _load_custom_dir() -> str:
        default_dir = _today_default_custom_dir()
        if not prefs_path.is_file():
            return default_dir
        try:
            data = json.loads(prefs_path.read_text(encoding="utf-8"))
            saved = str(data.get("custom_dir", "")).strip()
            if not saved:
                return default_dir
            # Auto-roll previous date folders under D:\Upscale\MMDDYY to today's MMDDYY
            if re.fullmatch(r"[dD]:\\Upscale\\\d{6}\\?", saved):
                return default_dir
            return saved
        except Exception:
            return default_dir

    def _save_custom_dir(val: str) -> None:
        try:
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(json.dumps({"custom_dir": val.strip()}, indent=2), encoding="utf-8")
        except OSError:
            pass

    radio_qss = """
        QRadioButton {
            color: #d1fae5;
            font-family: 'Google Sans', 'Segoe UI';
            font-size: 12px;
            font-weight: 600;
            spacing: 7px;
            background: transparent;
        }
        QRadioButton:hover {
            color: #ffffff;
        }
        QRadioButton:disabled {
            color: #5c6e65;
        }
        QRadioButton::indicator {
            width: 14px;
            height: 14px;
            border-radius: 7px;
            border: 1.8px solid #3c5c4b;
            background: rgba(12, 18, 15, 190);
        }
        QRadioButton::indicator:hover {
            border-color: #34d399;
        }
        QRadioButton::indicator:checked {
            border: 1.8px solid #4ade80;
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                stop:0 #a3e635, stop:0.46 #4ade80, stop:0.52 rgba(12, 18, 15, 220), stop:1 rgba(12, 18, 15, 220));
        }
    """

    # 2. Compact Output Directory row: (•) Source   ( ) Custom [ D:\Upscale\MMDDYY ] [Browse]
    dir_row_widget = QWidget(root)
    dir_row_widget.setStyleSheet("background: transparent;")
    dir_lay = QHBoxLayout(dir_row_widget)
    dir_lay.setContentsMargins(4, 2, 4, 0)
    dir_lay.setSpacing(10)

    dir_group = QButtonGroup(dir_row_widget)
    radio_src = QRadioButton("Source", dir_row_widget)
    radio_custom = QRadioButton("Custom", dir_row_widget)
    radio_src.setChecked(True)  # Always default to Source
    for rb in (radio_src, radio_custom):
        rb.setStyleSheet(radio_qss)
        rb.setCursor(Qt.CursorShape.PointingHandCursor)
        dir_group.addButton(rb)
        dir_lay.addWidget(rb)

    custom_edit = QLineEdit(_load_custom_dir(), dir_row_widget)
    custom_edit.setPlaceholderText(_today_default_custom_dir())
    custom_edit.setFixedHeight(28)
    custom_edit.setStyleSheet("""
        QLineEdit {
            background-color: rgba(11, 16, 13, 185);
            color: #d1fae5;
            border: 1px solid #24382d;
            border-radius: 7px;
            padding: 0 9px;
            font-family: 'Google Sans', 'Segoe UI';
            font-size: 11px;
        }
        QLineEdit:focus {
            border-color: #34d399;
        }
        QLineEdit:disabled {
            color: #5b6d63;
            background-color: rgba(11, 14, 12, 115);
            border-color: #1c2620;
        }
    """)
    dir_lay.addWidget(custom_edit, stretch=1)

    browse_btn = QPushButton("Browse", dir_row_widget)
    browse_btn.setFixedHeight(28)
    browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    browse_btn.setStyleSheet("""
        QPushButton {
            background-color: rgba(20, 31, 25, 195);
            color: #d1fae5;
            border: 1px solid #2a4336;
            border-radius: 7px;
            padding: 0 12px;
            font-family: 'Google Sans', 'Segoe UI';
            font-size: 11px;
            font-weight: 600;
        }
        QPushButton:hover {
            background-color: rgba(28, 46, 36, 225);
            border-color: #4ade80;
            color: #ffffff;
        }
        QPushButton:disabled {
            color: #586960;
            background-color: rgba(14, 19, 16, 120);
            border-color: #1e2822;
        }
    """)
    dir_lay.addWidget(browse_btn)

    def _sync_dir_enabled() -> None:
        is_custom = radio_custom.isChecked()
        custom_edit.setEnabled(is_custom)
        browse_btn.setEnabled(is_custom)

    def _on_browse() -> None:
        start_dir = custom_edit.text().strip() or _today_default_custom_dir()
        probe = Path(start_dir)
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        picked = QFileDialog.getExistingDirectory(win, "Select Upscaler Output Folder", str(probe))
        if picked:
            norm = str(Path(picked))
            custom_edit.setText(norm)
            _save_custom_dir(norm)

    radio_src.toggled.connect(lambda _checked: _sync_dir_enabled())
    radio_custom.toggled.connect(lambda _checked: _sync_dir_enabled())
    custom_edit.editingFinished.connect(lambda: _save_custom_dir(custom_edit.text()))
    browse_btn.clicked.connect(_on_browse)
    _sync_dir_enabled()

    win._gb_dir_group = dir_group  # type: ignore[attr-defined]
    win._gb_radio_src = radio_src  # type: ignore[attr-defined]
    win._gb_radio_custom = radio_custom  # type: ignore[attr-defined]
    win._gb_custom_dir_edit = custom_edit  # type: ignore[attr-defined]
    win._gb_custom_dir_btn = browse_btn  # type: ignore[attr-defined]

    # 3. Compact horizontal format selector: MP4 (default) | MOV (ProRes 422 HQ)
    fmt_row_widget = QWidget(root)
    fmt_row_widget.setStyleSheet("background: transparent;")
    fmt_lay = QHBoxLayout(fmt_row_widget)
    fmt_lay.setContentsMargins(4, 0, 4, 0)
    fmt_lay.setSpacing(22)
    fmt_lay.addStretch(1)

    fmt_group = QButtonGroup(fmt_row_widget)
    radio_mp4 = QRadioButton("MP4 (H.264)", fmt_row_widget)
    radio_mov = QRadioButton("MOV (ProRes 422 HQ)", fmt_row_widget)
    radio_mp4.setChecked(True)
    for rb in (radio_mp4, radio_mov):
        rb.setStyleSheet(radio_qss)
        rb.setCursor(Qt.CursorShape.PointingHandCursor)
        fmt_group.addButton(rb)
        fmt_lay.addWidget(rb)
    fmt_lay.addStretch(1)

    win._gb_fmt_group = fmt_group  # type: ignore[attr-defined]
    win._gb_radio_mp4 = radio_mp4  # type: ignore[attr-defined]
    win._gb_radio_mov = radio_mov  # type: ignore[attr-defined]

    # Insert Output dir row + Format radio row directly above Export button
    export_btn = getattr(win, "export_btn", None)
    if export_btn is not None:
        exp_idx = lay.indexOf(export_btn)
        if exp_idx >= 0:
            lay.insertWidget(exp_idx, dir_row_widget)
            lay.insertWidget(exp_idx + 1, fmt_row_widget)
        else:
            lay.addWidget(dir_row_widget)
            lay.addWidget(fmt_row_widget)

        # 4. Enlarge Export button for a bold, effortless primary CTA
        export_btn.setMinimumHeight(68)
        export_btn.setFixedHeight(68)
        f = QFont(export_btn.font())
        f.setPointSize(14)
        f.setWeight(QFont.Weight.Bold)
        export_btn.setFont(f)
    else:
        lay.addWidget(dir_row_widget)
        lay.addWidget(fmt_row_widget)

    # 5. Patch encoder & output path dynamically based on selected dir + format radios
    orig_select_enc = mod.select_h264_encoder  # type: ignore[attr-defined]

    def _dynamic_encoder(env: dict) -> list[str]:
        if radio_mov.isChecked():
            return ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", "yuv422p10le"]
        return orig_select_enc(env)

    def _dynamic_output_path(source: Path, suffix: str = "rhea_4k") -> Path:
        if radio_custom.isChecked():
            raw_dir = custom_edit.text().strip() or _today_default_custom_dir()
            out_dir = Path(raw_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            out_dir = source.parent

        if radio_mov.isChecked():
            stem_suffix = f"{suffix}_prores422hq"
            ext = ".mov"
        else:
            stem_suffix = suffix
            ext = ".mp4"

        cand = out_dir / f"{source.stem}_{stem_suffix}{ext}"
        if not cand.exists():
            return cand
        idx = 2
        while True:
            cand = out_dir / f"{source.stem}_{stem_suffix}_{idx}{ext}"
            if not cand.exists():
                return cand
            idx += 1

    mod.select_h264_encoder = _dynamic_encoder  # type: ignore[attr-defined]
    mod.unique_output_path = _dynamic_output_path  # type: ignore[attr-defined]


def _apply_topaz_missing_state(win: QMainWindow) -> None:
    """Gracefully grey out the Upscaler panel when Topaz Video AI isn't installed."""
    from PyQt6.QtGui import QColor, QFont
    from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

    win.setAcceptDrops(False)
    win.dragEnterEvent = lambda e: e.ignore()  # type: ignore[method-assign]
    win.dragLeaveEvent = lambda _e: None  # type: ignore[method-assign]
    win.dropEvent = lambda e: e.ignore()  # type: ignore[method-assign]

    # Disable all interactive controls so nothing errors out
    for attr in (
        "drop_zone",
        "model_switch",
        "radio_1080",
        "radio_4k",
        "_gb_radio_src",
        "_gb_radio_custom",
        "_gb_custom_dir_edit",
        "_gb_custom_dir_btn",
        "_gb_radio_mp4",
        "_gb_radio_mov",
        "export_btn",
    ):
        w = getattr(win, attr, None)
        if w is not None:
            w.setEnabled(False)

    # Subtle translucent greyed-out overlay card over the Upscaler panel
    root = win.centralWidget()
    if root is None:
        return
    overlay = QWidget(root)
    overlay.setObjectName("gbTopazMissingOverlay")
    overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    overlay.setStyleSheet("""
        QWidget#gbTopazMissingOverlay {
            background-color: rgba(10, 14, 12, 222);
            border: 1px dashed rgba(148, 163, 155, 110);
            border-radius: 14px;
        }
    """)
    vlay = QVBoxLayout(overlay)
    vlay.setContentsMargins(24, 24, 24, 24)
    vlay.setSpacing(8)
    vlay.addStretch(1)

    badge = QLabel("UNAVAILABLE", overlay)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setFont(QFont("Google Sans", 8, QFont.Weight.Bold))
    badge.setStyleSheet(
        "background: rgba(100, 116, 108, 70); color: #cbd5d0; "
        "border-radius: 6px; padding: 3px 10px;"
    )
    badge_wrap = QWidget(overlay)
    badge_wrap.setStyleSheet("background: transparent;")
    from PyQt6.QtWidgets import QHBoxLayout
    bw_lay = QHBoxLayout(badge_wrap)
    bw_lay.setContentsMargins(0, 0, 0, 4)
    bw_lay.addStretch(1)
    bw_lay.addWidget(badge)
    bw_lay.addStretch(1)
    vlay.addWidget(badge_wrap)

    title = QLabel("Topaz Video AI Not Detected", overlay)
    title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title.setFont(QFont("Google Sans", 14, QFont.Weight.Bold))
    title.setStyleSheet("color: #cbd5d0; background: transparent;")
    vlay.addWidget(title)

    sub = QLabel(
        "Install Topaz Video AI on this PC to enable batch upscaling.\n"
        "Omni Prep and PromptDrop remain fully available.",
        overlay,
    )
    sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
    sub.setWordWrap(True)
    sub.setFont(QFont("Google Sans", 9))
    sub.setStyleSheet("color: #8a9992; background: transparent;")
    vlay.addWidget(sub)
    vlay.addStretch(1)

    # Keep overlay sized to Upscaler root
    orig_resize = root.resizeEvent

    def _sync_missing_overlay(ev) -> None:
        orig_resize(ev)
        overlay.setGeometry(root.rect().adjusted(0, 2, 0, 0))
        overlay.raise_()

    root.resizeEvent = _sync_missing_overlay  # type: ignore[method-assign]
    overlay.setGeometry(root.rect().adjusted(0, 2, 0, 0))
    overlay.show()
    overlay.raise_()
    win._gb_missing_overlay = overlay  # type: ignore[attr-defined]
    _ = QColor


def load_topaz_tool(host_window: QMainWindow) -> EmbeddedTool:
    """Load and embed Upscaler (Rhea / Proteus 4K Upscaler), or grey out if Topaz isn't installed."""
    _ensure_sys_path(TOPAZ_DIR)
    mod = _load_module_from_file("_gb_topaz_app", TOPAZ_DIR / "app.py")
    _redirect_topmost(mod, host_window)
    # Switch Topaz module's Python easing helpers to snappy Ease-Out (instant launch, smooth settle)
    for fn_name, new_fn in (
        ("ease_in_out_cubic", lambda t: 1.0 - (1.0 - t) ** 3),
        ("ease_in_out_quart", lambda t: 1.0 - (1.0 - t) ** 4),
    ):
        if hasattr(mod, fn_name):
            setattr(mod, fn_name, new_fn)
    win = mod.MainWindow()
    _strip_window_chrome(win, host_window)

    # Match GB Playground's signature Blue tab identity for Omni Prep on every PC
    tm = getattr(win, "theme_mgr", None)
    if tm is not None and hasattr(tm, "set_theme"):
        try:
            tm.set_theme("blue")
        except Exception:
            pass
    _enhance_upscaler_main_ui(win, mod)

    has_topaz = detect_topaz(mod)
    if not has_topaz:
        _apply_topaz_missing_state(win)

    # Prevent embedded completion state from calling winId() / fighting GB Playground's window
    if hasattr(win, "_bring_to_front"):
        def _host_btf() -> None:
            import theme

            try:
                theme.set_window_topmost(host_window, True)
                host_window.raise_()
                host_window.activateWindow()
                QApplication.alert(host_window, 0)
            except Exception:
                pass

        win._bring_to_front = _host_btf

    # Enhance Upscaler RenderingOverlay:
    # 1) YouTube-Music-style boxless, scrollbar-free fading dark-grey live log
    # 2) Big centered squircle-circle OK button right below Done!
    ro = getattr(win, "rendering_overlay", None)
    if ro is not None:
        _enhance_upscaler_overlay(ro)

    def _progress() -> tuple[bool, int]:
        w = getattr(win, "worker", None)
        if w is not None and w.isRunning():
            pb = getattr(win, "progress_bar", None)
            pct = int(pb.value()) if pb is not None else 0
            return (True, max(0, min(100, pct)))
        return (False, 0)

    def _shutdown() -> None:
        for attr in ("worker", "probe_worker"):
            w = getattr(win, attr, None)
            if w is not None and w.isRunning():
                if hasattr(w, "cancel"):
                    try:
                        w.cancel()
                    except Exception:
                        pass
                w.wait(1200)

    return EmbeddedTool(
        key="upscaler",
        label="Upscaler",
        subtitle=(
            "Topaz Video AI · Rhea & Proteus batch upscaler · 1080p / 4K"
            if has_topaz
            else "Topaz Video AI not detected on this PC (greyed out)"
        ),
        window=win,
        progress_fn=_progress,
        shutdown_fn=_shutdown,
    )
