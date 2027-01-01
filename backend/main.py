"""FastAPI app for Atelier-Oikos — 6-step deterministic house twin & shell mapper."""

import base64
import random
from threading import Lock
from urllib.error import URLError
from urllib.parse import urlsplit
import string
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import guided
import ha_sync
import ontology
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
    return RedirectResponse("/house")


for page in ("access", "daemons", "scans", "scans/references", "scans/comparison", "synthesize",
             "synthesize/vocabulary", "synthesize/schema", "synthesize/edge-rules", "synthesize/icons",
             "synthesize/device-links", "synthesize/ha-export", "dag", "house", "house/inventory", "house/docs"):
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
def post_access_check():
    return prober.check_access()


class DeviceCreate(BaseModel):
    id: str
    name: str
    ip: str
    kind: str = "proxmox"
    method: str = "ssh"
    area_id: str = "hallway"
    port: int | None = None


@app.post("/api/access/device")
def add_access_device(body: DeviceCreate):
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    devs = acc.setdefault("devices", [])
    if any(d.get("id") == body.id for d in devs):
        raise HTTPException(status_code=409, detail=f"Duplicate device id: {body.id}")
    entry: dict[str, Any] = {
        "id": body.id,
        "name": body.name,
        "ip": body.ip,
        "kind": body.kind,
        "method": body.method,
        "area_id": body.area_id,
        "reachable": None,
    }
    if body.port is not None:
        entry["port"] = body.port
    devs.append(entry)
    s.save_json(s.ACCESS_FILE, acc)
    return acc


class ImportPayload(BaseModel):
    devices: list[dict[str, Any]] | None = None
    items: list[dict[str, Any]] | None = None


@app.post("/api/access/import")
def import_access(body: ImportPayload):
    if body.devices is None:
        raise HTTPException(status_code=400, detail="Expected JSON with a 'devices' list")
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    existing = {d["id"]: d for d in acc.get("devices", []) if d.get("id")}
    for d in body.devices:
        if not d.get("id") or not d.get("ip"):
            continue
        cur = existing.get(d["id"], {})
        cur.update({
            "id": d["id"],
            "name": d.get("name", cur.get("name", d["id"])),
            "ip": d["ip"],
            "kind": d.get("kind", cur.get("kind", "device")),
            "method": d.get("method", cur.get("method", "ssh")),
            "area_id": d.get("area_id", cur.get("area_id", "hallway")),
            "reachable": cur.get("reachable"),
        })
        if d.get("port") is not None:
            cur["port"] = int(d["port"])
        existing[d["id"]] = cur
    acc["devices"] = list(existing.values())
    s.save_json(s.ACCESS_FILE, acc)
    return acc


@app.post("/api/daemons/import")
def import_daemons(body: ImportPayload):
    if body.items is None:
        raise HTTPException(status_code=400, detail="Expected JSON with an 'items' list")
    dae = s.load_json(s.DAEMONS_FILE, {"updated_at": None, "items": []})
    existing = {i["device_id"]: i for i in dae.get("items", []) if i.get("device_id")}
    for item in body.items:
        did = item.get("device_id")
        if not did:
            continue
        cur = existing.get(did, {})
        cur.update(item)
        existing[did] = cur
    dae["items"] = list(existing.values())
    s.save_json(s.DAEMONS_FILE, dae)
    return dae


@app.get("/api/daemons")
async def get_daemons():
    return s.load_json(s.DAEMONS_FILE, {"updated_at": None, "items": []})


@app.post("/api/daemons/evaluate")
def post_daemons_eval():
    return prober.evaluate_daemons()


@app.get("/api/scans")
def get_scans():
    return s.load_json(s.SCANS_FILE, {"updated_at": None, "tree": [], "egress": [], "log": []})


@app.post("/api/scans/run")
def post_scans_run():
    return prober.run_scans()


@app.get("/api/scans/references")
def get_scan_references():
    import reference_inventory
    return reference_inventory.snapshot()


@app.post("/api/scans/references")
def refresh_scan_references():
    import reference_inventory
    return reference_inventory.refresh()


_guide_lock = Lock()


@app.get("/api/guide")
def get_guide():
    return guided.evaluate_guide()


@app.post("/api/guide/run")
def run_guide(refresh_references: bool = True):
    if not _guide_lock.acquire(blocking=False):
        raise HTTPException(409, "A guided run is already in progress")
    try:
        return guided.auto_advance(include_references=refresh_references)
    finally:
        _guide_lock.release()


@app.get("/api/guide/docs")
def get_guide_docs():
    return s.load_json(s.DOCS_FILE, {"items": []})


@app.post("/api/guide/docs")
def refresh_guide_docs():
    if not _guide_lock.acquire(blocking=False):
        raise HTTPException(409, "A guided run is already in progress")
    try:
        return guided.generate_docs()
    finally:
        _guide_lock.release()


class DocNotes(BaseModel):
    doc_id: str
    notes: str


