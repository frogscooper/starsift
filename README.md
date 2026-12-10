<img src="assets/icon.svg" width="56" height="56" alt="Starsift">

# Starsift — Autonomous TESS Star & Exoplanet Hunter on Archil

Built for the **[Archil Holiday Hackathon](https://archil.com/holiday-hackathon)** (`#ArchilHolidayHack` · `@archildata`).

**Starsift** is an autonomous astrophysics agent that downloads real 2-minute cadence **NASA TESS** space telescope light curves from MAST, fans out across **copy-on-write forked Archil Firecracker sandboxes** to run Box Least Squares (BLS) transit searches, Lomb-Scargle stellar variability analysis, and automated false-positive vetting, then forks **specialist deep-dive sandboxes** to check promising candidates for multi-planet companions — persisting every light curve, SQLite catalog, Markdown research notebook, and 4-panel diagnostic plot on a durable **Archil Disk**.

![Real NASA TESS Diagnostic Plot for Pi Mensae c](assets/pi_mensae_diagnostic.png)
*Real NASA TESS Sector 1 photometry of **Pi Mensae** (TIC 261136679) analyzed by Starsift: recovered super-Earth **Pi Mensae c** at `P = 6.2670 d` (published: `6.2679 d`), depth `193 ppm`, `SDE = 7.98`, passing all automated vetting checks.*

---

## How Starsift Uses Archil

Every Archil primitive maps directly to a real bottleneck in automated astronomy pipelines:

| Archil Feature | How Starsift Uses It |
|---|---|
| **Persistent Archil Disk** (`client.disks.create` / S3 Object API) | Stores the shared `starsift-observatory` filesystem: cached NASA MAST TESS `.npz` light curves, worker modules, per-star Markdown dossiers, `NOTEBOOK.md`, `catalog.db` (SQLite), and 4-panel PNG diagnostic plots. Survives sandbox restarts and is readable directly by Mission Control without mounting. |
| **Firecracker Base Sandbox** (`client.sandboxes.create` + `SandboxMountSpec`) | Boots a single `python:3.12-slim` microVM with the Archil disk mounted at `/mnt/observatory` and installs `astropy`, `scipy`, `numpy`, and `matplotlib` **once** onto the persistent root disk. |
| **Dynamic Egress Firewall** (`SandboxNetwork` / `update_network`) | Allows NASA MAST & PyPI during provisioning, then locks down egress to `default: "deny"` (air-gapped) before executing analysis workers. Gracefully falls back to Archil's managed allowlist on Free plans (`403 sandbox_network_plan_required`). |
| **Copy-on-Write Sandbox Forking** (`sandbox.stop` → `sandbox.fork`) | Checkpoints the prepared base sandbox and forks parallel Firecracker worker VMs in milliseconds — zero `pip install` wait per star. Each fork analyzes a different TESS star in hardware-isolated KVM. |
| **Specialist Deep-Dive & Air-Gapped AI Code** (`sandbox.fork`) | Whenever a worker finds a vetted transit with `SDE >= 6.0`, Starsift forks an extra specialist sandbox to run a 3-window detrending stability grid (`0.40d`, `0.75d`, `1.20d`), mask the primary transit to search for a **second planet**, and **generate + execute a custom Python bootstrap uncertainty & V-shape verification script** inside the air-gapped microVM. |
| **Quantified Fork Telemetry & `disk.share()`** | Measures exact base cold-setup time vs. copy-on-write fork latency (and speedup multiplier) in both the CLI and Mission Control, plus generates presigned Archil share URLs (`disk.share`) for any star's 4-panel PNG plot. |
| **Serverless Execution** (`disk.exec`) | Runs lightweight catalog & dossier verification directly against the Archil disk without booting a full sandbox. |
| **Parallel Disk Grep** (`disk.grep`) | Searches across all generated star dossiers on the Archil disk via `starsift search <pattern>` and the Mission Control web UI. |

---

## Real Live Archil Benchmarks & Discoveries (`aws-us-east-1`)

Starsift works on **any NASA TESS sector (`--sector 1` through `104+`)** and **any TIC ID**, automatically stitching multiple sectors per star to boost transit SNR.

### Measured Archil Firecracker Telemetry (Live Session `hunt-171a619a`, Disk `dsk-000000000029046e`)

| Metric | Measured Live on Archil (`aws-us-east-1`) |
|---|---|
| **Base Sandbox Cold Setup** (`python:3.12-slim` + astronomy stack + firewall + checkpoint) | **`17.8 s`** |
| **Copy-on-Write Firecracker Fork Latency** (6 live forks: 3 workers + 3 deep-dives) | **`1,230 – 1,964 ms`** (avg **`1,626 ms`**) |
| **Fork Speedup vs. Cold Boot** | **`10.9× faster`** |
| **Sandbox Egress Firewall During Analysis** | **`offline-deny-all`** (air-gapped KVM) |
| **Persisted Observatory Catalog** (verified via serverless `disk.exec`) | **`28` star dossiers** + plots + SQLite catalog |

### Real NASA TESS Recoveries & Uncataloged Hits (Verified in Air-Gapped Archil Forks)

| Target | TESS Data | Starsift Two-Stage BLS | Air-Gapped AI Bootstrap Script | Catalog Cross-Match |
|---|---|---|---|---|
| **TIC 206584800** *(TOI 7935.01)* | Sector 103 (`14,659` cadences) | `P = 1.0975 d`, `2,466 ppm`, **`SDE = 11.15`**, **PASS** (3/3 detrend) | `2,744.5 ± 155.3 ppm`, ratio `1.13` (**U-shaped/planetary**) | Matches NASA ExoFOP `1.0972 d` (**0.027% accuracy**) |
| **TIC 176193144** *(TOI 7934.01)* | Sector 103 (`14,900` cadences) | `P = 2.7060 d`, `4,986 ppm`, **`SDE = 7.84`**, **PASS** (3/3 detrend) | `6,286.4 ± 189.1 ppm`, ratio `1.08` (**U-shaped/planetary**) | Matches NASA ExoFOP `2.7066 d` (**0.022% accuracy**) |
| **Pi Mensae c** *(TIC 261136679)* | Sector 1 (`18,264` cadences) | `P = 6.2675 d`, `194 ppm`, **`SDE = 7.98`**, **PASS** (3/3 detrend) | `276.5 ± 5.8 ppm`, ratio `1.02` (**U-shaped/planetary**) | Matches published `6.2679 d` (**0.006% accuracy**) |
| **TIC 14939457** | 2 stitched sectors (`33,854` cadences) | `P = 0.7573 d`, **`SDE = 11.83`**, `Sec SNR = 43.4` | — | **Not in NASA TOI / Not in SIMBAD** (uncataloged binary/variable) |
| **TIC 17528840** | 2 stitched sectors (`32,095` cadences) | `P = 0.4236 d`, **`SDE = 12.55`** across 350 d | — | **Not in NASA TOI / Not in SIMBAD** (uncataloged periodic star) |
| **TIC 15639897** | Sectors 103+104 (`31,819` cadences) | `P = 0.6383 d`, **`SDE = 6.54`**, `Sec SNR = 26.1` | — | **Not in NASA TOI / Not in SIMBAD** (uncataloged variable/binary) |

![Real TESS Sector 103 Recovery — TIC 206584800](assets/sector103_tic_206584800.png)

---

## Architecture

```mermaid
flowchart TD
    A["Starsift Agent Orchestrator"] --> B["Persistent Archil Disk (starsift-observatory)"]
    A --> C["NASA MAST TESS API (2-min SPOC FITS)"]
    C --> B
    A --> D["Base Firecracker Sandbox (astropy + scipy + matplotlib)"]
    D --> E["Dynamic Firewall Lockdown (default: deny)"]
    E --> F["Stop & Checkpoint Root Disk"]
    F --> G1["Fork 1: TIC 100100827 (WASP-18)"]
    F --> G2["Fork 2: TIC 261136679 (Pi Mensae)"]
    F --> G3["Fork 3: TIC 307210830 (L 98-59)"]
    G1 & G2 & G3 --> B
    G2 -- "SDE >= 6.0!" --> H["Specialist Deep-Dive Fork (Detrend Grid + 2nd Planet Search)"]
    H --> B
    B --> I["Serverless disk.exec + Parallel disk.grep"]
    B --> J["Mission Control Dashboard (FastAPI)"]
```

---

## Quickstart

### Prerequisites
- Python 3.11–3.13 and [`uv`](https://docs.astral.sh/uv/)
- An Archil API key (claim $100 in hackathon credits at [console.archil.com/redeem?code=HOLIDAYHACK](https://console.archil.com/redeem?code=HOLIDAYHACK))

### 1. Install
```bash
git clone <your-repo-url>
cd archil-hackathon
uv sync --python 3.12
```

### 2. Configure Archil (and optional LLM)
```bash
export ARCHIL_API_KEY="key-your-archil-key"
export ARCHIL_REGION="aws-us-east-1"

# Optional: set any one LLM key for AI-authored astrophysics vetting notes.
# If omitted, Starsift runs with its built-in deterministic Astrophysicist Autopilot.
# export ANTHROPIC_API_KEY="sk-ant-..."
# export OPENAI_API_KEY="sk-..."
# export GEMINI_API_KEY="AIza..."
# export OPENROUTER_API_KEY="sk-or-..."
```

### 3. Run an Autonomous TESS Exoplanet Hunt or Sector Sweep on Archil
```bash
# Hunt curated real NASA TESS targets across 3 parallel forked Archil sandboxes
uv run starsift hunt --limit 4 --forks 3

# Hunt ANY specific TESS Input Catalog (TIC) stars
uv run starsift hunt --tic 206584800 --tic 176193144 --tic 261136679

# Sweep ANY TESS sector for UNLISTED stars (auto-excludes known NASA TOIs, stitches multi-sector data, cross-matches SIMBAD!)
uv run starsift sweep --sector 103 --count 20 --forks 4 --sectors 2
```

### 4. Launch Mission Control Dashboard
```bash
uv run starsift dashboard
# Open http://127.0.0.1:8080
```

### 5. Search Discovered Dossiers with Archil Parallel Grep
```bash
uv run starsift search "EXOPLANET"
uv run starsift status
```

### Local Dry-Run Mode (No Archil Key Required)
To test the full NASA MAST TESS pipeline and Mission Control locally before connecting Archil:
```bash
uv run starsift hunt --local --limit 2
uv run starsift dashboard --local
```
Add `--synthetic` for completely offline deterministic photometry (useful for CI and testing).

---

## Astrophysics Pipeline

For each TESS target, Starsift runs inside an isolated sandbox:
1. **Photometry Ingestion**: Queries NASA MAST (`Mast.Caom.Filtered` & `Mast.Catalogs.Filtered.Tic`), downloads real 2-minute SPOC `_lc.fits` files, filters `QUALITY == 0` cadences, and normalizes `PDCSAP_FLUX`.
2. **Detrending & Flare Detection**: Applies Savitzky-Golay stellar variability removal and detects rapid-rise flare excursions (`> 5σ`).
3. **Transit Search (BLS)**: Runs `astropy.timeseries.BoxLeastSquares` to measure orbital period, mid-transit epoch (`BTJD`), duration, depth (ppm), estimated planet radius ($R_p = R_\star\sqrt{\delta}$), SNR, and Signal Detection Efficiency (`SDE`).
4. **Stellar Variability (Lomb-Scargle)**: Runs `astropy.timeseries.LombScargle` to classify rotating starspot variables and pulsators.
5. **Automated False-Positive Vetting**:
   - Odd-vs-even transit depth consistency test (catches eclipsing binaries at half-period)
   - Secondary eclipse check at phase `0.5`
   - Dual-detrending period robustness check (Savitzky-Golay vs. rolling median)
   - Companion radius ceiling (`> 24 R⊕` flagged as stellar companion)
6. **Specialist Deep-Dive Fork**: Re-runs BLS across 3 detrending windows and masks primary transits to search for multi-planet systems.

---

## Development & Tests

```bash
uv sync --python 3.12 --extra dev
uv run ruff check src tests
uv run pytest -v
```

See [DEMO_SCRIPT.md](DEMO_SCRIPT.md) for the 90-second YouTube demo walkthrough and X submission template.
