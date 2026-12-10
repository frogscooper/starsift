"""Astrophysics analysis engine for TESS light curves.

Performs:
  - Dual-method detrending (Savitzky-Golay + rolling median sensitivity check)
  - Box Least Squares (BLS) exoplanet transit search via astropy.timeseries
  - Lomb-Scargle stellar variability / rotation periodogram
  - Stellar flare detection
  - Automated exoplanet vetting (SDE, SNR, odd/even transit depth, secondary eclipse,
    detrending robustness, physical planet radius estimate)
  - Publication-style 4-panel dark observatory diagnostic plots
"""

from __future__ import annotations

import io
from pathlib import Path

import matplotlib
import numpy as np
from astropy.timeseries import BoxLeastSquares, LombScargle
from scipy.ndimage import median_filter
from scipy.signal import savgol_filter

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from starsift.models import (
    AnalysisResult,
    StarTarget,
    StellarDisposition,
    TransitSignal,
    VettingMetrics,
)
from starsift.tess import LightCurveData

RSUN_IN_REARTH = 109.076


def detrend_savgol(time: np.ndarray, flux: np.ndarray, window_days: float = 0.75) -> np.ndarray:
    """Remove slow stellar variability with a Savitzky-Golay filter while preserving transits."""
    dt = float(np.nanmedian(np.diff(time))) if len(time) > 1 else 2.0 / 1440.0
    win = max(11, int(round(window_days / max(dt, 1e-5))))
    if win % 2 == 0:
        win += 1
    win = min(win, len(flux) - 1 if len(flux) % 2 == 0 else len(flux))
    if win < 5:
        return flux / np.nanmedian(flux)
    # Clip extreme positive flares and deep transits before fitting trend
    med = np.nanmedian(flux)
    mad = np.nanmedian(np.abs(flux - med)) * 1.4826 + 1e-9
    clipped = np.clip(flux, med - 3.5 * mad, med + 3.5 * mad)
    trend = savgol_filter(clipped, window_length=win, polyorder=2)
    trend = np.where(trend > 0, trend, med)
    return flux / trend


def detrend_median(time: np.ndarray, flux: np.ndarray, window_days: float = 0.65) -> np.ndarray:
    """Alternative rolling-median detrending used for vetting robustness checks."""
    dt = float(np.nanmedian(np.diff(time))) if len(time) > 1 else 2.0 / 1440.0
    win = max(9, int(round(window_days / max(dt, 1e-5))))
    if win % 2 == 0:
        win += 1
    win = min(win, len(flux))
    trend = median_filter(flux, size=win, mode="nearest")
    trend = np.where(trend > 0, trend, np.nanmedian(flux))
    return flux / trend


def detect_flares(detrended_flux: np.ndarray, sigma_threshold: float = 5.0) -> tuple[int, float]:
    """Count distinct positive-flux stellar flare events above sigma_threshold."""
    med = float(np.nanmedian(detrended_flux))
    mad = float(np.nanmedian(np.abs(detrended_flux - med)) * 1.4826)
    if mad <= 0:
        return 0, 0.0
    z = (detrended_flux - med) / mad
    max_sig = float(np.nanmax(z))
    above = z > sigma_threshold
    # Count contiguous clusters of >= 2 cadences
    flare_count = 0
    run_len = 0
    for flag in above:
        if flag:
            run_len += 1
        else:
            if run_len >= 2:
                flare_count += 1
            run_len = 0
    if run_len >= 2:
        flare_count += 1
    return flare_count, max_sig


def clip_positive_flares(detrended_flux: np.ndarray, sigma_upper: float = 4.5) -> np.ndarray:
    """Clip upward flare spikes before BLS so flares don't distort transit baselines."""
    med = float(np.nanmedian(detrended_flux))
    mad = float(np.nanmedian(np.abs(detrended_flux - med)) * 1.4826)
    if mad <= 0:
        return detrended_flux
    upper = med + sigma_upper * mad
    return np.where(detrended_flux > upper, med, detrended_flux)