@app.put("/api/guide/docs/notes")
def save_guide_notes(body: DocNotes):
    if not _guide_lock.acquire(blocking=False):
        raise HTTPException(409, "A guided run is already in progress")
    try:
        return guided.update_doc_notes(body.doc_id, body.notes)
    except KeyError:
        raise HTTPException(404, "Dossier does not exist") from None
    finally:
        _guide_lock.release()


@app.get("/api/guide/docs/export", response_class=PlainTextResponse)
def export_guide_docs():
    return guided.export_markdown_bundle()


@app.get("/api/map/profile")
def map_profile():
    house = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    return {"gaps": ontology.map_requirements(house), "emoji": ontology.EMOJI,
            "icons": house.get("class_icons", {})}


class IconChoice(BaseModel):
    source: str
    creator: str
    title: str
    license: str
    png: str


@app.put("/api/map/icon/{kind}")
def select_icon(kind: str, body: IconChoice):
    source = urlsplit(body.source)
    if (kind not in s.schema_rules()["types"] or source.scheme != "https"
        or source.netloc not in {"thenounproject.com", "www.thenounproject.com"}
        or not source.path.startswith("/icon/")):
        raise HTTPException(422, "Use a known class and the specific Noun Project icon page")
    if not body.creator.strip() or not body.title.strip() or body.license not in {"CC BY 3.0", "Public Domain", "Royalty-Free"}:
        raise HTTPException(422, "Provide the published title, creator and license")
    try:
        if len(body.png) > 176_000:
            raise ValueError
        png = base64.b64decode(body.png, validate=True)
        if len(png) > 130_000 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Choose a downloaded PNG under 130 KB") from None
    house = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    house.setdefault("class_icons", {})[kind] = body.model_dump()
    s.save_json(s.HOUSE_FILE, house)
    return map_profile()


@app.get("/api/map/evidence/{qid}/{mode}")
def get_evidence(qid: str, mode: str):
    try:
        return ontology.cached(qid, mode)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/map/evidence/{qid}/{mode}")
def refresh_evidence(qid: str, mode: str):
    try:
        return ontology.refresh(qid, mode)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (URLError, TimeoutError, KeyError):
        raise HTTPException(502, "Wikidata did not return usable evidence; saved results were not changed") from None


class GroupAssignment(BaseModel):
    item: str
    group: str


@app.put("/api/map/evidence/{qid}/{mode}/group")
def assign_evidence_group(qid: str, mode: str, body: GroupAssignment):
    if len(body.group.strip()) > 80:
        raise HTTPException(422, "Group name must be 80 characters or fewer")
    try:
        return ontology.assign_group(qid, mode, body.item, body.group)
    except KeyError:
        raise HTTPException(404, "That term is not in the saved evidence") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/synthesize")
def get_synthesis():
    data = s.load_json(s.SYNTHESIS_FILE, {"updated_at": None, "nodes": [], "edges": [], "ha_export": {}})
    data["rules"] = s.schema_rules()
    return data


@app.post("/api/synthesize/run")
def post_synthesize_run():
    return prober.synthesize()


@app.get("/api/ha/sync")
def get_ha_sync():
    return ha_sync.snapshot()


@app.post("/api/ha/sync/preview")
def preview_ha_sync():
    return ha_sync.preview()


class HASyncApply(BaseModel):
    direction: Literal["push", "pull"]


