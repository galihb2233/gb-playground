"""Minimalist PyQt6 desktop GUI for PromptDrop."""

from __future__ import annotations

import ctypes
import json
import math
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QConicalGradient,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontDatabase,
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
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from promptdrop.store import INBOX_EXTENSIONS, PromptItem, PromptStore


# Win32 topmost constants (avoids HWND recreation flicker on Windows)
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

# Palette (translucent layered emerald-dark matching borderless-app-ui)
BG_MAIN = "#0E1116"
BG_CARD = "rgba(16, 22, 19, 175)"
BG_CARD_LATEST = "rgba(17, 38, 29, 195)"
BG_INPUT = "rgba(14, 19, 16, 175)"
BG_BTN_DARK = "rgba(28, 37, 33, 185)"
BG_BTN_DARK_HOVER = "rgba(38, 52, 46, 220)"
BORDER_SUBTLE = "rgba(62, 82, 72, 140)"
BORDER_EMERALD = "#10B981"
ACCENT = "#10B981"
ACCENT_HOVER = "#059669"
ACCENT_COPIED = "#16A34A"
TEXT_PRIMARY = "#E6EDF3"
TEXT_MUTED = "#8B949E"
TEXT_SUBTLE = "#6E7681"
SOURCE_LABELS = {
    "cli": "CLI",
    "import": "TXT",
    "drop": "TXT",
    "inbox": "INBOX",
    "manual": "MANUAL",
}


def prefers_reduced_motion() -> bool:
    """Respect Windows 'Show animations in Windows' setting (and offscreen test mode)."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return True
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


def load_app_font_family() -> str:
    """Load bundled Google Sans TTFs if present, else fall back to Segoe UI."""
    fonts_dir = Path(__file__).resolve().parent / "fonts"
    loaded_family: str | None = None
    if fonts_dir.is_dir():
        for font_file in sorted(fonts_dir.glob("*.ttf")):
            font_id = QFontDatabase.addApplicationFont(str(font_file))
            if font_id >= 0 and loaded_family is None:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    loaded_family = families[0]
    return loaded_family or "Segoe UI"


def set_window_topmost(window: QWidget, topmost: bool) -> None:
    """Toggle Windows Always-on-Top without recreating the window handle."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
        insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            ctypes.c_void_p(insert_after),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception:
        pass


def format_timestamp(iso_str: str) -> tuple[str, str]:
    """Return (absolute_display, relative_age) for an ISO-8601 timestamp."""
    try:
        dt = datetime.fromisoformat(iso_str)
    except ValueError:
        return iso_str, ""

    abs_text = dt.strftime("%d %b %Y · %H:%M:%S")
    now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
    delta_sec = max(0, int((now - dt).total_seconds()))

    if delta_sec < 10:
        rel = "Just now"
    elif delta_sec < 60:
        rel = f"{delta_sec}s ago"
    elif delta_sec < 3600:
        rel = f"{delta_sec // 60}m ago"
    elif delta_sec < 86400:
        rel = f"{delta_sec // 3600}h ago"
    else:
        rel = f"{delta_sec // 86400}d ago"

    return abs_text, rel


def truncate_preview(text: str, max_lines: int, max_chars: int) -> tuple[str, bool]:
    """Truncate text for display while preserving full copyable text separately."""
    lines = text.splitlines()
    truncated = False

    if len(lines) > max_lines:
        preview = "\n".join(lines[:max_lines])
        truncated = True
    else:
        preview = text

    if len(preview) > max_chars:
        preview = preview[:max_chars].rstrip()
        truncated = True

    if truncated:
        preview = preview.rstrip() + "…"
    return preview, truncated


class NewPromptDialog(QDialog):
    """Compact modal dialog to add a prompt manually."""

    def __init__(self, parent: QWidget | None = None, font_family: str = "Segoe UI") -> None:
        super().__init__(parent)
        self.setWindowTitle("New Prompt")
        self.setModal(True)
        self.resize(520, 360)
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {BG_MAIN};
                color: {TEXT_PRIMARY};
                font-family: "{font_family}";
            }}
            QLabel {{
                color: {TEXT_MUTED};
                font-size: 12px;
                font-weight: 600;
            }}
            QLineEdit, QPlainTextEdit {{
                background-color: {BG_CARD};
                color: {TEXT_PRIMARY};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 13px;
            }}
            QLineEdit:focus, QPlainTextEdit:focus {{
                border: 1px solid {ACCENT};
            }}
            QPushButton {{
                border-radius: 8px;
                padding: 8px 16px;
                font-size: 13px;
                font-weight: 600;
            }}
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(10)

        title_lbl = QLabel("TITLE (OPTIONAL)")
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("e.g. Hero Shot Lighting Prompt")

        body_lbl = QLabel("PROMPT TEXT")
        self.body_input = QPlainTextEdit()
        self.body_input.setPlaceholderText("Paste or type your prompt here...")
        self.body_input.setStyleSheet(
            'QPlainTextEdit { font-family: "Consolas", monospace; font-size: 13px; }'
        )

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            f"QPushButton {{ background: {BG_BTN_DARK}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_SUBTLE}; }}"
            f"QPushButton:hover {{ background: {BG_BTN_DARK_HOVER}; }}"
        )
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Add Prompt")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(
            f"QPushButton {{ background: {ACCENT}; color: #062116; border: none; font-weight: 700; }}"
            f"QPushButton:hover {{ background: {ACCENT_HOVER}; color: #FFFFFF; }}"
        )
        save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)

        layout.addWidget(title_lbl)
        layout.addWidget(self.title_input)
        layout.addWidget(body_lbl)
        layout.addWidget(self.body_input, 1)
        layout.addLayout(btn_row)

    def _on_save(self) -> None:
        if not self.body_input.toPlainText().strip():
            self.body_input.setFocus()
            return
        self.accept()

    def values(self) -> tuple[str | None, str]:
        title = self.title_input.text().strip() or None
        content = self.body_input.toPlainText()
        return title, content


