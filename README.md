<div align="center">

<img src="assets/logo.png" width="112" height="112" alt="Starsift logo">

# Starsift

**Autonomous NASA TESS Star & Exoplanet Hunting Agent on Archil**

[![Archil Holiday Hackathon](https://img.shields.io/badge/Archil-Holiday%20Hackathon-0ea5e9?style=for-the-badge)](https://archil.com/holiday-hackathon)
[![Python 3.12](https://img.shields.io/badge/Python-3.11%E2%80%933.13-3776ab?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![NASA TESS](https://img.shields.io/badge/Data-NASA%20TESS%20MAST-fbbf24?style=for-the-badge)](https://mast.stsci.edu/)
[![License: MIT](https://img.shields.io/badge/License-MIT-34d399?style=for-the-badge)](LICENSE)

*Hunts **any** NASA TESS sector or TIC star across air-gapped, copy-on-write forked **Archil Firecracker sandboxes** — recovering exoplanets to **0.006% period accuracy** and flagging uncataloged variables & binaries in seconds.*

</div>

---

<p align="center">
  <img src="assets/sector103_tic_206584800.png" alt="Real NASA TESS Sector 103 Exoplanet Recovery — TIC 206584800" width="96%">
  <br>
  <sub><em>Live Archil run on brand-new NASA TESS Sector 103 photometry (14,659 cadences): blindly recovered <strong>TIC 206584800</strong> (TOI 7935.01) at <code>P = 1.0975 d</code> (0.027% accuracy), <code>SDE = 11.15</code>, passing 3/3 detrending stability &amp; air-gapped AI bootstrap verification (<code>U-shaped/planetary</code>).</em></sub>
</p>

---

## Why Archil? (Measured Live on `aws-us-east-1`)

Astronomy pipelines need heavy scientific stacks (`astropy`, `scipy`, `matplotlib`), durable shared storage for light curves & plots, and isolated parallel compute for untrusted AI-generated verification code. **Starsift** maps each bottleneck directly onto Archil:

| Metric | Live Measurement (`hunt-171a619a` · `dsk-000000000029046e`) |
|---|---|
| **Base Sandbox Cold Setup** (`python:3.12-slim` + astronomy stack + firewall + checkpoint) | **`17.8 s`** |
| **Copy-on-Write Firecracker Fork Latency** (6 live forks: 3 workers + 3 deep-dives) | **`1,230 – 1,964 ms`** *(avg **`1,626 ms`**)* |
| **Fork Speedup vs. Cold Boot** | **`10.9× faster`** |
| **Sandbox Egress Firewall During Analysis** | **`offline-deny-all`** *(air-gapped KVM)* |
| **Persisted Observatory Catalog** *(verified via serverless `disk.exec`)* | **`28` star dossiers** + plots + `catalog.db` |

### Archil Primitives Used

| Archil Feature | How Starsift Uses It |
|---|---|
| **Persistent Archil Disk** (`client.disks.create` / S3 Object API) | Shared `starsift-observatory` POSIX filesystem storing cached NASA TESS `.npz` light curves (instant cache hits across runs), worker modules, Markdown dossiers, `NOTEBOOK.md`, `catalog.db` (SQLite), and 4-panel PNG plots. |
| **Firecracker Base Sandbox** (`client.sandboxes.create` + `SandboxMountSpec`) | Boots one `python:3.12-slim` microVM with the Archil disk mounted at `/mnt/observatory` and installs `astropy`, `scipy`, `numpy`, and `matplotlib` **once** onto the persistent root disk. |
| **Dynamic Egress Firewall** (`SandboxNetwork` / `update_network`) | Allowlists NASA MAST & PyPI during provisioning, then locks down egress to **`default: "deny"`** before running analysis workers (with automatic fallback to Archil's managed allowlist on Free plans). |
| **Copy-on-Write Sandbox Forking** (`sandbox.stop` → `sandbox.fork`) | Checkpoints the prepared base sandbox and forks parallel Firecracker worker microVMs in `~1.6s` — zero `pip install` wait per star. |
| **Specialist Deep-Dive & Air-Gapped AI Code** (`sandbox.fork`) | For every vetted transit with `SDE >= 6.0`, forks a specialist air-gapped sandbox to run a 3-window detrending stability grid, mask the primary transit to hunt for a **2nd planet**, and **generate + execute a custom Python bootstrap uncertainty & V-shape script** (`verify_candidate.py`). |
| **Serverless `disk.exec`, Parallel `disk.grep`, & `disk.share`** | Verifies catalog counts serverlessly via `disk.exec`, searches all dossiers with `disk.grep` (`starsift search`), and generates presigned plot URLs via `disk.share()` in Mission Control. |

---

## Architecture

```mermaid
flowchart TD
    A["Starsift Agent Orchestrator"] --> B["Persistent Archil Disk (starsift-observatory)"]
    A --> C["NASA MAST TESS API (Any Sector / Multi-Sector Stitch)"]
    C --> B
    A --> D["Base Firecracker Sandbox (astropy + scipy + matplotlib)"]
    D --> E["Dynamic Firewall Lockdown (offline-deny-all)"]
    E --> F["Stop & Checkpoint Root Disk (17.8s once)"]
    F --> G1["Fork 1 (~1.4s): Star A"]
    F --> G2["Fork 2 (~1.9s): Star B"]
    F --> G3["Fork 3 (~1.9s): Star C"]
    G1 & G2 & G3 --> B
    G2 -- "SDE >= 6.0!" --> H["Specialist Air-Gapped Fork (Detrend Grid + 2nd Planet + AI Script)"]
    H --> B
    B --> I["Serverless disk.exec + Parallel disk.grep + disk.share"]
    B --> J["Mission Control Dashboard (FastAPI)"]
```

---

## Real NASA TESS Discoveries & Uncataloged Hits

Starsift is **not sector-specific** — it scans **any TESS sector (`1`–`104+`)** or **any TIC ID**, automatically stitching multiple sectors per star and cross-matching hits against **NASA Exoplanet Archive (TOI)** and **CDS SIMBAD**.

| Target | TESS Data | Starsift Two-Stage BLS | Air-Gapped AI Bootstrap Script | Catalog Cross-Match |
|---|---|---|---|---|
| **TIC 206584800** *(TOI 7935.01)* | Sector 103 (`14,659` pts) | `P = 1.0975 d`, `2,466 ppm`, **`SDE = 11.15`**, **PASS** | `2,744.5 ± 155.3 ppm`, ratio `1.13` (**U-shaped**) | Matches NASA ExoFOP `1.0972 d` (**0.027%**) |
| **TIC 176193144** *(TOI 7934.01)* | Sector 103 (`14,900` pts) | `P = 2.7060 d`, `4,986 ppm`, **`SDE = 7.84`**, **PASS** | `6,286.4 ± 189.1 ppm`, ratio `1.08` (**U-shaped**) | Matches NASA ExoFOP `2.7066 d` (**0.022%**) |
| **Pi Mensae c** *(TIC 261136679)* | Sector 1 (`18,264` pts) | `P = 6.2675 d`, `194 ppm`, **`SDE = 7.98`**, **PASS** | `276.5 ± 5.8 ppm`, ratio `1.02` (**U-shaped**) | Matches published `6.2679 d` (**0.006%**) |
| **TIC 14939457** | 2 sectors (`33,854` pts) | `P = 0.7573 d`, **`SDE = 11.83`**, `Sec SNR = 43.4` | — | **Uncataloged** *(not in TOI / SIMBAD)* |
| **TIC 17528840** | 2 sectors (`32,095` pts) | `P = 0.4236 d`, **`SDE = 12.55`** across `350 d` | — | **Uncataloged** *(not in TOI / SIMBAD)* |
| **TIC 15639897** | Sectors 103+104 (`31,819` pts) | `P = 0.6383 d`, **`SDE = 6.54`**, `Sec SNR = 26.1` | — | **Uncataloged** *(not in TOI / SIMBAD)* |

### Diagnostic Plot Gallery (Generated Inside Archil Firecracker Forks)

| Pi Mensae c *(Super-Earth, 194 ppm)* | TIC 176193144 *(Sector 103 Hot Jupiter)* |
| :---: | :---: |
| ![Pi Mensae c](assets/pi_mensae_diagnostic.png) | ![TIC 176193144](assets/sector103_tic_176193144.png) |
| **TIC 14939457** *(Uncataloged Binary / Variable, 1,100d baseline)* | **TIC 17528840** *(Uncataloged 10.17h Periodic Star)* |
| ![TIC 14939457](assets/sweep_tic_14939457.png) | ![TIC 17528840](assets/sweep_tic_17528840.png) |

---

## Quickstart

### Prerequisites
- Python 3.11–3.13 and [`uv`](https://docs.astral.sh/uv/)
- An Archil API key (claim $100 in Holiday Hackathon credits at [console.archil.com/redeem?code=HOLIDAYHACK](https://console.archil.com/redeem?code=HOLIDAYHACK))

### 1. Install
```bash
git clone https://github.com/frogscooper/archil-hackathon.git
cd archil-hackathon
uv sync --python 3.12
```

### 2. Configure Archil *(+ Optional LLM)*
```bash
export ARCHIL_API_KEY="key-your-archil-key"
export ARCHIL_REGION="aws-us-east-1"

# Optional: set any one LLM key for AI-authored vetting notes & verification scripts.
# If omitted, Starsift uses its built-in deterministic Astrophysicist Autopilot.
# export ANTHROPIC_API_KEY="sk-ant-..."
# export OPENAI_API_KEY="sk-..."
# export GEMINI_API_KEY="AIza..."
# export OPENROUTER_API_KEY="sk-or-..."
```

### 3. Hunt Exoplanets or Sweep Any TESS Sector on Archil
```bash
# Hunt curated real NASA TESS targets across 3 parallel forked Archil sandboxes
uv run starsift hunt --limit 4 --forks 3

# Hunt ANY specific TESS Input Catalog (TIC) stars
uv run starsift hunt --tic 206584800 --tic 176193144 --tic 261136679 --forks 3

# Sweep ANY TESS sector for UNLISTED stars (excludes known TOIs, stitches multi-sector data, cross-matches SIMBAD!)
uv run starsift sweep --sector 103 --count 20 --forks 4 --sectors 2
```

### 4. Launch Mission Control & Search the Archil Disk
```bash
uv run starsift dashboard        # Open http://127.0.0.1:8080
uv run starsift search "U-shaped" # Parallel Archil disk.grep across all dossiers
uv run starsift status           # Summary of latest hunt & persisted files
```

### Local Dry-Run Mode *(No Archil Key Required)*
```bash
uv run starsift hunt --local --limit 2
uv run starsift dashboard --local
# Add --synthetic for fully offline deterministic photometry
```

---

<details>
<summary><strong>Astrophysics Pipeline &amp; Vetting Details</strong></summary>

For each TESS target, Starsift executes inside an isolated Firecracker fork:
1. **Multi-Sector Photometry Ingestion**: Queries NASA MAST, downloads up to `N` 2-minute SPOC `_lc.fits` sectors, filters `QUALITY == 0`, normalizes `PDCSAP_FLUX`, and stitches sectors chronologically.
2. **Detrending & Flare Clipping**: Removes slow stellar variability via Savitzky-Golay filtering, counts rapid-rise flares (`> 5σ`), and clips positive flare spikes before transit search.
3. **Two-Stage High-Resolution BLS**: Runs a broad `astropy.timeseries.BoxLeastSquares` scan (`0.4–15 d`) followed by a `±2.5%` fine-grid peak zoom to lock onto exact orbital periods, transit depth (ppm), estimated planet radius ($R_p = R_\star\sqrt{\delta}$), SNR, and `SDE`.
4. **Stellar Variability (Lomb-Scargle)**: Measures rotational/pulsational periodicity and rejects smooth sinusoidal modulation masquerading as wide transits.
5. **Automated False-Positive Vetting**: Odd-vs-even transit depth test, secondary eclipse check at phase `0.5`, dual-detrending stability check (Savitzky-Golay vs. rolling median), and companion radius ceiling (`> 24 R⊕`).
6. **Specialist Deep-Dive Fork + Air-Gapped AI Script**: Re-runs BLS across 3 detrending windows, masks primary transits to search for a 2nd planet, executes a custom 300-draw bootstrap uncertainty & V-shape script inside the air-gapped fork, and cross-matches against NASA TOI & CDS SIMBAD.

</details>

<details>
<summary><strong>Development &amp; Tests</strong></summary>

```bash
uv sync --python 3.12 --extra dev
uv run ruff check src tests
uv run pytest -v
```

See [DEMO_SCRIPT.md](DEMO_SCRIPT.md) for the 90-second YouTube walkthrough and X submission template.

</details>
