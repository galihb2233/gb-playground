"""Frame math, FPS parsing, and bounce-padding sequence planning."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

BOUNCE_MODES = ("mirror_repeat", "smooth_ping_pong", "freeze_last")

_KNOWN_NTSC_FPS: dict[str, tuple[int, int]] = {
    "23.976": (24000, 1001),
    "23.98": (24000, 1001),
    "29.97": (30000, 1001),
    "47.952": (48000, 1001),
    "59.94": (60000, 1001),
    "119.88": (120000, 1001),
}


@dataclass(frozen=True)
class BounceSegment:
    """Represents a contiguous slice of source frames [start_frame, end_frame)."""

    start_frame: int
    end_frame: int
    reverse: bool = False
    repeat_count: int = 1

    @property
    def slice_length(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def output_frames(self) -> int:
        return self.slice_length * self.repeat_count


def parse_fps(value: str | int | float) -> tuple[int, int]:
    """Parse an FPS string, number, or rational 'num/den' into reduced (num, den)."""
    if isinstance(value, (int, float)):
        raw = str(value).strip()
    elif isinstance(value, str):
        raw = value.strip()
    else:
        raise ValueError(f"Unsupported FPS value: {value!r}")

    if not raw:
        raise ValueError("FPS value cannot be empty.")

    if raw in _KNOWN_NTSC_FPS:
        return _KNOWN_NTSC_FPS[raw]

    if "/" in raw:
        parts = raw.split("/")
        if len(parts) != 2:
            raise ValueError(f"Invalid rational FPS: {raw!r}")
        num = int(parts[0].strip())
        den = int(parts[1].strip())
        if num <= 0 or den <= 0:
            raise ValueError(f"FPS numerator and denominator must be positive: {raw!r}")
        frac = Fraction(num, den)
        return frac.numerator, frac.denominator

    frac = Fraction(raw).limit_denominator(100000)
    if frac <= 0:
        raise ValueError(f"FPS must be positive: {raw!r}")
    return frac.numerator, frac.denominator


def format_fps(num: int, den: int) -> str:
    """Format a rational FPS into a concise human-readable string."""
    if den == 1:
        return str(num)
    val = num / den
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.3f}"


def fps_rational_str(num: int, den: int) -> str:
    """Return exact 'num/den' string for FFmpeg arguments."""
    return f"{num}/{den}" if den != 1 else str(num)


def parse_speed(value: str | int | float | None) -> float:
    """Parse a speed multiplier (e.g. '0.5', '0,75x', '2x') into a positive float."""
    if value is None or value == "":
        return 1.0
    if isinstance(value, (int, float)):
        speed = float(value)
    elif isinstance(value, str):
        cleaned = value.strip().lower().rstrip("x").strip().replace(",", ".")
        if not cleaned:
            return 1.0
        if "/" in cleaned:
            parts = cleaned.split("/")
            if len(parts) != 2:
                raise ValueError(f"Invalid speed fraction: {value!r}")
            speed = float(parts[0]) / float(parts[1])
        else:
            speed = float(cleaned)
    else:
        raise ValueError(f"Unsupported speed value: {value!r}")

    if speed <= 0:
        raise ValueError(f"Speed multiplier must be > 0, got {value!r}")
    return speed


def calc_speed_frames(frames: int, speed: float = 1.0) -> int:
    """Compute frame count after applying speed multiplier (<1 slows down, >1 speeds up)."""
    if frames < 1:
        raise ValueError(f"frames must be >= 1, got {frames}")
    if speed <= 0:
        raise ValueError(f"speed must be > 0, got {speed}")
    if abs(speed - 1.0) < 1e-6:
        return frames
    return max(1, round(frames / speed))


def calc_target_frames(
    source_frames: int,
    add_extra_second: bool = False,
    custom_target_frames: int | None = None,
) -> int:
    """Compute target frame count for 24 fps Omni Flash 1.2 (multiple of 24, >= 72)."""
    if source_frames < 1:
        raise ValueError(f"source_frames must be >= 1, got {source_frames}")

    if custom_target_frames is not None:
        custom = int(custom_target_frames)
        if custom < 1:
            raise ValueError(f"custom_target_frames must be >= 1, got {custom}")
        return custom

    base = max(72, math.ceil(source_frames / 24) * 24)
    if add_extra_second:
        base += 24
    return base


def build_bounce_plan(
    source_frames: int,
    target_frames: int,
    mode: str = "mirror_repeat",
) -> list[BounceSegment]:
    """Build minimal contiguous frame segments to reach target_frames using bounce padding."""
    if source_frames < 1:
        raise ValueError(f"source_frames must be >= 1, got {source_frames}")
    if target_frames < 1:
        raise ValueError(f"target_frames must be >= 1, got {target_frames}")
    if mode not in BOUNCE_MODES:
        raise ValueError(f"Unsupported bounce mode {mode!r}; expected one of {BOUNCE_MODES}")

    if target_frames <= source_frames:
        return [BounceSegment(start_frame=0, end_frame=target_frames, reverse=False)]

    segments: list[BounceSegment] = [
        BounceSegment(start_frame=0, end_frame=source_frames, reverse=False)
    ]
    remaining = target_frames - source_frames

    if mode == "freeze_last" or source_frames == 1:
        segments.append(
            BounceSegment(
                start_frame=source_frames - 1,
                end_frame=source_frames,
                reverse=False,
                repeat_count=remaining,
            )
        )
        return segments

    going_reverse = True
    while remaining > 0:
        if mode == "mirror_repeat":
            take = min(remaining, source_frames)
            if going_reverse:
                segments.append(
                    BounceSegment(
                        start_frame=source_frames - take,
                        end_frame=source_frames,
                        reverse=True,
                    )
                )
            else:
                segments.append(
                    BounceSegment(
                        start_frame=0,
                        end_frame=take,
                        reverse=False,
                    )
                )
        else:  # smooth_ping_pong
            take = min(remaining, source_frames - 1)
            if going_reverse:
                end = source_frames - 1
                segments.append(
                    BounceSegment(
                        start_frame=end - take,
                        end_frame=end,
                        reverse=True,
                    )
                )
            else:
                segments.append(
                    BounceSegment(
                        start_frame=1,
                        end_frame=1 + take,
                        reverse=False,
                    )
                )

        remaining -= take
        going_reverse = not going_reverse

    return segments


def expand_bounce_plan(segments: list[BounceSegment]) -> list[int]:
    """Expand BounceSegment list into explicit 0-based source frame indices (useful for tests/UI)."""
    indices: list[int] = []
    for seg in segments:
        seq = list(range(seg.start_frame, seg.end_frame))
        if seg.reverse:
            seq.reverse()
        for _ in range(seg.repeat_count):
            indices.extend(seq)
    return indices
