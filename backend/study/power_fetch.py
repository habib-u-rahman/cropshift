"""Thin wrapper around app.clients.power_client.fetch_power_daily that adds
a permanent (study-local) cache on top of the app's own 7-day-TTL cache, so
a multi-day study run stays resumable regardless of how long it's been."""

from __future__ import annotations

from app.clients.power_client import fetch_power_daily
from study import jsoncache

NAMESPACE = "power_raw"


async def fetch_power(lat: float, lon: float, start_year: int, end_year: int) -> dict:
    key = f"{round(lat, 4)}_{round(lon, 4)}_{start_year}_{end_year}"
    cached = jsoncache.load(NAMESPACE, key)
    if cached is not None:
        return cached

    result = await fetch_power_daily(lat, lon, start_year, end_year)
    if result.get("ok"):
        jsoncache.save(NAMESPACE, key, result)
    return result
