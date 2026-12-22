"""SQLite storage, atomic notification stamp, and inbox ingestion for PromptDrop."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


INBOX_EXTENSIONS = {".txt", ".md"}
TITLE_MAX_LEN = 60
GUI_HEARTBEAT_TTL_SEC = 4.0


def get_data_dir() -> Path:
    """Resolve and ensure PromptDrop's data directory and inbox subdirectories."""
    env_home = os.environ.get("PROMPTDROP_HOME", "").strip()
    if env_home:
        base = Path(env_home).expanduser()
    else:
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            base = Path(local_app_data) / "PromptDrop"
        else:
            base = Path.home() / ".promptdrop"

    base.mkdir(parents=True, exist_ok=True)
    (base / "inbox").mkdir(parents=True, exist_ok=True)
    (base / "inbox" / "imported").mkdir(parents=True, exist_ok=True)
    return base


def _derive_title(content: str, source_path: str | None = None) -> str:
    """Derive a readable title from source filename or first non-empty content line."""
    if source_path:
        stem = Path(source_path).stem.strip()
        if stem:
            return stem[:TITLE_MAX_LEN]

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line:
            if len(line) > TITLE_MAX_LEN:
                return line[: TITLE_MAX_LEN - 1].rstrip() + "…"
            return line

    return "Untitled Prompt"


