# Atelier-Oikos

An **Atelier** graphics web application for **anatomical house & infrastructure twinning**: peelable, recursive layers from physical site & architecture down through furniture, objects, networking, bare-metal compute, OS, hypervisors, containers, and running apps — aligned with **Home Assistant's** `floor` / `area` / `device` schema.

## Anatomical Layer Stack (Peelable)

1. `location` — Site / plot / GPS & external ingress (`Internet`)
2. `building` — House / outbuilding / garage
3. `room` — Home Assistant `area_id` (`floor_id` + room)
4. `furniture` — Racks, desks, shelves, cupboards
5. `surface` — Shelf tiers, desk tops, under-desk floor, wall mounts
6. `container` (physical) / `object` — Boxes, bins, HomeBox assets, 3D Meshroom/WebODM/NeRF anchors
7. `network` — RouterOS 7, VLANs, EVPN/VNets, DNS, Traefik ingress, NetBox IPAM
8. `baremetal` — Physical compute hosts (`pve-sja-nas`, `pve-desktop-lab`, workstations)
9. `os` — Linux, Windows, RouterOS 7
10. `hypervisor` / `runtime` — Proxmox VE, Hyper-V, Podman, Docker
11. `vm` / `lxc` / `container` / `app` — Recursive workloads and listening services

Oikos models structures, durable furnishings and equipment, and the network and software that run them. A plant pot is a durable furnishing (Wikidata `Q869381`); the living plant is managed separately. Plants, food, tech consumables, office supplies, and other consumables are reference categories, not House node classes. The intent is to link the durable fixture or storage location to the app that manages its contents, without tracking stock or plant care in Oikos.

Treat Wikidata results as candidates, not permissions. A `subclass of` (`P279`) result can still be a named model or a specific system. Keep generic classes such as workbench, kitchen, and workstation in the layer vocabulary; keep named models or products as optional references on local nodes. Review relationship candidates against both endpoint classes before allowing an edge.

### Placement slots

A slot is an addressable place a thing can occupy, not a claim that the thing is a part of its host. In House, confirm the main entrance as the building's placement origin. Every new room gets a fixed floor-surface slot, distinct from its building storey. Confirm missing floor slots in House or Map without inferring geometry. A thing placed on or in a slot keeps its identity and can be moved.

Strict furniture types resolve to Wikidata classes and enforce mandatory minimum slots on creation, move, and delete: `cupboard` (`Q5662058`, ≥1 `container`), `chest_of_drawers` (`Q14169227`, ≥1 `drawer` `Q223575`), `wardrobe` (`Q106106`, ≥1 `clothes_rail` `Q15877361` — reclassify as a cupboard/container if it has no rail), `bookcase` (`Q215857`, ≥1 `shelf` `Q45242859`), `desk` (`Q1064858`, ≥1 `surface`), `table` (`Q14748`, ≥1 `surface`), and `rack` (`Q431000`, ≥1 `shelf`). Home Assistant's backend schema (`floor_registry`, `area_registry`, `device_registry`) has no furniture or slot layer, so `ha_export` trims cleanly to 2-way syncable `floors`, `areas`, and `device_areas` (resolving devices inside furniture/slots back to their enclosing `area_id`).

## 6-Step Deterministic Waterfall

`House → Access → Daemons → Scans → Synthesize → DAG`

Start with confirmed physical rooms and placements. Discovery can run independently: observe physical devices and the network or compute functions they host, then link that evidence to the House map. A room placement does not imply a device's function or live status.

The House floor plan starts on the lowest numbered storey. Drag the starter outline's corners or edges, then place the confirmed front door on the exterior edge of its actual storey. Select a room or item and click the canvas to place it; select an edge and add a corner for irregular outlines. Save each floor plan explicitly. These are local sketch units, not inferred dimensions or compass bearings.

Within Scans, reference feeds and the feed comparison are separate views. Synthesize opens the physical site map; Wikidata evidence, type editing, edge rules, class icons, device links, and the Home Assistant export each have their own view. House documentation is separate from the House map.

- Built on [atelier-style-guide](https://github.com/StuartJAtkinson/atelier-style-guide).
- Run locally: `python backend/main.py` (`http://localhost:8096`).

### Scans: reference inventory

**Refresh references** reads Scanopy's observed hosts/services and NetBox's documented devices, VMs, device and VM interfaces, prefixes, and IP addresses. For graph joins, an IP's `assigned_object_type` and `assigned_object_id` identify its interface (`dcim.interface` or `virtualization.vminterface`); the interface's `device_id` or `virtual_machine_id` identifies its owner. The refresh neither launches a Scanopy job nor imports records into the House or writes to either service. A failed refresh preserves the last successful snapshot and marks the feed unavailable. The cache in `data/scan_references.json` is local-only and contains selected inventory fields, not credentials.

In the Oikos Infisical folder, store the tokens for the feeds you use: `OIKOS_SCANOPY_TOKEN`, `OIKOS_NETBOX_TOKEN`, `OIKOS_STRATUM_TOKEN`, `OIKOS_HOMELABLE_TOKEN`, `OIKOS_LIBRENMS_TOKEN`, and `OIKOS_HA_TOKEN` (long-lived Home Assistant access token for read/diff/two-way floor & area sync in `/synthesize/ha-export`; optional `OIKOS_HA_URL` overrides the Home Assistant host from `data/access.json`). Use an appropriately scoped user API key for Scanopy and a view-only user and token for NetBox. Sign in to the intended Infisical instance, change to the Oikos repository directory and run `infisical init` there once to select the project. Alternatively, pass `--projectId YOUR_PROJECT_ID` to `infisical run`. With the project selected and port 8096 free, launch from the repository directory using `infisical run --env=prod --path=/atelier-oikos -- .\.venv\Scripts\python.exe backend\main.py` (adjust the environment and path to match your vault). Keep the default loopback binding. Open `http://localhost:8096/scans/references` and select **Refresh references**. Normal startup still works without tokens; it won't refresh those feeds.

## Guided scan → map → documentation

From [Discover](http://localhost:8096/scans), **Run guided discovery & docs** checks access and daemons, runs Oikos’s own inventory, refreshes the external read-only feeds, builds the graph, and regenerates dossiers. It takes you to the earliest stage needing review. External reads import what the apps have collected; Oikos does not start every vendor’s scan or write back to NetBox. To rerun discovery explicitly against the saved external snapshots, use `Invoke-RestMethod -Method Post 'http://localhost:8096/api/guide/run?refresh_references=false'`.

In [Map](http://localhost:8096/synthesize), confirm the building’s WGS84 position and true-north bearing (unless spherical), assign rooms to existing floors, and confirm each room’s floor boundary. The site sketch uses only local data; room assignment does not establish a surveyed outline. Pick a class to see its emoji and optionally replace its single Noun Project PNG with source, creator, and license. The upload is for icons you’ve already obtained under the applicable license.

The Wikidata explorer caps each result set at 100. One-hop terms and direct subclasses rank by sitelinks, a coverage proxy. Relationship frequency counts how many of the seed and top direct subclasses use an item-valued property. The cutoff is the earliest rank with the largest positive adjacent drop in absolute counts. Reviewed alias families keep their highest-ranked member as a label suggestion; vertical position and load-bearing support are not interchangeable. **Group** assigns a term to an existing or new family and selects the highest-count member without rewriting existing edges. **Draft** prefills a schema form without applying it.

In [Oikos](http://localhost:8096/house), regenerate dossiers from saved evidence, save operator notes, and export a Markdown bundle. Regeneration does not overwrite notes.
