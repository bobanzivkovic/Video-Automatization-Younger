"""
Dashboard 2.0 — Video Automation Pipeline
Run: python dashboard.py  →  http://localhost:7777
"""

import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from dotenv import load_dotenv, set_key

# ── Setup ─────────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
ENV_FILE = BASE_DIR / ".env"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
COSTS_FILE = DATA_DIR / "costs.json"
load_dotenv(ENV_FILE)

app = FastAPI(title="Video Automation Dashboard")
HTML_FILE = BASE_DIR / "templates" / "index.html"

output_dir = BASE_DIR / "output"
output_dir.mkdir(exist_ok=True)
app.mount("/output", StaticFiles(directory=str(output_dir)), name="output")

# Track server start time for uptime
SERVER_START = datetime.now()

# ── Shared state ──────────────────────────────────────────────────────────────
state = {
    "running": False,
    "current_step": 0,
    "step_statuses": {},
    "last_run_date": None,
    "last_run_success": None,
    "logs": [],
}

ws_clients: list[WebSocket] = []

# ── Pipeline step definitions ─────────────────────────────────────────────────
STEPS = {
    1:  {"name": "Topic",         "desc": "Generates a unique, science-backed topic using Claude Sonnet 4.6"},
    2:  {"name": "Script",        "desc": "Writes voiceover script + visual scene concepts"},
    3:  {"name": "Image Prompts", "desc": "Creates detailed Nano Banana 2 prompts per scene"},
    4:  {"name": "Images + VO + Music", "desc": "Generates images, voiceover, and downloads music in parallel"},
    5:  {"name": "Video Clips",   "desc": "Animates each image via Kling v3 Pro (Fal.ai)"},
    6:  {"name": "Merge",         "desc": "Concatenates all clips into one silent video (local ffmpeg)"},
    7:  {"name": "Audio Mix",     "desc": "Mixes voiceover + background music (local ffmpeg)"},
    8:  {"name": "Captions",      "desc": "Burns word-by-word captions via Fal.ai auto-subtitle"},
    9:  {"name": "Notion Log",    "desc": "Logs run metadata to your Notion database"},
}

# ── WebSocket helpers ─────────────────────────────────────────────────────────
async def broadcast(msg: dict):
    dead = []
    for ws in ws_clients:
        try:
            await ws.send_text(json.dumps(msg))
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in ws_clients:
            ws_clients.remove(ws)

def detect_step(line: str) -> int | None:
    line_lower = line.lower()
    patterns = {
        1: ["step 1:", "topic generation"],
        2: ["step 2:", "script generation"],
        3: ["step 3:", "image prompt"],
        4: ["step 4a", "step 4b", "step 4c", "images + voiceover + music"],
        5: ["step 5:", "video clip generation"],
        6: ["step 6:", "merge video"],
        7: ["step 7:", "audio mix"],
        8: ["step 8:", "caption burn"],
        9: ["step 9:", "notion log"],
    }
    for step, keywords in patterns.items():
        if any(kw in line_lower for kw in keywords):
            return step
    return None

# ── Pipeline runner ───────────────────────────────────────────────────────────
async def execute_pipeline(script_name: str = "main.py", extra_env: dict = None):
    state["running"] = True
    state["current_step"] = 0
    state["step_statuses"] = {i: "pending" for i in range(1, 10)}
    state["logs"] = []
    state["last_run_date"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    await broadcast({"type": "pipeline_start"})

    import os as _os
    run_env = {**_os.environ, **(extra_env or {})}

    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(BASE_DIR / script_name),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(BASE_DIR),
            env=run_env,
        )

        async for raw_line in process.stdout:
            line = raw_line.decode("utf-8", errors="replace").rstrip()
            state["logs"].append(line)
            if len(state["logs"]) > 500:
                state["logs"] = state["logs"][-500:]

            step = detect_step(line)
            if step:
                if state["current_step"] and state["current_step"] != step:
                    state["step_statuses"][state["current_step"]] = "done"
                state["current_step"] = step
                state["step_statuses"][step] = "running"

            if "pipeline failed" in line.lower():
                if state["current_step"]:
                    state["step_statuses"][state["current_step"]] = "error"

            await broadcast({
                "type": "log",
                "line": line,
                "step_statuses": state["step_statuses"],
                "current_step": state["current_step"],
            })

        await process.wait()
        success = process.returncode == 0
        if state["current_step"]:
            state["step_statuses"][state["current_step"]] = "done" if success else "error"
        state["last_run_success"] = success
        await broadcast({"type": "pipeline_end", "success": success, "step_statuses": state["step_statuses"]})

    except Exception as e:
        await broadcast({"type": "pipeline_end", "success": False, "error": str(e), "step_statuses": state["step_statuses"]})
    finally:
        state["running"] = False
        state["current_step"] = 0

# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(HTML_FILE.read_text(encoding="utf-8"))