@app.post("/api/ha/sync/apply")
def apply_ha_sync(body: HASyncApply):
    try:
        return ha_sync.apply(body.direction)
    except PermissionError as exc:
        raise HTTPException(401, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Home Assistant sync failed: {exc}") from exc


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


def _find_parent_shell(nodes: list[dict[str, Any]], target_id: str, parent: dict[str, Any] | None = None) -> dict[str, Any] | None:
    for n in nodes:
        if n["id"] == target_id:
            return parent
        found = _find_parent_shell(n.get("children") or [], target_id, n)
        if found is not None:
            return found
    return None


@app.post("/api/house/shell")
def add_house_shell(body: ShellCreate):
    rules = s.schema_rules()
    if body.kind in s.REFERENCE_CATEGORIES or body.kind not in rules["types"]:
        raise HTTPException(422, "Choose a known House node class; external records are not nodes")
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    new_node: dict[str, Any] = {"id": body.id, "name": body.name, "kind": body.kind, "children": []}
    if body.device_ref:
        new_node["device_ref"] = body.device_ref

    def has_id(nodes: list[dict[str, Any]], target_id: str) -> bool:
        return any(n["id"] == target_id or has_id(n.get("children") or [], target_id) for n in nodes)

    def insert(nodes: list[dict[str, Any]]) -> bool:
        for n in nodes:
            if n["id"] == body.parent_id:
                prule = s.FURNITURE_SLOT_RULES.get(n.get("kind", ""))
                if prule and body.kind in s.SLOT_KINDS:
                    if body.kind not in prule["allowed"]:
                        raise HTTPException(422, f"{n.get('kind')} does not allow a '{body.kind}' slot (allowed: {', '.join(prule['allowed'])})")
                    new_node["role"] = "furniture_slot"
                elif n.get("kind") in s.FURNITURE_KINDS and body.kind in s.SLOT_KINDS:
                    new_node["role"] = "furniture_slot"
                n.setdefault("children", []).append(new_node)
                return True
            if insert(n.get("children") or []):
                return True
        return False

    area = next((a for a in hou.get("areas", []) if a["area_id"] == body.area_id), None)
    if area is None:
        raise HTTPException(status_code=404, detail=f"Unknown area_id: {body.area_id}")
    shells = area.setdefault("shells", [])
    if has_id(shells, body.id):
        raise HTTPException(status_code=409, detail=f"Duplicate shell id: {body.id}")
    if body.kind in s.FURNITURE_SLOT_RULES:
        s.ensure_furniture_slots(new_node)
    if not body.parent_id:
        shells.append(new_node)
    elif not insert(shells):
        raise HTTPException(status_code=404, detail=f"Unknown parent_id: {body.parent_id}")
    s.save_json(s.HOUSE_FILE, hou)
    return hou


class ShellMove(BaseModel):
    node_id: str
    target_area_id: str | None = None
    target_parent_id: str | None = None


@app.post("/api/house/move")
def move_house_shell(body: ShellMove):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    if any((s.room_floor_slot(area) or {}).get("id") == body.node_id for area in hou.get("areas", [])):
        raise HTTPException(409, "The room's required floor slot cannot be moved")
    target_area_id = body.target_area_id
    target_parent_id = body.target_parent_id
    if target_parent_id and target_parent_id.startswith("area:"):
        target_area_id = target_parent_id[5:]
        target_parent_id = None

    def contains_id(node: dict[str, Any], needle: str) -> bool:
        return node["id"] == needle or any(contains_id(c, needle) for c in (node.get("children") or []))

    def pop_node(nodes: list[dict[str, Any]], target_id: str) -> dict[str, Any] | None:
        for idx, n in enumerate(nodes):
            if n["id"] == target_id:
                return nodes.pop(idx)
            found = pop_node(n.get("children") or [], target_id)
            if found is not None:
                return found
        return None

    def find_and_insert(nodes: list[dict[str, Any]], parent_id: str, item: dict[str, Any]) -> bool:
        for n in nodes:
            if n["id"] == parent_id:
                n.setdefault("children", []).append(item)
                return True
            if find_and_insert(n.get("children") or [], parent_id, item):
                return True
        return False

    for area in hou.get("areas", []):
        parent = _find_parent_shell(area.get("shells") or [], body.node_id)
        if parent is not None and parent["id"] != target_parent_id:
            violation = s.furniture_slot_violation(parent, body.node_id)
            if violation:
                raise HTTPException(409, violation)
            break

    moved: dict[str, Any] | None = None
    for area in hou.get("areas", []):
        moved = pop_node(area.get("shells") or [], body.node_id)
        if moved is not None:
            break

    if moved is None:
        loc_id = (hou.get("location") or {}).get("id", "loc-home")
        bldg_id = (hou.get("building") or {}).get("id", "bldg-main")
        if body.node_id in (loc_id, bldg_id):
            raise HTTPException(status_code=400, detail="Location and Building are fixed top-level structure anchors; use Wire Edge to add utility links")
        scn = s.load_json(s.SCANS_FILE, {"tree": []})
        lan_root = next((n for n in scn.get("tree", []) if n.get("id") == "lan-discovered"), None)
        lan_node = next((c for c in (lan_root or {}).get("children", []) if c.get("id") == body.node_id), None)
        if lan_node is None:
            raise HTTPException(status_code=404, detail=f"Node not found in room shells: {body.node_id} (use Wire Edge for auto-discovered compute nodes)")
        moved = {"id": lan_node["id"], "name": lan_node["name"], "kind": lan_node.get("kind", "device"), "device_ref": lan_node["id"], "children": []}

    if target_parent_id and contains_id(moved, target_parent_id):
        raise HTTPException(status_code=400, detail="Cannot move a node into itself or its descendant")

    def find_kind(nodes: list[dict[str, Any]], pid: str) -> str | None:
        for n in nodes:
            if n["id"] == pid:
                return n.get("kind")
            k = find_kind(n.get("children") or [], pid)
            if k is not None:
                return k
        return None

    target_kind = "room" if target_area_id and not target_parent_id else None
    if target_parent_id:
        for area in hou.get("areas", []):
            target_kind = find_kind(area.get("shells") or [], target_parent_id)
            if target_kind is not None:
                break

    rules = s.schema_rules().get("containment", {})
    moved_kind = moved.get("kind", "item")
    if moved_kind == "container" and (":podman:" in moved["id"] or ":docker:" in moved["id"]):
        allowed = {"podman", "docker", "os", "vm", "lxc"}
    else:
        allowed = set(rules.get(moved_kind, s.PHYSICAL_SLOTS))
    if target_kind and target_kind not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"A '{moved_kind}' cannot be placed inside a '{target_kind}' (allowed: {', '.join(sorted(allowed))})",
        )
    if target_kind in s.FURNITURE_SLOT_RULES and moved_kind in s.SLOT_KINDS:
        prule = s.FURNITURE_SLOT_RULES[target_kind]
        if moved_kind not in prule["allowed"]:
            raise HTTPException(422, f"{target_kind} does not allow a '{moved_kind}' slot (allowed: {', '.join(prule['allowed'])})")

    placed = False
    if target_parent_id:
        for area in hou.get("areas", []):
            if find_and_insert(area.get("shells") or [], target_parent_id, moved):
                placed = True
                break
        if not placed:
            raise HTTPException(status_code=404, detail=f"Unknown target_parent_id: {target_parent_id}")
    elif target_area_id:
        area = next((a for a in hou.get("areas", []) if a["area_id"] == target_area_id), None)
        if area is None:
            raise HTTPException(status_code=404, detail=f"Unknown target_area_id: {target_area_id}")
        area.setdefault("shells", []).append(moved)
    else:
        raise HTTPException(status_code=400, detail="Specify target_area_id or target_parent_id")

    s.save_json(s.HOUSE_FILE, hou)
    syn = prober.synthesize()
    return {"house": hou, "synthesis": syn}


