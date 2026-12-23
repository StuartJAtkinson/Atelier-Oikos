"""FastAPI app for Atelier-Twin — 6-step deterministic house twin & shell mapper."""

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import prober
import store as s

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"
TOKENS_DIR = ROOT / "tokens"

app = FastAPI(title="Atelier-Oikos")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
app.mount("/tokens", StaticFiles(directory=str(TOKENS_DIR)), name="tokens")


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/access")


for page in ("access", "daemons", "scans", "synthesize", "dag", "house"):
    @app.get(f"/{page}", include_in_schema=False)
    async def _page(_p: str = page):
        return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/progress")
async def get_progress():
    return s.progress()


@app.get("/api/access")
async def get_access():
    return s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)


@app.post("/api/access/check")
async def post_access_check():
    return prober.check_access()


@app.get("/api/daemons")
async def get_daemons():
    return s.load_json(s.DAEMONS_FILE, {"updated_at": None, "items": []})


@app.post("/api/daemons/evaluate")
async def post_daemons_eval():
    return prober.evaluate_daemons()


@app.get("/api/scans")
async def get_scans():
    return s.load_json(s.SCANS_FILE, {"updated_at": None, "tree": [], "ingress": [], "log": []})


@app.post("/api/scans/run")
async def post_scans_run():
    return prober.run_scans()


@app.get("/api/synthesize")
async def get_synthesis():
    return s.load_json(s.SYNTHESIS_FILE, {"updated_at": None, "nodes": [], "edges": [], "ha_export": {}})


@app.post("/api/synthesize/run")
async def post_synthesize_run():
    return prober.synthesize()


@app.get("/api/house")
async def get_house():
    return s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)


class ShellCreate(BaseModel):
    area_id: str
    parent_id: str | None = None
    id: str
    name: str
    kind: str
    device_ref: str | None = None


@app.post("/api/house/shell")
async def add_house_shell(body: ShellCreate):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    new_node: dict[str, Any] = {"id": body.id, "name": body.name, "kind": body.kind, "children": []}
    if body.device_ref:
        new_node["device_ref"] = body.device_ref

    def insert(nodes: list[dict[str, Any]]) -> bool:
        for n in nodes:
            if n["id"] == body.parent_id:
                n.setdefault("children", []).append(new_node)
                return True
            if insert(n.get("children") or []):
                return True
        return False

    for area in hou.get("areas", []):
        if area["area_id"] == body.area_id:
            if not body.parent_id:
                area.setdefault("shells", []).append(new_node)
            else:
                insert(area.get("shells") or [])
            break
    s.save_json(s.HOUSE_FILE, hou)
    return hou


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8096)
