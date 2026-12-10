"""NASA MAST / TESS light curve & TIC catalog fetcher with synthetic offline generator.

Fetches real 2-minute cadence SPOC TESS light curves directly from the Mikulski Archive
for Space Telescopes (MAST) REST API and parses FITS files using astropy.io.fits.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import numpy as np
from astropy.io import fits

from starsift.models import StarTarget

MAST_INVOKE_URL = "https://mast.stsci.edu/api/v0/invoke"
MAST_DOWNLOAD_URL = "https://mast.stsci.edu/api/v0.1/Download/file"

# Curated catalog of real TESS targets spanning confirmed exoplanets, flare stars,
# and active stars — ideal for demonstrating end-to-end discovery & vetting.
CURATED_TESS_TARGETS: list[StarTarget] = [
    StarTarget(
        tic_id=100100827,
        name="WASP-18",
        ra=24.3543,
        dec=-45.6779,
        tmag=8.82,
        stellar_radius_rsun=1.26,
        stellar_teff_k=6400.0,
        sector=2,
        known_note="Ultra-hot Jupiter WASP-18 b (P ~ 0.941 d, deep ~9400 ppm transits)",
    ),
    StarTarget(
        tic_id=261136679,
        name="Pi Mensae",
        ra=84.2912,
        dec=-80.4691,
        tmag=5.11,
        stellar_radius_rsun=1.10,
        stellar_teff_k=6037.0,
        sector=1,
        known_note="TESS's first discovered exoplanet Pi Mensae c (P ~ 6.27 d, super-Earth)",
    ),
    StarTarget(
        tic_id=307210830,
        name="L 98-59",
        ra=124.5318,
        dec=-68.3130,
        tmag=9.40,
        stellar_radius_rsun=0.31,
        stellar_teff_k=3415.0,
        sector=2,
        known_note="Multi-planet M-dwarf system L 98-59 b/c/d (P ~ 2.25 d, 3.69 d, 7.45 d)",
    ),
    StarTarget(
        tic_id=441420236,
        name="AU Microscopii",
        ra=311.2897,
        dec=-31.3409,
        tmag=6.76,
        stellar_radius_rsun=0.75,
        stellar_teff_k=3700.0,
        sector=1,
        known_note="Young active M-dwarf with strong flares, starspots, and planet AU Mic b (P ~ 8.46 d)",
    ),
    StarTarget(
        tic_id=150428135,
        name="TOI-700",
        ra=97.0968,
        dec=-65.5793,
        tmag=10.91,
        stellar_radius_rsun=0.42,
        stellar_teff_k=3480.0,
        sector=1,
        known_note="Habitable-zone Earth-sized exoplanet host TOI-700",
    ),
    StarTarget(
        tic_id=25155310,
        name="WASP-126",
        ra=63.3739,
        dec=-69.2268,
        tmag=10.45,
        stellar_radius_rsun=1.27,
        stellar_teff_k=5800.0,
        sector=1,
        known_note="Hot Saturn WASP-126 b (P ~ 3.289 d, clean ~6000 ppm transits)",
    ),
]


@dataclass
class LightCurveData:
    """Cleaned photometric time series ready for BLS / Lomb-Scargle analysis."""

    tic_id: int
    time: np.ndarray  # BTJD days
    flux: np.ndarray  # normalized around 1.0
    flux_err: np.ndarray
    sector: int | None
    data_source: str
    cadence_seconds: float = 120.0

    def to_npz_bytes(self) -> bytes:
        buf = io.BytesIO()
        np.savez_compressed(
            buf,
            tic_id=np.array([self.tic_id], dtype=np.int64),
            time=self.time.astype(np.float64),
            flux=self.flux.astype(np.float64),
            flux_err=self.flux_err.astype(np.float64),
            sector=np.array([self.sector if self.sector is not None else -1], dtype=np.int64),
            data_source=np.array([self.data_source]),
            cadence_seconds=np.array([self.cadence_seconds], dtype=np.float64),
        )
        return buf.getvalue()

    @classmethod
    def from_npz_bytes(cls, data: bytes) -> LightCurveData:
        with np.load(io.BytesIO(data), allow_pickle=False) as z:
            sector_val = int(z["sector"][0])
            return cls(
                tic_id=int(z["tic_id"][0]),
                time=z["time"],
                flux=z["flux"],
                flux_err=z["flux_err"],
                sector=sector_val if sector_val >= 0 else None,
                data_source=str(z["data_source"][0]),
                cadence_seconds=float(z["cadence_seconds"][0]),
            )


def _mast_invoke(payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.post(MAST_INVOKE_URL, data={"request": json.dumps(payload)})
        resp.raise_for_status()
        return resp.json()


def lookup_tic_metadata(tic_id: int, timeout: float = 25.0) -> StarTarget:
    """Fetch stellar metadata (radius, Teff, Tmag, coordinates) from MAST TIC catalog."""
    for known in CURATED_TESS_TARGETS:
        if known.tic_id == tic_id:
            return known.model_copy()

    payload = {
        "service": "Mast.Catalogs.Filtered.Tic",
        "format": "json",
        "params": {
            "columns": "ID,ra,dec,Tmag,rad,Teff",
            "filters": [{"paramName": "ID", "values": [str(tic_id)]}],
        },
        "pagesize": 1,
        "page": 1,
    }
    try:
        data = _mast_invoke(payload, timeout=timeout)
        rows = data.get("data", [])
        if rows:
            row = rows[0]
            rad = row.get("rad")
            teff = row.get("Teff")
            tmag = row.get("Tmag")
            return StarTarget(
                tic_id=tic_id,
                name=f"TIC {tic_id}",
                ra=float(row["ra"]) if row.get("ra") is not None else None,
                dec=float(row["dec"]) if row.get("dec") is not None else None,
                tmag=float(tmag) if tmag is not None else None,
                stellar_radius_rsun=float(rad) if rad and float(rad) > 0 else 1.0,
                stellar_teff_k=float(teff) if teff is not None else None,
            )
    except Exception:
        pass
    return StarTarget(tic_id=tic_id, name=f"TIC {tic_id}")


def _extract_sector(obs_id: str, data_url: str) -> int | None:
    for text in (obs_id, data_url):
        m = re.search(r"-s(\d{4})-", text)
        if m:
            return int(m.group(1))
    return None


def fetch_tess_lightcurve_from_mast(
    tic_id: int,
    *,
    preferred_sector: int | None = None,
    max_sectors: int = 3,
    timeout: float = 45.0,
) -> LightCurveData:
    """Download and stitch up to `max_sectors` real TESS SPOC 2-min FITS light curves from MAST."""
    query = {
        "service": "Mast.Caom.Filtered",
        "format": "json",
        "params": {
            "columns": "obsid,obs_id,target_name,dataURL,provenance_name,t_exptime",
            "filters": [
                {"paramName": "obs_collection", "values": ["TESS"]},
                {"paramName": "target_name", "values": [str(tic_id)]},
                {"paramName": "dataproduct_type", "values": ["timeseries"]},
            ],
        },
        "pagesize": 50,
        "page": 1,
    }
    res = _mast_invoke(query, timeout=timeout)
    rows = res.get("data", [])
    if not rows:
        raise RuntimeError(f"No TESS timeseries observations found on MAST for TIC {tic_id}")

    # Prefer SPOC 120s light curves (_lc.fits), prioritizing preferred_sector then newest sectors
    def score_row(row: dict[str, Any]) -> tuple[int, int, int, int]:
        url = str(row.get("dataURL") or "")
        prov = str(row.get("provenance_name") or "").upper()
        sec = _extract_sector(str(row.get("obs_id") or ""), url) or 0
        is_lc = 1 if url.endswith("_lc.fits") else 0
        is_spoc = 1 if prov == "SPOC" else 0
        sec_match = 1 if (preferred_sector is not None and sec == preferred_sector) else 0
        return (is_lc, sec_match, is_spoc, sec)

    rows_sorted = sorted(rows, key=score_row, reverse=True)

    # Deduplicate by sector and pick up to max_sectors distinct _lc.fits observations
    selected: list[tuple[int | None, str, str]] = []
    seen_sectors: set[int | None] = set()
    for row in rows_sorted:
        url = str(row.get("dataURL") or "")
        sec = _extract_sector(str(row.get("obs_id") or ""), url)
        if not url.endswith("_lc.fits"):
            continue
        if sec in seen_sectors:
            continue
        seen_sectors.add(sec)
        prov = str(row.get("provenance_name") or "SPOC")
        selected.append((sec, url, prov))
        if len(selected) >= max(1, max_sectors):
            break

    # Fallback: query Mast.Caom.Products on top observation if no direct _lc.fits URL
    if not selected:
        chosen = rows_sorted[0]
        obsid = chosen.get("obsid")
        prod_query = {
            "service": "Mast.Caom.Products",
            "format": "json",
            "params": {"obsid": str(obsid)},
            "pagesize": 50,
            "page": 1,
        }
        prod_res = _mast_invoke(prod_query, timeout=timeout)
        lc_prods = [
            p
            for p in prod_res.get("data", [])
            if str(p.get("dataURI") or "").endswith("_lc.fits")
        ]
        if not lc_prods:
            raise RuntimeError(f"No _lc.fits product found on MAST for TIC {tic_id}")
        uri = str(lc_prods[0]["dataURI"])
        selected.append((_extract_sector("", uri), uri, str(chosen.get("provenance_name") or "SPOC")))

    segments: list[LightCurveData] = []
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for sec, data_url, prov in selected:
            dl_url = f"{MAST_DOWNLOAD_URL}?uri={quote(data_url, safe=':/')}"
            try:
                resp = client.get(dl_url)
                resp.raise_for_status()
                seg = parse_tess_fits_bytes(
                    resp.content,
                    tic_id=tic_id,
                    sector=sec,
                    data_source=f"MAST-TESS-{prov}",
                )
                segments.append(seg)
            except Exception:
                continue

    if not segments:
        raise RuntimeError(f"Failed to download/parse any TESS _lc.fits for TIC {tic_id}")
    if len(segments) == 1:
        return segments[0]

    # Stitch normalized sectors in chronological order
    segments.sort(key=lambda s: float(s.time[0]))
    time = np.concatenate([s.time for s in segments])
    flux = np.concatenate([s.flux for s in segments])
    flux_err = np.concatenate([s.flux_err for s in segments])
    sec_list = [s.sector for s in segments if s.sector is not None]
    return LightCurveData(
        tic_id=tic_id,
        time=time,
        flux=flux,
        flux_err=flux_err,
        sector=sec_list[-1] if sec_list else None,
        data_source=f"MAST-TESS-SPOC({len(segments)}sec)",
        cadence_seconds=segments[0].cadence_seconds,
    )


def parse_tess_fits_bytes(
    fits_bytes: bytes,
    *,
    tic_id: int,
    sector: int | None = None,
    data_source: str = "MAST-TESS-SPOC",
) -> LightCurveData:
    """Parse a TESS SPOC FITS light curve into clean normalized numpy arrays."""
    with fits.open(io.BytesIO(fits_bytes)) as hdul:
        header = hdul[0].header
        if sector is None and "SECTOR" in header:
            sector = int(header["SECTOR"])
        table = hdul[1].data
        time = np.asarray(table["TIME"], dtype=np.float64)
        # Prefer PDCSAP_FLUX (systematics-corrected); fall back to SAP_FLUX
        flux_col = "PDCSAP_FLUX" if "PDCSAP_FLUX" in table.names else "SAP_FLUX"
        err_col = "PDCSAP_FLUX_ERR" if "PDCSAP_FLUX_ERR" in table.names else "SAP_FLUX_ERR"
        flux = np.asarray(table[flux_col], dtype=np.float64)
        flux_err = (
            np.asarray(table[err_col], dtype=np.float64)
            if err_col in table.names
            else np.full_like(flux, np.nanmedian(flux) * 5e-4)
        )
        quality = (
            np.asarray(table["QUALITY"], dtype=np.int64)
            if "QUALITY" in table.names
            else np.zeros(len(time), dtype=np.int64)
        )

    mask = np.isfinite(time) & np.isfinite(flux) & (flux > 0) & (quality == 0)
    time = time[mask]
    flux = flux[mask]
    flux_err = flux_err[mask]
    if len(time) < 100:
        raise RuntimeError(f"Insufficient valid photometric points ({len(time)}) for TIC {tic_id}")

    order = np.argsort(time)
    time, flux, flux_err = time[order], flux[order], flux_err[order]

    median_flux = float(np.nanmedian(flux))
    norm_flux = flux / median_flux
    norm_err = np.where(np.isfinite(flux_err) & (flux_err > 0), flux_err / median_flux, 5e-4)
    cadence = float(np.nanmedian(np.diff(time)) * 86400.0) if len(time) > 1 else 120.0

    return LightCurveData(
        tic_id=tic_id,
        time=time,
        flux=norm_flux,
        flux_err=norm_err,
        sector=sector,
        data_source=data_source,
        cadence_seconds=cadence,
    )


def generate_synthetic_lightcurve(
    tic_id: int,
    *,
    scenario: str = "exoplanet",
    duration_days: float = 27.0,
    cadence_minutes: float = 2.0,
    seed: int = 42,
) -> LightCurveData:
    """Generate realistic synthetic TESS photometry for deterministic tests and offline demos.

    Scenarios: 'exoplanet', 'eclipsing_binary', 'flare_star', 'quiet_star'
    """
    rng = np.random.default_rng(seed + (tic_id % 10_000))
    dt = cadence_minutes / (60.0 * 24.0)
    time = np.arange(1325.0, 1325.0 + duration_days, dt, dtype=np.float64)
    # TESS mid-sector downlink gap (~1 day)
    gap = (time > 1325.0 + duration_days * 0.48) & (time < 1325.0 + duration_days * 0.52)
    time = time[~gap]

    # Photometric white noise + gentle stellar rotation modulation
    noise_sigma = 0.00045
    flux = np.ones_like(time) + rng.normal(0.0, noise_sigma, size=len(time))
    flux_err = np.full_like(time, noise_sigma)

    if scenario == "exoplanet":
        # Gentle 9.2-day rotation + clean 3.42-day planet transit (2200 ppm, ~2.8 hr)
        flux += 0.0008 * np.sin(2.0 * np.pi * (time - time[0]) / 9.2)
        period = 3.421
        t0 = time[0] + 0.85
        dur = 2.8 / 24.0
        depth = 0.0022
        phase = ((time - t0 + 0.5 * period) % period) - 0.5 * period
        in_transit = np.abs(phase) < (0.5 * dur)
        flux[in_transit] -= depth
    elif scenario == "eclipsing_binary":
        # Deep primary + noticeable secondary eclipse + odd/even asymmetry
        period = 2.15
        t0 = time[0] + 0.4
        dur = 3.2 / 24.0
        phase = ((time - t0 + 0.5 * period) % period) - 0.5 * period
        primary = np.abs(phase) < (0.5 * dur)
        secondary = np.abs(((time - t0) % period) - 0.5 * period) < (0.5 * dur)
        flux[primary] -= 0.045
        flux[secondary] -= 0.014
    elif scenario == "flare_star":
        # Strong rotational starspot modulation + 5 rapid-rise exponential-decay flares
        flux += 0.006 * np.sin(2.0 * np.pi * (time - time[0]) / 4.86)
        for flare_t in np.linspace(time[0] + 2.0, time[-1] - 2.0, 5):
            dt_f = time - flare_t
            mask = (dt_f >= 0.0) & (dt_f < 0.08)
            flux[mask] += 0.018 * np.exp(-dt_f[mask] / 0.015)
    elif scenario == "quiet_star":
        flux += 0.0002 * np.sin(2.0 * np.pi * (time - time[0]) / 14.0)
    else:
        raise ValueError(f"Unknown synthetic scenario: {scenario}")

    return LightCurveData(
        tic_id=tic_id,
        time=time,
        flux=flux,
        flux_err=flux_err,
        sector=1,
        data_source=f"synthetic-{scenario}",
        cadence_seconds=cadence_minutes * 60.0,
    )


def query_known_toi_tics(tic_ids: list[int], timeout: float = 20.0) -> set[int]:
    """Return the subset of `tic_ids` already listed in NASA Exoplanet Archive's TOI table."""
    if not tic_ids:
        return set()
    id_list = ",".join(str(int(t)) for t in tic_ids)
    q = f"SELECT tid FROM toi WHERE tid IN ({id_list})"
    try:
        r = httpx.get(
            "https://exoplanetarchive.ipac.caltech.edu/TAP/sync",
            params={"query": q, "format": "json"},
            timeout=timeout,
        )
        r.raise_for_status()
        return {int(row["tid"]) for row in r.json() if row.get("tid") is not None}
    except Exception:
        return set()