class LinkCreate(BaseModel):
    a: str
    b: str
    type: str = "power"


@app.post("/api/house/link")
def add_house_link(body: LinkCreate):
    if body.a == body.b:
        raise HTTPException(status_code=400, detail="Cannot link a node to itself")
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    cur_syn = prober.synthesize()
    adj: dict[str, list[str]] = {}
    for e in cur_syn.get("edges", []):
        adj.setdefault(e["a"], []).append(e["b"])
    seen: set[str] = set()
    stack = [body.b]
    while stack:
        cur = stack.pop()
        if cur == body.a:
            raise HTTPException(status_code=400, detail="Cannot add edge: it would create a cycle in the DAG")
        if cur not in seen:
            seen.add(cur)
            stack.extend(adj.get(cur, []))
    links = hou.setdefault("links", [])
    if not any(l.get("a") == body.a and l.get("b") == body.b and l.get("type") == body.type for l in links):
        links.append({"a": body.a, "b": body.b, "type": body.type})
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


@app.delete("/api/house/node/{node_id}")
def delete_house_node(node_id: str):
    """Delete a manually-placed node. Auto-discovered nodes are managed by scan lifecycle."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    loc_id = (hou.get("location") or {}).get("id", "loc-home")
    bldg_id = (hou.get("building") or {}).get("id", "bldg-main")
    if node_id in (loc_id, bldg_id):
        raise HTTPException(status_code=400, detail="Cannot delete top-level location or building anchors")
    if any((s.room_floor_slot(area) or {}).get("id") == node_id for area in hou.get("areas", [])):
        raise HTTPException(409, "The room's required floor slot cannot be deleted separately")
    cur_syn = prober.synthesize()
    syn_node = next((n for n in cur_syn.get("nodes", []) if n["id"] == node_id), None)
    if syn_node and syn_node.get("source") == "auto":
        raise HTTPException(status_code=400, detail="Auto-discovered nodes are managed by the scan lifecycle — they disappear automatically when no longer seen in scans")

    def collect_ids(node: dict[str, Any]) -> set[str]:
        ids = {node["id"]}
        for c in (node.get("children") or []):
            ids |= collect_ids(c)
        return ids

    def cleanup_refs(removed_ids: set[str]) -> None:
        aliases = hou.get("aliases") or {}
        spatial = hou.get("spatial") or {}
        for rid in removed_ids:
            aliases.pop(rid, None)
            spatial.pop(rid, None)
        if hou.get("links"):
            hou["links"] = [l for l in hou["links"] if l.get("a") not in removed_ids and l.get("b") not in removed_ids]
        for floor in hou.get("floors", []):
            plan = floor.get("plan")
            if not plan:
                continue
            for field in ("shapes", "free_corners"):
                for rid in removed_ids:
                    (plan.get(field) or {}).pop(rid, None)
            if "partitions" in plan:
                unplaced = set(removed_ids)
                retained = []
                for wall in plan["partitions"]:
                    if wall["room_id"] in unplaced or wall["host"] in unplaced:
                        unplaced.add(wall["room_id"])
                    else:
                        retained.append(wall)
                plan["partitions"] = retained
                if plan.get("remainder_room") in unplaced or not any(wall["host"] == "outline" for wall in retained):
                    plan["remainder_room"] = None

    if node_id.startswith("area:"):
        area_id = node_id[5:]
        areas = hou.get("areas", [])
        idx = next((i for i, a in enumerate(areas) if a["area_id"] == area_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail=f"Room not found: {area_id}")
        removed_area = areas.pop(idx)
        building = hou.get("building") or {}
        if (building.get("main_entrance") or {}).get("area_id") == area_id:
            building.pop("main_entrance", None)
            for floor in hou.get("floors", []):
                if floor.get("plan"):
                    floor["plan"].pop("entrance", None)
        removed_ids = {node_id}
        for sh in (removed_area.get("shells") or []):
            removed_ids |= collect_ids(sh)
        cleanup_refs(removed_ids)
        s.save_json(s.HOUSE_FILE, hou)
        return {"house": hou, "synthesis": prober.synthesize()}

    def pop_node(nodes: list[dict[str, Any]], target_id: str) -> dict[str, Any] | None:
        for idx, n in enumerate(nodes):
            if n["id"] == target_id:
                return nodes.pop(idx)
            found = pop_node(n.get("children") or [], target_id)
            if found is not None:
                return found
        return None

    for area in hou.get("areas", []):
        parent = _find_parent_shell(area.get("shells") or [], node_id)
        if parent is not None:
            violation = s.furniture_slot_violation(parent, node_id)
            if violation:
                raise HTTPException(409, violation)
            break

    popped = None
    for area in hou.get("areas", []):
        popped = pop_node(area.get("shells") or [], node_id)
        if popped is not None:
            break
    if popped is None:
        raise HTTPException(status_code=404, detail=f"Node not found: {node_id}")
    cleanup_refs(collect_ids(popped))
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


@app.delete("/api/house/link")
def remove_house_link(a: str, b: str, type: str):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    hou["links"] = [l for l in hou.get("links", []) if not (l.get("a") == a and l.get("b") == b and l.get("type") == type)]
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


class RuleToggle(BaseModel):
    kind: str
    parent_kind: str
    allow: bool
    edge_id: str | None = None


@app.post("/api/schema/rule")
def update_schema_rule(body: RuleToggle):
    rules = s.schema_rules()
    containment = rules["containment"]
    edge_rules = rules["edge_rules"]
    if body.edge_id:
        per_edge = edge_rules.setdefault(body.kind, {})
        cur = set(per_edge.get(body.edge_id, []))
        if body.allow:
            cur.add(body.parent_kind)
        else:
            cur.discard(body.parent_kind)
        per_edge[body.edge_id] = sorted(cur)
        if body.edge_id in ("P276", "P361"):
            merged = set(per_edge.get("P276", [])) | set(per_edge.get("P361", []))
            containment[body.kind] = sorted(merged)
    else:
        cur = set(containment.get(body.kind, []))
        if body.allow:
            cur.add(body.parent_kind)
        else:
            cur.discard(body.parent_kind)
        containment[body.kind] = sorted(cur)
    updated = s.save_schema_rules(containment, edge_rules=edge_rules)
    return {"rules": updated}


class ChildCreate(BaseModel):
    parent_id: str
    name: str
    kind: str
    edge_type: str


def _make_node_id(name: str) -> str:
    suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
    slug = name.strip().lower()[:24].replace(' ', '-').replace('/', '-')
    return ''.join(c for c in slug if c.isalnum() or c == '-') + '-' + suffix


def _find_shell(nodes: list[dict[str, Any]], target_id: str) -> dict[str, Any] | None:
    for n in nodes:
        if n["id"] == target_id:
            return n
        found = _find_shell(n.get("children") or [], target_id)
        if found is not None:
            return found
    return None


@app.post("/api/house/create-child")
def create_child_node(body: ChildCreate):
    name = body.name.strip()
    rules = s.schema_rules()
    if body.kind in s.REFERENCE_CATEGORIES or body.kind not in rules["types"] or not name:
        raise HTTPException(422, "Choose a House node class and give it a name; external records are not nodes")

    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    parent_shell = None
    if body.parent_id.startswith("area:"):
        area_id = body.parent_id[5:]
        area = next((a for a in hou.get("areas", []) if a["area_id"] == area_id), None)
        if area is None:
            raise HTTPException(status_code=404, detail=f"Room not found: {area_id}")
    else:
        for area in hou.get("areas", []):
            parent_shell = _find_shell(area.get("shells") or [], body.parent_id)
            if parent_shell is not None:
                break
        if parent_shell is None:
            raise HTTPException(status_code=404, detail=f"Parent node not found: {body.parent_id}")

    parent_kind = parent_shell.get("kind", "shell") if parent_shell is not None else "room"
    edge_meta = rules["edges"].get(body.edge_type)
    if edge_meta is None:
        raise HTTPException(422, "Choose a known House edge")
    direction = edge_meta.get("direction", "incoming")
    edge_rules = rules["edge_rules"]
    incoming = parent_kind in edge_rules.get(body.kind, {}).get(body.edge_type, [])
    outgoing = body.kind in edge_rules.get(parent_kind, {}).get(body.edge_type, [])
    child_id = _make_node_id(name)
    if direction != "outgoing" and incoming:
        a, b = child_id, body.parent_id
    elif direction != "incoming" and outgoing:
        a, b = body.parent_id, child_id
    else:
        raise HTTPException(422, f"{body.edge_type} is not allowed between {body.kind} and {parent_kind}")

    new_node = {"id": child_id, "name": name, "kind": body.kind, "children": []}
    if parent_shell is not None and body.kind in s.SLOT_KINDS:
        prule = s.FURNITURE_SLOT_RULES.get(parent_kind)
        if prule and body.kind not in prule["allowed"]:
            raise HTTPException(422, f"{parent_kind} does not allow a '{body.kind}' slot (allowed: {', '.join(prule['allowed'])})")
        if parent_kind in s.FURNITURE_KINDS:
            new_node["role"] = "furniture_slot"
    created_slots = s.ensure_furniture_slots(new_node) if body.kind in s.FURNITURE_SLOT_RULES else []
    if parent_shell is not None and body.edge_type in ("P361", "P527"):
        parent_shell.setdefault("children", []).append(new_node)
    else:
        area.setdefault("shells", []).append(new_node)
    hou.setdefault("links", []).append({"a": a, "b": b, "type": body.edge_type})
    for slot in created_slots:
        hou["links"].append({"a": child_id, "b": slot["id"], "type": "P527"})

    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize(), "child_id": child_id}


class NodeKindUpdate(BaseModel):
    kind: str


@app.put("/api/house/node/{node_id}/kind")
def reclassify_house_node(node_id: str, body: NodeKindUpdate):
    """Change a placed shell's class and auto-provision any mandatory slots for the target archetype."""
    rules = s.schema_rules()
    if body.kind in s.REFERENCE_CATEGORIES or body.kind not in rules["types"]:
        raise HTTPException(422, "Choose a known House node class; external records are not nodes")
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    target = None
    for area in hou.get("areas", []):
        target = _find_shell(area.get("shells") or [], node_id)
        if target is not None:
            break
    if target is None:
        raise HTTPException(404, f"Node not found: {node_id}")
    if target.get("role") == "room_floor":
        raise HTTPException(409, "The room's required floor slot cannot be reclassified")
    target["kind"] = body.kind
    created_slots = s.ensure_furniture_slots(target) if body.kind in s.FURNITURE_SLOT_RULES else []
    if created_slots:
        links = hou.setdefault("links", [])
        for slot in created_slots:
            if not any(l.get("a") == node_id and l.get("b") == slot["id"] and l.get("type") == "P527" for l in links):
                links.append({"a": node_id, "b": slot["id"], "type": "P527"})
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize(), "created_slots": [slot["id"] for slot in created_slots]}


