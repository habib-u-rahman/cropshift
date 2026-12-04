"""Step 3: MODIS cropping intensity (NDVI peaks/year), 2001-latest, and its
Mann-Kendall trend + Sen's slope per decade.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
from scipy.signal import find_peaks

from app.science.trend_stats import mann_kendall_test, sens_slope
from study.config import NDVI_PEAK_PROMINENCE


def _usable_series(ndvi_points: list[dict]) -> list[tuple[dt.date, float]]:
    out = [
        (dt.date.fromisoformat(p["calendar_date"]), p["ndvi"])
        for p in ndvi_points
        if p.get("usable") and p.get("ndvi") is not None
    ]
    out.sort(key=lambda t: t[0])
    return out


def compute_peaks_per_year(ndvi_points: list[dict]) -> dict:
    """Interpolates the usable NDVI series to daily resolution (gap-filling
    the 16-day composite spacing), then counts distinct growing-season
    peaks per calendar year via scipy.signal.find_peaks. Returns
    {"peaks_per_year": {year: count}, "mk_trend": ..., "mk_p_raw": ...,
     "sen_slope_per_decade": ...}."""

    series = _usable_series(ndvi_points)
    if len(series) < 10:
        return {"ok": False, "error": "too few usable NDVI composites for peak counting"}

    t0 = series[0][0]
    days = np.array([(d - t0).days for d, _ in series], dtype=float)
    values = np.array([v for _, v in series], dtype=float)

    daily_days = np.arange(0, int(days[-1]) + 1)
    daily_values = np.interp(daily_days, days, values)

    peak_idx, props = find_peaks(daily_values, prominence=NDVI_PEAK_PROMINENCE, distance=60)
    peak_dates = [t0 + dt.timedelta(days=int(i)) for i in peak_idx]

    peaks_per_year: dict[int, int] = {}
    first_year, last_year = series[0][0].year, series[-1][0].year
    for y in range(first_year, last_year + 1):
        peaks_per_year[y] = 0
    for d in peak_dates:
        peaks_per_year[d.year] = peaks_per_year.get(d.year, 0) + 1

    # Drop the first/last partial calendar year (composite coverage usually
    # doesn't start Jan 1 / end Dec 31) so a truncated year doesn't look like
    # a drop in cropping intensity.
    usable_years = sorted(peaks_per_year)
    if len(usable_years) > 2:
        usable_years = usable_years[1:-1]

    years = usable_years
    values_by_year = [peaks_per_year[y] for y in years]

    if len(values_by_year) >= 4:
        mk = mann_kendall_test([float(v) for v in values_by_year])
        slope_per_year = sens_slope([float(v) for v in values_by_year], years)
        slope_per_decade = round(slope_per_year * 10, 5) if slope_per_year is not None else None
    else:
        mk = {"trend": "no trend", "p_value": None}
        slope_per_decade = None

    return {
        "ok": True,
        "peaks_per_year": {y: peaks_per_year[y] for y in years},
        "mean_peaks_per_year": round(float(np.mean(values_by_year)), 3) if values_by_year else None,
        "mk_trend": mk["trend"],
        "mk_p_raw": mk["p_value"],
        "sen_slope_per_decade": slope_per_decade,
    }
