"""Domain models for Starsift TESS star and exoplanet hunting."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class StellarDisposition(StrEnum):
    EXOPLANET_CANDIDATE = "EXOPLANET_CANDIDATE"
    CONFIRMED_EXOPLANET_MATCH = "CONFIRMED_EXOPLANET_MATCH"
    ECLIPSING_BINARY = "ECLIPSING_BINARY"
    FLARE_STAR = "FLARE_STAR"
    ROTATING_VARIABLE = "ROTATING_VARIABLE"
    QUIET_STAR = "QUIET_STAR"
    ANALYSIS_FAILED = "ANALYSIS_FAILED"


class StarTarget(BaseModel):
    """A TESS Input Catalog (TIC) star target to investigate."""

    tic_id: int
    name: str
    ra: float | None = None
    dec: float | None = None
    tmag: float | None = Field(default=None, description="TESS magnitude")
    stellar_radius_rsun: float = Field(default=1.0, description="Stellar radius in solar radii")
    stellar_teff_k: float | None = Field(default=None, description="Effective temperature (K)")
    sector: int | None = None
    known_note: str = ""


class TransitSignal(BaseModel):
    """Top Box Least Squares (BLS) transit signal parameters."""

    period_days: float
    t0_btjd: float
    duration_hours: float
    depth_ppm: float
    sde: float = Field(description="Signal Detection Efficiency")
    snr: float = Field(description="Estimated transit signal-to-noise ratio")
    num_transits: int
    planet_radius_rearth: float


class VettingMetrics(BaseModel):
    """Automated exoplanet vetting diagnostics."""

    odd_depth_ppm: float
    even_depth_ppm: float
    odd_even_sigma: float = Field(description="Significance of odd/even depth mismatch")
    secondary_depth_ppm: float
    secondary_snr: float
    detrend_period_agreement: bool = Field(
        description="Whether alternative detrending recovers the same orbital period"
    )
    alt_period_days: float | None = None
    lomb_scargle_period_days: float | None = None
    lomb_scargle_power: float = 0.0
    flare_count: int = 0
    max_flare_sigma: float = 0.0
    passed_vetting: bool = False
    vetting_flags: list[str] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    """Complete astrophysics analysis output for one TESS star."""

    target: StarTarget
    data_source: str = Field(description="e.g. 'MAST-TESS-SPOC' or 'synthetic'")
    sector_used: int | None = None
    num_points: int = 0
    time_span_days: float = 0.0
    cadence_seconds: float = 120.0
    flux_scatter_ppm: float = 0.0
    transit: TransitSignal | None = None
    vetting: VettingMetrics | None = None
    disposition: StellarDisposition = StellarDisposition.QUIET_STAR
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    agent_summary: str = ""
    plot_path: str | None = None
    dossier_path: str | None = None
    sandbox_id: str | None = None
    forked_from: str | None = None
    deep_dive_notes: str = ""
    custom_script_path: str | None = None
    custom_script_output: str = ""
    analyzed_at: str = Field(default_factory=utc_now_iso)
    error: str | None = None


class SandboxRecord(BaseModel):
    """Tracks an Archil (or local) sandbox lifecycle event for Mission Control."""

    sandbox_id: str
    name: str
    role: str = Field(description="base | worker | deep-dive | dashboard")
    status: str
    parent_id: str | None = None
    firewall_mode: str = "managed-or-custom"
    target_tic: int | None = None
    exposed_url: str | None = None
    provision_ms: float | None = Field(
        default=None, description="Time to create/provision or fork this sandbox in ms"
    )
    created_at: str = Field(default_factory=utc_now_iso)


class HuntEvent(BaseModel):
    """Structured event logged during an autonomous hunt."""

    timestamp: str = Field(default_factory=utc_now_iso)
    phase: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class HuntReport(BaseModel):
    """Persistent summary of a Starsift hunting session."""

    session_id: str
    backend: str = Field(description="'archil' or 'local'")
    disk_id: str
    disk_name: str
    region: str = "aws-us-east-1"
    llm_provider: str = "autopilot"
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str | None = None
    sandboxes: list[SandboxRecord] = Field(default_factory=list)
    results: list[AnalysisResult] = Field(default_factory=list)
    events: list[HuntEvent] = Field(default_factory=list)
    base_setup_seconds: float | None = None
    avg_fork_ms: float | None = None
    fork_speedup_x: float | None = None
    dashboard_url: str | None = None
