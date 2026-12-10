"""Comprehensive test suite for Starsift (astrophysics, agent forking, dashboard, Archil backend)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from starsift.agent import StarsiftAgent
from starsift.analysis import analyze_lightcurve
from starsift.dashboard import create_dashboard_app
from starsift.models import StarTarget, StellarDisposition
from starsift.sandbox import ArchilObservatoryBackend, LocalObservatoryBackend
from starsift.tess import LightCurveData, generate_synthetic_lightcurve


def test_exoplanet_detection_and_vetting() -> None:
    target = StarTarget(tic_id=900001, name="Synthetic Planet Host", stellar_radius_rsun=1.0)
    lc = generate_synthetic_lightcurve(target.tic_id, scenario="exoplanet")
    result, png_bytes = analyze_lightcurve(target, lc)

    assert result.disposition == StellarDisposition.EXOPLANET_CANDIDATE
    assert result.transit is not None
    assert abs(result.transit.period_days - 3.421) < 0.03
    assert result.transit.sde >= 6.0
    assert result.vetting is not None
    assert result.vetting.passed_vetting is True
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


def test_eclipsing_binary_rejected_as_eb() -> None:
    target = StarTarget(tic_id=900002, name="Synthetic EB", stellar_radius_rsun=1.1)
    lc = generate_synthetic_lightcurve(target.tic_id, scenario="eclipsing_binary")
    result, _ = analyze_lightcurve(target, lc)

    assert result.disposition == StellarDisposition.ECLIPSING_BINARY
    assert result.vetting is not None
    assert result.vetting.passed_vetting is False
    assert any("SECONDARY_ECLIPSE" in f or "LARGE_COMPANION" in f for f in result.vetting.vetting_flags)


def test_flare_star_detection() -> None:
    target = StarTarget(tic_id=900003, name="Synthetic Flare Star", stellar_radius_rsun=0.5)
    lc = generate_synthetic_lightcurve(target.tic_id, scenario="flare_star")
    result, _ = analyze_lightcurve(target, lc)

    assert result.disposition == StellarDisposition.FLARE_STAR
    assert result.vetting is not None
    assert result.vetting.flare_count >= 3


def test_lightcurve_npz_roundtrip() -> None:
    lc = generate_synthetic_lightcurve(123456, scenario="quiet_star")
    blob = lc.to_npz_bytes()
    restored = LightCurveData.from_npz_bytes(blob)
    assert restored.tic_id == 123456
    assert len(restored.time) == len(lc.time)
    assert restored.data_source == "synthetic-quiet_star"


def test_end_to_end_agent_hunt_and_dashboard(tmp_path: Path) -> None:
    backend = LocalObservatoryBackend(root_dir=tmp_path / "obs", disk_name="test-observatory")
    agent = StarsiftAgent(
        backend,
        llm_provider="autopilot",
        max_parallel_forks=2,
        use_synthetic=True,
    )
    report = agent.hunt(limit=3)

    assert len(report.results) == 3
    assert backend.exists("latest_hunt.json")
    assert backend.exists("NOTEBOOK.md")
    assert backend.exists("catalog.db")

    # Verify at least one exoplanet triggered a specialist deep-dive fork
    planet_results = [
        r
        for r in report.results
        if r.disposition
        in (StellarDisposition.EXOPLANET_CANDIDATE, StellarDisposition.CONFIRMED_EXOPLANET_MATCH)
    ]
    assert len(planet_results) >= 1
    assert "Detrending stability" in planet_results[0].deep_dive_notes
    assert planet_results[0].custom_script_path is not None
    assert "bootstrap_depth_ppm" in planet_results[0].custom_script_output
    assert report.base_setup_seconds is not None
    assert report.avg_fork_ms is not None

    # Verify SQLite catalog persisted cleanly
    db_path = tmp_path / "obs" / "catalog.db"
    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM discoveries").fetchone()[0]
    conn.close()
    assert count == 3

    # Verify Mission Control FastAPI endpoints
    app = create_dashboard_app(backend)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    rep = client.get("/api/report")
    assert rep.status_code == 200
    assert rep.json()["session_id"] == report.session_id

    tic_id = report.results[0].target.tic_id
    plot_resp = client.get(f"/api/plot/{tic_id}")
    assert plot_resp.status_code == 200
    assert plot_resp.headers["content-type"] == "image/png"

    share_resp = client.get(f"/api/share/{tic_id}")
    assert share_resp.status_code == 200
    assert share_resp.json()["url"] is not None

    dossier_resp = client.get(f"/api/dossier/{tic_id}")
    assert dossier_resp.status_code == 200
    assert f"TIC {tic_id}" in dossier_resp.json()["markdown"]

    grep_resp = client.get("/api/grep?q=EXOPLANET")
    assert grep_resp.status_code == 200
    assert len(grep_resp.json()["matches"]) >= 1


def test_archil_backend_fork_and_firewall_fallback() -> None:
    """Verify ArchilObservatoryBackend calls the exact Archil SDK methods and handles Free-plan 403."""
    from archil import ArchilApiError

    with patch("starsift.sandbox.Archil") as mock_archil_cls:
        mock_client = MagicMock()
        mock_archil_cls.return_value = mock_client

        mock_disk = MagicMock()
        mock_disk.id = "dsk-test123"
        mock_disk.name = "starsift-observatory"
        mock_client.disks.list.return_value = [mock_disk]

        mock_base = MagicMock()
        mock_base.id = "sbx-base1"
        mock_base.status = "running"

        mock_stopped = MagicMock()
        mock_stopped.id = "sbx-base1"
        mock_stopped.status = "stopped"
        mock_base.stop.return_value = mock_stopped

        mock_fork = MagicMock()
        mock_fork.id = "sbx-fork1"
        mock_fork.status = "running"
        mock_stopped.fork.return_value = mock_fork

        # Simulate Free-plan 403 on custom firewall, then success on managed allowlist
        err_403 = ArchilApiError(
            "sandbox_network_plan_required", status=403, code="sandbox_network_plan_required"
        )
        mock_client.sandboxes.create.side_effect = [err_403, mock_base]

        backend = ArchilObservatoryBackend(api_key="key-test", region="aws-us-east-1")
        disk_id = backend.ensure_disk("starsift-observatory")
        assert disk_id == "dsk-test123"

        base = backend.create_base_sandbox("base", allow_network_hosts=["mast.stsci.edu"])
        assert base.sandbox_id == "sbx-base1"
        assert base.firewall_mode == "managed-free-allowlist"

        child = backend.fork_sandbox(base, "worker-1")
        assert child.sandbox_id == "sbx-fork1"
        assert child.parent_id == "sbx-base1"
        mock_base.stop.assert_called_once_with(wait=True)
        mock_stopped.fork.assert_called_once()
