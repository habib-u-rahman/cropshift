"""Step 1: pick a real-cropland point per site using MODIS MOD13Q1 NDVI.

For each site, try its candidate points (sites.json) in order, up to
MAX_CANDIDATES_PER_SITE. A candidate passes if its 2020-2024 NDVI peak
exceeds the water-regime-appropriate threshold (0.5 irrigated, 0.4
rainfed/supplementary). The first passing candidate is chosen; all tried
candidates (pass or fail) are recorded with their NDVI evidence.
"""

from __future__ import annotations

from app.clients.modis_client import fetch_ndvi_timeseries
from study import jsoncache
from study.config import (
    MAX_CANDIDATES_PER_SITE,
    NDVI_PEAK_MIN_IRRIGATED,
    NDVI_PEAK_MIN_RAINFED,
    SITE_SELECTION_NDVI_YEARS,
)

NAMESPACE = "ndvi_selection_raw"


def _threshold_for(water_regime: str) -> float:
    return NDVI_PEAK_MIN_RAINFED if water_regime in ("rainfed", "supplementary") else NDVI_PEAK_MIN_IRRIGATED


async def _fetch_candidate_ndvi(lat: float, lon: float) -> dict:
    start_year, end_year = SITE_SELECTION_NDVI_YEARS
    start_date = f"{start_year}-01-01"
    end_date = f"{end_year}-12-31"
    key = f"{round(lat, 4)}_{round(lon, 4)}_{start_year}_{end_year}"

    cached = jsoncache.load(NAMESPACE, key)
    if cached is not None:
        return cached

    result = await fetch_ndvi_timeseries(lat, lon, start_date, end_date)
    if result.get("ok") and not result.get("failed_windows"):
        jsoncache.save(NAMESPACE, key, result)
    return result


def _evaluate_ndvi(ndvi_result: dict) -> dict:
    if not ndvi_result.get("ok"):
        return {"ok": False, "error": ndvi_result.get("error", "unknown error")}

    usable = [p["ndvi"] for p in ndvi_result["points"] if p["usable"]]
    n_total = len(ndvi_result["points"])
    if not usable:
        return {"ok": False, "error": "no usable (quality-filtered) composites in window", "n_points": n_total}

    peak = max(usable)
    trough = min(usable)
    return {
        "ok": True,
        "n_points": n_total,
        "n_usable": len(usable),
        "peak_ndvi": round(peak, 4),
        "trough_ndvi": round(trough, 4),
        "amplitude": round(peak - trough, 4),
        "mean_ndvi": round(sum(usable) / len(usable), 4),
    }


async def select_site_point(site: dict) -> dict:
    """Returns the site-selection record: chosen point (or None), all
    candidates tried with their evidence, and the threshold applied."""
    threshold = _threshold_for(site["water_regime"])
    candidates = site["candidates"][:MAX_CANDIDATES_PER_SITE]

    tried = []
    chosen = None
    for cand in candidates:
        ndvi_result = await _fetch_candidate_ndvi(cand["lat"], cand["lon"])
        evidence = _evaluate_ndvi(ndvi_result)
        passed = bool(evidence.get("ok") and evidence.get("peak_ndvi", 0) > threshold)
        record = {
            "lat": cand["lat"],
            "lon": cand["lon"],
            "label": cand.get("label"),
            "evidence": evidence,
            "threshold_applied": threshold,
            "passed": passed,
        }
        tried.append(record)
        if passed:
            chosen = record
            break

    if chosen is None:
        # Fall back to the candidate with the highest observed peak NDVI
        # (if any succeeded at all) so downstream steps still have a point,
        # flagged as marginal rather than silently dropping the site.
        scored = [t for t in tried if t["evidence"].get("ok")]
        fallback = max(scored, key=lambda t: t["evidence"]["peak_ndvi"]) if scored else tried[0] if tried else None
        selection_status = "marginal_fallback" if fallback else "all_candidates_failed"
    else:
        fallback = None
        selection_status = "ok"

    return {
        "site_id": site["id"],
        "water_regime": site["water_regime"],
        "threshold_applied": threshold,
        "ndvi_years": list(SITE_SELECTION_NDVI_YEARS),
        "selection_status": selection_status,
        "chosen": chosen or fallback,
        "candidates_tried": tried,
    }
