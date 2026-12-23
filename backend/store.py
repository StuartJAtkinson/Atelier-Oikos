"""Persisted stage artifacts and Home Assistant-aligned house twin schema."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

ACCESS_FILE = DATA_DIR / "access.json"
DAEMONS_FILE = DATA_DIR / "daemons.json"
SCANS_FILE = DATA_DIR / "scans.json"
SYNTHESIS_FILE = DATA_DIR / "synthesis.json"
HOUSE_FILE = DATA_DIR / "house.json"

DEFAULT_ACCESS = {
    "updated_at": None,
    "devices": [
        {"id": "router", "name": "MikroTik Router", "ip": "192.168.88.1", "kind": "router", "method": "api_or_ping", "area_id": "server_cupboard", "reachable": None},
        {"id": "pve-sja-nas", "name": "pve-sja-nas", "ip": "192.168.88.3", "kind": "proxmox", "method": "ssh", "area_id": "server_cupboard", "reachable": None},
        {"id": "pve-desktop-lab", "name": "pve-desktop-lab", "ip": "192.168.88.4", "kind": "proxmox", "method": "ssh", "area_id": "office", "reachable": None},
        {"id": "home-assistant", "name": "Home Assistant", "ip": "192.168.52.8", "port": 8123, "kind": "home_assistant", "method": "http", "area_id": "server_cupboard", "reachable": None},
    ],
}

DEFAULT_HOUSE = {
    "updated_at": None,
    "ha_schema_version": "1.0",
    "house_name": "Home",
    "floors": [
        {"floor_id": "ground", "name": "Ground Floor", "level": 0},
        {"floor_id": "first", "name": "First Floor", "level": 1},
    ],
    "areas": [
        {
            "area_id": "server_cupboard",
            "floor_id": "ground",
            "name": "Server Cupboard",
            "shells": [
                {
                    "id": "rack-main",
                    "name": "Network Shelf",
                    "kind": "furniture",
                    "children": [
                        {"id": "shelf-top", "name": "Top Surface", "kind": "surface", "children": [
                            {"id": "dev-router", "name": "MikroTik Router", "kind": "device", "device_ref": "router", "children": []},
                            {"id": "dev-nas", "name": "pve-sja-nas (Beelink N150)", "kind": "device", "device_ref": "pve-sja-nas", "children": []},
                        ]},
                    ],
                },
            ],
        },
        {
            "area_id": "office",
            "floor_id": "first",
            "name": "Office",
            "shells": [
                {
                    "id": "desk-main",
                    "name": "Main Desk",
                    "kind": "furniture",
                    "children": [
                        {"id": "desk-under", "name": "Under-Desk Floor", "kind": "surface", "children": [
                            {"id": "dev-desktop", "name": "AlphaBeta Desktop (pve-desktop-lab)", "kind": "device", "device_ref": "pve-desktop-lab", "children": []},
                        ]},
                    ],
                },
            ],
        },
        {"area_id": "living_room", "floor_id": "ground", "name": "Living Room", "shells": []},
    ],
}


def load_json(path: Path, default: Any) -> Any:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        save_json(path, default)
        return json.loads(json.dumps(default))
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if isinstance(data, dict):
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def progress() -> dict[str, Any]:
    acc = load_json(ACCESS_FILE, DEFAULT_ACCESS)
    dae = load_json(DAEMONS_FILE, {"updated_at": None, "items": []})
    scn = load_json(SCANS_FILE, {"updated_at": None, "tree": [], "ingress": [], "log": []})
    syn = load_json(SYNTHESIS_FILE, {"updated_at": None, "nodes": [], "edges": []})
    hou = load_json(HOUSE_FILE, DEFAULT_HOUSE)

    devs = acc.get("devices") or []
    acc_ok = sum(1 for d in devs if d.get("reachable") is True)
    acc_pct = round(100 * acc_ok / len(devs)) if devs else 0
    dae_pct = 100 if dae.get("items") else 0
    scn_pct = 100 if scn.get("tree") else 0
    syn_pct = 100 if syn.get("nodes") else 0
    dag_pct = 100 if syn.get("edges") else 0
    areas = hou.get("areas") or []
    hou_pct = 100 if any(a.get("shells") for a in areas) else 0

    steps = [
        {"key": "access",     "label": "Access",     "href": "/access",     "pct": acc_pct, "last_completed": acc.get("updated_at")},
        {"key": "daemons",    "label": "Daemons",    "href": "/daemons",    "pct": dae_pct, "last_completed": dae.get("updated_at")},
        {"key": "scans",      "label": "Scans",      "href": "/scans",      "pct": scn_pct, "last_completed": scn.get("updated_at")},
        {"key": "synthesize", "label": "Synthesize", "href": "/synthesize", "pct": syn_pct, "last_completed": syn.get("updated_at")},
        {"key": "dag",        "label": "DAG",        "href": "/dag",        "pct": dag_pct, "last_completed": syn.get("updated_at")},
        {"key": "house",      "label": "House",      "href": "/house",      "pct": hou_pct, "last_completed": hou.get("updated_at")},
    ]
    return {"steps": steps}
