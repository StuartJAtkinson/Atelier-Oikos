"""Deterministic 6-step pipeline engine: Access -> Daemons -> Scans -> Synthesis."""

from __future__ import annotations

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
    for d in acc.get("devices", []):
        ip = d.get("ip", "")
        method = d.get("method", "ping")
        if method == "ssh":
            ok, out = _ssh_run(ip, "hostname; uname -sr")
            d["reachable"] = ok
            d["detail"] = out.splitlines()[0] if ok and out else "SSH unreachable"
        elif method == "http":
            port = int(d.get("port", 80))
            ok = _tcp_open(ip, port)
            d["reachable"] = ok
            d["detail"] = f"TCP :{port} open" if ok else f"TCP :{port} closed"
        else:
            ok = _tcp_open(ip, 80) or _tcp_open(ip, 22)
            d["reachable"] = ok
            d["detail"] = "Router reachable" if ok else "Unreachable"
    s.save_json(s.ACCESS_FILE, acc)
    return acc


def evaluate_daemons() -> dict[str, Any]:
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    items = []
    for d in acc.get("devices", []):
        kind = d.get("kind", "device")
        ip = d.get("ip", "")
        if kind == "proxmox" and d.get("reachable"):
            ok, out = _ssh_run(ip, "pgrep -af 'scanopy-daemon|beszel-agent' || true")
            running = [l for l in out.splitlines() if l.strip()] if ok else []
            items.append({
                "device_id": d["id"],
                "name": d["name"],
                "ip": ip,
                "required_for_shells": "None (SSH + pct exec sufficient)",
                "optional_daemons": "scanopy-daemon, beszel-agent",
                "detected": running,
                "status": "ready",
            })
        elif kind == "home_assistant":
            items.append({
                "device_id": d["id"],
                "name": d["name"],
                "ip": ip,
                "required_for_shells": "Home Assistant REST/WS API",
                "optional_daemons": "None",
                "detected": ["ha-core :8123"] if d.get("reachable") else [],
                "status": "ready" if d.get("reachable") else "offline",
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
    out = {"items": items}
    s.save_json(s.DAEMONS_FILE, out)
    return out


def _probe_ct_runtimes(ip: str, ctid: int, log: list[str]) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    ok, out = _ssh_run(ip, f"pct exec {ctid} -- podman ps --format json 2>/dev/null", timeout=8)
    if ok and out.startswith("["):
        try:
            items = json.loads(out)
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

    ok_d, out_d = _ssh_run(ip, f"pct exec {ctid} -- docker ps --format '{{{{.Names}}}}' 2>/dev/null", timeout=8)
    if ok_d and out_d:
        dnode = {"id": f"{ip}:{ctid}:docker", "name": "Docker", "kind": "docker", "children": []}
        for cname in out_d.splitlines():
            if cname.strip():
                dnode["children"].append({"id": f"{ip}:{ctid}:docker:{cname.strip()}", "name": cname.strip(), "kind": "container", "children": []})
        if dnode["children"]:
            children.append(dnode)
            log.append(f"  [{ip} CT {ctid}] docker -> {len(dnode['children'])}")

    ok_s, out_s = _ssh_run(ip, f"pct exec {ctid} -- ss -tlnp 2>/dev/null | awk 'NR>1 {{print $4\"|\"$6}}'", timeout=8)
    if ok_s and out_s:
        seen = set()
        for line in out_s.splitlines():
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


def _probe_lan_neighbors(nas_ip: str, known_ips: set[str], log: list[str]) -> list[dict[str, Any]]:
    """Discover as-is LAN devices via ARP/neighbor table + lightweight TCP service fingerprint."""
    ok, out = _ssh_run(nas_ip, "ip neigh show dev vmbr0 2>/dev/null", timeout=8)
    if not ok or not out:
        return []
    found: list[dict[str, Any]] = []
    probe_ports = (22, 80, 443, 445, 3389, 8006, 8008, 8080, 8123)
    for line in out.splitlines():
        parts = line.split()
        if not parts or not parts[0].startswith("192.168.88."):
            continue
        ip = parts[0]
        if ip in known_ips or "FAILED" in line:
            continue
        mac = parts[parts.index("lladdr") + 1] if "lladdr" in parts and parts.index("lladdr") + 1 < len(parts) else ""
        open_ports = [p for p in probe_ports if _tcp_open(ip, p, timeout=0.4)]
        kind = "workstation" if (3389 in open_ports or 445 in open_ports) else ("iot" if 8008 in open_ports else "lan_device")
        found.append({
            "id": f"lan:{ip}",
            "name": f"{ip} ({mac})" if mac else ip,
            "ip": ip,
            "mac": mac,
            "kind": kind,
            "open_ports": open_ports,
            "children": [{"id": f"lan:{ip}:p{p}", "name": f"tcp :{p}", "kind": "app", "port": p, "children": []} for p in open_ports],
        })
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
            for line in ct_out.splitlines():
                parts = line.split("|")
                if len(parts) < 3 or not parts[0].isdigit():
                    continue
                ctid, st, name = int(parts[0]), parts[1], parts[2]
                ct_node = {"id": f"{d['id']}:ct:{ctid}", "name": f"CT {ctid} · {name}", "kind": "lxc", "ctid": ctid, "status": st, "children": []}
                if st == "running":
                    ct_node["children"] = _probe_ct_runtimes(ip, ctid, log)
                pve["children"].append(ct_node)
        tree.append({"id": d["id"], "name": d["name"], "ip": ip, "kind": "device", "children": [pve]})

    # Traefik ingress on CT 1207
    ingress: list[dict[str, Any]] = []
    ok_t, out_t = _ssh_run("192.168.88.3", 'pct exec 1207 -- sh -c "head -n 200 /etc/traefik/conf.d/*.y*ml 2>/dev/null"')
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
                ingress.append({"router": rname, "host": host, "authelia": "authelia" in (rcfg.get("middlewares") or []), "target": srvs[0].get("url", "") if srvs else ""})
        log.append(f"[OK] Traefik CT 1207 -> {len(ingress)} ingress routes")

    known_ips = {d.get("ip") for d in acc.get("devices", []) if d.get("ip")}
    lan_devices = _probe_lan_neighbors("192.168.88.3", known_ips, log)
    if lan_devices:
        tree.append({"id": "lan-discovered", "name": "Discovered LAN Devices", "kind": "network", "children": lan_devices})

    res = {"tree": tree, "ingress": sorted(ingress, key=lambda x: x["host"]), "log": log}
    s.save_json(s.SCANS_FILE, res)
    return res


def synthesize() -> dict[str, Any]:
    """Overlay physical house rooms/furniture/devices + scanned shells + ingress into a unified DAG & HA export."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    scn = s.load_json(s.SCANS_FILE, {"tree": [], "ingress": []})
    scanned_by_id = {n["id"]: n for n in scn.get("tree", [])}

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    def walk(node: dict[str, Any], parent_id: str | None) -> None:
        nodes.append({"id": node["id"], "name": node["name"], "kind": node.get("kind", "shell")})
        if parent_id:
            edges.append({"a": parent_id, "b": node["id"], "type": "contains"})
        children = list(node.get("children") or [])
        if node.get("device_ref") and node["device_ref"] in scanned_by_id:
            children.extend(scanned_by_id[node["device_ref"]].get("children") or [])
        for c in children:
            walk(c, node["id"])

    nodes.append({"id": "house-root", "name": hou.get("house_name", "Home"), "kind": "house"})
    for area in hou.get("areas", []):
        aid = f"area:{area['area_id']}"
        nodes.append({"id": aid, "name": area["name"], "kind": "room", "ha_area_id": area["area_id"], "ha_floor_id": area.get("floor_id")})
        edges.append({"a": "house-root", "b": aid, "type": "contains"})
        for sh in area.get("shells", []):
            walk(sh, aid)

    for r in scn.get("ingress", []):
        rid = f"ingress:{r['host']}"
        nodes.append({"id": rid, "name": r["host"], "kind": "ingress"})
        edges.append({"a": "internet", "b": rid, "type": "ingress"})
    if scn.get("ingress"):
        nodes.append({"id": "internet", "name": "Internet", "kind": "internet"})

    ha_export = {
        "floors": hou.get("floors", []),
        "areas": [{"area_id": a["area_id"], "name": a["name"], "floor_id": a.get("floor_id")} for a in hou.get("areas", [])],
    }
    out = {"nodes": nodes, "edges": edges, "ha_export": ha_export}
    s.save_json(s.SYNTHESIS_FILE, out)
    return out