class DropOverlayWidget(QWidget):
    """Translucent overlay displayed while dragging files over the window."""

    def __init__(self, parent: QWidget, font_family: str = "Segoe UI") -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel("Drop .txt files here")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(
            f"""
            QLabel {{
                color: #ECFDF5;
                font-family: "{font_family}";
                font-size: 20px;
                font-weight: 700;
                background: rgba(16, 185, 129, 0.16);
                border: 2px dashed {ACCENT};
                border-radius: 14px;
                padding: 26px 40px;
            }}
            """
        )
        layout.addWidget(label)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(14, 17, 22, 185))
        pen = QPen(QColor(ACCENT), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(self.rect().adjusted(10, 10, -10, -10), 12, 12)


class FloatingCopiedToast(QWidget):
    """Floating 'Copied!' label that flies upward and fades out over 1 second."""

    def __init__(self, parent: QWidget, anchor_center_top: QPoint, font_family: str = "Segoe UI") -> None:
        super().__init__(parent)
        self._font_family = font_family
        self._opacity = 1.0
        self._text = "Copied!"

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.resize(96, 30)

        start_x = int(anchor_center_top.x() - self.width() / 2)
        start_y = int(anchor_center_top.y() - self.height() - 4)
        # Keep horizontally within parent window bounds
        start_x = max(8, min(start_x, parent.width() - self.width() - 8))
        self._start_pos = QPoint(start_x, start_y)
        self.move(self._start_pos)
        self.show()
        self.raise_()

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(1000)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_progress)
        self._anim.finished.connect(self.deleteLater)
        self._anim.start()

    def _on_progress(self, progress: float) -> None:
        p = float(progress)
        # Fly upward by 46px
        dy = -46.0 * p
        self.move(self._start_pos.x(), int(self._start_pos.y() + dy))
        # Stay crisp briefly (0 -> 0.22), then smoothly fade out to 0
        if p <= 0.22:
            self._opacity = 1.0
        else:
            fade_t = (p - 0.22) / 0.78
            self._opacity = max(0.0, 1.0 - fade_t)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._opacity <= 0.01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._opacity)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setBrush(QColor(13, 38, 29, 238))
        painter.setPen(QPen(QColor("#10B981"), 1.3))
        painter.drawRoundedRect(rect, 13.0, 13.0)

        font = QFont(self._font_family, 10)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#6EE7B7"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)


