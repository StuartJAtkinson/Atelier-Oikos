"""Persisted stage artifacts and Home Assistant-aligned house twin schema."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

ACCESS_FILE = DATA_DIR / "access.json"
DAEMONS_FILE = DATA_DIR / "daemons.json"
SCANS_FILE = DATA_DIR / "scans.json"
REFERENCES_FILE = DATA_DIR / "scan_references.json"
SYNTHESIS_FILE = DATA_DIR / "synthesis.json"
HOUSE_FILE = DATA_DIR / "house.json"
SCHEMA_FILE = DATA_DIR / "schema.json"
DOCS_FILE = DATA_DIR / "docs.json"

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
    "location": {"id": "loc-home", "name": "Home Address (Earth)", "kind": "location"},
    "building": {"id": "bldg-main", "name": "Main House", "kind": "building"},
    "floors": [
        {"floor_id": "ground", "name": "Ground Floor", "level": 0},
        {"floor_id": "first", "name": "First Floor", "level": 1},
    ],
    "areas": [
        {
            "area_id": "hallway",
            "floor_id": "ground",
            "name": "Hallway",
            "shells": [
                {
                    "id": "cupboard-server",
                    "name": "Server Cupboard",
                    "kind": "furniture",
                    "children": [
                        {
                            "id": "rack-main",
                            "name": "Network Shelf",
                            "kind": "surface",
                            "children": [
                                {"id": "dev-router", "name": "MikroTik Router", "kind": "device", "device_ref": "router", "children": []},
                                {"id": "dev-nas", "name": "pve-sja-nas (Beelink N150)", "kind": "device", "device_ref": "pve-sja-nas", "children": []},
                            ],
                        },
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
                        {"id": "desk-under", "name": "Under-Desk Floor", "kind": "floor", "children": [
                            {"id": "dev-desktop", "name": "AlphaBeta Desktop (pve-desktop-lab)", "kind": "device", "device_ref": "pve-desktop-lab", "children": []},
                        ]},
                    ],
                },
            ],
        },
        {"area_id": "living_room", "floor_id": "ground", "name": "Living Room", "shells": []},
    ],
}


# BFO distinction:
#   P361 / P527 (part_of / has_part) — mereological: constitutive parts that cannot be removed
#     without changing the entity (walls, floor surface, ceiling are parts_of a room)
#   P276 (located_in) — spatial occupancy: independent material entities that happen to be
#     inside the site (furniture, devices are located_in a room)
#   P2789 (connects_with) — physical adjacency or support (furniture connects_with floor surface)
#   P2283 (powered_by/uses) — utility dependency

FURNITURE_SLOT_RULES: dict[str, dict[str, Any]] = {
    "cupboard": {
        "required": [{"kind": "container", "min": 1, "default_name": "Cupboard Interior"}],
        "allowed": ["container", "shelf", "drawer", "surface"],
    },
    "chest_of_drawers": {
        "required": [{"kind": "drawer", "min": 1, "default_name": "Drawer 1"}],
        "allowed": ["drawer", "surface"],
    },
    "wardrobe": {
        "required": [{"kind": "clothes_rail", "min": 1, "default_name": "Clothing Rail"}],
        "allowed": ["clothes_rail", "shelf", "drawer", "container", "surface"],
    },
    "bookcase": {
        "required": [{"kind": "shelf", "min": 1, "default_name": "Shelf 1"}],
        "allowed": ["shelf", "container", "drawer", "surface"],
    },
    "desk": {
        "required": [{"kind": "surface", "min": 1, "default_name": "Desk Surface"}],
        "allowed": ["surface", "drawer", "shelf", "container"],
    },
    "table": {
        "required": [{"kind": "surface", "min": 1, "default_name": "Tabletop"}],
        "allowed": ["surface", "shelf", "drawer"],
    },
    "rack": {
        "required": [{"kind": "shelf", "min": 1, "default_name": "Rack Shelf 1"}],
        "allowed": ["shelf", "container", "surface"],
    },
}

FURNITURE_KINDS = ("furniture", *FURNITURE_SLOT_RULES.keys())
SLOT_KINDS = ("surface", "shelf", "drawer", "clothes_rail", "container")

PHYSICAL_SLOTS = ("room", *FURNITURE_KINDS, "floor", *SLOT_KINDS, "boundary", "wall")
COMPUTE_SLOTS = ("device", "workstation", "iot", "lan_device", "hypervisor", "os", "vm", "lxc", "podman", "docker")

# BFO mereological occupants — located_in (P276) hosts, NOT mereological parts
SPATIAL_OCCUPANCY_HOSTS = ("room", "building", "boundary", "wall", "surface", "shelf", "drawer", "clothes_rail", "floor", "container")

_FURNITURE_PARENTS = {"room", "boundary", "floor", "surface", "container"}

ALLOWED_PARENTS: dict[str, set[str]] = {
    # Mereological parts (P361): constitutive, inseparable from their whole
    "boundary": {"room", "building", *FURNITURE_KINDS},  # floor_surface/ceiling/etc. are parts of room
    "wall": {"room", "building"},                        # wall is a part of room/building
    "floor": {"room", "building"},                       # floor zone is a part of room
    "surface": set(PHYSICAL_SLOTS),
    "shelf": {"room", "wall", "furniture", "cupboard", "wardrobe", "bookcase", "desk", "table", "rack"},
    "drawer": {"furniture", "cupboard", "chest_of_drawers", "wardrobe", "bookcase", "desk", "table"},
    "clothes_rail": {"furniture", "wardrobe", "wall", "room"},
    # Spatial occupants (P276): independent, removable from their host site
    "furniture": set(_FURNITURE_PARENTS),
    "cupboard": set(_FURNITURE_PARENTS),
    "chest_of_drawers": set(_FURNITURE_PARENTS),
    "wardrobe": set(_FURNITURE_PARENTS),
    "bookcase": set(_FURNITURE_PARENTS),
    "desk": set(_FURNITURE_PARENTS),
    "table": set(_FURNITURE_PARENTS),
    "rack": set(_FURNITURE_PARENTS),
    "plant_pot": set(_FURNITURE_PARENTS) | set(FURNITURE_KINDS) | {"shelf"},
    "container": set(PHYSICAL_SLOTS),
    "object": set(PHYSICAL_SLOTS),
    "item": set(PHYSICAL_SLOTS),
    # Utility infrastructure — parts of their host (P361)
    "electrical": {"room", "building", *FURNITURE_KINDS, "floor", "surface", "shelf", "boundary", "wall", "electrical"},
    "water": {"room", "building", *FURNITURE_KINDS, "floor", "surface", "boundary", "wall", "water"},
    "network": {"room", "building", *FURNITURE_KINDS, "floor", "surface", "shelf", "boundary", "wall", "network", "device", "router"},
    # Network/compute devices — located_in (P276) their physical host
    "router": set(PHYSICAL_SLOTS) | {"network"},
    "device": set(PHYSICAL_SLOTS) | {"network"},
    "workstation": set(PHYSICAL_SLOTS) | {"network"},
    "iot": set(PHYSICAL_SLOTS) | {"network"},
    "lan_device": set(PHYSICAL_SLOTS) | {"network"},
    # Compute hierarchy — part_of (P361) their host OS/hypervisor
    "hypervisor": {"device", "workstation", "iot", "lan_device", "os"},
    "os": {"device", "workstation", "iot", "lan_device", "hypervisor", "vm", "lxc"},
    "vm": {"device", "workstation", "hypervisor", "os"},
    "lxc": {"device", "workstation", "hypervisor", "os"},
    "podman": {"os", "vm", "lxc", "device", "workstation"},
    "docker": {"os", "vm", "lxc", "device", "workstation"},
    "app": set(COMPUTE_SLOTS),
}

UTILITY_EDGE_TYPES = ("P2283", "P2789", "P276", "P361", "P527")

WIKIDATA_EDGES: dict[str, dict[str, str]] = {
    # Mereological (constitutive parts, inseparable)
    "P361": {"label": "part of", "domain": "structure", "direction": "incoming",
             "bfo": "BFO:0000050", "note": "mereological — child IS a constitutive part of parent"},
    "P527": {"label": "has part", "domain": "structure", "direction": "outgoing",
             "bfo": "BFO:0000051", "note": "inverse of P361 — parent structurally contains child"},
    # Spatial occupancy (independent, removable)
    "P276": {"label": "located in", "domain": "structure", "direction": "incoming",
             "bfo": "RO:0001025", "note": "spatial occupancy — child occupies the site of parent"},
    # Physical connectivity
    "P2789": {"label": "connects with", "domain": "network", "direction": "both",
              "bfo": "RO:0002220", "note": "physical adjacency or support"},
    # Utility dependency
    "P2283": {"label": "powered by / uses", "domain": "electrical", "direction": "incoming",
              "bfo": "RO:0000053", "note": "utility dependency — child depends on parent for supply"},
}

WIKIDATA_CLASSES: dict[str, dict[str, str]] = {
    "location": {"qid": "Q2221906", "label": "Geographic location", "domain": "structure",
                 "bfo": "BFO:0000029", "note": "site — a spatial region that can be occupied"},
    "building": {"qid": "Q41176", "label": "Building", "domain": "structure",
                 "bfo": "BFO:0000040", "note": "material entity containing rooms"},
    "room": {"qid": "Q180516", "label": "Room", "domain": "structure",
             "bfo": "BFO:0000029", "note": "site — bounded space occupied by furniture/devices"},
    # BFO:0000140 material boundary — constitutive surface of a room/building
    "boundary": {"qid": "", "label": "Material boundary (floor/ceiling/surface)", "domain": "structure",
                 "bfo": "BFO:0000140", "note": "mereological part — constitutive surface that bounds a site"},
    "wall": {"qid": "Q42948", "label": "Wall", "domain": "structure",
             "bfo": "BFO:0000140", "note": "vertical material boundary — part of room or building"},
    "furniture": {"qid": "Q14745", "label": "Furniture", "domain": "product",
                  "bfo": "BFO:0000040", "note": "independent material entity — located_in room, not part_of it"},
    "cupboard": {"qid": "Q5662058", "label": "Cupboard", "domain": "product", "bfo": "BFO:0000040",
                 "note": "storage furniture — requires at least one container slot"},
    "chest_of_drawers": {"qid": "Q14169227", "label": "Chest of drawers", "domain": "product", "bfo": "BFO:0000040",
                         "note": "drawer furniture — requires at least one drawer slot"},
    "wardrobe": {"qid": "Q106106", "label": "Wardrobe", "domain": "product", "bfo": "BFO:0000040",
                 "note": "hanging clothes cabinet — requires at least one clothes rail (without one it is a cupboard/container)"},
    "bookcase": {"qid": "Q215857", "label": "Bookcase", "domain": "product", "bfo": "BFO:0000040",
                 "note": "shelved cabinet — requires at least one shelf slot"},
    "desk": {"qid": "Q1064858", "label": "Desk", "domain": "product", "bfo": "BFO:0000040",
             "note": "worksurface furniture — requires at least one surface slot"},
    "table": {"qid": "Q14748", "label": "Table", "domain": "product", "bfo": "BFO:0000040",
              "note": "flat-top furniture — requires at least one surface slot"},
    "rack": {"qid": "Q431000", "label": "Equipment rack", "domain": "product", "bfo": "BFO:0000040",
             "note": "standardized frame/enclosure — requires at least one shelf slot"},
    "plant_pot": {"qid": "Q869381", "label": "Plant pot", "domain": "product", "bfo": "BFO:0000040",
                  "note": "durable furnishing — the living plant is managed separately"},
    "floor": {"qid": "Q217164", "label": "Floor zone", "domain": "structure",
              "bfo": "BFO:0000006", "note": "spatial zone at base of room"},
    "surface": {"qid": "Q484298", "label": "Surface", "domain": "structure",
                "bfo": "BFO:0000140"},
    "shelf": {"qid": "Q45242859", "label": "Shelf", "domain": "structure", "bfo": "BFO:0000140",
              "note": "horizontal storage slot — part of bookcase, cupboard, wardrobe, or rack"},
    "drawer": {"qid": "Q223575", "label": "Drawer", "domain": "structure", "bfo": "BFO:0000040",
               "note": "sliding container slot — part of chest of drawers, desk, cupboard, or wardrobe"},
    "clothes_rail": {"qid": "Q15877361", "label": "Clothes rail", "domain": "structure", "bfo": "BFO:0000040",
                     "note": "hanging rail for clothes hangers — mandatory part of a wardrobe"},
    "container": {"qid": "Q987767", "label": "Container", "domain": "product", "bfo": "BFO:0000040"},
    "object": {"qid": "Q488383", "label": "Physical object", "domain": "product", "bfo": "BFO:0000040"},
    "item": {"qid": "Q488383", "label": "Physical item", "domain": "product", "bfo": "BFO:0000040"},
    "device": {"qid": "Q68", "label": "Computer / device", "domain": "product", "bfo": "BFO:0000040"},
    "router": {"qid": "Q5318", "label": "Router", "domain": "network", "bfo": "BFO:0000040"},
    "network": {"qid": "Q1301371", "label": "Computer network", "domain": "network", "bfo": "BFO:0000029"},
    "workstation": {"qid": "Q192525", "label": "Workstation", "domain": "network", "bfo": "BFO:0000040"},
    "iot": {"qid": "Q193040", "label": "Embedded / IoT system", "domain": "network", "bfo": "BFO:0000040"},
    "lan_device": {"qid": "Q68", "label": "LAN device", "domain": "network", "bfo": "BFO:0000040"},
    "hypervisor": {"qid": "Q1077480", "label": "Hypervisor", "domain": "compute", "bfo": "BFO:0000040"},
    "os": {"qid": "Q9135", "label": "Operating system", "domain": "compute", "bfo": "BFO:0000031"},
    "vm": {"qid": "Q192726", "label": "Virtual machine", "domain": "compute", "bfo": "BFO:0000040"},
    "lxc": {"qid": "", "label": "OS-level container (LXC)", "domain": "compute", "bfo": "BFO:0000040"},
    "podman": {"qid": "Q70876440", "label": "Container runtime (Podman)", "domain": "compute", "bfo": "BFO:0000040"},
    "docker": {"qid": "Q15206305", "label": "Container runtime (Docker)", "domain": "compute", "bfo": "BFO:0000040"},
    "app": {"qid": "Q166142", "label": "Application software", "domain": "compute", "bfo": "BFO:0000031"},
    "electrical": {"qid": "Q192043", "label": "Electrical wiring / circuit", "domain": "electrical", "bfo": "BFO:0000040"},
    "water": {"qid": "Q182612", "label": "Plumbing / water system", "domain": "water", "bfo": "BFO:0000040"},
}

STALE_BUILTIN_QIDS = {
    "boundary": "Q4917288", "wall": "Q35702", "workstation": "Q192521", "hypervisor": "Q1074299",
    "vm": "Q192724", "lxc": "Q17008074", "podman": "Q17008074", "docker": "Q17008074",
    "electrical": "Q189210", "water": "Q159719",
}

# These describe external records, not eligible House node kinds.
REFERENCE_CATEGORIES = {
    "plant": "Living plant (plant manager)",
    "food": "Food and drink",
    "tech_consumables": "Tech consumables",
    "office_supplies": "Consumable office supplies",
    "consumable": "Other consumables",
}

# Explicit room parts offered by add-constituents; the floor slot is separate.
ROOM_CONSTITUENTS = [
    {"suffix": "ceiling", "name": "Ceiling", "kind": "boundary",
     "note": "BFO:0000140 — upper horizontal boundary of room site"},
    {"suffix": "wall-n", "name": "Wall North", "kind": "wall"},
    {"suffix": "wall-s", "name": "Wall South", "kind": "wall"},
    {"suffix": "wall-e", "name": "Wall East", "kind": "wall"},
    {"suffix": "wall-w", "name": "Wall West", "kind": "wall"},
]


def room_floor_slot(area: dict[str, Any]) -> dict[str, Any] | None:
    floor_id = f"{area['area_id']}-floor-sfc"
    return next((sh for sh in (area.get("shells") or [])
                 if sh.get("role") == "room_floor" or sh.get("id") == floor_id), None)


def ensure_room_floor_slot(area: dict[str, Any]) -> str | None:
    if room_floor_slot(area) is not None:
        return None
    floor_id = f"{area['area_id']}-floor-sfc"
    area.setdefault("shells", []).append({
        "id": floor_id, "name": "Floor Surface", "kind": "boundary", "role": "room_floor", "children": [],
    })
    return floor_id


def ensure_furniture_slots(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Provision mandatory sub-slots required by a strict furniture archetype."""
    rule = FURNITURE_SLOT_RULES.get(node.get("kind", ""))
    if not rule:
        return []
    children = node.setdefault("children", [])
    existing_ids = {c.get("id", "") for c in children}
    created: list[dict[str, Any]] = []
    for req in rule["required"]:
        slot_kind = req["kind"]
        have = sum(1 for c in children if c.get("kind") == slot_kind)
        idx = have + 1
        while have < req["min"]:
            sid = f"{node['id']}-{slot_kind}-{idx}"
            while sid in existing_ids:
                idx += 1
                sid = f"{node['id']}-{slot_kind}-{idx}"
            slot = {
                "id": sid,
                "name": req["default_name"] if req["min"] == 1 and have == 0 else f"{req['default_name']} {idx}",
                "kind": slot_kind,
                "role": "furniture_slot",
                "children": [],
            }
            children.append(slot)
            existing_ids.add(sid)
            created.append(slot)
            have += 1
            idx += 1
    return created


