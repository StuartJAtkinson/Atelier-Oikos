# House Documentation & Repo Conventions

Conventions observed across Stuart's repositories (`H:\GitHub\UX.md`, `homelab-designer`, `Atelier-Harness`, `multitudes`, `traintenance`, `socialMediaArchiver`):

- **`UX.md` ("what's actually in the codebase, not a wishlist"):** Every project documents its real, implemented UI tokens, layout geometry, and terminology in `UX.md`. Open design questions belong in `CONSIDERATIONS.md`, never mixed into `UX.md`.
- **`AGENTS.md`:** Captures hard behavioral constraints for coding agents (e.g., full-width side-by-side desktop layout, host/container access paths, domain invariants).
- **`PORTS.md` + `_spinup.ps1`:** Top-level `PORTS.md` claims ports ascending (`| Port | Project | What |`) using exact on-disk directory names; `_spinup.ps1` prints aligned `{0,-22}` status lines under `--- lowercase description ---` banners.
- **Stage Routes vs. User Labels:** Keep user-facing tab names concise (`Crawl`, `Group`, `Clean`, `Score`, `Select`, `Provision`, `Config`, `Deploy`, `Matrix`) even when internal routes keep legacy names (`/mappings`, `/dedup`, `/config`).
