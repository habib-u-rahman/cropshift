"""Loads and indexes the crop knowledge base (app/data/crops.json)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CROPS_JSON_PATH = Path(__file__).resolve().parent / "crops.json"
CROP_NAMES_JSON_PATH = Path(__file__).resolve().parent / "crop_names.json"

# Primary sowing start (month, day) used by the rotation engine to align a
# crop's day-of-year climatology window. Taken from each crop's
# `sowing_window` text in crops.json (first date mentioned there); crops with
# multiple sowing windows (e.g. mungbean spring-or-summer) use the window
# that matches their declared `season` so it lines up with the kharif/rabi
# slot it is scored into.
SOWING_START = {
    "wheat": (11, 1),
    "rice": (6, 1),
    "maize": (5, 15),
    "cotton": (4, 15),
    "sugarcane": (2, 1),
    "chickpea": (10, 15),
    "lentil": (10, 25),
    "mungbean": (7, 1),
    "sorghum": (6, 1),
    "pearl_millet": (6, 15),
    "mustard": (10, 1),
    "potato": (10, 15),
    "berseem_clover": (10, 15),
    "soybean": (6, 1),
    "barley": (11, 1),
    "groundnut": (5, 15),
    "cowpea": (6, 15),
    "common_bean": (7, 1),
    "sunflower": (2, 1),
    "cassava": (5, 1),
    "sweet_potato": (6, 1),
    "tef": (7, 1),
    "faba_bean": (10, 20),
}

# Rough relative income proxy (0-100), NOT real market price/yield data --
# used only to rank candidate rotations against each other when a farmer
# opts in to the optional income_proxy priority. High-value cash crops score
# higher; fallow scores 0 (no harvest).
INCOME_PROXY = {
    "wheat": 55,
    "rice": 70,
    "maize": 50,
    "cotton": 80,
    "sugarcane": 85,
    "chickpea": 60,
    "lentil": 55,
    "mungbean": 50,
    "sorghum": 40,
    "pearl_millet": 40,
    "mustard": 55,
    "potato": 75,
    "berseem_clover": 30,
    "soybean": 60,
    "barley": 45,
    "groundnut": 70,
    "cowpea": 45,
    "common_bean": 60,
    "sunflower": 65,
    "cassava": 50,
    "sweet_potato": 60,
    "tef": 55,
    "faba_bean": 55,
}

TEXTURE_GROUPS = {
    "sand": ["sandy", "sandy_loam"],
    "loam": ["loam", "sandy_loam", "clay_loam", "silt_loam"],
    "clay": ["clay", "clay_loam"],
}


@lru_cache
def load_crops() -> list[dict]:
    with open(CROPS_JSON_PATH, encoding="utf-8") as f:
        return json.load(f)


@lru_cache
def crops_by_id() -> dict:
    return {c["id"]: c for c in load_crops()}


@lru_cache
def load_crop_names() -> dict:
    """{"crop_id": {"en": ..., "ur": ..., "es": ..., "fr": ..., "ar": ..., "sw": ...}}
    -- used by the AI agronomist's verifier (app.advisor.verify) to recognise
    a crop by name in any of the 6 supported languages, and by the prompt
    layer to render crop names in the farmer's chosen language."""
    with open(CROP_NAMES_JSON_PATH, encoding="utf-8") as f:
        return json.load(f)


def crop_name_in(crop_id: str, language: str) -> str:
    """The display name for a crop in the given language, falling back to
    English if the language or crop isn't in the glossary."""
    names = load_crop_names().get(crop_id, {})
    return names.get(language) or names.get("en") or crops_by_id().get(crop_id, {}).get("name", crop_id)


def crops_for_season(season: str) -> list[dict]:
    """season = 'kharif' or 'rabi'. Returns crops whose `season` field matches
    or is 'either'."""
    return [c for c in load_crops() if c["season"] == season or c["season"] == "either"]


def sowing_start_for(
    crop: dict, season1_start: tuple[int, int] | None = None, season2_start: tuple[int, int] | None = None
) -> tuple[int, int]:
    """(month, day) a crop is sown on, for climate-scoring purposes.

    Default (season1_start=None): the crop's own fixed SOWING_START, the
    original Pakistan-calendar-anchored behaviour.

    When season1_start/season2_start are given (app.science.rotation_engine's
    use_detected_seasons path), a crop is instead sown at the START of
    whichever detected site season its `season` tag maps to: "rabi" crops
    use season2_start, everything else ("kharif" or "either") uses
    season1_start. This is what lets the same kharif/rabi crop grouping
    work at any site: the crop keeps its warm-season/cool-season character,
    but the literal calendar date it's evaluated against becomes the
    site's own detected season window instead of Punjab's."""
    if season1_start is None:
        return SOWING_START[crop["id"]]
    return season2_start if crop["season"] == "rabi" else season1_start


def crops_fitting_climate(
    climatology: dict[int, dict] | None,
    season1_start: tuple[int, int] | None = None,
    season2_start: tuple[int, int] | None = None,
) -> set[str] | None:
    """Crop ids whose ECOCROP absolute temperature range plausibly fits this
    site's recent climate, evaluated over each crop's own growing-season
    window (its SOWING_START date, for crop["duration_days"] days -- the
    same window app.science.rotation_engine already scores it against).
    Returns None ("no filtering, use the full crop list") when climatology
    is unavailable.

    Only TEMPERATURE is used as a hard pass/fail here -- if a crop's window
    is reliably too cold or too hot for it, no amount of irrigation changes
    that. Rainfall is deliberately NOT a hard filter: many real-world
    cropping systems this app models (Punjab wheat/cotton, Nile Delta
    crops, irrigated sugarcane/berseem) rely on irrigation far above local
    rainfall, so a rainfall cutoff here would wrongly exclude them. Rainfall
    fit is instead captured by the existing water_fit/water_deficit scoring
    in app.science.rotation_engine, which penalises -- but doesn't
    eliminate -- a crop that needs heavy irrigation at this site.
    """
    if climatology is None:
        return None

    from app.science.climatology import extract_window  # local import: avoids a module import cycle

    fitting: set[str] = set()
    for crop in load_crops():
        start_month, start_day = sowing_start_for(crop, season1_start, season2_start)
        window = extract_window(climatology, start_month, start_day, crop["duration_days"])
        tmax_vals = [t for t in window["tmax"] if t is not None]
        tmin_vals = [t for t in window["tmin"] if t is not None]
        if not tmax_vals or not tmin_vals:
            fitting.add(crop["id"])  # no data to judge against -- don't exclude
            continue
        window_tmax_mean = sum(tmax_vals) / len(tmax_vals)
        window_tmin_mean = sum(tmin_vals) / len(tmin_vals)
        abs_range = crop["temp_absolute_c"]
        if window_tmin_mean >= abs_range["min"] and window_tmax_mean <= abs_range["max"]:
            fitting.add(crop["id"])
    return fitting
