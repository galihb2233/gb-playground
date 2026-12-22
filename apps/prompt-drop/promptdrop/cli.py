"""Fast, zero-PyQt6 CLI for PromptDrop (`pdrop` / `promptdrop`)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from promptdrop import __version__
from promptdrop.clipboard import set_clipboard_text
from promptdrop.store import PromptStore


def _configure_stdio_utf8() -> None:
    """Prevent UnicodeEncodeError when printing emoji/Unicode on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _launch_or_focus_gui(store: PromptStore) -> str:
    """Focus existing GUI window if running, otherwise spawn it detached."""
    if store.is_gui_running():
        store.request_focus()
        return "focused"

    exe_path = Path(sys.executable)
    pythonw = exe_path.with_name("pythonw.exe")
    runner = str(pythonw if pythonw.exists() else exe_path)

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )

    subprocess.Popen(
        [runner, "-m", "promptdrop.gui"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
        env=os.environ.copy(),
    )
    return "launched"


def _cmd_push(args: argparse.Namespace, store: PromptStore) -> int:
    source_path: str | None = None
    content: str | None = None
    source = "cli"

    file_arg = args.file or args.pos_file
    if args.text is not None:
        content = args.text
    elif file_arg:
        path = Path(file_arg).expanduser()
        if not path.exists() or not path.is_file():
            print(f"Error: File not found: {path}", file=sys.stderr)
            return 1
        item = store.add_from_file(path, title=args.title, source="cli")
        content = item.content
        if args.copy:
            set_clipboard_text(item.content)
        if args.open:
            _launch_or_focus_gui(store)
        if args.json:
            print(json.dumps(item.to_dict(), ensure_ascii=False, indent=2))
        else:
            extra = []
            if args.copy:
                extra.append("copied")
            if args.open:
                extra.append("GUI notified")
            suffix = f" ({', '.join(extra)})" if extra else ""
            print(f"Added #{item.id}: {item.title} [{item.created_at}]{suffix}")
        return 0
    elif not sys.stdin.isatty():
        content = sys.stdin.read()
    else:
        print(
            "Error: No prompt provided.\n"
            "Usage:\n"
            '  pdrop push -t "Title" -m "Your prompt text"\n'
            "  pdrop push path/to/prompt.txt\n"
            '  echo "Your prompt" | pdrop push -t "Title"',
            file=sys.stderr,
        )
        return 1

    if content is None or not content.strip():
        print("Error: Prompt content is empty.", file=sys.stderr)
        return 1

    item = store.add_prompt(
        content=content,
        title=args.title,
        source=source,
        source_path=source_path,
    )
    if args.copy:
        set_clipboard_text(item.content)
    if args.open:
        _launch_or_focus_gui(store)

    if args.json:
        print(json.dumps(item.to_dict(), ensure_ascii=False, indent=2))
    else:
        extra = []
        if args.copy:
            extra.append("copied")
        if args.open:
            extra.append("GUI notified")
        suffix = f" ({', '.join(extra)})" if extra else ""
        print(f"Added #{item.id}: {item.title} [{item.created_at}]{suffix}")
    return 0


def _cmd_list(args: argparse.Namespace, store: PromptStore) -> int:
    items = store.list_prompts(limit=args.limit, search=args.search)
    if args.json:
        print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
        return 0

    if not items:
        print("No prompts saved yet.")
        return 0

    for idx, item in enumerate(items):
        marker = " *LATEST*" if idx == 0 else ""
        preview = " ".join(item.content.strip().split())
        if len(preview) > 72:
            preview = preview[:71].rstrip() + "…"
        print(f"#{item.id}{marker} | {item.created_at} | [{item.source.upper()}] {item.title}")
        print(f"    {preview}")
    return 0


def _cmd_get(args: argparse.Namespace, store: PromptStore) -> int:
    item = store.get_prompt(args.id)
    if item is None:
        label = f"#{args.id}" if args.id is not None else "latest"
        print(f"Error: Prompt {label} not found.", file=sys.stderr)
        return 1
    print(item.content, end="" if item.content.endswith("\n") else "\n")
    return 0


def _cmd_copy(args: argparse.Namespace, store: PromptStore) -> int:
    item = store.get_prompt(args.id)
    if item is None:
        label = f"#{args.id}" if args.id is not None else "latest"
        print(f"Error: Prompt {label} not found.", file=sys.stderr)
        return 1
    set_clipboard_text(item.content)
    print(f"Copied #{item.id}: {item.title} ({len(item.content)} chars)")
    return 0


def _cmd_delete(args: argparse.Namespace, store: PromptStore) -> int:
    if store.delete_prompt(args.id):
        print(f"Deleted #{args.id}.")
        return 0
    print(f"Error: Prompt #{args.id} not found.", file=sys.stderr)
    return 1


def _cmd_clear(args: argparse.Namespace, store: PromptStore) -> int:
    if not args.yes:
        reply = input("Delete ALL saved prompts? [y/N]: ").strip().lower()
        if reply not in {"y", "yes"}:
            print("Cancelled.")
            return 0
    count = store.clear_all()
    print(f"Deleted {count} prompt(s).")
    return 0


def _cmd_inbox(args: argparse.Namespace, store: PromptStore) -> int:
    inbox_path = store.inbox_dir
    print(str(inbox_path))
    if args.open:
        if sys.platform == "win32":
            os.startfile(str(inbox_path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(inbox_path)])
    return 0


def _cmd_open(args: argparse.Namespace, store: PromptStore) -> int:
    state = _launch_or_focus_gui(store)
    print(f"PromptDrop GUI {state}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdrop",
        description="PromptDrop CLI - inject, browse, and copy AI prompts.",
    )
    parser.add_argument(
        "-v", "--version", action="version", version=f"PromptDrop {__version__}"
    )

    sub = parser.add_subparsers(dest="command")

    p_push = sub.add_parser(
        "push",
        aliases=["add", "inject"],
        help="Add a new prompt from text, a .txt file, or stdin.",
    )
    p_push.add_argument("pos_file", nargs="?", help="Optional path to a .txt/.md file.")
    p_push.add_argument("-t", "--title", help="Optional title for the prompt.")
    p_push.add_argument("-m", "--text", help="Prompt text directly on the command line.")
    p_push.add_argument("-f", "--file", help="Path to a .txt/.md file to import.")
    p_push.add_argument(
        "-c", "--copy", action="store_true", help="Also copy the added prompt to clipboard."
    )
    p_push.add_argument(
        "--open", action="store_true", help="Launch or focus the PromptDrop GUI window."
    )
    p_push.add_argument("--json", action="store_true", help="Print the added prompt as JSON.")

    p_list = sub.add_parser("list", help="List saved prompts (newest first).")
    p_list.add_argument(
        "-n", "--limit", type=int, default=20, help="Maximum number of prompts (default: 20)."
    )
    p_list.add_argument("-q", "--search", help="Filter prompts by title/content/source.")
    p_list.add_argument("--json", action="store_true", help="Print results as JSON.")

    p_get = sub.add_parser("get", help="Print full text of a prompt (latest if ID omitted).")
    p_get.add_argument("id", nargs="?", type=int, help="Prompt ID (defaults to latest).")

    p_copy = sub.add_parser("copy", help="Copy a prompt to clipboard (latest if ID omitted).")
    p_copy.add_argument("id", nargs="?", type=int, help="Prompt ID (defaults to latest).")

    p_del = sub.add_parser("delete", help="Delete a prompt by ID.")
    p_del.add_argument("id", type=int, help="Prompt ID to delete.")

    p_clear = sub.add_parser("clear", help="Delete all saved prompts.")
    p_clear.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt.")

    p_inbox = sub.add_parser("inbox", help="Show the watched inbox folder path.")
    p_inbox.add_argument("--open", action="store_true", help="Open inbox folder in Explorer.")

    sub.add_parser("open", help="Launch or focus the PromptDrop desktop GUI.")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    store = PromptStore()

    command = args.command
    if command is None or command == "open":
        return _cmd_open(args, store)
    if command in {"push", "add", "inject"}:
        return _cmd_push(args, store)
    if command == "list":
        return _cmd_list(args, store)
    if command == "get":
        return _cmd_get(args, store)
    if command == "copy":
        return _cmd_copy(args, store)
    if command == "delete":
        return _cmd_delete(args, store)
    if command == "clear":
        return _cmd_clear(args, store)
    if command == "inbox":
        return _cmd_inbox(args, store)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
