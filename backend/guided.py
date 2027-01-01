"""Automated guided workflow, observed-vs-documented reconciliation, and living auto-documentation."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import ontology
import prober
import reference_inventory
import store as s


def _ctid_to_ip(ctid: int) -> str:
    if 1000 <= ctid <= 9999:
        xx, yy = ctid // 100, ctid % 100
        if 10 <= xx <= 88 and 1 <= yy <= 253:
            return f"192.168.{xx}.{yy}"
    return ""


def _placed_refs_and_ips(house: dict[str, Any], acc_by_id: dict[str, dict[str, Any]]) -> tuple[set[str], dict[str, str]]:
    """Return placed node/device_ref IDs and IP -> room name map."""
    placed_ids: set[str] = set()
    ip_to_room: dict[str, str] = {}

    def walk(nodes: list[dict[str, Any]], room_name: str) -> None:
        for n in nodes:
            placed_ids.add(n["id"])
            ref = n.get("device_ref")
            if ref:
                placed_ids.add(ref)
                if ref in acc_by_id and acc_by_id[ref].get("ip"):
                    ip_to_room[acc_by_id[ref]["ip"]] = room_name
                if ref.startswith("lan:"):
                    ip_to_room[ref[4:]] = room_name
            if n.get("ip"):
                ip_to_room[str(n["ip"]).split("/")[0]] = room_name
            walk(n.get("children") or [], room_name)

    for area in house.get("areas") or []:
        walk(area.get("shells") or [], area.get("name") or area.get("area_id", ""))
    return placed_ids, ip_to_room


def reconcile(
    house: dict[str, Any] | None = None,
    scans: dict[str, Any] | None = None,
    refs: dict[str, Any] | None = None,
    access: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare observed inventory across scanners against documented NetBox + Oikos room placement."""
    hou = house if house is not None else s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    scn = scans if scans is not None else s.load_json(s.SCANS_FILE, {"tree": [], "egress": []})
    ref_data = refs if refs is not None else reference_inventory.snapshot()
    acc = access if access is not None else s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)

    acc_by_id = {d["id"]: d for d in (acc.get("devices") or []) if d.get("id")}
    placed_ids, ip_to_room = _placed_refs_and_ips(hou, acc_by_id)
    aliases: dict[str, str] = hou.get("aliases") or {}

    sources_by_name = {src.get("name"): (src.get("collections") or {}) for src in (ref_data.get("sources") or [])}

    # Index external scanner names/IPs
    scanopy_names = {
        str(x.get("name", "")).strip().lower()
        for x in ((sources_by_name.get("Scanopy", {}).get("hosts") or {}).get("items") or [])
        if x.get("name")
    }
    stratum_vmids = {
        int(x["proxmox_vmid"])
        for x in ((sources_by_name.get("Stratum", {}).get("guests") or {}).get("items") or [])
        if str(x.get("proxmox_vmid", "")).isdigit()
    }
    stratum_hosts = {
        str(x.get("host", "")).split("/")[0]
        for x in ((sources_by_name.get("Stratum", {}).get("nodes") or {}).get("items") or [])
        if x.get("host")
    }
    homelable_ips: set[str] = set()
    for col in ("canvas nodes", "discovered queue"):
        for x in ((sources_by_name.get("Homelable", {}).get(col) or {}).get("items") or []):
            if x.get("ip"):
                homelable_ips.add(str(x["ip"]).split("/")[0])
    librenms_ips = {
        str(x.get("hostname", "")).split("/")[0]
        for x in ((sources_by_name.get("LibreNMS", {}).get("SNMP devices") or {}).get("items") or [])
        if x.get("hostname")
    }

    netbox_ips = {
        str(x.get("address", "")).split("/")[0]
        for x in ((sources_by_name.get("NetBox", {}).get("IP addresses") or {}).get("items") or [])
        if x.get("address")
    }
    netbox_vm_by_vmid: dict[int, str] = {}
    for x in ((sources_by_name.get("NetBox", {}).get("virtual machines") or {}).get("items") or []):
        nm = str(x.get("name", ""))
        m = re.search(r"\((\d+)\)\s*$", nm)
        if m:
            netbox_vm_by_vmid[int(m.group(1))] = nm

    matched: list[dict[str, Any]] = []
    observed_only: list[dict[str, Any]] = []
    documented_parked: list[dict[str, Any]] = []

    def badges_for(ip: str, name: str, vmid: int | None = None) -> list[str]:
        b = ["Oikos"]
        nl = name.lower()
        if ip in scanopy_names or nl in scanopy_names :
            b.append("Scanopy")
        if ip in netbox_ips or (vmid is not None and vmid in netbox_vm_by_vmid):
            b.append("NetBox")
        if ip in stratum_hosts or (vmid is not None and vmid in stratum_vmids):
            b.append("Stratum")
        if ip in homelable_ips:
            b.append("Homelable")
        if ip in librenms_ips:
            b.append("LibreNMS")
        return b

    # 1. Core access devices
    for d in acc.get("devices") or []:
        ip = str(d.get("ip", "")).split("/")[0]
        did = d.get("id", "")
        b = badges_for(ip, d.get("name", ""))
        room = ip_to_room.get(ip) or ("Placed" if did in placed_ids else "")
        item = {"id": did, "name": d.get("name", did), "ip": ip, "kind": d.get("kind", "device"), "room": room, "sources": b}
        if d.get("reachable") is False:
            documented_parked.append({**item, "reason": "Offline infrastructure target"})
        elif room or "NetBox" in b:
            matched.append(item)
        else:
            observed_only.append({**item, "placeable": False})

    # 2. Proxmox guests & LAN-discovered hosts in Oikos scan tree
    for root in scn.get("tree") or []:
        if root.get("id") == "lan-discovered":
            for lan in root.get("children") or []:
                lid = lan.get("id", "")
                ip = str(lan.get("ip", "")).split("/")[0]
                disp = aliases.get(lid, lan.get("name", ip))
                b = badges_for(ip, disp)
                room = ip_to_room.get(ip, "")
                entry = {
                    "id": lid,
                    "name": disp,
                    "ip": ip,
                    "mac": lan.get("mac", ""),
                    "kind": lan.get("kind", "lan_device"),
                    "open_ports": lan.get("open_ports") or [],
                    "room": room,
                    "sources": b,
                    "placeable": not bool(room),
                }
                if room or ip in netbox_ips:
                    matched.append(entry)
                else:
                    observed_only.append(entry)
        else:
            host_room = ip_to_room.get(str(root.get("ip", "")), "")
            for hv in root.get("children") or []:
                for ct in hv.get("children") or []:
                    ctid = ct.get("ctid")
                    if not isinstance(ctid, int):
                        continue
                    ip = _ctid_to_ip(ctid)
                    short_name = ct.get("name", "").split("·")[-1].strip() or f"CT {ctid}"
                    b = badges_for(ip, short_name, vmid=ctid)
                    st = ct.get("status", "unknown")
                    entry = {
                        "id": ct.get("id", f"ct:{ctid}"),
                        "name": f"CT {ctid} · {short_name}",
                        "ip": ip,
                        "kind": "lxc",
                        "room": host_room,
                        "status": st,
                        "sources": b,
                    }
                    if st == "running":
                        (matched if host_room or "NetBox" in b else observed_only).append(entry)
                    else:
                        documented_parked.append({**entry, "reason": "Parked on-demand guest (stopped)"})

    return {
        "counts": {
            "matched": len(matched),
            "observed_only": len(observed_only),
            "documented_parked": len(documented_parked),
        },
        "matched": matched[:100],
        "observed_only": observed_only[:100],
        "documented_parked": documented_parked[:100],
    }


