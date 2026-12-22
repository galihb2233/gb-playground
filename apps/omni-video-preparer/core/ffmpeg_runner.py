"""FFmpeg filtergraph builders and execution for Preparer and Reverser."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

from .frame_math import (
    BounceSegment,
    build_bounce_plan,
    calc_speed_frames,
    calc_target_frames,
    fps_rational_str,
    parse_fps,
    parse_speed,
)
from .probe import VideoInfo, probe_video

DEFAULT_BITRATE = "20M"
DEFAULT_MAXRATE = "25M"
DEFAULT_BUFSIZE = "40M"


def _even_dim_filter(width: int, height: int) -> str:
    """Return a padding filter only if dimensions are odd (required for yuv420p)."""
    if width > 0 and height > 0 and (width % 2 != 0 or height % 2 != 0):
        return ",pad=ceil(iw/2)*2:ceil(ih/2)*2"
    return ""


def _speed_filter_chain(speed: float, base_frames: int, fps_num: int, fps_den: int) -> tuple[str, int]:
    """Build deterministic speed-change filter chain and return (filter_str, out_frames)."""
    if abs(speed - 1.0) < 1e-6:
        return "", base_frames
    out_frames = calc_speed_frames(base_frames, speed)
    fps_expr = f"{fps_num}/{fps_den}" if fps_den != 1 else str(fps_num)
    tb_expr = f"{fps_den}/{fps_num}"
    chain = (
        f"settb=expr={tb_expr},setpts=N/({speed:.8g}),fps={fps_expr},"
        f"tpad=stop_mode=clone:stop=2,trim=start_frame=0:end_frame={out_frames},setpts=PTS-STARTPTS"
    )
    return chain, out_frames


def build_prepare_filtergraph(
    source_frames: int,
    target_frames: int,
    bounce_mode: str = "mirror_repeat",
    width: int = 0,
    height: int = 0,
    target_fps_num: int = 24,
    target_fps_den: int = 1,
    speed: float = 1.0,
) -> tuple[str, list[BounceSegment]]:
    """Build the FFmpeg filter_complex string for speed + 1:1 24fps + bounce padding."""
    speed_chain, speed_frames = _speed_filter_chain(
        speed, source_frames, target_fps_num, target_fps_den
    )
    segments = build_bounce_plan(speed_frames, target_frames, mode=bounce_mode)
    even_fix = _even_dim_filter(width, height)
    tb_expr = f"{target_fps_den}/{target_fps_num}"

    prefix_parts: list[str] = []
    in_label = "[0:v]"
    if speed_chain:
        prefix_parts.append(f"[0:v]{speed_chain}[sp]")
        in_label = "[sp]"

    # Freeze-last (or single-frame repeat) uses tpad cleanly without reverse/concat
    if len(segments) == 2 and segments[1].repeat_count > 1:
        pad_count = segments[1].repeat_count
        prefix_parts.append(
            f"{in_label}tpad=stop_mode=clone:stop={pad_count}"
            f"{even_fix},settb=expr={tb_expr},setpts=N[v]"
        )
        return ";".join(prefix_parts), segments

    if len(segments) == 1:
        seg = segments[0]
        if seg.end_frame < speed_frames:
            prefix_parts.append(
                f"{in_label}trim=start_frame={seg.start_frame}:end_frame={seg.end_frame}"
                f"{even_fix},settb=expr={tb_expr},setpts=N[v]"
            )
        else:
            prefix_parts.append(f"{in_label}null{even_fix},settb=expr={tb_expr},setpts=N[v]")
        return ";".join(prefix_parts), segments

    # Multi-segment bounce plan: split -> per-segment trim (+ reverse) -> concat -> 1:1 24fps PTS
    split_labels = [f"[s{i}]" for i in range(len(segments))]
    parts: list[str] = [*prefix_parts, f"{in_label}split={len(segments)}{''.join(split_labels)}"]

    concat_inputs: list[str] = []
    for i, seg in enumerate(segments):
        chain = [f"trim=start_frame={seg.start_frame}:end_frame={seg.end_frame}", "setpts=PTS-STARTPTS"]
        if seg.reverse:
            chain.extend(["reverse", "setpts=PTS-STARTPTS"])
        if seg.repeat_count > 1:
            # Used when speed_frames == 1
            chain.append(f"tpad=stop_mode=clone:stop={seg.repeat_count - 1}")
        out_label = f"[p{i}]"
        parts.append(f"[s{i}]{','.join(chain)}{out_label}")
        concat_inputs.append(out_label)

    parts.append(
        f"{''.join(concat_inputs)}concat=n={len(segments)}:v=1:a=0"
        f"{even_fix},settb=expr={tb_expr},setpts=N[v]"
    )
    return ";".join(parts), segments


def build_reverse_filtergraph(
    target_fps_num: int,
    target_fps_den: int,
    keep_frames: Optional[int] = None,
    width: int = 0,
    height: int = 0,
    speed: float = 1.0,
    input_frames: Optional[int] = None,
) -> str:
    """Build the FFmpeg filter_complex string for optional trim + speed + 1:1 FPS restore."""
    even_fix = _even_dim_filter(width, height)
    tb_expr = f"{target_fps_den}/{target_fps_num}"
    steps: list[str] = []
    post_trim_frames = keep_frames if (keep_frames is not None and keep_frames >= 1) else input_frames
    if keep_frames is not None and keep_frames >= 1:
        steps.append(f"trim=start_frame=0:end_frame={keep_frames},setpts=PTS-STARTPTS")

    if abs(speed - 1.0) >= 1e-6 and post_trim_frames is not None:
        speed_chain, _ = _speed_filter_chain(speed, post_trim_frames, target_fps_num, target_fps_den)
        if speed_chain:
            steps.append(speed_chain)

    body = ",".join(steps) if steps else "null"
    return f"[0:v]{body}{even_fix},settb=expr={tb_expr},setpts=N[v]"


class JobCancelledError(RuntimeError):
    """Raised when an FFmpeg job is explicitly cancelled by the user."""


def _run_ffmpeg_with_progress(
    cmd: list[str],
    expected_frames: int,
    on_progress: Optional[Callable[[float, int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Run FFmpeg with -progress pipe:1 and emit normalized 0..100 progress callbacks."""
    with subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    ) as proc:
        stderr_chunks: list[str] = []

        def _drain_stderr() -> None:
            if proc.stderr is not None:
                stderr_chunks.append(proc.stderr.read())

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        cancelled = False
        if proc.stdout is not None:
            for line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    proc.terminate()
                    break
                line = line.strip()
                if line.startswith("frame=") and on_progress is not None:
                    val = line.split("=", 1)[1].strip()
                    if val.isdigit():
                        done = int(val)
                        pct = min(99.0, (done / max(1, expected_frames)) * 100.0)
                        on_progress(pct, done, expected_frames)

        stderr_thread.join()
        stderr_text = "".join(stderr_chunks)
        ret = proc.wait()
    if cancelled or (cancel_event is not None and cancel_event.is_set()):
        raise JobCancelledError("Cancelled by user.")
    if ret != 0:
        raise RuntimeError(f"FFmpeg failed ({ret}): {stderr_text.strip()}")
    if on_progress is not None:
        on_progress(100.0, expected_frames, expected_frames)