def discover_unlisted_tess_targets(
    *,
    sector: int = 103,
    count: int = 16,
    offset: int = 0,
    timeout: float = 25.0,
) -> list[StarTarget]:
    """Fetch real TESS SPOC 2-min targets from an official STScI sector manifest, excluding known TOIs."""
    url = f"https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_{sector}_lc.sh"
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        text = resp.text

    # Extract TIC IDs from lines like: ...-s0103-0000000176193144-0299-s_lc.fits
    tics: list[int] = []
    seen: set[int] = set()
    for m in re.finditer(r"-s\d{4}-0*(\d+)-\d+-[a-z]_lc\.fits", text):
        tid = int(m.group(1))
        if tid not in seen:
            seen.add(tid)
            tics.append(tid)

    window = tics[offset : offset + max(count * 3, 60)]
    known_tois = query_known_toi_tics(window)
    unlisted_tics = [t for t in window if t not in known_tois][:count]

    targets: list[StarTarget] = []
    for tid in unlisted_tics:
        meta = lookup_tic_metadata(tid, timeout=12.0)
        meta.sector = sector
        meta.known_note = f"UNLISTED Sector {sector} star (not in NASA TOI catalog)"
        targets.append(meta)
    return targets


def crossmatch_star_catalogs(
    tic_id: int,
    ra: float | None = None,
    dec: float | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Cross-match a discovered candidate against NASA TOI catalog and CDS SIMBAD."""
    info: dict[str, Any] = {
        "tic_id": tic_id,
        "in_toi_catalog": False,
        "toi_entries": [],
        "simbad_main_id": None,
        "simbad_otype": None,
        "is_known_eb_in_simbad": False,
    }

    # 1. NASA Exoplanet Archive TOI check
    try:
        r = httpx.get(
            "https://exoplanetarchive.ipac.caltech.edu/TAP/sync",
            params={
                "query": f"SELECT toi, tfopwg_disp, pl_orbper, pl_trandep FROM toi WHERE tid = {int(tic_id)}",
                "format": "json",
            },
            timeout=timeout,
        )
        if r.status_code == 200:
            rows = r.json()
            if rows:
                info["in_toi_catalog"] = True
                info["toi_entries"] = rows
    except Exception:
        pass

    # 2. CDS SIMBAD coordinate cross-match (18 arcsec cone)
    if ra is not None and dec is not None:
        try:
            adql = (
                "SELECT TOP 3 main_id, otype, otype_txt "
                "FROM basic "
                f"WHERE CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra:.6f}, {dec:.6f}, 0.005)) = 1"
            )
            r = httpx.get(
                "https://simbad.cds.unistra.fr/simbad/sim-tap/sync",
                params={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "json", "QUERY": adql},
                timeout=timeout,
            )
            if r.status_code == 200:
                data = r.json().get("data", [])
                if data:
                    main_id, otype, otype_txt = data[0][0], str(data[0][1] or ""), str(data[0][2] or "")
                    info["simbad_main_id"] = main_id
                    info["simbad_otype"] = f"{otype} ({otype_txt})" if otype_txt else otype
                    info["is_known_eb_in_simbad"] = any(
                        tok in (otype + " " + otype_txt).upper() for tok in ("EB", "ECLIPSING", "ALGOL", "BETA LYR", "W UMA")
                    )
        except Exception:
            pass

    return info
