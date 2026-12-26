"""Unit tests for Atelier-Oikos backend parsers, synthesis, and storage."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import prober  # noqa: E402
import store  # noqa: E402


class StoreTests(unittest.TestCase):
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
            steps = {s["key"]: s["pct"] for s in store.progress()["steps"]}
        self.assertEqual(steps, {"access": 100, "daemons": 25, "scans": 50, "synthesize": 100, "dag": 50, "house": 50})


class ProberTests(unittest.TestCase):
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
        rules = {
            "edges": {
                "P276": {"label": "located in", "direction": "incoming"},
                "P527": {"label": "has part", "direction": "outgoing"},
            }
        }
        with patch.object(main.s, "load_json", side_effect=[house, house, scans, house, house, scans]), \
             patch.object(main.s, "schema_rules", return_value=rules), \
             patch.object(main.s, "save_json"), \
             patch.object(prober.s, "save_json"):
            res_furn = main.create_child_node(main.ChildCreate(parent_id="area:office", name="Desk", kind="furniture", edge_type="P276"))
            cid_furn = res_furn["child_id"]
            self.assertIn({"a": cid_furn, "b": "area:office", "type": "P276"}, res_furn["house"]["links"])

            res_wall = main.create_child_node(main.ChildCreate(parent_id="area:office", name="North Wall", kind="wall", edge_type="P527"))
            cid_wall = res_wall["child_id"]
            self.assertIn({"a": "area:office", "b": cid_wall, "type": "P527"}, res_wall["house"]["links"])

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

    def test_add_room_constituents_creates_six_bfo_parts_once(self) -> None:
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
        self.assertEqual(len(second["house"]["links"]), 6)

    def test_update_spatial_computes_auto_corners(self) -> None:
        import main

        house = {
            "location": {"id": "loc-home", "name": "Home", "kind": "location"},
            "building": {"id": "bldg-main", "name": "Main", "kind": "building"},
            "floors": [],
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


if __name__ == "__main__":
    unittest.main()