def run_bls_search(
    time: np.ndarray,
    detrended_flux: np.ndarray,
    flux_err: np.ndarray,
    *,
    min_period: float = 0.4,
    max_period: float | None = None,
) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    """Two-stage Box Least Squares transit periodogram (broad scan + fine-grid peak zoom)."""
    clean_flux = clip_positive_flares(detrended_flux)
    span = float(time[-1] - time[0])
    if max_period is None:
        max_period = max(min_period + 0.5, min(15.0, span / 2.05))
    durations = np.array([0.035, 0.055, 0.085, 0.12, 0.16, 0.22])
    durations = durations[durations < min_period * 0.45]
    if len(durations) == 0:
        durations = np.array([0.05, 0.10])

    bls = BoxLeastSquares(time, clean_flux, flux_err)
    # Stage 1: Broad period scan
    n_periods = min(3800, max(1400, int(span * 110)))
    periods = np.linspace(min_period, max_period, n_periods)
    results = bls.power(periods, durations, objective="snr")

    power = np.asarray(results.power, dtype=np.float64)
    power = np.nan_to_num(power, nan=0.0, posinf=0.0, neginf=0.0)
    best_idx = int(np.argmax(power))
    med_p = float(np.median(power))
    std_p = float(np.std(power))

    # Stage 2: Fine-grid zoom (+/- 2.5%) around the top peak for exact period recovery
    coarse_p = float(results.period[best_idx])
    zoom_lo = max(min_period, coarse_p * 0.975)
    zoom_hi = min(max_period, coarse_p * 1.025)
    fine_periods = np.linspace(zoom_lo, zoom_hi, 450)
    fine_res = bls.power(fine_periods, durations, objective="snr")
    fine_power = np.nan_to_num(np.asarray(fine_res.power, dtype=np.float64), nan=0.0)
    fine_idx = int(np.argmax(fine_power))

    if float(fine_power[fine_idx]) >= float(power[best_idx]):
        best_period = float(fine_res.period[fine_idx])
        best_t0 = float(fine_res.transit_time[fine_idx])
        best_duration = float(fine_res.duration[fine_idx])
        best_depth = max(0.0, float(fine_res.depth[fine_idx]))
        best_power = float(fine_power[fine_idx])
        best_snr = float(fine_res.depth_snr[fine_idx]) if hasattr(fine_res, "depth_snr") else best_power
    else:
        best_period = coarse_p
        best_t0 = float(results.transit_time[best_idx])
        best_duration = float(results.duration[best_idx])
        best_depth = max(0.0, float(results.depth[best_idx]))
        best_power = float(power[best_idx])
        best_snr = float(results.depth_snr[best_idx]) if hasattr(results, "depth_snr") else best_power

    sde = (best_power - med_p) / std_p if std_p > 1e-12 else 0.0

    # Count distinct observed transits
    transit_epochs = np.round((time - best_t0) / best_period).astype(np.int64)
    phase = ((time - best_t0 + 0.5 * best_period) % best_period) - 0.5 * best_period
    in_transit = np.abs(phase) < (0.5 * best_duration)
    num_transits = int(len(np.unique(transit_epochs[in_transit]))) if np.any(in_transit) else 0

    return periods, power, {
        "period": best_period,
        "t0": best_t0,
        "duration_days": best_duration,
        "depth": best_depth,
        "sde": float(sde),
        "snr": float(best_snr),
        "num_transits": num_transits,
    }


