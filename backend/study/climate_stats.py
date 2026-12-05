"""Step 2 & 3-prep: detect growing season(s) from the NDVI annual cycle, then
compute per-season P1 (2001-2012) vs P2 (2013-latest) climate stats, change
significance (Mann-Whitney), and full-series trend (Mann-Kendall + Sen's
slope) -- using the app's own ET0 and trend_stats modules.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

import numpy as np
from scipy.signal import find_peaks
from scipy.stats import mannwhitneyu

from app.data.crop_repo import crops_by_id
from app.science.et0 import et0_penman_monteith
from app.science.trend_stats import mann_kendall_test, sens_slope
from study.config import (
    HEAT_FIXED_THRESHOLD_C,
    NDVI_PEAK_MIN_DISTANCE_DAYS,
    NDVI_PEAK_PROMINENCE_FRACTION,
    NDVI_PEAK_PROMINENCE_MIN_ABS,
    PERIOD1_END,
    PERIOD1_START,
    PERIOD2_START,
    STUDY_VARIABLES,
)


def _doy(date: dt.date) -> int:
    return min(date.timetuple().tm_yday, 365)


def _build_ndvi_doy_climatology(ndvi_points: list[dict]) -> np.ndarray:
    sums = np.zeros(365)
    counts = np.zeros(365)
    for p in ndvi_points:
        if not p.get("usable") or p.get("ndvi") is None:
            continue
        d = dt.date.fromisoformat(p["calendar_date"])
        i = _doy(d) - 1
        sums[i] += p["ndvi"]
        counts[i] += 1
    clim = np.full(365, np.nan)
    has_data = counts > 0
    clim[has_data] = sums[has_data] / counts[has_data]
    return clim


def _interpolate_circular(clim: np.ndarray) -> np.ndarray | None:
    idx = np.arange(365)
    known = ~np.isnan(clim)
    if known.sum() < 6:
        return None
    x = np.concatenate([idx[known] - 365, idx[known], idx[known] + 365])
    y = np.concatenate([clim[known], clim[known], clim[known]])
    order = np.argsort(x)
    return np.interp(idx, x[order], y[order])


def _smooth_circular(y: np.ndarray, window: int = 9) -> np.ndarray:
    y_ext = np.concatenate([y[-window:], y, y[:window]])
    kernel = np.ones(window) / window
    sm = np.convolve(y_ext, kernel, mode="same")
    return sm[window : window + len(y)]


def _doy_to_month_day(doy: int) -> tuple[int, int]:
    d = dt.date(2001, 1, 1) + dt.timedelta(days=(doy - 1) % 365)
    return d.month, d.day


def climatological_trough_doy(ndvi_points: list[dict]) -> int | None:
    """Day-of-year (1-365) of this site's lowest point in the smoothed
    multi-year NDVI climatology -- i.e. the middle of its fallow/inter-season
    gap. Used by crop_intensity.compute_peaks_per_year as the "cropping
    year" boundary instead of the calendar Jan 1 cut: a single-season site
    whose one annual peak happens to fall in late December one cycle and
    early January the next (common for any crop sown around the winter
    solstice, e.g. Mediterranean rainfed wheat) gets that peak assigned to
    two DIFFERENT calendar years with a year of nothing in between -- a
    false "0 peaks" year -- purely because Jan 1 is a bad place to cut this
    particular site's cycle. Anchoring the cut at the trough instead (where
    NDVI is lowest and least likely to have a peak land near the boundary)
    removes that artifact without needing per-site hand-tuning. Returns
    None if there isn't enough data to build a climatology."""
    clim = _build_ndvi_doy_climatology(ndvi_points)
    smooth_input = _interpolate_circular(clim)
    if smooth_input is None:
        return None
    smoothed = _smooth_circular(smooth_input, window=9)
    return int(np.argmin(smoothed)) + 1  # argmin is 0-indexed doy-1