def _read_text_file(path: Path) -> str:
    """Read text file trying utf-8-sig, cp1252, then latin-1."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass(slots=True)
class PromptItem:
    id: int
    title: str
    content: str
    created_at: str
    source: str = "cli"
    source_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PromptStore:
    """Thread- and multi-process-safe SQLite prompt store with WAL mode."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else get_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_dir = self.data_dir / "inbox"
        self.imported_dir = self.inbox_dir / "imported"
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.imported_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "prompts.db"
        self.notify_path = self.data_dir / "notify.stamp"
        self.heartbeat_path = self.data_dir / "gui.pid"

        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS prompts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'cli',
                    source_path TEXT
                )
                """
            )
            conn.commit()

    def _write_notify(self, payload: dict[str, Any]) -> None:
        """Atomically update notify.stamp so running GUI detects updates immediately."""
        data = json.dumps(payload, ensure_ascii=False)
        tmp_path = self.data_dir / f"notify.{os.getpid()}.{time.time_ns()}.tmp"
        try:
            tmp_path.write_text(data, encoding="utf-8")
            os.replace(tmp_path, self.notify_path)
        except OSError:
            try:
                self.notify_path.write_text(data, encoding="utf-8")
            except OSError:
                pass
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    def read_notify(self) -> dict[str, Any] | None:
        """Read current notify.stamp JSON if present and valid."""
        try:
            if not self.notify_path.exists():
                return None
            raw = self.notify_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def request_focus(self) -> None:
        """Signal a running GUI window to come to the foreground."""
        self._write_notify({"event": "focus", "ts": time.time()})

    def write_gui_heartbeat(self, pid: int | None = None) -> None:
        """Record running GUI PID and timestamp."""
        payload = {"pid": pid if pid is not None else os.getpid(), "ts": time.time()}
        tmp_path = self.data_dir / f"gui.{os.getpid()}.tmp"
        try:
            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp_path, self.heartbeat_path)
        except OSError:
            try:
                self.heartbeat_path.write_text(json.dumps(payload), encoding="utf-8")
            except OSError:
                pass

    def clear_gui_heartbeat(self, pid: int | None = None) -> None:
        """Remove GUI heartbeat if owned by this process."""
        target_pid = pid if pid is not None else os.getpid()
        try:
            if not self.heartbeat_path.exists():
                return
            data = json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
            if data.get("pid") == target_pid:
                self.heartbeat_path.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def is_gui_running(self, max_age_sec: float = GUI_HEARTBEAT_TTL_SEC) -> bool:
        """Return True if a GUI heartbeat was updated recently."""
        try:
            if not self.heartbeat_path.exists():
                return False
            data = json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
            ts = float(data.get("ts", 0.0))
            return (time.time() - ts) <= max_age_sec
        except (OSError, ValueError, TypeError):
            return False

    def add_prompt(
        self,
        content: str,
        title: str | None = None,
        source: str = "cli",
        source_path: str | None = None,
    ) -> PromptItem:
        """Insert a new prompt and emit an atomic notify stamp."""
        clean_title = (title or "").strip() or _derive_title(content, source_path)
        created_at = datetime.now().astimezone().isoformat(timespec="seconds")

        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT INTO prompts (title, content, created_at, source, source_path)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_title, content, created_at, source, source_path),
            )
            prompt_id = int(cur.lastrowid)
            conn.commit()

        item = PromptItem(
            id=prompt_id,
            title=clean_title,
            content=content,
            created_at=created_at,
            source=source,
            source_path=source_path,
        )
        self._write_notify({"event": "add", "id": item.id, "ts": time.time()})
        return item

    def add_from_file(
        self,
        path: Path | str,
        title: str | None = None,
        source: str = "import",
    ) -> PromptItem:
        """Read a text file and add its contents to the store."""
        file_path = Path(path).expanduser().resolve()
        content = _read_text_file(file_path)
        return self.add_prompt(
            content=content,
            title=title,
            source=source,
            source_path=str(file_path),
        )

    def list_prompts(
        self,
        limit: int | None = None,
        search: str | None = None,
    ) -> list[PromptItem]:
        """Return prompts newest-first (ORDER BY id DESC)."""
        query = "SELECT id, title, content, created_at, source, source_path FROM prompts"
        params: list[Any] = []

        if search and search.strip():
            needle = f"%{search.strip()}%"
            query += " WHERE title LIKE ? OR content LIKE ? OR source LIKE ?"
            params.extend([needle, needle, needle])

        query += " ORDER BY id DESC"

        if limit is not None and limit > 0:
            query += " LIMIT ?"
            params.append(int(limit))

        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()

        return [
            PromptItem(
                id=row["id"],
                title=row["title"],
                content=row["content"],
                created_at=row["created_at"],
                source=row["source"],
                source_path=row["source_path"],
            )
            for row in rows
        ]

    def get_prompt(self, prompt_id: int | None = None) -> PromptItem | None:
        """Return a specific prompt by ID, or the latest prompt if ID is None."""
        with closing(self._connect()) as conn:
            if prompt_id is None:
                row = conn.execute(
                    "SELECT id, title, content, created_at, source, source_path "
                    "FROM prompts ORDER BY id DESC LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, title, content, created_at, source, source_path "
                    "FROM prompts WHERE id = ?",
                    (int(prompt_id),),
                ).fetchone()

        if row is None:
            return None
        return PromptItem(
            id=row["id"],
            title=row["title"],
            content=row["content"],
            created_at=row["created_at"],
            source=row["source"],
            source_path=row["source_path"],
        )

    def delete_prompt(self, prompt_id: int) -> bool:
        """Delete a single prompt by ID. Returns True if a row was deleted."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM prompts WHERE id = ?", (int(prompt_id),))
            conn.commit()
            deleted = cur.rowcount > 0
        if deleted:
            self._write_notify({"event": "delete", "id": int(prompt_id), "ts": time.time()})
        return deleted

    def clear_all(self) -> int:
        """Delete all prompts. Returns the number of removed rows."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM prompts")
            conn.commit()
            count = int(cur.rowcount)
        if count > 0:
            self._write_notify({"event": "clear", "ts": time.time()})
        return count

    def get_latest_state(self) -> tuple[int, int]:
        """Return (max_id, total_count) for lightweight change polling."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id, COUNT(*) AS cnt FROM prompts"
            ).fetchone()
        return int(row["max_id"]), int(row["cnt"])

    def _unique_imported_path(self, filename: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate = self.imported_dir / f"{stamp}_{filename}"
        counter = 1
        stem = candidate.stem
        suffix = candidate.suffix
        while candidate.exists():
            candidate = self.imported_dir / f"{stem}_{counter}{suffix}"
            counter += 1
        return candidate

    def ingest_inbox(self) -> list[PromptItem]:
        """Import non-empty .txt/.md files from inbox/ and archive them into inbox/imported/."""
        imported: list[PromptItem] = []
        try:
            entries = sorted(
                (p for p in self.inbox_dir.iterdir() if p.is_file()),
                key=lambda p: p.stat().st_mtime,
            )
        except OSError:
            return imported

        for entry in entries:
            if entry.suffix.lower() not in INBOX_EXTENSIONS:
                continue
            try:
                stat = entry.stat()
                if stat.st_size == 0:
                    continue
                content = _read_text_file(entry)
            except (PermissionError, OSError):
                # File may still be written by another process; retry on next poll.
                continue

            if not content.strip():
                continue

            item = self.add_prompt(
                content=content,
                title=entry.stem.strip() or None,
                source="inbox",
                source_path=str(entry),
            )
            imported.append(item)

            dest = self._unique_imported_path(entry.name)
            try:
                shutil.move(str(entry), str(dest))
            except OSError:
                # If moving fails (e.g. locked), leave in place for manual check rather than losing data.
                pass

        return imported