def compute_vetting(
    time: np.ndarray,
    raw_flux: np.ndarray,
    detrended_flux: np.ndarray,
    flux_err: np.ndarray,
    bls_stats: dict[str, float],
    target: StarTarget,
) -> VettingMetrics:
    """Run automated vetting checks to separate exoplanets from eclipsing binaries & artifacts."""
    period = bls_stats["period"]
    t0 = bls_stats["t0"]
    dur = bls_stats["duration_days"]

    # 1. Odd vs Even transit depth test
    epochs = np.round((time - t0) / period).astype(np.int64)
    phase = ((time - t0 + 0.5 * period) % period) - 0.5 * period
    in_transit = np.abs(phase) < (0.5 * dur)
    out_transit = np.abs(phase) > (1.2 * dur)
    baseline = float(np.nanmedian(detrended_flux[out_transit])) if np.any(out_transit) else 1.0

    odd_mask = in_transit & (epochs % 2 != 0)
    even_mask = in_transit & (epochs % 2 == 0)

    odd_depth = max(0.0, baseline - float(np.nanmedian(detrended_flux[odd_mask]))) if np.sum(odd_mask) >= 3 else bls_stats["depth"]
    even_depth = max(0.0, baseline - float(np.nanmedian(detrended_flux[even_mask]))) if np.sum(even_mask) >= 3 else bls_stats["depth"]

    scatter = float(np.nanmedian(np.abs(detrended_flux[out_transit] - baseline)) * 1.4826) if np.any(out_transit) else 5e-4
    n_odd = max(1, int(np.sum(odd_mask)))
    n_even = max(1, int(np.sum(even_mask)))
    err_diff = scatter * np.sqrt(1.0 / n_odd + 1.0 / n_even)
    odd_even_sigma = abs(odd_depth - even_depth) / max(err_diff, 1e-6)

    # 2. Secondary eclipse check at phase 0.5 (indicative of eclipsing binary)
    sec_phase = ((time - t0) % period) - 0.5 * period
    in_secondary = np.abs(sec_phase) < (0.5 * dur)
    if np.sum(in_secondary) >= 3:
        sec_depth = max(0.0, baseline - float(np.nanmedian(detrended_flux[in_secondary])))
        sec_snr = sec_depth / max(scatter / np.sqrt(int(np.sum(in_secondary))), 1e-6)
    else:
        sec_depth, sec_snr = 0.0, 0.0

    # 3. Alternative detrending sensitivity check (rolling median)
    alt_flux = detrend_median(time, raw_flux)
    _, _, alt_stats = run_bls_search(time, alt_flux, flux_err)
    alt_period = alt_stats["period"]
    ratio = alt_period / max(period, 1e-6)
    # Agree if within 3% or exact harmonic (0.5x or 2x)
    detrend_agree = (
        abs(ratio - 1.0) < 0.03 or abs(ratio - 0.5) < 0.03 or abs(ratio - 2.0) < 0.03
    )

    # 4. Lomb-Scargle periodogram on raw normalized flux for stellar rotation / pulsation
    ls_freqs = np.linspace(1.0 / max(15.0, (time[-1] - time[0]) / 1.5), 2.5, 1500)
    ls = LombScargle(time, raw_flux)
    ls_power = ls.power(ls_freqs)
    ls_best_idx = int(np.argmax(ls_power))
    ls_period = float(1.0 / ls_freqs[ls_best_idx])
    ls_max_power = float(ls_power[ls_best_idx])

    # 5. Stellar flares
    flare_count, max_flare_sigma = detect_flares(detrended_flux)

    # Vetting flags
    flags: list[str] = []
    planet_radius = target.stellar_radius_rsun * np.sqrt(max(bls_stats["depth"], 0.0)) * RSUN_IN_REARTH
    if bls_stats["sde"] < 6.0:
        flags.append(f"LOW_SDE({bls_stats['sde']:.2f}<6.0)")
    if bls_stats["num_transits"] < 2:
        flags.append("INSUFFICIENT_TRANSITS(<2)")
    if odd_even_sigma > 4.0 and abs(odd_depth - even_depth) / max(bls_stats["depth"], 1e-6) > 0.35:
        flags.append(f"ODD_EVEN_MISMATCH({odd_even_sigma:.1f}sigma)")
    if sec_snr > 5.0 and sec_depth > 0.2 * bls_stats["depth"] and sec_depth > 0.0015:
        flags.append(f"SECONDARY_ECLIPSE(snr={sec_snr:.1f},depth={sec_depth*1e6:.0f}ppm)")
    if planet_radius > 24.0:
        flags.append(f"LARGE_COMPANION_RADIUS({planet_radius:.1f}Re>24Re)")
    if not detrend_agree:
        flags.append(f"DETREND_PERIOD_DRIFT(alt={alt_period:.3f}d)")

    # 6. Box-vs-Sinusoid check: reject smooth starspot rotation masquerading as a wide transit
    duty_cycle = dur / max(period, 1e-6)
    if duty_cycle > 0.12 and ls_max_power > 0.35:
        ls_ratio = ls_period / max(period, 1e-6)
        if abs(ls_ratio - 1.0) < 0.08 or abs(ls_ratio - 2.0) < 0.08:
            flags.append(f"SINUSOIDAL_VARIABILITY(LS_P={ls_period:.2f}d,duty={duty_cycle:.2f})")

    passed = len(flags) == 0
    return VettingMetrics(
        odd_depth_ppm=round(odd_depth * 1e6, 1),
        even_depth_ppm=round(even_depth * 1e6, 1),
        odd_even_sigma=round(float(odd_even_sigma), 2),
        secondary_depth_ppm=round(sec_depth * 1e6, 1),
        secondary_snr=round(float(sec_snr), 2),
        detrend_period_agreement=detrend_agree,
        alt_period_days=round(alt_period, 5),
        lomb_scargle_period_days=round(ls_period, 4),
        lomb_scargle_power=round(ls_max_power, 4),
        flare_count=flare_count,
        max_flare_sigma=round(max_flare_sigma, 2),
        passed_vetting=passed,
        vetting_flags=flags,
    )