def detect_seasons(ndvi_points: list[dict], candidate_crop_ids: list[str]) -> list[dict]:
    """Returns up to len(candidate_crop_ids) season windows, ordered by peak
    NDVI descending (primary season first), each mapped to one candidate
    crop id. Falls back to a single whole-year window (first crop id) if no
    clear seasonal cycle is detected."""

    clim = _build_ndvi_doy_climatology(ndvi_points)
    smooth_input = _interpolate_circular(clim)

    fallback = [
        {
            "label": "season_1",
            "crop_id": candidate_crop_ids[0],
            "start_doy": 1,
            "end_doy": 365,
            "start_month": 1,
            "start_day": 1,
            "end_month": 12,
            "end_day": 31,
            "peak_doy": None,
            "peak_ndvi": None,
            "detection": "fallback_whole_year_no_clear_cycle",
        }
    ]

    if smooth_input is None:
        return fallback

    smoothed = _smooth_circular(smooth_input, window=9)
    tiled = np.concatenate([smoothed, smoothed])

    # Same adaptive-prominence rule as crop_intensity.compute_peaks_per_year
    # (see study/config.py), scaled to this site's own climatological
    # amplitude instead of a fixed absolute NDVI value.
    amplitude = float(np.nanpercentile(smoothed, 95) - np.nanpercentile(smoothed, 5))
    prominence = max(NDVI_PEAK_PROMINENCE_MIN_ABS, NDVI_PEAK_PROMINENCE_FRACTION * amplitude)

    peak_idx, props = find_peaks(tiled, prominence=prominence, distance=NDVI_PEAK_MIN_DISTANCE_DAYS)
    primary = [(int(p), float(props["prominences"][i])) for i, p in enumerate(peak_idx) if 365 <= p < 730]
    if not primary:
        return fallback

    trough_idx, _ = find_peaks(-tiled, distance=20)

    def bounding_window(peak_pos: int) -> tuple[int, int]:
        before = trough_idx[trough_idx < peak_pos]
        after = trough_idx[trough_idx > peak_pos]
        start = int(before.max()) if before.size else peak_pos - 60
        end = int(after.min()) if after.size else peak_pos + 60
        return start, end

    # Rank by prominence (= genuine seasonal peak strength), keep at most
    # len(candidate_crop_ids) distinct seasons.
    primary.sort(key=lambda t: t[1], reverse=True)
    n_seasons = min(len(primary), len(candidate_crop_ids), 2)

    seasons = []
    for rank in range(n_seasons):
        peak_pos, prominence = primary[rank]
        start_pos, end_pos = bounding_window(peak_pos)
        start_doy = (start_pos % 365) + 1
        end_doy = (end_pos % 365) + 1
        peak_doy = (peak_pos % 365) + 1
        sm, sd = _doy_to_month_day(start_doy)
        em, ed = _doy_to_month_day(end_doy)
        seasons.append(
            {
                "label": f"season_{rank + 1}",
                "crop_id": candidate_crop_ids[rank],
                "start_doy": start_doy,
                "end_doy": end_doy,
                "start_month": sm,
                "start_day": sd,
                "end_month": em,
                "end_day": ed,
                "peak_doy": peak_doy,
                "peak_ndvi": round(float(smoothed[peak_pos % 365]), 4),
                "prominence": round(prominence, 4),
                "detection": "ndvi_annual_cycle_peak",
            }
        )

    # Order output by calendar start_doy for readability, not by rank.
    seasons.sort(key=lambda s: s["start_doy"])
    for i, s in enumerate(seasons):
        s["label"] = f"season_{i + 1}"
    return seasons


def _in_season(date: dt.date, start_doy: int, end_doy: int) -> bool:
    doy = _doy(date)
    if start_doy <= end_doy:
        return start_doy <= doy <= end_doy
    return doy >= start_doy or doy <= end_doy


def _season_year(date: dt.date, start_doy: int, end_doy: int) -> int:
    if start_doy <= end_doy:
        return date.year
    doy = _doy(date)
    return date.year if doy >= start_doy else date.year - 1


def _parse_power_date(date_str: str) -> dt.date:
    return dt.date(int(date_str[0:4]), int(date_str[4:6]), int(date_str[6:8]))


