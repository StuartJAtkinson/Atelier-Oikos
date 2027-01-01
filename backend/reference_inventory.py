"""Read-only reference feeds and output-schema overlay for the Scans stage; never mutate upstream or the House."""

from __future__ import annotations

import json
import os
import ssl
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

import store


FEEDS: tuple[tuple[str, ...], ...] = (
    ("Scanopy", "https://scanopy.stuartjatkinson.co.uk", "OIKOS_SCANOPY_TOKEN", (
        ("hosts", "/api/v1/hosts", ("id", "name", "device_type")),
        ("services", "/api/v1/services", ("id", "name", "host_id")),
    )),
    ("NetBox", "https://netbox.stuartjatkinson.co.uk", "OIKOS_NETBOX_TOKEN", (
        ("devices", "/api/dcim/devices/", ("id", "name")),
        ("device interfaces", "/api/dcim/interfaces/", ("id", "name", "device")),
        ("virtual machines", "/api/virtualization/virtual-machines/", ("id", "name")),
        ("VM interfaces", "/api/virtualization/interfaces/", ("id", "name", "virtual_machine")),
        ("prefixes", "/api/ipam/prefixes/", ("id", "prefix")),
        ("IP addresses", "/api/ipam/ip-addresses/", ("id", "address", "assigned_object_type", "assigned_object_id")),
    )),
    ("Stratum", "https://stratum.stuartjatkinson.co.uk", "OIKOS_STRATUM_TOKEN", (
        ("nodes", "/api/nodes", ("id", "name", "host", "type", "os_type", "status")),
        ("guests", "/api/tree", ("id", "name", "kind", "proxmox_vmid", "proxmox_node", "status")),
    )),
    ("Homelable", "https://homelable.stuartjatkinson.co.uk", "OIKOS_HOMELABLE_TOKEN", (
        ("canvas nodes", "/api/v1/nodes", ("id", "label", "hostname", "ip", "type", "status")),
        ("discovered queue", "/api/v1/scan/pending", ("id", "hostname", "ip", "mac", "suggested_type", "discovery_source")),
        ("topology edges", "/api/v1/edges", ("id", "source", "target", "type", "label")),
    )),
    ("LibreNMS", "https://librenms.stuartjatkinson.co.uk", "OIKOS_LIBRENMS_TOKEN", (
        ("SNMP devices", "/api/v0/devices", ("device_id", "hostname", "sysName", "os", "status")),
        ("interfaces & bridges", "/api/v0/ports?columns=port_id,device_id,ifName,ifOperStatus", ("port_id", "device_id", "ifName", "ifOperStatus")),
    )),
)

SSL_CTX = ssl.create_default_context()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _headers_for(name: str, auth_or_token: str) -> dict[str, str]:
    if name == "Homelable" and not auth_or_token.startswith(("Bearer ", "Token ")):
        return {"Accept": "application/json", "X-MCP-Service-Key": auth_or_token}
    if name == "LibreNMS" and not auth_or_token.startswith(("Bearer ", "Token ")):
        return {"Accept": "application/json", "X-Auth-Token": auth_or_token, "Authorization": f"Bearer {auth_or_token}"}
    if auth_or_token.startswith(("Bearer ", "Token ")):
        return {"Accept": "application/json", "Authorization": auth_or_token}
    return {"Accept": "application/json", "Authorization": f"Bearer {auth_or_token}"}


def _fetch(url: str, auth: str, feed_name: str = "") -> Any:
    headers = _headers_for(feed_name, auth)
    req = Request(url, headers=headers)
    opener = build_opener(HTTPSHandler(context=SSL_CTX), NoRedirect())
    with opener.open(req, timeout=8) as response:
        if response.headers.get_content_type() != "application/json":
            raise ValueError("Not a JSON response")
        return json.loads(response.read(4_000_000))