def prepare_video(
    input_path: str | Path,
    output_path: str | Path,
    *,
    bounce_mode: str = "mirror_repeat",
    add_extra_second: bool = False,
    custom_target_frames: Optional[int] = None,
    speed: float | str = 1.0,
    bitrate: str = DEFAULT_BITRATE,
    video_info: Optional[VideoInfo] = None,
    on_progress: Optional[Callable[[float, int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Convert any video to 1:1 24 fps with optional speed scaling and bounce padding."""
    src = Path(input_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    info = video_info or probe_video(src)
    speed_val = parse_speed(speed)
    speed_frames = calc_speed_frames(info.frame_count, speed_val)
    target_frames = calc_target_frames(
        speed_frames,
        add_extra_second=add_extra_second,
        custom_target_frames=custom_target_frames,
    )

    fc, segments = build_prepare_filtergraph(
        source_frames=info.frame_count,
        target_frames=target_frames,
        bounce_mode=bounce_mode,
        width=info.width,
        height=info.height,
        target_fps_num=24,
        target_fps_den=1,
        speed=speed_val,
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-filter_complex",
        fc,
        "-map",
        "[v]",
        "-an",
        "-fps_mode",
        "cfr",
        "-r",
        "24",
        "-c:v",
        "libx264",
        "-b:v",
        bitrate,
        "-maxrate",
        DEFAULT_MAXRATE,
        "-bufsize",
        DEFAULT_BUFSIZE,
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(dst),
    ]

    try:
        _run_ffmpeg_with_progress(
            cmd,
            expected_frames=target_frames,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    except JobCancelledError:
        dst.unlink(missing_ok=True)
        raise
    out_info = probe_video(dst)

    return {
        "input": info.to_dict(),
        "output": out_info.to_dict(),
        "speed": speed_val,
        "speed_frames": speed_frames,
        "target_frames": target_frames,
        "padding_frames": max(0, target_frames - speed_frames),
        "bounce_mode": bounce_mode,
        "segments": len(segments),
    }


def reverse_video(
    input_path: str | Path,
    output_path: str | Path,
    *,
    target_fps: str | int | float,
    delete_padding: bool = True,
    keep_frames: Optional[int] = None,
    trim_last_frames: Optional[int] = None,
    speed: float | str = 1.0,
    bitrate: str = DEFAULT_BITRATE,
    video_info: Optional[VideoInfo] = None,
    on_progress: Optional[Callable[[float, int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Restore generated video to target FPS (with optional padding trim & speed scaling)."""
    src = Path(input_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    info = video_info or probe_video(src)
    fps_num, fps_den = parse_fps(target_fps)
    fps_str = fps_rational_str(fps_num, fps_den)
    speed_val = parse_speed(speed)

    resolved_keep: Optional[int] = None
    if delete_padding:
        if keep_frames is not None:
            resolved_keep = max(1, min(int(keep_frames), info.frame_count))
        elif trim_last_frames is not None:
            resolved_keep = max(1, info.frame_count - max(0, int(trim_last_frames)))

    post_trim_frames = resolved_keep if resolved_keep is not None else info.frame_count
    expected_frames = calc_speed_frames(post_trim_frames, speed_val)

    fc = build_reverse_filtergraph(
        target_fps_num=fps_num,
        target_fps_den=fps_den,
        keep_frames=resolved_keep,
        width=info.width,
        height=info.height,
        speed=speed_val,
        input_frames=info.frame_count,
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-filter_complex",
        fc,
        "-map",
        "[v]",
        "-an",
        "-fps_mode",
        "cfr",
        "-r",
        fps_str,
        "-c:v",
        "libx264",
        "-b:v",
        bitrate,
        "-maxrate",
        DEFAULT_MAXRATE,
        "-bufsize",
        DEFAULT_BUFSIZE,
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(dst),
    ]

    try:
        _run_ffmpeg_with_progress(
            cmd,
            expected_frames=expected_frames,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )
    except JobCancelledError:
        dst.unlink(missing_ok=True)
        raise
    out_info = probe_video(dst)

    return {
        "input": info.to_dict(),
        "output": out_info.to_dict(),
        "target_fps": fps_str,
        "deleted_padding": delete_padding and resolved_keep is not None,
        "kept_frames": out_info.frame_count,
        "trimmed_frames": info.frame_count - out_info.frame_count,
    }