def _house_gaps(house: dict[str, Any]) -> dict[str, Any]:
    links = house.get("links") or []
    needs_util = {"device", "workstation", "iot", "router", "switch", "ap"}
    missing_constituent_rooms: list[str] = []
    empty_rooms: list[str] = []
    utility_gaps: list[dict[str, str]] = []

    for area in house.get("areas") or []:
        aid = area.get("area_id", "")
        shells = area.get("shells") or []
        floor_slot = s.room_floor_slot(area)
        if not any(sh is not floor_slot for sh in shells):
            empty_rooms.append(aid)
        shell_ids = {sh.get("id", "") for sh in shells}
        expected = {f"{aid}-{c['suffix']}" for c in s.ROOM_CONSTITUENTS}
        if not expected.issubset(shell_ids):
            missing_constituent_rooms.append(aid)

        def walk(nodes: list[dict[str, Any]]) -> None:
            for n in nodes:
                if n.get("kind") in needs_util:
                    has_p = any((l.get("type") in ("power", "P2283")) and (l.get("a") == n["id"] or l.get("b") == n["id"]) for l in links)
                    has_n = any((l.get("type") in ("ethernet", "P2789")) and (l.get("a") == n["id"] or l.get("b") == n["id"]) for l in links)
                    if not has_p:
                        utility_gaps.append({"area_id": aid, "node_id": n["id"], "name": n.get("name", n["id"]), "gap": "power (P2283)"})
                    if not has_n:
                        utility_gaps.append({"area_id": aid, "node_id": n["id"], "name": n.get("name", n["id"]), "gap": "network (P2789)"})
                walk(n.get("children") or [])

        walk(shells)

    return {
        "empty_rooms": empty_rooms,
        "missing_constituent_rooms": missing_constituent_rooms,
        "utility_gaps": utility_gaps,
    }