def _mean(xs: list[float]) -> float | None:
    return round(float(np.mean(xs)), 4) if xs else None


def _cv_pct(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = np.mean(xs)
    if m == 0:
        return None
    return round(100 * float(np.std(xs, ddof=1)) / m, 2)


def compute_season_year_series(
    power_series: dict[str, dict[str, float | None]],
    season: dict,
    lat: float,
    elevation_m: float,
) -> dict[int, dict]:
    """One pass over the full POWER daily series, bucketing every day that
    falls in `season` into its season-year, returning
    {season_year: {"tmax": [...], "tmin": [...], "precip_sum": float,
                    "gwetroot": [...], "et0_sum": float,
                    "heat_days_crop": int, "heat_days_35": int}}."""

    crop = crops_by_id().get(season["crop_id"])
    critical_temp_c = crop["critical_temp_c"] if crop else HEAT_FIXED_THRESHOLD_C

    tmax_s = power_series["T2M_MAX"]
    tmin_s = power_series["T2M_MIN"]
    precip_s = power_series["PRECTOTCORR"]
    gwetroot_s = power_series["GWETROOT"]
    rh_s = power_series["RH2M"]
    wind_s = power_series["WS2M"]
    solar_s = power_series["ALLSKY_SFC_SW_DWN"]

    buckets: dict[int, dict] = defaultdict(
        lambda: {"tmax": [], "tmin": [], "precip_sum": 0.0, "gwetroot": [], "et0_sum": 0.0, "heat_days_crop": 0, "heat_days_35": 0, "n_days": 0}
    )

    for date_str, tmax in tmax_s.items():
        date = _parse_power_date(date_str)
        if not _in_season(date, season["start_doy"], season["end_doy"]):
            continue

        sy = _season_year(date, season["start_doy"], season["end_doy"])
        b = buckets[sy]
        b["n_days"] += 1

        tmin = tmin_s.get(date_str)
        precip = precip_s.get(date_str)
        gwetroot = gwetroot_s.get(date_str)
        rh = rh_s.get(date_str)
        wind = wind_s.get(date_str)
        solar = solar_s.get(date_str)

        if tmax is not None:
            b["tmax"].append(tmax)
            if tmax > critical_temp_c:
                b["heat_days_crop"] += 1
            if tmax > HEAT_FIXED_THRESHOLD_C:
                b["heat_days_35"] += 1
        if tmin is not None:
            b["tmin"].append(tmin)
        if precip is not None:
            b["precip_sum"] += precip
        if gwetroot is not None:
            b["gwetroot"].append(gwetroot)
        if tmax is not None and tmin is not None and rh is not None and wind is not None and solar is not None:
            doy = _doy(date)
            et0 = et0_penman_monteith(tmax, tmin, rh, wind, solar, doy, lat, elevation_m)
            b["et0_sum"] += et0

    # A wrapping season's first and last season-year can be truncated by the
    # fetched POWER date range (e.g. a Nov-Apr season's first season-year is
    # missing its Nov-Dec half if the series starts the following January).
    # Drop any season-year with materially less than a full season's worth
    # of days so a half-season doesn't masquerade as a real (biased) year.
    season_length_days = (season["end_doy"] - season["start_doy"]) % 365 + 1
    min_days = int(0.9 * season_length_days)
    complete = {sy: b for sy, b in buckets.items() if b["n_days"] >= min_days}
    return complete


def _period_values(season_year_series: dict[int, dict], field: str, start_year: int, end_year: int) -> dict[int, float]:
    out = {}
    for sy, b in season_year_series.items():
        if not (start_year <= sy <= end_year):
            continue
        if field in ("precip_sum", "et0_sum", "heat_days_crop", "heat_days_35"):
            out[sy] = b[field]
        elif field == "aridity_index":
            out[sy] = (b["precip_sum"] / b["et0_sum"]) if b["et0_sum"] else None
        else:  # mean fields: tmax, tmin, gwetroot
            out[sy] = _mean(b[field])
    return {y: v for y, v in out.items() if v is not None}


FIELD_FOR_VARIABLE = {
    "mean_tmax_c": "tmax",
    "mean_tmin_c": "tmin",
    "heat_days_crop_threshold": "heat_days_crop",
    "heat_days_gt35c": "heat_days_35",
    "seasonal_rainfall_mm": "precip_sum",
    "mean_gwetroot": "gwetroot",
    "et0_pm_mm": "et0_sum",
    "aridity_index": "aridity_index",
}


def analyze_season(season_year_series: dict[int, dict], latest_full_year_val: int) -> dict:
    """Per-variable P1 vs P2 means + Mann-Whitney + full-series Mann-Kendall
    + Sen's slope/decade. Returns raw (uncorrected) p-values; BH correction
    is applied globally afterwards across all sites/seasons/variables."""

    result = {}
    for var in STUDY_VARIABLES:
        field = FIELD_FOR_VARIABLE[var]
        p1_vals = _period_values(season_year_series, field, PERIOD1_START, PERIOD1_END)
        p2_vals = _period_values(season_year_series, field, PERIOD2_START, latest_full_year_val)
        full_vals = _period_values(season_year_series, field, PERIOD1_START, latest_full_year_val)

        p1_list = list(p1_vals.values())
        p2_list = list(p2_vals.values())

        p1_mean = _mean(p1_list)
        p2_mean = _mean(p2_list)
        delta = round(p2_mean - p1_mean, 4) if (p1_mean is not None and p2_mean is not None) else None

        if len(p1_list) >= 3 and len(p2_list) >= 3:
            try:
                _, mw_p = mannwhitneyu(p1_list, p2_list, alternative="two-sided")
                mw_p = round(float(mw_p), 6)
            except ValueError:
                mw_p = None
        else:
            mw_p = None

        years_sorted = sorted(full_vals)
        values_sorted = [full_vals[y] for y in years_sorted]
        if len(values_sorted) >= 4:
            mk = mann_kendall_test(values_sorted)
            slope_per_year = sens_slope(values_sorted, years_sorted)
            slope_per_decade = round(slope_per_year * 10, 5) if slope_per_year is not None else None
        else:
            mk = {"trend": "no trend", "p_value": None}
            slope_per_decade = None

        rainfall_cv_p1 = _cv_pct(p1_list) if var == "seasonal_rainfall_mm" else None
        rainfall_cv_p2 = _cv_pct(p2_list) if var == "seasonal_rainfall_mm" else None

        result[var] = {
            "p1_mean": p1_mean,
            "p2_mean": p2_mean,
            "delta": delta,
            "n_years_p1": len(p1_list),
            "n_years_p2": len(p2_list),
            "mw_p_raw": mw_p,
            "mk_trend": mk["trend"],
            "mk_p_raw": mk["p_value"],
            "sen_slope_per_decade": slope_per_decade,
            "cv_pct_p1": rainfall_cv_p1,
            "cv_pct_p2": rainfall_cv_p2,
        }

    return result


# ---------------------------------------------------------------------------
# ERA5-Land cross-check (RQ1 correction #4): the same per-season-year
# bucketing and Mann-Kendall/Sen's-slope trend used above for POWER, applied
# to the Open-Meteo ERA5-Land archive, so every BH-significant POWER trend
# can be checked against an independent reanalysis for the SAME variable
# over the SAME season window. Only tmax/tmin/rainfall are fetched from
# Open-Meteo's archive (study/era5.py), so heat-day counts can be derived
# the same way POWER's are, but soil moisture (gwetroot), ET0, and aridity
# index have no ERA5-Land equivalent fetched here and are not confirmable.
# ---------------------------------------------------------------------------

ERA5_CONFIRMABLE_VARS = [
    "mean_tmax_c",
    "mean_tmin_c",
    "heat_days_crop_threshold",
    "heat_days_gt35c",
    "seasonal_rainfall_mm",
]


def compute_season_year_series_era5(era5_series: dict, season: dict) -> dict[int, dict]:
    """era5_series: {"tmax": {iso_date: v}, "tmin": {...}, "precip": {...}}
    (from study.era5.fetch_era5_daily). Mirrors compute_season_year_series's
    bucketing/completeness rules exactly, so the two are directly comparable."""

    crop = crops_by_id().get(season["crop_id"])
    critical_temp_c = crop["critical_temp_c"] if crop else HEAT_FIXED_THRESHOLD_C

    buckets: dict[int, dict] = defaultdict(
        lambda: {"tmax": [], "tmin": [], "precip_sum": 0.0, "heat_days_crop": 0, "heat_days_35": 0, "n_days": 0}
    )

    for iso, tmax in era5_series["tmax"].items():
        date = dt.date.fromisoformat(iso)
        if not _in_season(date, season["start_doy"], season["end_doy"]):
            continue
        sy = _season_year(date, season["start_doy"], season["end_doy"])
        b = buckets[sy]
        b["n_days"] += 1

        tmin = era5_series["tmin"].get(iso)
        precip = era5_series["precip"].get(iso)

        if tmax is not None:
            b["tmax"].append(tmax)
            if tmax > critical_temp_c:
                b["heat_days_crop"] += 1
            if tmax > HEAT_FIXED_THRESHOLD_C:
                b["heat_days_35"] += 1
        if tmin is not None:
            b["tmin"].append(tmin)
        if precip is not None:
            b["precip_sum"] += precip

    season_length_days = (season["end_doy"] - season["start_doy"]) % 365 + 1
    min_days = int(0.9 * season_length_days)
    return {sy: b for sy, b in buckets.items() if b["n_days"] >= min_days}


def analyze_era5_season(era5_season_year_series: dict[int, dict], latest_full_year_val: int) -> dict:
    """Same shape as analyze_season's per-variable dict, but trend-only
    (no P1-vs-P2 Mann-Whitney comparison -- ERA5's role here is purely as
    an independent check on the POWER full-series Mann-Kendall trend)."""

    result = {}
    for var in ERA5_CONFIRMABLE_VARS:
        field = FIELD_FOR_VARIABLE[var]
        full_vals = _period_values(era5_season_year_series, field, PERIOD1_START, latest_full_year_val)
        years_sorted = sorted(full_vals)
        values_sorted = [full_vals[y] for y in years_sorted]

        if len(values_sorted) >= 4:
            mk = mann_kendall_test(values_sorted)
            slope_per_year = sens_slope(values_sorted, years_sorted)
            slope_per_decade = round(slope_per_year * 10, 5) if slope_per_year is not None else None
        else:
            mk = {"trend": "no trend", "p_value": None}
            slope_per_decade = None

        result[var] = {
            "mk_trend": mk["trend"],
            "mk_p_raw": mk["p_value"],
            "sen_slope_per_decade": slope_per_decade,
            "n_years": len(values_sorted),
        }
    return result


def classify_era5_confirmation(power_sen_slope: float | None, era5_stats: dict | None, era5_alpha: float = 0.05) -> str:
    """Classifies one POWER BH-significant trend against its ERA5 counterpart:
      "confirmed"               -- same sign AND ERA5 Mann-Kendall p < era5_alpha
      "same_sign_not_significant" -- same sign, ERA5 p >= era5_alpha (or ERA5 has no trend/no slope)
      "contradicted"            -- opposite sign
      "not_confirmable"         -- variable has no ERA5 equivalent, or too few ERA5 years
    """
    if era5_stats is None or power_sen_slope is None:
        return "not_confirmable"
    era5_slope = era5_stats.get("sen_slope_per_decade")
    era5_p = era5_stats.get("mk_p_raw")
    if era5_slope is None:
        return "not_confirmable"

    same_sign = (power_sen_slope > 0) == (era5_slope > 0) if (power_sen_slope != 0 and era5_slope != 0) else power_sen_slope == era5_slope == 0
    if not same_sign:
        return "contradicted"
    if era5_p is not None and era5_p < era5_alpha:
        return "confirmed"
    return "same_sign_not_significant"
