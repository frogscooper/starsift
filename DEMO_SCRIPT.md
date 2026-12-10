# Starhound — Archil Holiday Hackathon Submission Kit

This file contains everything you need to complete **The Nice List** for the [Archil Holiday Hackathon](https://archil.com/holiday-hackathon) before **Dec 14, 11:59pm PT**:

- [x] **1. Built on Archil** — Persistent Archil Disk, Firecracker Sandboxes, millisecond copy-on-write Sandbox Forking, Dynamic Egress Firewall, Serverless `disk.exec`, and Parallel `disk.grep`.
- [ ] **2. Public GitHub repo** — Push this repository to GitHub with `README.md`.
- [ ] **3. Public (or Unlisted) YouTube demo video** — Follow the 90-second script below.
- [ ] **4. Post on X** — Tag `@archildata` and include `#ArchilHolidayHack` + your repo & YouTube links.

---

## 90-Second YouTube Demo Script

### Setup (before recording)
```bash
export ARCHIL_API_KEY="key-your-archil-key"
export ARCHIL_REGION="aws-us-east-1"
# Optional for AI-authored astrophysics vetting notes:
# export ANTHROPIC_API_KEY="sk-ant-..."
```

### Beat 1 — The Hook (0:00 – 0:15)
> "Hi! For the Archil Holiday Hackathon, I built **Starhound** — an autonomous astrophysicist agent that hunts for real exoplanets and active stars in NASA TESS space telescope data using Archil's persistent disks and Firecracker sandbox forking."

### Beat 2 — Run the Hunt Live (0:15 – 0:45)
Run in a clean terminal:
```bash
uv run starhound hunt --limit 4 --forks 3
```
Narrate what appears on screen:
1. **Persistent Archil Disk (`starhound-observatory`)**: Downloads real 2-minute cadence NASA TESS FITS light curves (WASP-18, Pi Mensae, L 98-59, AU Mic) and caches them on the Archil disk.
2. **Prepared Base Sandbox + Firewall Lockdown**: Installs `astropy`, `scipy`, and `matplotlib` once onto the sandbox's persistent root disk, then locks down the egress firewall to `default: "deny"` so analysis runs completely air-gapped.
3. **Copy-on-Write Sandbox Forking**: Stops/checkpoints the base sandbox and forks parallel Firecracker workers in milliseconds — one per star — running Box Least Squares transit searches, Lomb-Scargle variability analysis, and automated vetting.
4. **Specialist Deep-Dive Fork**: When Starhound spots a high-SDE transit candidate, it forks an extra specialist sandbox to test detrending stability across 3 windows and mask the primary transit to search for a **second planet** in the same system!
5. **Serverless `disk.exec` + Catalog**: Writes Markdown dossiers, a Research Notebook (`NOTEBOOK.md`), a SQLite catalog (`catalog.db`), and 4-panel plots to the Archil disk.

### Beat 3 — Mission Control Dashboard & Disk Grep (0:45 – 1:15)
```bash
uv run starhound dashboard
```
Open `http://127.0.0.1:8080` and show:
- The ranked exoplanet candidates table (e.g. WASP-18 b recovered at `P = 0.941 d`, Pi Mensae c, L 98-59).
- Click a star to show the **4-panel dark observatory diagnostic plot** (Raw vs Detrended light curve, BLS Periodogram, Phase-Folded Transit fit, Odd vs Even Vetting).
- Show the **Archil Firecracker Sandbox Fleet** panel with parent-child fork IDs and firewall status.
- Run a live **Archil Disk Parallel Grep** (e.g., search `EXOPLANET` or `flare`) right in the UI or via `uv run starhound search EXOPLANET`.

### Beat 4 — Wrap-up (1:15 – 1:30)
> "Because the observatory state lives on an Archil disk, Starhound can pause between TESS sectors at zero idle compute cost and resume anytime. Check out the repo in the description — happy holidays!"

---

## Ready-to-Post X Entry Template

```text
I built Starhound for the #ArchilHolidayHack with @archildata 🎄🔭

An autonomous agent that hunts real NASA TESS space telescope data for exoplanets & active stars using @archildata persistent disks, millisecond Firecracker sandbox forks (parallel star sweeps + 2nd-planet deep dives), egress firewalls & disk grep.

Repo: <YOUR_GITHUB_REPO_URL>
Demo: <YOUR_YOUTUBE_URL>
```
