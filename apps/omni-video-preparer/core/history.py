"""Persistent job history and .omni_meta.json sidecar management."""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SIDECAR_SUFFIX = ".omni_meta.json"
_STEM_CLEAN_RE = re.compile(
    r"(_prep_\d+fps_\d+f|_omni|_generated|_gen|_rev_[\d.]+fps_\d+f)+$",
    re.IGNORECASE,
)


@dataclass
class PrepRecord:
    """Metadata saved for every prepared clip so Reverser can auto-restore it."""

    id: str
    source_filename: str
    source_stem: str
    source_frames: int
    source_fps_rational: str
    source_fps_display: str
    target_frames: int
    padding_frames: int
    bounce_mode: str
    output_filename: str
    output_path: str
    created_at: str
    speed: float = 1.0
    speed_frames: int = 0
    kind: str = "prep"
    target_fps_display: str = "24"
    effects_summary: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_stem(filename: str) -> str:
    """Strip preparation/generation suffixes to match a generated clip back to its source."""
    stem = Path(filename).stem
    cleaned = _STEM_CLEAN_RE.sub("", stem)
    return cleaned.lower().strip("_- ")


def write_sidecar(output_video_path: str | Path, record: PrepRecord) -> Path:
    """Write a .omni_meta.json sidecar file adjacent to the prepared MP4."""
    out_path = Path(output_video_path)
    sidecar_path = out_path.with_name(f"{out_path.stem}{SIDECAR_SUFFIX}")
    sidecar_path.write_text(json.dumps(record.to_dict(), indent=2), encoding="utf-8")
    return sidecar_path


def read_sidecar_near(video_path: str | Path) -> Optional[dict]:
    """Check for an adjacent .omni_meta.json sidecar matching the given video path."""
    path = Path(video_path)
    direct = path.with_name(f"{path.stem}{SIDECAR_SUFFIX}")
    if direct.is_file():
        try:
            return json.loads(direct.read_text(encoding="utf-8"))
        except Exception:
            return None

    # Also check cleaned stem sidecar in the same folder
    cleaned = normalize_stem(path.name)
    if path.parent.is_dir():
        for candidate in path.parent.glob(f"*{SIDECAR_SUFFIX}"):
            if normalize_stem(candidate.name.replace(SIDECAR_SUFFIX, ".mp4")) == cleaned:
                try:
                    return json.loads(candidate.read_text(encoding="utf-8"))
                except Exception:
                    continue
    return None


class HistoryStore:
    """Thread-safe JSON store of prepared clips."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if not self.db_path.exists():
            self.db_path.write_text("[]", encoding="utf-8")

    def list_records(self) -> list[dict]:
        with self._lock:
            return self._read_unsafe()

    def add_record(
        self,
        *,
        source_filename: str,
        source_frames: int,
        source_fps_rational: str,
        source_fps_display: str,
        target_frames: int,
        bounce_mode: str,
        output_filename: str,
        output_path: str,
        speed: float = 1.0,
        speed_frames: int | None = None,
        kind: str = "prep",
        target_fps_display: str = "24",
        effects_summary: str = "",
    ) -> PrepRecord:
        effective_pre_pad = speed_frames if speed_frames is not None else source_frames
        record = PrepRecord(
            id=uuid.uuid4().hex[:12],
            source_filename=source_filename,
            source_stem=Path(source_filename).stem,
            source_frames=source_frames,
            source_fps_rational=source_fps_rational,
            source_fps_display=source_fps_display,
            target_frames=target_frames,
            padding_frames=max(0, target_frames - effective_pre_pad),
            bounce_mode=bounce_mode,
            output_filename=output_filename,
            output_path=output_path,
            created_at=datetime.now(timezone.utc).isoformat(),
            speed=speed,
            speed_frames=effective_pre_pad,
            kind=kind,
            target_fps_display=target_fps_display,
            effects_summary=effects_summary,
        )
        with self._lock:
            items = self._read_unsafe()
            items.insert(0, record.to_dict())
            # Keep most recent 500 records
            items = items[:500]
            self.db_path.write_text(json.dumps(items, indent=2), encoding="utf-8")
        return record

    def delete_record(self, record_id: str) -> bool:
        with self._lock:
            items = self._read_unsafe()
            filtered = [item for item in items if item.get("id") != record_id]
            if len(filtered) == len(items):
                return False
            self.db_path.write_text(json.dumps(filtered, indent=2), encoding="utf-8")
            return True

    def clear(self) -> None:
        with self._lock:
            self.db_path.write_text("[]", encoding="utf-8")

    def find_match(self, generated_filename: str, generated_path: str | Path | None = None) -> Optional[dict]:
        """Find best matching PrepRecord from sidecar or history for a generated clip."""
        if generated_path:
            sidecar = read_sidecar_near(generated_path)
            if sidecar:
                return {"match_type": "sidecar", "record": sidecar}

        items = [it for it in self.list_records() if it.get("kind", "prep") == "prep"]
        gen_name_lower = Path(generated_filename).name.lower()
        gen_stem_norm = normalize_stem(generated_filename)

        # 1. Exact prepared output filename match
        for item in items:
            if item.get("output_filename", "").lower() == gen_name_lower:
                return {"match_type": "exact_output", "record": item}

        # 2. Exact normalized stem match (e.g. shot01_prep_24fps_72f_omni.mp4 -> shot01)
        for item in items:
            src_norm = normalize_stem(item.get("source_filename", ""))
            if src_norm and src_norm == gen_stem_norm:
                return {"match_type": "stem_match", "record": item}

        # 3. Prefix containment match (e.g. shot01_v2_omni.mp4 contains shot01)
        for item in items:
            src_norm = normalize_stem(item.get("source_filename", ""))
            if src_norm and len(src_norm) >= 3 and (
                gen_stem_norm.startswith(src_norm) or src_norm in gen_stem_norm
            ):
                return {"match_type": "fuzzy_match", "record": item}

        return None

    def _read_unsafe(self) -> list[dict]:
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []
