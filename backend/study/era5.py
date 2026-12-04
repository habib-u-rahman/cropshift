"""Step 4: ERA5-Land cross-check via the Open-Meteo archive API.

Fetches daily Tmax/Tmin/precipitation for a point and compares against the
site's NASA POWER series: daily Tmax/Tmin Pearson r + bias, monthly rainfall
Pearson r + bias, and whether the sign of the P2-P1 change agrees.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

import numpy as np

from app.core.http import UpstreamError, get_json
from study import jsoncache
from study.config import (
    ERA5_DAILY_VARS,
    ERA5_MAX_RETRIES,
    ERA5_TIMEOUT_SECONDS,
    OPEN_METEO_ARCHIVE_URL,
)

NAMESPACE = "era5_raw"


async def fetch_era5_daily(lat: float, lon: float, start_date: str, end_date: str) -> dict:
    key = f"{round(lat, 4)}_{round(lon, 4)}_{start_date}_{end_date}"
    cached = jsoncache.load(NAMESPACE, key)
    if cached is not None:
        return cached

    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start_date,
        "end_date": end_date,
        "daily": ",".join(ERA5_DAILY_VARS),
        "timezone": "UTC",
    }
    try:
        raw = await get_json(
            OPEN_METEO_ARCHIVE_URL,
            params=params,
            timeout_seconds=ERA5_TIMEOUT_SECONDS,
            max_retries=ERA5_MAX_RETRIES,
        )
    except UpstreamError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        daily = raw["daily"]
        dates = daily["time"]
        series = {
            "tmax": dict(zip(dates, daily["temperature_2m_max"])),
            "tmin": dict(zip(dates, daily["temperature_2m_min"])),
            "precip": dict(zip(dates, daily["precipitation_sum"])),
        }
    except (KeyError, TypeError) as exc:
        return {"ok": False, "error": f"unexpected Open-Meteo response shape: {exc}"}

    result = {"ok": True, "elevation_m": raw.get("elevation"), "series": series}
    jsoncache.save(NAMESPACE, key, result)
    return result


def _power_date_to_iso(date_str: str) -> str:
    return f"{date_str[0:4]}-{date_str[4:6]}-{date_str[6:8]}"


def _pearson_and_bias(a: list[float], b: list[float]) -> dict:
    """a = POWER (reference), b = ERA5. bias = mean(b - a)."""
    if len(a) < 3:
        return {"r": None, "bias": None, "n": len(a)}
    a_arr, b_arr = np.asarray(a), np.asarray(b)
    if np.std(a_arr) == 0 or np.std(b_arr) == 0:
        r = None
    else:
        r = float(np.corrcoef(a_arr, b_arr)[0, 1])
    bias = float(np.mean(b_arr - a_arr))
    return {"r": round(r, 4) if r is not None else None, "bias": round(bias, 3), "n": len(a)}


def cross_check_power_era5(power_series: dict, era5_series: dict) -> dict:
    """power_series: {"T2M_MAX": {...}, "T2M_MIN": {...}, "PRECTOTCORR": {...}} (POWER-date-keyed).
    era5_series: {"tmax": {iso_date: v}, "tmin": {...}, "precip": {...}}."""
    tmax_pairs, tmin_pairs = [], []
    for date_str, p_tmax in power_series["T2M_MAX"].items():
        iso = _power_date_to_iso(date_str)
        p_tmin = power_series["T2M_MIN"].get(date_str)
        e_tmax = era5_series["tmax"].get(iso)
        e_tmin = era5_series["tmin"].get(iso)
        if p_tmax is not None and e_tmax is not None:
            tmax_pairs.append((p_tmax, e_tmax))
        if p_tmin is not None and e_tmin is not None:
            tmin_pairs.append((p_tmin, e_tmin))

    tmax_stats = _pearson_and_bias([p for p, _ in tmax_pairs], [e for _, e in tmax_pairs])
    tmin_stats = _pearson_and_bias([p for p, _ in tmin_pairs], [e for _, e in tmin_pairs])

    # Monthly rainfall totals, matched by (year, month).
    power_monthly: dict[tuple[int, int], float] = defaultdict(float)
    era5_monthly: dict[tuple[int, int], float] = defaultdict(float)
    power_months_seen, era5_months_seen = set(), set()

    for date_str, v in power_series["PRECTOTCORR"].items():
        if v is None:
            continue
        d = dt.date(int(date_str[0:4]), int(date_str[4:6]), int(date_str[6:8]))
        ym = (d.year, d.month)
        power_monthly[ym] += v
        power_months_seen.add(ym)

    for iso, v in era5_series["precip"].items():
        if v is None:
            continue
        d = dt.date.fromisoformat(iso)
        ym = (d.year, d.month)
        era5_monthly[ym] += v
        era5_months_seen.add(ym)

    common_months = sorted(power_months_seen & era5_months_seen)
    rain_pairs = [(power_monthly[ym], era5_monthly[ym]) for ym in common_months]
    rain_stats = _pearson_and_bias([p for p, _ in rain_pairs], [e for _, e in rain_pairs])

    return {
        "daily_tmax": tmax_stats,
        "daily_tmin": tmin_stats,
        "monthly_rainfall": rain_stats,
        "n_common_months": len(common_months),
    }


def _annual_means(date_keyed: dict[str, float | None], parse_date, agg: str, p1_start: int, p1_end: int, p2_start: int, p2_end: int) -> dict:
    by_year_vals: dict[int, list[float]] = defaultdict(list)
    for key, v in date_keyed.items():
        if v is None:
            continue
        year = parse_date(key).year
        by_year_vals[year].append(v)

    def period_mean(start: int, end: int) -> float | None:
        vals = []
        for y in range(start, end + 1):
            if y not in by_year_vals:
                continue
            yearly = sum(by_year_vals[y]) if agg == "sum" else sum(by_year_vals[y]) / len(by_year_vals[y])
            vals.append(yearly)
        return round(float(np.mean(vals)), 3) if vals else None

    p1 = period_mean(p1_start, p1_end)
    p2 = period_mean(p2_start, p2_end)
    delta = round(p2 - p1, 3) if (p1 is not None and p2 is not None) else None
    return {"p1": p1, "p2": p2, "delta": delta}


def annual_change_sign_agreement(
    power_series: dict, era5_series: dict, p1_start: int, p1_end: int, p2_start: int, p2_end: int
) -> dict:
    """Calendar-year (not season-aware) P2-P1 change in mean Tmax and total
    annual rainfall, computed independently from POWER and from ERA5, with a
    sign-agreement flag. This is a coarse, source-agnostic cross-check --
    the per-season POWER analysis (step 2) is the primary result."""

    def power_date(d):
        return dt.date(int(d[0:4]), int(d[4:6]), int(d[6:8]))

    def iso_date(d):
        return dt.date.fromisoformat(d)

    power_tmax = _annual_means(power_series["T2M_MAX"], power_date, "mean", p1_start, p1_end, p2_start, p2_end)
    era5_tmax = _annual_means(era5_series["tmax"], iso_date, "mean", p1_start, p1_end, p2_start, p2_end)
    power_rain = _annual_means(power_series["PRECTOTCORR"], power_date, "sum", p1_start, p1_end, p2_start, p2_end)
    era5_rain = _annual_means(era5_series["precip"], iso_date, "sum", p1_start, p1_end, p2_start, p2_end)

    def sign(x):
        if x is None:
            return 0
        return (x > 0) - (x < 0)

    return {
        "annual_mean_tmax": {
            "power": power_tmax,
            "era5": era5_tmax,
            "sign_agrees": sign(power_tmax["delta"]) == sign(era5_tmax["delta"]),
        },
        "annual_rainfall": {
            "power": power_rain,
            "era5": era5_rain,
            "sign_agrees": sign(power_rain["delta"]) == sign(era5_rain["delta"]),
        },
    }