def evaluate_guide() -> dict[str, Any]:
    """Produce deterministic guided status, human-gate recommendations, and reconciliation per step."""
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    dae = s.load_json(s.DAEMONS_FILE, {"updated_at": None, "items": []})
    scn = s.load_json(s.SCANS_FILE, {"updated_at": None, "tree": [], "egress": []})
    refs = reference_inventory.snapshot()
    syn = s.load_json(s.SYNTHESIS_FILE, {"updated_at": None, "nodes": [], "edges": [], "unnamed_autos": []})
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    docs = s.load_json(s.DOCS_FILE, {"updated_at": None, "items": []})

    rec = reconcile(hou, scn, refs, acc)
    gaps = _house_gaps(hou)
    gaps["map_requirements"] = ontology.map_requirements(hou)

    devs = acc.get("devices") or []
    unreachable = [d["name"] for d in devs if d.get("reachable") is not True]
    dae_offline = [x["name"] for x in (dae.get("items") or []) if x.get("status") != "ready"]
    ref_sources = refs.get("sources") or []
    ref_ok = sum(1 for x in ref_sources if x.get("state") == "read")
    unnamed = syn.get("unnamed_autos") or []
    doc_items = docs.get("items") or []
    placed, required = s.house_plan_progress(hou)

    stage_guides = {
        "access": {
            "status": "complete" if (devs and not unreachable) else "attention",
            "headline": f"All {len(devs)} control-plane endpoints connected." if (devs and not unreachable) else f"Unreachable endpoints: {', '.join(unreachable) or 'none configured'}.",
            "next_action": "Proceed to Prepare to verify host daemons." if not unreachable else "Test connections or wake offline hosts.",
            "next_step": "daemons",
        },
        "daemons": {
            "status": "complete" if (dae.get("items") and not dae_offline) else "attention",
            "headline": f"All {len(dae.get('items') or [])} targets ready with SSH/API & optional daemons detected." if (dae.get("items") and not dae_offline) else "Run Check Prerequisites to verify node daemons.",
            "next_action": "Proceed to Discover to sweep Proxmox runtimes, Traefik egress, and all 5 reference feeds.",
            "next_step": "scans",
        },
        "scans": {
            "status": "complete" if (scn.get("tree") and ref_ok == len(reference_inventory.FEEDS)) else "attention",
            "headline": f"Native scan + {ref_ok}/{len(reference_inventory.FEEDS)} external scanner feeds read · {rec['counts']['matched']} matched, {rec['counts']['observed_only']} observed-only, {rec['counts']['documented_parked']} parked.",
            "next_action": (
                f"Review {rec['counts']['observed_only']} observed-only records, then continue to Map."
                if rec["counts"]["observed_only"]
                else "All discovered devices reconciled. Continue to Map."
            ),
            "next_step": "synthesize",
        },
        "synthesize": {
            "status": "complete" if (syn.get("nodes") and not gaps["map_requirements"]) else "review",
            "headline": f"{len(syn.get('nodes') or [])} ontology nodes & {len(syn.get('edges') or [])} BFO/Wikidata edges mapped.",
            "next_action": (
                f"Review {len(gaps['map_requirements'])} required map fields; do not infer missing physical facts from scans."
                if gaps["map_requirements"]
                else "Required map fields are complete. Continue to Graph."
            ),
            "next_step": "dag",
        },
        "dag": {
            "status": "complete" if not unnamed else "review",
            "headline": f"Interactive DAG ready ({len(unnamed)} unnamed auto-discovered node(s)).",
            "next_action": f"Give human labels to {len(unnamed)} auto-discovered LAN device(s) and link them to physical placements." if unnamed else "Review links between observed devices and their physical placements.",
            "next_step": None,
        },
        "house": {
            "status": "complete" if placed == required else "review",
            "headline": f"{placed}/{required} manual placement requirements saved.",
            "next_action": "Save each storey outline, place its rooms, and mark the front door." if placed != required else "Continue to Connect when ready for device discovery.",
            "next_step": "access",
        },
    }

    recommended_gate = next(
        (k for k in ("house", "access", "daemons", "scans", "synthesize", "dag") if stage_guides[k]["status"] != "complete"),
        "dag",
    )

    return {
        "recommended_step": recommended_gate,
        "stages": stage_guides,
        "reconciliation": rec,
        "gaps": gaps,
        "docs_count": len(doc_items),
    }