def classify_target(
    target: StarTarget,
    transit: TransitSignal,
    vetting: VettingMetrics,
) -> tuple[StellarDisposition, float]:
    """Assign an astrophysics disposition and confidence score."""
    flags_str = " ".join(vetting.vetting_flags)
    if "SECONDARY_ECLIPSE" in flags_str or "LARGE_COMPANION_RADIUS" in flags_str or "ODD_EVEN_MISMATCH" in flags_str:
        if transit.sde >= 6.0:
            return StellarDisposition.ECLIPSING_BINARY, min(0.96, 0.65 + transit.sde / 40.0)

    if vetting.passed_vetting and transit.sde >= 6.0:
        note_l = (target.known_note or "").lower()
        is_known = bool(
            note_l
            and "unlisted" not in note_l
            and "not in" not in note_l
            and any(k in note_l for k in ("planet", "jupiter", "saturn", "toi"))
        )
        disp = (
            StellarDisposition.CONFIRMED_EXOPLANET_MATCH
            if is_known
            else StellarDisposition.EXOPLANET_CANDIDATE
        )
        conf = min(0.99, 0.55 + (transit.sde - 5.5) * 0.05)
        return disp, round(conf, 3)

    if vetting.flare_count >= 3 and vetting.max_flare_sigma >= 6.0:
        return StellarDisposition.FLARE_STAR, min(0.95, 0.65 + 0.05 * vetting.flare_count)

    if vetting.lomb_scargle_power >= 0.25:
        return StellarDisposition.ROTATING_VARIABLE, min(0.92, 0.55 + vetting.lomb_scargle_power * 0.4)

    return StellarDisposition.QUIET_STAR, 0.72


