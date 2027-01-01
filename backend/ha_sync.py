"""Two-way Home Assistant registry diff & non-destructive sync (Floor -> Area -> Device)."""

from __future__ import annotations

import json
import os
import ssl
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

from websockets.sync.client import connect as ws_connect

import prober
import store as s

HA_SYNC_FILE = s.DATA_DIR / "ha_sync.json"
SSL_CTX = ssl.create_default_context()


def _ha_base_url(access: dict[str, Any] | None = None) -> str:
    override = os.environ.get("OIKOS_HA_URL", "").strip().rstrip("/")
    if override:
        return override
    acc = access if access is not None else s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    ha = next((d for d in (acc.get("devices") or []) if d.get("kind") == "home_assistant" and d.get("ip")), None)
    if ha:
        port = int(ha.get("port") or 8123)
        return f"http://{ha['ip']}:{port}"
    return "http://192.168.52.8:8123"


def _ws_url(base_url: str) -> str:
    parts = urlsplit(base_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    path = parts.path.rstrip("/")
    return f"{scheme}://{parts.netloc}{path}/api/websocket"


class HAClient:
    """Minimal synchronous Home Assistant WebSocket registry client."""

    def __init__(self, base_url: str, token: str, timeout: float = 8.0) -> None:
        self.ws_url = _ws_url(base_url)
        self.token = token
        self.timeout = timeout
        self._ws: Any = None
        self._msg_id = 0

    def __enter__(self) -> "HAClient":
        kwargs: dict[str, Any] = {"open_timeout": self.timeout, "close_timeout": 4, "max_size": 8_000_000}
        if self.ws_url.startswith("wss://"):
            kwargs["ssl"] = SSL_CTX
        self._ws = ws_connect(self.ws_url, **kwargs)
        hello = json.loads(self._ws.recv(timeout=self.timeout))
        if hello.get("type") != "auth_required":
            raise ValueError(f"Unexpected Home Assistant handshake: {hello.get('type')}")
        self._ws.send(json.dumps({"type": "auth", "access_token": self.token}))
        auth = json.loads(self._ws.recv(timeout=self.timeout))
        if auth.get("type") != "auth_ok":
            raise PermissionError(auth.get("message") or "Home Assistant authentication failed")
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

    def call(self, cmd_type: str, **payload: Any) -> Any:
        self._msg_id += 1
        req_id = self._msg_id
        self._ws.send(json.dumps({"id": req_id, "type": cmd_type, **payload}))
        while True:
            msg = json.loads(self._ws.recv(timeout=self.timeout))
            if msg.get("id") != req_id:
                continue
            if msg.get("success") is not True:
                err = msg.get("error") or {}
                raise ValueError(err.get("message") or f"Home Assistant command failed: {cmd_type}")
            return msg.get("result")


def _project_ha_state(client: HAClient) -> dict[str, Any]:
    raw_floors = client.call("config/floor_registry/list") or []
    raw_areas = client.call("config/area_registry/list") or []
    raw_devices = client.call("config/device_registry/list") or []
    floors = [
        {
            "floor_id": f["floor_id"],
            "name": f.get("name") or f["floor_id"],
            "level": f.get("level"),
            "icon": f.get("icon"),
            "aliases": sorted(f.get("aliases") or []),
        }
        for f in raw_floors if isinstance(f, dict) and f.get("floor_id")
    ]
    areas = [
        {
            "area_id": a["area_id"],
            "name": a.get("name") or a["area_id"],
            "floor_id": a.get("floor_id"),
            "icon": a.get("icon"),
            "aliases": sorted(a.get("aliases") or []),
            "labels": sorted(a.get("labels") or []),
        }
        for a in raw_areas if isinstance(a, dict) and a.get("area_id")
    ]
    devices = [
        {
            "id": d["id"],
            "name": d.get("name_by_user") or d.get("name") or d["id"],
            "area_id": d.get("area_id"),
            "manufacturer": d.get("manufacturer"),
            "model": d.get("model"),
            "via_device_id": d.get("via_device_id"),
            "labels": sorted(d.get("labels") or []),
        }
        for d in raw_devices if isinstance(d, dict) and d.get("id")
    ]
    return {"floors": floors, "areas": areas, "devices": devices}


def _match_ha_floor(oikos_floor: dict[str, Any], ha_floors: list[dict[str, Any]]) -> dict[str, Any] | None:
    by_id = {f["floor_id"]: f for f in ha_floors}
    for key in (oikos_floor.get("ha_floor_id"), oikos_floor.get("floor_id")):
        if key and key in by_id:
            return by_id[key]
    name = (oikos_floor.get("name") or "").strip().casefold()
    return next((f for f in ha_floors if (f.get("name") or "").strip().casefold() == name), None) if name else None


def _match_ha_area(oikos_area: dict[str, Any], ha_areas: list[dict[str, Any]]) -> dict[str, Any] | None:
    by_id = {a["area_id"]: a for a in ha_areas}
    for key in (oikos_area.get("ha_area_id"), oikos_area.get("area_id")):
        if key and key in by_id:
            return by_id[key]
    name = (oikos_area.get("name") or "").strip().casefold()
    return next((a for a in ha_areas if (a.get("name") or "").strip().casefold() == name), None) if name else None


def compute_diff(house: dict[str, Any], ha_state: dict[str, Any]) -> dict[str, Any]:
    """Compare Oikos house floors/areas against Home Assistant registries without mutating either."""
    o_floors = house.get("floors") or []
    o_areas = house.get("areas") or []
    ha_floors = ha_state.get("floors") or []
    ha_areas = ha_state.get("areas") or []
    ha_devices = ha_state.get("devices") or []

    floor_only_oikos: list[dict[str, Any]] = []
    floor_changed: list[dict[str, Any]] = []
    floor_in_sync: list[dict[str, Any]] = []
    matched_ha_floors: set[str] = set()
    oikos_to_ha_floor: dict[str, str] = {}
    ha_to_oikos_floor: dict[str, str] = {}

    for of in o_floors:
        hf = _match_ha_floor(of, ha_floors)
        if hf is None:
            floor_only_oikos.append({"oikos_id": of["floor_id"], "name": of.get("name", of["floor_id"]), "level": of.get("level")})
            continue
        matched_ha_floors.add(hf["floor_id"])
        oikos_to_ha_floor[of["floor_id"]] = hf["floor_id"]
        ha_to_oikos_floor[hf["floor_id"]] = of["floor_id"]
        changes: dict[str, dict[str, Any]] = {}
        o_norm = {
            "name": of.get("name") or of["floor_id"],
            "level": of.get("level"),
            "icon": of.get("icon"),
            "aliases": sorted(of.get("aliases") or []),
        }
        h_norm = {
            "name": hf.get("name") or hf["floor_id"],
            "level": hf.get("level"),
            "icon": hf.get("icon"),
            "aliases": sorted(hf.get("aliases") or []),
        }
        for field in ("name", "level", "icon", "aliases"):
            if o_norm[field] != h_norm[field]:
                changes[field] = {"oikos": o_norm[field], "ha": h_norm[field]}
        entry = {"oikos_id": of["floor_id"], "ha_id": hf["floor_id"], "name": o_norm["name"], "ha_name": h_norm["name"], "changes": changes}
        (floor_changed if changes else floor_in_sync).append(entry)

    floor_only_ha = [
        {"ha_id": hf["floor_id"], "name": hf.get("name", hf["floor_id"]), "level": hf.get("level")}
        for hf in ha_floors if hf["floor_id"] not in matched_ha_floors
    ]

    area_only_oikos: list[dict[str, Any]] = []
    area_changed: list[dict[str, Any]] = []
    area_in_sync: list[dict[str, Any]] = []
    matched_ha_areas: set[str] = set()
    ha_area_to_oikos: dict[str, str] = {}

    for oa in o_areas:
        ha = _match_ha_area(oa, ha_areas)
        expected_ha_floor = oikos_to_ha_floor.get(oa.get("floor_id") or "")
        if ha is None:
            area_only_oikos.append({
                "oikos_id": oa["area_id"],
                "name": oa.get("name", oa["area_id"]),
                "floor_id": oa.get("floor_id"),
            })
            continue
        matched_ha_areas.add(ha["area_id"])
        ha_area_to_oikos[ha["area_id"]] = oa["area_id"]
        changes = {}
        o_norm = {
            "name": oa.get("name") or oa["area_id"],
            "floor_id": expected_ha_floor,
            "icon": oa.get("icon"),
            "aliases": sorted(oa.get("aliases") or []),
            "labels": sorted(oa.get("labels") or []),
        }
        h_norm = {
            "name": ha.get("name") or ha["area_id"],
            "floor_id": ha.get("floor_id"),
            "icon": ha.get("icon"),
            "aliases": sorted(ha.get("aliases") or []),
            "labels": sorted(ha.get("labels") or []),
        }
        for field in ("name", "floor_id", "icon", "aliases", "labels"):
            if o_norm[field] != h_norm[field]:
                changes[field] = {"oikos": o_norm[field], "ha": h_norm[field]}
        entry = {"oikos_id": oa["area_id"], "ha_id": ha["area_id"], "name": o_norm["name"], "ha_name": h_norm["name"], "changes": changes}
        (area_changed if changes else area_in_sync).append(entry)

    area_only_ha = [
        {"ha_id": ha["area_id"], "name": ha.get("name", ha["area_id"]), "floor_id": ha.get("floor_id")}
        for ha in ha_areas if ha["area_id"] not in matched_ha_areas
    ]

    assigned_devices = [d for d in ha_devices if d.get("area_id")]
    return {
        "floors": {
            "only_in_oikos": floor_only_oikos,
            "only_in_ha": floor_only_ha,
            "changed": floor_changed,
            "in_sync": floor_in_sync,
        },
        "areas": {
            "only_in_oikos": area_only_oikos,
            "only_in_ha": area_only_ha,
            "changed": area_changed,
            "in_sync": area_in_sync,
        },
        "counts": {
            "push_creates": len(floor_only_oikos) + len(area_only_oikos),
            "push_updates": len(floor_changed) + len(area_changed),
            "pull_creates": len(floor_only_ha) + len(area_only_ha),
            "pull_updates": len(floor_changed) + len(area_changed),
            "in_sync": len(floor_in_sync) + len(area_in_sync),
            "ha_devices_total": len(ha_devices),
            "ha_devices_assigned": len(assigned_devices),
        },
        "ha_floor_map": oikos_to_ha_floor,
        "oikos_floor_map": ha_to_oikos_floor,
        "ha_area_map": ha_area_to_oikos,
    }


def _open_client(base_url: str, token: str) -> HAClient:
    return HAClient(base_url, token)


def snapshot() -> dict[str, Any]:
    saved = s.load_json(HA_SYNC_FILE, {"updated_at": None, "state": "not checked", "ha": {"floors": [], "areas": [], "devices": []}})
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    url = _ha_base_url()
    token_set = bool(os.environ.get("OIKOS_HA_TOKEN", "").strip())
    ha_state = saved.get("ha") or {"floors": [], "areas": [], "devices": []}
    stale = bool(saved.get("captured_at") and saved.get("state") != "read")
    return {
        "url": saved.get("url") or url,
        "env_key": "OIKOS_HA_TOKEN",
        "token_configured": token_set,
        "state": saved.get("state") or ("not checked" if token_set else "not configured"),
        "stale": stale,
        "detail": saved.get("detail") or ("Set OIKOS_HA_TOKEN via Infisical." if not token_set else "Read Home Assistant to preview diff."),
        "captured_at": saved.get("captured_at"),
        "updated_at": saved.get("updated_at"),
        "ha": ha_state,
        "diff": compute_diff(hou, ha_state),
    }


def preview() -> dict[str, Any]:
    """Read Home Assistant floor/area/device registries without mutating HA or House."""
    saved = s.load_json(HA_SYNC_FILE, {"updated_at": None, "ha": {"floors": [], "areas": [], "devices": []}})
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    url = _ha_base_url()
    token = os.environ.get("OIKOS_HA_TOKEN", "").strip()
    if not token:
        ha_state = saved.get("ha") or {"floors": [], "areas": [], "devices": []}
        result = {
            "url": url,
            "env_key": "OIKOS_HA_TOKEN",
            "token_configured": False,
            "state": "not configured",
            "stale": bool(saved.get("captured_at")),
            "detail": "Set OIKOS_HA_TOKEN via Infisical (long-lived Home Assistant access token).",
            "captured_at": saved.get("captured_at"),
            "updated_at": saved.get("updated_at"),
            "ha": ha_state,
        }
        s.save_json(HA_SYNC_FILE, result, preserve_timestamp=True)
        return {**result, "diff": compute_diff(hou, ha_state)}

    try:
        with _open_client(url, token) as client:
            ha_state = _project_ha_state(client)
        now = datetime.now(timezone.utc).isoformat()
        result = {
            "url": url,
            "env_key": "OIKOS_HA_TOKEN",
            "token_configured": True,
            "state": "read",
            "stale": False,
            "detail": f"Read {len(ha_state['floors'])} floor(s), {len(ha_state['areas'])} area(s), {len(ha_state['devices'])} device(s).",
            "captured_at": now,
            "ha": ha_state,
        }
        s.save_json(HA_SYNC_FILE, result)
        return {**result, "diff": compute_diff(hou, ha_state)}
    except PermissionError as exc:
        detail = str(exc)
    except Exception as exc:
        detail = f"Could not reach Home Assistant WebSocket ({type(exc).__name__}): {exc}"

    ha_state = saved.get("ha") or {"floors": [], "areas": [], "devices": []}
    result = {
        "url": url,
        "env_key": "OIKOS_HA_TOKEN",
        "token_configured": True,
        "state": "unavailable",
        "stale": bool(saved.get("captured_at")),
        "detail": detail,
        "captured_at": saved.get("captured_at"),
        "updated_at": saved.get("updated_at"),
        "ha": ha_state,
    }
    s.save_json(HA_SYNC_FILE, result, preserve_timestamp=True)
    return {**result, "diff": compute_diff(hou, ha_state)}


def apply(direction: Literal["push", "pull"]) -> dict[str, Any]:
    """Non-destructively sync floors and areas in the requested direction ('push' or 'pull')."""
    token = os.environ.get("OIKOS_HA_TOKEN", "").strip()
    if not token:
        raise PermissionError("Set OIKOS_HA_TOKEN via Infisical before syncing with Home Assistant.")
    url = _ha_base_url()
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    applied = {"direction": direction, "floors_created": 0, "floors_updated": 0, "areas_created": 0, "areas_updated": 0}

    with _open_client(url, token) as client:
        ha_state = _project_ha_state(client)

        if direction == "push":
            ha_floors = ha_state["floors"]
            ha_areas = ha_state["areas"]
            oikos_to_ha_floor: dict[str, str] = {}

            for of in hou.get("floors") or []:
                hf = _match_ha_floor(of, ha_floors)
                payload: dict[str, Any] = {
                    "name": of.get("name") or of["floor_id"],
                    "level": of.get("level"),
                    "icon": of.get("icon"),
                    "aliases": sorted(of.get("aliases") or []),
                }
                if hf is None:
                    create_payload = {k: v for k, v in payload.items() if v is not None}
                    created = client.call("config/floor_registry/create", **create_payload)
                    of["ha_floor_id"] = created["floor_id"]
                    oikos_to_ha_floor[of["floor_id"]] = created["floor_id"]
                    applied["floors_created"] += 1
                else:
                    of["ha_floor_id"] = hf["floor_id"]
                    oikos_to_ha_floor[of["floor_id"]] = hf["floor_id"]
                    if any(payload[k] != hf.get(k) for k in ("name", "level", "icon", "aliases")):
                        client.call("config/floor_registry/update", floor_id=hf["floor_id"], **payload)
                        applied["floors_updated"] += 1

            for oa in hou.get("areas") or []:
                ha = _match_ha_area(oa, ha_areas)
                ha_floor_id = oikos_to_ha_floor.get(oa.get("floor_id") or "")
                payload = {
                    "name": oa.get("name") or oa["area_id"],
                    "floor_id": ha_floor_id,
                    "icon": oa.get("icon"),
                    "aliases": sorted(oa.get("aliases") or []),
                    "labels": sorted(oa.get("labels") or []),
                }
                if ha is None:
                    create_payload = {k: v for k, v in payload.items() if v is not None}
                    created = client.call("config/area_registry/create", **create_payload)
                    oa["ha_area_id"] = created["area_id"]
                    applied["areas_created"] += 1
                else:
                    oa["ha_area_id"] = ha["area_id"]
                    if any(payload[k] != ha.get(k) for k in ("name", "floor_id", "icon", "aliases", "labels")):
                        client.call("config/area_registry/update", area_id=ha["area_id"], **payload)
                        applied["areas_updated"] += 1

            ha_state = _project_ha_state(client)

        elif direction == "pull":
            o_floors = hou.setdefault("floors", [])
            o_areas = hou.setdefault("areas", [])
            ha_to_oikos_floor: dict[str, str] = {}

            for hf in ha_state["floors"]:
                of = next(
                    (f for f in o_floors if f.get("ha_floor_id") == hf["floor_id"] or f.get("floor_id") == hf["floor_id"]
                     or (f.get("name") or "").strip().casefold() == (hf.get("name") or "").strip().casefold()),
                    None,
                )
                if of is None:
                    new_floor = {
                        "floor_id": hf["floor_id"],
                        "ha_floor_id": hf["floor_id"],
                        "name": hf["name"],
                        "level": hf.get("level"),
                        "icon": hf.get("icon"),
                        "aliases": list(hf.get("aliases") or []),
                    }
                    o_floors.append(new_floor)
                    ha_to_oikos_floor[hf["floor_id"]] = new_floor["floor_id"]
                    applied["floors_created"] += 1
                else:
                    of["ha_floor_id"] = hf["floor_id"]
                    ha_to_oikos_floor[hf["floor_id"]] = of["floor_id"]
                    changed = False
                    for field in ("name", "level", "icon", "aliases"):
                        val = list(hf.get(field) or []) if field == "aliases" else hf.get(field)
                        cur = list(of.get(field) or []) if field == "aliases" else of.get(field)
                        if cur != val:
                            of[field] = val
                            changed = True
                    if changed:
                        applied["floors_updated"] += 1

            for ha in ha_state["areas"]:
                oa = next(
                    (a for a in o_areas if a.get("ha_area_id") == ha["area_id"] or a.get("area_id") == ha["area_id"]
                     or (a.get("name") or "").strip().casefold() == (ha.get("name") or "").strip().casefold()),
                    None,
                )
                mapped_floor = ha_to_oikos_floor.get(ha.get("floor_id") or "")
                if oa is None:
                    new_area: dict[str, Any] = {
                        "area_id": ha["area_id"],
                        "ha_area_id": ha["area_id"],
                        "name": ha["name"],
                        "floor_id": mapped_floor,
                        "icon": ha.get("icon"),
                        "aliases": list(ha.get("aliases") or []),
                        "labels": list(ha.get("labels") or []),
                        "shells": [],
                    }
                    s.ensure_room_floor_slot(new_area)
                    o_areas.append(new_area)
                    applied["areas_created"] += 1
                else:
                    oa["ha_area_id"] = ha["area_id"]
                    changed = False
                    updates = {
                        "name": ha["name"],
                        "floor_id": mapped_floor if ha.get("floor_id") is not None else oa.get("floor_id"),
                        "icon": ha.get("icon"),
                        "aliases": list(ha.get("aliases") or []),
                        "labels": list(ha.get("labels") or []),
                    }
                    for field, val in updates.items():
                        cur = list(oa.get(field) or []) if field in ("aliases", "labels") else oa.get(field)
                        if cur != val:
                            oa[field] = val
                            changed = True
                    if changed:
                        applied["areas_updated"] += 1
        else:
            raise ValueError(f"Unknown sync direction: {direction}")

    s.save_json(s.HOUSE_FILE, hou)
    now = datetime.now(timezone.utc).isoformat()
    sync_record = {
        "url": url,
        "env_key": "OIKOS_HA_TOKEN",
        "token_configured": True,
        "state": "read",
        "stale": False,
        "detail": f"Synced ({direction}): +{applied['floors_created']}f/+{applied['areas_created']}a created, {applied['floors_updated']}f/{applied['areas_updated']}a updated.",
        "captured_at": now,
        "ha": ha_state,
    }
    s.save_json(HA_SYNC_FILE, sync_record)
    syn = prober.synthesize()
    return {
        "applied": applied,
        "house": hou,
        "synthesis": syn,
        "sync": {**sync_record, "diff": compute_diff(hou, ha_state)},
    }
