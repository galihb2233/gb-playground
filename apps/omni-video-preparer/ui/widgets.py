"""Reusable borderless-app-ui PyQt6 widgets with CorridorKey theme support."""

from __future__ import annotations

import ctypes
import math
import random
import sys
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QConicalGradient,
    QFont,
    QFontDatabase,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .theme import THEME_ORDER, THEMES, ThemeManager, ThemePalette, qcolor_rgba

APP_FONT = "Google Sans"


def load_app_font(app: QApplication, fonts_dir: Path) -> str:
    """Load bundled Google Sans TTF weights from fonts/ and set as default app font."""
    global APP_FONT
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


def set_window_topmost(window: QWidget, topmost: bool) -> None:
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
            0,
            0,
            0,
            0,
            flags,
        )
    except Exception:
        pass


class DotsBackgroundRoot(QWidget):
    """Frameless rounded window root (~80% opacity) with twinkling dots fade-in and orbiting stroke."""

    def __init__(self, theme_mgr: ThemeManager):
        super().__init__()
        self._tm = theme_mgr
        self._spacing = 20
        self._border_angle = 0.0
        self._dots: dict[tuple[int, int], list[float]] = {}
        self._dots_fade = 1.0
        self._suppress_paint = False
        self._reduced = prefers_reduced_motion()
        self._palette_colors: list[QColor] = []
        self._sync_theme(theme_mgr.palette)
        theme_mgr.theme_changed.connect(self._sync_theme)

        self._dots_fade_anim = QPropertyAnimation(self, b"dotsFade", self)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        if not self._reduced:
            self._timer.start()

    @pyqtProperty(float)
    def dotsFade(self) -> float:
        return self._dots_fade

    @dotsFade.setter
    def dotsFade(self, val: float) -> None:
        self._dots_fade = max(0.0, min(1.0, float(val)))
        self.update()

    def start_dots_fade_in(self, ms: int = 560) -> None:
        dur = anim_duration(ms)
        if dur == 0:
            self._dots_fade = 1.0
            self.update()
            return
        self._dots_fade_anim.stop()
        self._dots_fade_anim.setDuration(dur)
        self._dots_fade_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._dots_fade_anim.setStartValue(self._dots_fade)
        self._dots_fade_anim.setEndValue(1.0)
        self._dots_fade_anim.start()

    def _sync_theme(self, pal: ThemePalette) -> None:
        self._palette_colors = [QColor(c) for c in pal.dot_palette]
        self.update()

    def _tick(self) -> None:
        self._border_angle = (self._border_angle + 1.8) % 360.0
        if self._dots_fade <= 0.01 or self._suppress_paint:
            if not self._suppress_paint:
                self.update()
            return

        cols = max(1, self.width() // self._spacing)
        rows = max(1, self.height() // self._spacing)

        if len(self._dots) < max(16, (cols * rows) // 16) and random.random() < 0.55:
            gx = random.randint(0, cols)
            gy = random.randint(0, rows)
            key = (gx, gy)
            if key not in self._dots:
                self._dots[key] = [
                    0.02,
                    1.0,
                    random.uniform(0.025, 0.055),
                    random.randrange(len(self._palette_colors)),
                ]

        expired = []
        for key, st in self._dots.items():
            st[0] += st[1] * st[2]
            if st[0] >= 1.0:
                st[0] = 1.0
                st[1] = -1.0
            elif st[0] <= 0.0:
                expired.append(key)

        for key in expired:
            del self._dots[key]

        self.update()

    def paintEvent(self, event) -> None:
        if self._suppress_paint:
            return
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, 15.0, 15.0)
        painter.setClipPath(clip_path)

        painter.fillRect(self.rect(), qcolor_rgba(pal.bg_rgba))

        if self._dots_fade > 0.005:
            base_dot = qcolor_rgba(pal.base_dot_rgba)
            base_dot.setAlpha(int(base_dot.alpha() * self._dots_fade))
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
                        alpha = lit[0] * self._dots_fade
                        c = QColor(self._palette_colors[int(lit[3]) % len(self._palette_colors)])
                        glow = QColor(c)
                        glow.setAlpha(int(alpha * 55))
                        painter.setBrush(glow)
                        painter.drawEllipse(QPointF(x, y), 4.2, 4.2)

                        c.setAlpha(int((90 + lit[0] * 165) * self._dots_fade))
                        painter.setBrush(c)
                        r = 1.3 + lit[0] * 0.9
                        painter.drawEllipse(QPointF(x, y), r, r)
                    else:
                        painter.setBrush(base_dot)
                        painter.drawEllipse(QPointF(x, y), 1.15, 1.15)

        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        c1 = QColor(pal.grad_0)
        c2 = QColor(pal.grad_1)
        c3 = QColor(pal.grad_2)
        c4 = QColor(pal.grad_3)

        aura_grad = QConicalGradient(rect.center(), self._border_angle)
        aura_grad.setColorAt(0.0, QColor(c1.red(), c1.green(), c1.blue(), 15))
        aura_grad.setColorAt(0.35, QColor(c2.red(), c2.green(), c2.blue(), 45))
        aura_grad.setColorAt(0.55, QColor(c3.red(), c3.green(), c3.blue(), 65))
        aura_grad.setColorAt(0.75, QColor(c4.red(), c4.green(), c4.blue(), 35))
        aura_grad.setColorAt(1.0, QColor(c1.red(), c1.green(), c1.blue(), 15))
        painter.setPen(QPen(aura_grad, 3.6))
        painter.drawPath(clip_path)

        stroke_grad = QConicalGradient(rect.center(), self._border_angle)
        stroke_grad.setColorAt(0.0, QColor(pal.border_dark))
        stroke_grad.setColorAt(0.25, c1)
        stroke_grad.setColorAt(0.45, c2)
        stroke_grad.setColorAt(0.60, c3)
        stroke_grad.setColorAt(0.78, c4)
        stroke_grad.setColorAt(1.0, QColor(pal.border_dark))
        painter.setPen(QPen(stroke_grad, 1.8))
        painter.drawPath(clip_path)


class IridescentTitleLabel(QWidget):
    """Large 20pt Bold title with a subtly animated multi-stop gradient (4500ms loop)."""

    def __init__(self, text: str, theme_mgr: ThemeManager):
        super().__init__()
        self._text = text
        self._tm = theme_mgr
        self._phase = 0.0
        self.setMinimumHeight(34)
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

        theme_mgr.theme_changed.connect(lambda _: self.update())

    def _on_tick(self, val: float) -> None:
        self._phase = val
        self.update()

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self._font)

        fm = painter.fontMetrics()
        w = max(160.0, float(fm.horizontalAdvance(self._text)))
        shift = self._phase * w * 2.0

        grad = QLinearGradient(-w + shift, 0.0, w + shift, float(self.height()))
        grad.setSpread(QLinearGradient.Spread.ReflectSpread)
        grad.setColorAt(0.0, QColor(pal.grad_0))
        grad.setColorAt(0.30, QColor(pal.grad_1))
        grad.setColorAt(0.58, QColor(pal.grad_2))
        grad.setColorAt(0.82, QColor(pal.grad_3))
        grad.setColorAt(1.0, QColor(pal.grad_0))

        painter.setPen(QPen(grad, 1.0))
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._text,
        )


