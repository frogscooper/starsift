"""LLM astrophysicist reasoning client with zero-dependency httpx transport and autopilot fallback.

Supports Anthropic, OpenAI, Google Gemini, or OpenRouter automatically from environment variables,
and falls back cleanly to a deterministic rule-based Astrophysicist Autopilot when no key is set.
"""

from __future__ import annotations

import os

import httpx

from starsift.models import AnalysisResult, StellarDisposition

SYSTEM_PROMPT = (
    "You are Starsift, an autonomous exoplanet-hunting astrophysicist analyzing NASA TESS "
    "photometry inside Archil Firecracker sandboxes. Write concise, accurate 2-3 sentence "
    "scientific vetting notes citing specific measured values (period, depth in ppm, SDE, "
    "estimated planet radius in Earth radii, odd/even sigma, secondary eclipse SNR, flares). "
    "Do not invent measurements that were not provided."
)


class AstrophysicistBrain:
    """Generates scientific discovery summaries and follow-up recommendations."""

    def __init__(self, preferred_provider: str | None = None) -> None:
        self.provider = self._detect_provider(preferred_provider)

    def _detect_provider(self, preferred: str | None) -> str:
        if preferred == "autopilot":
            return "autopilot"
        checks = [
            ("anthropic", "ANTHROPIC_API_KEY"),
            ("openai", "OPENAI_API_KEY"),
            ("gemini", "GEMINI_API_KEY"),
            ("openrouter", "OPENROUTER_API_KEY"),
        ]
        if preferred:
            for name, env_var in checks:
                if name == preferred and os.environ.get(env_var):
                    return name
        for name, env_var in checks:
            if os.environ.get(env_var):
                return name
        return "autopilot"

    def summarize_discovery(self, result: AnalysisResult) -> str:
        prompt = self._build_prompt(result)
        if self.provider != "autopilot":
            try:
                text = self._call_llm(prompt)
                if text:
                    return text.strip()
            except Exception:
                pass
        return self._autopilot_summary(result)

    def generate_followup_script(self, result: AnalysisResult, obs_path: str) -> str:
        """Generate a self-contained Python verification script to run in an air-gapped Archil fork.

        Computes bootstrap transit-depth uncertainty (500 resamples) and ingress-to-duration
        V-shape ratio directly on the cached TESS light curve inside the Firecracker sandbox.
        """
        tic = result.target.tic_id
        period = result.transit.period_days if result.transit else 1.0
        t0 = result.transit.t0_btjd if result.transit else 0.0
        dur_d = (result.transit.duration_hours / 24.0) if result.transit else 0.08

        if self.provider != "autopilot":
            code_prompt = (
                f"Write a short standalone Python 3 script (numpy only, no network) that loads "
                f"`{obs_path}/lightcurves/tic_{tic}.npz` (arrays: time, flux), folds on "
                f"P={period}, t0={t0}, dur_days={dur_d}, computes 300-draw bootstrap 1-sigma error "
                f"on transit depth in ppm and inner-half vs full-transit depth ratio (V-shape check), "
                f"and prints a single JSON object. Output ONLY raw Python code, no markdown fences."
            )
            try:
                raw = self._call_llm(code_prompt).strip()
                if raw.startswith("```"):
                    raw = "\n".join(raw.splitlines()[1:-1]).strip()
                if "np.load" in raw and "import numpy" in raw and len(raw) < 3500:
                    return raw + "\n"
            except Exception:
                pass

        return (
            "import json\n"
            "import numpy as np\n\n"
            f"with np.load('{obs_path}/lightcurves/tic_{tic}.npz', allow_pickle=False) as z:\n"
            "    time = z['time']\n"
            "    flux = z['flux']\n\n"
            f"period = {period:.6f}\n"
            f"t0 = {t0:.6f}\n"
            f"dur = {dur_d:.6f}\n"
            "phase = ((time - t0 + 0.5 * period) % period) - 0.5 * period\n"
            "in_tr = flux[np.abs(phase) < 0.5 * dur]\n"
            "core_tr = flux[np.abs(phase) < 0.25 * dur]\n"
            "out_tr = flux[(np.abs(phase) > 1.2 * dur) & (np.abs(phase) < 3.0 * dur)]\n"
            "base = float(np.nanmedian(out_tr)) if len(out_tr) else float(np.nanmedian(flux))\n"
            "rng = np.random.default_rng(42)\n"
            "depths = []\n"
            "if len(in_tr) >= 5:\n"
            "    for _ in range(300):\n"
            "        sample = rng.choice(in_tr, size=len(in_tr), replace=True)\n"
            "        depths.append((base - float(np.nanmedian(sample))) * 1e6)\n"
            "mean_ppm = float(np.mean(depths)) if depths else 0.0\n"
            "err_ppm = float(np.std(depths)) if depths else 0.0\n"
            "core_ppm = (base - float(np.nanmedian(core_tr))) * 1e6 if len(core_tr) else mean_ppm\n"
            "v_ratio = round(core_ppm / max(abs(mean_ppm), 1.0), 2)\n"
            "shape = 'V-shaped/grazing' if v_ratio > 1.35 else 'U-shaped/planetary'\n"
            "print(json.dumps({\n"
            f"    'tic_id': {tic},\n"
            "    'bootstrap_depth_ppm': round(mean_ppm, 1),\n"
            "    'bootstrap_err_ppm': round(err_ppm, 1),\n"
            "    'core_to_full_ratio': v_ratio,\n"
            "    'shape_hint': shape,\n"
            "}))\n"
        )

    def _build_prompt(self, r: AnalysisResult) -> str:
        t = r.transit
        v = r.vetting
        lines = [
            f"Target: {r.target.name} (TIC {r.target.tic_id}), R*={r.target.stellar_radius_rsun} Rsun, Teff={r.target.stellar_teff_k} K",
            f"Data: {r.data_source}, Sector={r.sector_used}, {r.num_points} cadences over {r.time_span_days} d, scatter={r.flux_scatter_ppm} ppm",
            f"Disposition: {r.disposition.value} (confidence {r.confidence:.2f})",
        ]
        if t:
            lines.append(
                f"BLS Transit: P={t.period_days} d, dur={t.duration_hours} h, depth={t.depth_ppm} ppm, "
                f"SDE={t.sde}, SNR={t.snr}, N_transits={t.num_transits}, Rp~{t.planet_radius_rearth} R_earth"
            )
        if v:
            lines.append(
                f"Vetting: odd={v.odd_depth_ppm} ppm, even={v.even_depth_ppm} ppm (delta={v.odd_even_sigma} sigma), "
                f"secondary_snr={v.secondary_snr}, detrend_agree={v.detrend_period_agreement}, "
                f"LS_period={v.lomb_scargle_period_days} d (power={v.lomb_scargle_power}), "
                f"flares={v.flare_count} (max {v.max_flare_sigma} sigma), flags={v.vetting_flags}"
            )
        if r.deep_dive_notes:
            lines.append(f"Deep-dive fork results: {r.deep_dive_notes}")
        return "\n".join(lines)

    def _call_llm(self, user_prompt: str) -> str:
        timeout = 25.0
        with httpx.Client(timeout=timeout) as client:
            if self.provider == "anthropic":
                resp = client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": os.environ.get("STARSIFT_MODEL", "claude-3-5-haiku-latest"),
                        "max_tokens": 220,
                        "system": SYSTEM_PROMPT,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                )
                resp.raise_for_status()
                return resp.json()["content"][0]["text"]

            if self.provider == "openai":
                resp = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                    json={
                        "model": os.environ.get("STARSIFT_MODEL", "gpt-4o-mini"),
                        "max_tokens": 220,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"]

            if self.provider == "gemini":
                model = os.environ.get("STARSIFT_MODEL", "gemini-2.5-flash")
                key = os.environ["GEMINI_API_KEY"]
                resp = client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                    json={
                        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                        "contents": [{"parts": [{"text": user_prompt}]}],
                    },
                )
                resp.raise_for_status()
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"]

            if self.provider == "openrouter":
                resp = client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
                    json={
                        "model": os.environ.get("STARSIFT_MODEL", "google/gemini-2.5-flash"),
                        "max_tokens": 220,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"]

        return ""

    def _autopilot_summary(self, r: AnalysisResult) -> str:
        t = r.transit
        v = r.vetting
        if r.error or not t or not v:
            return f"Analysis did not complete for {r.target.name}: {r.error or 'insufficient data'}."

        if r.disposition in (
            StellarDisposition.EXOPLANET_CANDIDATE,
            StellarDisposition.CONFIRMED_EXOPLANET_MATCH,
        ):
            size_class = (
                "Earth-sized"
                if t.planet_radius_rearth < 1.8
                else "super-Earth / sub-Neptune"
                if t.planet_radius_rearth < 4.5
                else "Neptune-sized"
                if t.planet_radius_rearth < 8.0
                else "giant"
            )
            note = (
                f"Detected a compelling {size_class} transiting planet signal around {r.target.name} "
                f"(TIC {r.target.tic_id}) with P={t.period_days:.4f} d, depth={t.depth_ppm:.0f} ppm "
                f"(Rp~{t.planet_radius_rearth:.2f} R⊕), SDE={t.sde:.2f} across {t.num_transits} transits. "
                f"Passed automated vetting (odd/even Δ={v.odd_even_sigma:.1f}σ, secondary SNR={v.secondary_snr:.1f}, "
                f"detrending agreement={v.detrend_period_agreement})."
            )
            if r.deep_dive_notes:
                note += f" {r.deep_dive_notes}"
            return note

        if r.disposition == StellarDisposition.ECLIPSING_BINARY:
            return (
                f"Strong periodic dips at P={t.period_days:.4f} d (SDE={t.sde:.2f}, depth={t.depth_ppm:.0f} ppm) "
                f"around {r.target.name} are flagged as an Eclipsing Binary rather than an exoplanet "
                f"(flags: {', '.join(v.vetting_flags)})."
            )

        if r.disposition == StellarDisposition.FLARE_STAR:
            return (
                f"{r.target.name} (TIC {r.target.tic_id}) exhibits active stellar flaring "
                f"({v.flare_count} flares up to {v.max_flare_sigma:.1f}σ) and rotational modulation "
                f"(LS P={v.lomb_scargle_period_days:.2f} d, power={v.lomb_scargle_power:.2f}). "
                f"Top BLS peak (P={t.period_days:.3f} d, SDE={t.sde:.2f}) requires flare-masked follow-up."
            )

        if r.disposition == StellarDisposition.ROTATING_VARIABLE:
            return (
                f"{r.target.name} shows coherent rotational/pulsational variability at "
                f"P={v.lomb_scargle_period_days:.2f} d (Lomb-Scargle power={v.lomb_scargle_power:.2f}) "
                f"with no vetted planetary transit above SDE 6.0 (best BLS SDE={t.sde:.2f})."
            )

        return (
            f"{r.target.name} (TIC {r.target.tic_id}) is photometrically quiet "
            f"(scatter={r.flux_scatter_ppm:.0f} ppm over {r.time_span_days:.1f} d) with no significant "
            f"transiting planet detected (max BLS SDE={t.sde:.2f})."
        )
