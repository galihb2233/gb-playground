# GB Playground

Unified borderless PyQt6 desktop suite combining:

1. **Omni Prep** (`Ctrl+1`, Blue) — Prepare & reverse videos for Omni Flash 1.2 (24fps, speed math, bounce/ping-pong, sidecar JSON, history).
2. **Upscaler** (`Ctrl+2`, Green) — Batch upscale videos with Topaz Video AI (Rhea & Proteus, `1080p`/`4K`, `MP4 H.264` or `MOV ProRes 422 HQ`, YouTube-Music-style fading live log).
3. **PromptDrop** (`Ctrl+3`, Amber) — Drop `.txt` or paste prompts, live inbox watcher, instant copy, pin-on-top.

## Requirements (Windows)
- **Python 3.10+**
- **FFmpeg & FFprobe** available in `PATH` (for Omni Prep)
- *(Optional)* **Topaz Video AI** — if not installed on a PC, the **Upscaler** tab gracefully greys out while **Omni Prep** and **PromptDrop** continue to work normally.
- *(Optional)* **Voidtools Everything** (desktop app running in background) — powers the **Live Video Tracker** right-edge drawer (`Ctrl+T`) using the bundled `bin/es.exe` CLI (tracks the 10 newest `.mp4`/`.mov` files in `D:\Dropbox`, configurable per PC).

## Setup & Run
```powershell
git clone https://github.com/galihb2233/gb-playground.git
cd gb-playground
pip install -r requirements.txt
```

Then double-click **`GB Playground.bat`** (or `GB Playground.vbs` for silent launch without console), or run:
```powershell
python app.py
```

To add a Desktop shortcut with icon, double-click **`Create Desktop Shortcut.vbs`**.

## Notes
- Auto-collapses into a liquid squircle after 5 seconds of inactivity (shows live background render progress). Hover or click the squircle to expand back smoothly.
- Switching tabs never cancels background renders.
