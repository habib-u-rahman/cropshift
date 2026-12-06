"""Thin wrapper around app.clients.soilgrids_client.fetch_soil_profile that
adds a permanent (study-local) cache on top of the app's own 7-day-TTL
cache, so a multi-site study run stays resumable regardless of how long
it's been (mirrors study/power_fetch.py)."""

from __future__ import annotations

from app.clients.soilgrids_client import fetch_soil_profile
from study import jsoncache

NAMESPACE = "soil_raw"


async def fetch_soil(lat: float, lon: float) -> dict:
    key = f"{round(lat, 4)}_{round(lon, 4)}"
    cached = jsoncache.load(NAMESPACE, key)
    if cached is not None:
        return cached

    result = await fetch_soil_profile(lat, lon)
    if result.get("ok"):
        jsoncache.save(NAMESPACE, key, result)
    return result
