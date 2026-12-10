"""Sandbox worker entry point executed inside each forked Archil Firecracker sandbox.

Usage inside sandbox:
    python3 -m starhound.worker_script --observatory /mnt/observatory --tic 100100827
    python3 -m starhound.worker_script --observatory /mnt/observatory --tic 100100827 --deep-dive
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from starhound.analysis import (
    analyze_lightcurve,
    detrend_savgol,
    run_bls_search,
)
from starhound.models import AnalysisResult, StarTarget
from starhound.tess import LightCurveData


def run_primary_analysis(observatory: Path, tic_id: int) -> AnalysisResult:
    target_path = observatory / "targets" / f"tic_{tic_id}.json"
    lc_path = observatory / "lightcurves" / f"tic_{tic_id}.npz"
    out_dir = observatory / "results" / f"tic_{tic_id}"
    out_dir.mkdir(parents=True, exist_ok=True)

    target = StarTarget.model_validate_json(target_path.read_text(encoding="utf-8"))
    lc = LightCurveData.from_npz_bytes(lc_path.read_bytes())

    plot_path = out_dir / "diagnostic.png"
    result, _ = analyze_lightcurve(target, lc, plot_output_path=plot_path)
    result.plot_path = f"results/tic_{tic_id}/diagnostic.png"
    result.dossier_path = f"results/tic_{tic_id}/dossier.md"

    (out_dir / "result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def run_deep_dive_analysis(observatory: Path, tic_id: int) -> dict[str, object]:
    """Specialist forked-sandbox deep dive:
    1. Multi-window detrending stability test (0.40d, 0.75d, 1.20d)
    2. Multi-planet search: mask primary transits and re-run BLS for a 2nd planet!
    """
    lc_path = observatory / "lightcurves" / f"tic_{tic_id}.npz"
    res_path = observatory / "results" / f"tic_{tic_id}" / "result.json"
    out_path = observatory / "results" / f"tic_{tic_id}" / "deep_dive.json"

    lc = LightCurveData.from_npz_bytes(lc_path.read_bytes())
    result = AnalysisResult.model_validate_json(res_path.read_text(encoding="utf-8"))

    if not result.transit:
        payload: dict[str, object] = {"tic_id": tic_id, "skipped": True, "reason": "no primary transit"}
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    p1 = result.transit.period_days
    t0 = result.transit.t0_btjd
    dur_d = result.transit.duration_hours / 24.0

    # 1. Multi-window detrending stability grid
    window_results: list[dict[str, float | bool]] = []
    for win in (0.40, 0.75, 1.20):
        det = detrend_savgol(lc.time, lc.flux, window_days=win)
        _, _, stats = run_bls_search(
            lc.time,
            det,
            lc.flux_err,
            min_period=max(0.4, p1 * 0.6),
            max_period=min(15.0, p1 * 1.4),
        )
        rel_err = abs(stats["period"] - p1) / max(p1, 1e-6)
        window_results.append(
            {
                "window_days": win,
                "period_days": round(stats["period"], 5),
                "sde": round(stats["sde"], 2),
                "depth_ppm": round(stats["depth"] * 1e6, 1),
                "matches_primary": rel_err < 0.02,
            }
        )

    # 2. Mask primary transit (and wider wings) and search for a second planet in the system
    det_main = detrend_savgol(lc.time, lc.flux)
    phase = ((lc.time - t0 + 0.5 * p1) % p1) - 0.5 * p1
    keep = np.abs(phase) > (1.1 * dur_d)
    second_planet: dict[str, float | int | bool] | None = None
    if int(np.sum(keep)) > 200:
        _, _, stats2 = run_bls_search(lc.time[keep], det_main[keep], lc.flux_err[keep])
        p2 = stats2["period"]
        ratio = p2 / max(p1, 1e-6)
        is_alias = abs(ratio - 1.0) < 0.04 or abs(ratio - 0.5) < 0.04 or abs(ratio - 2.0) < 0.04
        second_planet = {
            "period_days": round(p2, 5),
            "depth_ppm": round(stats2["depth"] * 1e6, 1),
            "sde": round(stats2["sde"], 2),
            "num_transits": int(stats2["num_transits"]),
            "significant": bool(not is_alias and stats2["sde"] >= 6.5 and stats2["num_transits"] >= 2),
        }

    stable_count = sum(1 for w in window_results if w["matches_primary"])
    summary = (
        f"Detrending stability: {stable_count}/3 windows recovered P={p1:.4f}d. "
    )
    if second_planet and second_planet["significant"]:
        summary += (
            f"Possible 2nd planet signal detected after masking primary transit: "
            f"P2={second_planet['period_days']}d (SDE={second_planet['sde']}, "
            f"depth={second_planet['depth_ppm']} ppm)."
        )
    else:
        summary += "No statistically significant secondary transiting planet detected after masking."

    payload = {
        "tic_id": tic_id,
        "primary_period_days": p1,
        "detrending_grid": window_results,
        "secondary_planet_search": second_planet,
        "summary": summary,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Starhound Archil sandbox worker")
    parser.add_argument("--observatory", required=True, help="Mounted Archil disk path")
    parser.add_argument("--tic", required=True, type=int, help="TIC ID to analyze")
    parser.add_argument("--deep-dive", action="store_true", help="Run specialist hypothesis deep-dive")
    args = parser.parse_args()

    obs = Path(args.observatory)
    if args.deep_dive:
        payload = run_deep_dive_analysis(obs, args.tic)
        print(json.dumps(payload))
    else:
        res = run_primary_analysis(obs, args.tic)
        print(
            json.dumps(
                {
                    "tic_id": res.target.tic_id,
                    "disposition": res.disposition.value,
                    "sde": res.transit.sde if res.transit else 0.0,
                    "period_days": res.transit.period_days if res.transit else None,
                }
            )
        )


if __name__ == "__main__":
    main()