def furniture_slot_violation(parent: dict[str, Any], removing_child_id: str) -> str | None:
    """Return an error string if removing a child breaks the parent furniture's mandatory slot rule."""
    pkind = parent.get("kind", "")
    rule = FURNITURE_SLOT_RULES.get(pkind)
    if not rule:
        return None
    children = parent.get("children") or []
    target = next((c for c in children if c.get("id") == removing_child_id), None)
    if target is None:
        return None
    tkind = target.get("kind", "")
    for req in rule["required"]:
        if req["kind"] == tkind:
            remaining = sum(1 for c in children if c.get("kind") == tkind and c.get("id") != removing_child_id)
            if remaining < req["min"]:
                plabel = (WIKIDATA_CLASSES.get(pkind) or {}).get("label", pkind)
                smeta = WIKIDATA_CLASSES.get(tkind) or {}
                slabel = smeta.get("label", tkind).lower()
                sqid = f" ({smeta['qid']})" if smeta.get("qid") else ""
                hint = " Reclassify it as a cupboard or container if it has no rail." if pkind == "wardrobe" else ""
                return f"{plabel} requires at least {req['min']} {slabel}{sqid}.{hint}"
    return None


def missing_furniture_slots(house: dict[str, Any]) -> list[dict[str, str]]:
    """Report any strict furniture node missing a mandatory slot."""
    gaps: list[dict[str, str]] = []

    def walk(nodes: list[dict[str, Any]]) -> None:
        for n in nodes:
            rule = FURNITURE_SLOT_RULES.get(n.get("kind", ""))
            if rule:
                children = n.get("children") or []
                for req in rule["required"]:
                    if sum(1 for c in children if c.get("kind") == req["kind"]) < req["min"]:
                        slabel = (WIKIDATA_CLASSES.get(req["kind"]) or {}).get("label", req["kind"]).lower()
                        gaps.append({
                            "node_id": n["id"],
                            "field": f"slot:{req['kind']}",
                            "label": f"Add required {slabel} to {n.get('name', n['id'])}",
                        })
            walk(n.get("children") or [])

    for area in house.get("areas") or []:
        walk(area.get("shells") or [])
    return gaps


