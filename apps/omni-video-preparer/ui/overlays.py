"""Signature borderless-app-ui motion choreography overlays (theme-reactive)."""

from __future__ import annotations

import math

from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .theme import ThemeManager, ThemePalette
from .widgets import (
    APP_FONT,
    DotsBackgroundRoot,
    anim_duration,
    ease_in_out_cubic,
    ease_in_out_quart,
    prefers_reduced_motion,
)


def capture_true_alpha_snapshot(root: QWidget) -> QImage:
    """Render window into ARGB32_Premultiplied QImage so 80% alpha & rounded corners stay exact."""
    dpr = float(root.devicePixelRatioF() or 1.0)
    img_w = max(1, int(round(root.width() * dpr)))
    img_h = max(1, int(round(root.height() * dpr)))
    snap = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
    snap.setDevicePixelRatio(dpr)
    snap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(snap)
    root.window().render(painter)
    painter.end()
    return snap


class LaunchMorphOverlay(QWidget):
    """3-stage launch morph (1080ms): circle -> horizontal pill -> hold -> alpha vertical window."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot, theme_mgr: ThemeManager):
        super().__init__(root)
        self._root = root
        self._tm = theme_mgr
        self._progress = 0.0
        self._ui_snapshot: QImage | None = None
        self._saved_children: list[QWidget] = []
        self._anim = QPropertyAnimation(self, b"morphProgress", self)
        self._anim.finished.connect(self._on_finished)
        self.hide()

    @pyqtProperty(float)
    def morphProgress(self) -> float:
        return self._progress

    @morphProgress.setter
    def morphProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play(self) -> None:
        if prefers_reduced_motion():
            self.finished.emit()
            return

        self.setGeometry(self._root.rect())
        if self._root.layout() is not None:
            self._root.layout().activate()

        # Keep dots hidden during snapshot & launch morph so they fade in softly after handoff
        self._root._dots_fade_anim.stop()
        self._root._dots.clear()
        self._root._dots_fade = 0.0

        self._ui_snapshot = capture_true_alpha_snapshot(self._root)

        self._saved_children = [
            child
            for child in self._root.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if child is not self and child.isVisible()
        ]
        for w in self._saved_children:
            w.hide()
        self._root._suppress_paint = True
        self._root.update()

        self._progress = 0.0
        self.raise_()
        self.show()

        self._anim.stop()
        self._anim.setDuration(1080)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def cancel_and_restore(self) -> None:
        self._anim.stop()
        self._restore_ui(fade_dots=False)
        self.hide()

    def _restore_ui(self, fade_dots: bool = True) -> None:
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

    def _on_finished(self) -> None:
        self._restore_ui(fade_dots=True)
        self.hide()
        self.finished.emit()

    def _shape_for_progress(self, p: float) -> tuple[QRectF, float, float]:
        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5
        base = 56.0
        full_w = max(base, w - 3.0)
        full_h = max(base, h - 3.0)

        if p < 0.14:
            t = ease_in_out_cubic(p / 0.14)
            d = 4.0 + (base - 4.0) * t
            return QRectF(cx - d * 0.5, cy - d * 0.5, d, d), d * 0.5, 0.0
        if p < 0.44:
            t = ease_in_out_quart((p - 0.14) / 0.30)
            cur_w = base + (full_w - base) * t
            return QRectF(cx - cur_w * 0.5, cy - base * 0.5, cur_w, base), base * 0.5, 0.0
        if p < 0.56:
            return QRectF(cx - full_w * 0.5, cy - base * 0.5, full_w, base), base * 0.5, 0.0
        if p < 0.88:
            t = ease_in_out_quart((p - 0.56) / 0.32)
            cur_h = base + (full_h - base) * t
            radius = (base * 0.5) + (15.0 - base * 0.5) * t
            return QRectF(cx - full_w * 0.5, cy - cur_h * 0.5, full_w, cur_h), radius, t
        return QRectF(cx - full_w * 0.5, cy - full_h * 0.5, full_w, full_h), 15.0, 1.0

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        shape_rect, radius, ui_alpha = self._shape_for_progress(self._progress)
        shape_path = QPainterPath()
        shape_path.addRoundedRect(shape_rect, radius, radius)

        painter.save()
        painter.setClipPath(shape_path)

        if self._ui_snapshot is not None and ui_alpha > 0.001:
            painter.setOpacity(ui_alpha)
            painter.drawImage(self.rect(), self._ui_snapshot)
            painter.setOpacity(1.0)

        fill_alpha = int((1.0 - ui_alpha) * 255)
        if fill_alpha > 0:
            grad = QLinearGradient(shape_rect.left(), shape_rect.top(), shape_rect.right(), shape_rect.bottom())
            c1, c2, c3 = QColor(pal.grad_0), QColor(pal.grad_1), QColor(pal.grad_2)
            for c in (c1, c2, c3):
                c.setAlpha(fill_alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.55, c2)
            grad.setColorAt(1.0, c3)
            painter.fillPath(shape_path, grad)

        painter.restore()

        rim = QColor(pal.grad_2)
        rim.setAlpha(int(60 + (1.0 - ui_alpha) * 140))
        painter.setPen(QPen(rim, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape_path)


class CloseMorphOverlay(QWidget):
    """Bouncy liquid close morph (780ms): window -> solid circle -> swell pop -> implode to zero."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot, theme_mgr: ThemeManager):
        super().__init__(root)
        self._root = root
        self._tm = theme_mgr
        self._progress = 0.0
        self._ui_snapshot: QImage | None = None
        self._anim = QPropertyAnimation(self, b"closeProgress", self)
        self._anim.finished.connect(self._on_finished)
        self.hide()

    @pyqtProperty(float)
    def closeProgress(self) -> float:
        return self._progress

    @closeProgress.setter
    def closeProgress(self, val: float) -> None:
        self._progress = max(0.0, min(1.0, float(val)))
        self.update()

    def play(self) -> None:
        if prefers_reduced_motion():
            self.finished.emit()
            return

        self.setGeometry(self._root.rect())
        self._ui_snapshot = capture_true_alpha_snapshot(self._root)

        for child in self._root.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if child is not self and child.isVisible():
                child.hide()
        self._root._suppress_paint = True
        self._root.update()

        self._progress = 0.0
        self.raise_()
        self.show()

        self._anim.stop()
        self._anim.setDuration(780)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self) -> None:
        self._ui_snapshot = None
        self.hide()
        self.finished.emit()

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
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
            raw_t = (p - 0.44) / 0.24
            bounce = ease_in_out_cubic(raw_t) + math.sin(raw_t * math.pi) * 0.14
            d = base_d + (swell_d - base_d) * bounce
            wobble = math.sin(raw_t * math.pi * 2.0) * 0.07 * (1.0 - raw_t * 0.4)
            cur_w = d * (1.0 + wobble)
            cur_h = d * (1.0 - wobble)
            radius = min(cur_w, cur_h) * 0.5
            ui_alpha = 0.0
            shape_rect = QRectF(cx - cur_w * 0.5, cy - cur_h * 0.5, cur_w, cur_h)
        else:
            raw_t = (p - 0.68) / 0.32
            implode = ease_in_out_quart(raw_t)
            d = max(0.0, swell_d * (1.0 - implode))
            stretch = math.sin(raw_t * math.pi) * 0.06
            cur_w = d * (1.0 - stretch)
            cur_h = d * (1.0 + stretch)
            radius = min(cur_w, cur_h) * 0.5
            ui_alpha = 0.0
            overall_alpha = 1.0 - ease_in_out_cubic(max(0.0, (raw_t - 0.35) / 0.65))
            ripple_r = (swell_d * 0.5) + raw_t * 42.0
            ripple_alpha = int((1.0 - raw_t) * 120)
            shape_rect = QRectF(cx - cur_w * 0.5, cy - cur_h * 0.5, cur_w, cur_h)

        if ripple_alpha > 1:
            rc = QColor(pal.grad_2)
            rc.setAlpha(ripple_alpha)
            painter.setPen(QPen(rc, 2.0))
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
            c1, c2, c3 = QColor(pal.grad_0), QColor(pal.grad_1), QColor(pal.grad_2)
            for c in (c1, c2, c3):
                c.setAlpha(fill_alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.55, c2)
            grad.setColorAt(1.0, c3)
            painter.fillPath(shape_path, grad)

        painter.restore()

        rim = QColor(pal.grad_2)
        rim.setAlpha(int((60 + (1.0 - ui_alpha) * 140) * overall_alpha))
        painter.setPen(QPen(rim, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape_path)


class RenderingOverlay(QWidget):
    """Hybrid vector-title + radial-circle task takeover overlay with topmost completion state."""

    cancel_requested = pyqtSignal()
    ok_requested = pyqtSignal()
    minimize_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent: QWidget, window: QMainWindow, theme_mgr: ThemeManager):
        super().__init__(parent)
        self._win = window
        self._tm = theme_mgr
        self._drag_pos = None
        self._phase = 0.0
        self._pct = 0
        self._done_mode = False
        self._tone = "running"  # running | success | error
        self._action_verb = "Preparing"
        self._reduced = prefers_reduced_motion()

        self._reveal = 0.0
        self._title_path = QPainterPath()
        self._content_snapshot = None

        self._reveal_anim = QPropertyAnimation(self, b"revealProgress", self)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._on_tick)

        self._setup_ui()
        theme_mgr.theme_changed.connect(lambda _: self._apply_tone_styles())
        self.hide()

    @pyqtProperty(float)
    def revealProgress(self) -> float:
        return self._reveal

    @revealProgress.setter
    def revealProgress(self, val: float) -> None:
        self._reveal = max(0.0, min(1.0, float(val)))
        is_full = self._reveal >= 0.999
        if is_full:
            if not self._content.isVisible():
                self._content.show()
            self._content_snapshot = None
        else:
            if self._content.isVisible():
                self._content.hide()
        if hasattr(self._win, "header") and hasattr(self._win.header, "title_label"):
            self._win.header.title_label.setVisible(self._reveal < 0.26)
        self.update()

    def _capture_content_snapshot(self) -> None:
        if self.width() <= 0 or self.height() <= 0:
            self._content_snapshot = None
            return
        self._content.setGeometry(self.rect())
        if self._content.layout() is not None:
            self._content.layout().activate()
        self._content_snapshot = self._content.grab()

    def _build_title_vector(self) -> None:
        try:
            title = self._win.header.title_label
            title_font = getattr(title, "_font", title.font())
            title_text = getattr(title, "_text", "OMNI PREPARER")
            fm = QFontMetrics(title_font, title)
            top_left = title.mapTo(self.parentWidget(), QPointF(0.0, 0.0).toPoint())
            baseline_x = float(top_left.x())
            baseline_y = float(top_left.y()) + (title.height() + fm.ascent() - fm.descent()) * 0.5

            path = QPainterPath()
            path.setFillRule(Qt.FillRule.WindingFill)
            path.addText(QPointF(baseline_x, baseline_y), title_font, title_text)
            path = path.simplified()
            path.setFillRule(Qt.FillRule.WindingFill)
            self._title_path = path
        except Exception:
            self._title_path = QPainterPath()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._content = QWidget(self)
        self._content.setStyleSheet("background: transparent;")
        outer.addWidget(self._content)

        lay = QVBoxLayout(self._content)
        lay.setContentsMargins(20, 12, 20, 22)
        lay.setSpacing(12)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self.meta_pill = QLabel("")
        self.meta_pill.setFont(QFont(APP_FONT, 10, QFont.Weight.DemiBold))
        self.meta_pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top_bar.addWidget(self.meta_pill)
        top_bar.addStretch(1)

        self.min_btn = QPushButton("—")
        self.min_btn.setFixedSize(44, 44)
        self.min_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.min_btn.clicked.connect(self.minimize_requested.emit)
        top_bar.addWidget(self.min_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(44, 44)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_requested.emit)
        top_bar.addWidget(self.close_btn)
        lay.addLayout(top_bar)

        lay.addStretch(1)

        self.hero_label = QLabel("Preparing 0%")
        self.hero_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_label.setFont(QFont(APP_FONT, 34, QFont.Weight.Bold))
        self.hero_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self.hero_label)

        self.sub_status = QLabel("Initializing…")
        self.sub_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_status.setWordWrap(True)
        self.sub_status.setFont(QFont(APP_FONT, 11, QFont.Weight.Medium))
        self.sub_status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self.sub_status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(48, 8, 48, 0)
        bar_row.addWidget(self.bar)
        lay.addLayout(bar_row)

        lay.addStretch(1)

        self.action_btn = QPushButton("Cancel")
        self.action_btn.setFixedHeight(46)
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
        self.action_btn.clicked.connect(self._on_action_clicked)
        lay.addWidget(self.action_btn)

        self._apply_tone_styles()

    def _on_action_clicked(self) -> None:
        if self._done_mode:
            self.ok_requested.emit()
        else:
            self.cancel_requested.emit()

    def _apply_tone_styles(self) -> None:
        pal = self._tm.palette
        if self._tone == "error":
            fg = "#2a0808"
            fg_sub = "#450a0a"
            pill_bg = "rgba(42, 8, 8, 36)"
            done_text = "#fecaca"
        else:
            fg = pal.active_fg_hex
            fg_sub = pal.active_fg_hex
            c = QColor(fg)
            pill_bg = f"rgba({c.red()}, {c.green()}, {c.blue()}, 36)"
            done_text = pal.grad_2

        self.meta_pill.setStyleSheet(
            f"QLabel {{ background-color: {pill_bg}; color: {fg}; border: 1px solid {pill_bg}; "
            f"border-radius: 10px; padding: 6px 12px; }}"
        )
        self.min_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {fg}; border: none; border-radius: 10px; font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {pill_bg}; }}"
        )
        self.close_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {fg}; border: none; border-radius: 10px; font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: #dc2626; color: #ffffff; }}"
        )
        self.hero_label.setStyleSheet(f"color: {fg}; background: transparent;")
        self.sub_status.setStyleSheet(f"color: {fg_sub}; background: transparent;")
        self.bar.setStyleSheet(
            f"QProgressBar {{ background-color: {pill_bg}; border-radius: 3px; border: none; }}"
            f"QProgressBar::chunk {{ background-color: {fg}; border-radius: 3px; }}"
        )

        if self._done_mode:
            self.action_btn.setStyleSheet(
                f"QPushButton {{ background-color: {fg}; color: {done_text}; border: none; border-radius: 12px; font-weight: 700; }}"
                f"QPushButton:hover {{ color: #ffffff; }}"
            )
        else:
            self.action_btn.setStyleSheet(
                f"QPushButton {{ background-color: {pill_bg}; color: {fg}; border: 1px solid {pill_bg}; border-radius: 12px; }}"
                f"QPushButton:hover {{ background-color: #dc2626; color: #ffffff; }}"
                f"QPushButton:disabled {{ opacity: 0.5; }}"
            )

    def _on_tick(self) -> None:
        self._phase = (self._phase + 0.014) % (2.0 * math.pi)
        self.update()

    def show_running(self, verb: str, meta_text: str, sub_text: str) -> None:
        self._action_verb = verb
        self._pct = 0
        self._done_mode = False
        self._tone = "running"
        self._apply_tone_styles()

        self.meta_pill.setText(meta_text)
        self.hero_label.setText(f"{verb} 0%")
        self.sub_status.setText(sub_text)
        self.bar.setRange(0, 0)
        self.action_btn.setText("Cancel")
        self.action_btn.setEnabled(True)

        if self.parentWidget() is not None:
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

    def set_progress(self, pct: int, sub_text: str) -> None:
        self._pct = pct
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 100)
        self.bar.setValue(pct)
        self.hero_label.setText(f"{self._action_verb} {pct}%")
        self.sub_status.setText(sub_text)

    def show_finished(self, tone: str, title: str, subtitle: str) -> None:
        self._done_mode = True
        self._tone = tone
        self._anim_timer.stop()
        self._apply_tone_styles()

        self.hero_label.setText(title)
        self.sub_status.setText(subtitle)
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if tone == "success" else self._pct)
        self.action_btn.setText("OK")
        self.action_btn.setEnabled(True)

        self._reveal_anim.stop()
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self._build_title_vector()
        if hasattr(self._win, "header") and hasattr(self._win.header, "title_label"):
            self._win.header.title_label.setVisible(False)
        self.revealProgress = 1.0
        self.raise_()
        self.show()
        self.action_btn.setFocus()
        self.update()

    def hide_overlay(self) -> None:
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
            if hasattr(self._win, "header") and hasattr(self._win.header, "title_label"):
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

    def _on_collapse_done(self) -> None:
        try:
            self._reveal_anim.finished.disconnect(self._on_collapse_done)
        except TypeError:
            pass
        if self._reveal <= 0.001:
            self._anim_timer.stop()
            self._content_snapshot = None
            if hasattr(self._win, "header") and hasattr(self._win.header, "title_label"):
                self._win.header.title_label.setVisible(True)
            self.hide()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        event.accept()

    def paintEvent(self, event) -> None:
        if self._reveal <= 0.001:
            return
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        window_path = QPainterPath()
        window_path.addRoundedRect(rect, 15.0, 15.0)

        shift = math.sin(self._phase) * (rect.width() * 0.25)
        grad = QLinearGradient(rect.left() + shift, rect.top(), rect.right() - shift, rect.bottom())
        if self._tone == "error":
            grad.setColorAt(0.0, QColor("#ef4444"))
            grad.setColorAt(0.5, QColor("#f87171"))
            grad.setColorAt(1.0, QColor("#fb923c"))
            border_c = QColor(254, 202, 202, 180)
            edge_glow = QColor(254, 226, 226, 200)
        else:
            grad.setColorAt(0.0, QColor(pal.grad_0))
            grad.setColorAt(0.5, QColor(pal.grad_1))
            grad.setColorAt(1.0, QColor(pal.grad_2))
            border_c = QColor(pal.grad_2)
            border_c.setAlpha(180)
            edge_glow = QColor(pal.grad_2)
            edge_glow.setAlpha(210)

        if self._reveal >= 0.999 or self._title_path.isEmpty():
            painter.fillPath(window_path, grad)
            painter.setPen(QPen(border_c, 1.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(window_path)
            return

        t = self._reveal
        wave_opacity = ease_in_out_cubic(min(1.0, t / 0.24))

        br = self._title_path.boundingRect()
        ox, oy = br.center().x(), br.center().y()
        max_dx = max(ox, rect.right() - ox)
        max_dy = max(oy, rect.bottom() - oy)
        max_radius = math.hypot(max_dx, max_dy) + 12.0

        circle_t = max(0.0, min(1.0, (t - 0.06) / 0.94))
        circle_r = max_radius * (circle_t ** 1.15)
        circle_path = QPainterPath()
        circle_path.addEllipse(QPointF(ox, oy), circle_r, circle_r)
        active_path = window_path.intersected(circle_path)

        painter.save()
        painter.setClipPath(window_path)

        veil_alpha = int(min(1.0, t / 0.50) * 115 * wave_opacity)
        if veil_alpha > 0:
            painter.fillPath(window_path, QColor(6, 12, 9, veil_alpha))

        painter.save()
        painter.setOpacity(wave_opacity)
        painter.fillPath(active_path, grad)

        if self._content_snapshot is not None and t > 0.42:
            content_alpha = ease_in_out_cubic(min(1.0, (t - 0.42) / 0.40))
            painter.save()
            painter.setClipPath(active_path, Qt.ClipOperation.IntersectClip)
            painter.setOpacity(content_alpha * wave_opacity)
            painter.drawPixmap(0, 0, self._content_snapshot)
            painter.restore()

        if 0.08 < t < 0.97:
            ring_alpha = int(math.sin(math.pi * circle_t) * 185 * wave_opacity)
            if ring_alpha > 0:
                glow_c = QColor(edge_glow)
                glow_c.setAlpha(ring_alpha)
                painter.setPen(QPen(glow_c, 2.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(circle_path)
        painter.restore()

        if not self._title_path.isEmpty() and t < 0.44:
            glyph_t = max(0.0, min(1.0, t / 0.44))
            glyph_scale = 1.0 + 1.15 * ease_in_out_cubic(glyph_t)
            glyph_alpha = (1.0 - ease_in_out_cubic(max(0.0, (t - 0.10) / 0.34))) * wave_opacity
            if glyph_alpha > 0.01:
                xf = QTransform()
                xf.translate(ox, oy)
                xf.scale(glyph_scale, glyph_scale)
                xf.translate(-ox, -oy)
                morphed = xf.map(self._title_path)
                morphed.setFillRule(Qt.FillRule.WindingFill)
                painter.save()
                painter.setOpacity(glyph_alpha)
                painter.fillPath(morphed, grad)
                painter.restore()

        painter.restore()
