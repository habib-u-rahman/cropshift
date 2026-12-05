"""Fetch the full 2001-latest MOD13Q1 NDVI series for a chosen site point.
Used by both season detection (climate_stats.py) and cropping-intensity
peak counting (crop_intensity.py) so the slow ORNL pull happens once."""

from __future__ import annotations

from app.clients.modis_client import fetch_ndvi_timeseries
from app.clients.power_client import latest_full_year
from study import jsoncache
from study.config import NDVI_FULL_SERIES_START_YEAR

NAMESPACE = "ndvi_full_raw"


async def fetch_full_ndvi(lat: float, lon: float) -> dict:
    end_year = latest_full_year()
    start_date = f"{NDVI_FULL_SERIES_START_YEAR}-01-01"
    end_date = f"{end_year}-12-31"
    key = f"{round(lat, 4)}_{round(lon, 4)}_{NDVI_FULL_SERIES_START_YEAR}_{end_year}"

    cached = jsoncache.load(NAMESPACE, key)
    if cached is not None:
        return cached

    result = await fetch_ndvi_timeseries(lat, lon, start_date, end_date)
    # Never permanently cache a result with failed_windows -- a resumed run
    # should get another chance at the gap instead of being stuck with it
    # (see app.clients.modis_client for the ORNL rate-limit root cause this
    # guards against).
    if result.get("ok") and not result.get("failed_windows"):
        jsoncache.save(NAMESPACE, key, result)
    return result