def _default_edge_rules(containment: dict[str, list[str]]) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for kind, parents in containment.items():
        is_compute = kind in COMPUTE_SLOTS or kind in ("hypervisor", "os", "vm", "lxc", "podman", "docker", "app")
        is_boundary = kind in ("boundary", "wall", "floor", "surface", "shelf", "drawer", "clothes_rail", "electrical", "water")
        # P276 (located_in): for independent material entities occupying a site.
        #   NOT for mereological parts (boundary/wall/shelf/drawer/clothes_rail are part_of host, not located_in it)
        #   NOT for compute hierarchy (they use P361)
        p276 = [] if (is_compute and kind not in ("device", "workstation", "iot", "lan_device")) or is_boundary \
               else list(parents)
        # P361 (part_of): for constitutive/mereological parts that are inseparable from their whole.
        #   furniture is NOT a mereological part — it is located_in (P276); exclude it from P361.
        #   container can act as a constitutive interior slot of cupboard/furniture (P361) or movable box (P276).
        p361 = list(parents) if is_compute or kind in ("boundary", "wall", "floor", "surface",
                                                         "shelf", "drawer", "clothes_rail",
                                                         "electrical", "water", "network") else (
            [p for p in parents if p in FURNITURE_KINDS] if kind == "container" else []
        )
        out[kind] = {
            "P276": p276,
            "P361": p361,
            "P2789": ["network", "router", "device", "workstation", "iot", "water", "boundary", "wall", "floor"]
                     if kind in ("device", "workstation", "iot", "router", "network", "water",
                                 "boundary", "wall", "floor", *FURNITURE_KINDS) else [],
            "P2283": ["electrical", "boundary", "wall"]
                     if kind in ("device", "workstation", "iot", "router", "network", *FURNITURE_KINDS,
                                 "boundary", "wall") else [],
            "P527": [],  # filled below via inverse of P361
        }

    # P527 (has_part) = inverse of P361: for each child that declares P361 parents,
    # add the child kind to each parent's P527 list (parent has_part child)
    for child_kind, edges in list(out.items()):
        for parent_kind in edges.get("P361", []):
            out.setdefault(parent_kind, {k: [] for k in ("P276", "P361", "P2789", "P2283", "P527")})
            if child_kind not in out[parent_kind].get("P527", []):
                out[parent_kind].setdefault("P527", []).append(child_kind)

    return out