@app.get("/api/status")
async def get_status():
    uptime_sec = int((datetime.now() - SERVER_START).total_seconds())
    uptime_days = uptime_sec // 86400
    uptime_hours = (uptime_sec % 86400) // 3600
    return JSONResponse({
        **state,
        "steps": STEPS,
        "uptime_sec": uptime_sec,
        "uptime_display": f"{uptime_days}d {uptime_hours}h" if uptime_days > 0 else f"{uptime_hours}h {(uptime_sec % 3600) // 60}m",
        "server_start": SERVER_START.strftime("%Y-%m-%d %H:%M"),
    })

@app.post("/api/run")
async def run_pipeline():
    if state["running"]:
        return JSONResponse({"error": "Pipeline is already running."}, status_code=400)
    asyncio.create_task(execute_pipeline("main.py"))
    return JSONResponse({"status": "started"})

@app.post("/api/test-run")
async def test_run_pipeline():
    if state["running"]:
        return JSONResponse({"error": "Pipeline is already running."}, status_code=400)
    asyncio.create_task(execute_pipeline("main.py", {"SKIP_NOTION": "true"}))
    return JSONResponse({"status": "started"})

@app.post("/api/resume")
async def resume_pipeline():
    if state["running"]:
        return JSONResponse({"error": "Pipeline is already running."}, status_code=400)
    asyncio.create_task(execute_pipeline("resume_pipeline.py"))
    return JSONResponse({"status": "started"})

@app.get("/api/gallery")
async def get_gallery():
    """Return all output files with correct URLs including date subdirectories."""
    items = []
    folders = {
        "final":  ("video",  [".mp4"]),
        "videos": ("video",  [".mp4", ".mov"]),
        "images": ("image",  [".jpg", ".jpeg", ".png", ".webp"]),
        "audio":  ("audio",  [".mp3", ".wav", ".m4a"]),
    }
    for folder_name, (file_type, exts) in folders.items():
        folder = output_dir / folder_name
        if not folder.exists():
            continue
        for f in sorted(folder.rglob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if not f.is_file() or f.suffix.lower() not in exts:
                continue
            # Use proper relative path — preserves date subdirectory
            rel = f.relative_to(output_dir)
            parts = rel.parts  # e.g. ("images", "20260325", "scene_01.jpg")
            date_str = parts[1] if len(parts) >= 3 else "unknown"

            # Format date for display
            try:
                dt = datetime.strptime(date_str, "%Y%m%d")
                date_display = dt.strftime("%b %d, %Y")
            except ValueError:
                date_display = date_str

            items.append({
                "name": f.name,
                "url": f"/output/{rel.as_posix()}",
                "type": file_type,
                "folder": folder_name,
                "date": date_str,
                "date_display": date_display,
                "size_kb": round(f.stat().st_size / 1024, 1),
                "size_display": f"{f.stat().st_size / 1024 / 1024:.1f} MB" if f.stat().st_size > 1024*1024 else f"{f.stat().st_size / 1024:.0f} KB",
                "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%H:%M"),
            })
    return JSONResponse(items)

@app.get("/api/dates")
async def get_dates():
    """Return list of available run dates."""
    dates = set()
    for folder in ["images", "videos", "audio", "final"]:
        d = output_dir / folder
        if d.exists():
            for sub in d.iterdir():
                if sub.is_dir() and sub.name.isdigit():
                    dates.add(sub.name)
    sorted_dates = sorted(dates, reverse=True)
    result = []
    for d in sorted_dates:
        try:
            dt = datetime.strptime(d, "%Y%m%d")
            result.append({"value": d, "label": dt.strftime("%b %d, %Y")})
        except ValueError:
            result.append({"value": d, "label": d})
    return JSONResponse(result)

@app.get("/api/costs")
async def get_costs():
    """Return API cost history from data/costs.json if it exists."""
    if COSTS_FILE.exists():
        return JSONResponse(json.loads(COSTS_FILE.read_text()))
    return JSONResponse({"runs": [], "totals": {"kie_credits": 0, "fal_usd": 0.0}})

@app.get("/api/keys")
async def get_keys():
    key_names = [
        "KIE_AI_API_KEY", "FAL_AI_API_KEY",
        "NOTION_API_KEY", "NOTION_DATABASE_ID",
        "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_ACCOUNT_ID",
        "SKIP_NOTION",
    ]
    result = {}
    for name in key_names:
        val = os.getenv(name, "")
        if val and not val.startswith("your_"):
            masked = "•" * max(0, len(val) - 4) + val[-4:] if len(val) > 4 else "•" * len(val)
            result[name] = {"masked": masked, "set": True}
        else:
            result[name] = {"masked": "", "set": False}
    return JSONResponse(result)

@app.post("/api/keys")
async def save_keys(request: Request):
    data = await request.json()
    for key, value in data.items():
        if value and not all(c == "•" for c in str(value)):
            set_key(str(ENV_FILE), key, str(value))
            os.environ[key] = str(value)
    return JSONResponse({"status": "saved"})

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    ws_clients.append(websocket)
    await websocket.send_text(json.dumps({"type": "state", **state, "steps": STEPS}))
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in ws_clients:
            ws_clients.remove(websocket)

# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("\n" + "=" * 50)
    print("  Video Automation Dashboard 2.0")
    print("  http://localhost:7777")
    print("=" * 50 + "\n")
    uvicorn.run(app, host="127.0.0.1", port=7777, log_level="warning")
