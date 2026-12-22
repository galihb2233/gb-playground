"""Single-file translucent drop card (with warm amber contrast) and inline History panel."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, pyqtProperty, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from .theme import ThemeManager, ThemePalette, qcolor_rgba
from .widgets import APP_FONT, TimelineBar, anim_duration

# High-contrast warm yellow-orange highlight for key numeric/stat readouts
AMBER_VALUE = "#fbbf24"
ORANGE_OUTPUT = "#fb923c"
AMBER_TIME = "#fcd34d"

BOUNCE_DISPLAY = {
    "mirror_repeat": "Mirror Repeat",
    "smooth_ping_pong": "Smooth Ping-Pong",
    "freeze_last": "Freeze Last",
}


def format_inverse_speed(speed: float) -> str:
    if not speed or abs(speed - 1.0) < 1e-6:
        return "1"
    inv = 1.0 / speed
    if abs(inv - round(inv)) < 1e-4:
        return str(int(round(inv)))
    return f"{inv:.4f}".rstrip("0").rstrip(".")


def format_local_time(iso_str: str) -> str:
    """Format an ISO UTC timestamp into concise local time like '16:23' (or '18 Dec 16:23')."""
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00")).astimezone()
        now = datetime.now().astimezone()
        if dt.date() == now.date():
            return dt.strftime("%H:%M")
        return dt.strftime("%d %b %H:%M")
    except Exception:
        return ""


def control_qss(pal: ThemePalette) -> str:
    return f"""
        QLineEdit, QComboBox {{
            background-color: {pal.surface_bg};
            color: {pal.text_hex};
            border: 1px solid {pal.border_hex};
            border-radius: 7px;
            padding: 4px 8px;
            font-family: "{APP_FONT}";
            font-size: 11px;
        }}
        QLineEdit:focus, QComboBox:focus {{
            border-color: {pal.border_active_hex};
        }}
        QComboBox::drop-down {{
            border: none;
            width: 18px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {pal.surface_bg};
            color: {pal.text_hex};
            selection-background-color: {pal.hover_btn_hex};
            selection-color: {pal.accent_light_hex};
            border: 1px solid {pal.border_hex};
        }}
        QCheckBox {{
            color: {pal.text_hex};
            font-family: "{APP_FONT}";
            font-size: 11px;
            spacing: 6px;
            background: transparent;
        }}
        QCheckBox::indicator {{
            width: 15px;
            height: 15px;
            border-radius: 4px;
            border: 1px solid {pal.border_hex};
            background: {pal.surface_bg};
        }}
        QCheckBox::indicator:checked {{
            background: {pal.accent_hex};
            border-color: {pal.accent_light_hex};
        }}
    """


def small_btn_qss(pal: ThemePalette, danger: bool = False) -> str:
    if danger:
        return f"""
            QPushButton {{
                background: transparent;
                color: {pal.muted_hex};
                border: 1px solid transparent;
                border-radius: 7px;
                padding: 3px 8px;
                font-family: "{APP_FONT}";
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: #2a1215;
                border-color: #ef4444;
                color: #fca5a5;
            }}
        """
    return f"""
        QPushButton {{
            background-color: {pal.surface_bg};
            color: {pal.accent_soft_text};
            border: 1px solid {pal.border_hex};
            border-radius: 7px;
            padding: 4px 9px;
            font-family: "{APP_FONT}";
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: {pal.hover_btn_hex};
            border-color: {pal.border_active_hex};
            color: {pal.text_hex};
        }}
        QPushButton:disabled {{
            color: #52525b;
            border-color: #1f2328;
        }}
    """


class SingleFileDropCard(QWidget):
    """Translucent single-file card with '+' empty state and crisp yellow-orange multi-line stats."""

    pick_requested = pyqtSignal()
    clear_requested = pyqtSignal()
    reveal_requested = pyqtSignal(Path)
    send_to_reverser_requested = pyqtSignal(Path)

    def __init__(self, icon_char: str, subtitle: str, theme_mgr: ThemeManager, show_timeline: bool = True):
        super().__init__()
        self._tm = theme_mgr
        self._has_file = False
        self._hovered = False
        self._scale = 1.0
        self._last_output: Optional[Path] = None
        self._show_timeline = show_timeline

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(176)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._scale_anim = QPropertyAnimation(self, b"cardScale", self)

        self.stack = QStackedLayout(self)
        self.stack.setContentsMargins(0, 0, 0, 0)

        # Page 0: Empty drop state
        empty_page = QWidget()
        empty_page.setStyleSheet("background: transparent;")
        empty_lay = QVBoxLayout(empty_page)
        empty_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_lay.setSpacing(4)

        self.plus_lbl = QLabel(icon_char)
        self.plus_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.plus_lbl.setFont(QFont(APP_FONT, 44, QFont.Weight.Light))
        self.plus_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self.sub_lbl = QLabel(subtitle)
        self.sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setFont(QFont(APP_FONT, 10))
        self.sub_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        empty_lay.addWidget(self.plus_lbl)
        empty_lay.addWidget(self.sub_lbl)
        self.stack.addWidget(empty_page)

        # Page 1: Loaded single-file card
        loaded_page = QWidget()
        loaded_page.setStyleSheet("background: transparent;")
        loaded_lay = QVBoxLayout(loaded_page)
        loaded_lay.setContentsMargins(16, 12, 16, 12)
        loaded_lay.setSpacing(8)

        # Top row: filename + resolution + buttons
        top = QHBoxLayout()
        top.setSpacing(8)

        self.file_lbl = QLabel("")
        self.file_lbl.setFont(QFont(APP_FONT, 11, QFont.Weight.Bold))
        self.res_lbl = QLabel("")
        self.res_lbl.setFont(QFont(APP_FONT, 9))

        top.addWidget(self.file_lbl)
        top.addWidget(self.res_lbl)
        top.addStretch(1)

        self.reveal_btn = QPushButton("Reveal")
        self.reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reveal_btn.clicked.connect(lambda: self._last_output and self.reveal_requested.emit(self._last_output))
        self.reveal_btn.hide()
        top.addWidget(self.reveal_btn)

        self.send_rev_btn = QPushButton("→ Reverser")
        self.send_rev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_rev_btn.clicked.connect(
            lambda: self._last_output and self.send_to_reverser_requested.emit(self._last_output)
        )
        self.send_rev_btn.hide()
        top.addWidget(self.send_rev_btn)

        self.change_btn = QPushButton("Change")
        self.change_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.change_btn.clicked.connect(self.pick_requested.emit)
        top.addWidget(self.change_btn)

        self.clear_btn = QPushButton("✕")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setFixedSize(28, 28)
        self.clear_btn.clicked.connect(self.clear_requested.emit)
        top.addWidget(self.clear_btn)
        loaded_lay.addLayout(top)

        # Clean 4-row key: value grid with high-contrast yellow-orange values
        grid = QGridLayout()
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)

        self._key_labels: list[QLabel] = []
        self._val_labels: list[QLabel] = []
        for row_idx in range(4):
            k_lbl = QLabel("")
            k_lbl.setFont(QFont(APP_FONT, 10, QFont.Weight.Medium))
            k_lbl.setFixedWidth(64)
            v_lbl = QLabel("")
            v_lbl.setFont(QFont(APP_FONT, 10, QFont.Weight.Bold))
            grid.addWidget(k_lbl, row_idx, 0, alignment=Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(v_lbl, row_idx, 1, alignment=Qt.AlignmentFlag.AlignLeft)
            self._key_labels.append(k_lbl)
            self._val_labels.append(v_lbl)
        grid.setColumnStretch(1, 1)
        loaded_lay.addLayout(grid)

        self.note_lbl = QLabel("")
        self.note_lbl.setFont(QFont(APP_FONT, 9, QFont.Weight.Medium))
        self.note_lbl.hide()
        loaded_lay.addWidget(self.note_lbl)

        self.timeline = TimelineBar(theme_mgr)
        self.timeline.setVisible(show_timeline)
        loaded_lay.addWidget(self.timeline)

        self.stack.addWidget(loaded_page)
        theme_mgr.theme_changed.connect(self._sync_theme)
        self._sync_theme(theme_mgr.palette)

    @pyqtProperty(float)
    def cardScale(self) -> float:
        return self._scale

    @cardScale.setter
    def cardScale(self, val: float) -> None:
        self._scale = val
        self.update()

    def _sync_theme(self, pal: ThemePalette) -> None:
        self.plus_lbl.setStyleSheet(f"color: {pal.accent_light_hex}; background: transparent;")
        self.sub_lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")
        self.file_lbl.setStyleSheet(f"color: {pal.text_hex}; background: transparent;")
        self.res_lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")
        for k_lbl in self._key_labels:
            k_lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")
        for i, v_lbl in enumerate(self._val_labels):
            col = ORANGE_OUTPUT if i == 3 else AMBER_VALUE
            v_lbl.setStyleSheet(f"color: {col}; background: transparent;")
        self.change_btn.setStyleSheet(small_btn_qss(pal))
        self.reveal_btn.setStyleSheet(small_btn_qss(pal))
        self.send_rev_btn.setStyleSheet(small_btn_qss(pal))
        self.clear_btn.setStyleSheet(small_btn_qss(pal, danger=True))
        self.update()

    def set_empty(self) -> None:
        self._has_file = False
        self._last_output = None
        self.reveal_btn.hide()
        self.send_rev_btn.hide()
        self.stack.setCurrentIndex(0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update()

    def set_loaded(
        self,
        *,
        filename: str,
        full_path: str,
        res_text: str,
        rows: list[tuple[str, str]],
        timeline_ratio: float = 1.0,
        note_text: str = "",
        note_is_error: bool = False,
        last_output: Optional[Path] = None,
        allow_send_rev: bool = False,
        animate: bool = False,
    ) -> None:
        self._has_file = True
        self._last_output = last_output
        self.file_lbl.setText(filename)
        self.file_lbl.setToolTip(full_path)
        self.res_lbl.setText(res_text)

        for i in range(4):
            if i < len(rows):
                self._key_labels[i].setText(rows[i][0])
                self._val_labels[i].setText(rows[i][1])
                self._key_labels[i].show()
                self._val_labels[i].show()
            else:
                self._key_labels[i].hide()
                self._val_labels[i].hide()

        if note_text:
            self.note_lbl.setText(note_text)
            self.note_lbl.setStyleSheet(
                f"color: {'#fca5a5' if note_is_error else ORANGE_OUTPUT}; background: transparent;"
            )
            self.note_lbl.show()
        else:
            self.note_lbl.hide()

        if self._show_timeline:
            self.timeline.set_ratio(timeline_ratio)

        has_out = last_output is not None and last_output.exists()
        self.reveal_btn.setVisible(has_out)
        self.send_rev_btn.setVisible(has_out and allow_send_rev)

        self.stack.setCurrentIndex(1)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        if animate:
            dur = anim_duration(200)
            if dur > 0:
                self._scale = 0.985
                self._scale_anim.stop()
                self._scale_anim.setDuration(dur)
                self._scale_anim.setEasingCurve(QEasingCurve.Type.OutBack)
                self._scale_anim.setStartValue(0.985)
                self._scale_anim.setEndValue(1.0)
                self._scale_anim.start()
        self.update()

    def set_locked(self, locked: bool) -> None:
        self.change_btn.setEnabled(not locked)
        self.clear_btn.setEnabled(not locked)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if not self._has_file and event.button() == Qt.MouseButton.LeftButton:
            self.pick_requested.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        cx, cy = rect.center().x(), rect.center().y()
        painter.translate(cx, cy)
        painter.scale(self._scale, self._scale)
        painter.translate(-cx, -cy)

        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)

        bg = qcolor_rgba(pal.card_hover_rgba if (self._hovered and not self._has_file) else pal.card_rgba)
        border = QColor(pal.border_active_hex if (self._hovered or self._has_file) else pal.border_hex)
        if self._has_file and not self._hovered:
            border = QColor(pal.border_hex)
        painter.fillPath(path, bg)
        pen = QPen(border, 1.4, Qt.PenStyle.DashLine if not self._has_file else Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.drawPath(path)


class HistoryRowWidget(QWidget):
    """Single compact History item: filename, source -> output frames/fps, effects, and timestamp."""

    reveal_requested = pyqtSignal(Path)
    load_in_reverser_requested = pyqtSignal(Path)
    delete_requested = pyqtSignal(str)

    def __init__(self, record: dict, theme_mgr: ThemeManager):
        super().__init__()
        self._rec = record
        self._tm = theme_mgr
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        pal = theme_mgr.palette
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 7, 8, 7)
        lay.setSpacing(8)

        kind = str(record.get("kind") or "prep").upper()
        tag_lbl = QLabel(kind)
        tag_lbl.setFont(QFont(APP_FONT, 8, QFont.Weight.Bold))
        tag_lbl.setFixedWidth(40)
        tag_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag_col = pal.accent_light_hex if kind == "PREP" else ORANGE_OUTPUT
        tag_lbl.setStyleSheet(
            f"color: {tag_col}; background: {pal.surface_bg}; border: 1px solid {pal.border_hex}; "
            f"border-radius: 6px; padding: 2px 4px;"
        )
        lay.addWidget(tag_lbl)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        fname = str(record.get("output_filename") or record.get("source_filename") or "video.mp4")
        name_lbl = QLabel(fname)
        name_lbl.setFont(QFont(APP_FONT, 9, QFont.Weight.DemiBold))
        name_lbl.setStyleSheet(f"color: {pal.text_hex}; background: transparent;")
        name_lbl.setToolTip(str(record.get("output_path") or fname))

        time_str = format_local_time(str(record.get("created_at") or ""))
        time_lbl = QLabel(time_str)
        time_lbl.setFont(QFont(APP_FONT, 8, QFont.Weight.Bold))
        time_lbl.setStyleSheet(f"color: {AMBER_TIME}; background: transparent;")

        top_line.addWidget(name_lbl, stretch=1)
        top_line.addWidget(time_lbl)
        text_col.addLayout(top_line)

        src_f = record.get("source_frames", 0)
        src_fps = record.get("source_fps_display", "?")
        out_f = record.get("target_frames", 0)
        out_fps = record.get("target_fps_display") or "24"
        effects = str(record.get("effects_summary") or "").strip()
        if not effects:
            parts: list[str] = []
            sp = float(record.get("speed") or 1.0)
            if abs(sp - 1.0) >= 1e-6:
                parts.append(f"{sp:g}x")
            bmode = str(record.get("bounce_mode") or "")
            if bmode:
                parts.append(BOUNCE_DISPLAY.get(bmode, bmode))
            pad = int(record.get("padding_frames") or 0)
            if pad > 0:
                parts.append(f"+{pad}f")
            effects = " · ".join(parts) if parts else "1:1 FPS"

        detail_lbl = QLabel(f"{src_f}f ({src_fps}fps) → {out_f}f ({out_fps}fps)   •   {effects}")
        detail_lbl.setFont(QFont(APP_FONT, 8))
        detail_lbl.setStyleSheet(f"color: {AMBER_VALUE}; background: transparent;")
        text_col.addWidget(detail_lbl)

        lay.addLayout(text_col, stretch=1)

        out_path = Path(str(record.get("output_path") or ""))
        if out_path.is_file():
            if kind == "PREP":
                rev_btn = QPushButton("→ Rev")
                rev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                rev_btn.setStyleSheet(small_btn_qss(pal))
                rev_btn.clicked.connect(lambda: self.load_in_reverser_requested.emit(out_path))
                lay.addWidget(rev_btn)

            reveal_btn = QPushButton("Reveal")
            reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reveal_btn.setStyleSheet(small_btn_qss(pal))
            reveal_btn.clicked.connect(lambda: self.reveal_requested.emit(out_path))
            lay.addWidget(reveal_btn)

        del_btn = QPushButton("✕")
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setFixedSize(26, 26)
        del_btn.setStyleSheet(small_btn_qss(pal, danger=True))
        rec_id = str(record.get("id") or "")
        del_btn.clicked.connect(lambda: self.delete_requested.emit(rec_id))
        lay.addWidget(del_btn)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 9.0, 9.0)
        painter.fillPath(path, qcolor_rgba(pal.card_rgba))
        painter.setPen(QPen(QColor(pal.border_hex), 1.0))
        painter.drawPath(path)


class HistoryPanel(QWidget):
    """Inline History panel replacing the bottom log, showing recent outputs with timestamps."""

    reveal_requested = pyqtSignal(Path)
    load_in_reverser_requested = pyqtSignal(Path)
    delete_requested = pyqtSignal(str)
    clear_requested = pyqtSignal()

    def __init__(self, theme_mgr: ThemeManager):
        super().__init__()
        self._tm = theme_mgr
        self._records: list[dict] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(140)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 10)
        root.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.title_lbl = QLabel("History")
        self.title_lbl.setFont(QFont(APP_FONT, 10, QFont.Weight.Bold))
        self.count_lbl = QLabel("0 outputs")
        self.count_lbl.setFont(QFont(APP_FONT, 9))
        hdr.addWidget(self.title_lbl)
        hdr.addWidget(self.count_lbl)
        hdr.addStretch(1)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(self.clear_requested.emit)
        hdr.addWidget(self.clear_btn)
        root.addLayout(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.host = QWidget()
        self.host.setStyleSheet("background: transparent;")
        self.list_lay = QVBoxLayout(self.host)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.addStretch(1)

        self.empty_lbl = QLabel("No exported videos yet. Processed files will appear here with timestamps.")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setFont(QFont(APP_FONT, 9))
        self.list_lay.insertWidget(0, self.empty_lbl)

        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, stretch=1)

        theme_mgr.theme_changed.connect(self._sync_theme)
        self._sync_theme(theme_mgr.palette)

    def _sync_theme(self, pal: ThemePalette) -> None:
        self.title_lbl.setStyleSheet(f"color: {pal.text_hex}; background: transparent;")
        self.count_lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent;")
        self.empty_lbl.setStyleSheet(f"color: {pal.muted_hex}; background: transparent; padding: 18px;")
        self.clear_btn.setStyleSheet(small_btn_qss(pal, danger=True))
        self.scroll.setStyleSheet(
            f"""
            QScrollArea {{ background: transparent; border: none; }}
            QScrollArea > QWidget > QWidget {{ background: transparent; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}
            QScrollBar::handle:vertical {{ background: {pal.border_hex}; border-radius: 3px; min-height: 24px; }}
            QScrollBar::handle:vertical:hover {{ background: {pal.accent_hex}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            """
        )
        self.set_records(self._records)
        self.update()

    def set_records(self, records: list[dict]) -> None:
        self._records = list(records)
        while self.list_lay.count() > 1:
            it = self.list_lay.takeAt(0)
            w = it.widget()
            if w is not None and w is not self.empty_lbl:
                w.setParent(None)
                w.deleteLater()

        n = len(self._records)
        self.count_lbl.setText(f"{n} {'output' if n == 1 else 'outputs'}")
        self.clear_btn.setEnabled(n > 0)

        if n == 0:
            self.empty_lbl.show()
            self.list_lay.insertWidget(0, self.empty_lbl)
        else:
            self.empty_lbl.hide()
            for rec in self._records[:50]:
                row = HistoryRowWidget(rec, self._tm)
                row.reveal_requested.connect(self.reveal_requested.emit)
                row.load_in_reverser_requested.connect(self.load_in_reverser_requested.emit)
                row.delete_requested.connect(self.delete_requested.emit)
                self.list_lay.insertWidget(self.list_lay.count() - 1, row)

    def paintEvent(self, event) -> None:
        pal = self._tm.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        painter.fillPath(path, qcolor_rgba(pal.surface_rgba))
        painter.setPen(QPen(QColor(pal.border_hex), 1.2))
        painter.drawPath(path)