def render_diagnostic_plot(
    lc: LightCurveData,
    detrended_flux: np.ndarray,
    periods: np.ndarray,
    power: np.ndarray,
    result: AnalysisResult,
) -> bytes:
    """Render a 4-panel dark-mode observatory diagnostic PNG."""
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=135)
    fig.patch.set_facecolor("#0b1020")

    accent = "#38bdf8"
    gold = "#fbbf24"
    coral = "#fb7185"
    mint = "#34d399"
    text_color = "#e2e8f0"
    grid_color = "#1e293b"

    for ax in axes.flat:
        ax.set_facecolor("#111827")
        ax.tick_params(colors="#94a3b8", labelsize=8.5)
        for spine in ax.spines.values():
            spine.set_color("#334155")
        ax.grid(True, color=grid_color, alpha=0.6, linewidth=0.6)

    # Panel 1: Raw & Detrended Light Curve
    ax1 = axes[0, 0]
    t_rel = lc.time - lc.time[0]
    step = max(1, len(t_rel) // 4000)
    ax1.scatter(t_rel[::step], lc.flux[::step], s=2.2, alpha=0.45, color="#64748b", label="Raw PDCSAP")
    ax1.scatter(t_rel[::step], detrended_flux[::step], s=2.5, alpha=0.75, color=accent, label="Detrended")
    ax1.set_title("TESS Photometry (Raw vs Detrended)", color=text_color, fontsize=10.5, fontweight="bold")
    ax1.set_xlabel("Time since start (days)", color="#cbd5e1", fontsize=9)
    ax1.set_ylabel("Normalized Flux", color="#cbd5e1", fontsize=9)
    ax1.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor=text_color, fontsize=8, loc="lower left")

    # Panel 2: BLS Periodogram
    ax2 = axes[0, 1]
    ax2.plot(periods, power, color=gold, linewidth=0.9)
    if result.transit:
        ax2.axvline(result.transit.period_days, color=coral, linestyle="--", linewidth=1.2, alpha=0.9)
        ax2.set_title(
            f"BLS Periodogram — Best P = {result.transit.period_days:.4f} d (SDE = {result.transit.sde:.2f})",
            color=text_color,
            fontsize=10.5,
            fontweight="bold",
        )
    else:
        ax2.set_title("BLS Transit Periodogram", color=text_color, fontsize=10.5, fontweight="bold")
    ax2.set_xlabel("Trial Period (days)", color="#cbd5e1", fontsize=9)
    ax2.set_ylabel("BLS SNR Power", color="#cbd5e1", fontsize=9)

    # Panel 3: Phase-Folded Transit
    ax3 = axes[1, 0]
    if result.transit:
        p = result.transit.period_days
        t0 = result.transit.t0_btjd
        phase_hours = (((lc.time - t0 + 0.5 * p) % p) - 0.5 * p) * 24.0
        zoom = max(6.0, result.transit.duration_hours * 4.5)
        m = np.abs(phase_hours) <= zoom
        ax3.scatter(phase_hours[m], detrended_flux[m], s=4, alpha=0.28, color=accent, label="Cadences")

        # Binned curve
        bins = np.linspace(-zoom, zoom, 35)
        bin_centers = 0.5 * (bins[:-1] + bins[1:])
        bin_vals = []
        for lo, hi in zip(bins[:-1], bins[1:], strict=True):
            bm = m & (phase_hours >= lo) & (phase_hours < hi)
            bin_vals.append(float(np.nanmedian(detrended_flux[bm])) if np.sum(bm) >= 2 else np.nan)
        ax3.plot(bin_centers, bin_vals, color=gold, linewidth=2.0, marker="o", markersize=3.5, label="Binned Median")

        # Box transit model overlay
        model_x = np.array([-zoom, -result.transit.duration_hours / 2, -result.transit.duration_hours / 2,
                            result.transit.duration_hours / 2, result.transit.duration_hours / 2, zoom])
        depth = result.transit.depth_ppm / 1e6
        model_y = np.array([1.0, 1.0, 1.0 - depth, 1.0 - depth, 1.0, 1.0])
        ax3.plot(model_x, model_y, color=coral, linewidth=1.6, linestyle="--", label=f"Box Fit ({result.transit.depth_ppm:.0f} ppm)")
        ax3.set_title(
            f"Phase-Folded Transit — Rp ~ {result.transit.planet_radius_rearth:.2f} R⊕ ({result.transit.num_transits} transits)",
            color=text_color,
            fontsize=10.5,
            fontweight="bold",
        )
        ax3.set_xlabel("Phase from Mid-Transit (hours)", color="#cbd5e1", fontsize=9)
        ax3.set_ylabel("Detrended Flux", color="#cbd5e1", fontsize=9)
        ax3.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor=text_color, fontsize=8, loc="lower left")

    # Panel 4: Odd vs Even Vetting Comparison
    ax4 = axes[1, 1]
    if result.transit and result.vetting:
        p = result.transit.period_days
        t0 = result.transit.t0_btjd
        epochs = np.round((lc.time - t0) / p).astype(np.int64)
        phase_hours = (((lc.time - t0 + 0.5 * p) % p) - 0.5 * p) * 24.0
        zoom = max(5.0, result.transit.duration_hours * 3.5)
        odd = (np.abs(phase_hours) <= zoom) & (epochs % 2 != 0)
        even = (np.abs(phase_hours) <= zoom) & (epochs % 2 == 0)
        ax4.scatter(phase_hours[odd], detrended_flux[odd], s=6, alpha=0.45, color=mint, label=f"Odd ({result.vetting.odd_depth_ppm:.0f} ppm)")
        ax4.scatter(phase_hours[even], detrended_flux[even], s=6, alpha=0.45, color=coral, label=f"Even ({result.vetting.even_depth_ppm:.0f} ppm)")
        ax4.set_title(
            f"Odd/Even Vetting (Δ = {result.vetting.odd_even_sigma:.1f}σ | Sec SNR = {result.vetting.secondary_snr:.1f})",
            color=text_color,
            fontsize=10.5,
            fontweight="bold",
        )
        ax4.set_xlabel("Phase from Mid-Transit (hours)", color="#cbd5e1", fontsize=9)
        ax4.set_ylabel("Detrended Flux", color="#cbd5e1", fontsize=9)
        ax4.legend(facecolor="#0f172a", edgecolor="#334155", labelcolor=text_color, fontsize=8, loc="lower left")

    disp = result.disposition.value.replace("_", " ")
    fig.suptitle(
        f"STARSIFT  |  {result.target.name} (TIC {result.target.tic_id})  |  {disp} ({result.confidence*100:.0f}%)",
        color="#f8fafc",
        fontsize=12.5,
        fontweight="bold",
        y=0.98,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def analyze_lightcurve(
    target: StarTarget,
    lc: LightCurveData,
    *,
    plot_output_path: Path | None = None,
) -> tuple[AnalysisResult, bytes]:
    """Run the full TESS transit detection, vetting, classification, and plotting pipeline."""
    detrended = detrend_savgol(lc.time, lc.flux)
    scatter_ppm = float(np.nanmedian(np.abs(detrended - np.nanmedian(detrended))) * 1.4826 * 1e6)

    periods, power, bls_stats = run_bls_search(lc.time, detrended, lc.flux_err)
    planet_radius = target.stellar_radius_rsun * np.sqrt(max(bls_stats["depth"], 0.0)) * RSUN_IN_REARTH

    transit = TransitSignal(
        period_days=round(bls_stats["period"], 5),
        t0_btjd=round(bls_stats["t0"], 5),
        duration_hours=round(bls_stats["duration_days"] * 24.0, 2),
        depth_ppm=round(bls_stats["depth"] * 1e6, 1),
        sde=round(bls_stats["sde"], 2),
        snr=round(bls_stats["snr"], 2),
        num_transits=int(bls_stats["num_transits"]),
        planet_radius_rearth=round(float(planet_radius), 2),
    )

    vetting = compute_vetting(lc.time, lc.flux, detrended, lc.flux_err, bls_stats, target)
    disposition, confidence = classify_target(target, transit, vetting)

    result = AnalysisResult(
        target=target,
        data_source=lc.data_source,
        sector_used=lc.sector,
        num_points=int(len(lc.time)),
        time_span_days=round(float(lc.time[-1] - lc.time[0]), 2),
        cadence_seconds=round(lc.cadence_seconds, 1),
        flux_scatter_ppm=round(scatter_ppm, 1),
        transit=transit,
        vetting=vetting,
        disposition=disposition,
        confidence=confidence,
    )

    plot_bytes = render_diagnostic_plot(lc, detrended, periods, power, result)
    if plot_output_path is not None:
        plot_output_path.parent.mkdir(parents=True, exist_ok=True)
        plot_output_path.write_bytes(plot_bytes)
        result.plot_path = str(plot_output_path)

    return result, plot_bytes