class TitleBarButton(QPushButton):
    """Frameless window control button with 44x44px hit target and smooth hover/press spring."""

    def __init__(self, symbol: str, theme_mgr: ThemeManager, is_close: bool = False):
        super().__init__(symbol)
        self._tm = theme_mgr
        self.is_close = is_close
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._bg_alpha = 0.0
        self._scale = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_tick)
        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)
        theme_mgr.theme_changed.connect(lambda _: self.update())

    @pyqtProperty(float)
    def btnScale(self) -> float:
        return self._scale

    @btnScale.setter
    def btnScale(self, val: float) -> None:
        self._scale = val
        self.update()

    def _on_anim_tick(self, val: float) -> None:
        self._bg_alpha = val
        self.update()

    def _animate_bg(self, target: float, ms: int) -> None:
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

    def _animate_scale(self, target: float, ms: int, easing) -> None:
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

    def enterEvent(self, event) -> None:
        self._animate_bg(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate_bg(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._animate_scale(0.9, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._animate_scale(1.0, 180, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        if self._bg_alpha > 0.01:
            bg = QColor("#dc2626") if self.is_close else QColor(pal.hover_btn_hex)
            bg.setAlpha(int(self._bg_alpha * 235))
            path = QPainterPath()
            path.addRoundedRect(rect, 10.0, 10.0)
            painter.fillPath(path, bg)

        fg = QColor("#ffffff") if (self.is_close and self._bg_alpha > 0.5) else QColor(pal.muted_hex)
        if not self.is_close and self._bg_alpha > 0.5:
            fg = QColor(pal.text_hex)
        painter.setPen(fg)
        painter.setFont(QFont(APP_FONT, 12, QFont.Weight.Medium))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


def _make_swatch_icon(hex_color: str) -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
    p.setBrush(QColor(hex_color))
    p.drawEllipse(2, 2, 10, 10)
    p.end()
    return QIcon(pix)


class ThemePillButton(QPushButton):
    """CorridorKey-style theme selector pill with live swatch dot and 6-theme dropdown."""

    def __init__(self, theme_mgr: ThemeManager):
        super().__init__()
        self._tm = theme_mgr
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(36)
        self.setToolTip("Switch Studio Theme Palette")
        self.clicked.connect(self._show_menu)
        theme_mgr.theme_changed.connect(self._sync_style)
        self._sync_style(theme_mgr.palette)

    def _sync_style(self, pal: ThemePalette) -> None:
        self.setIcon(_make_swatch_icon(pal.swatch_hex))
        self.setText(f" {pal.name}  ▾")
        self.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {pal.surface_bg};
                color: {pal.text_hex};
                border: 1px solid {pal.border_hex};
                border-radius: 10px;
                padding: 0 12px;
                font-family: "{APP_FONT}";
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: {pal.hover_btn_hex};
                border-color: {pal.border_active_hex};
            }}
            """
        )

    def _show_menu(self) -> None:
        pal = self._tm.palette
        menu = QMenu(self)
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {pal.surface_bg};
                color: {pal.text_hex};
                border: 1px solid {pal.border_hex};
                border-radius: 10px;
                padding: 6px;
                font-family: "{APP_FONT}";
                font-size: 11px;
            }}
            QMenu::item {{
                padding: 7px 14px;
                border-radius: 6px;
            }}
            QMenu::item:selected {{
                background-color: {pal.hover_btn_hex};
                color: {pal.accent_light_hex};
            }}
            """
        )
        for key in THEME_ORDER:
            tp = THEMES[key]
            mark = "  ✓" if key == pal.key else ""
            act = QAction(_make_swatch_icon(tp.swatch_hex), f"{tp.name}{mark}", menu)
            act.triggered.connect(lambda _, k=key: self._tm.set_theme(k))
            menu.addAction(act)
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))


