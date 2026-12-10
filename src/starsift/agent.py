"""Autonomous Starsift Exoplanet & Star Hunting Agent orchestrated on Archil.

Lifecycle:
  1. Ensure persistent Archil Disk (`starsift-observatory`)
  2. Stage starsift worker package + target TESS light curves (real MAST or synthetic)
  3. Boot Base Firecracker Sandbox with Archil disk mounted & egress firewall
  4. Install astronomy stack once on the persistent root disk, then lock down firewall
  5. Stop base sandbox and FORK N parallel worker sandboxes (copy-on-write!)
  6. Run parallel BLS + Lomb-Scargle + vetting + 4-panel plotting across forked sandboxes
  7. For high-SDE transit candidates (SDE >= 6.0), FORK specialist deep-dive sandboxes
     (multi-window detrending stability + masked 2nd-planet search!)
  8. Synthesize scientific dossiers (LLM or Autopilot), SQLite catalog, and Research Notebook
  9. Run serverless `disk.exec` catalog verification & pause observatory sandbox for $0 idle cost
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from starsift.llm import AstrophysicistBrain
from starsift.models import (
    AnalysisResult,
    HuntEvent,
    HuntReport,
    SandboxRecord,
    StarTarget,
    StellarDisposition,
    utc_now_iso,
)
from starsift.sandbox import (
    MOUNT_PATH,
    TESS_DATA_ALLOWLIST,
    ObservatoryBackend,
    SandboxHandle,
)
from starsift.tess import (
    CURATED_TESS_TARGETS,
    LightCurveData,
    crossmatch_star_catalogs,
    fetch_tess_lightcurve_from_mast,
    generate_synthetic_lightcurve,
    lookup_tic_metadata,
)

EventCallback = Callable[[HuntEvent], None]

PACKAGE_FILES = [
    "__init__.py",
    "models.py",
    "tess.py",
    "analysis.py",
    "worker_script.py",
]


class StarsiftAgent:
    """Autonomous exoplanet & star hunting orchestrator."""

    def __init__(
        self,
        backend: ObservatoryBackend,
        *,
        llm_provider: str | None = None,
        max_parallel_forks: int = 3,
        max_sectors: int = 2,
        use_synthetic: bool = False,
        allow_synthetic_fallback: bool = True,
        on_event: EventCallback | None = None,
    ) -> None:
        self.backend = backend
        self.brain = AstrophysicistBrain(preferred_provider=llm_provider)
        self.max_parallel_forks = max(1, max_parallel_forks)
        self.max_sectors = max(1, max_sectors)
        self.use_synthetic = use_synthetic
        self.allow_synthetic_fallback = allow_synthetic_fallback
        self.on_event = on_event

        self.session_id = f"hunt-{uuid.uuid4().hex[:8]}"
        self.report = HuntReport(
            session_id=self.session_id,
            backend=backend.backend_name,
            disk_id="",
            disk_name=backend.disk_name,
            region=backend.region,
            llm_provider=self.brain.provider,
        )

    def _emit(self, phase: str, message: str, **details: object) -> None:
        ev = HuntEvent(phase=phase, message=message, details=dict(details))
        self.report.events.append(ev)
        if self.on_event:
            self.on_event(ev)

    def _record_sandbox(
        self,
        handle: SandboxHandle,
        target_tic: int | None = None,
        provision_ms: float | None = None,
    ) -> None:
        for rec in self.report.sandboxes:
            if rec.sandbox_id == handle.sandbox_id:
                rec.status = handle.status
                rec.firewall_mode = handle.firewall_mode
                rec.exposed_url = handle.exposed_url
                if target_tic is not None:
                    rec.target_tic = target_tic
                if provision_ms is not None:
                    rec.provision_ms = round(provision_ms, 1)
                return
        self.report.sandboxes.append(
            SandboxRecord(
                sandbox_id=handle.sandbox_id,
                name=handle.name,
                role=handle.role,
                status=handle.status,
                parent_id=handle.parent_id,
                firewall_mode=handle.firewall_mode,
                target_tic=target_tic,
                exposed_url=handle.exposed_url,
                provision_ms=round(provision_ms, 1) if provision_ms is not None else None,
            )
        )

    def resolve_targets(self, tic_ids: list[int] | None, limit: int = 4) -> list[StarTarget]:
        if not tic_ids:
            return [t.model_copy() for t in CURATED_TESS_TARGETS[:limit]]
        return [lookup_tic_metadata(tid) for tid in tic_ids]

    def _stage_worker_package(self) -> None:
        """Upload the starsift analysis modules onto the persistent Archil disk."""
        pkg_dir = Path(__file__).resolve().parent
        for fname in PACKAGE_FILES:
            content = (pkg_dir / fname).read_bytes()
            self.backend.put_bytes(f"code/starsift/{fname}", content, content_type="text/x-python")
        self._emit("stage", f"Staged {len(PACKAGE_FILES)} worker modules onto Archil disk")

    def _stage_lightcurves(self, targets: list[StarTarget]) -> list[StarTarget]:
        """Download (or load cached) TESS light curves onto the persistent Archil disk."""
        staged: list[StarTarget] = []
        synthetic_scenarios = ["exoplanet", "eclipsing_binary", "flare_star", "quiet_star"]

        for idx, target in enumerate(targets):
            self.backend.put_bytes(
                f"targets/tic_{target.tic_id}.json",
                target.model_dump_json(indent=2).encode("utf-8"),
                content_type="application/json",
            )
            lc_key = f"lightcurves/tic_{target.tic_id}.npz"
            if self.backend.exists(lc_key) and not self.use_synthetic:
                self._emit(
                    "ingest",
                    f"Cache hit on Archil disk for {target.name} (TIC {target.tic_id})",
                    tic_id=target.tic_id,
                )
                staged.append(target)
                continue

            lc: LightCurveData | None = None
            if self.use_synthetic:
                scenario = synthetic_scenarios[idx % len(synthetic_scenarios)]
                lc = generate_synthetic_lightcurve(target.tic_id, scenario=scenario)
                self._emit(
                    "ingest",
                    f"Generated synthetic TESS light curve ({scenario}) for {target.name} (TIC {target.tic_id})",
                    tic_id=target.tic_id,
                )
            else:
                self._emit(
                    "ingest",
                    f"Fetching real 2-min TESS SPOC FITS from NASA MAST for {target.name} (TIC {target.tic_id})...",
                    tic_id=target.tic_id,
                )
                try:
                    lc = fetch_tess_lightcurve_from_mast(
                        target.tic_id,
                        preferred_sector=target.sector,
                        max_sectors=self.max_sectors,
                    )
                    self._emit(
                        "ingest",
                        f"Cached {len(lc.time):,} TESS cadences ({lc.data_source}, Sector {lc.sector}) for {target.name} onto Archil disk",
                        tic_id=target.tic_id,
                        sector=lc.sector,
                        points=len(lc.time),
                    )
                except Exception as exc:
                    if not self.allow_synthetic_fallback:
                        self._emit(
                            "ingest",
                            f"Skipping TIC {target.tic_id} (no real TESS SPOC _lc.fits on MAST: {exc})",
                            tic_id=target.tic_id,
                        )
                        continue
                    self._emit(
                        "ingest",
                        f"MAST fetch failed for TIC {target.tic_id} ({exc}); falling back to synthetic photometry",
                        tic_id=target.tic_id,
                    )
                    lc = generate_synthetic_lightcurve(
                        target.tic_id, scenario=synthetic_scenarios[idx % len(synthetic_scenarios)]
                    )

            self.backend.put_bytes(lc_key, lc.to_npz_bytes(), content_type="application/octet-stream")
            staged.append(target)

        return staged

    def _prepare_base_sandbox(self) -> SandboxHandle:
        """Create and provision the base Firecracker sandbox with the astronomy stack."""
        t0 = time.perf_counter()
        base_name = f"starsift-base-{self.session_id[-4:]}"
        self._emit(
            "provision",
            f"Creating base Firecracker sandbox '{base_name}' with Archil disk mounted at {MOUNT_PATH}",
        )
        base = self.backend.create_base_sandbox(
            name=base_name,
            base_image="python:3.12-slim",
            vcpu_count=2,
            mem_size_mib=2048,
            allow_network_hosts=TESS_DATA_ALLOWLIST,
        )
        self._record_sandbox(base)

        if self.backend.backend_name == "archil":
            self._emit(
                "provision",
                "Installing astronomy stack (numpy, scipy, astropy, matplotlib, pydantic, httpx) on persistent root disk...",
            )
            install_cmd = (
                "python3 -m pip install --quiet --no-cache-dir "
                "numpy scipy astropy matplotlib pydantic httpx"
            )
            res = self.backend.exec_in_sandbox(base, install_cmd, timeout=300)
            if res.exit_code != 0:
                raise RuntimeError(f"Base sandbox astronomy install failed: {res.stderr[:500]}")

        # Dynamic firewall lockdown: cut off all internet access before running analysis workers!
        fw_mode = self.backend.lockdown_network(base, allow_hosts=None)
        self._record_sandbox(base)
        self._emit(
            "security",
            f"Base sandbox firewall updated to '{fw_mode}' (air-gapped for untrusted analysis)",
            sandbox_id=base.sandbox_id,
        )

        # Stop base sandbox so Archil checkpoints its root disk for millisecond copy-on-write forks
        self.backend.stop_sandbox(base)
        setup_s = time.perf_counter() - t0
        self.report.base_setup_seconds = round(setup_s, 2)
        self._record_sandbox(base, provision_ms=setup_s * 1000.0)
        self._emit(
            "checkpoint",
            f"Stopped & checkpointed base sandbox {base.sandbox_id} in {setup_s:.1f}s — ready for copy-on-write forking",
            sandbox_id=base.sandbox_id,
            setup_seconds=round(setup_s, 2),
        )
        return base

    def _python_bin(self) -> str:
        return "python3" if self.backend.backend_name == "archil" else sys.executable

    def _run_target_in_fork(
        self,
        base: SandboxHandle,
        target: StarTarget,
        cleanup_forks: bool = True,
    ) -> AnalysisResult:
        fork_name = f"starsift-tic-{target.tic_id}"
        t_fork = time.perf_counter()
        worker = self.backend.fork_sandbox(
            base,
            name=fork_name,
            role="worker",
            labels={"tic_id": str(target.tic_id)},
        )
        fork_ms = (time.perf_counter() - t_fork) * 1000.0
        self._record_sandbox(worker, target_tic=target.tic_id, provision_ms=fork_ms)
        self._emit(
            "fork",
            f"Forked Firecracker worker '{fork_name}' ({worker.sandbox_id}) in {fork_ms:.0f} ms from base {base.sandbox_id}",
            sandbox_id=worker.sandbox_id,
            tic_id=target.tic_id,
            fork_ms=round(fork_ms, 1),
        )

        obs_path = self.backend.mount_path
        py = self._python_bin()
        cmd = (
            f"PYTHONPATH={obs_path}/code {py} -m starsift.worker_script "
            f"--observatory {obs_path} --tic {target.tic_id}"
        )

        try:
            out = self.backend.exec_in_sandbox(worker, cmd, timeout=240)
            if out.exit_code != 0:
                return AnalysisResult(
                    target=target,
                    data_source="error",
                    disposition=StellarDisposition.ANALYSIS_FAILED,
                    sandbox_id=worker.sandbox_id,
                    forked_from=base.sandbox_id,
                    error=(out.stderr or out.stdout)[:400],
                )
            raw_json = self.backend.get_bytes(f"results/tic_{target.tic_id}/result.json")
            result = AnalysisResult.model_validate_json(raw_json.decode("utf-8"))
            result.sandbox_id = worker.sandbox_id
            result.forked_from = base.sandbox_id
            return result
        finally:
            if cleanup_forks:
                self.backend.delete_sandbox(worker)
                self._record_sandbox(worker, target_tic=target.tic_id)

    def _run_deep_dive_fork(
        self,
        base: SandboxHandle,
        result: AnalysisResult,
        cleanup_forks: bool = True,
    ) -> AnalysisResult:
        tic = result.target.tic_id
        fork_name = f"starsift-deepdive-{tic}"
        t_fork = time.perf_counter()
        specialist = self.backend.fork_sandbox(
            base,
            name=fork_name,
            role="deep-dive",
            labels={"tic_id": str(tic), "stage": "deep-dive"},
        )
        fork_ms = (time.perf_counter() - t_fork) * 1000.0
        self._record_sandbox(specialist, target_tic=tic, provision_ms=fork_ms)
        self._emit(
            "deep-dive",
            f"Promising transit on {result.target.name} (SDE={result.transit.sde if result.transit else 0})! "
            f"Forked specialist sandbox '{fork_name}' in {fork_ms:.0f} ms for detrending grid, 2nd-planet search & AI script",
            sandbox_id=specialist.sandbox_id,
            tic_id=tic,
            fork_ms=round(fork_ms, 1),
        )
        obs_path = self.backend.mount_path
        py = self._python_bin()
        cmd = (
            f"PYTHONPATH={obs_path}/code {py} -m starsift.worker_script "
            f"--observatory {obs_path} --tic {tic} --deep-dive"
        )
        try:
            out = self.backend.exec_in_sandbox(specialist, cmd, timeout=240)
            if out.exit_code == 0 and self.backend.exists(f"results/tic_{tic}/deep_dive.json"):
                dd = json.loads(
                    self.backend.get_bytes(f"results/tic_{tic}/deep_dive.json").decode("utf-8")
                )
                result.deep_dive_notes = str(dd.get("summary", ""))

            # Generate and execute a custom verification script inside the air-gapped fork!
            script_src = self.brain.generate_followup_script(result, obs_path)
            script_key = f"results/tic_{tic}/verify_candidate.py"
            self.backend.put_bytes(
                script_key, script_src.encode("utf-8"), content_type="text/x-python"
            )
            result.custom_script_path = script_key
            v_out = self.backend.exec_in_sandbox(
                specialist, f"{py} {obs_path}/{script_key}", timeout=60
            )
            if v_out.exit_code == 0 and v_out.stdout.strip():
                result.custom_script_output = v_out.stdout.strip()[:500]
                self._emit(
                    "verify",
                    f"Air-gapped AI verification script on TIC {tic}: {result.custom_script_output}",
                    tic_id=tic,
                )
            return result
        finally:
            if cleanup_forks:
                self.backend.delete_sandbox(specialist)
                self._record_sandbox(specialist, target_tic=tic)

    def _write_dossier_and_catalog(self, results: list[AnalysisResult]) -> None:
        """Write individual Markdown dossiers, a master Research Notebook, and SQLite catalog."""
        notebook_lines = [
            "# Starsift Observatory Research Notebook",
            "",
            f"- **Session:** `{self.session_id}`",
            f"- **Backend:** `{self.backend.backend_name}` (Disk `{self.backend.disk_id}` / `{self.backend.disk_name}`)",
            f"- **Reasoning Engine:** `{self.brain.provider}`",
            f"- **Updated:** `{utc_now_iso()}`",
            "",
            "## Summary Table",
            "",
            "| Star | TIC ID | Disposition | Period (d) | Depth (ppm) | Rp (R⊕) | SDE | Vetted |",
            "|------|--------|-------------|------------|-------------|---------|-----|--------|",
        ]

        for r in results:
            t = r.transit
            v = r.vetting
            p_str = f"{t.period_days:.4f}" if t else "—"
            d_str = f"{t.depth_ppm:.0f}" if t else "—"
            rp_str = f"{t.planet_radius_rearth:.2f}" if t else "—"
            sde_str = f"{t.sde:.2f}" if t else "—"
            vet_str = "PASS" if (v and v.passed_vetting) else ("FAIL" if v else "—")
            notebook_lines.append(
                f"| {r.target.name} | {r.target.tic_id} | `{r.disposition.value}` | {p_str} | {d_str} | {rp_str} | {sde_str} | {vet_str} |"
            )

            # Individual star dossier (searchable with Archil `disk.grep`)
            dossier = [
                f"# {r.target.name} (TIC {r.target.tic_id})",
                "",
                f"- **Disposition:** `{r.disposition.value}` ({r.confidence*100:.0f}% confidence)",
                f"- **Data Source:** `{r.data_source}` (Sector {r.sector_used}, {r.num_points:,} points over {r.time_span_days} d)",
                f"- **Sandbox:** `{r.sandbox_id}` (forked from `{r.forked_from}`)",
                "",
                "## Astrophysicist Summary",
                "",
                r.agent_summary,
                "",
            ]
            if t:
                dossier.extend(
                    [
                        "## Transit Parameters (BLS)",
                        f"- Orbital Period: **{t.period_days:.5f} days**",
                        f"- Mid-Transit Epoch (BTJD): **{t.t0_btjd:.5f}**",
                        f"- Transit Duration: **{t.duration_hours:.2f} hours**",
                        f"- Transit Depth: **{t.depth_ppm:.1f} ppm**",
                        f"- Estimated Planet Radius: **{t.planet_radius_rearth:.2f} R⊕**",
                        f"- Signal Detection Efficiency (SDE): **{t.sde:.2f}** (SNR {t.snr:.2f}, {t.num_transits} transits)",
                        "",
                    ]
                )
            if v:
                dossier.extend(
                    [
                        "## Vetting Diagnostics",
                        f"- Odd/Even Depths: {v.odd_depth_ppm:.1f} ppm vs {v.even_depth_ppm:.1f} ppm (Δ = {v.odd_even_sigma:.2f}σ)",
                        f"- Secondary Eclipse: {v.secondary_depth_ppm:.1f} ppm (SNR = {v.secondary_snr:.2f})",
                        f"- Detrending Robustness: {'PASS' if v.detrend_period_agreement else 'DRIFT'} (alt P = {v.alt_period_days} d)",
                        f"- Lomb-Scargle Variability: P = {v.lomb_scargle_period_days} d (power = {v.lomb_scargle_power:.3f})",
                        f"- Stellar Flares Detected: {v.flare_count} (max {v.max_flare_sigma:.1f}σ)",
                        f"- Flags: {', '.join(v.vetting_flags) if v.vetting_flags else 'None (All checks passed)'}",
                        "",
                    ]
                )
            if r.deep_dive_notes:
                dossier.extend(["## Specialist Deep-Dive Fork", "", r.deep_dive_notes, ""])

            dossier_key = f"results/tic_{r.target.tic_id}/dossier.md"
            self.backend.put_bytes(
                dossier_key, "\n".join(dossier).encode("utf-8"), content_type="text/markdown"
            )
            self.backend.put_bytes(
                f"results/tic_{r.target.tic_id}/result.json",
                r.model_dump_json(indent=2).encode("utf-8"),
                content_type="application/json",
            )

        self.backend.put_bytes(
            "NOTEBOOK.md", "\n".join(notebook_lines).encode("utf-8"), content_type="text/markdown"
        )

        # Write SQLite catalog onto the persistent Archil disk
        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            conn = sqlite3.connect(tmp.name)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS discoveries (
                    tic_id INTEGER PRIMARY KEY,
                    name TEXT,
                    disposition TEXT,
                    confidence REAL,
                    period_days REAL,
                    depth_ppm REAL,
                    planet_radius_rearth REAL,
                    sde REAL,
                    passed_vetting INTEGER,
                    data_source TEXT,
                    sandbox_id TEXT,
                    summary TEXT,
                    analyzed_at TEXT
                )
                """
            )
            for r in results:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO discoveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        r.target.tic_id,
                        r.target.name,
                        r.disposition.value,
                        r.confidence,
                        r.transit.period_days if r.transit else None,
                        r.transit.depth_ppm if r.transit else None,
                        r.transit.planet_radius_rearth if r.transit else None,
                        r.transit.sde if r.transit else None,
                        1 if (r.vetting and r.vetting.passed_vetting) else 0,
                        r.data_source,
                        r.sandbox_id,
                        r.agent_summary,
                        r.analyzed_at,
                    ),
                )
            conn.commit()
            conn.close()
            self.backend.put_bytes(
                "catalog.db", Path(tmp.name).read_bytes(), content_type="application/x-sqlite3"
            )

    def hunt(
        self,
        *,
        tic_ids: list[int] | None = None,
        targets_override: list[StarTarget] | None = None,
        limit: int = 4,
        cleanup_forks: bool = True,
        pause_base_when_done: bool = True,
    ) -> HuntReport:
        """Execute a complete autonomous TESS exoplanet hunt."""
        disk_id = self.backend.ensure_disk(self.backend.disk_name)
        self.report.disk_id = disk_id
        self._emit(
            "init",
            f"Connected to Archil disk '{self.backend.disk_name}' ({disk_id}) on {self.backend.backend_name}",
            disk_id=disk_id,
        )

        targets = (
            targets_override
            if targets_override is not None
            else self.resolve_targets(tic_ids, limit=limit)
        )
        self._stage_worker_package()
        staged_targets = self._stage_lightcurves(targets)

        base = self._prepare_base_sandbox()

        # Fan-out across parallel forked Firecracker sandboxes!
        self._emit(
            "hunt",
            f"Dispatching {len(staged_targets)} TESS targets across up to {self.max_parallel_forks} parallel forked sandboxes...",
        )
        results: list[AnalysisResult] = []
        with ThreadPoolExecutor(max_workers=self.max_parallel_forks) as pool:
            futs = {
                pool.submit(self._run_target_in_fork, base, target, cleanup_forks): target
                for target in staged_targets
            }
            for fut in as_completed(futs):
                res = fut.result()
                results.append(res)
                self._emit(
                    "analyzed",
                    f"{res.target.name} (TIC {res.target.tic_id}) -> {res.disposition.value} "
                    f"(SDE={res.transit.sde if res.transit else 0:.2f})",
                    tic_id=res.target.tic_id,
                    disposition=res.disposition.value,
                )

        # Specialist deep-dive fork + SIMBAD/TOI cross-match for promising discoveries!
        enriched: list[AnalysisResult] = []
        for res in results:
            if res.transit and res.transit.sde >= 6.0 and res.disposition in (
                StellarDisposition.EXOPLANET_CANDIDATE,
                StellarDisposition.CONFIRMED_EXOPLANET_MATCH,
            ):
                res = self._run_deep_dive_fork(base, res, cleanup_forks=cleanup_forks)
            if (
                not self.use_synthetic
                and res.transit
                and res.transit.sde >= 6.0
                and res.disposition
                in (
                    StellarDisposition.EXOPLANET_CANDIDATE,
                    StellarDisposition.ECLIPSING_BINARY,
                )
            ):
                xm = crossmatch_star_catalogs(res.target.tic_id, res.target.ra, res.target.dec)
                simbad_str = (
                    f"{xm['simbad_main_id']} [{xm['simbad_otype']}]"
                    if xm["simbad_main_id"]
                    else "Not in SIMBAD"
                )
                toi_str = "IN TOI CATALOG" if xm["in_toi_catalog"] else "NOT in NASA TOI catalog"
                eb_tag = (
                    "KNOWN EB in SIMBAD"
                    if xm["is_known_eb_in_simbad"]
                    else "UNCATALOGED as EB in SIMBAD"
                )
                xm_note = f"Catalog cross-match: {toi_str}; SIMBAD: {simbad_str} ({eb_tag})."
                res.deep_dive_notes = f"{res.deep_dive_notes} {xm_note}".strip()
                self._emit("crossmatch", f"{res.target.name}: {xm_note}", tic_id=res.target.tic_id)
            res.agent_summary = self.brain.summarize_discovery(res)
            enriched.append(res)

        # Sort by SDE descending so best candidates appear first
        enriched.sort(key=lambda r: r.transit.sde if r.transit else -1.0, reverse=True)
        self.report.results = enriched

        self._write_dossier_and_catalog(enriched)

        # Serverless `disk.exec` verification against the shared Archil disk
        idx_out = self.backend.serverless_exec(
            f"ls -1 {MOUNT_PATH}/results | wc -l && head -n 5 {MOUNT_PATH}/NOTEBOOK.md"
        )
        self._emit(
            "serverless",
            f"Serverless disk.exec verified {idx_out.stdout.splitlines()[0].strip() if idx_out.stdout else 0} dossiers on Archil disk",
            exit_code=idx_out.exit_code,
        )

        # Hibernate base sandbox if requested (note: base is stopped after forking; start+pause demonstrates pause/resume)
        if pause_base_when_done and self.backend.backend_name == "local":
            self.backend.pause_sandbox(base)
            self._record_sandbox(base)
            self._emit("hibernate", f"Paused observatory sandbox {base.sandbox_id} (zero idle compute cost)")

        # Compute quantified Archil fork speedup telemetry
        fork_times = [
            s.provision_ms
            for s in self.report.sandboxes
            if s.parent_id is not None and s.provision_ms is not None and s.provision_ms > 0
        ]
        if fork_times:
            avg_ms = sum(fork_times) / len(fork_times)
            self.report.avg_fork_ms = round(avg_ms, 1)
            if self.report.base_setup_seconds and self.report.base_setup_seconds > 0:
                self.report.fork_speedup_x = round(
                    (self.report.base_setup_seconds * 1000.0) / max(avg_ms, 1.0), 1
                )

        self.report.finished_at = utc_now_iso()
        self.backend.put_bytes(
            "latest_hunt.json",
            self.report.model_dump_json(indent=2).encode("utf-8"),
            content_type="application/json",
        )
        self._emit(
            "complete",
            f"Hunt complete! Analyzed {len(enriched)} stars. Report saved to Archil disk.",
        )
        return self.report