class AddConstituents(BaseModel):
    area_id: str
    floor_only: bool = False


@app.post("/api/house/add-constituents")
def add_room_constituents(body: AddConstituents):
    """Ensure a floor slot and optionally add explicit wall and ceiling parts."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    area = next((a for a in hou.get("areas", []) if a["area_id"] == body.area_id), None)
    if area is None:
        raise HTTPException(status_code=404, detail=f"Room not found: {body.area_id}")

    floor_id = s.ensure_room_floor_slot(area)
    created_ids = [floor_id] if floor_id else []
    for c in s.ROOM_CONSTITUENTS:
        if body.floor_only:
            continue
        # Avoid creating duplicate constituent by suffix
        existing_ids = {sh.get("id", "") for sh in (area.get("shells") or [])}
        base_id = body.area_id + '-' + c["suffix"]
        if base_id in existing_ids:
            continue
        new_node: dict[str, Any] = {
            "id": base_id, "name": c["name"], "kind": c["kind"],
            "source": "manual", "children": [],
        }
        area.setdefault("shells", []).append(new_node)
        # P527 semantic link: room has_part boundary
        room_node_id = "area:" + body.area_id
        hou.setdefault("links", []).append({"a": room_node_id, "b": base_id, "type": "P527"})
        created_ids.append(base_id)

    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize(), "created": created_ids}


class TypeCreate(BaseModel):
    kind: str
    label: str = ""
    qid: str = ""
    domain: str = "product"


@app.post("/api/schema/type")
def add_schema_type(body: TypeCreate):
    kind = body.kind.strip().lower().replace(" ", "_")
    if not kind:
        raise HTTPException(status_code=400, detail="Node type name cannot be empty")
    if kind in s.REFERENCE_CATEGORIES:
        raise HTTPException(422, "This category is managed externally, not as a House node type")
    rules = s.schema_rules()
    types = rules["types"]
    if kind in types:
        raise HTTPException(status_code=409, detail=f"Node type already exists: {kind}")
    types[kind] = {"qid": body.qid.strip() or "Q488383", "label": body.label.strip() or kind, "domain": body.domain or "product"}
    containment = rules["containment"]
    containment.setdefault(kind, sorted(s.PHYSICAL_SLOTS))
    edge_rules = rules["edge_rules"]
    edge_rules.setdefault(kind, {"P276": sorted(s.PHYSICAL_SLOTS), "P361": [], "P2789": [], "P2283": []})
    updated = s.save_schema_rules(containment, edge_rules=edge_rules, types=types)
    return {"rules": updated}


class EdgeCreate(BaseModel):
    edge_id: str
    label: str
    domain: str = "structure"


@app.post("/api/schema/edge")
def add_schema_edge(body: EdgeCreate):
    eid = body.edge_id.strip()
    if not eid or not body.label.strip():
        raise HTTPException(status_code=400, detail="Edge ID and label are required")
    rules = s.schema_rules()
    edges = rules["edges"]
    edges[eid] = {"label": body.label.strip(), "domain": body.domain or "structure"}
    updated = s.save_schema_rules(rules["containment"], edge_rules=rules["edge_rules"], edges=edges)
    return {"rules": updated}


class RoomCreate(BaseModel):
    area_id: str
    name: str
    floor_id: str = "ground"


@app.post("/api/house/room")
def add_house_room(body: RoomCreate):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    areas = hou.setdefault("areas", [])
    if any(a.get("area_id") == body.area_id for a in areas):
        raise HTTPException(status_code=409, detail=f"Room already exists: {body.area_id}")
    area = {"area_id": body.area_id, "floor_id": body.floor_id, "name": body.name.strip() or body.area_id, "shells": []}
    s.ensure_room_floor_slot(area)
    areas.append(area)
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


class MainEntrance(BaseModel):
    area_id: str
    label: str


@app.put("/api/house/main-entrance")
def set_main_entrance(body: MainEntrance):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    if not any(area["area_id"] == body.area_id for area in hou.get("areas", [])) or not body.label.strip():
        raise HTTPException(422, "Choose an existing room and describe its main entrance")
    hou.setdefault("building", {})["main_entrance"] = {"area_id": body.area_id, "label": body.label.strip()}
    s.save_json(s.HOUSE_FILE, hou)
    return hou


class PlanPoint(BaseModel):
    x: float = Field(ge=0, le=1000, allow_inf_nan=False)
    y: float = Field(ge=0, le=680, allow_inf_nan=False)


class StoreyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    level: int = Field(ge=-100, le=100)


@app.post("/api/house/floors")
def add_storey(body: StoreyCreate):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name the storey")
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    floor_id = _make_node_id(name)
    hou.setdefault("floors", []).append({"floor_id": floor_id, "name": name, "level": body.level})
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "floor_id": floor_id}


class PlanDoor(BaseModel):
    edge: int = Field(ge=0)
    offset: float = Field(ge=0, le=1, allow_inf_nan=False)


class PlanPartition(BaseModel):
    room_id: str
    host: str = "outline"
    axis: Literal["x", "y"]
    at: float = Field(ge=0, le=1000, allow_inf_nan=False)
    side: Literal["low", "high"]


class FloorPlanUpdate(BaseModel):
    outline: list[PlanPoint] = Field(min_length=3, max_length=32)
    shapes: dict[str, list[PlanPoint]] = Field(default_factory=dict)
    entrance: PlanDoor | None = None
    free_corners: dict[str, list[int]] = Field(default_factory=dict)
    partitions: list[PlanPartition] = Field(default_factory=list)
    remainder_room: str | None = None


def _split_plan_region(polygon: list[tuple[float, float]], wall: PlanPartition):
    axis = 0 if wall.axis == "x" else 1
    low, high, hits = [], [], []
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        da, db = a[axis] - wall.at, b[axis] - wall.at
        if da == db == 0:
            return None
        if da <= 0:
            low.append(a)
        if da >= 0:
            high.append(a)
        if da == 0:
            hits.append(a)
        if da * db < 0:
            other = 1 - axis
            perpendicular = a[other] + (b[other] - a[other]) * da / (da - db)
            point = (wall.at, perpendicular) if axis == 0 else (perpendicular, wall.at)
            low.append(point)
            high.append(point)
            hits.append(point)
    if len(hits) != 2 or min(len(low), len(high)) < 3 or abs(hits[0][1 - axis] - hits[1][1 - axis]) < 20:
        return None
    return (low, high) if wall.side == "low" else (high, low)


@app.put("/api/house/floors/{floor_id}/plan")
def save_floor_plan(floor_id: str, body: FloorPlanUpdate):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    floor = next((floor for floor in hou.get("floors", []) if floor["floor_id"] == floor_id), None)
    if floor is None:
        raise HTTPException(404, "Unknown storey")

    def node_ids(nodes):
        for node in nodes:
            yield node["id"]
            yield from node_ids(node.get("children") or [])

    areas = [area for area in hou.get("areas", []) if area.get("floor_id") == floor_id]
    room_ids = {f"area:{area['area_id']}" for area in areas}
    allowed = set(room_ids)
    for area in areas:
        allowed.update(node_ids(area.get("shells") or []))
    if body.shapes.keys() - allowed:
        raise HTTPException(422, "Every placed item must belong to this storey")
    regions = {"outline", *(body.shapes.keys() & room_ids)}
    for wall in body.partitions:
        if wall.host not in regions or wall.room_id in regions or wall.room_id not in room_ids or (wall.axis == "y" and wall.at > 680):
            raise HTTPException(422, "A shared wall must divide an existing region and place a new room on this storey")
        regions.add(wall.room_id)
    if body.remainder_room is not None and (body.remainder_room not in room_ids or body.remainder_room in regions
                                           or not any(wall.host == "outline" for wall in body.partitions)):
        raise HTTPException(422, "The remaining floor area must belong to an unplaced room on this storey")
    polygons = {**body.shapes, "outline": body.outline}
    for key, indices in body.free_corners.items():
        if key not in polygons or len(indices) != len(set(indices)) or any(i < 0 or i >= len(polygons[key]) for i in indices):
            raise HTTPException(422, "Free-form corners must refer to vertices of a placed outline")
    for polygon in (body.outline, *body.shapes.values()):
        pairs = list(zip(polygon, polygon[1:] + polygon[:1]))
        if not 3 <= len(polygon) <= 32 or len({(p.x, p.y) for p in polygon}) != len(polygon) or abs(sum(a.x * b.y - b.x * a.y for a, b in pairs)) < 1:
            raise HTTPException(422, "Each outline needs at least three distinct points and a visible area")
    placed_regions = {key: [(p.x, p.y) for p in polygon] for key, polygon in polygons.items() if key == "outline" or key in room_ids}
    for wall in body.partitions:
        split = _split_plan_region(placed_regions[wall.host], wall)
        if split is None:
            raise HTTPException(422, "A shared wall must cross its host outline exactly twice")
        placed_regions[wall.room_id], placed_regions[wall.host] = split
    if body.entrance:
        entrance = ((hou.get("building") or {}).get("main_entrance") or {}).get("area_id")
        if body.entrance.edge >= len(body.outline) or not any(area["area_id"] == entrance for area in areas):
            raise HTTPException(422, "Place the confirmed front door on this storey's outline")
    floor["plan"] = body.model_dump()
    s.save_json(s.HOUSE_FILE, hou)
    return hou


class NodeRename(BaseModel):
    node_id: str
    name: str


@app.post("/api/node/rename")
def rename_node(body: NodeRename):
    clean = body.name.strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)

    def update_name(nodes: list[dict[str, Any]]) -> bool:
        for n in nodes:
            if n["id"] == body.node_id:
                n["name"] = clean
                return True
            if update_name(n.get("children") or []):
                return True
        return False

    for area in hou.get("areas", []):
        if f"area:{area['area_id']}" == body.node_id:
            area["name"] = clean
            break
        if update_name(area.get("shells") or []):
            break
    hou.setdefault("aliases", {})[body.node_id] = clean
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


def _auto_corners(polygon: list[dict]) -> dict[str, str]:
    """Label polygon corners NW/NE/SW/SE. Floor-plan convention: x east, y south."""
    if not polygon:
        return {}
    pts = [(p.get("x", 0.0), p.get("y", 0.0)) for p in polygon]
    nw = min(pts, key=lambda p: p[0] + p[1])
    ne = min(pts, key=lambda p: p[1] - p[0])
    sw = max(pts, key=lambda p: p[1] - p[0])
    se = max(pts, key=lambda p: p[0] + p[1])
    return {"nw": f"({nw[0]}, {nw[1]})", "ne": f"({ne[0]}, {ne[1]})", "sw": f"({sw[0]}, {sw[1]})", "se": f"({se[0]}, {se[1]})"}


class SpatialUpdate(BaseModel):
    node_id: str
    floor_id: str | None = None
    polygon: list[dict] | None = None
    site_boundary: list[list[float]] | None = None
    footprint: list[list[float]] | None = None
    latitude: float | None = None
    longitude: float | None = None
    bearing: float | None = None
    shape: str | None = None


@app.post("/api/house/spatial")
def update_spatial(body: SpatialUpdate):
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    loc_id = (hou.get("location") or {}).get("id", "loc-home")
    bldg_id = (hou.get("building") or {}).get("id", "bldg-main")
    if body.node_id == loc_id:
        if body.site_boundary is not None:
            hou.setdefault("location", {})["site_boundary"] = body.site_boundary
        s.save_json(s.HOUSE_FILE, hou)
        return {"house": hou}
    if body.node_id == bldg_id:
        for field, limit in (("latitude", 90), ("longitude", 180)):
            value = getattr(body, field)
            if value is not None and not ontology.coordinate_valid(value, limit):
                raise HTTPException(422, f"{field} must be between {-limit} and {limit}")
        if body.bearing is not None and not 0 <= body.bearing < 360:
            raise HTTPException(422, "Bearing must be at least 0 and less than 360 degrees")
        if body.shape not in (None, "oriented", "spherical"):
            raise HTTPException(422, "Unknown building shape")
        for field in ("latitude", "longitude", "bearing", "shape"):
            if field in body.model_fields_set:
                hou.setdefault("building", {})[field] = getattr(body, field)
        if body.footprint is not None:
            hou.setdefault("building", {})["footprint"] = body.footprint
        s.save_json(s.HOUSE_FILE, hou)
        return {"house": hou}
    if body.floor_id is not None and body.floor_id not in {f["floor_id"] for f in hou.get("floors", [])}:
        raise HTTPException(422, "Choose an existing floor")
    if body.node_id.startswith("area:"):
        area_id = body.node_id[5:]
        area = next((a for a in hou.get("areas", []) if a["area_id"] == area_id), None)
        if area and body.floor_id is not None:
            area["floor_id"] = body.floor_id
    spatial = hou.setdefault("spatial", {})
    entry = dict(spatial.get(body.node_id) or {})
    if body.floor_id is not None:
        entry["floor_id"] = body.floor_id
    if body.polygon is not None:
        entry["polygon"] = body.polygon
        entry["auto_corners"] = _auto_corners(body.polygon)
    spatial[body.node_id] = entry
    s.save_json(s.HOUSE_FILE, hou)
    return {"house": hou, "synthesis": prober.synthesize()}


if __name__ == "__main__":
    import os
    import uvicorn
    uvicorn.run(app, host=os.environ.get("OIKOS_HOST", "127.0.0.1"), port=8096)
