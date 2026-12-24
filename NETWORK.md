# Network & Control Reference (`Atelier-Oikos`)

Authoritative topology and control-plane reference exported from `homelab-designer` (no secrets).

## 1. Hosts & Access

- **Proxmox Cluster (`homelab`, 2 nodes):**
  - `pve-sja-nas` (`192.168.88.3`, Beelink ME Mini N150, `pve-manager/9.1.9`, always-on core + `/mnt/data/files` 1.8T NAS storage). SSH: `ssh -i ~/.ssh/id_proxmox root@192.168.88.3`.
  - `pve-desktop-lab` (`192.168.88.4`, Hyper-V VM on `AlphaBeta Desktop PC` `192.168.88.195`, NIC MAC `2c:f0:5d:d1:4b:2e`, `pve-manager/9.3.1`, on-demand workloads).
- **Router & Edge:**
  - MikroTik RouterOS 7 (`192.168.88.1`, `router.lan`) — primary LAN `192.168.88.0/24`.
- **Work Isolation VM:**
  - `BelzonaVM` (Hyper-V VM on `DESKTOP-32ROIUG`, `Default Switch` `172.24.175.240`) — isolated work UniFi VPN + work tooling.

## 2. Addressing & Proxmox SDN Convention

- **CTID ↔ IP mapping:** `CTID = XX * 100 + Y` maps deterministically to `192.168.XX.Y/24` (e.g. `CT 1603` → `192.168.16.3`, `CT 5208` → `192.168.52.8`).
- **Bridges:**
  - `192.168.12.x` (`CT 1201`–`1215`) on `pve-sja-nas` uses `vmbr0` (gateway `192.168.12.254`).
  - `192.168.14.x`–`192.168.70.x` use Proxmox EVPN VXLAN `vnet<XX>` bridges (`mtu 1450`, gateway `192.168.<XX>.254`). Note: Hyper-V's `vmbr0` on `pve-desktop-lab` blocks extra MACs, so `pve-desktop-lab` guests must use `vnet*` bridges.

## 3. Core Control Plane (`pve-sja-nas`)

| Role | CT/VM | IP : Port | URL / Notes |
| :--- | :--- | :--- | :--- |
| **DNS Filter** | `CT 1208` `adguard-home` | `192.168.12.8:53` | Split-horizon DNS for all CTs; forwards upstream to Unbound |
| **Recursive DNS** | `CT 1211` `unbound` | `192.168.12.11:53` | Upstream recursive resolver for AdGuard Home |
| **Reverse Proxy** | `CT 1207` `traefik` | `192.168.12.7:443` | Dynamic routes in `/etc/traefik/conf.d/*.yaml`, Cloudflare DNS-01 TLS (`*.stuartjatkinson.co.uk`), `lan-only`, `authelia`, `wake-on-502` |
| **Tunnel / DDNS** | `CT 1209` `cloudflared`, `CT 1212` `ddclient` | `192.168.12.9`, `192.168.12.12` | External ingress & dynamic DNS |
| **Mesh VPN** | `CT 1213` `netbird-server` | `192.168.12.13` | WireGuard mesh |
| **SSO / ForwardAuth** | `CT 1603` `authelia` | `192.168.16.3:9091` | `https://authelia.stuartjatkinson.co.uk` → binds to LLDAP |
| **Directory (LDAP)** | `CT 1606` `lldap` | `192.168.16.6:3890` / `17170` | `https://lldap.stuartjatkinson.co.uk`, `dc=stuartjatkinson,dc=co,dc=uk` |
| **Wake Portal** | `CT 1401` `sablier` | `192.168.14.1:10000` / `10001` | `wake-portal.service` (`sablier@pve!wake` token), 85% host RAM gate, WoL to `2c:f0:5d:d1:4b:2e` |
| **Database** | `CT 2407` `postgresql`, `CT 2405` `redis` | `192.168.24.7:5432`, `192.168.24.5:6379` | Shared SQL + cache backends |
| **Monitoring** | `CT 2806` `beszel`, `CT 2809` `openobserve` | `192.168.28.6:8090`, `192.168.28.9:5080` | `beszel-agent` across fleet |

## 4. Reference & Data Feeds for `Atelier-Oikos`

- **Home Assistant (`CT 5208`, `192.168.52.8:8123`):** `https://ha.stuartjatkinson.co.uk` (`trusted_proxies: 192.168.12.7/32` in `.storage/http` `stable`). Source for floors, areas, and devices.
- **NetBox (`CT 1201`, `192.168.12.1:80`):** `https://netbox.stuartjatkinson.co.uk` — IPAM/DCIM reference.
- **HomeBox (`CT 6803`, `192.168.68.3:7745`):** `https://homebox.stuartjatkinson.co.uk` — physical rooms/containers/QR items reference.
- **Kutt (`CT 1203`, `192.168.12.3:3000`):** `https://go.stuartjatkinson.co.uk` — permanent short-links for QR codes.
- **Discovery Reference Scanners:** `Scanopy` (`CT 1215`, `192.168.12.15:60072`), `Homelable` (`CT 2810`, `192.168.28.10:3000`), `Stratum` (`CT 2812`, `192.168.28.12:8080`).
- **Machine-Readable Snapshot:** [`data/homelab_snapshot.json`](data/homelab_snapshot.json) holds all placed apps, `177` applied Matrix edges, and `smarthome-ecovax` floor3 room geometry.
