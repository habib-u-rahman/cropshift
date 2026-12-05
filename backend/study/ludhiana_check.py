"""RQ1 correction #3: is Ludhiana's -1.46 C/decade Tmax trend (rice season,
NDVI-detected window) real, or a POWER data artifact?

Computes the Tmax trend four ways:
  (a) annual calendar-year means (not season-specific)
  (b) each NDVI-detected season window (reusing climate_stats)
  (c) ERA5-Land (Open-Meteo archive) at the same point, annual means
  (d) NASA POWER at the 4 grid cells neighbouring the chosen point

...and runs a Pettitt (1979) change-point test on the POWER annual series
to check for a step-discontinuity (e.g. a reanalysis-version artifact)
that Mann-Kendall's monotonic-trend test can't distinguish from a real
gradual trend.

Run from backend/: python -m study.ludhiana_check
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from app.clients.power_client import latest_full_year
from app.science.trend_stats import mann_kendall_test, pettitt_test, sens_slope
from study import climate_stats, era5, jsoncache
from study.config import PERIOD1_START, RESULTS_DIR
from study.power_fetch import fetch_power

LAT, LON = 30.80, 75.95
ELEVATION_M = 254.0  # from rq1_sites.csv

# The chosen point sits in the POWER grid cell centered (31.0, 76.25);
# empirically mapped (2026-12-05) by scanning power.larc.nasa.gov's daily
# point API in 0.025-degree steps around (30.80, 75.95): the returned value
# changes at lat=30.75 (cell boundary, consistent with the standard 0.5-deg
# MERRA-2-derived lat grid, centers at integer/half-integer degrees) and at
# lon=75.9375 (consistent with the native 0.625-deg MERRA-2 lon grid,
# centers at multiples of 0.625 from -180). The 4 grid cells adjacent to
# (31.0, 76.25) are used as "neighbouring POWER grid cells" below.
CENTER = (31.0, 76.25)
NEIGHBOURS = {
    "south": (30.5, 76.25),
    "north": (31.5, 76.25),
    "west": (31.0, 75.625),
    "east": (31.0, 76.875),
}


def annual_tmax_series(power_series: dict) -> dict[int, float]:
    by_year: dict[int, list[float]] = {}
    for date_str, v in power_series["T2M_MAX"].items():
        if v is None:
            continue
        year = int(date_str[0:4])
        by_year.setdefault(year, []).append(v)
    return {y: float(np.mean(vals)) for y, vals in by_year.items() if len(vals) >= 300}  # drop partial years


def mk_and_sen(annual: dict[int, float]) -> dict:
    years = sorted(annual)
    values = [annual[y] for y in years]
    if len(values) < 4:
        return {"trend": "no trend", "p_value": None, "sen_slope_per_decade": None, "years": years, "values": values}
    mk = mann_kendall_test(values)
    slope = sens_slope(values, years)
    return {
        "trend": mk["trend"],
        "p_value": mk["p_value"],
        "sen_slope_per_decade": round(slope * 10, 4) if slope is not None else None,
        "years": years,
        "values": values,
    }


async def main() -> None:
    end_year = latest_full_year()
    report: dict = {}

    # (a) annual calendar-year means at the chosen point, POWER
    power = await fetch_power(LAT, LON, PERIOD1_START, end_year)
    assert power.get("ok"), power.get("error")
    annual_power = annual_tmax_series(power["series"])
    report["a_annual_power_chosen_point"] = mk_and_sen(annual_power)

    # (b) each NDVI-detected season window, chosen point (recompute from the
    # cached full NDVI series + sites.json candidate_crops, same as run_sites.py)
    with open("study/sites.json", encoding="utf-8") as f:
        sites = json.load(f)
    ludhiana_site = next(s for s in sites if s["id"] == "ludhiana_in")
    ndvi_cached = jsoncache.load("ndvi_full_raw", f"{LAT}_{LON}_2001_{end_year}")
    seasons = climate_stats.detect_seasons(ndvi_cached["points"], ludhiana_site["candidate_crops"]) if ndvi_cached else []
    report["b_season_windows"] = {}
    for season in seasons:
        series = climate_stats.compute_season_year_series(power["series"], season, LAT, ELEVATION_M)
        by_year_tmax = {y: float(np.mean(b["tmax"])) for y, b in series.items() if b["tmax"]}
        report["b_season_windows"][f"{season['label']}_{season['crop_id']}"] = {
            "window": f"{season['start_month']}/{season['start_day']} - {season['end_month']}/{season['end_day']}",
            **mk_and_sen(by_year_tmax),
        }

    # (c) ERA5-Land, annual means, chosen point
    era5_result = await era5.fetch_era5_daily(LAT, LON, f"{PERIOD1_START}-01-01", f"{end_year}-12-31")
    assert era5_result.get("ok"), era5_result.get("error")
    by_year_era5: dict[int, list[float]] = {}
    for iso, v in era5_result["series"]["tmax"].items():
        if v is None:
            continue
        by_year_era5.setdefault(dt.date.fromisoformat(iso).year, []).append(v)
    annual_era5 = {y: float(np.mean(vals)) for y, vals in by_year_era5.items() if len(vals) >= 300}
    report["c_annual_era5_chosen_point"] = mk_and_sen(annual_era5)

    # (d) POWER at the 4 neighbouring grid cells
    report["d_neighbouring_power_cells"] = {}
    for name, (nlat, nlon) in NEIGHBOURS.items():
        npower = await fetch_power(nlat, nlon, PERIOD1_START, end_year)
        if not npower.get("ok"):
            report["d_neighbouring_power_cells"][name] = {"error": npower.get("error")}
            continue
        annual_n = annual_tmax_series(npower["series"])
        report["d_neighbouring_power_cells"][name] = {"lat": nlat, "lon": nlon, **mk_and_sen(annual_n)}

    # Pettitt change-point test on the chosen point's annual POWER series
    years_sorted = sorted(annual_power)
    values_sorted = [annual_power[y] for y in years_sorted]
    pettitt = pettitt_test(values_sorted)
    if pettitt["change_year_index"] is not None:
        pettitt["break_before_year"] = years_sorted[pettitt["change_year_index"]]
        pettitt["mean_before"] = round(float(np.mean(values_sorted[: pettitt["change_year_index"]])), 3)
        pettitt["mean_after"] = round(float(np.mean(values_sorted[pettitt["change_year_index"] :])), 3)
    report["pettitt_power_chosen_point"] = pettitt

    with open(RESULTS_DIR / "ludhiana_tmax_check.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)

    # Plot: POWER annual Tmax at chosen point + neighbours, with the Pettitt break marked
    fig, ax = plt.subplots(figsize=(10, 5), dpi=150)
    ax.plot(years_sorted, values_sorted, marker="o", label="chosen point (30.80, 75.95)", color="#1b1b1b", linewidth=2)
    for name, data in report["d_neighbouring_power_cells"].items():
        if "years" in data:
            ax.plot(data["years"], data["values"], marker=".", alpha=0.6, label=f"neighbour: {name} ({data['lat']},{data['lon']})")
    ax.plot(years_sorted, annual_era5[y] if False else [annual_era5.get(y, np.nan) for y in years_sorted], marker="x", linestyle="--", color="#b2182b", label="ERA5-Land, chosen point")
    if pettitt["change_year_index"] is not None:
        ax.axvline(pettitt["break_before_year"], color="red", linestyle=":", label=f"Pettitt break (p={pettitt['p_value']})")
    ax.set_xlabel("Year")
    ax.set_ylabel("Annual mean Tmax (C)")
    ax.set_title("Ludhiana: annual mean Tmax, POWER chosen point vs. 4 neighbours vs. ERA5-Land")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "fig_ludhiana_tmax_check.png", dpi=150)
    plt.close(fig)

    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
