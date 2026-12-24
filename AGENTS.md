# Project Instructions (`Atelier-Oikos`)

## Domain & Silo
`Atelier-Oikos` is the habitat, physical house twin, network, and recursive compute-shell silo of the `Atelier` suite. Follow `atelier-style-guide`: 6-step deterministic waterfall (`Access → Daemons → Scans → Synthesize → DAG → House`), persisted JSON stage handoffs in `data/*.json`, and full-width side-by-side desktop layouts.

## Network & Host Access
- Read `NETWORK.md` and `data/homelab_snapshot.json` first for IP conventions (`CTID = XX*100+Y` -> `192.168.XX.Y`), Traefik/Authelia/LLDAP/AdGuard/Wake-Portal wiring, and reference apps (`Home Assistant`, `NetBox`, `HomeBox`, `Kutt`).
- Use `proxmox-inventory` / `mikrotik-dhcp` MCP tools for reads and `ssh -i ~/.ssh/id_proxmox root@192.168.88.3` (`pve-sja-nas`) for Proxmox/CT shell commands. Never write secrets or passwords into repo files.