def schema_rules() -> dict[str, Any]:
    base_containment = {k: sorted(v) for k, v in ALLOWED_PARENTS.items()}
    default = {
        "updated_at": None,
        "types": WIKIDATA_CLASSES,
        "edges": WIKIDATA_EDGES,
        "containment": base_containment,
        "edge_rules": _default_edge_rules(base_containment),
        "utility_edges": list(UTILITY_EDGE_TYPES),
    }
    data = load_json(SCHEMA_FILE, default)

    # Merge: always include built-in types/edges from constants (handles stale schema.json)
    types: dict = dict(data.get("types") or {})
    for k, v in WIKIDATA_CLASSES.items():
        types.setdefault(k, v)                     # add new built-in kinds
        types[k] = {**v, **types[k]}               # ensure new built-in fields are present
        if k in STALE_BUILTIN_QIDS and types[k]["qid"] == STALE_BUILTIN_QIDS[k]:
            types[k]["qid"] = v["qid"]

    raw_edges: dict = dict(data.get("edges") or {})
    for k, v in WIKIDATA_EDGES.items():
        raw_edges.setdefault(k, v)
        raw_edges[k] = {**v, **raw_edges[k]}       # ensure direction/bfo fields present
    edges = {}
    for k, v in raw_edges.items():
        entry = dict(v) if isinstance(v, dict) else {"label": str(v), "domain": "structure"}
        if k in WIKIDATA_EDGES and "direction" not in entry:
            entry["direction"] = WIKIDATA_EDGES[k].get("direction", "incoming")
        edges[k] = entry

    # Merge containment: add any new built-in kinds
    containment: dict = dict(data.get("containment") or base_containment)
    for k, v in base_containment.items():
        containment.setdefault(k, v)

    # Merge edge_rules: regenerate built-in entries then overlay user customisations on top
    built_rules = _default_edge_rules(containment)
    edge_rules: dict = dict(data.get("edge_rules") or {})
    for kind, rule in built_rules.items():
        if kind not in edge_rules:
            edge_rules[kind] = rule
        else:
            # Overlay each edge property: merge lists (deduplicate), keep user additions
            for edge_id, targets in rule.items():
                existing = edge_rules[kind].get(edge_id, [])
                merged = list(dict.fromkeys(existing + [t for t in targets if t not in existing]))
                edge_rules[kind][edge_id] = merged

    return {
        "types": types,
        "reference_categories": REFERENCE_CATEGORIES,
        "furniture_slot_rules": FURNITURE_SLOT_RULES,
        "edges": edges,
        "containment": containment,
        "edge_rules": edge_rules,
        "utility_edges": list(dict.fromkeys((data.get("utility_edges") or []) + default["utility_edges"])),
    }