class DraggableHeader(QWidget):
    """Frameless titlebar with iridescent title, muted credit, theme pill, and min/close buttons."""

    def __init__(self, window: QMainWindow, theme_mgr: ThemeManager, title: str, subtitle: str):
        super().__init__(window)
        self._win = window
        self._tm = theme_mgr
        self._drag_pos = None
        self.setFixedHeight(62)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 0, 2)
        layout.setSpacing(6)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)

        self.title_label = IridescentTitleLabel(title, theme_mgr)
        title_col.addWidget(self.title_label)

        self.credit_label = QLabel(subtitle)
        self.credit_label.setFont(QFont(APP_FONT, 8))
        self.credit_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title_col.addWidget(self.credit_label)

        layout.addLayout(title_col, stretch=1)

        self.theme_btn = ThemePillButton(theme_mgr)
        layout.addWidget(self.theme_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.min_btn = TitleBarButton("—", theme_mgr, is_close=False)
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(window.showMinimized)
        layout.addWidget(self.min_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.close_btn = TitleBarButton("✕", theme_mgr, is_close=True)
        self.close_btn.setToolTip("Close")
        self.close_btn.clicked.connect(window.close)
        layout.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        theme_mgr.theme_changed.connect(self._sync_theme)
        self._sync_theme(theme_mgr.palette)

    def _sync_theme(self, pal: ThemePalette) -> None:
        self.credit_label.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class ModeSwitch(QWidget):
    """Full-width fluid pill switch (500ms InOutQuint) with mid-flight stretch."""

    mode_changed = pyqtSignal(int)

    def __init__(self, options: tuple[str, str], theme_mgr: ThemeManager):
        super().__init__()
        self._tm = theme_mgr
        self._options = options
        self._index = 0
        self._thumb_pos = 0.0
        self._hover_side = -1
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"thumbPos", self)
        theme_mgr.theme_changed.connect(lambda _: self.update())

    @pyqtProperty(float)
    def thumbPos(self) -> float:
        return self._thumb_pos

    @thumbPos.setter
    def thumbPos(self, val: float) -> None:
        self._thumb_pos = val
        self.update()

    def current_index(self) -> int:
        return self._index

    def set_index(self, idx: int) -> None:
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
        self.mode_changed.emit(self._index)

    def mouseMoveEvent(self, event) -> None:
        side = 0 if event.position().x() < self.width() * 0.5 else 1
        if side != self._hover_side:
            self._hover_side = side
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_side = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            clicked = 0 if event.position().x() < self.width() * 0.5 else 1
            self.set_index(clicked if clicked != self._index else 1 - self._index)
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        outer = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        outer_r = outer.height() * 0.5
        outer_path = QPainterPath()
        outer_path.addRoundedRect(outer, outer_r, outer_r)

        painter.fillPath(outer_path, qcolor_rgba(pal.surface_rgba))
        painter.setPen(QPen(QColor(pal.border_hex), 1.4))
        painter.drawPath(outer_path)

        pad = 4.0
        inner_h = outer.height() - pad * 2
        half_w = (outer.width() - pad * 2) * 0.5
        stretch = math.sin(math.pi * self._thumb_pos) * (half_w * 0.08)
        thumb_w = half_w + stretch
        thumb_x = outer.left() + pad + self._thumb_pos * half_w - stretch * 0.5
        thumb_rect = QRectF(thumb_x, outer.top() + pad, thumb_w, inner_h)

        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(thumb_rect, inner_h * 0.5, inner_h * 0.5)

        grad = QLinearGradient(thumb_rect.left(), thumb_rect.top(), thumb_rect.right(), thumb_rect.bottom())
        if self.isEnabled():
            grad.setColorAt(0.0, QColor(pal.grad_0))
            grad.setColorAt(0.55, QColor(pal.grad_1))
            grad.setColorAt(1.0, QColor(pal.grad_2))
        else:
            grad.setColorAt(0.0, QColor(pal.border_dark))
            grad.setColorAt(1.0, QColor(pal.border_hex))
        painter.fillPath(thumb_path, grad)

        muted_c = QColor(pal.muted_hex)
        active_c = QColor(pal.active_fg_hex)
        hover_c = QColor(pal.text_hex)

        painter.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
        for i, label in enumerate(self._options):
            slot = QRectF(outer.left() + pad + i * half_w, outer.top() + pad, half_w, inner_h)
            amt = max(0.0, min(1.0, 1.0 - abs(self._thumb_pos - i)))
            if not self.isEnabled():
                tc = QColor("#6b7280")
            elif amt < 0.2 and self._hover_side == i:
                tc = hover_c
            else:
                tc = QColor(
                    int(muted_c.red() + (active_c.red() - muted_c.red()) * amt),
                    int(muted_c.green() + (active_c.green() - muted_c.green()) * amt),
                    int(muted_c.blue() + (active_c.blue() - muted_c.blue()) * amt),
                )
            painter.setPen(tc)
            painter.drawText(slot, Qt.AlignmentFlag.AlignCenter, label)


class AnimatedStrokeRadio(QRadioButton):
    """Orbiting-stroke radio button (2600ms QConicalGradient loop when selected)."""

    def __init__(self, text: str, theme_mgr: ThemeManager):
        super().__init__(text)
        self._tm = theme_mgr
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(40)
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
        theme_mgr.theme_changed.connect(lambda _: self.update())

    @pyqtProperty(float)
    def radioScale(self) -> float:
        return self._scale

    @radioScale.setter
    def radioScale(self, val: float) -> None:
        self._scale = val
        self.update()

    def _on_orbit_tick(self, val: float) -> None:
        self._angle = val
        self.update()

    def _on_hover_tick(self, val: float) -> None:
        self._hover_t = val
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        if checked and not prefers_reduced_motion():
            if self._orbit_anim.state() != QVariantAnimation.State.Running:
                self._orbit_anim.start()
        else:
            self._orbit_anim.stop()
        self.update()

    def _animate_hover(self, target: float, ms: int) -> None:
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

    def _animate_scale(self, target: float, ms: int, easing) -> None:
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

    def enterEvent(self, event) -> None:
        self._animate_hover(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate_hover(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._animate_scale(0.965, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.isEnabled():
            self._animate_scale(1.0, 200, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 10.0, 10.0)

        bg = qcolor_rgba(pal.card_rgba) if self.isChecked() else qcolor_rgba(pal.surface_rgba)
        if self._hover_t > 0.01 and self.isEnabled():
            bg = QColor(
                min(255, int(bg.red() + self._hover_t * 10)),
                min(255, int(bg.green() + self._hover_t * 10)),
                min(255, int(bg.blue() + self._hover_t * 10)),
                bg.alpha(),
            )
        painter.fillPath(path, bg)

        if self.isChecked():
            c_aura = QColor(pal.grad_1)
            c_aura.setAlpha(45)
            painter.setPen(QPen(c_aura, 3.6))
            painter.drawPath(path)

            grad = QConicalGradient(rect.center(), self._angle)
            grad.setColorAt(0.0, QColor(pal.grad_0))
            grad.setColorAt(0.25, QColor(pal.grad_1))
            grad.setColorAt(0.5, QColor(pal.grad_2))
            grad.setColorAt(0.75, QColor(pal.grad_3))
            grad.setColorAt(1.0, QColor(pal.grad_0))
            painter.setPen(QPen(grad, 1.9))
            painter.drawPath(path)
        else:
            bc = QColor(pal.border_hex)
            if self._hover_t > 0.01 and self.isEnabled():
                bc = QColor(pal.border_active_hex)
                bc.setAlpha(int(120 + self._hover_t * 100))
            painter.setPen(QPen(bc, 1.2))
            painter.drawPath(path)

        text_color = (
            QColor("#52525b")
            if not self.isEnabled()
            else (QColor(pal.text_hex) if self.isChecked() else QColor(pal.muted_hex))
        )
        painter.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(self.text())
        dot_r = 4.0
        gap = 7.0
        total_w = dot_r * 2 + gap + tw
        start_x = cx - total_w * 0.5

        dot_center = QPointF(start_x + dot_r, cy)
        if self.isChecked():
            dot_grad = QLinearGradient(
                dot_center.x() - dot_r,
                dot_center.y() - dot_r,
                dot_center.x() + dot_r,
                dot_center.y() + dot_r,
            )
            dot_grad.setColorAt(0.0, QColor(pal.grad_1))
            dot_grad.setColorAt(1.0, QColor(pal.grad_2))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_grad)
            painter.drawEllipse(dot_center, dot_r, dot_r)
        else:
            painter.setPen(QPen(QColor(pal.muted_hex), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(dot_center, dot_r, dot_r)

        painter.setPen(text_color)
        text_rect = QRectF(start_x + dot_r * 2 + gap, rect.top(), tw + 4, rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())


class TactileActionButton(QPushButton):
    """Primary accent gradient button with 0.97 -> 1.0 OutBack press spring."""

    def __init__(self, text: str, theme_mgr: ThemeManager):
        super().__init__(text)
        self._tm = theme_mgr
        self.setFixedHeight(48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode = "idle"  # idle | running
        self._hover_t = 0.0
        self._scale = 1.0

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)
        self._scale_anim = QPropertyAnimation(self, b"btnScale", self)
        theme_mgr.theme_changed.connect(lambda _: self.update())

    @pyqtProperty(float)
    def btnScale(self) -> float:
        return self._scale

    @btnScale.setter
    def btnScale(self, val: float) -> None:
        self._scale = val
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    def _on_hover_tick(self, val: float) -> None:
        self._hover_t = val
        self.update()

    def _animate_hover(self, target: float, ms: int) -> None:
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

    def _animate_scale(self, target: float, ms: int, easing) -> None:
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

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._animate_hover(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate_hover(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._animate_scale(0.97, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.isEnabled():
            self._animate_scale(1.0, 200, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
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
            painter.fillPath(path, qcolor_rgba(pal.surface_rgba))
            painter.setPen(QPen(QColor(pal.border_hex), 1.0))
            painter.drawPath(path)
            painter.setPen(QColor("#52525b"))
            painter.setFont(QFont(APP_FONT, 11, QFont.Weight.DemiBold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
            return

        if self._mode == "running":
            c = QColor("#ef4444") if self._hover_t > 0.5 else QColor("#dc2626")
            painter.fillPath(path, c)
            painter.setPen(QColor("#ffffff"))
            painter.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
            return

        grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        if self._hover_t > 0.01:
            grad.setColorAt(0.0, QColor(pal.grad_1))
            grad.setColorAt(0.55, QColor(pal.grad_2))
            grad.setColorAt(1.0, QColor(pal.grad_3))
        else:
            grad.setColorAt(0.0, QColor(pal.grad_0))
            grad.setColorAt(0.55, QColor(pal.grad_1))
            grad.setColorAt(1.0, QColor(pal.grad_2))

        painter.fillPath(path, grad)
        painter.setPen(QColor(pal.active_fg_hex))
        painter.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class TimelineBar(QWidget):
    """Thin 6px rounded bar visualizing original/speed frames vs. bounce padding."""

    def __init__(self, theme_mgr: ThemeManager):
        super().__init__()
        self._tm = theme_mgr
        self._orig_ratio = 1.0
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme_mgr.theme_changed.connect(lambda _: self.update())

    def set_ratio(self, orig_ratio: float) -> None:
        self._orig_ratio = max(0.0, min(1.0, orig_ratio))
        self.update()

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, 3.0, 3.0)
        painter.setClipPath(clip)

        painter.fillRect(rect, QColor("#f59e0b"))
        orig_w = rect.width() * self._orig_ratio
        if orig_w > 0:
            painter.fillRect(QRectF(rect.left(), rect.top(), orig_w, rect.height()), QColor(pal.accent_hex))


class FullWindowDropOverlay(QWidget):
    """Full-window drag-and-drop overlay with smooth fade & invalid-drop shake."""

    def __init__(self, parent: QWidget, theme_mgr: ThemeManager):
        super().__init__(parent)
        self._tm = theme_mgr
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

        self.title_label = QLabel("Drop video(s) here")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setFont(QFont(APP_FONT, 20, QFont.Weight.DemiBold))

        self.sub_label = QLabel("")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_label.setFont(QFont(APP_FONT, 12))

        layout.addWidget(self.title_label)
        layout.addWidget(self.sub_label)
        self.hide()

    @pyqtProperty(float)
    def shakeOffset(self) -> float:
        return self._shake_x

    @shakeOffset.setter
    def shakeOffset(self, val: float) -> None:
        self._shake_x = val
        self.update()

    def show_drag(self, valid: bool, mode_label: str) -> None:
        pal = self._tm.palette
        self._valid = valid
        if valid:
            self.title_label.setText(f"Drop videos into {mode_label}")
            self.sub_label.setText("Supports .mp4, .mov, .mkv, .avi, .webm, or folders")
            self.title_label.setStyleSheet(f"color: {pal.text_hex}; background: transparent;")
            self.sub_label.setStyleSheet(f"color: {pal.accent_light_hex}; background: transparent;")
        else:
            self.title_label.setText("No supported videos found")
            self.sub_label.setText("Drop video files or folders containing videos")
            self.title_label.setStyleSheet("color: #fef2f2; background: transparent;")
            self.sub_label.setStyleSheet("color: #fca5a5; background: transparent;")

        if self.parentWidget() is not None:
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

    def hide_drag(self) -> None:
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

    def _on_fade_out_done(self) -> None:
        try:
            self._fade_anim.finished.disconnect(self._on_fade_out_done)
        except TypeError:
            pass
        if self._opacity.opacity() == 0.0:
            self.hide()

    def _trigger_shake(self) -> None:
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

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        bg = (
            QColor(pal.bg_rgba[0], pal.bg_rgba[1], pal.bg_rgba[2], 244)
            if self._valid
            else QColor(36, 13, 16, 244)
        )
        border = QColor(pal.accent_light_hex) if self._valid else QColor("#ef4444")

        outer = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        outer_path = QPainterPath()
        outer_path.addRoundedRect(outer, 16.0, 16.0)
        painter.fillPath(outer_path, bg)

        rect = QRectF(self.rect()).adjusted(14 + self._shake_x, 14, -14 + self._shake_x, -14)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        pen = QPen(border, 2.4, Qt.PenStyle.DashLine)
        pen.setDashPattern([8.0, 6.0])
        painter.setPen(pen)
        painter.drawPath(path)
