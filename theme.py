"""Shared theme, dynamic per-tab palettes, font loading, motion helpers, and Win32 utilities for GB Playground."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtGui import QColor, QFontDatabase
from PyQt6.QtWidgets import QWidget

# Win32 topmost constants (avoids HWND recreation flicker on Windows)
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

APP_FONT_FAMILY = "Google Sans"


@dataclass(frozen=True)
class TabPalette:
    key: str
    accent_start: QColor
    accent_mid: QColor
    accent_end: QColor
    title_hi: QColor
    bg_root: QColor
    dot_base: QColor
    track_bg: QColor
    track_border: QColor
    hover_tint: QColor
    thumb_text: QColor
    subtitle_color: QColor
    footer_color: QColor
    orbit_dark: QColor


# 0: Omni Prep (Biru / Cyan-Blue)
PALETTE_BLUE = TabPalette(
    key="omni",
    accent_start=QColor("#0ea5e9"),
    accent_mid=QColor("#38bdf8"),
    accent_end=QColor("#60a5fa"),
    title_hi=QColor("#bae6fd"),
    bg_root=QColor(8, 12, 18, 214),
    dot_base=QColor(56, 189, 248, 20),
    track_bg=QColor(11, 18, 28, 195),
    track_border=QColor("#1e3650"),
    hover_tint=QColor(56, 189, 248, 28),
    thumb_text=QColor("#041926"),
    subtitle_color=QColor("#7e9db8"),
    footer_color=QColor(126, 157, 184, 165),
    orbit_dark=QColor(18, 36, 56, 95),
)

# 1: PromptDrop (Kuning Amber)
PALETTE_AMBER = TabPalette(
    key="prompt",
    accent_start=QColor("#f59e0b"),
    accent_mid=QColor("#fbbf24"),
    accent_end=QColor("#fde047"),
    title_hi=QColor("#fef08a"),
    bg_root=QColor(18, 13, 7, 214),
    dot_base=QColor(251, 191, 36, 20),
    track_bg=QColor(26, 19, 10, 195),
    track_border=QColor("#4a3618"),
    hover_tint=QColor(251, 191, 36, 28),
    thumb_text=QColor("#241502"),
    subtitle_color=QColor("#b89e74"),
    footer_color=QColor(184, 158, 116, 165),
    orbit_dark=QColor(56, 40, 16, 95),
)

# 1: Upscaler (Hijau / Emerald-Lime)
PALETTE_GREEN = TabPalette(
    key="upscaler",
    accent_start=QColor("#10b981"),
    accent_mid=QColor("#22c55e"),
    accent_end=QColor("#a3e635"),
    title_hi=QColor("#bef264"),
    bg_root=QColor(9, 13, 10, 214),
    dot_base=QColor(74, 222, 128, 20),
    track_bg=QColor(13, 19, 16, 195),
    track_border=QColor("#203028"),
    hover_tint=QColor(34, 197, 94, 26),
    thumb_text=QColor("#041f14"),
    subtitle_color=QColor("#7c9488"),
    footer_color=QColor(124, 148, 136, 165),
    orbit_dark=QColor(20, 40, 31, 95),
)

PALETTES: list[TabPalette] = [PALETTE_BLUE, PALETTE_GREEN, PALETTE_AMBER]


def prefers_reduced_motion() -> bool:
    """Respect Windows 'Show animations' / SPI_GETCLIENTAREAANIMATION preference."""
    try:
        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        if ok:
            return not bool(enabled.value)
    except Exception:
        pass
    return False


def anim_duration(ms: int) -> int:
    return 0 if prefers_reduced_motion() else ms


def ease_out_cubic(t: float) -> float:
    inv = 1.0 - t
    return 1.0 - inv * inv * inv


def ease_out_quart(t: float) -> float:
    inv = 1.0 - t
    return 1.0 - inv * inv * inv * inv


def ease_out_quint(t: float) -> float:
    inv = 1.0 - t
    return 1.0 - inv * inv * inv * inv * inv


def ease_in_out_cubic(t: float) -> float:
    return ease_out_cubic(t)


def ease_in_out_quart(t: float) -> float:
    return ease_out_quart(t)


def ease_in_out_quint(t: float) -> float:
    return ease_out_quint(t)


def ease_out_back(t: float, s: float = 1.70158) -> float:
    return ease_out_quart(t)


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def lerp_palette(a: TabPalette, b: TabPalette, t: float) -> TabPalette:
    t = max(0.0, min(1.0, t))
    return TabPalette(
        key=b.key if t >= 0.5 else a.key,
        accent_start=lerp_color(a.accent_start, b.accent_start, t),
        accent_mid=lerp_color(a.accent_mid, b.accent_mid, t),
        accent_end=lerp_color(a.accent_end, b.accent_end, t),
        title_hi=lerp_color(a.title_hi, b.title_hi, t),
        bg_root=lerp_color(a.bg_root, b.bg_root, t),
        dot_base=lerp_color(a.dot_base, b.dot_base, t),
        track_bg=lerp_color(a.track_bg, b.track_bg, t),
        track_border=lerp_color(a.track_border, b.track_border, t),
        hover_tint=lerp_color(a.hover_tint, b.hover_tint, t),
        thumb_text=lerp_color(a.thumb_text, b.thumb_text, t),
        subtitle_color=lerp_color(a.subtitle_color, b.subtitle_color, t),
        footer_color=lerp_color(a.footer_color, b.footer_color, t),
        orbit_dark=lerp_color(a.orbit_dark, b.orbit_dark, t),
    )


def load_app_font(fonts_dir: Path) -> str:
    """Load bundled Google Sans weights from fonts_dir, falling back to Segoe UI."""
    family = "Segoe UI"
    if fonts_dir.is_dir():
        for name in (
            "GoogleSans-Regular.ttf",
            "GoogleSans-Medium.ttf",
            "GoogleSans-SemiBold.ttf",
            "GoogleSans-Bold.ttf",
        ):
            fp = fonts_dir / name
            if fp.is_file():
                fid = QFontDatabase.addApplicationFont(str(fp))
                if fid >= 0:
                    fams = QFontDatabase.applicationFontFamilies(fid)
                    if fams:
                        family = fams[0]
    global APP_FONT_FAMILY
    APP_FONT_FAMILY = family
    return family


def set_window_topmost(widget: QWidget, topmost: bool) -> None:
    """Toggle Win32 topmost flag without recreating the HWND (zero flicker)."""
    try:
        hwnd = int(widget.winId())
        insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
        ctypes.windll.user32.SetWindowPos(
            hwnd, insert_after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        )
    except Exception:
        pass