def _project_row(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    out = {k: row[k] for k in fields if k in row and row[k] is not None}
    if "name" not in out:
        for alt in ("label", "sysName", "hostname", "ifName", "ip"):
            if alt in out and out[alt]:
                out["name"] = str(out[alt])
                break
    return out


def _collection(origin: str, path: str, fields: tuple[str, ...], auth: str, scanopy: bool | str = False) -> dict[str, Any]:
    """Fetch and project one API collection, keeping only explicit non-secret fields."""
    feed_name = "Scanopy" if scanopy is True else ("NetBox" if scanopy is False else str(scanopy))

    # Paginated feeds: Scanopy & NetBox
    if feed_name in ("Scanopy", "NetBox"):
        is_scanopy = feed_name == "Scanopy"
        rows: list[dict[str, Any]] = []
        for _ in range(20):
            sep = "&" if "?" in path else "?"
            call_args = (f"{origin}{path}{sep}{urlencode({'limit': 100, 'offset': len(rows)})}", auth)
            body = _fetch(*call_args) if feed_name in ("Scanopy", "NetBox") else _fetch(*call_args, feed_name)
            if is_scanopy:
                if body["success"] is not True:
                    raise ValueError("Scanopy reported failure")
                batch = body["data"]
                more = body["meta"]["pagination"]["has_more"]
            else:
                batch = body["results"]
                more = bool(body["next"])
            if not isinstance(batch, list) or (more and not batch):
                raise ValueError("Invalid inventory page")
            for row in batch:
                projected = {k: row[k] for k in fields if k in row}
                if not is_scanopy:
                    for owner in ("device", "virtual_machine"):
                        if owner in projected:
                            related = projected.pop(owner)
                            projected[f"{owner}_id"] = related.get("id") if isinstance(related, dict) else None
                rows.append(projected)
            if not more:
                return {"count": len(rows), "items": rows, "truncated": False}
        return {"count": len(rows), "items": rows, "truncated": True}

    # Single-shot JSON feeds: Stratum, Homelable, LibreNMS
    body = _fetch(f"{origin}{path}", auth, feed_name)
    raw_items: list[dict[str, Any]] = []
    if feed_name == "Stratum":
        nodes = body.get("nodes") if isinstance(body, dict) else None
        if not isinstance(nodes, list):
            raise ValueError("Invalid Stratum response")
        if path == "/api/tree":
            for n in nodes:
                if isinstance(n, dict):
                    raw_items.extend(v for v in (n.get("vms") or []) if isinstance(v, dict))
                    raw_items.extend(c for c in (n.get("containers") or []) if isinstance(c, dict))
        else:
            raw_items = [n for n in nodes if isinstance(n, dict)]
    elif feed_name == "Homelable":
        if not isinstance(body, list):
            raise ValueError("Invalid Homelable response")
        raw_items = [x for x in body if isinstance(x, dict)]
    elif feed_name == "LibreNMS":
        if not isinstance(body, dict) or body.get("status") != "ok":
            raise ValueError("Invalid LibreNMS response")
        key = "ports" if "/ports" in path else "devices"
        arr = body.get(key)
        if not isinstance(arr, list):
            raise ValueError("Invalid LibreNMS list")
        raw_items = [x for x in arr if isinstance(x, dict)]
    else:
        raise ValueError(f"Unsupported feed: {feed_name}")

    truncated = len(raw_items) > 2000
    projected = [_project_row(row, fields) for row in raw_items[:2000]]
    return {"count": len(raw_items), "items": projected, "truncated": truncated}


def _auth_header_value(name: str, token: str) -> str:
    if name == "Homelable":
        return token
    if name == "LibreNMS":
        return token
    scheme = "Bearer" if name in ("Scanopy", "Stratum") or token.startswith("nbt_") else "Token"
    return f"{scheme} {token}"


def _read_feed(feed: tuple[str, ...], previous: dict[str, Any]) -> dict[str, Any]:
    name, origin, key, collections = feed
    result: dict[str, Any] = {"name": name, "url": origin, "env_key": key}
    token = os.environ.get(key, "").strip()
    if not token and name == "Scanopy":
        token = os.environ.get("SCANOPY_API_KEY", "").strip()
    if not token:
        state, detail = "not configured", f"Set {key} via Infisical."
    else:
        auth_val = _auth_header_value(name, token)
        mode_arg: bool | str = True if name == "Scanopy" else (False if name == "NetBox" else name)
        try:
            data = {
                label: _collection(origin, path, fields, auth_val, mode_arg)
                for label, path, fields in collections
            }
            return {
                **result,
                "state": "read",
                "stale": False,
                "detail": "Read-only inventory snapshot",
                "collections": data,
                "captured_at": datetime.now(timezone.utc).isoformat(),
            }
        except HTTPError as exc:
            state, detail = "unavailable", f"HTTP {exc.code} from the inventory API."
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            state, detail = "unavailable", "Could not read a valid inventory response."
    return {
        **result,
        "state": state,
        "stale": bool(previous.get("captured_at")),
        "detail": detail,
        "collections": previous.get("collections", {}),
        "captured_at": previous.get("captured_at"),
    }


def _count_oikos_layers() -> dict[str, int]:
    hou = store.load_json(store.HOUSE_FILE, store.DEFAULT_HOUSE)
    scn = store.load_json(store.SCANS_FILE, {"tree": [], "egress": []})
    acc = store.load_json(store.ACCESS_FILE, store.DEFAULT_ACCESS)

    physical = 2 + len(hou.get("floors") or []) + len(hou.get("areas") or [])

    def walk_shells(nodes: list[dict[str, Any]]) -> int:
        total = 0
        for n in nodes:
            if n.get("kind") in store.PHYSICAL_SLOTS or n.get("kind") in ("plant_pot", "object", "item", "electrical", "water"):
                total += 1
            total += walk_shells(n.get("children") or [])
        return total

    for a in hou.get("areas") or []:
        physical += walk_shells(a.get("shells") or [])

    counts = {"physical": physical, "network": len(scn.get("egress") or []), "hosts": len(acc.get("devices") or []), "runtimes": 0, "guests": 0, "apps": 0}

    def walk_scan(nodes: list[dict[str, Any]]) -> None:
        for n in nodes:
            k = n.get("kind", "")
            if k in ("workstation", "iot", "lan_device"):
                counts["hosts"] += 1
            elif k in ("hypervisor", "podman", "docker"):
                counts["runtimes"] += 1
            elif k in ("vm", "lxc", "container"):
                counts["guests"] += 1
            elif k == "app":
                counts["apps"] += 1
            walk_scan(n.get("children") or [])

    walk_scan(scn.get("tree") or [])
    return counts


def build_schema_overlay(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Overlay all 5 external scanner output schemas onto Atelier-Oikos's 12-layer BFO/Wikidata anatomy."""
    by_name = {s.get("name"): (s.get("collections") or {}) for s in sources}

    def cnt(src: str, col: str) -> int | None:
        c = (by_name.get(src) or {}).get(col)
        return int(c["count"]) if isinstance(c, dict) and "count" in c else None

    oikos = _count_oikos_layers()
    netbox_network_counts = [n for col in ("prefixes", "IP addresses", "device interfaces", "VM interfaces") if (n := cnt("NetBox", col)) is not None]

    return [
        {
            "layer": "L1–L6 · Physical Site & Shells",
            "ontology": "Q2221906 / Q41176 / Q180516 / Q14745 · BFO P361 (part_of) & P276 (located_in)",
            "oikos": {"schema": "house.{location, building, floors[], areas[].shells[]} (HA area_id/floor_id)", "count": oikos["physical"]},
            "Scanopy": {"schema": "sites.{id, name} (logical site scope only; no room/shell geometry)", "count": None},
            "NetBox": {"schema": "dcim.{sites, locations, racks} (manual datacenter rack model)", "count": None},
            "Stratum": {"schema": "— (starts at compute node)", "count": None},
            "Homelable": {"schema": "racks / canvas.{pos_x, pos_y} (2D diagram & rack U-slots)", "count": None},
            "LibreNMS": {"schema": "devices.sysLocation (flat SNMP location string)", "count": None},
        },
        {
            "layer": "L7 · Network, Subnets, Ports & Egress",
            "ontology": "Q1301371 (network) · P2789 (connects_with) + Traefik egress",
            "oikos": {"schema": "scans.egress[].{router, host, target, authelia} + ARP sweep", "count": oikos["network"]},
            "Scanopy": {"schema": "subnets.{cidr, vlan} + daemon_interfaced_subnets (L2 ARP/SNMP)", "count": None},
            "NetBox": {"schema": "IP prefixes + IP addresses → device/VM interfaces → owners (NetBox IDs)", "count": sum(netbox_network_counts) if netbox_network_counts else None},
            "Stratum": {"schema": "nodes/{id}/{proxy, dns, topology} + security/ports", "count": None},
            "Homelable": {"schema": "edges[].{id, source, target, type, vlan_id}", "count": cnt("Homelable", "topology edges")},
            "LibreNMS": {"schema": "ports[].{port_id, device_id, ifName, ifOperStatus} + LLDP links", "count": cnt("LibreNMS", "interfaces & bridges")},
        },
        {
            "layer": "L8–L9 · Bare-Metal Hosts, Routers & LAN",
            "ontology": "Q68 (computer) / Q5318 (router) / Q192525 (workstation) · P276 (location) & P2283 (uses)",
            "oikos": {"schema": "access.devices[].{id, ip, kind} + lan-discovered.{ip, mac, kind}", "count": oikos["hosts"]},
            "Scanopy": {"schema": "hosts[].{id, name, device_type} (flattens physical + LXC/VM IPs)", "count": cnt("Scanopy", "hosts")},
            "NetBox": {"schema": "dcim.devices[].{id, name}", "count": cnt("NetBox", "devices")},
            "Stratum": {"schema": "nodes[].{id, name, host, type, os_type, status} (mTLS agent)", "count": cnt("Stratum", "nodes")},
            "Homelable": {"schema": "nodes[].{label, hostname, ip, type} + scan/pending[].{ip, mac, discovery_source}", "count": (cnt("Homelable", "canvas nodes") or 0) + (cnt("Homelable", "discovered queue") or 0) if cnt("Homelable", "canvas nodes") is not None else None},
            "LibreNMS": {"schema": "devices[].{device_id, hostname, sysName, os, status} (SNMPv2c)", "count": cnt("LibreNMS", "SNMP devices")},
        },
        {
            "layer": "L10 · Hypervisors & Container Runtimes",
            "ontology": "Q1077480 (hypervisor) / Q70876440 (Podman) / Q15206305 (Docker) · P361 (part_of)",
            "oikos": {"schema": "scans.tree[kind=hypervisor] + nested pct exec kind in (podman, docker)", "count": oikos["runtimes"]},
            "Scanopy": {"schema": "hosts.virtualization_service_id + socket credentials", "count": None},
            "NetBox": {"schema": "virtualization.clusters (manual cluster definition)", "count": None},
            "Stratum": {"schema": "nodes[].capabilities.{proxmox, docker, agent, systemd}", "count": cnt("Stratum", "nodes")},
            "Homelable": {"schema": "proxmox importer tag in discovery_sources", "count": None},
            "LibreNMS": {"schema": "os=proxmox host polling", "count": None},
        },
        {
            "layer": "L11 · Guests (VMs, LXCs & OCI Containers)",
            "ontology": "Q192726 (virtual machine) · P361 (part_of)",
            "oikos": {"schema": "pct list LXCs + nested podman ps / docker ps inside running LXCs", "count": oikos["guests"]},
            "Scanopy": {"schema": "Proxmox guests merged into hosts[] via PVE API", "count": None},
            "NetBox": {"schema": "virtualization.virtual-machines[].{id, name}", "count": cnt("NetBox", "virtual machines")},
            "Stratum": {"schema": "tree.nodes[].vms[].{proxmox_vmid, kind, name, status} + host containers[]", "count": cnt("Stratum", "guests")},
            "Homelable": {"schema": "scan/pending Proxmox children (suggested_type)", "count": None},
            "LibreNMS": {"schema": "— (requires snmpd inside each guest)", "count": None},
        },
        {
            "layer": "L12 · Listening Apps, Services & Diagnostics",
            "ontology": "Q166142 (application software) · P361 (part_of) → Traefik egress",
            "oikos": {"schema": "ss -tlnp process:port per LXC & LAN TCP fingerprint", "count": oikos["apps"]},
            "Scanopy": {"schema": "services[].{id, name, host_id}", "count": cnt("Scanopy", "services")},
            "NetBox": {"schema": "ipam.services (manual port attachment)", "count": None},
            "Stratum": {"schema": "UID/GID bind-mount diagnostics, Trivy CVEs, inotify file-watch", "count": None},
            "Homelable": {"schema": "nodes[].services (nmap -sV + HTTP probe + auto markdown docs)", "count": None},
            "LibreNMS": {"schema": "RRD health sensors, CPU/RAM/storage & interface traffic counters", "count": None},
        },
    ]


def snapshot() -> dict[str, Any]:
    data = store.load_json(store.REFERENCES_FILE, {"updated_at": None, "sources": []})
    for source in data.get("sources", []):
        source["stale"] = bool(source.get("captured_at") and source.get("state") != "read")
    data["schema_overlay"] = build_schema_overlay(data.get("sources") or [])
    return data


def refresh() -> dict[str, Any]:
    saved = store.load_json(store.REFERENCES_FILE, {"sources": []})
    previous = {source["name"]: source for source in saved.get("sources", [])}
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        sources = list(pool.map(lambda feed: _read_feed(feed, previous.get(feed[0], {})), FEEDS))
    result = {"updated_at": saved.get("updated_at"), "sources": sources, "schema_overlay": build_schema_overlay(sources)}
    store.save_json(store.REFERENCES_FILE, result, preserve_timestamp=not any(source["state"] == "read" for source in sources))
    return result
