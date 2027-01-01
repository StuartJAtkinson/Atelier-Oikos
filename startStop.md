---
name: atelier-oikos
type: web
install: cd C:\Users\Stuart\Github\Atelier-Oikos; py -3.14 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt
start: cd C:\Users\Stuart\Github\Atelier-Oikos; .\.venv\Scripts\python.exe backend\main.py
port: 8096
url: http://localhost:8096
source: backend/main.py:1041
---
# start/stop — atelier-oikos

- **Install:** `cd C:\Users\Stuart\Github\Atelier-Oikos; py -3.14 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt` (deps live in the repo-local `.venv`, which is gitignored)
- **Start:** `cd C:\Users\Stuart\Github\Atelier-Oikos; .\.venv\Scripts\python.exe backend\main.py` → http://localhost:8096
- **Start with reference-feed tokens:** From the repo directory, link the intended Infisical project once with `infisical init`, then use `infisical run --env=prod --path=/atelier-oikos -- .\.venv\Scripts\python.exe backend\main.py`. See the [reference inventory setup](README.md#scans-reference-inventory).
- **Check:** `[bool](Get-NetTCPConnection -LocalPort 8096 -State Listen -EA SilentlyContinue)`
- **Stop:** `Get-NetTCPConnection -LocalPort 8096 -State Listen -EA SilentlyContinue | %{Stop-Process -Id $_.OwningProcess -Force}`

> Port: `backend/main.py:1041` sets `port=8096` in the `uvicorn.run` call. The server binds `127.0.0.1` by default (set `OIKOS_HOST=0.0.0.0` to expose on the LAN).

> App data lives in `data/` (`access.json`, `daemons.json`, `scans.json`, `synthesis.json`, `house.json`). Access checks and scans shell out to `ssh -i ~/.ssh/id_proxmox` against the hosts configured in `data/access.json`.
