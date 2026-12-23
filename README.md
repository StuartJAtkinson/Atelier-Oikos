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

## 6-Step Deterministic Waterfall

`Access → Daemons → Scans → Synthesize → DAG → House`

- Built on [atelier-style-guide](https://github.com/StuartJAtkinson/atelier-style-guide).
- Run locally: `python backend/main.py` (`http://localhost:8096`).