def save_schema_rules(containment: dict[str, list[str]], edge_rules: dict[str, dict[str, list[str]]] | None = None, types: dict[str, dict[str, str]] | None = None, edges: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    cur = schema_rules()
    cur["containment"] = {k: sorted(set(v)) for k, v in containment.items()}
    if edge_rules is not None:
        cur["edge_rules"] = edge_rules
    if types is not None:
        cur["types"] = types
    if edges is not None:
        cur["edges"] = edges
    save_json(SCHEMA_FILE, cur)
    return cur


def load_json(path: Path, default: Any) -> Any:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        copy = json.loads(json.dumps(default))
        save_json(path, copy)
        return copy
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any, *, preserve_timestamp: bool = False) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if isinstance(data, dict) and not (preserve_timestamp and data.get("updated_at")):
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(data, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def house_plan_progress(house: dict[str, Any]) -> tuple[int, int]:
    plans = {floor["floor_id"]: floor.get("plan") or {} for floor in house.get("floors", [])}
    areas = house.get("areas") or []
    entrance_area = ((house.get("building") or {}).get("main_entrance") or {}).get("area_id")
    done = sum(bool(plan.get("outline")) for plan in plans.values())
    for area in areas:
        plan = plans.get(area.get("floor_id"), {})
        room_id = f"area:{area['area_id']}"
        placed = ((plan.get("shapes") or {}).get(room_id) or plan.get("remainder_room") == room_id
                  or any(wall.get("room_id") == room_id for wall in plan.get("partitions", [])))
        done += bool(placed and room_floor_slot(area))
        done += bool(area["area_id"] == entrance_area and plan.get("entrance"))
    return done, len(plans) + len(areas) + 1


def progress() -> dict[str, Any]:
    acc = load_json(ACCESS_FILE, DEFAULT_ACCESS)
    dae = load_json(DAEMONS_FILE, {"updated_at": None, "items": []})
    scn = load_json(SCANS_FILE, {"updated_at": None, "tree": [], "egress": [], "log": []})
    syn = load_json(SYNTHESIS_FILE, {"updated_at": None, "nodes": [], "edges": []})
    hou = load_json(HOUSE_FILE, DEFAULT_HOUSE)

    devs = acc.get("devices") or []
    acc_ok = sum(1 for d in devs if d.get("reachable") is True)
    acc_pct = round(100 * acc_ok / len(devs)) if devs else 0

    dae_items = dae.get("items") or []
    dae_ok = sum(1 for x in dae_items if x.get("status") == "ready")
    dae_pct = min(100, round(100 * dae_ok / len(devs))) if devs else (100 if dae_items and dae_ok == len(dae_items) else 0)

    pve_devs = [d for d in devs if d.get("kind") == "proxmox"]
    scn_ids = {n.get("id") for n in (scn.get("tree") or [])}
    scn_pct = round(100 * sum(1 for d in pve_devs if d.get("id") in scn_ids) / len(pve_devs)) if pve_devs else (100 if scn.get("tree") else 0)

    syn_nodes = syn.get("nodes") or []
    syn_pct = 100 if (syn_nodes and syn.get("ha_export")) else (50 if syn_nodes else 0)

    syn_edges = syn.get("edges") or []
    has_contains = any(e.get("type") == "contains" for e in syn_edges)
    has_egress = any(e.get("type") in ("egress", "ingress") for e in syn_edges) or not (scn.get("egress") or scn.get("ingress"))
    dag_pct = 100 if (has_contains and has_egress) else (50 if syn_edges else 0)

    placed, required = house_plan_progress(hou)
    hou_pct = round(100 * placed / required)

    steps = [
        {"key": "house",      "label": "House",    "href": "/house",      "pct": hou_pct, "last_completed": hou.get("updated_at")},
        {"key": "access",     "label": "Connect",  "href": "/access",     "pct": acc_pct, "last_completed": acc.get("updated_at")},
        {"key": "daemons",    "label": "Prepare",  "href": "/daemons",    "pct": dae_pct, "last_completed": dae.get("updated_at")},
        {"key": "scans",      "label": "Discover", "href": "/scans",      "pct": scn_pct, "last_completed": scn.get("updated_at")},
        {"key": "synthesize", "label": "Map",      "href": "/synthesize", "pct": syn_pct, "last_completed": syn.get("updated_at")},
        {"key": "dag",        "label": "Graph",    "href": "/dag",        "pct": dag_pct, "last_completed": syn.get("updated_at")},
    ]
    return {"steps": steps}
