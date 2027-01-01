"""Unit tests for Atelier-Oikos backend parsers, synthesis, and storage."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import ha_sync  # noqa: E402
import ontology  # noqa: E402
import prober  # noqa: E402
import reference_inventory as refs  # noqa: E402
import store  # noqa: E402


class OntologyTests(unittest.TestCase):
    def test_first_equal_sharpest_drop_and_family_representative(self):
        data = ontology.histogram([
            {"id": "P4", "label": "sitting on", "count": 1},
            {"id": "P1", "label": "above", "count": 11},
            {"id": "P2", "label": "supported by", "count": 6},
        ])
        self.assertEqual(data["cut"], 1)
        self.assertEqual(data["groups"][1]["representative"]["id"], "P2")
        self.assertIsNone(ontology.histogram([])["cut"])

    def test_assigned_terms_promote_the_highest_count_without_mutating_ids(self):
        data = {"rows": [{"id": "P1", "label": "above", "count": 9},
                         {"id": "P2", "label": "sitting on", "count": 3}]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(ontology, "CACHE", Path(tmp) / "evidence.json"):
            store.save_json(ontology.CACHE, {"Q1:properties": data})
            ontology.assign_group("Q1", "properties", "P1", "Vertical placement")
            result = ontology.assign_group("Q1", "properties", "P2", "Vertical placement")
            self.assertEqual(result["groups"][0]["representative"]["id"], "P1")
            self.assertEqual([r["id"] for r in result["groups"][0]["members"]], ["P1", "P2"])
            result = ontology.assign_group("Q1", "properties", "P1", "")
            self.assertEqual(result["groups"][0]["representative"]["id"], "P2")

    def test_map_requirements_distinguish_storey_floor_surface_and_bearing(self):
        house = {"building": {"latitude": 0, "longitude": 0, "shape": "spherical"},
                 "floors": [{"floor_id": "ground"}],
                 "areas": [{"name": "Office", "area_id": "office", "floor_id": "ground"}]}
        self.assertEqual([gap["field"] for gap in ontology.map_requirements(house)], ["floor_surface"])
        house["areas"][0]["shells"] = [{"id": "office-floor-sfc"}]
        self.assertFalse(ontology.map_requirements(house))
        house["building"].update(shape="oriented", latitude=91)
        self.assertEqual([gap["field"] for gap in ontology.map_requirements(house)], ["coordinate", "bearing"])

    def test_query_uses_valid_seed_and_bounded_coverage(self):
        with self.assertRaises(ValueError):
            ontology.sparql('Q1 }', 'neighbors')
        query = ontology.sparql('Q1', 'properties', ['Q2', 'bad'])
        self.assertIn('VALUES ?subject { wd:Q1 wd:Q2 }', query)
        self.assertIn('LIMIT 100', query)


class StoreTests(unittest.TestCase):
    def test_house_progress_counts_saved_geometry_and_required_room_slot(self):
        floor = {"floor_id": "ground", "plan": {"outline": [1], "shapes": {"area:entry": [1]}, "entrance": {"edge": 0, "offset": 0}}}
        area = {"area_id": "entry", "floor_id": "ground", "shells": [{"id": "desk"}]}
        house = {"floors": [floor], "areas": [area], "building": {"main_entrance": {"area_id": "entry"}}}
        self.assertEqual(store.house_plan_progress(house), (2, 3))
        store.ensure_room_floor_slot(area)
        self.assertEqual(store.house_plan_progress(house), (3, 3))

    def test_failed_atomic_replace_preserves_existing_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "scans.json"
            store.save_json(path, {"tree": [{"id": "previous"}]})
            before = path.read_bytes()
            with patch.object(store.os, "replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    store.save_json(path, {"tree": []})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_schema_replaces_stale_builtin_seeds_without_overwriting_custom_qids(self) -> None:
        saved = {"types": {"wall": {"qid": "Q35702", "label": "My walls"},
                           "lxc": {"qid": "Q17008074"}, "electrical": {"qid": "Q5357754"}}}
        with patch.object(store, "load_json", return_value=saved):
            types = store.schema_rules()["types"]
        self.assertEqual(types["wall"]["qid"], "Q42948")
        self.assertEqual(types["wall"]["label"], "My walls")
        self.assertEqual(types["lxc"]["qid"], "")
        self.assertEqual(types["electrical"]["qid"], "Q5357754")

    def test_load_json_does_not_mutate_default_and_leaves_no_tmp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "access.json"
            default = {"updated_at": None, "devices": [{"id": "a"}]}
            loaded = store.load_json(path, default)
            self.assertIsNone(default["updated_at"])
            self.assertIsNotNone(loaded["updated_at"])
            self.assertEqual([p.name for p in Path(tmpdir).iterdir()], ["access.json"])

    def test_progress_reflects_each_step_goal(self) -> None:
        acc = {
            "updated_at": "t1",
            "devices": [
                {"id": "pve-1", "kind": "proxmox", "reachable": True},
                {"id": "pve-2", "kind": "proxmox", "reachable": True},
                {"id": "router", "kind": "router", "reachable": True},
                {"id": "ha", "kind": "home_assistant", "reachable": True},
            ],
        }
        dae = {"updated_at": "t2", "items": [{"status": "ready"}, {"status": "offline"}]}
        scn = {"updated_at": "t3", "tree": [{"id": "pve-1"}], "ingress": [{"host": "a.example"}]}
        syn = {"updated_at": "t4", "nodes": [{"id": "house-root"}], "edges": [{"type": "contains"}], "ha_export": {"areas": []}}
        hou = {"updated_at": "t5", "areas": [{"area_id": "a1", "shells": [{"id": "s1"}]}, {"area_id": "a2", "shells": []}]}
        with patch.object(store, "load_json", side_effect=[acc, dae, scn, syn, hou]):
            result = store.progress()["steps"]
        self.assertEqual([step["key"] for step in result], ["house", "access", "daemons", "scans", "synthesize", "dag"])
        steps = {s["key"]: s["pct"] for s in result}
        self.assertEqual(steps, {"access": 100, "daemons": 25, "scans": 50, "synthesize": 100, "dag": 50, "house": 0})


class ReferenceTests(unittest.TestCase):
    def test_scanopy_paginates_and_only_keeps_explicit_fields(self) -> None:
        pages = [
            {"success": True, "data": [{"id": "1", "name": "one", "private_field": "drop"}],
             "meta": {"pagination": {"has_more": True}}},
            {"success": True, "data": [{"id": "2", "name": "two"}],
             "meta": {"pagination": {"has_more": False}}},
        ]
        with patch.object(refs, "_fetch", side_effect=pages) as fetch:
            result = refs._collection("https://example.test", "/api/v1/hosts", ("id", "name"), "Bearer example", True)
        self.assertEqual(result, {"count": 2, "items": [{"id": "1", "name": "one"}, {"id": "2", "name": "two"}], "truncated": False})
        self.assertTrue(fetch.call_args.args[0].endswith("offset=1"))

    def test_netbox_uses_fixed_origin_and_preserves_snapshot_on_failure(self) -> None:
        previous = {"collections": {"devices": {"count": 1}}, "captured_at": "earlier"}
        with patch.dict(refs.os.environ, {"OIKOS_NETBOX_TOKEN": "example"}):
            with patch.object(refs, "_fetch", side_effect=[
                {"results": [{"id": 1}], "next": "https://untrusted.test"}, TimeoutError(),
            ]) as fetch:
                result = refs._read_feed(refs.FEEDS[1], previous)
            self.assertEqual(result["state"], "unavailable")
            self.assertTrue(result["stale"])
            self.assertEqual(result["collections"], previous["collections"])
            self.assertEqual(result["captured_at"], "earlier")
            self.assertEqual(fetch.call_args.args, ("https://netbox.stuartjatkinson.co.uk/api/dcim/devices/?limit=100&offset=1", "Token example"))

    def test_reference_transport_outage_keeps_both_saved_feeds_and_timestamp(self) -> None:
        prior = [
            {"name": name, "state": "read", "captured_at": "2026-01-01T00:00:00Z", "collections": {"sample": {"count": 2}}}
            for name in ("Scanopy", "NetBox")
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "scan_references.json"
            saved = {"sources": prior}
            store.save_json(path, saved)
            with patch.object(store, "REFERENCES_FILE", path), patch.object(refs, "FEEDS", refs.FEEDS[:2]), \
                 patch.dict(refs.os.environ, {"OIKOS_SCANOPY_TOKEN": "example", "OIKOS_NETBOX_TOKEN": "example"}), \
                 patch.object(refs, "_fetch", side_effect=ConnectionResetError()), \
                 patch.object(refs, "build_schema_overlay", return_value=[]):
                refs.refresh()
                snapshot = refs.snapshot()
        self.assertEqual(snapshot["updated_at"], saved["updated_at"])
        for source, old in zip(snapshot["sources"], prior, strict=True):
            self.assertEqual(source["state"], "unavailable")
            self.assertTrue(source["stale"])
            self.assertEqual(source["captured_at"], old["captured_at"])
            self.assertEqual(source["collections"], old["collections"])

    def test_netbox_keeps_typed_ip_assignments_and_only_interface_owner_ids(self) -> None:
        pages = {
            "/api/dcim/interfaces/": [{"id": 7, "name": "eth0", "device": {"id": 11, "private": "drop"}}],
            "/api/virtualization/interfaces/": [{"id": 7, "name": "eth0", "virtual_machine": {"id": 12, "private": "drop"}}],
            "/api/ipam/ip-addresses/": [
                {"id": 1, "address": "192.0.2.1/24", "assigned_object_type": "dcim.interface", "assigned_object_id": 7, "assigned_object": {"private": "drop"}},
                {"id": 2, "address": "192.0.2.2/24", "assigned_object_type": "virtualization.vminterface", "assigned_object_id": 7},
                {"id": 3, "address": "192.0.2.3/24", "assigned_object_type": None, "assigned_object_id": None},
            ],
        }

        def fetch(url, auth):
            path = url.removeprefix(refs.FEEDS[1][1]).split("?", 1)[0]
            return {"results": pages.get(path, []), "next": None}

        with patch.dict(refs.os.environ, {"OIKOS_NETBOX_TOKEN": "example"}), patch.object(refs, "_fetch", side_effect=fetch):
            source = refs._read_feed(refs.FEEDS[1], {})
        self.assertEqual(source["state"], "read")
        cols = source["collections"]
        self.assertEqual(cols["device interfaces"]["items"], [{"id": 7, "name": "eth0", "device_id": 11}])
        self.assertEqual(cols["VM interfaces"]["items"], [{"id": 7, "name": "eth0", "virtual_machine_id": 12}])
        ips = cols["IP addresses"]["items"]
        self.assertEqual([(ip["assigned_object_type"], ip["assigned_object_id"]) for ip in ips], [
            ("dcim.interface", 7), ("virtualization.vminterface", 7), (None, None),
        ])
        self.assertNotIn("assigned_object", ips[0])
        with patch.object(refs, "_count_oikos_layers", return_value=dict.fromkeys(("physical", "network", "hosts", "runtimes", "guests", "apps"), 0)):
            self.assertEqual(refs.build_schema_overlay([source])[1]["NetBox"]["count"], 5)

    def test_missing_token_does_not_call_api(self) -> None:
        with patch.dict(refs.os.environ, {}, clear=True), patch.object(refs, "_fetch") as fetch:
            result = refs._read_feed(refs.FEEDS[0], {})
        self.assertEqual(result["state"], "not configured")
        fetch.assert_not_called()

    def test_stratum_homelable_librenms_project_safe_fields_and_overlay_schema(self) -> None:
        stratum_tree = {"nodes": [{"name": "pve-1", "vms": [{"id": "v1", "name": "netbox", "kind": "lxc", "proxmox_vmid": 1201, "secret": "drop"}]}]}
        lnms_devs = {"status": "ok", "devices": [{"device_id": 1, "hostname": "192.168.88.3", "sysName": "pve-sja-nas", "os": "proxmox", "community": "drop-secret", "authpass": "drop"}]}
        hl_nodes = [{"id": "n1", "label": "Router", "ip": "192.168.88.1", "type": "router", "notes": "drop"}]

        with patch.object(refs, "_fetch", return_value=stratum_tree):
            st = refs._collection("https://stratum.test", "/api/tree", ("id", "name", "kind", "proxmox_vmid"), "Bearer tok", "Stratum")
        self.assertEqual(st["count"], 1)
        self.assertNotIn("secret", st["items"][0])

        with patch.object(refs, "_fetch", return_value=lnms_devs):
            ln = refs._collection("https://lnms.test", "/api/v0/devices", ("device_id", "hostname", "sysName", "os"), "tok", "LibreNMS")
        self.assertEqual(ln["items"][0]["name"], "pve-sja-nas")
        self.assertNotIn("community", ln["items"][0])
        self.assertNotIn("authpass", ln["items"][0])

        with patch.object(refs, "_fetch", return_value=hl_nodes):
            hl = refs._collection("https://hl.test", "/api/v1/nodes", ("id", "label", "ip", "type"), "svc", "Homelable")
        self.assertEqual(hl["items"][0]["name"], "Router")
        self.assertNotIn("notes", hl["items"][0])

        house = {"floors": [{"floor_id": "g"}], "areas": [{"area_id": "office", "shells": [{"id": "d1", "kind": "furniture", "children": []}]}]}
        scans = {"tree": [{"id": "pve-1", "kind": "device", "children": [{"id": "hv", "kind": "hypervisor", "children": [{"id": "ct1", "kind": "lxc", "children": [{"id": "a1", "kind": "app", "children": []}]}]}]}], "egress": [{"host": "x.test"}]}
        acc = {"devices": [{"id": "pve-1"}]}
        sources = [
            {"name": "Scanopy", "collections": {"hosts": {"count": 81}, "services": {"count": 116}}},
            {"name": "Stratum", "collections": {"nodes": {"count": 2}, "guests": {"count": 66}}},
            {"name": "LibreNMS", "collections": {"SNMP devices": {"count": 3}, "interfaces & bridges": {"count": 134}}},
        ]
        with patch.object(refs.store, "load_json", side_effect=[house, scans, acc]):
            overlay = refs.build_schema_overlay(sources)
        self.assertEqual(len(overlay), 6)
        by_layer = {r["layer"]: r for r in overlay}
        self.assertEqual(by_layer["L8–L9 · Bare-Metal Hosts, Routers & LAN"]["Scanopy"]["count"], 81)
        self.assertEqual(by_layer["L11 · Guests (VMs, LXCs & OCI Containers)"]["Stratum"]["count"], 66)
        self.assertEqual(by_layer["L7 · Network, Subnets, Ports & Egress"]["LibreNMS"]["count"], 134)


class ProberTests(unittest.TestCase):
    def test_home_assistant_outage_keeps_last_good_access_and_daemon_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            access = Path(tmpdir) / "access.json"
            daemons = Path(tmpdir) / "daemons.json"
            store.save_json(access, {"devices": [{"id": "ha", "name": "Home Assistant", "kind": "home_assistant",
                                                 "ip": "192.0.2.10", "port": 8123, "method": "http"}]})
            with patch.multiple(store, ACCESS_FILE=access, DAEMONS_FILE=daemons), \
                 patch.object(prober, "_tcp_open", side_effect=[True, True, False, False, True, True]):
                good_access = prober.check_access()
                good_daemons = prober.evaluate_daemons()
                # Prepare checks Home Assistant independently of cached Connect reachability.
                stale_daemons = prober.evaluate_daemons()
                stale_access = prober.check_access()
                fresh_access = prober.check_access()
                fresh_daemons = prober.evaluate_daemons()
        good, stale = good_access["devices"][0], stale_access["devices"][0]
        self.assertFalse(stale["reachable"])
        self.assertTrue(stale["stale"])
        self.assertEqual((stale["detail"], stale["captured_at"]), (good["detail"], good["captured_at"]))
        self.assertEqual(stale_access["updated_at"], good_access["updated_at"])
        good, stale = good_daemons["items"][0], stale_daemons["items"][0]
        self.assertEqual(stale["status"], "offline")
        self.assertTrue(stale["stale"])
        self.assertEqual((stale["detected"], stale["captured_at"]), (good["detected"], good["captured_at"]))
        self.assertEqual(stale_daemons["updated_at"], good_daemons["updated_at"])
        self.assertFalse(fresh_access["devices"][0]["stale"])
        self.assertFalse(fresh_daemons["items"][0]["stale"])

    def test_parse_ct_runtimes_combined_sections(self) -> None:
        raw = "\n".join([
            "__PODMAN__",
            '[{"Names": ["caddy"]}]',
            "__DOCKER__",
            "portainer",
            "__SS__",
            '0.0.0.0:22|users:(("sshd",pid=1,fd=3))',
            '0.0.0.0:8080|users:(("uvicorn",pid=2,fd=4))',
        ])
        log: list[str] = []
        nodes = prober._parse_ct_runtimes("192.168.88.3", 1201, raw, log)
        kinds = {n["kind"] for n in nodes}
        self.assertEqual(kinds, {"podman", "docker", "app"})
        ports = [n["port"] for n in nodes if n["kind"] == "app"]
        self.assertEqual(ports, [8080])

    def test_evaluate_daemons_offline_proxmox_stays_proxmox(self) -> None:
        acc = {"devices": [{"id": "pve-2", "name": "pve-desktop-lab", "ip": "192.168.88.4", "kind": "proxmox", "reachable": False}]}
        with patch.object(prober.s, "load_json", return_value=acc), patch.object(prober.s, "save_json"):
            res = prober.evaluate_daemons()
        item = res["items"][0]
        self.assertEqual(item["status"], "offline")
        self.assertIn("SSH", item["required_for_shells"])

    def test_run_scans_reads_traefik_past_200_lines_and_uses_access_ip(self) -> None:
        acc = {"devices": [{"id": "pve-sja-nas", "name": "pve-sja-nas", "ip": "10.0.0.3", "kind": "proxmox"}]}
        long_yaml = "http:\n  routers:\n" + ("    # pad\n" * 205) + "    late-app:\n      rule: Host(`late.example.com`)\n"

        def fake_ssh(host: str, cmd: str, timeout: int = 10) -> tuple[bool, str]:
            if host != "10.0.0.3":
                return False, ""
            if "pveversion" in cmd:
                return True, "pve-manager/9.1.9"
            if "pct list" in cmd:
                return True, ""
            if "traefik" in cmd:
                return True, f"==> /etc/traefik/conf.d/app.yaml <==\n{long_yaml}"
            return False, ""

        with patch.object(prober.s, "load_json", return_value=acc), \
             patch.object(prober.s, "save_json"), \
             patch.object(prober, "_ssh_run", side_effect=fake_ssh):
            res = prober.run_scans()

        self.assertEqual([r["host"] for r in res["egress"]], ["late.example.com"])

    def test_synthesize_includes_lan_discovered_and_device_ref(self) -> None:
        house = {
            "house_name": "Home",
            "floors": [],
            "areas": [{"area_id": "office", "floor_id": "first", "name": "Office", "shells": [
                {"id": "dev-1", "name": "NAS", "kind": "device", "device_ref": "pve-sja-nas", "children": []},
            ]}],
        }
        scans = {
            "tree": [
                {"id": "pve-sja-nas", "name": "NAS", "kind": "device", "children": [{"id": "ct-1", "name": "CT 1", "kind": "lxc", "children": []}]},
                {"id": "lan-discovered", "name": "Discovered LAN Devices", "kind": "network", "children": [{"id": "lan:192.168.88.50", "name": "192.168.88.50", "kind": "lan_device", "children": []}]},
            ],
            "ingress": [],
        }
        with patch.object(prober.s, "load_json", side_effect=[house, scans]), \
             patch.object(prober.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(prober.s, "save_json"):
            res = prober.synthesize()

        node_ids = [n["id"] for n in res["nodes"]]
        self.assertIn("loc-home", node_ids)
        self.assertIn("bldg-main", node_ids)
        self.assertIn("ct-1", node_ids)
        self.assertIn("lan:192.168.88.50", node_ids)
        self.assertEqual(len(node_ids), len(set(node_ids)))


class MainMoveTests(unittest.TestCase):
    def test_delete_room_clears_its_plan_and_releases_dependent_rooms(self) -> None:
        import main

        plan = {"shapes": {"chair": [1], "side-table": [2]}, "free_corners": {"chair": [0]},
                "entrance": {"edge": 0, "offset": .5}, "remainder_room": "area:hall",
                "partitions": [{"room_id": "area:entry", "host": "outline"},
                               {"room_id": "area:annex", "host": "area:entry"}]}
        house = {"building": {"main_entrance": {"area_id": "entry"}},
                 "floors": [{"floor_id": "ground", "plan": plan}],
                 "areas": [{"area_id": "entry", "shells": [{"id": "chair"}]},
                           {"area_id": "annex", "shells": [{"id": "side-table"}]}, {"area_id": "hall"}]}
        with patch.object(store, "load_json", return_value=house), patch.object(store, "save_json") as save, \
             patch.object(main.prober, "synthesize", return_value={"nodes": []}):
            main.delete_house_node("area:entry")
        save.assert_called_once_with(store.HOUSE_FILE, house)
        self.assertEqual([area["area_id"] for area in house["areas"]], ["annex", "hall"])
        self.assertEqual(plan["shapes"], {"side-table": [2]})
        self.assertEqual(plan["free_corners"], {})
        self.assertEqual(plan["partitions"], [])
        self.assertIsNone(plan["remainder_room"])
        self.assertNotIn("entrance", plan)
        self.assertNotIn("main_entrance", house["building"])

    def test_floor_plan_persists_one_chord_for_both_rooms(self) -> None:
        import main

        house = {"floors": [{"floor_id": "ground"}], "areas": [
            {"area_id": name, "floor_id": "ground"} for name in ("right", "left")
        ]}
        rect = [{"x": x, "y": y} for x, y in ((0, 0), (200, 0), (200, 150), (0, 150))]
        wall = {"room_id": "area:right", "host": "outline", "axis": "x", "at": 120, "side": "high"}
        with patch.object(store, "load_json", return_value=house), patch.object(store, "save_json") as save:
            bad = main.FloorPlanUpdate(outline=rect, partitions=[{**wall, "at": 250}], remainder_room="area:left")
            with self.assertRaises(main.HTTPException):
                main.save_floor_plan("ground", bad)
            save.assert_not_called()
            plan = main.FloorPlanUpdate(outline=rect, partitions=[wall], remainder_room="area:left")
            main.save_floor_plan("ground", plan)
            save.assert_called_once_with(store.HOUSE_FILE, house)
        right, left = main._split_plan_region([(p.x, p.y) for p in plan.outline], plan.partitions[0])
        self.assertEqual(set(right) & set(left), {(120, 0), (120, 150)})
        self.assertEqual(house["floors"][0]["plan"]["shapes"], {})
        self.assertEqual(len(house["floors"][0]["plan"]["partitions"]), 1)

    def test_floor_plan_keeps_geometry_on_its_storey_and_door_on_entrance_storey(self) -> None:
        import main

        house = {"building": {"main_entrance": {"area_id": "front"}},
                 "floors": [{"floor_id": "lower"}, {"floor_id": "entry"}],
                 "areas": [{"area_id": "front", "floor_id": "entry", "shells": [{"id": "desk"}]}]}
        rect = [{"x": 0, "y": 0}, {"x": 200, "y": 0}, {"x": 200, "y": 150}, {"x": 0, "y": 150}]
        plan = main.FloorPlanUpdate(outline=rect, shapes={"area:front": rect, "desk": rect}, entrance={"edge": 2, "offset": .25}, free_corners={"outline": [1], "desk": [2]})
        with patch.object(store, "load_json", return_value=house), patch.object(store, "save_json") as save:
            for rejected in (plan, main.FloorPlanUpdate(outline=rect, entrance={"edge": 0, "offset": .5})):
                with self.assertRaises(main.HTTPException):
                    main.save_floor_plan("lower", rejected)
            with self.assertRaises(main.HTTPException):
                main.save_floor_plan("entry", main.FloorPlanUpdate(outline=rect, free_corners={"outline": [4]}))
            save.assert_not_called()
            main.save_floor_plan("entry", plan)
            save.assert_called_once_with(store.HOUSE_FILE, house)
        self.assertNotIn("plan", house["floors"][0])
        self.assertEqual(house["floors"][1]["plan"], plan.model_dump())

    def test_main_entrance_requires_an_existing_room_and_does_not_infer_geometry(self) -> None:
        import main

        house = {"building": {"id": "home"}, "areas": [{"area_id": "living_room"}]}
        with patch.object(store, "load_json", return_value=house), patch.object(store, "save_json") as save:
            with self.assertRaises(main.HTTPException):
                main.set_main_entrance(main.MainEntrance(area_id="missing", label="Front door"))
            save.assert_not_called()
            main.set_main_entrance(main.MainEntrance(area_id="living_room", label=" Front door "))
            save.assert_called_once_with(store.HOUSE_FILE, house)
        self.assertEqual(house["building"], {"id": "home", "main_entrance": {"area_id": "living_room", "label": "Front door"}})

    def test_move_house_shell_moves_device_to_room_slot(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [
                {"area_id": "hallway", "name": "Hallway", "shells": [{"id": "dev-nas", "name": "NAS", "kind": "device", "children": []}]},
                {"area_id": "office", "name": "Office", "shells": []},
            ],
        }
        scans = {"tree": [], "ingress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {"device": ["room"]}, "utility_edges": []}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res = main.move_house_shell(main.ShellMove(node_id="dev-nas", target_parent_id="area:office"))

        self.assertEqual(res["house"]["areas"][0]["shells"], [])
        self.assertEqual([n["id"] for n in res["house"]["areas"][1]["shells"]], ["dev-nas"])
        self.assertIn({"a": "area:office", "b": "dev-nas", "type": "contains"}, res["synthesis"]["edges"])

    def test_move_rejects_app_into_room(self) -> None:
        from fastapi import HTTPException
        import main

        house = {
            "areas": [
                {"area_id": "office", "name": "Office", "shells": [{"id": "app-1", "name": "Web App", "kind": "app", "children": []}]},
                {"area_id": "hallway", "name": "Hallway", "shells": []},
            ],
        }
        with patch.object(main.s, "load_json", return_value=house):
            with self.assertRaises(HTTPException) as ctx:
                main.move_house_shell(main.ShellMove(node_id="app-1", target_parent_id="area:hallway"))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_add_and_remove_utility_link(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": [
                {"id": "outlet-1", "name": "Wall Outlet", "kind": "electrical", "children": []},
                {"id": "dev-1", "name": "Desktop", "kind": "device", "children": []},
            ]}],
            "links": [],
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans, house, scans, house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": ["power"]}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            added = main.add_house_link(main.LinkCreate(a="outlet-1", b="dev-1", type="power"))
            self.assertIn({"a": "outlet-1", "b": "dev-1", "type": "power"}, added["synthesis"]["edges"])
            removed = main.remove_house_link(a="outlet-1", b="dev-1", type="power")
            self.assertNotIn({"a": "outlet-1", "b": "dev-1", "type": "power"}, removed["synthesis"]["edges"])

    def test_add_link_rejects_cycle(self) -> None:
        from fastapi import HTTPException
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [],
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": ["power"]}), \
             patch.object(prober.s, "save_json"):
            with self.assertRaises(HTTPException) as ctx:
                main.add_house_link(main.LinkCreate(a="bldg-main", b="loc-home", type="power"))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_import_access_merges_devices(self) -> None:
        import main

        acc = {"devices": [{"id": "router", "name": "Router", "ip": "192.168.88.1", "kind": "router", "method": "api_or_ping", "area_id": "hallway", "reachable": True}]}
        with patch.object(main.s, "load_json", return_value=acc), patch.object(main.s, "save_json"):
            res = main.import_access(main.ImportPayload(devices=[{"id": "nas2", "name": "NAS 2", "ip": "192.168.88.10", "kind": "proxmox"}]))
        ids = {d["id"] for d in res["devices"]}
        self.assertEqual(ids, {"router", "nas2"})

    def test_rename_node_persists_alias_and_source_tags(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": []}],
            "aliases": {},
        }
        scans = {
            "tree": [{"id": "lan-discovered", "name": "LAN", "kind": "network", "children": [{"id": "lan:192.168.88.180", "name": "192.168.88.180", "kind": "lan_device", "children": []}]}],
            "egress": [],
        }
        with patch.object(main.s, "load_json", side_effect=[house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res = main.rename_node(main.NodeRename(node_id="lan:192.168.88.180", name="Living Room TV"))

        by_id = {n["id"]: n for n in res["synthesis"]["nodes"]}
        self.assertEqual(by_id["lan:192.168.88.180"]["name"], "Living Room TV")
        self.assertEqual(by_id["lan:192.168.88.180"]["source"], "auto")
        self.assertEqual(by_id["area:office"]["source"], "manual")

    def test_update_schema_rule_toggles_parent(self) -> None:
        import main

        rules = {"types": {"app": {"qid": "Q7397", "label": "App"}}, "edges": {"P361": "part of"}, "containment": {"app": ["os"]}, "edge_rules": {"app": {"P361": ["os"]}}, "utility_edges": ["P2283"]}
        with patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_schema_rules", side_effect=lambda c, edge_rules=None, types=None: {"containment": c, "edge_rules": edge_rules}):
            res = main.update_schema_rule(main.RuleToggle(kind="app", parent_kind="vm", allow=True, edge_id="P361"))
        self.assertEqual(res["rules"]["edge_rules"]["app"]["P361"], ["os", "vm"])
        self.assertEqual(res["rules"]["containment"]["app"], ["os", "vm"])

    def test_add_schema_type(self) -> None:
        import main

        rules = {"types": {"room": {"qid": "Q180516", "label": "Room"}}, "edges": {"P361": "part of"}, "containment": {"room": ["building"]}, "edge_rules": {"room": {"P361": ["building"]}}, "utility_edges": ["P2283"]}
        with patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_schema_rules", side_effect=lambda c, edge_rules=None, types=None: {"types": types, "containment": c, "edge_rules": edge_rules}):
            res = main.add_schema_type(main.TypeCreate(kind="boiler", label="Heating Boiler", qid="Q188995"))
        self.assertEqual(res["rules"]["types"]["boiler"]["qid"], "Q188995")

    def test_add_schema_edge_and_house_room(self) -> None:
        import main

        rules = {"types": {}, "edges": {"P361": {"label": "part of", "domain": "structure"}}, "containment": {}, "edge_rules": {}, "utility_edges": ["P2283"]}
        with patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_schema_rules", side_effect=lambda c, edge_rules=None, types=None, edges=None: {"edges": edges}):
            res = main.add_schema_edge(main.EdgeCreate(edge_id="P186", label="made from material", domain="product"))
        self.assertEqual(res["rules"]["edges"]["P186"]["label"], "made from material")

        house = {"location": {"id": "loc-home", "name": "Home", "kind": "location"}, "building": {"id": "bldg-main", "name": "Main", "kind": "building"}, "floors": [], "areas": []}
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            room_res = main.add_house_room(main.RoomCreate(area_id="kitchen", name="Kitchen"))
        self.assertEqual(room_res["house"]["areas"][0]["area_id"], "kitchen")
        floor = room_res["house"]["areas"][0]["shells"][0]
        self.assertEqual((floor["id"], floor["role"]), ("kitchen-floor-sfc", "room_floor"))
        self.assertIn({"a": "area:kitchen", "b": floor["id"], "type": "contains"}, room_res["synthesis"]["edges"])
        self.assertEqual(room_res["house"].get("links", []), [])

    def test_room_floor_slot_cannot_be_moved_or_deleted(self) -> None:
        import main

        house = {"areas": [{"area_id": "office", "shells": [{"id": "office-floor-sfc", "kind": "boundary"}]}]}
        with patch.object(main.s, "load_json", return_value=house), patch.object(main.s, "save_json") as save:
            with self.assertRaises(main.HTTPException) as deletion:
                main.delete_house_node("office-floor-sfc")
            with self.assertRaises(main.HTTPException) as movement:
                main.move_house_shell(main.ShellMove(node_id="office-floor-sfc", target_area_id="other"))
        self.assertEqual(deletion.exception.status_code, 409)
        self.assertEqual(movement.exception.status_code, 409)
        save.assert_not_called()

    def test_create_child_on_room_creates_semantic_link(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": []}],
            "links": [],
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=lambda path, default: default):
            rules = main.s.schema_rules()
        with patch.object(main.s, "load_json", side_effect=[house, house, scans] * 3 + [house]), \
             patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res_furn = main.create_child_node(main.ChildCreate(parent_id="area:office", name="Desk", kind="furniture", edge_type="P276"))
            cid_furn = res_furn["child_id"]
            self.assertIn({"a": cid_furn, "b": "area:office", "type": "P276"}, res_furn["house"]["links"])

            res_wall = main.create_child_node(main.ChildCreate(parent_id="area:office", name="North Wall", kind="wall", edge_type="P527"))
            cid_wall = res_wall["child_id"]
            self.assertIn({"a": "area:office", "b": cid_wall, "type": "P527"}, res_wall["house"]["links"])

            res_pot = main.create_child_node(main.ChildCreate(parent_id=cid_furn, name="Plant pot", kind="plant_pot", edge_type="P276"))
            self.assertIn({"a": res_pot["child_id"], "b": cid_furn, "type": "P276"}, house["links"])
            self.assertEqual(rules["types"]["plant_pot"]["qid"], "Q869381")
            with self.assertRaises(main.HTTPException) as invalid_edge:
                main.create_child_node(main.ChildCreate(parent_id="area:office", name="Fixed pot", kind="plant_pot", edge_type="P527"))
            self.assertEqual(invalid_edge.exception.status_code, 422)
            self.assertIn("not allowed", invalid_edge.exception.detail)
            for kind in rules["reference_categories"]:
                with self.assertRaises(main.HTTPException) as external:
                    main.add_schema_type(main.TypeCreate(kind=kind))
                self.assertEqual(external.exception.status_code, 422)
                with self.assertRaises(main.HTTPException) as child:
                    main.create_child_node(main.ChildCreate(parent_id="area:office", name=kind, kind=kind, edge_type="P276"))
                self.assertEqual(child.exception.status_code, 422)
            self.assertEqual(len(house["areas"][0]["shells"]), 3)

    def test_delete_house_node_cleans_links_aliases_and_spatial(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": [
                {"id": "desk-1", "name": "Desk", "kind": "furniture", "children": [
                    {"id": "surf-1", "name": "Top", "kind": "surface", "children": []},
                ]},
            ]}],
            "links": [
                {"a": "desk-1", "b": "area:office", "type": "P276"},
                {"a": "surf-1", "b": "desk-1", "type": "P361"},
                {"a": "other-1", "b": "area:office", "type": "P276"},
            ],
            "aliases": {"desk-1": "My Desk", "surf-1": "Desk Top"},
            "spatial": {"desk-1": {"floor_id": "first"}, "surf-1": {"floor_id": "first"}},
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res = main.delete_house_node("desk-1")

        self.assertEqual(res["house"]["areas"][0]["shells"], [])
        self.assertEqual(res["house"]["links"], [{"a": "other-1", "b": "area:office", "type": "P276"}])
        self.assertEqual(res["house"]["aliases"], {})
        self.assertEqual(res["house"]["spatial"], {})

    def test_add_room_constituents_creates_floor_slot_and_five_parts_once(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": []}],
            "links": [],
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=[house, house, scans, house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            first = main.add_room_constituents(main.AddConstituents(area_id="office"))
            second = main.add_room_constituents(main.AddConstituents(area_id="office"))

        self.assertEqual(len(first["created"]), 6)
        self.assertEqual(second["created"], [])
        self.assertEqual(len(second["house"]["links"]), 5)
        self.assertNotIn("office-floor-sfc", {link["b"] for link in second["house"]["links"]})

    def test_update_spatial_computes_auto_corners(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [{"floor_id": "ground"}, {"floor_id": "first"}],
            "areas": [{"area_id": "office", "floor_id": "ground", "name": "Office", "shells": []}],
        }
        scans = {"tree": [], "egress": []}
        poly = [{"x": 0, "y": 0}, {"x": 4, "y": 0}, {"x": 4, "y": 3}, {"x": 0, "y": 3}]
        with patch.object(main.s, "load_json", side_effect=[house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res = main.update_spatial(main.SpatialUpdate(node_id="area:office", floor_id="first", polygon=poly))

        sp = res["house"]["spatial"]["area:office"]
        self.assertEqual(res["house"]["areas"][0]["floor_id"], "first")
        self.assertEqual(sp["auto_corners"]["nw"], "(0, 0)")
        self.assertEqual(sp["auto_corners"]["se"], "(4, 3)")

    def test_update_auto_meta_and_moved_lan_dedup(self) -> None:
        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
            "areas": [{"area_id": "office", "name": "Office", "shells": [
                {"id": "lan:192.168.88.50", "name": "Printer", "kind": "lan_device", "device_ref": "lan:192.168.88.50", "children": []},
            ]}],
            "auto_meta": {"lan:192.168.88.99": {"last_seen_at": "2026-01-01T00:00:00+00:00"}},
        }
        scans = {
            "tree": [{"id": "lan-discovered", "name": "LAN", "kind": "network", "children": [
                {"id": "lan:192.168.88.50", "name": "192.168.88.50", "kind": "lan_device", "children": []},
            ]}],
            "egress": [],
        }
        with patch.object(prober.s, "load_json", return_value=house), patch.object(prober.s, "save_json"):
            prober._update_auto_meta(scans["tree"])
        self.assertIn("offline_since", house["auto_meta"]["lan:192.168.88.99"])
        self.assertNotIn("offline_since", house["auto_meta"]["lan:192.168.88.50"])

        with patch.object(prober.s, "load_json", side_effect=[house, scans]), \
             patch.object(prober.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(prober.s, "save_json"):
            syn = prober.synthesize()
        contains_to_printer = [e for e in syn["edges"] if e["b"] == "lan:192.168.88.50" and e["type"] == "contains"]
        self.assertEqual(len(contains_to_printer), 1)

    def test_strict_furniture_slots_enforce_mandatory_parts_and_reclassification(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [{"floor_id": "ground", "name": "Ground", "level": 0}],
            "areas": [{"area_id": "bedroom", "floor_id": "ground", "name": "Bedroom", "shells": []}],
            "links": [],
        }
        scans = {"tree": [], "egress": []}
        with patch.object(main.s, "load_json", side_effect=lambda path, default: default):
            rules = main.s.schema_rules()
        self.assertEqual(rules["types"]["wardrobe"]["qid"], "Q106106")
        self.assertEqual(rules["types"]["clothes_rail"]["qid"], "Q15877361")
        self.assertEqual(rules["types"]["cupboard"]["qid"], "Q5662058")
        self.assertEqual(rules["types"]["chest_of_drawers"]["qid"], "Q14169227")
        self.assertEqual(rules["types"]["drawer"]["qid"], "Q223575")
        self.assertEqual(rules["types"]["shelf"]["qid"], "Q45242859")

        with patch.object(main.s, "load_json", side_effect=lambda path, default: scans if path == main.s.SCANS_FILE else house), \
             patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            # Wardrobe auto-provisions at least one clothing rail
            main.add_house_shell(main.ShellCreate(area_id="bedroom", id="wardrobe-1", name="Main Wardrobe", kind="wardrobe"))
            wardrobe = house["areas"][0]["shells"][0]
            self.assertEqual([c["kind"] for c in wardrobe["children"]], ["clothes_rail"])
            rail_id = wardrobe["children"][0]["id"]

            # Optional drawer can be added and removed freely
            main.add_house_shell(main.ShellCreate(area_id="bedroom", parent_id="wardrobe-1", id="w-drawer-1", name="Bottom Drawer", kind="drawer"))
            self.assertEqual(len(wardrobe["children"]), 2)
            main.delete_house_node("w-drawer-1")
            self.assertEqual([c["id"] for c in wardrobe["children"]], [rail_id])

            # Removing or moving out the last clothing rail is strictly rejected
            with self.assertRaises(main.HTTPException) as del_err:
                main.delete_house_node(rail_id)
            self.assertEqual(del_err.exception.status_code, 409)
            self.assertIn("Q15877361", del_err.exception.detail)
            with self.assertRaises(main.HTTPException) as move_err:
                main.move_house_shell(main.ShellMove(node_id=rail_id, target_area_id="bedroom"))
            self.assertEqual(move_err.exception.status_code, 409)

            # Reclassifying wardrobe -> cupboard provisions mandatory container and allows removing the rail
            reclass = main.reclassify_house_node("wardrobe-1", main.NodeKindUpdate(kind="cupboard"))
            self.assertEqual(wardrobe["kind"], "cupboard")
            self.assertEqual(len(reclass["created_slots"]), 1)
            container_id = reclass["created_slots"][0]
            main.delete_house_node(rail_id)
            self.assertEqual([c["id"] for c in wardrobe["children"]], [container_id])
            with self.assertRaises(main.HTTPException) as cup_err:
                main.delete_house_node(container_id)
            self.assertEqual(cup_err.exception.status_code, 409)

            # Chest of drawers auto-provisions a drawer and rejects a clothes_rail slot
            main.add_house_shell(main.ShellCreate(area_id="bedroom", id="chest-1", name="Tallboy", kind="chest_of_drawers"))
            with self.assertRaises(main.HTTPException) as bad_slot:
                main.add_house_shell(main.ShellCreate(area_id="bedroom", parent_id="chest-1", id="bad-rail", name="Rail", kind="clothes_rail"))
            self.assertEqual(bad_slot.exception.status_code, 422)

            # Deleting the whole cupboard is still allowed
            main.delete_house_node("wardrobe-1")
            self.assertEqual([s["id"] for s in house["areas"][0]["shells"]], ["chest-1"])

    def test_ha_export_and_missing_furniture_slot_requirement(self) -> None:
        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building", "latitude": 51.5, "longitude": -0.1, "shape": "spherical"},
            "floors": [{"floor_id": "ground", "name": "Ground Floor", "level": 0}],
            "areas": [{
                "area_id": "hallway",
                "floor_id": "ground",
                "name": "Hallway",
                "shells": [
                    {"id": "hallway-floor-sfc", "name": "Floor Surface", "kind": "boundary", "role": "room_floor", "children": []},
                    {"id": "cupboard-1", "name": "Server Cupboard", "kind": "cupboard", "children": [
                        {"id": "cupboard-1-container-1", "name": "Cupboard Interior", "kind": "container", "children": [
                            {"id": "dev-nas", "name": "NAS", "kind": "device", "device_ref": "pve-sja-nas", "children": []},
                        ]},
                    ]},
                    {"id": "broken-wardrobe", "name": "Empty Shell", "kind": "wardrobe", "children": []},
                ],
            }],
        }
        gaps = ontology.map_requirements(house)
        self.assertEqual([(g["node_id"], g["field"]) for g in gaps], [("broken-wardrobe", "slot:clothes_rail")])

        with patch.object(prober.s, "load_json", side_effect=[house, {"tree": [], "egress": []}]), \
             patch.object(prober.s, "schema_rules", return_value={"containment": {}, "utility_edges": []}), \
             patch.object(prober.s, "save_json"):
            syn = prober.synthesize()
        ha = syn["ha_export"]
        self.assertEqual(ha["schema"], "home_assistant_v1")
        self.assertEqual(ha["device_areas"], [{
            "device_ref": "pve-sja-nas", "node_id": "dev-nas", "area_id": "hallway", "via_slot": "cupboard-1-container-1",
        }])


class HASyncTests(unittest.TestCase):
    def test_missing_ha_token_preserves_snapshot_without_connecting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sync_file = Path(tmpdir) / "ha_sync.json"
            house_file = Path(tmpdir) / "house.json"
            store.save_json(house_file, {"floors": [{"floor_id": "ground", "name": "Ground Floor", "level": 0}], "areas": []})
            store.save_json(sync_file, {"state": "read", "captured_at": "2026-01-01T00:00:00Z", "ha": {"floors": [], "areas": [], "devices": []}})
            with patch.object(ha_sync, "HA_SYNC_FILE", sync_file), \
                 patch.object(store, "HOUSE_FILE", house_file), \
                 patch.dict(ha_sync.os.environ, {}, clear=True), \
                 patch.object(ha_sync, "_open_client") as open_client:
                res = ha_sync.preview()
        open_client.assert_not_called()
        self.assertEqual(res["state"], "not configured")
        self.assertTrue(res["stale"])
        self.assertEqual(res["captured_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(res["diff"]["counts"]["push_creates"], 1)

    def test_preview_outage_marks_saved_snapshot_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sync_file = Path(tmpdir) / "ha_sync.json"
            house_file = Path(tmpdir) / "house.json"
            store.save_json(house_file, {"floors": [], "areas": []})
            store.save_json(sync_file, {
                "state": "read", "captured_at": "2026-01-01T00:00:00Z",
                "ha": {"floors": [{"floor_id": "ground", "name": "Ground", "level": 0}], "areas": [], "devices": []},
            })
            with patch.object(ha_sync, "HA_SYNC_FILE", sync_file), \
                 patch.object(store, "HOUSE_FILE", house_file), \
                 patch.dict(ha_sync.os.environ, {"OIKOS_HA_TOKEN": "tok"}), \
                 patch.object(ha_sync, "_open_client", side_effect=OSError("down")):
                res = ha_sync.preview()
        self.assertEqual(res["state"], "unavailable")
        self.assertTrue(res["stale"])
        self.assertEqual(res["ha"]["floors"][0]["floor_id"], "ground")

    def test_push_creates_floors_before_areas_and_persists_ha_bindings(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict]] = []
                self.floors: list[dict] = []
                self.areas: list[dict] = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def call(self, cmd: str, **payload):
                self.calls.append((cmd, payload))
                if cmd == "config/floor_registry/list":
                    return list(self.floors)
                if cmd == "config/area_registry/list":
                    return list(self.areas)
                if cmd == "config/device_registry/list":
                    return []
                if cmd == "config/floor_registry/create":
                    created = {"floor_id": "ground_floor", **payload}
                    self.floors.append(created)
                    return created
                if cmd == "config/area_registry/create":
                    created = {"area_id": "living_room", **payload}
                    self.areas.append(created)
                    return created
                raise AssertionError(f"Unexpected cmd: {cmd}")

        fake = FakeClient()
        with tempfile.TemporaryDirectory() as tmpdir:
            sync_file = Path(tmpdir) / "ha_sync.json"
            house_file = Path(tmpdir) / "house.json"
            syn_file = Path(tmpdir) / "synthesis.json"
            scans_file = Path(tmpdir) / "scans.json"
            store.save_json(scans_file, {"tree": [], "egress": []})
            store.save_json(house_file, {
                "location": {"id": "loc-home", "name": "Home", "kind": "location"},
                "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
                "floors": [{"floor_id": "ground", "name": "Ground Floor", "level": 0, "plan": {"outline": [1]}}],
                "areas": [{"area_id": "lr", "floor_id": "ground", "name": "Living Room", "shells": [{"id": "cupboard-1", "name": "Cupboard", "kind": "cupboard", "children": []}]}],
            })
            with patch.object(ha_sync, "HA_SYNC_FILE", sync_file), \
                 patch.multiple(store, HOUSE_FILE=house_file, SYNTHESIS_FILE=syn_file, SCANS_FILE=scans_file), \
                 patch.dict(ha_sync.os.environ, {"OIKOS_HA_TOKEN": "tok"}), \
                 patch.object(ha_sync, "_open_client", return_value=fake):
                res = ha_sync.apply("push")

        self.assertEqual(res["applied"], {"direction": "push", "floors_created": 1, "floors_updated": 0, "areas_created": 1, "areas_updated": 0})
        create_cmds = [c for c in fake.calls if c[0].endswith("/create")]
        self.assertEqual([c[0] for c in create_cmds], ["config/floor_registry/create", "config/area_registry/create"])
        self.assertEqual(create_cmds[1][1]["floor_id"], "ground_floor")
        self.assertEqual(res["house"]["floors"][0]["ha_floor_id"], "ground_floor")
        self.assertEqual(res["house"]["floors"][0]["plan"], {"outline": [1]})
        self.assertEqual(res["house"]["areas"][0]["ha_area_id"], "living_room")
        self.assertEqual(res["sync"]["diff"]["counts"]["push_creates"], 0)
        self.assertEqual(res["sync"]["diff"]["counts"]["in_sync"], 2)

    def test_pull_imports_ha_rooms_with_floor_slot_and_preserves_local_furniture(self) -> None:
        class FakeClient:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def call(self, cmd: str, **payload):
                if cmd == "config/floor_registry/list":
                    return [
                        {"floor_id": "ground_floor", "name": "Ground", "level": 0, "icon": "mdi:home", "aliases": []},
                        {"floor_id": "loft", "name": "Loft", "level": 2, "icon": None, "aliases": []},
                    ]
                if cmd == "config/area_registry/list":
                    return [
                        {"area_id": "living_room", "name": "Front Room", "floor_id": "ground_floor", "icon": "mdi:sofa", "aliases": [], "labels": ["downstairs"]},
                        {"area_id": "attic", "name": "Attic", "floor_id": "loft", "icon": None, "aliases": [], "labels": []},
                    ]
                if cmd == "config/device_registry/list":
                    return [{"id": "dev1", "name": "Sensor", "area_id": "attic"}]
                raise AssertionError(f"Unexpected cmd: {cmd}")

        with tempfile.TemporaryDirectory() as tmpdir:
            sync_file = Path(tmpdir) / "ha_sync.json"
            house_file = Path(tmpdir) / "house.json"
            syn_file = Path(tmpdir) / "synthesis.json"
            scans_file = Path(tmpdir) / "scans.json"
            store.save_json(scans_file, {"tree": [], "egress": []})
            store.save_json(house_file, {
                "location": {"id": "loc-home", "name": "Home", "kind": "location"},
                "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
                "floors": [{"floor_id": "ground", "ha_floor_id": "ground_floor", "name": "Ground Floor", "level": 0, "plan": {"outline": [1]}}],
                "areas": [
                    {"area_id": "living_room", "floor_id": "ground", "name": "Living Room", "shells": [{"id": "desk-1", "name": "Desk", "kind": "desk", "children": []}]},
                    {"area_id": "local_only", "floor_id": "ground", "name": "Shed", "shells": []},
                ],
            })
            with patch.object(ha_sync, "HA_SYNC_FILE", sync_file), \
                 patch.multiple(store, HOUSE_FILE=house_file, SYNTHESIS_FILE=syn_file, SCANS_FILE=scans_file), \
                 patch.dict(ha_sync.os.environ, {"OIKOS_HA_TOKEN": "tok"}), \
                 patch.object(ha_sync, "_open_client", return_value=FakeClient()):
                res = ha_sync.apply("pull")

        self.assertEqual(res["applied"], {"direction": "pull", "floors_created": 1, "floors_updated": 1, "areas_created": 1, "areas_updated": 1})
        floors = {f["floor_id"]: f for f in res["house"]["floors"]}
        self.assertEqual(floors["ground"]["name"], "Ground")
        self.assertEqual(floors["ground"]["plan"], {"outline": [1]})
        self.assertIn("loft", floors)
        areas = {a["area_id"]: a for a in res["house"]["areas"]}
        self.assertIn("local_only", areas)
        self.assertEqual(areas["living_room"]["name"], "Front Room")
        self.assertEqual(areas["living_room"]["shells"][0]["id"], "desk-1")
        self.assertEqual(areas["attic"]["floor_id"], "loft")
        self.assertIsNotNone(store.room_floor_slot(areas["attic"]))


if __name__ == "__main__":
    unittest.main()