class VectorCopyButton(QPushButton):
    """Borderless transparent button rendering a large crisp vector copy icon."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._is_latest = False
        self._is_copied = False
        self._hovered = False
        self._pressed = False

        self.setFixedWidth(74)
        self.setMinimumHeight(82)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Copy full prompt text to clipboard")
        self.setFlat(True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")

    def set_latest(self, is_latest: bool) -> None:
        self._is_latest = is_latest
        self.update()

    def set_copied(self, is_copied: bool) -> None:
        self._is_copied = is_copied
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        scale = 0.90 if self._pressed else (1.07 if self._hovered else 1.0)
        painter.translate(cx, cy)
        painter.scale(scale, scale)

        if self._is_copied:
            color = QColor("#34D399")
            pen = QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            check = QPainterPath()
            check.moveTo(-12, 1)
            check.lineTo(-4, 10)
            check.lineTo(13, -10)
            painter.drawPath(check)
            return

        if self._is_latest:
            color = QColor("#34D399") if self._hovered else QColor("#10B981")
            fill_front = QColor(16, 185, 129, 34 if self._hovered else 18)
        else:
            color = QColor("#34D399") if self._hovered else QColor("#8B949E")
            fill_front = QColor(255, 255, 255, 16 if self._hovered else 0)

        pen = QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # Back sheet (L-shaped rounded outline so it doesn't cross behind front sheet)
        back_path = QPainterPath()
        back_path.moveTo(-14.5, 6.0)
        back_path.lineTo(-14.5, -13.0)
        back_path.quadTo(-14.5, -18.0, -9.5, -18.0)
        back_path.lineTo(6.5, -18.0)
        painter.drawPath(back_path)

        # Front sheet (rounded rectangle)
        front_rect = QRectF(-6.5, -10.0, 22.0, 28.0)
        painter.setBrush(fill_front)
        painter.drawRoundedRect(front_rect, 5.0, 5.0)

        # Subtle inner prompt lines inside the front sheet
        inner_pen = QPen(
            QColor(color.red(), color.green(), color.blue(), 195),
            2.0,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
        )
        painter.setPen(inner_pen)
        painter.drawLine(QPoint(-1, -1), QPoint(10, -1))
        painter.drawLine(QPoint(-1, 5), QPoint(8, 5))
        painter.drawLine(QPoint(-1, 11), QPoint(5, 11))


class PromptCardWidget(QFrame):
    """Single prompt entry card with metadata, preview, and big right-side Copy button."""

    delete_requested = pyqtSignal(int)
    copied = pyqtSignal(int)

    def __init__(
        self,
        item: PromptItem,
        is_latest: bool = False,
        font_family: str = "Segoe UI",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.is_latest = is_latest
        self._font_family = font_family
        self._expanded = False
        self._pulse_alpha = 0.0
        self._pulse_anim: QVariantAnimation | None = None

        self.setObjectName("PromptCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._reset_copy_timer = QTimer(self)
        self._reset_copy_timer.setSingleShot(True)
        self._reset_copy_timer.timeout.connect(self._reset_copy_button)

        self._build_ui()
        self.set_latest(is_latest)

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(16, 14, 14, 14)
        outer.setSpacing(14)

        # Left column: metadata + prompt text
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(8)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(8)

        self.latest_badge = QLabel("LATEST")
        self.latest_badge.setStyleSheet(
            f"""
            QLabel {{
                background-color: {ACCENT};
                color: #041F15;
                font-size: 10px;
                font-weight: 800;
                letter-spacing: 0.6px;
                padding: 2px 7px;
                border-radius: 5px;
            }}
            """
        )
        meta_row.addWidget(self.latest_badge)

        self.title_label = QLabel(self.item.title)
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.title_label.setStyleSheet(
            f"QLabel {{ color: {TEXT_PRIMARY}; font-size: 14px; font-weight: 700; }}"
        )
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.title_label.setWordWrap(True)
        meta_row.addWidget(self.title_label, 1)

        source_text = SOURCE_LABELS.get(self.item.source.lower(), self.item.source.upper())
        self.source_badge = QLabel(source_text)
        self.source_badge.setStyleSheet(
            f"""
            QLabel {{
                background-color: #202630;
                color: {TEXT_MUTED};
                border: 1px solid #303744;
                font-size: 10px;
                font-weight: 700;
                padding: 2px 6px;
                border-radius: 4px;
            }}
            """
        )
        meta_row.addWidget(self.source_badge)

        self.delete_button = QPushButton("✕")
        self.delete_button.setFixedSize(24, 24)
        self.delete_button.setToolTip(f"Delete prompt #{self.item.id}")
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                color: {TEXT_SUBTLE};
                border: none;
                border-radius: 5px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background: rgba(248, 113, 113, 0.16);
                color: #F87171;
            }}
            """
        )
        self.delete_button.clicked.connect(lambda: self.delete_requested.emit(self.item.id))
        meta_row.addWidget(self.delete_button)

        left.addLayout(meta_row)

        # Timestamp sub-row
        self.time_label = QLabel()
        self.time_label.setStyleSheet(
            f"QLabel {{ color: {TEXT_MUTED}; font-size: 11px; font-weight: 500; }}"
        )
        self.update_timestamp()
        left.addWidget(self.time_label)

        # Body content (Consolas monospace font)
        self.body_label = QLabel()
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body_label.setStyleSheet(
            f'QLabel {{ color: #D5DCE4; font-family: "Consolas", monospace; '
            f'font-size: 13px; line-height: 1.45; padding-top: 2px; }}'
        )
        left.addWidget(self.body_label)

        # Expand/collapse toggle button (hidden unless text exceeds preview limit)
        self.toggle_button = QPushButton("Show full")
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggle_button.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                color: {ACCENT};
                border: none;
                padding: 2px 0px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                color: #34D399;
                text-decoration: underline;
            }}
            """
        )
        self.toggle_button.clicked.connect(self._toggle_expand)
        left.addWidget(self.toggle_button)
        left.addStretch(1)

        outer.addLayout(left, 1)

        # Right column: transparent borderless vector Copy icon button
        self.copy_button = VectorCopyButton(self)
        self.copy_button.clicked.connect(self.copy_to_clipboard)
        outer.addWidget(self.copy_button)

        self._render_body()

    def _render_body(self) -> None:
        max_lines = 10 if self.is_latest else 3
        max_chars = 600 if self.is_latest else 220

        if self._expanded:
            self.body_label.setText(self.item.content)
            self.toggle_button.setText("Collapse")
            self.toggle_button.show()
        else:
            preview, is_truncated = truncate_preview(self.item.content, max_lines, max_chars)
            self.body_label.setText(preview)
            if is_truncated:
                self.toggle_button.setText("Show full")
                self.toggle_button.show()
            else:
                self.toggle_button.hide()

    def _toggle_expand(self) -> None:
        self._expanded = not self._expanded
        self._render_body()

    def update_timestamp(self) -> None:
        abs_text, rel_text = format_timestamp(self.item.created_at)
        suffix = f"  ({rel_text})" if rel_text else ""
        self.time_label.setText(f"#{self.item.id}  ·  {abs_text}{suffix}")

    def set_latest(self, is_latest: bool) -> None:
        self.is_latest = is_latest
        self.latest_badge.setVisible(is_latest)
        self._apply_card_style()
        if not self._reset_copy_timer.isActive():
            self._apply_copy_button_style(copied=False)
        self._render_body()

    def _apply_card_style(self, border_hex: str | None = None) -> None:
        if self.is_latest:
            bg = BG_CARD_LATEST
            border = border_hex or BORDER_EMERALD
            border_width = 2
        else:
            bg = BG_CARD
            border = border_hex or BORDER_SUBTLE
            border_width = 1

        self.setStyleSheet(
            f"""
            QFrame#PromptCard {{
                background-color: {bg};
                border: {border_width}px solid {border};
                border-radius: 12px;
            }}
            """
        )

    def _apply_copy_button_style(self, copied: bool) -> None:
        self.copy_button.set_latest(self.is_latest)
        self.copy_button.set_copied(copied)

    def _reset_copy_button(self) -> None:
        self._apply_copy_button_style(copied=False)

    def _spawn_copied_toast(self) -> None:
        host = self.window()
        if host is None:
            return
        anchor = self.copy_button.mapTo(host, QPoint(self.copy_button.width() // 2, 10))
        FloatingCopiedToast(host, anchor, font_family=self._font_family)

    def copy_to_clipboard(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.item.content)
        self._apply_copy_button_style(copied=True)
        self._spawn_copied_toast()
        self._reset_copy_timer.start(1000)
        self.copied.emit(self.item.id)

    def pulse_arrival(self) -> None:
        """Subtle 450ms emerald border glow animation when a new prompt arrives live."""
        if not self.is_latest:
            return
        if self._pulse_anim is not None:
            self._pulse_anim.stop()

        anim = QVariantAnimation(self)
        anim.setDuration(450)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _on_val(val: float) -> None:
            r = int(16 + (110 - 16) * val)
            g = int(185 + (231 - 185) * val)
            b = int(129 + (183 - 129) * val)
            self._apply_card_style(border_hex=f"rgb({r}, {g}, {b})")

        anim.valueChanged.connect(_on_val)
        anim.finished.connect(lambda: self._apply_card_style())
        anim.start()
        self._pulse_anim = anim


class DotsBackgroundRoot(QWidget):
    """Frameless rounded window root with twinkling dots grid and orbiting outer stroke."""

    def __init__(self) -> None:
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
    def dotsFade(self, val: float) -> None:
        self._dots_fade = max(0.0, min(1.0, float(val)))
        self.update()

    def start_dots_fade_in(self, ms: int = 560) -> None:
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

    def _tick(self) -> None:
        self._border_angle = (self._border_angle + 1.8) % 360.0
        cols = max(1, self.width() // self._spacing)
        rows = max(1, self.height() // self._spacing)

        if len(self._dots) < max(14, (cols * rows) // 16) and random.random() < 0.55:
            gx = random.randint(0, cols)
            gy = random.randint(0, rows)
            key = (gx, gy)
            if key not in self._dots:
                self._dots[key] = [
                    0.02,
                    1.0,
                    random.uniform(0.025, 0.055),
                    random.randrange(len(self._palette)),
                ]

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

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._suppress_paint:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, 15.0, 15.0)
        painter.setClipPath(clip_path)

        # ~80% opacity charcoal-emerald base
        painter.fillRect(self.rect(), QColor(9, 11, 10, 204))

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


class IridescentTitleLabel(QWidget):
    """Enlarged title with subtly animated emerald -> lime iridescent gradient."""

    def __init__(self, text: str = "PromptDrop", font_family: str = "Segoe UI") -> None:
        super().__init__()
        self._text = text
        self._phase = 0.0
        self.setMinimumHeight(34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._font = QFont(font_family, 20, QFont.Weight.Bold)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(4500)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_tick)
        if not prefers_reduced_motion():
            self._anim.start()

    def _on_tick(self, val: float) -> None:
        self._phase = val
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self._font)

        fm = painter.fontMetrics()
        w = max(140.0, float(fm.horizontalAdvance(self._text)))

        shift = self._phase * w * 2.0
        grad = QLinearGradient(-w + shift, 0.0, w + shift, float(self.height()))
        grad.setSpread(QLinearGradient.Spread.ReflectSpread)
        grad.setColorAt(0.0, QColor("#10b981"))
        grad.setColorAt(0.28, QColor("#4ade80"))
        grad.setColorAt(0.55, QColor("#bef264"))
        grad.setColorAt(0.8, QColor("#a3e635"))
        grad.setColorAt(1.0, QColor("#22c55e"))

        painter.setPen(QPen(grad, 1.0))
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._text,
        )


class TitleBarButton(QPushButton):
    """Interactive frameless window control button with 44x44px hit target."""

    def __init__(self, symbol: str, is_close: bool = False, font_family: str = "Segoe UI") -> None:
        super().__init__(symbol)
        self.is_close = is_close
        self._font_family = font_family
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

    def enterEvent(self, event) -> None:  # noqa: N802
        self._animate_bg(1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate_bg(0.0, 160)
        self._animate_scale(1.0, 150, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._animate_scale(0.9, 80, QEasingCurve.Type.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._animate_scale(1.0, 180, QEasingCurve.Type.OutBack)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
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
        painter.setFont(QFont(self._font_family, 12, QFont.Weight.Medium))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class DraggableHeader(QWidget):
    """Custom frameless titlebar with ONLY Minimize and Close controls."""

    def __init__(self, window: QMainWindow, font_family: str = "Segoe UI") -> None:
        super().__init__(window)
        self._win = window
        self._drag_pos = None
        self.setFixedHeight(60)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 0, 2)
        layout.setSpacing(6)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)

        self.title_label = IridescentTitleLabel("PromptDrop", font_family=font_family)
        title_col.addWidget(self.title_label)

        self.subtitle_label = QLabel("AI Prompt Inbox  ·  0 prompts")
        self.subtitle_label.setFont(QFont(font_family, 8))
        self.subtitle_label.setStyleSheet("color: #718078; background: transparent;")
        self.subtitle_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title_col.addWidget(self.subtitle_label)

        layout.addLayout(title_col, stretch=1)

        self.min_btn = TitleBarButton("—", is_close=False, font_family=font_family)
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(window.showMinimized)
        layout.addWidget(self.min_btn, alignment=Qt.AlignmentFlag.AlignTop)

        self.close_btn = TitleBarButton("✕", is_close=True, font_family=font_family)
        self.close_btn.setToolTip("Exit")
        self.close_btn.clicked.connect(window.close)
        layout.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignTop)

    def set_prompt_count(self, count: int) -> None:
        label = "prompt" if count == 1 else "prompts"
        self.subtitle_label.setText(f"AI Prompt Inbox  ·  {count} {label}")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class LaunchMorphOverlay(QWidget):
    """3-stage launch morph: circle -> horizontal pill -> hold -> vertical alpha window."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot) -> None:
        super().__init__(root)
        self._root = root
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

    def play(self, targets: list[QWidget]) -> None:
        if prefers_reduced_motion():
            self.finished.emit()
            return

        self.setGeometry(self._root.rect())
        if self._root.layout() is not None:
            self._root.layout().activate()
        self._root._dots_fade_anim.stop()
        self._root._dots.clear()
        self._root._dots_fade = 0.0

        # Preserve true alpha (QWidget.grab forces alpha=255!)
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
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def cancel_and_restore(self) -> None:
        self._anim.stop()
        self._root._suppress_paint = False
        for w in self._saved_children:
            w.show()
        self._saved_children.clear()
        self._ui_snapshot = None
        self._root._dots_fade = 1.0
        self._root.update()
        self.hide()

    def _on_finished(self) -> None:
        self._root._suppress_paint = False
        for w in self._saved_children:
            w.show()
        self._saved_children.clear()
        self._ui_snapshot = None
        self._root.start_dots_fade_in(560)
        self._root.update()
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
        elif p < 0.44:
            t = ease_in_out_quart((p - 0.14) / 0.30)
            cur_w = base + (full_w - base) * t
            return QRectF(cx - cur_w * 0.5, cy - base * 0.5, cur_w, base), base * 0.5, 0.0
        elif p < 0.56:
            return QRectF(cx - full_w * 0.5, cy - base * 0.5, full_w, base), base * 0.5, 0.0
        elif p < 0.88:
            t = ease_in_out_quart((p - 0.56) / 0.32)
            cur_h = base + (full_h - base) * t
            radius = (base * 0.5) + (15.0 - base * 0.5) * t
            return QRectF(cx - full_w * 0.5, cy - cur_h * 0.5, full_w, cur_h), radius, t
        else:
            return QRectF(cx - full_w * 0.5, cy - full_h * 0.5, full_w, full_h), 15.0, 1.0

    def paintEvent(self, event) -> None:  # noqa: N802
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
            grad = QLinearGradient(
                shape_rect.left(), shape_rect.top(), shape_rect.right(), shape_rect.bottom()
            )
            c1, c2, c3 = QColor("#10b981"), QColor("#22c55e"), QColor("#a3e635")
            for c in (c1, c2, c3):
                c.setAlpha(fill_alpha)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(0.55, c2)
            grad.setColorAt(1.0, c3)
            painter.fillPath(shape_path, grad)

        painter.restore()

        rim_alpha = int(60 + (1.0 - ui_alpha) * 140)
        painter.setPen(QPen(QColor(190, 242, 100, rim_alpha), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape_path)


class CloseMorphOverlay(QWidget):
    """Bouncy liquid close morph: window -> circle -> swell -> implode to zero."""

    finished = pyqtSignal()

    def __init__(self, root: DotsBackgroundRoot) -> None:
        super().__init__(root)
        self._root = root
        self._progress = 0.0
        self._ui_snapshot: QImage | None = None
        self._hidden_children: list[QWidget] = []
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
            child
            for child in self._root.findChildren(
                QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
            )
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
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_finished(self) -> None:
        self._ui_snapshot = None
        self.hide()
        self.finished.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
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
            grad = QLinearGradient(
                shape_rect.left(), shape_rect.top(), shape_rect.right(), shape_rect.bottom()
            )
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
    """Frameless translucent PromptDrop desktop window (borderless-app-ui)."""

    def __init__(self, store: PromptStore | None = None) -> None:
        super().__init__()
        self.store = store if store is not None else PromptStore()
        self._font_family = load_app_font_family()

        self._cards: list[PromptCardWidget] = []
        self._last_state: tuple[int, int] = (0, 0)
        self._last_focus_ts: float = 0.0
        self._is_pinned = False
        self._closing_done = False
        self._is_closing = False
        self._launch_played = False

        # Ingest anything already sitting in inbox on startup
        self.store.ingest_inbox()

        self.setWindowTitle("PromptDrop")
        icon_path = Path(__file__).resolve().parent / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(780, 700)
        self.setMinimumSize(QSize(440, 340))
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self._window_state_path = self.store.data_dir / "window_state.json"
        self._restore_window_geometry()
        self._resize_margin = 8
        self._corner_margin = 14
        self._resize_cursor_active = False

        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

        self._apply_global_style()
        self._build_ui()
        self._setup_shortcuts()
        self._setup_watchers()

        # Record initial notify timestamp so we don't self-trigger focus on startup
        notify = self.store.read_notify()
        if notify and notify.get("event") == "focus":
            try:
                self._last_focus_ts = float(notify.get("ts", 0.0))
            except (TypeError, ValueError):
                pass

        self.store.write_gui_heartbeat()
        self.refresh_from_store(scroll_to_top=True, highlight_new=False)

    def _apply_global_style(self) -> None:
        self.setStyleSheet(
            f"""
            QMainWindow {{
                background: transparent;
                color: {TEXT_PRIMARY};
                font-family: "{self._font_family}";
            }}
            QWidget {{
                font-family: "{self._font_family}";
            }}
            QScrollArea {{
                background: transparent;
                border: none;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 2px 2px 2px 0px;
            }}
            QScrollBar::handle:vertical {{
                background: rgba(74, 102, 88, 150);
                border-radius: 4px;
                min-height: 28px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: rgba(16, 185, 129, 200);
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            """
        )

    def _build_ui(self) -> None:
        self.root_widget = DotsBackgroundRoot()
        self.setCentralWidget(self.root_widget)

        root = QVBoxLayout(self.root_widget)
        root.setContentsMargins(18, 12, 18, 12)
        root.setSpacing(10)

        # Frameless integrated header with ONLY Minimize and Close buttons
        self.header = DraggableHeader(self, font_family=self._font_family)
        root.addWidget(self.header)

        # Compact toolbar row (search + actions)
        self.toolbar_widget = QWidget()
        self.toolbar_widget.setStyleSheet("background: transparent;")
        toolbar = QHBoxLayout(self.toolbar_widget)
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter prompts…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(120)
        self.search_input.setStyleSheet(
            f"""
            QLineEdit {{
                background-color: {BG_INPUT};
                color: {TEXT_PRIMARY};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
            }}
            QLineEdit:focus {{
                border: 1px solid {ACCENT};
            }}
            """
        )
        self.search_input.textChanged.connect(lambda _t: self.refresh_from_store())
        toolbar.addWidget(self.search_input, 1)

        btn_style = (
            f"QPushButton {{ background-color: {BG_BTN_DARK}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 6px 11px; "
            f"font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {BG_BTN_DARK_HOVER}; }}"
        )

        self.import_btn = QPushButton("+ Import .txt")
        self.import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_btn.setStyleSheet(
            f"QPushButton {{ background-color: {ACCENT}; color: #041F15; border: none; "
            f"border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {ACCENT_HOVER}; color: #FFFFFF; }}"
        )
        self.import_btn.clicked.connect(self._on_import_clicked)
        toolbar.addWidget(self.import_btn)

        self.new_btn = QPushButton("+ New")
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_btn.setStyleSheet(btn_style)
        self.new_btn.clicked.connect(self._on_new_clicked)
        toolbar.addWidget(self.new_btn)

        self.inbox_btn = QPushButton("Inbox")
        self.inbox_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inbox_btn.setToolTip(f"Open watched inbox folder:\n{self.store.inbox_dir}")
        self.inbox_btn.setStyleSheet(btn_style)
        self.inbox_btn.clicked.connect(self._on_inbox_clicked)
        toolbar.addWidget(self.inbox_btn)

        self.pin_btn = QPushButton("Pin")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.setToolTip("Keep PromptDrop on top of other windows")
        self._update_pin_style()
        self.pin_btn.toggled.connect(self._on_pin_toggled)
        toolbar.addWidget(self.pin_btn)

        root.addWidget(self.toolbar_widget)

        # Scrollable prompt feed
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.feed_container = QWidget()
        self.feed_container.setStyleSheet("background: transparent;")
        self.feed_layout = QVBoxLayout(self.feed_container)
        self.feed_layout.setContentsMargins(0, 2, 4, 2)
        self.feed_layout.setSpacing(10)
        self.feed_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.feed_layout.addStretch(1)

        self.scroll_area.setWidget(self.feed_container)
        root.addWidget(self.scroll_area, 1)

        # Empty state widget (shown inside feed when no prompts match)
        self.empty_state = self._build_empty_state()

        # Slim bottom CLI hint footer
        self.footer_widget = QWidget()
        self.footer_widget.setStyleSheet("background: transparent;")
        footer = QHBoxLayout(self.footer_widget)
        footer.setContentsMargins(2, 0, 2, 0)
        footer.setSpacing(8)

        cli_example = 'pdrop push -t "Title" -m "Prompt..."  |  pdrop push file.txt'
        self.cli_hint = QLabel(f"CLI:  {cli_example}")
        self.cli_hint.setStyleSheet(
            f'QLabel {{ color: {TEXT_SUBTLE}; font-family: "Consolas", monospace; font-size: 11px; }}'
        )
        footer.addWidget(self.cli_hint, 1)

        self.copy_cli_btn = QPushButton("Copy CLI")
        self.copy_cli_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_cli_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                color: {TEXT_MUTED};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 10px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                color: {TEXT_PRIMARY};
                border-color: {ACCENT};
            }}
            """
        )
        self.copy_cli_btn.clicked.connect(self._on_copy_cli_clicked)
        footer.addWidget(self.copy_cli_btn)

        inbox_lbl = QLabel(f"Inbox: {self.store.inbox_dir}")
        inbox_lbl.setStyleSheet(f"QLabel {{ color: {TEXT_SUBTLE}; font-size: 10px; }}")
        inbox_lbl.setToolTip(str(self.store.inbox_dir))
        footer.addWidget(inbox_lbl)

        root.addWidget(self.footer_widget)

        # Full-window drag & drop overlay + launch/close morph overlays
        self.drop_overlay = DropOverlayWidget(self.root_widget, font_family=self._font_family)
        self._launch_morph = LaunchMorphOverlay(self.root_widget)
        self._close_morph = CloseMorphOverlay(self.root_widget)
        self._close_morph.finished.connect(self._finalize_close)

    def _build_empty_state(self) -> QFrame:
        frame = QFrame()
        frame.setStyleSheet(
            f"""
            QFrame {{
                background-color: {BG_CARD};
                border: 1px dashed {BORDER_SUBTLE};
                border-radius: 14px;
            }}
            """
        )
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(28, 42, 28, 42)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        heading = QLabel("No prompts yet")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet(
            f"QLabel {{ color: {TEXT_PRIMARY}; font-size: 17px; font-weight: 700; border: none; }}"
        )

        sub = QLabel(
            "Drag & drop a .txt file here, click \"+ Import .txt\", or inject directly from an AI via CLI:"
        )
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        sub.setStyleSheet(
            f"QLabel {{ color: {TEXT_MUTED}; font-size: 13px; border: none; }}"
        )

        code = QLabel(
            'pdrop push -t "Hero Shot" -m "Your prompt text here..."\n'
            "pdrop push path/to/prompt.txt"
        )
        code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        code.setStyleSheet(
            f"""
            QLabel {{
                background-color: {BG_MAIN};
                color: #34D399;
                font-family: "Consolas", monospace;
                font-size: 12px;
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
                padding: 12px 18px;
            }}
            """
        )

        layout.addWidget(heading)
        layout.addWidget(sub)
        layout.addSpacing(4)
        layout.addWidget(code)
        return frame

    def _setup_shortcuts(self) -> None:
        copy_latest_sc = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        copy_latest_sc.activated.connect(self._copy_latest_shortcut)

    def _setup_watchers(self) -> None:
        self._is_polling = False
        self._last_notify_mtime_ns: int = 0

        self._inbox_debounce = QTimer(self)
        self._inbox_debounce.setSingleShot(True)
        self._inbox_debounce.setInterval(300)
        self._inbox_debounce.timeout.connect(self._process_inbox_and_refresh)

        # Only watch inbox_dir so DB WAL files and gui.pid heartbeat never trigger a feedback loop
        self._watcher = QFileSystemWatcher(self)
        self._watcher.addPath(str(self.store.inbox_dir))
        self._watcher.directoryChanged.connect(self._on_watched_dir_changed)

        # Lightweight poll (500ms) for CLI pushes, DB updates, and focus requests
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_updates)
        self._poll_timer.start()

        # Heartbeat + relative timestamp refresh
        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(1500)
        self._heartbeat_timer.timeout.connect(self._on_heartbeat_tick)
        self._heartbeat_timer.start()

    def _on_watched_dir_changed(self, _path: str) -> None:
        self._inbox_debounce.start()

    def _process_inbox_and_refresh(self) -> None:
        imported = self.store.ingest_inbox()
        if imported:
            self.refresh_from_store(scroll_to_top=True, highlight_new=True)

    def _poll_updates(self) -> None:
        if self._is_polling:
            return
        self._is_polling = True
        try:
            # Only read notify.stamp when its mtime changed
            try:
                mtime_ns = self.store.notify_path.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0

            if mtime_ns and mtime_ns != self._last_notify_mtime_ns:
                self._last_notify_mtime_ns = mtime_ns
                notify = self.store.read_notify()
                if notify and notify.get("event") == "focus":
                    try:
                        ts = float(notify.get("ts", 0.0))
                    except (TypeError, ValueError):
                        ts = 0.0
                    if ts > self._last_focus_ts:
                        self._last_focus_ts = ts
                        self.showNormal()
                        self.raise_()
                        self.activateWindow()

            current_state = self.store.get_latest_state()
            if current_state != self._last_state:
                got_newer = current_state[0] > self._last_state[0]
                self.refresh_from_store(scroll_to_top=got_newer, highlight_new=got_newer)
        finally:
            self._is_polling = False

    def _on_heartbeat_tick(self) -> None:
        self.store.write_gui_heartbeat()
        for card in self._cards:
            card.update_timestamp()

    def _clear_feed_cards(self) -> None:
        # Explicit teardown prevents ghost/overlapping rows in PyQt6
        for card in self._cards:
            card.hide()
            self.feed_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()

        if self.empty_state.parent() is not None:
            self.empty_state.hide()
            self.feed_layout.removeWidget(self.empty_state)
            self.empty_state.setParent(None)

    def refresh_from_store(
        self,
        scroll_to_top: bool = False,
        highlight_new: bool = False,
    ) -> None:
        """Reload prompts from SQLite, keeping newest always at index 0."""
        prev_max_id = self._last_state[0]
        self._last_state = self.store.get_latest_state()
        total_count = self._last_state[1]
        self.header.set_prompt_count(total_count)

        search_text = self.search_input.text().strip() or None
        items = self.store.list_prompts(search=search_text)

        self._clear_feed_cards()

        if not items:
            self.feed_layout.insertWidget(0, self.empty_state)
            self.empty_state.show()
            return

        for idx, item in enumerate(items):
            # Mark index 0 as latest when not searching, or when it matches global latest ID
            is_latest = (idx == 0) and (search_text is None or item.id == self._last_state[0])
            card = PromptCardWidget(
                item=item,
                is_latest=is_latest,
                font_family=self._font_family,
                parent=self.feed_container,
            )
            card.delete_requested.connect(self._on_delete_prompt)
            self.feed_layout.insertWidget(idx, card)
            self._cards.append(card)

        if scroll_to_top:
            self.scroll_area.verticalScrollBar().setValue(0)

        if highlight_new and self._cards and self._last_state[0] > prev_max_id:
            if self._cards[0].is_latest:
                self._cards[0].pulse_arrival()

    def _copy_latest_shortcut(self) -> None:
        if self._cards:
            self._cards[0].copy_to_clipboard()

    def _on_delete_prompt(self, prompt_id: int) -> None:
        self.store.delete_prompt(prompt_id)
        self.refresh_from_store()

    def _on_import_clicked(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Prompt Text Files",
            str(Path.home()),
            "Text Files (*.txt *.md);;All Files (*.*)",
        )
        if not files:
            return
        for file_path in files:
            self.store.add_from_file(file_path, source="import")
        self.refresh_from_store(scroll_to_top=True, highlight_new=True)

    def _on_new_clicked(self) -> None:
        dlg = NewPromptDialog(self, font_family=self._font_family)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            title, content = dlg.values()
            if content.strip():
                self.store.add_prompt(content=content, title=title, source="manual")
                self.refresh_from_store(scroll_to_top=True, highlight_new=True)

    def _on_inbox_clicked(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.inbox_dir)))

    def _update_pin_style(self) -> None:
        if self._is_pinned:
            self.pin_btn.setStyleSheet(
                f"QPushButton {{ background-color: rgba(16, 185, 129, 0.2); color: {ACCENT}; "
                f"border: 1px solid {ACCENT}; border-radius: 8px; padding: 6px 11px; "
                f"font-size: 12px; font-weight: 700; }}"
            )
        else:
            self.pin_btn.setStyleSheet(
                f"QPushButton {{ background-color: {BG_BTN_DARK}; color: {TEXT_PRIMARY}; "
                f"border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 6px 11px; "
                f"font-size: 12px; font-weight: 600; }}"
                f"QPushButton:hover {{ background-color: {BG_BTN_DARK_HOVER}; }}"
            )

    def _on_pin_toggled(self, checked: bool) -> None:
        self._is_pinned = checked
        self._update_pin_style()
        set_window_topmost(self, checked)

    def _on_copy_cli_clicked(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText('pdrop push -t "Title" -m "Your prompt text"')
        self.copy_cli_btn.setText("Copied!")
        QTimer.singleShot(1200, lambda: self.copy_cli_btn.setText("Copy CLI"))

    # Drag & drop handling
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._launch_played:
            self._launch_played = True
            QTimer.singleShot(
                0,
                lambda: self._launch_morph.play(
                    [self.header, self.toolbar_widget, self.scroll_area, self.footer_widget]
                ),
            )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "drop_overlay"):
            self.drop_overlay.setGeometry(self.root_widget.rect())
        if hasattr(self, "_launch_morph") and self._launch_morph.isVisible():
            self._launch_morph.setGeometry(self.root_widget.rect())
        if hasattr(self, "_close_morph") and self._close_morph.isVisible():
            self._close_morph.setGeometry(self.root_widget.rect())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).is_file():
                    event.acceptProposedAction()
                    self.drop_overlay.setGeometry(self.root_widget.rect())
                    self.drop_overlay.show()
                    self.drop_overlay.raise_()
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.drop_overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self.drop_overlay.hide()
        added = 0
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_file():
                # Accept .txt/.md and also allow explicit drop of other text files
                if path.suffix.lower() in INBOX_EXTENSIONS or path.stat().st_size < 2_000_000:
                    try:
                        self.store.add_from_file(path, source="drop")
                        added += 1
                    except OSError:
                        continue
        if added > 0:
            self.refresh_from_store(scroll_to_top=True, highlight_new=True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def _restore_window_geometry(self) -> None:
        """Restore last saved window position/size if still visible on a connected screen."""
        try:
            if not self._window_state_path.exists():
                return
            data = json.loads(self._window_state_path.read_text(encoding="utf-8"))
            x = int(data["x"])
            y = int(data["y"])
            w = max(self.minimumWidth(), int(data.get("w", self.width())))
            h = max(self.minimumHeight(), int(data.get("h", self.height())))
        except (OSError, ValueError, KeyError, TypeError):
            return

        rect = QRectF(float(x), float(y), float(w), float(h)).toRect()
        screens = QApplication.screens()
        visible_on_screen = False
        for screen in screens:
            avail = screen.availableGeometry()
            inter = avail.intersected(rect)
            if inter.width() >= 80 and inter.height() >= 48:
                visible_on_screen = True
                break

        self.resize(w, h)
        if visible_on_screen or not screens:
            self.move(x, y)

    def _save_window_geometry(self) -> None:
        """Persist current window position and size to window_state.json."""
        if self.isMinimized():
            return
        geo = self.normalGeometry() if self.isMaximized() else self.geometry()
        payload = {
            "x": int(geo.x()),
            "y": int(geo.y()),
            "w": int(geo.width()),
            "h": int(geo.height()),
        }
        tmp_path = self._window_state_path.with_suffix(".tmp")
        try:
            tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp_path, self._window_state_path)
        except OSError:
            try:
                self._window_state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            except OSError:
                pass
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    def _edges_at_global_pos(self, global_pos: QPoint) -> Qt.Edge:
        """Return Qt.Edge flags for frameless 8-direction resizing near window borders."""
        pos = self.mapFromGlobal(global_pos)
        w = self.width()
        h = self.height()
        m = self._resize_margin
        c = self._corner_margin

        if pos.x() < -4 or pos.y() < -4 or pos.x() > w + 4 or pos.y() > h + 4:
            return Qt.Edge(0)

        left = pos.x() <= m
        right = pos.x() >= w - m
        top = pos.y() <= m
        bottom = pos.y() >= h - m

        # Expand corner zones slightly for easier diagonal grabbing
        if (pos.x() <= c and pos.y() <= c):
            left = top = True
        elif (pos.x() >= w - c and pos.y() <= c):
            right = top = True
        elif (pos.x() <= c and pos.y() >= h - c):
            left = bottom = True
        elif (pos.x() >= w - c and pos.y() >= h - c):
            right = bottom = True

        edges = Qt.Edge(0)
        if left:
            edges |= Qt.Edge.LeftEdge
        if right:
            edges |= Qt.Edge.RightEdge
        if top:
            edges |= Qt.Edge.TopEdge
        if bottom:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
        if (edges & (Qt.Edge.LeftEdge | Qt.Edge.TopEdge)) == (Qt.Edge.LeftEdge | Qt.Edge.TopEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if (edges & (Qt.Edge.RightEdge | Qt.Edge.BottomEdge)) == (Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeFDiagCursor
        if (edges & (Qt.Edge.RightEdge | Qt.Edge.TopEdge)) == (Qt.Edge.RightEdge | Qt.Edge.TopEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if (edges & (Qt.Edge.LeftEdge | Qt.Edge.BottomEdge)) == (Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeBDiagCursor
        if edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if not self.isVisible() or self.isMaximized() or self._is_closing:
            return super().eventFilter(obj, event)
        etype = event.type()
        if etype in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
            if isinstance(obj, QWidget) and obj.window() is self:
                global_pos = event.globalPosition().toPoint()
                edges = self._edges_at_global_pos(global_pos)
                if etype == QEvent.Type.MouseMove and event.buttons() == Qt.MouseButton.NoButton:
                    cursor_shape = self._cursor_for_edges(edges)
                    if cursor_shape is not None:
                        self.setCursor(cursor_shape)
                        self._resize_cursor_active = True
                    elif self._resize_cursor_active:
                        self.unsetCursor()
                        self._resize_cursor_active = False
                elif etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                    if edges != Qt.Edge(0):
                        handle = self.windowHandle()
                        if handle is not None and handle.startSystemResize(edges):
                            return True
        return super().eventFilter(obj, event)

    def _finalize_close(self) -> None:
        self._closing_done = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_window_geometry()
        app_inst = QApplication.instance()
        if app_inst is not None and (self._closing_done or prefers_reduced_motion()):
            app_inst.removeEventFilter(self)
        if not self._closing_done and not prefers_reduced_motion():
            if self._is_closing:
                event.ignore()
                return
            self._is_closing = True
            event.ignore()
            self._poll_timer.stop()
            self._heartbeat_timer.stop()
            if self._is_pinned:
                set_window_topmost(self, False)
            self.store.clear_gui_heartbeat()
            if self._launch_morph.isVisible():
                self._launch_morph.cancel_and_restore()
            self._close_morph.play()
            return

        self._poll_timer.stop()
        self._heartbeat_timer.stop()
        if self._is_pinned:
            set_window_topmost(self, False)
        self.store.clear_gui_heartbeat()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("PromptDrop")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
