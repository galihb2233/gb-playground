"""CorridorKey 2.0 Studio theme palettes adapted for the Borderless PyQt6 UI."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QColor


@dataclass(frozen=True)
class ThemePalette:
    key: str
    name: str
    swatch_hex: str
    # Window root & dot grid
    bg_rgba: tuple[int, int, int, int]
    base_dot_rgba: tuple[int, int, int, int]
    dot_palette: tuple[str, ...]
    # Border & aura gradient stops (5 stops)
    border_dark: str
    grad_0: str
    grad_1: str
    grad_2: str
    grad_3: str
    # Semantic UI colors
    accent_hex: str
    accent_light_hex: str
    accent_soft_text: str
    active_fg_hex: str  # Dark high-contrast text on bright gradient pill/button
    surface_bg: str
    surface_rgba: tuple[int, int, int, int]
    card_rgba: tuple[int, int, int, int]
    card_hover_rgba: tuple[int, int, int, int]
    border_hex: str
    border_active_hex: str
    text_hex: str
    muted_hex: str
    hover_btn_hex: str


THEMES: dict[str, ThemePalette] = {
    "emerald": ThemePalette(
        key="emerald",
        name="Emerald Mint",
        swatch_hex="#10b981",
        bg_rgba=(9, 11, 10, 204),
        base_dot_rgba=(42, 54, 47, 115),
        dot_palette=("#22c55e", "#4ade80", "#a3e635", "#bef264", "#10b981"),
        border_dark="#183829",
        grad_0="#10b981",
        grad_1="#22c55e",
        grad_2="#bef264",
        grad_3="#4ade80",
        accent_hex="#10b981",
        accent_light_hex="#4ade80",
        accent_soft_text="#a7f3d0",
        active_fg_hex="#052e16",
        surface_bg="#0d1311",
        surface_rgba=(13, 17, 15, 160),
        card_rgba=(15, 20, 18, 155),
        card_hover_rgba=(18, 26, 22, 180),
        border_hex="#22352c",
        border_active_hex="#34d399",
        text_hex="#ecfdf5",
        muted_hex="#7f968b",
        hover_btn_hex="#1b2b24",
    ),
    "violet": ThemePalette(
        key="violet",
        name="Neon Violet",
        swatch_hex="#8b5cf6",
        bg_rgba=(10, 8, 22, 204),
        base_dot_rgba=(58, 48, 92, 115),
        dot_palette=("#8b5cf6", "#a78bfa", "#c084fc", "#e879f9", "#7c3aed"),
        border_dark="#2b1b54",
        grad_0="#7c3aed",
        grad_1="#8b5cf6",
        grad_2="#e879f9",
        grad_3="#a78bfa",
        accent_hex="#8b5cf6",
        accent_light_hex="#c084fc",
        accent_soft_text="#ddd6fe",
        active_fg_hex="#1e0b36",
        surface_bg="#120e24",
        surface_rgba=(18, 14, 36, 160),
        card_rgba=(22, 18, 46, 155),
        card_hover_rgba=(30, 24, 62, 180),
        border_hex="#32285c",
        border_active_hex="#a78bfa",
        text_hex="#f5f3ff",
        muted_hex="#9289b8",
        hover_btn_hex="#261f4a",
    ),
    "amber": ThemePalette(
        key="amber",
        name="Cyber Amber",
        swatch_hex="#f59e0b",
        bg_rgba=(14, 11, 9, 204),
        base_dot_rgba=(72, 58, 44, 115),
        dot_palette=("#f59e0b", "#fbbf24", "#fde047", "#fb923c", "#d97706"),
        border_dark="#4a2e10",
        grad_0="#d97706",
        grad_1="#f59e0b",
        grad_2="#fde047",
        grad_3="#fb923c",
        accent_hex="#f59e0b",
        accent_light_hex="#fbbf24",
        accent_soft_text="#fde68a",
        active_fg_hex="#271403",
        surface_bg="#181411",
        surface_rgba=(24, 20, 17, 160),
        card_rgba=(30, 25, 21, 155),
        card_hover_rgba=(40, 33, 27, 180),
        border_hex="#42362a",
        border_active_hex="#fbbf24",
        text_hex="#fffbeb",
        muted_hex="#a39382",
        hover_btn_hex="#332920",
    ),
    "blue": ThemePalette(
        key="blue",
        name="Deep Sapphire",
        swatch_hex="#0284c7",
        bg_rgba=(7, 12, 24, 204),
        base_dot_rgba=(38, 60, 96, 115),
        dot_palette=("#0284c7", "#38bdf8", "#22d3ee", "#60a5fa", "#0ea5e9"),
        border_dark="#123054",
        grad_0="#0284c7",
        grad_1="#0ea5e9",
        grad_2="#67e8f9",
        grad_3="#38bdf8",
        accent_hex="#0ea5e9",
        accent_light_hex="#38bdf8",
        accent_soft_text="#bae6fd",
        active_fg_hex="#041e33",
        surface_bg="#0b1326",
        surface_rgba=(11, 19, 38, 160),
        card_rgba=(15, 25, 50, 155),
        card_hover_rgba=(21, 35, 68, 180),
        border_hex="#1e355c",
        border_active_hex="#38bdf8",
        text_hex="#f0f9ff",
        muted_hex="#7f99bd",
        hover_btn_hex="#182a4a",
    ),
    "rose": ThemePalette(
        key="rose",
        name="Stealth Crimson",
        swatch_hex="#f43f5e",
        bg_rgba=(16, 6, 10, 204),
        base_dot_rgba=(82, 36, 52, 115),
        dot_palette=("#f43f5e", "#fb7185", "#fda4af", "#f472b6", "#e11d48"),
        border_dark="#4c1326",
        grad_0="#e11d48",
        grad_1="#f43f5e",
        grad_2="#fda4af",
        grad_3="#fb7185",
        accent_hex="#f43f5e",
        accent_light_hex="#fb7185",
        accent_soft_text="#fecdd3",
        active_fg_hex="#2c0610",
        surface_bg="#1a0910",
        surface_rgba=(26, 9, 16, 160),
        card_rgba=(34, 12, 21, 155),
        card_hover_rgba=(46, 17, 29, 180),
        border_hex="#4d1e30",
        border_active_hex="#fb7185",
        text_hex="#fff1f2",
        muted_hex="#ad7f8e",
        hover_btn_hex="#3b1625",
    ),
    "neutral": ThemePalette(
        key="neutral",
        name="Studio Mono",
        swatch_hex="#94a3b8",
        bg_rgba=(14, 14, 16, 204),
        base_dot_rgba=(64, 66, 72, 115),
        dot_palette=("#94a3b8", "#cbd5e1", "#e2e8f0", "#64748b", "#f1f5f9"),
        border_dark="#2c2e33",
        grad_0="#64748b",
        grad_1="#94a3b8",
        grad_2="#e2e8f0",
        grad_3="#cbd5e1",
        accent_hex="#94a3b8",
        accent_light_hex="#cbd5e1",
        accent_soft_text="#e2e8f0",
        active_fg_hex="#0f172a",
        surface_bg="#161619",
        surface_rgba=(22, 22, 25, 160),
        card_rgba=(28, 28, 32, 155),
        card_hover_rgba=(38, 38, 44, 180),
        border_hex="#34363c",
        border_active_hex="#cbd5e1",
        text_hex="#f8fafc",
        muted_hex="#949aa6",
        hover_btn_hex="#2c2d33",
    ),
}

THEME_ORDER = ("emerald", "violet", "amber", "blue", "rose", "neutral")


def qcolor_rgba(rgba: tuple[int, int, int, int]) -> QColor:
    return QColor(rgba[0], rgba[1], rgba[2], rgba[3])


class ThemeManager(QObject):
    """Central theme controller broadcasting palette changes across all widgets."""

    theme_changed = pyqtSignal(object)

    def __init__(self, initial_key: str = "emerald"):
        super().__init__()
        self._palette = THEMES.get(initial_key, THEMES["emerald"])

    @property
    def palette(self) -> ThemePalette:
        return self._palette

    def set_theme(self, key: str) -> None:
        pal = THEMES.get(key)
        if pal is None or pal.key == self._palette.key:
            return
        self._palette = pal
        self.theme_changed.emit(pal)