def scaffold_structure_and_utilities() -> dict[str, Any]:
    """Idempotently add room slots, boundaries and utilities, then wire unlinked room devices."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    links = hou.setdefault("links", [])
    needs_util = {"device", "workstation", "iot", "router", "switch", "ap"}
    created_nodes: list[str] = []
    created_links = 0

    def add_link(a: str, b: str, etype: str) -> None:
        nonlocal created_links
        if not any(l.get("a") == a and l.get("b") == b and l.get("type") == etype for l in links):
            links.append({"a": a, "b": b, "type": etype})
            created_links += 1

    for area in hou.get("areas") or []:
        aid = area["area_id"]
        floor_id = s.ensure_room_floor_slot(area)
        if floor_id:
            created_nodes.append(floor_id)
        shells = area.setdefault("shells", [])
        existing_ids = {sh.get("id", "") for sh in shells}

        # 1. BFO room boundaries (P527: room has_part boundary)
        for c in s.ROOM_CONSTITUENTS:
            cid = f"{aid}-{c['suffix']}"
            if cid not in existing_ids:
                shells.append({"id": cid, "name": c["name"], "kind": c["kind"], "source": "manual", "children": []})
                existing_ids.add(cid)
                created_nodes.append(cid)
            add_link(f"area:{aid}", cid, "P527")

        # Collect compute devices placed anywhere inside this room
        room_devices: list[dict[str, Any]] = []

        def collect_devs(nodes: list[dict[str, Any]]) -> None:
            for n in nodes:
                if n.get("kind") in needs_util:
                    room_devices.append(n)
                collect_devs(n.get("children") or [])

        collect_devs(shells)
        if not room_devices:
            continue

        # 2. Ensure room has a wall electrical outlet & network drop/switch so devices have valid utility targets
        pwr_id = next((sh["id"] for sh in shells if sh.get("kind") == "electrical"), None)
        if not pwr_id:
            pwr_id = f"{aid}-power-outlet"
            shells.append({"id": pwr_id, "name": f"{area.get('name', aid)} Wall Power Outlet", "kind": "electrical", "source": "manual", "children": []})
            created_nodes.append(pwr_id)
            add_link(f"{aid}-wall-n", pwr_id, "P527")

        net_id = next((sh["id"] for sh in shells if sh.get("kind") in ("network", "router")), None)
        if not net_id:
            # Check nested router (e.g., dev-router on rack-main)
            nested_router = next((d["id"] for d in room_devices if d.get("device_ref") == "router" or "router" in d.get("id", "")), None)
            if nested_router:
                net_id = nested_router
            else:
                net_id = f"{aid}-net-drop"
                shells.append({"id": net_id, "name": f"{area.get('name', aid)} Ethernet Wall Drop", "kind": "network", "source": "manual", "children": []})
                created_nodes.append(net_id)
                add_link(f"{aid}-wall-n", net_id, "P527")

        for dev in room_devices:
            did = dev["id"]
            has_p = any((l.get("type") in ("power", "P2283")) and (l.get("a") == did or l.get("b") == did) for l in links)
            has_n = any((l.get("type") in ("ethernet", "P2789")) and (l.get("a") == did or l.get("b") == did) for l in links)
            if not has_p and did != pwr_id:
                add_link(did, pwr_id, "P2283")
            if not has_n and did != net_id:
                add_link(did, net_id, "P2789")

    s.save_json(s.HOUSE_FILE, hou)
    syn = prober.synthesize()
    docs = generate_docs()
    return {
        "created_nodes": created_nodes,
        "created_links": created_links,
        "house": hou,
        "synthesis": syn,
        "docs": docs,
        "guide": evaluate_guide(),
    }


def generate_docs() -> dict[str, Any]:
    """Synthesize living Markdown dossiers for Overview, Rooms, and Hosts/Workloads; never overwrite user_notes."""
    hou = s.load_json(s.HOUSE_FILE, s.DEFAULT_HOUSE)
    scn = s.load_json(s.SCANS_FILE, {"tree": [], "egress": []})
    acc = s.load_json(s.ACCESS_FILE, s.DEFAULT_ACCESS)
    refs = reference_inventory.snapshot()
    prev_docs = s.load_json(s.DOCS_FILE, {"updated_at": None, "items": []})
    notes_by_id = {d["id"]: d.get("user_notes", "") for d in (prev_docs.get("items") or []) if d.get("id")}

    rec = reconcile(hou, scn, refs, acc)
    gaps = _house_gaps(hou)
    egress = scn.get("egress") or []
    egress_by_ip: dict[str, list[dict[str, Any]]] = {}
    for eg in egress:
        m = re.search(r"(\d+\.\d+\.\d+\.\d+)", eg.get("target", ""))
        if m:
            egress_by_ip.setdefault(m.group(1), []).append(eg)

    now = datetime.now(timezone.utc).isoformat()
    items: list[dict[str, Any]] = []

    # 1. Master Architecture & Reconciliation Overview
    ref_lines = []
    for src in refs.get("sources") or []:
        cols = ", ".join(f"{k}: {v.get('count', 0)}" for k, v in (src.get("collections") or {}).items())
        ref_lines.append(f"- **{src.get('name')}** (`{src.get('state')}`): {cols or src.get('detail', '')}")

    rooms_summary = ", ".join(f"{a['name']} (`{a['area_id']}`)" for a in (hou.get("areas") or []))
    overview_md = "\n".join([
        f"# {hou.get('house_name', 'Home')} — Anatomical & Infrastructure Dossier",
        "",
        "## 1. Site & Physical Topology",
        f"- **Location:** `{(hou.get('location') or {}).get('name', 'Home')}` → **Building:** `{(hou.get('building') or {}).get('name', 'Main House')}`",
        f"- **Floors:** {', '.join(f['name'] for f in (hou.get('floors') or [])) or 'None'}",
        f"- **Rooms (`area_id`):** {rooms_summary}",
        "",
        "## 2. Cross-Scanner Verification & Reconciliation",
        f"- **Matched (Observed & Documented):** `{rec['counts']['matched']}`",
        f"- **Observed Only (Unplaced / Undocumented LAN):** `{rec['counts']['observed_only']}`",
        f"- **Documented / Parked (`on-demand` offline):** `{rec['counts']['documented_parked']}`",
        *(ref_lines or ["- No external reference feeds captured yet."]),
        "",
        "## 3. Published HTTPS Ingress (`CT 1207` Traefik)",
        f"- **Total HTTPS Routes:** `{len(egress)}` (`{sum(1 for e in egress if e.get('authelia'))}` protected by Authelia ForwardAuth)",
    ])
    items.append({
        "id": "doc:overview",
        "category": "overview",
        "title": "Architecture & Reconciliation Overview",
        "sources": ["Oikos", *[src["name"] for src in (refs.get("sources") or []) if src.get("state") == "read"]],
        "facts": {"rooms": len(hou.get("areas") or []), "egress_routes": len(egress), **rec["counts"]},
        "body": overview_md,
        "user_notes": notes_by_id.get("doc:overview", ""),
        "synced_at": now,
    })

    # 2. Room Dossiers
    links = hou.get("links") or []
    for area in hou.get("areas") or []:
        aid = area["area_id"]
        shells = area.get("shells") or []
        shell_lines: list[str] = []

        def fmt_shells(nodes: list[dict[str, Any]], depth: int = 0) -> None:
            for n in nodes:
                indent = "  " * depth
                ref_tag = f" → `{n['device_ref']}`" if n.get("device_ref") else ""
                shell_lines.append(f"{indent}- **{n.get('name', n['id'])}** (`{n.get('kind', 'shell')}`, `{n['id']}`){ref_tag}")
                fmt_shells(n.get("children") or [], depth + 1)

        fmt_shells(shells)
        room_gaps = [f"{g['name']} missing {g['gap']}" for g in gaps["utility_gaps"] if g["area_id"] == aid]
        room_links = [f"`{l['a']}` ─[`{l['type']}`]→ `{l['b']}`" for l in links if aid in l.get("a", "") or aid in l.get("b", "")]
        room_md = "\n".join([
            f"# Room Dossier: {area.get('name', aid)} (`{aid}`)",
            "",
            f"- **Home Assistant Floor:** `{area.get('floor_id', 'unset')}`",
            f"- **BFO Constituents & Occupants:** `{len(shells)}` top-level shell(s)",
            "",
            "## Physical Containment & Boundaries",
            *(shell_lines or ["- *(Empty room — place furniture, boundaries, or devices)*"]),
            "",
            "## Semantic & Utility Wiring",
            *([f"- {rl}" for rl in room_links[:25]] or ["- *(No semantic/utility links recorded yet)*"]),
            "",
            "## Inferred Gaps",
            *([f"- ⚠️ {rg}" for rg in room_gaps] or ["- ✓ No missing power or network links detected."]),
        ])
        doc_id = f"doc:room:{aid}"
        items.append({
            "id": doc_id,
            "category": "room",
            "title": f"Room · {area.get('name', aid)}",
            "sources": ["Oikos", "Home Assistant"],
            "facts": {"area_id": aid, "floor_id": area.get("floor_id"), "shells": len(shells), "gaps": len(room_gaps)},
            "body": room_md,
            "user_notes": notes_by_id.get(doc_id, ""),
            "synced_at": now,
        })

    # 3. Host & Proxmox Node Dossiers (including nested LXCs, Podman/Docker, listening ports & Traefik URLs)
    matched_by_id = {m["id"]: m for m in rec["matched"] + rec["observed_only"] + rec["documented_parked"]}
    for root in scn.get("tree") or []:
        if root.get("id") == "lan-discovered":
            for lan in root.get("children") or []:
                lid = lan["id"]
                ip = lan.get("ip", "")
                m_info = matched_by_id.get(lid, {})
                disp = m_info.get("name") or lan.get("name", ip)
                ports = ", ".join(f":{p}" for p in (lan.get("open_ports") or [])) or "none"
                lan_md = "\n".join([
                    f"# LAN Host: {disp}",
                    "",
                    f"- **IP Address:** `{ip}`",
                    f"- **MAC Address:** `{lan.get('mac') or 'L3-routed / unknown'}`",
                    f"- **Classification:** `{lan.get('kind', 'lan_device')}`",
                    f"- **Room Placement:** `{m_info.get('room') or 'Unplaced (Observed Only)'}`",
                    f"- **Open TCP Ports:** `{ports}`",
                    f"- **Verified By:** {', '.join(m_info.get('sources') or ['Oikos'])}",
                ])
                doc_id = f"doc:{lid}"
                items.append({
                    "id": doc_id,
                    "category": "host",
                    "title": f"LAN · {disp}",
                    "sources": m_info.get("sources") or ["Oikos"],
                    "facts": {"ip": ip, "mac": lan.get("mac", ""), "ports": lan.get("open_ports") or [], "room": m_info.get("room") or ""},
                    "body": lan_md,
                    "user_notes": notes_by_id.get(doc_id, ""),
                    "synced_at": now,
                })
        else:
            hid = root["id"]
            hip = root.get("ip", "")
            m_info = matched_by_id.get(hid, {})
            hv = (root.get("children") or [{}])[0]
            cts = hv.get("children") or []
            running_cts = [c for c in cts if c.get("status") == "running"]
            parked_cts = [c for c in cts if c.get("status") != "running"]

            ct_lines: list[str] = []
            for c in cts:
                ctid = c.get("ctid")
                cip = _ctid_to_ip(ctid) if isinstance(ctid, int) else ""
                routes = [f"https://{e['host']}" for e in egress_by_ip.get(cip, [])]
                runtimes = [k["name"] + f" ({len(k.get('children') or [])})" for k in (c.get("children") or []) if k.get("kind") in ("podman", "docker")]
                apps = [k["name"] for k in (c.get("children") or []) if k.get("kind") == "app"]
                extras = " · ".join(filter(None, [
                    cip,
                    f"runtimes: {', '.join(runtimes)}" if runtimes else "",
                    f"ports: {', '.join(apps[:5])}" if apps else "",
                    f"ingress: {', '.join(routes)}" if routes else "",
                ]))
                ct_lines.append(f"- **{c.get('name')}** [`{c.get('status')}`]{' — ' + extras if extras else ''}")

            host_md = "\n".join([
                f"# Hypervisor Node: {root.get('name', hid)} (`{hip}`)",
                "",
                f"- **Hypervisor:** `{hv.get('name', 'Proxmox VE')}`",
                f"- **Physical Placement:** `{m_info.get('room') or 'Placed in House'}`",
                f"- **Workloads:** `{len(running_cts)}` running · `{len(parked_cts)}` parked (`on-demand`)",
                f"- **Verified By:** {', '.join(m_info.get('sources') or ['Oikos'])}",
                "",
                "## Hosted LXCs, Nested Runtimes & Ingress",
                *(ct_lines or ["- *(No guests discovered)*"]),
            ])
            doc_id = f"doc:node:{hid}"
            items.append({
                "id": doc_id,
                "category": "host",
                "title": f"Node · {root.get('name', hid)}",
                "sources": m_info.get("sources") or ["Oikos"],
                "facts": {"ip": hip, "running_guests": len(running_cts), "parked_guests": len(parked_cts)},
                "body": host_md,
                "user_notes": notes_by_id.get(doc_id, ""),
                "synced_at": now,
            })

    out = {"items": items, "summary": {"total": len(items), "with_notes": sum(1 for x in items if x.get("user_notes"))}}
    s.save_json(s.DOCS_FILE, out)
    return out


def update_doc_notes(doc_id: str, notes: str) -> dict[str, Any]:
    docs = s.load_json(s.DOCS_FILE, {"updated_at": None, "items": []})
    target = next((d for d in (docs.get("items") or []) if d.get("id") == doc_id), None)
    if target is None:
        docs = generate_docs()
        target = next((d for d in (docs.get("items") or []) if d.get("id") == doc_id), None)
    if target is None:
        raise KeyError(doc_id)
    target["user_notes"] = notes
    docs["summary"] = {"total": len(docs["items"]), "with_notes": sum(1 for x in docs["items"] if x.get("user_notes"))}
    s.save_json(s.DOCS_FILE, docs)
    return target


def export_markdown_bundle() -> str:
    docs = s.load_json(s.DOCS_FILE, {"updated_at": None, "items": []})
    if not docs.get("items"):
        docs = generate_docs()
    chunks: list[str] = []
    for item in docs.get("items") or []:
        block = item.get("body", "").rstrip()
        if (item.get("user_notes") or "").strip():
            block += "\n\n## Operator Notes\n\n" + item["user_notes"].strip()
        chunks.append(block)
    return "\n\n---\n\n".join(chunks) + "\n"


def auto_advance(include_references: bool = True) -> dict[str, Any]:
    """Run all automated probe/reference/synthesis/doc stages in deterministic waterfall order."""
    trace: list[dict[str, str]] = []

    acc = prober.check_access()
    ok_acc = sum(1 for d in (acc.get("devices") or []) if d.get("reachable") is True)
    trace.append({"step": "access", "status": "ok", "summary": f"Tested {len(acc.get('devices') or [])} endpoints ({ok_acc} reachable)."})

    dae = prober.evaluate_daemons()
    ok_dae = sum(1 for x in (dae.get("items") or []) if x.get("status") == "ready")
    trace.append({"step": "daemons", "status": "ok", "summary": f"Verified daemons across {ok_dae}/{len(dae.get('items') or [])} devices."})

    scn = prober.run_scans()
    trace.append({"step": "scans", "status": "ok", "summary": f"Probed {len(scn.get('tree') or [])} roots & {len(scn.get('egress') or [])} Traefik routes."})

    if include_references:
        refs = reference_inventory.refresh()
        ok_ref = sum(1 for x in (refs.get("sources") or []) if x.get("state") == "read")
        trace.append({"step": "references", "status": "ok" if ok_ref == len(reference_inventory.FEEDS) else "attention", "summary": f"Read {ok_ref}/{len(refs.get('sources') or [])} external scanner feeds."})

    else:
        trace.append({"step": "references", "status": "cached", "summary": "Used saved reference inventories; external APIs were not contacted."})

    syn = prober.synthesize()
    trace.append({"step": "synthesize", "status": "ok", "summary": f"Built DAG ({len(syn.get('nodes') or [])} nodes, {len(syn.get('edges') or [])} edges)."})

    docs = generate_docs()
    trace.append({"step": "docs", "status": "ok", "summary": f"Synchronized {len(docs.get('items') or [])} living Markdown dossiers (operator notes preserved)."})

    guide = evaluate_guide()
    return {"trace": trace, "guide": guide, "docs": docs}
