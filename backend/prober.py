"""Deterministic 6-step pipeline engine: Access -> Daemons -> Scans -> Synthesis."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import re
import socket
import subprocess
from typing import Any

import yaml

import store as s


def _ssh_key() -> str:
    return os.path.expanduser("~/.ssh/id_proxmox")


def _ssh_run(host: str, cmd: str, timeout: int = 10) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["ssh", "-i", _ssh_key(), "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", f"root@{host}", cmd],
            capture_output=True, text=True, timeout=timeout,
        )
        return res.returncode == 0, res.stdout.strip()
    except Exception as exc:
        return False, str(exc)


def _tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_access() -> dict[str, Any]:
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    devs = acc.get("devices", [])
    now = datetime.now(timezone.utc).isoformat()

    def _probe_one(d: dict[str, Any]) -> None:
        ip = d.get("ip", "")
        method = d.get("method", "ping")
        if method == "ssh":
            ok, out = _ssh_run(ip, "hostname; uname -sr")
            detail = (out.splitlines()[0] if out else "SSH reachable") if ok else "SSH unreachable"
        elif method == "http":
            port = int(d.get("port", 80))
            ok = _tcp_open(ip, port)
            detail = f"TCP :{port} {'open' if ok else 'closed'}"
        else:
            ok = _tcp_open(ip, 80) or _tcp_open(ip, 22)
            detail = "Router reachable" if ok else "Unreachable"

        if ok:
            d.update(detail=detail, captured_at=now, stale=False)
            d.pop("probe_error", None)
        else:
            if d.get("reachable") is True and not d.get("captured_at"):
                d["captured_at"] = acc.get("updated_at")
            d.update(stale=bool(d.get("captured_at")), probe_error=detail)
        d["reachable"] = ok

    if devs:
        with ThreadPoolExecutor(max_workers=min(8, len(devs))) as pool:
            list(pool.map(_probe_one, devs))
    s.save_json(s.ACCESS_FILE, acc, preserve_timestamp=not any(d.get("reachable") for d in devs))
    return acc


def evaluate_daemons() -> dict[str, Any]:
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    previous = s.load_json(s.DAEMONS_FILE, {"items": []})
    prior_items = {item["device_id"]: item for item in previous.get("items", [])}
    now = datetime.now(timezone.utc).isoformat()
    items = []
    for d in acc.get("devices", []):
        kind = d.get("kind", "device")
        ip = d.get("ip", "")
        if kind == "proxmox":
            if d.get("reachable"):
                ok, out = _ssh_run(ip, "ps -eo comm= | grep -E '^(scanopy-daemon|stratum-agent|snmpd|lldpd|beszel-agent)$' | sort -u")
                running = [l for l in out.splitlines() if l.strip()] if ok else []
            else:
                running = []
            items.append({
                "device_id": d["id"],
                "name": d["name"],
                "ip": ip,
                "required_for_shells": "None (SSH + pct exec sufficient)",
                "optional_daemons": "scanopy-daemon, stratum-agent, snmpd, lldpd, beszel-agent",
                "detected": running,
                "status": "ready" if d.get("reachable") else "offline",
            })
        elif kind == "home_assistant":
            port = int(d.get("port", 8123))
            ready = _tcp_open(ip, port)
            items.append({
                "device_id": d["id"],
                "name": d["name"],
                "ip": ip,
                "required_for_shells": "Home Assistant REST/WS API",
                "optional_daemons": "None",
                "port": port,
                "detected": [f"HA endpoint TCP :{port}"] if ready else [],
                "status": "ready" if ready else "offline",
            })
        else:
            items.append({
                "device_id": d["id"],
                "name": d["name"],
                "ip": ip,
                "required_for_shells": "RouterOS API / ARP / DHCP",
                "optional_daemons": "None",
                "detected": ["routeros"] if d.get("reachable") else [],
                "status": "ready" if d.get("reachable") else "offline",
            })
    for item in items:
        if item["status"] == "ready":
            item.update(captured_at=now, stale=False)
            continue
        prior = prior_items.get(item["device_id"], {})
        if prior.get("ip") == item["ip"] and prior.get("port", 8123) == item.get("port", 8123):
            stamp = prior.get("captured_at") or (previous.get("updated_at") if prior.get("status") == "ready" else None)
            if stamp:
                item.update(detected=prior.get("detected", []), captured_at=stamp, stale=True)
    out = {**previous, "items": items}
    s.save_json(s.DAEMONS_FILE, out, preserve_timestamp=not any(item["status"] == "ready" for item in items))
    return out


def _parse_ct_runtimes(ip: str, ctid: int, out: str, log: list[str]) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    sections = {"podman": [], "docker": [], "ss": []}
    cur: str | None = None
    for line in out.splitlines():
        if line == "__PODMAN__":
            cur = "podman"
        elif line == "__DOCKER__":
            cur = "docker"
        elif line == "__SS__":
            cur = "ss"
        elif cur is not None:
            sections[cur].append(line)

    podman_out = "\n".join(sections["podman"]).strip()
    if podman_out.startswith("["):
        try:
            items = json.loads(podman_out)
            if items:
                pnode = {"id": f"{ip}:{ctid}:podman", "name": "Podman", "kind": "podman", "children": []}
                for c in items:
                    names = c.get("Names") or [c.get("Id", "")[:12]]
                    cname = names[0] if isinstance(names, list) else str(names)
                    pnode["children"].append({"id": f"{ip}:{ctid}:podman:{cname}", "name": cname, "kind": "container", "children": []})
                children.append(pnode)
                log.append(f"  [{ip} CT {ctid}] podman -> {len(items)}")
        except Exception:
            pass

    docker_lines = [l.strip() for l in sections["docker"] if l.strip()]
    if docker_lines:
        dnode = {"id": f"{ip}:{ctid}:docker", "name": "Docker", "kind": "docker", "children": []}
        for cname in docker_lines:
            dnode["children"].append({"id": f"{ip}:{ctid}:docker:{cname}", "name": cname, "kind": "container", "children": []})
        children.append(dnode)
        log.append(f"  [{ip} CT {ctid}] docker -> {len(dnode['children'])}")

    seen = set()
    for line in sections["ss"]:
        if "|" not in line:
            continue
        addr, proc = line.split("|", 1)
        port = addr.rsplit(":", 1)[-1]
        if not port.isdigit() or port in ("22", "25") or port in seen:
            continue
        seen.add(port)
        m = re.search(r'"([^"]+)"', proc)
        pname = m.group(1) if m else f"svc-{port}"
        children.append({"id": f"{ip}:{ctid}:app:{pname}:{port}", "name": f"{pname} :{port}", "kind": "app", "port": int(port), "children": []})
    return children


def _probe_ct_runtimes(ip: str, ctid: int, log: list[str]) -> list[dict[str, Any]]:
    cmd = (
        f"pct exec {ctid} -- sh -c '"
        "echo __PODMAN__; podman ps --format json 2>/dev/null; "
        "echo __DOCKER__; docker ps --format \"{{{{.Names}}}}\" 2>/dev/null; "
        "echo __SS__; ss -tlnp 2>/dev/null | awk '\\''NR>1 {print $4\"|\"$6}'\\'''"
    )
    ok, out = _ssh_run(ip, cmd, timeout=12)
    if not ok or not out:
        return []
    return _parse_ct_runtimes(ip, ctid, out, log)


def _probe_lan_neighbors(nas_ip: str, known_ips: set[str], log: list[str]) -> list[dict[str, Any]]:
    """Discover as-is LAN devices via ARP/neighbor table + lightweight TCP service fingerprint."""
    ok, out = _ssh_run(nas_ip, "ip neigh show dev vmbr0 2>/dev/null", timeout=8)
    if not ok or not out:
        return []
    probe_ports = (22, 80, 443, 445, 3389, 8006, 8008, 8080, 8123)
    candidates: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if not parts or not parts[0].startswith("192.168.88."):
            continue
        ip = parts[0]
        if ip in known_ips or "FAILED" in line:
            continue
        mac = parts[parts.index("lladdr") + 1] if "lladdr" in parts and parts.index("lladdr") + 1 < len(parts) else ""
        candidates.append((ip, mac))

    def _scan_host(item: tuple[str, str]) -> dict[str, Any]:
        ip, mac = item
        with ThreadPoolExecutor(max_workers=len(probe_ports)) as pool:
            results = list(pool.map(lambda p: (p, _tcp_open(ip, p, timeout=0.4)), probe_ports))
        open_ports = [p for p, is_open in results if is_open]
        kind = "workstation" if (3389 in open_ports or 445 in open_ports) else ("iot" if 8008 in open_ports else "lan_device")
        return {
            "id": f"lan:{ip}",
            "name": f"{ip} ({mac})" if mac else ip,
            "ip": ip,
            "mac": mac,
            "kind": kind,
            "open_ports": open_ports,
            "children": [{"id": f"lan:{ip}:p{p}", "name": f"tcp :{p}", "kind": "app", "port": p, "children": []} for p in open_ports],
        }

    with ThreadPoolExecutor(max_workers=min(16, max(1, len(candidates)))) as pool:
        found = list(pool.map(_scan_host, candidates))
    log.append(f"[OK] LAN ARP/port sweep -> {len(found)} additional LAN devices")
    return found


def run_scans() -> dict[str, Any]:
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    log: list[str] = []
    tree: list[dict[str, Any]] = []
    for d in acc.get("devices", []):
        if d.get("kind") != "proxmox":
            continue
        ip = d["ip"]
        ok, ver = _ssh_run(ip, "pveversion 2>/dev/null | head -n1")
        if not ok:
            log.append(f"[MISS] {d['name']} ({ip}) unreachable")
            continue
        log.append(f"[OK] {d['name']} ({ip}) -> {ver}")
        pve = {"id": f"{d['id']}:pve", "name": ver or "Proxmox VE", "kind": "hypervisor", "children": []}
        ok_ct, ct_out = _ssh_run(ip, "pct list 2>/dev/null | awk 'NR>1 {print $1\"|\"$2\"|\"$NF}'")
        if ok_ct and ct_out:
            running_cts: list[tuple[int, dict[str, Any]]] = []
            for line in ct_out.splitlines():
                parts = line.split("|")
                if len(parts) < 3 or not parts[0].isdigit():
                    continue
                ctid, st, name = int(parts[0]), parts[1], parts[2]
                ct_node = {"id": f"{d['id']}:ct:{ctid}", "name": f"CT {ctid} · {name}", "kind": "lxc", "ctid": ctid, "status": st, "children": []}
                if st == "running":
                    running_cts.append((ctid, ct_node))
                pve["children"].append(ct_node)
            if running_cts:
                def _scan_ct(item: tuple[int, dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
                    ct_log: list[str] = []
                    kids = _probe_ct_runtimes(ip, item[0], ct_log)
                    return item[1], kids, ct_log

                with ThreadPoolExecutor(max_workers=min(8, len(running_cts))) as pool:
                    for ct_node, kids, ct_log in pool.map(_scan_ct, running_cts):
                        ct_node["children"] = kids
                        log.extend(ct_log)
        tree.append({"id": d["id"], "name": d["name"], "ip": ip, "kind": "device", "children": [pve]})

    nas_ip = next(
        (d.get("ip") for d in acc.get("devices", []) if d.get("id") == "pve-sja-nas" and d.get("ip")),
        next((d.get("ip") for d in acc.get("devices", []) if d.get("kind") == "proxmox" and d.get("ip")), None),
    )

    # Traefik egress on CT 1207
    egress: list[dict[str, Any]] = []
    ok_t, out_t = (
        _ssh_run(nas_ip, 'pct exec 1207 -- sh -c "tail -n +1 /etc/traefik/conf.d/*.y*ml 2>/dev/null"')
        if nas_ip else (False, "")
    )
    if ok_t and out_t:
        for chunk in re.split(r"(?m)^==> .+ <==$", out_t):
            body = chunk.strip()
            if not body:
                continue
            try:
                doc = yaml.safe_load(body) or {}
            except Exception:
                continue
            http = doc.get("http") or {}
            services = http.get("services") or {}
            for rname, rcfg in (http.get("routers") or {}).items():
                m = re.search(r"Host\(`([^`]+)`\)", rcfg.get("rule", ""))
                host = m.group(1) if m else rname
                svc = rcfg.get("service", rname)
                srvs = (((services.get(svc) or {}).get("loadBalancer") or {}).get("servers") or [])
                egress.append({"router": rname, "host": host, "authelia": "authelia" in (rcfg.get("middlewares") or []), "target": srvs[0].get("url", "") if srvs else ""})
        log.append(f"[OK] Traefik CT 1207 -> {len(egress)} egress routes")

    known_ips = {d.get("ip") for d in acc.get("devices", []) if d.get("ip")}
    lan_devices = _probe_lan_neighbors(nas_ip, known_ips, log) if nas_ip else []
    if lan_devices:
        tree.append({"id": "lan-discovered", "name": "Discovered LAN Devices", "kind": "network", "children": lan_devices})

    res = {"tree": tree, "egress": sorted(egress, key=lambda x: x["host"]), "log": log}
    s.save_json(s.SCANS_FILE, res)
    _update_auto_meta(res["tree"])
    return res


def _update_auto_meta(tree: list[dict[str, Any]]) -> None:
    """Track last-seen and offline timestamps for auto-discovered nodes in house.json."""
    now = datetime.now(timezone.utc).isoformat()
    seen: set[str] = set()

    def collect(nodes: list[dict[str, Any]]) -> None:
        for n in nodes:
            seen.add(n["id"])
            collect(n.get("children") or [])

    collect(tree)
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    auto_meta: dict[str, dict[str, str]] = dict(hou.get("auto_meta") or {})
    for nid in seen:
        entry = dict(auto_meta.get(nid) or {})
        entry["last_seen_at"] = now
        entry.pop("offline_since", None)
        auto_meta[nid] = entry
    for nid, entry in list(auto_meta.items()):
        if nid not in seen and entry.get("last_seen_at") and not entry.get("offline_since"):
            entry = dict(entry)
            entry["offline_since"] = now
            auto_meta[nid] = entry
    hou["auto_meta"] = auto_meta
    s.save_json(s.HOUSE_FILE, hou)


def synthesize() -> dict[str, Any]:
    """Overlay physical house rooms/furniture/devices + scanned shells + egress into a unified DAG & HA export."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    scn = s.load_json(s.SCANS_FILE, {"tree": [], "egress": []})
    scanned_by_id = {n["id"]: n for n in scn.get("tree", [])}

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    attached_refs: set[str] = set()
    seen_nodes: set[str] = set()
    aliases: dict[str, str] = hou.get("aliases") or {}
    auto_meta: dict[str, dict] = hou.get("auto_meta") or {}

    def walk(node: dict[str, Any], parent_id: str | None, source: str = "manual") -> None:
        if node["id"] in seen_nodes:
            return
        if parent_id:
            edges.append({"a": parent_id, "b": node["id"], "type": "contains"})
        seen_nodes.add(node["id"])
        display_name = aliases.get(node["id"], node["name"])
        n_obj: dict[str, Any] = {"id": node["id"], "name": display_name, "kind": node.get("kind", "shell"), "source": source}
        if node.get("role"):
            n_obj["role"] = node["role"]
        if source == "auto":
            meta = auto_meta.get(node["id"]) or {}
            if meta.get("offline_since"):
                n_obj["offline_since"] = meta["offline_since"]
            if meta.get("last_seen_at"):
                n_obj["last_seen_at"] = meta["last_seen_at"]
            for field in ("ip", "mac", "version"):
                if node.get(field):
                    n_obj[field] = node[field]
        if node.get("device_ref") and node["device_ref"] in scanned_by_id:
            sc = scanned_by_id[node["device_ref"]]
            for field in ("ip", "mac", "version"):
                if sc.get(field) and field not in n_obj:
                    n_obj[field] = sc[field]
        nodes.append(n_obj)
        children = list(node.get("children") or [])
        for c in children:
            walk(c, node["id"], source)
        if node.get("device_ref") and node["device_ref"] in scanned_by_id:
            attached_refs.add(node["device_ref"])
            for c in (scanned_by_id[node["device_ref"]].get("children") or []):
                walk(c, node["id"], "auto")

    loc = hou.get("location") or {"id": "loc-home", "name": "Home Address (Earth)", "kind": "location"}
    bldg = hou.get("building") or {"id": "bldg-main", "name": hou.get("house_name", "Main House"), "kind": "building"}
    nodes.append({"id": loc["id"], "name": aliases.get(loc["id"], loc["name"]), "kind": "location", "source": "manual"})
    nodes.append({"id": bldg["id"], "name": aliases.get(bldg["id"], bldg["name"]), "kind": "building", "source": "manual"})
    edges.append({"a": loc["id"], "b": bldg["id"], "type": "contains"})

    for area in hou.get("areas", []):
        aid = f"area:{area['area_id']}"
        nodes.append({"id": aid, "name": aliases.get(aid, area["name"]), "kind": "room", "source": "manual", "ha_area_id": area["area_id"], "ha_floor_id": area.get("floor_id")})
        edges.append({"a": bldg["id"], "b": aid, "type": "contains"})
        for sh in area.get("shells", []):
            walk(sh, aid, "manual")

    if "lan-discovered" in scanned_by_id and "lan-discovered" not in attached_refs:
        router_node = next((n["id"] for n in nodes if n["id"] == "dev-router" or n.get("kind") == "router"), None)
        walk(scanned_by_id["lan-discovered"], router_node, "auto")

    for link in hou.get("links", []):
        if link.get("a") and link.get("b"):
            edges.append({"a": link["a"], "b": link["b"], "type": link.get("type", "utility")})

    egress_routes = scn.get("egress") or scn.get("ingress") or []
    if egress_routes:
        traefik_id = "pve-sja-nas:ct:1207"
        has_traefik = any(n["id"] == traefik_id for n in nodes)
        nodes.append({"id": "internet", "name": "Internet (Published)", "kind": "internet"})
        for r in egress_routes:
            rid = f"egress:{r['host']}"
            nodes.append({"id": rid, "name": r["host"], "kind": "egress"})
            if has_traefik:
                edges.append({"a": traefik_id, "b": rid, "type": "egress"})
            edges.append({"a": rid, "b": "internet", "type": "egress"})

    device_areas: list[dict[str, Any]] = []

    def collect_ha_devices(shell_nodes: list[dict[str, Any]], area_id: str, via_slot: str | None = None) -> None:
        for sh in shell_nodes:
            if sh.get("device_ref"):
                device_areas.append({"device_ref": sh["device_ref"], "node_id": sh["id"], "area_id": area_id, "via_slot": via_slot})
            collect_ha_devices(sh.get("children") or [], area_id, sh["id"])

    for area in hou.get("areas", []):
        collect_ha_devices(area.get("shells") or [], area["area_id"])

    ha_export = {
        "schema": "home_assistant_v1",
        "floors": [
            {"floor_id": f["floor_id"], "name": f.get("name", f["floor_id"]), "level": f.get("level"),
             "icon": f.get("icon"), "aliases": f.get("aliases") or []}
            for f in hou.get("floors", [])
        ],
        "areas": [
            {"area_id": a["area_id"], "name": a.get("name", a["area_id"]), "floor_id": a.get("floor_id"),
             "icon": a.get("icon"), "aliases": a.get("aliases") or [], "labels": a.get("labels") or []}
            for a in hou.get("areas", [])
        ],
        "device_areas": device_areas,
    }
    unnamed_autos = [{"id": n["id"], "name": n["name"], "kind": n["kind"]} for n in nodes if n.get("source") == "auto" and n["id"] not in aliases]
    out = {"nodes": nodes, "edges": edges, "ha_export": ha_export, "rules": s.schema_rules(), "unnamed_autos": unnamed_autos}
    s.save_json(s.SYNTHESIS_FILE, out)
    return out
