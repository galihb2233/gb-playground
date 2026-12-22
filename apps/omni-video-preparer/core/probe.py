"""FFprobe video inspection helpers."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .frame_math import format_fps, fps_rational_str, parse_fps

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


@dataclass
class VideoInfo:
    """Metadata extracted from a video file via ffprobe."""

    path: str
    filename: str
    width: int
    height: int
    frame_count: int
    fps_num: int
    fps_den: int
    fps_rational: str
    fps_display: str
    duration_sec: float
    codec: str
    pix_fmt: str
    has_audio: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _run_ffprobe(args: list[str]) -> dict:
    cmd = ["ffprobe", "-v", "error", "-of", "json", *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed ({proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout or "{}")


def _pick_fps(stream: dict) -> tuple[int, int]:
    """Select the cleanest rational FPS from ffprobe stream metadata."""
    candidates = [stream.get("r_frame_rate"), stream.get("avg_frame_rate")]
    parsed: list[tuple[int, int]] = []
    for raw in candidates:
        if not raw or raw in ("0/0", "N/A"):
            continue
        try:
            num, den = parse_fps(raw)
            if 0 < (num / den) <= 240:
                parsed.append((num, den))
        except ValueError:
            continue

    if parsed:
        # Prefer avg_frame_rate if r_frame_rate looks abnormal or differs sharply on VFR;
        # otherwise r_frame_rate is the canonical stream rate.
        return parsed[0]

    # Fallback if stream had >240 r_frame_rate (e.g. 1000/1 VFR timebase)
    for raw in candidates:
        if not raw or raw in ("0/0", "N/A"):
            continue
        try:
            return parse_fps(raw)
        except ValueError:
            continue

    return (24, 1)


def probe_video(video_path: str | Path) -> VideoInfo:
    """Inspect a video file and return exact frame count, rational FPS, and stream info."""
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"Video file not found: {path}")

    data = _run_ffprobe(["-show_streams", "-show_format", str(path)])
    streams = data.get("streams", [])
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    if not video_streams:
        raise ValueError(f"No video stream found in {path.name}")

    v = video_streams[0]
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    fps_num, fps_den = _pick_fps(v)

    nb_frames_raw = v.get("nb_frames")
    frame_count: int | None = None
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        frame_count = int(nb_frames_raw)

    # Fallback: count decoded frames when container header lacks nb_frames (e.g. MKV/WebM)
    if not frame_count or frame_count <= 0:
        counted = _run_ffprobe(
            ["-select_streams", "v:0", "-count_frames", "-show_entries", "stream=nb_read_frames", str(path)]
        )
        c_streams = counted.get("streams", [])
        if c_streams and str(c_streams[0].get("nb_read_frames", "")).isdigit():
            frame_count = int(c_streams[0]["nb_read_frames"])

    if not frame_count or frame_count <= 0:
        # Last resort estimate from duration * fps
        dur_raw = v.get("duration") or data.get("format", {}).get("duration") or "0"
        dur_val = float(dur_raw)
        frame_count = max(1, round(dur_val * (fps_num / fps_den)))

    duration_sec = frame_count * (fps_den / fps_num)

    return VideoInfo(
        path=str(path.resolve()),
        filename=path.name,
        width=int(v.get("width") or 0),
        height=int(v.get("height") or 0),
        frame_count=frame_count,
        fps_num=fps_num,
        fps_den=fps_den,
        fps_rational=fps_rational_str(fps_num, fps_den),
        fps_display=format_fps(fps_num, fps_den),
        duration_sec=round(duration_sec, 4),
        codec=str(v.get("codec_name") or "unknown"),
        pix_fmt=str(v.get("pix_fmt") or "unknown"),
        has_audio=has_audio,
    )
