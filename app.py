"""GB Playground — Unified borderless desktop suite combining Omni Prep (Blue), PromptDrop (Amber), and Topaz Quick (Green)."""

from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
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
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from adapters import EmbeddedTool, load_omni_tool, load_prompt_tool, load_topaz_tool
import theme
from video_tracker import DRAWER_WIDTH, LiveVideoTrackerDrawer, TrackerEdgeHandle

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
FONTS_DIR = APP_DIR / "fonts"
DATA_DIR = APP_DIR / "data"
STATE_FILE = DATA_DIR / "window_state.json"
ICON_ICO = APP_DIR / "icon.ico"
ICON_SVG = APP_DIR / "icon.svg"
BUILD_DATE = "2026.12.22"
TAB_ANIM_MS = 360


def render_translucent_snapshot(widget: QWidget) -> QImage:
    """Capture a true-alpha offscreen snapshot (avoids QWidget.grab() forcing alpha=255)."""
    dpr = widget.devicePixelRatioF() or 1.0
    w = max(1, widget.width())
    h = max(1, widget.height())
    img = QImage(int(w * dpr), int(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    widget.render(painter, QPoint(0, 0))
    painter.end()
    return img


class DotsBackgroundRoot(QWidget):
    """Translucent rounded window root with orbiting conical outer stroke & animated dot grid."""

    def __init__(self, palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._palette = palette
        self._bg_opacity = 0.84  # default ~84% (alpha 214)
        self._orbit_angle = 0.0
        self._dots_fade = 0.0 if not theme.prefers_reduced_motion() else 1.0
        self._suppress_paint = False
        self._grid_size = 20
        self._dot_phases: dict[tuple[int, int], tuple[float, float]] = {}

        self._fade_anim = QPropertyAnimation(self, b"dotsFade", self)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        if not theme.prefers_reduced_motion():
            self._timer.start()

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        pct = max(35, min(100, int(pct)))
        self._bg_opacity = pct / 100.0
        self.update()

    @pyqtProperty(float)
    def dotsFade(self) -> float:
        return self._dots_fade

    @dotsFade.setter
    def dotsFade(self, val: float) -> None:
        self._dots_fade = max(0.0, min(1.0, float(val)))
        self.update()

    def set_suppress_paint(self, suppress: bool) -> None:
        self._suppress_paint = suppress
        self.update()

    def start_dots_fade_in(self, duration_ms: int = 560) -> None:
        if theme.prefers_reduced_motion():
            self.dotsFade = 1.0
            return
        self._fade_anim.stop()
        self._fade_anim.setDuration(duration_ms)
        self._fade_anim.setStartValue(self._dots_fade)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def _tick(self) -> None:
        self._orbit_angle = (self._orbit_angle + 1.8) % 360.0
        if self._dots_fade > 0.01:
            cols = max(1, self.width() // self._grid_size)
            rows = max(1, self.height() // self._grid_size)
            if len(self._dot_phases) < 28:
                key = (random.randint(0, cols), random.randint(0, rows))
                if key not in self._dot_phases:
                    self._dot_phases[key] = (0.0, random.uniform(0.018, 0.042))
            dead: list[tuple[int, int]] = []
            for key, (ph, spd) in list(self._dot_phases.items()):
                nph = ph + spd
                if nph >= math.pi:
                    dead.append(key)
                else:
                    self._dot_phases[key] = (nph, spd)
            for key in dead:
                self._dot_phases.pop(key, None)
        if not self._suppress_paint:
            self.update()

    def paintEvent(self, _event) -> None:
        if self._suppress_paint:
            return
        pal = self._palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        radius = 16.0
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)

        bg = QColor(pal.bg_root)
        bg.setAlpha(int(round(255.0 * self._bg_opacity)))
        p.fillPath(clip, bg)

        if self._dots_fade > 0.01:
            p.save()
            p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen)
            step = self._grid_size
            cols = int(self.width() // step) + 1
            rows = int(self.height() // step) + 1
            base = QColor(pal.dot_base)
            base.setAlpha(int(pal.dot_base.alpha() * self._dots_fade))
            p.setBrush(base)
            for c in range(cols):
                x = c * step + 10
                for r in range(rows):
                    y = r * step + 10
                    p.drawEllipse(QPointF(x, y), 1.0, 1.0)
            for (c, r), (ph, _spd) in self._dot_phases.items():
                intensity = math.sin(ph) * self._dots_fade
                if intensity > 0.02:
                    col = QColor(pal.accent_end if (c + r) % 3 == 0 else pal.accent_start)
                    col.setAlpha(int(135 * intensity))
                    p.setBrush(col)
                    p.drawEllipse(QPointF(c * step + 10, r * step + 10), 1.45 + intensity * 0.5, 1.45 + intensity * 0.5)
            p.restore()

        center = rect.center()
        grad = QConicalGradient(center, self._orbit_angle)
        c0 = QColor(pal.accent_start); c0.setAlpha(230)
        c1 = QColor(pal.accent_end); c1.setAlpha(245)
        c2 = QColor(pal.accent_mid); c2.setAlpha(175)
        c3 = QColor(pal.accent_start); c3.setAlpha(130)
        grad.setColorAt(0.00, c0)
        grad.setColorAt(0.18, c1)
        grad.setColorAt(0.32, c2)
        grad.setColorAt(0.55, pal.orbit_dark)
        grad.setColorAt(0.85, c3)
        grad.setColorAt(1.00, c0)

        p.setPen(QPen(grad, 3.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setOpacity(0.28)
        p.drawPath(clip)

        p.setOpacity(1.0)
        p.setPen(QPen(grad, 1.8))
        p.drawPath(clip)


class IridescentTitleLabel(QWidget):
    """Enlarged Google Sans Bold title with animated gradient driven by active TabPalette."""

    def __init__(self, text: str, palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._palette = palette
        self._phase = 0.0
        self._font = QFont(theme.APP_FONT_FAMILY, 20, QFont.Weight.Bold)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumHeight(34)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._on_tick)
        if not theme.prefers_reduced_motion():
            self._timer.start()

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        pct = max(35, min(100, int(pct)))
        self._bg_opacity = pct / 100.0
        self.update()

    def _on_tick(self) -> None:
        self._phase = (self._phase + (33.0 / 4500.0)) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        pal = self._palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(self._font)

        fm = p.fontMetrics()
        tw = max(120, fm.horizontalAdvance(self._text))
        shift = math.sin(self._phase * 2.0 * math.pi) * (tw * 0.35)

        grad = QLinearGradient(-shift, 0, tw * 1.4 - shift, 0)
        grad.setColorAt(0.00, pal.accent_start)
        grad.setColorAt(0.32, pal.accent_mid)
        grad.setColorAt(0.55, pal.title_hi)
        grad.setColorAt(0.78, pal.accent_end)
        grad.setColorAt(1.00, pal.accent_start)

        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        baseline_y = (self.height() + fm.ascent() - fm.descent()) * 0.5
        path.addText(0.0, baseline_y, self._font, self._text)
        p.fillPath(path, grad)


class TitleBarButton(QPushButton):
    """Frameless header button with smooth hover & press spring."""

    def __init__(self, glyph: str, is_close: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self._is_close = is_close
        self._hover = 0.0
        self._scale = 1.0
        self._hover_tint = QColor(44, 62, 54, 200)
        self.setFixedSize(40, 40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(theme.anim_duration(120))
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover)

        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)
        self._scale_anim.setDuration(theme.anim_duration(115))
        self._scale_anim.setEasingCurve(QEasingCurve.Type.OutQuart)

    def set_accent_tint(self, col: QColor) -> None:
        t = QColor(col)
        t.setAlpha(185)
        self._hover_tint = t
        self.update()

    @pyqtProperty(float)
    def btnScale(self) -> float:
        return self._scale

    @btnScale.setter
    def btnScale(self, val: float) -> None:
        self._scale = val
        self.update()

    def _on_hover(self, val: object) -> None:
        self._hover = float(val)  # type: ignore[arg-type]
        self.update()

    def enterEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        self._scale_anim.stop()
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(0.88)
        self._scale_anim.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._scale_anim.stop()
        self._scale_anim.setStartValue(self._scale)
        self._scale_anim.setEndValue(1.0)
        self._scale_anim.start()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        p.translate(cx, cy)
        p.scale(self._scale, self._scale)
        p.translate(-cx, -cy)

        if self._hover > 0.01:
            if self._is_close:
                bg = QColor(239, 68, 68, int(190 * self._hover))
            else:
                bg = QColor(self._hover_tint)
                bg.setAlpha(int(self._hover_tint.alpha() * self._hover))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(4, 4, self.width() - 8, self.height() - 8), 10, 10)

        fg = theme.lerp_color(QColor("#b6c4be"), QColor("#ffffff"), self._hover)
        pen = QPen(fg, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if self._glyph == "min":
            p.drawLine(QPointF(cx - 6.5, cy + 0.5), QPointF(cx + 6.5, cy + 0.5))
        elif self._glyph == "gear":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(fg, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(QPointF(cx, cy), 4.2, 4.2)
            p.drawEllipse(QPointF(cx, cy), 1.6, 1.6)
            for k in range(8):
                ang = k * (math.pi / 4.0)
                x1 = cx + math.cos(ang) * 4.9
                y1 = cy + math.sin(ang) * 4.9
                x2 = cx + math.cos(ang) * 7.0
                y2 = cy + math.sin(ang) * 7.0
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        else:
            p.drawLine(QPointF(cx - 5.5, cy - 5.5), QPointF(cx + 5.5, cy + 5.5))
            p.drawLine(QPointF(cx + 5.5, cy - 5.5), QPointF(cx - 5.5, cy + 5.5))


class DraggableHeader(QWidget):
    """Integrated frameless header with iridescent GB Playground title & Min/Close buttons."""

    def __init__(self, host: QMainWindow, title: str, subtitle: str, palette: theme.TabPalette) -> None:
        super().__init__(host)
        self._host = host
        self._dragging = False
        self._drag_offset = QPoint()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 0, 0)
        lay.setSpacing(8)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(0)

        self.title_lbl = IridescentTitleLabel(title, palette, self)
        text_col.addWidget(self.title_lbl)

        self.subtitle_lbl = QLabel(subtitle, self)
        self.subtitle_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        self.subtitle_lbl.setStyleSheet(f"color: {palette.subtitle_color.name()}; background: transparent;")
        text_col.addWidget(self.subtitle_lbl)

        lay.addLayout(text_col, stretch=1)

        self.settings_btn = TitleBarButton("gear", is_close=False, parent=self)
        self.settings_btn.setToolTip("Settings")
        self.min_btn = TitleBarButton("min", is_close=False, parent=self)
        self.min_btn.clicked.connect(host.showMinimized)
        self.close_btn = TitleBarButton("close", is_close=True, parent=self)
        self.close_btn.clicked.connect(host.close)

        lay.addWidget(self.settings_btn, alignment=Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.min_btn, alignment=Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignTop)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self.title_lbl.set_palette(palette)
        self.subtitle_lbl.setStyleSheet(f"color: {palette.subtitle_color.name()}; background: transparent;")
        self.settings_btn.set_accent_tint(palette.track_border)
        self.min_btn.set_accent_tint(palette.track_border)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_lbl.setText(text)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._host.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self._host.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self._host.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, _event) -> None:
        self._dragging = False


class ToolSwitch(QWidget):
    """Fluid 480ms InOutQuint 3-way pill switcher with per-tab palette & live progress dots."""

    index_changed = pyqtSignal(int)

    def __init__(self, labels: list[str], palette: theme.TabPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels = list(labels)
        self._palette = palette
        self._index = 0
        self._thumb_pos = 0.0
        self._hover_idx = -1
        self._statuses: list[tuple[bool, int]] = [(False, 0) for _ in labels]
        self._pulse = 0.0

        self.setFixedHeight(44)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"thumbPos", self)
        self._anim.setDuration(theme.anim_duration(TAB_ANIM_MS))
        self._anim.setEasingCurve(QEasingCurve.Type.OutQuint)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(50)
        self._pulse_timer.timeout.connect(self._on_pulse)
        self._pulse_timer.start()

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        self.update()

    def set_bg_opacity(self, pct: int) -> None:
        pct = max(35, min(100, int(pct)))
        self._bg_opacity = pct / 100.0
        self.update()

    @pyqtProperty(float)
    def thumbPos(self) -> float:
        return self._thumb_pos

    @thumbPos.setter
    def thumbPos(self, val: float) -> None:
        self._thumb_pos = float(val)
        self.update()

    def _on_pulse(self) -> None:
        if any(active for active, _ in self._statuses):
            self._pulse = (self._pulse + 0.14) % (2.0 * math.pi)
            self.update()

    def set_statuses(self, statuses: list[tuple[bool, int]]) -> None:
        if statuses != self._statuses:
            self._statuses = list(statuses)
            self.update()

    def current_index(self) -> int:
        return self._index

    def set_index(self, idx: int, emit_signal: bool = True, instant: bool = False) -> None:
        idx = max(0, min(len(self._labels) - 1, idx))
        if idx == self._index and not instant:
            return
        self._index = idx
        self._anim.stop()
        if instant or theme.prefers_reduced_motion():
            self._thumb_pos = float(idx)
            self.update()
        else:
            self._anim.setStartValue(self._thumb_pos)
            self._anim.setEndValue(float(idx))
            self._anim.start()
        if emit_signal:
            self.index_changed.emit(idx)

    def _index_at(self, x: float) -> int:
        n = max(1, len(self._labels))
        seg = self.width() / n
        return max(0, min(n - 1, int(x // seg)))

    def mouseMoveEvent(self, event) -> None:
        idx = self._index_at(event.position().x())
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.update()

    def leaveEvent(self, _event) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_index(self._index_at(event.position().x()), emit_signal=True)

    def paintEvent(self, _event) -> None:
        pal = self._palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self._labels)
        if n == 0:
            return

        track = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        p.setPen(QPen(pal.track_border, 1.0))
        p.setBrush(pal.track_bg)
        p.drawRoundedRect(track, 13.0, 13.0)

        pad = 4.0
        seg_w = (self.width() - pad * 2.0) / n
        seg_h = self.height() - pad * 2.0

        if 0 <= self._hover_idx < n and self._hover_idx != self._index:
            hx = pad + self._hover_idx * seg_w
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pal.hover_tint)
            p.drawRoundedRect(QRectF(hx + 2, pad, seg_w - 4, seg_h), 10.0, 10.0)

        frac = self._thumb_pos - math.floor(self._thumb_pos)
        stretch = math.sin(frac * math.pi) * 14.0
        tx = pad + self._thumb_pos * seg_w - stretch * 0.5
        tw = seg_w + stretch
        thumb = QRectF(tx, pad, tw, seg_h)

        grad = QLinearGradient(thumb.left(), 0, thumb.right(), thumb.height())
        grad.setColorAt(0.0, pal.accent_start)
        grad.setColorAt(0.55, pal.accent_mid)
        grad.setColorAt(1.0, pal.accent_end)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(thumb, 10.0, 10.0)

        font = QFont(theme.APP_FONT_FAMILY, 10, QFont.Weight.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()

        for i, base_label in enumerate(self._labels):
            active_task, pct = self._statuses[i] if i < len(self._statuses) else (False, 0)
            text = f"{base_label} · {pct}%" if active_task else base_label
            dist = abs(self._thumb_pos - i)
            sel = max(0.0, 1.0 - dist)
            fg = theme.lerp_color(pal.subtitle_color.lighter(115), pal.thumb_text, sel)
            if sel < 0.2 and i == self._hover_idx:
                fg = theme.lerp_color(fg, QColor("#f8fafc"), 0.72)

            seg_rect = QRectF(pad + i * seg_w, pad, seg_w, seg_h)
            tw_px = fm.horizontalAdvance(text)
            dot_space = 13.0 if active_task else 0.0
            start_x = seg_rect.center().x() - (tw_px + dot_space) * 0.5
            text_y = seg_rect.center().y() + (fm.ascent() - fm.descent()) * 0.5

            if active_task:
                glow = 0.55 + 0.45 * math.sin(self._pulse)
                tab_pal = theme.PALETTES[i] if i < len(theme.PALETTES) else pal
                if sel > 0.5:
                    dot_col = QColor(pal.thumb_text)
                    dot_col.setAlpha(int(190 + 60 * glow))
                else:
                    dot_col = QColor(tab_pal.accent_end)
                    dot_col.setAlpha(int(155 + 100 * glow))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot_col)
                p.drawEllipse(QPointF(start_x + 3.5, seg_rect.center().y()), 3.4 + glow * 0.7, 3.4 + glow * 0.7)

            p.setPen(fg)
            p.drawText(QPointF(start_x + dot_space, text_y), text)


class FluidStackedContainer(QWidget):
    """QStackedWidget wrapper with per-element staggered Ease-Out drop + fade transition."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._stack = QStackedWidget(self)
        self._stack.setStyleSheet("background: transparent;")

        self._overlay = _StackTransitionOverlay(self)
        self._overlay.hide()

        self._progress = 1.0
        self._target_idx = 0
        self._old_img: QImage | None = None
        self._new_img: QImage | None = None
        self._bands: list[tuple[float, float]] = []  # list of (y_top, height) in logical px

        self._anim = QPropertyAnimation(self, b"transProgress", self)
        self._anim.setDuration(theme.anim_duration(500))
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)  # per-element OutQuint easing happens inside paintEvent
        self._anim.finished.connect(self._on_finished)

    def addWidget(self, widget: QWidget) -> int:
        return self._stack.addWidget(widget)

    def currentIndex(self) -> int:
        return self._target_idx if self._anim.state() == QPropertyAnimation.State.Running else self._stack.currentIndex()

    def setCurrentIndexInstant(self, idx: int) -> None:
        self._anim.stop()
        self._overlay.hide()
        self._old_img = None
        self._new_img = None
        self._bands = []
        self._stack.setCurrentIndex(idx)
        self._target_idx = idx
        self._stack.show()

    def _collect_bands(self, page: QWidget) -> list[tuple[float, float]]:
        """Compute clean non-overlapping vertical bands for each top-level visible UI element."""
        total_h = float(max(1, self.height()))
        root = page.centralWidget() if isinstance(page, QMainWindow) else page
        lay = root.layout() if root is not None else None
        if lay is None or root is None:
            return [(0.0, total_h)]

        raw_rects: list[tuple[float, float]] = []
        for i in range(lay.count()):
            item = lay.itemAt(i)
            if item is None:
                continue
            w = item.widget()
            if w is not None and not w.isVisible():
                continue
            geom = item.geometry()
            if geom.height() < 6:
                continue
            top_left = root.mapTo(page, geom.topLeft())
            y0 = max(0.0, float(top_left.y()))
            y1 = min(total_h, float(top_left.y() + geom.height()))
            if y1 - y0 >= 6.0:
                raw_rects.append((y0, y1))

        # Sort & merge any overlapping bands or tiny adjacent rows (e.g. status + progress bar)
        raw_rects.sort(key=lambda r: r[0])
        merged: list[tuple[float, float]] = []
        for y0, y1 in raw_rects:
            if merged and y0 <= merged[-1][1] + 2.0:
                merged[-1] = (merged[-1][0], max(merged[-1][1], y1))
            elif (y1 - y0) < 18.0 and merged:
                merged[-1] = (merged[-1][0], y1)
            else:
                merged.append((y0, y1))

        if len(merged) <= 1:
            return [(0.0, total_h)]

        # Expand each band cleanly to midpoints between neighbors so borders/anti-aliasing never clip
        bands: list[tuple[float, float]] = []
        for idx, (y0, y1) in enumerate(merged):
            top = 0.0 if idx == 0 else (merged[idx - 1][1] + y0) * 0.5
            bot = total_h if idx == len(merged) - 1 else (y1 + merged[idx + 1][0]) * 0.5
            if bot - top >= 1.0:
                bands.append((top, bot - top))
        return bands

    def transition_to(self, idx: int) -> None:
        if idx == self.currentIndex():
            return
        if theme.prefers_reduced_motion() or not self.isVisible() or self.width() < 10 or self.height() < 10:
            self.setCurrentIndexInstant(idx)
            return

        if self._anim.state() == QPropertyAnimation.State.Running:
            old_snap = render_translucent_snapshot(self._overlay)
            self._anim.stop()
        else:
            old_snap = render_translucent_snapshot(self._stack)

        self._overlay.setGeometry(self.rect())
        self._old_img = old_snap
        self._new_img = None
        self._bands = []
        self._progress = 0.0
        self._target_idx = idx
        self._overlay.show()
        self._overlay.raise_()

        self._stack.setCurrentIndex(idx)
        self._stack.layout().activate()
        new_w = self._stack.currentWidget()
        if new_w is not None:
            new_w.setGeometry(self._stack.rect())
            inner_lay = new_w.layout()
            if inner_lay is not None:
                inner_lay.activate()
            if isinstance(new_w, QMainWindow) and new_w.centralWidget() is not None:
                cw = new_w.centralWidget()
                cw.setGeometry(new_w.rect())
                if cw.layout() is not None:
                    cw.layout().activate()
            self._bands = self._collect_bands(new_w)
            self._new_img = render_translucent_snapshot(new_w)
        else:
            self._new_img = render_translucent_snapshot(self._stack)
            self._bands = [(0.0, float(self.height()))]

        self._stack.hide()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    @pyqtProperty(float)
    def transProgress(self) -> float:
        return self._progress

    @transProgress.setter
    def transProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self._overlay.update()

    def _on_finished(self) -> None:
        self._stack.setCurrentIndex(self._target_idx)
        self._stack.show()
        self._overlay.hide()
        self._old_img = None
        self._new_img = None
        self._bands = []

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._stack.setGeometry(self.rect())
        self._overlay.setGeometry(self.rect())


class _StackTransitionOverlay(QWidget):
    """Paints outgoing page receding fast + each incoming element cascading individually from top."""

    def __init__(self, container: FluidStackedContainer) -> None:
        super().__init__(container)
        self._c = container
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, _event) -> None:
        t = self._c._progress
        W, H = float(self.width()), float(self.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # Outgoing layer: briskly eases down & fades out to clear the stage
        if self._c._old_img is not None and t < 0.42:
            u_out = theme.ease_out_cubic(min(1.0, t / 0.34))
            out_alpha = max(0.0, 1.0 - u_out)
            out_scale = 1.0 - 0.02 * u_out
            out_dy = 16.0 * u_out
            p.save()
            p.setOpacity(out_alpha)
            p.translate(W * 0.5, H * 0.5 + out_dy)
            p.scale(out_scale, out_scale)
            p.translate(-W * 0.5, -H * 0.5)
            p.drawImage(0, 0, self._c._old_img)
            p.restore()

        # Incoming layers: each element band cascades separately with staggered OutQuint drop + fade
        new_img = self._c._new_img
        if new_img is not None:
            dpr = new_img.devicePixelRatio() or 1.0
            bands = self._c._bands or [(0.0, H)]
            n = len(bands)
            max_delay = min(0.36, max(0.0, (n - 1) * 0.07))
            elem_dur = max(0.45, 1.0 - max_delay)

            for i, (by, bh) in enumerate(bands):
                delay = (i / max(1, n - 1)) * max_delay if n > 1 else 0.0
                if t <= delay:
                    continue
                u = min(1.0, (t - delay) / elem_dur)
                k = theme.ease_out_quint(u)
                in_alpha = min(1.0, theme.ease_out_cubic(u) * 1.15)
                in_dy = -26.0 * (1.0 - k)
                in_scale = 0.986 + 0.014 * k

                src_rect = QRectF(0.0, by * dpr, W * dpr, bh * dpr)
                dst_cy = by + bh * 0.5 + in_dy

                p.save()
                p.setOpacity(in_alpha)
                p.translate(W * 0.5, dst_cy)
                p.scale(in_scale, in_scale)
                p.translate(-W * 0.5, -dst_cy)
                dst_rect = QRectF(0.0, by + in_dy, W, bh)
                p.drawImage(dst_rect, new_img, src_rect)
                p.restore()


class LaunchMorphOverlay(QWidget):
    """Seamless 3-stage launch morph: circle -> pill (reveals title) -> window (title rides up to header)."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot, palette: theme.TabPalette) -> None:
        super().__init__(root)
        self._root = root
        self._palette = palette
        self._progress = 0.0
        self._snapshot: QImage | None = None
        self._anchor: tuple[float, float, float, float, float, float] | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

        self._anim = QPropertyAnimation(self, b"morphProgress", self)
        self._anim.setDuration(theme.anim_duration(1120))
        self._anim.finished.connect(self._on_finished)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette

    def set_anchor(self, anchor: tuple[float, float, float, float, float, float]) -> None:
        self._anchor = anchor

    @pyqtProperty(float)
    def morphProgress(self) -> float:
        return self._progress

    @morphProgress.setter
    def morphProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def arm_before_show(self) -> None:
        """Capture snapshot (without title, so only 1 title object ever exists) BEFORE show()."""
        if theme.prefers_reduced_motion():
            return
        self.setGeometry(self._root.rect())
        self._root.set_suppress_paint(False)
        win = self._root.window()
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self and not isinstance(child, (CloseMorphOverlay, LiquidCollapseOverlay, CollapsedPillWidget, SettingsPopover)):
                if child is getattr(win, "tracker_clip", None) and not getattr(win, "_drawer_open", False):
                    continue
                child.setVisible(True)
        hdr = getattr(win, "header", None)
        if hdr is not None:
            self._anchor = compute_title_anchor(hdr, self._root)
            hdr.title_lbl.setVisible(False)
        self._snapshot = render_translucent_snapshot(self._root)
        if hdr is not None:
            hdr.title_lbl.setVisible(True)
        self._root.set_suppress_paint(True)
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self:
                child.setVisible(False)
        self._progress = 0.0
        self.show()
        self.raise_()

    def start_morph(self) -> None:
        """Start the morph animation immediately (already armed at progress 0.0)."""
        if theme.prefers_reduced_motion():
            self._root.start_dots_fade_in(0)
            self.finished.emit()
            return
        if self._snapshot is None:
            self.arm_before_show()
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self) -> None:
        self.hide()
        self._snapshot = None
        self._root.set_suppress_paint(False)
        win = self._root.window()
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self and not isinstance(child, (CloseMorphOverlay, LiquidCollapseOverlay, CollapsedPillWidget, SettingsPopover)):
                if child is getattr(win, "tracker_clip", None) and not getattr(win, "_drawer_open", False):
                    child.setVisible(False)
                    continue
                child.setVisible(True)
        hdr = getattr(win, "header", None)
        if hdr is not None:
            hdr.title_lbl.setVisible(True)
        self._root.start_dots_fade_in(560)
        self.finished.emit()

    def paintEvent(self, _event) -> None:
        pal = self._palette
        t = self._progress
        W, H = float(self.width()), float(self.height())
        cx, cy = W * 0.5, H * 0.5
        pill_h = 64.0

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        tf = QFont(theme.APP_FONT_FAMILY, 20, QFont.Weight.Bold)
        p.setFont(tf)
        fm = p.fontMetrics()
        title_text = "GB Playground"
        tw = max(120.0, float(fm.horizontalAdvance(title_text)))
        if self._anchor is not None:
            dst_tx, dst_ty, dst_th = self._anchor[0], self._anchor[1], self._anchor[2]
        else:
            dst_tx, dst_ty, dst_th = 20.0, 12.0, 34.0
        dst_baseline_y = dst_ty + (dst_th + fm.ascent() - fm.descent()) * 0.5
        # Always left-aligned at the exact header X coordinate — 1 single continuous object
        start_baseline_y = cy + (fm.ascent() - fm.descent()) * 0.5

        if t < 0.14:
            k = theme.ease_out_cubic(t / 0.14)
            w = h = 4.0 + (pill_h - 4.0) * k
            rad = h * 0.5
            ui_alpha = 0.0
            title_alpha = 0.0
            ride_k = 0.0
            color_mix = 0.0
        elif t < 0.42:
            k = theme.ease_out_quart((t - 0.14) / 0.28)
            w = pill_h + (W - pill_h) * k
            h = pill_h
            rad = pill_h * 0.5
            ui_alpha = 0.0
            title_alpha = theme.ease_out_cubic(max(0.0, min(1.0, (t - 0.22) / 0.20)))
            ride_k = 0.0
            color_mix = 0.0
        elif t < 0.54:
            w, h, rad = W, pill_h, pill_h * 0.5
            ui_alpha = 0.0
            title_alpha = 1.0
            ride_k = 0.0
            color_mix = 0.0
        elif t < 0.90:
            u = (t - 0.54) / 0.36
            k = theme.ease_out_quart(u)
            w = W
            h = pill_h + (H - pill_h) * k
            rad = (pill_h * 0.5) + (16.0 - pill_h * 0.5) * k
            ui_alpha = theme.ease_out_cubic(min(1.0, u * 1.12))
            ride_k = k
            title_alpha = 1.0
            color_mix = theme.ease_out_cubic(min(1.0, u / 0.78))
        else:
            w, h, rad = W, H, 16.0
            ui_alpha = 1.0
            title_alpha = 1.0
            ride_k = 1.0
            color_mix = 1.0

        rect = QRectF(cx - w * 0.5, cy - h * 0.5, w, h).adjusted(1.5, 1.5, -1.5, -1.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)

        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, pal.accent_start)
        grad.setColorAt(0.55, pal.accent_mid)
        grad.setColorAt(1.0, pal.accent_end)

        if ui_alpha < 1.0:
            p.setOpacity(1.0 - ui_alpha)
            p.fillPath(path, grad)
        if ui_alpha > 0.0 and self._snapshot is not None:
            p.save()
            p.setClipPath(path)
            p.setOpacity(ui_alpha)
            p.drawImage(0, 0, self._snapshot)
            p.restore()

        # Draw the ONE 'GB Playground' title riding straight UP along dst_tx, morphing color -> gradient
        if title_alpha > 0.01:
            raw_by = start_baseline_y + (dst_baseline_y - start_baseline_y) * ride_k
            min_by = rect.top() + (dst_baseline_y - 1.5)
            cur_baseline_y = max(min_by, raw_by)

            t_path = QPainterPath()
            t_path.setFillRule(Qt.FillRule.WindingFill)
            t_path.addText(dst_tx, cur_baseline_y, tf, title_text)

            t_grad = QLinearGradient(dst_tx, 0.0, dst_tx + tw * 1.4, 0.0)
            t_grad.setColorAt(0.00, theme.lerp_color(PILL_TITLE_COLOR, pal.accent_start, color_mix))
            t_grad.setColorAt(0.32, theme.lerp_color(PILL_TITLE_COLOR, pal.accent_mid, color_mix))
            t_grad.setColorAt(0.55, theme.lerp_color(PILL_TITLE_COLOR, pal.title_hi, color_mix))
            t_grad.setColorAt(0.78, theme.lerp_color(PILL_TITLE_COLOR, pal.accent_end, color_mix))
            t_grad.setColorAt(1.00, theme.lerp_color(PILL_TITLE_COLOR, pal.accent_start, color_mix))

            p.save()
            p.setClipPath(path)
            p.setOpacity(title_alpha)
            p.fillPath(t_path, t_grad)
            p.restore()


class CloseMorphOverlay(QWidget):
    """Mirror close morph: vertical collapse -> pill -> circle -> bounce swell -> implode."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot, palette: theme.TabPalette) -> None:
        super().__init__(root)
        self._root = root
        self._palette = palette
        self._progress = 0.0
        self._snapshot: QImage | None = None
        self._anchor: tuple[float, float, float, float, float, float] | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

        self._anim = QPropertyAnimation(self, b"closeProgress", self)
        self._anim.setDuration(theme.anim_duration(920))
        self._anim.finished.connect(self._on_finished)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette

    @pyqtProperty(float)
    def closeProgress(self) -> float:
        return self._progress

    @closeProgress.setter
    def closeProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play(self) -> None:
        if theme.prefers_reduced_motion():
            self.finished.emit()
            return
        self.setGeometry(self._root.rect())
        win = self._root.window()
        hdr = getattr(win, "header", None)
        if hdr is not None and hdr.isVisible():
            self._anchor = compute_title_anchor(hdr, self._root)
            hdr.title_lbl.setVisible(False)
            self._snapshot = render_translucent_snapshot(self._root)
            hdr.title_lbl.setVisible(True)
        else:
            self._anchor = None
            self._snapshot = render_translucent_snapshot(self._root)
        self._root.set_suppress_paint(True)
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self:
                child.setVisible(False)
        self._progress = 0.0
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self) -> None:
        self.hide()
        self._snapshot = None
        self.finished.emit()

    def paintEvent(self, _event) -> None:
        pal = self._palette
        t = self._progress
        W, H = float(self.width()), float(self.height())
        cx, cy = W * 0.5, H * 0.5
        pill_h = min(64.0, H)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        tf = QFont(theme.APP_FONT_FAMILY, 20, QFont.Weight.Bold)
        p.setFont(tf)
        fm = p.fontMetrics()
        title_text = "GB Playground"
        tw = max(120.0, float(fm.horizontalAdvance(title_text)))
        if self._anchor is not None:
            dst_tx, dst_ty, dst_th = self._anchor[0], self._anchor[1], self._anchor[2]
            start_by = dst_ty + (dst_th + fm.ascent() - fm.descent()) * 0.5
        else:
            dst_tx = 20.0
            start_by = cy + (fm.ascent() - fm.descent()) * 0.5
        end_by = cy + (fm.ascent() - fm.descent()) * 0.5

        grad = QLinearGradient(cx - W * 0.5, cy - pill_h * 0.5, cx + W * 0.5, cy + pill_h * 0.5)
        grad.setColorAt(0.0, pal.accent_start)
        grad.setColorAt(0.55, pal.accent_mid)
        grad.setColorAt(1.0, pal.accent_end)

        if t < 0.34:
            # Stage 1: Compress VERTICALLY into full-width pill; title rides straight down into pill
            u = t / 0.34
            k = theme.ease_out_quart(u)
            w = W
            h = H + (pill_h - H) * k
            rad = 16.0 + (pill_h * 0.5 - 16.0) * k
            rect = QRectF(cx - w * 0.5, cy - h * 0.5, w, h).adjusted(1.5, 1.5, -1.5, -1.5)
            path = QPainterPath()
            path.addRoundedRect(rect, rad, rad)

            fill_alpha = theme.ease_out_cubic(min(1.0, u * 1.15))
            ui_alpha = max(0.0, 1.0 - fill_alpha)
            if ui_alpha > 0.01 and self._snapshot is not None:
                p.save()
                p.setClipPath(path)
                p.setOpacity(ui_alpha)
                p.drawImage(0, 0, self._snapshot)
                p.restore()
            if fill_alpha > 0.01:
                p.save()
                p.setOpacity(fill_alpha)
                p.fillPath(path, grad)
                p.restore()

            # Single left-aligned title riding straight down into pill center (gradient -> dark gray)
            if self._anchor is not None:
                cur_by = max(rect.top() + fm.ascent() + 10.0, start_by + (end_by - start_by) * k)
                color_mix = fill_alpha
                t_path = QPainterPath()
                t_path.setFillRule(Qt.FillRule.WindingFill)
                t_path.addText(dst_tx, cur_by, tf, title_text)
                t_grad = QLinearGradient(dst_tx, 0.0, dst_tx + tw * 1.4, 0.0)
                t_grad.setColorAt(0.00, theme.lerp_color(pal.accent_start, PILL_TITLE_COLOR, color_mix))
                t_grad.setColorAt(0.32, theme.lerp_color(pal.accent_mid, PILL_TITLE_COLOR, color_mix))
                t_grad.setColorAt(0.55, theme.lerp_color(pal.title_hi, PILL_TITLE_COLOR, color_mix))
                t_grad.setColorAt(0.78, theme.lerp_color(pal.accent_end, PILL_TITLE_COLOR, color_mix))
                t_grad.setColorAt(1.00, theme.lerp_color(pal.accent_start, PILL_TITLE_COLOR, color_mix))
                p.save()
                p.setClipPath(path)
                p.fillPath(t_path, t_grad)
                p.restore()
        elif t < 0.56:
            # Stage 2: Compress HORIZONTALLY from pill into solid circle; title fades out inside pill
            u = (t - 0.34) / 0.22
            k = theme.ease_out_quart(u)
            w = W + (pill_h - W) * k
            h = pill_h
            rad = pill_h * 0.5
            rect = QRectF(cx - w * 0.5, cy - h * 0.5, w, h)
            path = QPainterPath()
            path.addRoundedRect(rect, rad, rad)
            p.setPen(Qt.PenStyle.NoPen)
            p.fillPath(path, grad)

            title_alpha = max(0.0, 1.0 - theme.ease_out_cubic(min(1.0, u / 0.55)))
            if title_alpha > 0.01 and self._anchor is not None:
                t_path = QPainterPath()
                t_path.setFillRule(Qt.FillRule.WindingFill)
                t_path.addText(dst_tx, end_by, tf, title_text)
                p.save()
                p.setClipPath(path)
                p.setOpacity(title_alpha)
                p.fillPath(t_path, PILL_TITLE_COLOR)
                p.restore()
        elif t < 0.74:
            # Stage 3: Bouncy anticipation swell (64px -> 114px) with elastic overshoot
            u = (t - 0.56) / 0.18
            s = 1.9
            c3 = s + 1.0
            k_back = 1.0 + c3 * ((u - 1.0) ** 3) + s * ((u - 1.0) ** 2)
            d = pill_h + (114.0 - pill_h) * k_back
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QRectF(cx - d * 0.5, cy - d * 0.5, d, d))
        else:
            # Stage 4: Implode smoothly to 0px with expanding outer halo ring
            u = (t - 0.74) / 0.26
            k = theme.ease_out_cubic(u)
            d = max(0.0, 114.0 * (1.0 - k))
            alpha = max(0.0, 1.0 - k)
            halo_d = 114.0 + 76.0 * k
            halo_c = QColor(pal.accent_end)
            halo_c.setAlpha(int(120 * alpha))
            p.setPen(QPen(halo_c, 2.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - halo_d * 0.5, cy - halo_d * 0.5, halo_d, halo_d))
            if d > 1.0:
                p.setOpacity(alpha)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawEllipse(QRectF(cx - d * 0.5, cy - d * 0.5, d, d))


COLLAPSE_DELAY_MS = 5000
PILL_H = 74
PILL_RADIUS = 24.0
PILL_TITLE_COLOR = QColor("#262c29")   # dark gray (not pure black)
PILL_ACTION_COLOR = QColor("#050706")  # black


def compute_title_anchor(header: DraggableHeader, root: QWidget) -> tuple[float, float, float, float, float, float]:
    """Return exact (title_x, title_top, title_h, sub_x, sub_top, sub_h) in root coordinates."""
    t_tl = header.title_lbl.mapTo(root, QPoint(0, 0))
    s_tl = header.subtitle_lbl.mapTo(root, QPoint(0, 0))
    return (
        float(t_tl.x()),
        float(t_tl.y()),
        float(max(30, header.title_lbl.height())),
        float(s_tl.x()),
        float(s_tl.y()),
        float(max(14, header.subtitle_lbl.height())),
    )


def compute_pill_size(action_text: str, anchor: tuple[float, float, float, float, float, float] | None = None) -> QSize:
    """Size the collapsed squircle symmetrically around the stationary 20pt 'GB Playground' title."""
    from PyQt6.QtGui import QFontMetrics

    tf = QFont(theme.APP_FONT_FAMILY, 20, QFont.Weight.Bold)
    af = QFont(theme.APP_FONT_FAMILY, 8)
    tw = QFontMetrics(tf).horizontalAdvance("GB Playground")
    aw = QFontMetrics(af).horizontalAdvance(action_text)
    if anchor is not None:
        tx, _ty, _th, _sx, sy, sh = anchor
        pad_x = max(18, int(round(tx)))
        w = max(220, min(360, int(round(tx + max(tw, aw) + pad_x))))
        h = max(72, int(round(sy + sh + 12.0)))
        return QSize(w, h)
    w = max(220, min(360, max(tw, aw) + 40))
    return QSize(w, PILL_H)


def paint_collapsed_squircle(
    p: QPainter,
    rect: QRectF,
    rad: float,
    pal: theme.TabPalette,
    action_text: str,
    text_alpha: float = 1.0,
    anchor: tuple[float, float, float, float, float, float] | None = None,
    draw_fill: bool = True,
) -> None:
    """Shared painter keeping 'GB Playground' pixel-locked to the expanded header position."""
    path = QPainterPath()
    path.addRoundedRect(rect, rad, rad)

    if draw_fill:
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.00, pal.accent_start)
        grad.setColorAt(0.55, pal.accent_mid)
        grad.setColorAt(1.00, pal.accent_end)

        p.setPen(Qt.PenStyle.NoPen)
        p.fillPath(path, grad)

        # Subtle tactile inner edge highlight
        p.setPen(QPen(QColor(255, 255, 255, 65), 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    if text_alpha > 0.01:
        p.save()
        p.setClipPath(path)
        p.setOpacity(max(0.0, min(1.0, text_alpha)))

        if anchor is not None:
            tx, ty, th, sx, sy, sh = anchor
        else:
            tx, ty, th, sx, sy, sh = (20.0, 12.0, 34.0, 20.0, 46.0, 14.0)

        # Title: exact same 20pt Bold font, left-aligned, exact same QPainterPath baseline as IridescentTitleLabel!
        tf = QFont(theme.APP_FONT_FAMILY, 20, QFont.Weight.Bold)
        p.setFont(tf)
        tfm = p.fontMetrics()
        baseline_y = ty + (th + tfm.ascent() - tfm.descent()) * 0.5
        t_path = QPainterPath()
        t_path.setFillRule(Qt.FillRule.WindingFill)
        t_path.addText(tx, baseline_y, tf, "GB Playground")
        p.fillPath(t_path, PILL_TITLE_COLOR)

        # Last action line: exact same x/y and 8pt font as the build-date subtitle
        af = QFont(theme.APP_FONT_FAMILY, 8)
        p.setFont(af)
        afm = p.fontMetrics()
        max_aw = max(40, int(rect.right() - sx - 16.0))
        elided = afm.elidedText(action_text, Qt.TextElideMode.ElideRight, max_aw)
        p.setPen(PILL_ACTION_COLOR)
        p.drawText(QRectF(sx, sy, max_aw, sh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        p.restore()


class CollapsedPillWidget(QWidget):
    """Live collapsed filled-squircle pill: click to expand, drag to reposition."""

    expand_requested = pyqtSignal()

    def __init__(self, host: QMainWindow, palette: theme.TabPalette) -> None:
        super().__init__(host)
        self._host = host
        self._palette = palette
        self._action_text = "Ready"
        self._anchor: tuple[float, float, float, float, float, float] | None = None
        self._drag_origin: QPoint | None = None
        self._win_origin: QPoint | None = None
        self._moved = False
        self._armed = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()

    def set_armed(self, armed: bool) -> None:
        self._armed = armed

    def enterEvent(self, event) -> None:
        if self._armed and self.isVisible():
            self._armed = False
            self.expand_requested.emit()
        super().enterEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_origin is not None and self._win_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_origin
            if delta.manhattanLength() > 5:
                self._moved = True
            if self._moved:
                self._host.move(self._win_origin + delta)
            event.accept()
            return
        if self._armed and self.isVisible():
            self._armed = False
            self.expand_requested.emit()
        super().mouseMoveEvent(event)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        if self.isVisible():
            self.update()

    def set_anchor(self, anchor: tuple[float, float, float, float, float, float]) -> None:
        self._anchor = anchor

    def set_action_text(self, text: str) -> None:
        if text != self._action_text:
            self._action_text = text
            if self.isVisible():
                self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint()
            self._win_origin = self._host.frameGeometry().topLeft()
            self._moved = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_origin is not None and self._win_origin is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._drag_origin
            if delta.manhattanLength() > 5:
                self._moved = True
            if self._moved:
                self._host.move(self._win_origin + delta)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_click = not self._moved
            self._drag_origin = None
            self._win_origin = None
            if was_click:
                self.expand_requested.emit()
            event.accept()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        paint_collapsed_squircle(p, rect, PILL_RADIUS, self._palette, self._action_text, 1.0, self._anchor)


class LiquidCollapseOverlay(QWidget):
    """Liquid morph anchored at top-left between full window and filled GB Playground squircle."""

    collapse_finished = pyqtSignal()
    expand_finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot, palette: theme.TabPalette) -> None:
        super().__init__(root)
        self._root = root
        self._palette = palette
        self._action_text = "Ready"
        self._anchor: tuple[float, float, float, float, float, float] | None = None
        self._pill_size = QSize(236, PILL_H)
        self._mode = "collapse"  # "collapse" | "expand"
        self._progress = 0.0
        self._snapshot: QImage | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

        self._anim = QPropertyAnimation(self, b"morphProgress", self)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)  # offset liquid curves inside paintEvent
        self._anim.finished.connect(self._on_finished)

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette

    def set_anchor(self, anchor: tuple[float, float, float, float, float, float]) -> None:
        self._anchor = anchor

    def set_action_text(self, text: str) -> None:
        self._action_text = text

    @pyqtProperty(float)
    def morphProgress(self) -> float:
        return self._progress

    @morphProgress.setter
    def morphProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play_collapse(self, snapshot: QImage, pill_size: QSize, action_text: str) -> None:
        self._mode = "collapse"
        self._snapshot = snapshot
        self._pill_size = pill_size
        self._action_text = action_text
        self.setGeometry(self._root.rect())
        self._root.set_suppress_paint(True)
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self:
                child.setVisible(False)
        self._progress = 0.0
        self.show()
        self.raise_()
        if theme.prefers_reduced_motion():
            self._on_finished()
            return
        self._anim.stop()
        self._anim.setDuration(420)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def play_expand(self, snapshot: QImage, pill_size: QSize, action_text: str) -> None:
        self._mode = "expand"
        self._snapshot = snapshot
        self._pill_size = pill_size
        self._action_text = action_text
        self.setGeometry(self._root.rect())
        self._root.set_suppress_paint(True)
        for child in self._root.children():
            if isinstance(child, QWidget) and child is not self:
                child.setVisible(False)
        self._progress = 0.0
        self.show()
        self.raise_()
        if theme.prefers_reduced_motion():
            self._on_finished()
            return
        self._anim.stop()
        self._anim.setDuration(420)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self) -> None:
        self.hide()
        self._snapshot = None
        if self._mode == "collapse":
            self.collapse_finished.emit()
        else:
            self.expand_finished.emit()

    def paintEvent(self, _event) -> None:
        W, H = float(self.width()), float(self.height())
        pw, ph = float(self._pill_size.width()), float(self._pill_size.height())
        t = self._progress

        # Liquid offset curves: keep UI snapshot fully opaque inside clip while fill melts smoothly
        if self._mode == "collapse":
            kx = theme.ease_out_quint(t)
            ky = theme.ease_out_quart(t)
            w = W + (pw - W) * kx
            h = H + (ph - H) * ky
            wobble = math.sin(t * math.pi) * 5.0
            rad = 16.0 + (PILL_RADIUS - 16.0) * ky + wobble
            fill_alpha = theme.ease_out_cubic(min(1.0, t / 0.58))
            ui_alpha = 1.0 - min(1.0, max(0.0, (t - 0.35) / 0.40))
            text_alpha = max(0.0, min(1.0, (t - 0.25) / 0.50))
        else:
            kx = theme.ease_out_quint(t)
            ky = theme.ease_out_quart(t)
            w = pw + (W - pw) * kx
            h = ph + (H - ph) * ky
            wobble = math.sin(t * math.pi) * 4.0
            rad = PILL_RADIUS + (16.0 - PILL_RADIUS) * ky + wobble
            ui_alpha = 1.0
            fill_alpha = max(0.0, 1.0 - theme.ease_out_cubic(min(1.0, t / 0.65)))
            text_alpha = max(0.0, 1.0 - theme.ease_out_cubic(min(1.0, t / 0.30)))

        rect = QRectF(1.5, 1.5, max(20.0, w - 3.0), max(20.0, h - 3.0))
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # Base translucent snapshot clipped to liquid shape (zero hollow dip on expand)
        if ui_alpha > 0.01 and self._snapshot is not None:
            p.save()
            p.setClipPath(path)
            p.setOpacity(ui_alpha)
            p.drawImage(0, 0, self._snapshot)
            p.restore()

        # Solid active-palette squircle fill + stationary dark-gray title + black last action
        if fill_alpha > 0.01:
            p.save()
            p.setOpacity(fill_alpha)
            paint_collapsed_squircle(p, rect, rad, self._palette, self._action_text, 0.0, self._anchor, draw_fill=True)
            p.restore()
        # Crossfade only the title/action color directly in place at the exact header coordinates
        if text_alpha > 0.01:
            paint_collapsed_squircle(p, rect, rad, self._palette, self._action_text, text_alpha, self._anchor, draw_fill=False)


class SettingsPopover(QWidget):
    """Floating translucent settings card anchored under the header gear button."""

    opacity_changed = pyqtSignal(int)

    def __init__(self, palette: theme.TabPalette, initial_opacity: int = 84, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from PyQt6.QtWidgets import QSlider

        self._palette = palette
        self.setFixedSize(244, 112)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        # Header row: Settings + Reset link
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        self._title_lbl = QLabel("Settings", self)
        self._title_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 10, QFont.Weight.Bold))
        hdr.addWidget(self._title_lbl, stretch=1)

        self._reset_btn = QPushButton("Reset", self)
        self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_btn.setFixedHeight(20)
        self._reset_btn.setFont(QFont(theme.APP_FONT_FAMILY, 8, QFont.Weight.DemiBold))
        self._reset_btn.clicked.connect(lambda: self.slider.setValue(84))
        hdr.addWidget(self._reset_btn)
        lay.addLayout(hdr)

        # Label + live percentage readout
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        self._lbl = QLabel("Window Transparency", self)
        self._lbl.setFont(QFont(theme.APP_FONT_FAMILY, 9))
        row.addWidget(self._lbl, stretch=1)

        self._val_lbl = QLabel(f"{initial_opacity}%", self)
        self._val_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 9, QFont.Weight.Bold))
        row.addWidget(self._val_lbl)
        lay.addLayout(row)

        # Opacity slider (35% .. 100%, default 84%)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(35, 100)
        self.slider.setValue(max(35, min(100, initial_opacity)))
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.valueChanged.connect(self._on_val)
        lay.addWidget(self.slider)

        self.set_palette(palette)

    def _on_val(self, val: int) -> None:
        self._val_lbl.setText(f"{val}%")
        self.opacity_changed.emit(int(val))

    def set_value_silent(self, val: int) -> None:
        val = max(35, min(100, int(val)))
        self.slider.blockSignals(True)
        self.slider.setValue(val)
        self.slider.blockSignals(False)
        self._val_lbl.setText(f"{val}%")

    def value(self) -> int:
        return int(self.slider.value())

    def set_palette(self, palette: theme.TabPalette) -> None:
        self._palette = palette
        acc = palette.accent_mid.name()
        acc_hi = palette.accent_end.name()
        sc = palette.subtitle_color.name()
        self._title_lbl.setStyleSheet(f"color: {acc_hi}; background: transparent;")
        self._lbl.setStyleSheet("color: #dbe8e2; background: transparent;")
        self._val_lbl.setStyleSheet(f"color: {acc_hi}; background: transparent;")
        self._reset_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: rgba(255, 255, 255, 12);
                color: {sc};
                border: 1px solid {palette.track_border.name()};
                border-radius: 6px;
                padding: 0 8px;
            }}
            QPushButton:hover {{
                background: rgba({palette.accent_start.red()}, {palette.accent_start.green()}, {palette.accent_start.blue()}, 48);
                color: #ffffff;
                border-color: {acc};
            }}
            """
        )
        self.slider.setStyleSheet(
            f"""
            QSlider::groove:horizontal {{
                height: 6px;
                background: rgba(255, 255, 255, 24);
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {palette.accent_start.name()}, stop:1 {acc_hi});
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                width: 16px;
                height: 16px;
                margin: -5px 0;
                border-radius: 8px;
                background: #f8fafc;
                border: 2px solid {acc};
            }}
            QSlider::handle:horizontal:hover {{
                background: {acc_hi};
            }}
            """
        )
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        bg = QColor(self._palette.bg_root)
        bg.setAlpha(252)
        p.setPen(QPen(self._palette.accent_mid, 1.2))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 13.0, 13.0)


class GBPlaygroundWindow(QMainWindow):
    """Unified borderless window hosting Omni Prep (Blue), PromptDrop (Amber), and Topaz Quick (Green)."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("GB Playground")
        if ICON_ICO.is_file():
            self.setWindowIcon(QIcon(str(ICON_ICO)))
        elif ICON_SVG.is_file():
            self.setWindowIcon(QIcon(str(ICON_SVG)))

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setMinimumSize(QSize(560, 620))
        self.resize(780, 820)

        self._resize_margin = 8
        self._corner_margin = 14
        self._resize_cursor_active = False
        self._launch_played = False
        self._closing_anim_active = False
        self._allow_immediate_close = False
        self._collapsed = False
        self._collapse_morphing = False
        self._expanded_size = QSize(780, 820)
        self._expanded_min_size = QSize(560, 620)
        self._last_action = "Omni Prep · Ready"
        self._was_running: dict[str, bool] = {}
        self._last_activity = time.monotonic()
        self._unfocused_since: float | None = None
        self._drawer_open = False
        self._drawer_animating = False
        self._base_width = 780
        self._window_opacity_pct = 84
        self.tools: list[EmbeddedTool] = []

        self._drawer_anim = QVariantAnimation(self)
        self._drawer_anim.setEasingCurve(QEasingCurve.Type.OutQuint)
        self._drawer_anim.valueChanged.connect(self._on_drawer_anim_step)
        self._drawer_anim.finished.connect(self._on_drawer_anim_done)

        self._idle_check_timer = QTimer(self)
        self._idle_check_timer.setInterval(400)
        self._idle_check_timer.timeout.connect(self._check_idle_collapse)

        self._current_palette: theme.TabPalette = theme.PALETTES[0]
        self._pal_from: theme.TabPalette = theme.PALETTES[0]
        self._pal_to: theme.TabPalette = theme.PALETTES[0]
        self._pal_anim = QVariantAnimation(self)
        self._pal_anim.setDuration(theme.anim_duration(TAB_ANIM_MS))
        self._pal_anim.setEasingCurve(QEasingCurve.Type.OutQuint)
        self._pal_anim.valueChanged.connect(self._on_palette_step)

        self._build_ui()
        self._setup_shortcuts()
        self._restore_window_state()

        # Install resize + idle-activity filter AFTER embedded apps are loaded
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(250)
        self._status_timer.timeout.connect(self._sync_tab_statuses)
        self._status_timer.start()
        self._idle_check_timer.start()

    def _build_ui(self) -> None:
        self.root = DotsBackgroundRoot(self._current_palette, self)
        self.setCentralWidget(self.root)

        root_h = QHBoxLayout(self.root)
        root_h.setContentsMargins(0, 0, 0, 0)
        root_h.setSpacing(0)

        self.left_panel = QWidget(self.root)
        self.left_panel.setStyleSheet("background: transparent;")
        main = QVBoxLayout(self.left_panel)
        main.setContentsMargins(18, 12, 6, 16)
        main.setSpacing(10)

        # 1. Unified iridescent header
        self.header = DraggableHeader(
            self,
            title="GB Playground",
            subtitle=f"Unified Studio · build {BUILD_DATE}",
            palette=self._current_palette,
        )
        main.addWidget(self.header)

        # 2. Load real embedded tools: Omni Prep (Blue) | Upscaler (Green) | PromptDrop (Amber)
        self.tools = [
            load_omni_tool(self),
            load_topaz_tool(self),
            load_prompt_tool(self),
        ]

        # 3. 3-way fluid pill switcher
        self.tool_switch = ToolSwitch([t.label for t in self.tools], self._current_palette, self.left_panel)
        self.tool_switch.index_changed.connect(self._on_tab_changed)
        main.addWidget(self.tool_switch)

        # 4. Fluid stacked tool container (slide from top + fade)
        self.stack = FluidStackedContainer(self.left_panel)
        for tool in self.tools:
            self.stack.addWidget(tool.window)
        main.addWidget(self.stack, stretch=1)

        # 5. Subtle hint bar
        self.footer_lbl = QLabel("Ctrl+1 Omni Prep   ·   Ctrl+2 Upscaler   ·   Ctrl+3 PromptDrop   ·   Ctrl+T Tracker")
        self.footer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.footer_lbl.setFont(QFont(theme.APP_FONT_FAMILY, 8))
        main.addWidget(self.footer_lbl)

        root_h.addWidget(self.left_panel, stretch=1)

        # Right-edge vertical handle + collapsible Live Video Tracker drawer
        upscaler_enabled = bool(getattr(self.tools[1].window, "drop_zone", None) and self.tools[1].window.drop_zone.isEnabled())
        self.tracker_handle = TrackerEdgeHandle(self._current_palette, self.root)
        self.tracker_handle.open_requested.connect(lambda: self.set_tracker_open(True))
        self.tracker_handle.toggle_requested.connect(self.toggle_tracker_drawer)
        root_h.addWidget(self.tracker_handle)

        # Keep tracker_drawer fixed at DRAWER_WIDTH inside a clipping container (zero internal reflow!)
        self.tracker_clip = QWidget(self.root)
        self.tracker_clip.setStyleSheet("background: transparent;")
        self.tracker_clip.setFixedWidth(0)
        self.tracker_clip.hide()

        self.tracker_drawer = LiveVideoTrackerDrawer(
            self._current_palette,
            upscaler_enabled=upscaler_enabled,
            parent=self.tracker_clip,
        )
        self.tracker_drawer.setFixedWidth(DRAWER_WIDTH)
        self.tracker_drawer.send_prep.connect(self._on_tracker_send_prep)
        self.tracker_drawer.send_rev.connect(self._on_tracker_send_rev)
        self.tracker_drawer.send_upscale.connect(self._on_tracker_send_upscale)
        self.tracker_drawer.new_files_detected.connect(lambda _n: self.tracker_handle.mark_unread())
        root_h.addWidget(self.tracker_clip)

        # 6. Signature overlays + auto-collapse squircle pill + settings popover
        self.settings_popover = SettingsPopover(self._current_palette, self._window_opacity_pct, self.root)
        self.settings_popover.opacity_changed.connect(self._on_opacity_changed)
        self.header.settings_btn.clicked.connect(self.toggle_settings_popover)

        self.launch_overlay = LaunchMorphOverlay(self.root, self._current_palette)
        self.close_overlay = CloseMorphOverlay(self.root, self._current_palette)
        self.close_overlay.finished.connect(self._finalize_close)
        self.collapse_overlay = LiquidCollapseOverlay(self.root, self._current_palette)
        self.collapse_overlay.collapse_finished.connect(self._on_collapse_morph_done)
        self.collapse_overlay.expand_finished.connect(self._on_expand_morph_done)
        self.collapsed_pill = CollapsedPillWidget(self.root, self._current_palette)
        self.collapsed_pill.expand_requested.connect(self.expand_from_pill)

        self._apply_palette_widgets(self._current_palette)
        self.stack.setCurrentIndexInstant(0)
        self.header.set_subtitle(f"{self.tools[0].subtitle}  ·  build {BUILD_DATE}")

    def _setup_shortcuts(self) -> None:
        for i in range(len(self.tools)):
            sc = QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self)
            sc.activated.connect(lambda idx=i: self.tool_switch.set_index(idx))
        sc_tr = QShortcut(QKeySequence("Ctrl+T"), self)
        sc_tr.activated.connect(self.toggle_tracker_drawer)

    def _apply_palette_widgets(self, pal: theme.TabPalette) -> None:
        self._current_palette = pal
        self.root.set_palette(pal)
        self.header.set_palette(pal)
        self.tool_switch.set_palette(pal)
        self.launch_overlay.set_palette(pal)
        self.close_overlay.set_palette(pal)
        self.collapse_overlay.set_palette(pal)
        self.collapsed_pill.set_palette(pal)
        if hasattr(self, "tracker_handle"):
            self.tracker_handle.set_palette(pal)
        if hasattr(self, "tracker_drawer"):
            self.tracker_drawer.set_palette(pal)
        if hasattr(self, "settings_popover"):
            self.settings_popover.set_palette(pal)
        fc = pal.footer_color
        self.footer_lbl.setStyleSheet(
            f"color: rgba({fc.red()}, {fc.green()}, {fc.blue()}, {fc.alpha()}); background: transparent;"
        )

    # ---- Live Video Tracker fluid right-edge drawer ----
    def toggle_tracker_drawer(self) -> None:
        self.set_tracker_open(not self._drawer_open)

    def set_tracker_open(self, opened: bool, instant: bool = False) -> None:
        if self._collapsed or self._collapse_morphing or self._closing_anim_active:
            return
        if opened == self._drawer_open and not self._drawer_animating:
            return
        self._touch_activity()
        # Capture base width cleanly before starting a fresh open/close cycle
        if not self._drawer_animating:
            if opened:
                self._base_width = max(self._expanded_min_size.width(), self.width())
            else:
                self._base_width = max(self._expanded_min_size.width(), self.width() - self.tracker_clip.width())
        self._drawer_open = opened
        self.tracker_handle.set_drawer_open(opened)

        cur_w = self.tracker_clip.width() if self.tracker_clip.isVisible() else 0
        target_w = DRAWER_WIDTH if opened else 0

        if opened:
            self.tracker_drawer.setFixedWidth(DRAWER_WIDTH)
            self.tracker_drawer.setGeometry(0, 0, DRAWER_WIDTH, self.root.height())
            self.tracker_clip.show()
            self.tracker_drawer.show()
            self.tracker_drawer.poll_now()
            # Keep window inside right edge of monitor when expanding
            tl = self.frameGeometry().topLeft()
            scr = QApplication.screenAt(tl) or QApplication.primaryScreen()
            if scr is not None:
                ag = scr.availableGeometry()
                final_right = tl.x() + self._base_width + DRAWER_WIDTH
                if final_right > ag.right():
                    self.move(max(ag.left(), ag.right() - (self._base_width + DRAWER_WIDTH)), tl.y())

        self._drawer_anim.stop()
        if instant or theme.prefers_reduced_motion():
            self._drawer_animating = False
            self.tracker_clip.setFixedWidth(target_w)
            self.tracker_drawer.setGeometry(0, 0, DRAWER_WIDTH, self.root.height())
            if not opened:
                self.tracker_clip.hide()
            self.resize(self._base_width + target_w, self.height())
            return

        self._drawer_animating = True
        self._drawer_anim.setDuration(theme.anim_duration(340 if opened else 280))
        self._drawer_anim.setStartValue(float(cur_w))
        self._drawer_anim.setEndValue(float(target_w))
        self._drawer_anim.start()

    def _on_drawer_anim_step(self, val: object) -> None:
        dw = max(0, int(round(float(val))))  # type: ignore[arg-type]
        self.tracker_clip.setFixedWidth(dw)
        self.tracker_drawer.setGeometry(0, 0, DRAWER_WIDTH, self.root.height())
        self.resize(self._base_width + dw, self.height())

    def _on_drawer_anim_done(self) -> None:
        self._drawer_animating = False
        if not self._drawer_open:
            self.tracker_clip.setFixedWidth(0)
            self.tracker_clip.hide()
            self.resize(self._base_width, self.height())
        else:
            self.tracker_clip.setFixedWidth(DRAWER_WIDTH)
            self.tracker_drawer.setGeometry(0, 0, DRAWER_WIDTH, self.root.height())
            self.resize(self._base_width + DRAWER_WIDTH, self.height())

    def _on_tracker_send_prep(self, path: Path) -> None:
        self._touch_activity()
        omni_win = self.tools[0].window
        self.tool_switch.set_index(0)
        ms = getattr(omni_win, "mode_switch", None)
        if ms is not None and hasattr(ms, "set_mode"):
            ms.set_mode(0)
        if hasattr(omni_win, "_load_video"):
            omni_win._load_video("prep", path)
        self._set_last_action(f"Prep · {path.name}")

    def _on_tracker_send_rev(self, path: Path) -> None:
        self._touch_activity()
        omni_win = self.tools[0].window
        self.tool_switch.set_index(0)
        ms = getattr(omni_win, "mode_switch", None)
        if ms is not None and hasattr(ms, "set_mode"):
            ms.set_mode(1)
        if hasattr(omni_win, "_load_video"):
            omni_win._load_video("rev", path)
        self._set_last_action(f"Rev · {path.name}")

    def _on_tracker_send_upscale(self, path: Path) -> None:
        self._touch_activity()
        up_win = self.tools[1].window
        if not (getattr(up_win, "drop_zone", None) and up_win.drop_zone.isEnabled()):
            return
        self.tool_switch.set_index(1)
        if hasattr(up_win, "_add_files"):
            up_win._add_files([path])
        self._set_last_action(f"Upscale · {path.name}")

    def _on_palette_step(self, val: object) -> None:
        t = float(val)  # type: ignore[arg-type]
        self._apply_palette_widgets(theme.lerp_palette(self._pal_from, self._pal_to, t))

    def _animate_to_palette(self, idx: int, instant: bool = False) -> None:
        target = theme.PALETTES[max(0, min(len(theme.PALETTES) - 1, idx))]
        self._pal_anim.stop()
        if instant or theme.prefers_reduced_motion():
            self._apply_palette_widgets(target)
            return
        self._pal_from = self._current_palette
        self._pal_to = target
        self._pal_anim.setStartValue(0.0)
        self._pal_anim.setEndValue(1.0)
        self._pal_anim.start()

    def _touch_activity(self) -> None:
        self._last_activity = time.monotonic()
        self._unfocused_since = None

    def _on_tab_changed(self, idx: int) -> None:
        if 0 <= idx < len(self.tools):
            self._touch_activity()
            self.header.set_subtitle(f"{self.tools[idx].subtitle}  ·  build {BUILD_DATE}")
            self._set_last_action(f"{self.tools[idx].label} · Active")
            self._animate_to_palette(idx, instant=False)
            self.stack.transition_to(idx)

    def _set_last_action(self, text: str) -> None:
        self._last_action = text
        self.collapsed_pill.set_action_text(text)
        self.collapse_overlay.set_action_text(text)

    def _current_action_line(self) -> str:
        # Active background progress always takes priority in the collapsed pill
        for t in self.tools:
            active, pct = t.get_progress()
            if active:
                return f"{t.label} · {pct}%"
        return self._last_action

    def _sync_tab_statuses(self) -> None:
        statuses = [t.get_progress() for t in self.tools]
        self.tool_switch.set_statuses(statuses)
        active_text = None
        for t, (active, pct) in zip(self.tools, statuses):
            prev = self._was_running.get(t.key, False)
            self._was_running[t.key] = active
            if active and active_text is None:
                active_text = f"{t.label} · {pct}%"
            elif prev and not active:
                self._set_last_action(f"{t.label} · Done")
        if active_text is not None:
            self.collapsed_pill.set_action_text(active_text)
            self.collapse_overlay.set_action_text(active_text)
        else:
            self.collapsed_pill.set_action_text(self._last_action)
            self.collapse_overlay.set_action_text(self._last_action)

    # ---- Auto-collapse (5s unfocused) & liquid squircle morph ----
    def _is_prompt_pinned(self) -> bool:
        for t in self.tools:
            if t.key == "prompt":
                return bool(getattr(t.window, "_is_pinned", False))
        return False

    def _check_idle_collapse(self) -> None:
        """Auto-collapse 5s after losing focus, ONLY while cursor is outside the app window."""
        if (
            self._closing_anim_active
            or not self._launch_played
            or self._collapsed
            or self._collapse_morphing
            or self.isMinimized()
            or not self.isVisible()
        ):
            self._unfocused_since = None
            return
        from PyQt6.QtGui import QCursor

        if QApplication.activeModalWidget() is not None or self.isActiveWindow() or self.frameGeometry().contains(QCursor.pos()):
            self._unfocused_since = None
            return
        now = time.monotonic()
        if self._unfocused_since is None:
            self._unfocused_since = now
            return
        if (now - self._unfocused_since) * 1000.0 >= COLLAPSE_DELAY_MS:
            self._unfocused_since = None
            self.collapse_to_pill()

    def collapse_to_pill(self) -> None:
        if self._collapsed or self._collapse_morphing or self._closing_anim_active:
            return
        self._collapse_morphing = True
        self._set_resize_cursor(None)
        self._expanded_size = QSize(self.width(), self.height())
        action_line = self._current_action_line()
        anchor = compute_title_anchor(self.header, self.root)
        self._cached_anchor = anchor
        pill_size = compute_pill_size(action_line, anchor)
        self.collapsed_pill.set_anchor(anchor)
        self.collapse_overlay.set_anchor(anchor)
        self.collapsed_pill.set_action_text(action_line)
        snap = render_translucent_snapshot(self.root)
        self._cached_expanded_snap = snap
        self._collapsed_pill_size = pill_size
        self.collapse_overlay.play_collapse(snap, pill_size, action_line)

    def _on_collapse_morph_done(self) -> None:
        self._collapse_morphing = False
        self._collapsed = True
        pill_size = getattr(self, "_collapsed_pill_size", compute_pill_size(self._current_action_line()))
        self.setMinimumSize(pill_size)
        self.resize(pill_size)
        self.collapsed_pill.setGeometry(self.root.rect())
        # Prevent ping-pong reopen if cursor was already resting motionless on the pill area
        from PyQt6.QtGui import QCursor

        cursor_on_pill = self.frameGeometry().contains(QCursor.pos())
        self.collapsed_pill.set_armed(not cursor_on_pill)
        self.collapsed_pill.show()
        self.collapsed_pill.raise_()
        if cursor_on_pill:
            # Arm once cursor leaves OR user moves mouse inside after 600ms
            QTimer.singleShot(600, lambda: self.collapsed_pill.set_armed(True) if self._collapsed else None)
        theme.set_window_topmost(self, True)

    def expand_from_pill(self) -> None:
        if not self._collapsed or self._collapse_morphing or self._closing_anim_active:
            return
        self._touch_activity()
        self._collapse_morphing = True
        self._collapsed = False
        action_line = self._current_action_line()
        pill_size = QSize(self.width(), self.height())

        # Restore full expanded bounds clamped to screen so window never spills off-monitor
        target_w = max(self._expanded_min_size.width(), self._expanded_size.width())
        target_h = max(self._expanded_min_size.height(), self._expanded_size.height())
        tl = self.frameGeometry().topLeft()
        scr = QApplication.screenAt(tl) or QApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            nx = min(max(tl.x(), ag.left()), max(ag.left(), ag.right() - target_w))
            ny = min(max(tl.y(), ag.top()), max(ag.top(), ag.bottom() - target_h))
            self.move(nx, ny)

        self.root.set_suppress_paint(True)
        self.collapsed_pill.set_armed(False)
        self.collapsed_pill.hide()
        self.setMinimumSize(self._expanded_min_size)
        self.resize(target_w, target_h)
        self.root.setGeometry(0, 0, target_w, target_h)

        # Reuse cached snapshot captured at collapse so zero un-suppressed live frame ever flashes
        anchor = getattr(self, "_cached_anchor", None)
        if anchor is not None:
            self.collapse_overlay.set_anchor(anchor)
        snap = getattr(self, "_cached_expanded_snap", None)
        if snap is None or snap.isNull() or abs(snap.width() / (snap.devicePixelRatio() or 1.0) - target_w) > 2:
            self.root.layout().activate()
            self._root_restore_children(visible=True)
            self.root.set_suppress_paint(False)
            snap = render_translucent_snapshot(self.root)
        self.collapse_overlay.play_expand(snap, pill_size, action_line)

    # ---- Settings popover (Window Transparency) ----
    def _position_settings_popover(self) -> None:
        if not hasattr(self, "settings_popover"):
            return
        btn_br = self.header.settings_btn.mapTo(self.root, QPoint(self.header.settings_btn.width(), self.header.settings_btn.height()))
        px = max(12, btn_br.x() - self.settings_popover.width() + 24)
        py = btn_br.y() + 6
        self.settings_popover.move(px, py)
        self.settings_popover.raise_()

    def toggle_settings_popover(self) -> None:
        self._touch_activity()
        if self.settings_popover.isVisible():
            self.settings_popover.hide()
        else:
            self._position_settings_popover()
            self.settings_popover.show()
            self.settings_popover.raise_()

    def _on_opacity_changed(self, pct: int) -> None:
        self._touch_activity()
        self._window_opacity_pct = max(35, min(100, int(pct)))
        self.root.set_bg_opacity(self._window_opacity_pct)
        self._save_window_state()

    def _root_restore_children(self, visible: bool) -> None:
        skip = (self.launch_overlay, self.close_overlay, self.collapse_overlay, self.collapsed_pill, self.settings_popover)
        for child in self.root.children():
            if isinstance(child, QWidget) and child not in skip:
                if child is getattr(self, "tracker_clip", None) and visible and not self._drawer_open:
                    child.setVisible(False)
                    continue
                child.setVisible(visible)
        if not visible and hasattr(self, "settings_popover"):
            self.settings_popover.hide()

    def _on_expand_morph_done(self) -> None:
        self._collapse_morphing = False
        self._cached_expanded_snap = None
        self._touch_activity()
        self.root.set_suppress_paint(False)
        self._root_restore_children(visible=True)
        self.collapsed_pill.hide()
        if not self._is_prompt_pinned():
            theme.set_window_topmost(self, False)
        self.raise_()
        self.activateWindow()

    def _active_tool(self) -> EmbeddedTool | None:
        idx = self.stack.currentIndex()
        if 0 <= idx < len(self.tools):
            return self.tools[idx]
        return None

    # ---- Seamless launch (no pre-show window flash) ----
    def show_with_morph(self) -> None:
        self._launch_played = True
        # Force layout polish & geometry so offscreen snapshot matches exact final size
        self.root.setGeometry(0, 0, self.width(), self.height())
        self.root.layout().activate()
        self.stack.setGeometry(self.stack.geometry())
        self.launch_overlay.arm_before_show()
        self.show()
        self.launch_overlay.start_morph()

    # ---- Drag & Drop routing to active tool ----
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        tool = self._active_tool()
        if tool is not None:
            tool.window.dragEnterEvent(event)
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        tool = self._active_tool()
        if tool is not None:
            tool.window.dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        tool = self._active_tool()
        if tool is not None:
            tool.window.dropEvent(event)

    # ---- Frameless edge resize ----
    def _resize_edges_at(self, local_pt: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        w, h = self.width(), self.height()
        x, y = local_pt.x(), local_pt.y()
        m = self._resize_margin
        c = self._corner_margin
        if x < 0 or y < 0 or x > w or y > h:
            return edges
        if x <= m or (x <= c and (y <= m or y >= h - m)):
            edges |= Qt.Edge.LeftEdge
        elif x >= w - m or (x >= w - c and (y <= m or y >= h - m)):
            edges |= Qt.Edge.RightEdge
        if y <= m or (y <= c and (x <= m or x >= w - m)):
            edges |= Qt.Edge.TopEdge
        elif y >= h - m or (y >= h - c and (x <= m or x >= w - m)):
            edges |= Qt.Edge.BottomEdge
        return edges

    def _cursor_for_edges(self, edges: Qt.Edge):
        if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def _set_resize_cursor(self, shape) -> None:
        if shape is None:
            if self._resize_cursor_active:
                QApplication.restoreOverrideCursor()
                self._resize_cursor_active = False
            return
        if self._resize_cursor_active:
            QApplication.changeOverrideCursor(shape)
        else:
            QApplication.setOverrideCursor(shape)
            self._resize_cursor_active = True

    def _root_restore_on_launch(self) -> None:
        self.collapsed_pill.hide()
        self.collapse_overlay.hide()

    def eventFilter(self, obj, event) -> bool:
        if self._closing_anim_active or not isinstance(obj, QWidget):
            return False
        if obj is not self and not self.isAncestorOf(obj):
            return False
        etype = event.type()
        # Reset 5-second idle timer on any real user action inside GB Playground
        if etype in (
            QEvent.Type.MouseMove,
            QEvent.Type.HoverMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.Wheel,
            QEvent.Type.KeyPress,
            QEvent.Type.DragEnter,
            QEvent.Type.Drop,
        ):
            self._touch_activity()
        # Dismiss settings popover on click outside it (or Escape)
        if hasattr(self, "settings_popover") and self.settings_popover.isVisible():
            if etype == QEvent.Type.KeyPress and hasattr(event, "key") and event.key() == Qt.Key.Key_Escape:
                self.settings_popover.hide()
                return True
            if etype == QEvent.Type.MouseButtonPress:
                if (
                    obj is not self.settings_popover
                    and not self.settings_popover.isAncestorOf(obj)
                    and obj is not self.header.settings_btn
                ):
                    self.settings_popover.hide()
        if self._collapsed or self._collapse_morphing or self.isMaximized():
            return False
        if etype not in (QEvent.Type.MouseMove, QEvent.Type.HoverMove, QEvent.Type.MouseButtonPress):
            return False
        if hasattr(event, "globalPosition"):
            gpt = event.globalPosition().toPoint()
        else:
            return False
        edges = self._resize_edges_at(self.mapFromGlobal(gpt))
        if etype in (QEvent.Type.MouseMove, QEvent.Type.HoverMove):
            if hasattr(event, "buttons") and event.buttons() != Qt.MouseButton.NoButton:
                return False
            self._set_resize_cursor(self._cursor_for_edges(edges))
            return False
        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton and edges:
            self._set_resize_cursor(None)
            handle = self.windowHandle()
            if handle is not None and handle.startSystemResize(edges):
                return True
        return False

    # ---- State persistence ----
    def _restore_window_state(self) -> None:
        if not STATE_FILE.is_file():
            return
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        try:
            w = max(self.minimumWidth(), int(data.get("w", self.width())))
            h = max(self.minimumHeight(), int(data.get("h", self.height())))
            self.resize(w, h)
        except Exception:
            pass
        if "x" in data and "y" in data:
            try:
                sx, sy = int(data["x"]), int(data["y"])
                rect = QRectF(float(sx), float(sy), float(self.width()), float(self.height())).toRect()
                if any(scr.availableGeometry().intersects(rect) for scr in QApplication.screens()):
                    self.move(sx, sy)
            except Exception:
                pass
        tab_idx = data.get("tab", 0)
        if isinstance(tab_idx, int) and 0 <= tab_idx < len(self.tools):
            self.tool_switch.set_index(tab_idx, emit_signal=False, instant=True)
            self.stack.setCurrentIndexInstant(tab_idx)
            self.header.set_subtitle(f"{self.tools[tab_idx].subtitle}  ·  build {BUILD_DATE}")
            self._set_last_action(f"{self.tools[tab_idx].label} · Active")
            self._animate_to_palette(tab_idx, instant=True)

        # Remember base expanded width (without transient drawer width)
        self._base_width = max(self._expanded_min_size.width(), self.width())
        saved_op = data.get("opacity", 84)
        if isinstance(saved_op, (int, float)):
            self._window_opacity_pct = max(35, min(100, int(saved_op)))
            self.root.set_bg_opacity(self._window_opacity_pct)
            if hasattr(self, "settings_popover"):
                self.settings_popover.set_value_silent(self._window_opacity_pct)

    def _save_window_state(self) -> None:
        if self.isMinimized():
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            pos = self.frameGeometry().topLeft()
            if self._collapsed or self._collapse_morphing:
                save_w = self._base_width
                save_h = self._expanded_size.height()
            else:
                drawer_extra = self.tracker_clip.width() if (hasattr(self, "tracker_clip") and self.tracker_clip.isVisible()) else 0
                save_w = max(self._expanded_min_size.width(), self.width() - drawer_extra)
                save_h = self.height()
            STATE_FILE.write_text(
                json.dumps({
                    "x": int(pos.x()),
                    "y": int(pos.y()),
                    "w": int(save_w),
                    "h": int(save_h),
                    "tab": int(self.stack.currentIndex()),
                    "opacity": int(self._window_opacity_pct),
                }),
                encoding="utf-8",
            )
        except OSError:
            pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "tracker_clip") and hasattr(self, "tracker_drawer"):
            self.tracker_drawer.setGeometry(0, 0, DRAWER_WIDTH, self.root.height())
        if hasattr(self, "settings_popover") and self.settings_popover.isVisible():
            self._position_settings_popover()
        if hasattr(self, "launch_overlay"):
            self.launch_overlay.setGeometry(self.root.rect())
        if hasattr(self, "close_overlay"):
            self.close_overlay.setGeometry(self.root.rect())
        if hasattr(self, "collapse_overlay") and not self._collapse_morphing:
            self.collapse_overlay.setGeometry(self.root.rect())
        if hasattr(self, "collapsed_pill") and self._collapsed:
            self.collapsed_pill.setGeometry(self.root.rect())

    def closeEvent(self, event) -> None:
        if self._allow_immediate_close:
            super().closeEvent(event)
            return
        if self._closing_anim_active:
            event.ignore()
            return
        event.ignore()
        self._closing_anim_active = True
        self._idle_check_timer.stop()
        self._set_resize_cursor(None)
        self._status_timer.stop()
        self._save_window_state()
        theme.set_window_topmost(self, False)
        if hasattr(self, "tracker_drawer"):
            self.tracker_drawer.shutdown()
        for tool in self.tools:
            tool.shutdown()
        self.close_overlay.play()

    def _finalize_close(self) -> None:
        self._allow_immediate_close = True
        self.close()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("GB Playground")
    font_family = theme.load_app_font(FONTS_DIR)
    app.setFont(QFont(font_family, 10))
    win = GBPlaygroundWindow()
    win.show_with_morph()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
