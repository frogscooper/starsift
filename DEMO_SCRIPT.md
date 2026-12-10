# Starsift — Archil Holiday Hackathon Submission Kit

Complete **The Nice List** for the [Archil Holiday Hackathon](https://archil.com/holiday-hackathon) before **Dec 14, 11:59pm PT**:

- [x] **1. Built on Archil** — Persistent Archil Disk, Firecracker Sandboxes, copy-on-write Sandbox Forking (`10.9×` faster than cold boot), Air-Gapped Egress Firewall (`offline-deny-all`), Serverless `disk.exec`, Parallel `disk.grep`, and `disk.share`.
- [ ] **2. Public GitHub repo** — Flip `frogscooper/archil-hackathon` to Public when ready to submit.
- [ ] **3. Public (or Unlisted) YouTube demo video** — Follow the 90-second script below.
- [ ] **4. Post on X** — Tag `@archildata` and include `#ArchilHolidayHack` + your repo & YouTube links.

---

## 90-Second YouTube Demo Script

### Setup (before recording)
```bash
export ARCHIL_API_KEY="key-your-archil-key"
export ARCHIL_REGION="aws-us-east-1"
# Optional for LLM-authored vetting notes & scripts:
# export ANTHROPIC_API_KEY="sk-ant-..."
```

### Beat 1 — The Hook (0:00 – 0:15)
> "For the Archil Holiday Hackathon, I built **Starsift** — an autonomous astrophysicist agent that hunts NASA TESS space telescope data across air-gapped, copy-on-write forked Archil Firecracker sandboxes."

### Beat 2 — Live Archil Hunt & Fork Telemetry (0:15 – 0:50)
Run in a zoomed terminal:
```bash
uv run starsift hunt --tic 206584800 --tic 176193144 --tic 261136679 --forks 3
```
Point out on screen:
1. **Persistent Archil Disk (`starsift-observatory`)**: Instant cache hits for real 2-minute NASA TESS light curves.
2. **Air-Gapped Egress Firewall**: Installs `astropy`/`scipy`/`matplotlib` once on the base sandbox (`~18s`), then locks egress to **`offline-deny-all`**.
3. **Copy-on-Write Firecracker Forks (`~1.6s` — `10.9×` faster)**: Forks 3 parallel worker sandboxes + 3 specialist deep-dive forks in seconds.
4. **Air-Gapped AI Verification Script**: Inside each specialist fork, Starsift writes and executes a custom 300-draw bootstrap uncertainty & V-shape script (`U-shaped/planetary`) — recovering Pi Mensae c to **0.006%** period accuracy and TESS Sector 103 candidates `TIC 206584800` & `TIC 176193144` to **0.02%**.

### Beat 3 — Mission Control, `disk.share()`, & Parallel `disk.grep` (0:50 – 1:20)
```bash
uv run starsift dashboard
```
Open `http://127.0.0.1:8080` and show:
- Top **Archil Fork Telemetry** cards (`Base Cold Setup`, `Avg Fork Time`, `Fork Speedup`).
- Click `TIC 206584800` to show its 4-panel TESS diagnostic plot + air-gapped AI verification output.
- Click **Generate Archil Share Link (`disk.share`)** to mint a presigned URL right from the Archil disk.
- Run a live **Archil Disk Parallel Grep** (`U-shaped` or `EXOPLANET`) across all persisted dossiers.

### Beat 4 — Unlisted Sector Sweeps & Wrap-Up (1:20 – 1:30)
> "Starsift isn't limited to known planets — `starsift sweep --sector 103` scans unlisted TESS stars across any sector, excludes known TOIs, and already flagged uncataloged SIMBAD variables like `TIC 14939457` and `TIC 17528840`. Repo link in the description!"

---

## Ready-to-Post X Entry Template

```text
I built Starsift for the #ArchilHolidayHack with @archildata 🎄🔭

An autonomous agent that hunts NASA TESS space telescope data across air-gapped, copy-on-write forked Archil Firecracker sandboxes:
⚡ 10.9× faster sandbox forks (17.8s cold setup → 1.6s forks)
🔒 offline-deny-all firewall for AI-generated verification code
🪐 Recovered TESS Sector 103 candidates to 0.02% accuracy & flagged uncataloged SIMBAD variables

Repo: https://github.com/frogscooper/archil-hackathon
Demo: <YOUR_YOUTUBE_URL>
```
