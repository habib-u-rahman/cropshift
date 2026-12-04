"""Single source of truth for study-run settings, so every script in
backend/study/ (run_sites.py, run_rotations.py, run_advisor.py,
make_summary.py) uses identical settings. Change a value here, not in the
individual scripts, so RQ1-RQ3 results stay comparable.

Run as `python -m study.run_sites` from the `backend/` directory (so both
the `app` package and this `study` package are importable). All outputs and
caches live under RESULTS_DIR / CACHE_DIR, independent of the main app's own
(7-day TTL) disk cache in backend/cache -- this study needs a cache that
persists indefinitely across reruns so a multi-hour pull can be resumed.
"""

from __future__ import annotations

import sys
from pathlib import Path

STUDY_DIR = Path(__file__).resolve().parent
BACKEND_DIR = STUDY_DIR.parent

# Make `app.*` importable when this file/run_sites.py is executed directly
# (e.g. `python study/run_sites.py`) rather than via `python -m study.run_sites`.
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

RESULTS_DIR = BACKEND_DIR / "results" / "study"
CACHE_DIR = RESULTS_DIR / "cache"
SITES_FILE = STUDY_DIR / "sites.json"

RESULTS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Date ranges
# ---------------------------------------------------------------------------
POWER_START_YEAR = 2001  # matches app.core.config.Settings.power_start_year
PERIOD1_START, PERIOD1_END = 2001, 2012
PERIOD2_START = 2013
# PERIOD2_END and the overall NDVI/POWER end year are resolved at run time to
# NASA POWER's own "latest full year" (app.clients.power_client.latest_full_year),
# so the study always uses the freshest complete calendar year.

# ---------------------------------------------------------------------------
# Site selection (step 1)
# ---------------------------------------------------------------------------
SITE_SELECTION_NDVI_YEARS = (2020, 2024)
NDVI_PEAK_MIN_IRRIGATED = 0.5
NDVI_PEAK_MIN_RAINFED = 0.4  # water_regime in {"rainfed", "supplementary"}
MAX_CANDIDATES_PER_SITE = 5

# ---------------------------------------------------------------------------
# MODIS cropping intensity (step 3)
# ---------------------------------------------------------------------------
NDVI_FULL_SERIES_START_YEAR = 2001
# Minimum prominence (in NDVI units) for a 16-day-composite annual cycle peak
# to count as a distinct cropping season, after smoothing. Chosen to reject
# noise-level wiggles while keeping genuine double-cropping peaks.
NDVI_PEAK_PROMINENCE = 0.08
NDVI_PEAK_MIN_DISTANCE_COMPOSITES = 5  # >= ~80 days apart

# ---------------------------------------------------------------------------
# Statistics (step 2)
# ---------------------------------------------------------------------------
MANN_WHITNEY_ALPHA = 0.10
MANN_KENDALL_ALPHA = 0.10  # matches app.science.trend_stats' own convention
BH_ALPHA = 0.10

HEAT_FIXED_THRESHOLD_C = 35.0
PM_DEFAULT_ELEVATION_M = 200.0  # fallback if Open-Meteo elevation lookup fails

# Per-season Mann-Whitney / Mann-Kendall variable family (drives both the BH
# correction and the rq1_sites.csv column set).
STUDY_VARIABLES = [
    "mean_tmax_c",
    "mean_tmin_c",
    "heat_days_crop_threshold",
    "heat_days_gt35c",
    "seasonal_rainfall_mm",
    "mean_gwetroot",
    "et0_pm_mm",
    "aridity_index",
]

# ---------------------------------------------------------------------------
# ERA5-Land cross-check (step 4)
# ---------------------------------------------------------------------------
OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ERA5_DAILY_VARS = ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"]
ERA5_TIMEOUT_SECONDS = 60.0
ERA5_MAX_RETRIES = 4

# ---------------------------------------------------------------------------
# Koppen-Geiger climate classification (step 1)
# ---------------------------------------------------------------------------
# Kottek et al. (2006) / Rubel & Kottek world Koppen-Geiger map, 0.5-degree
# ASCII grid (Lat, Lon, Cls columns) -- small enough to download and parse
# without a GIS stack (no rasterio/geopandas in this environment).
KOPPEN_ASCII_URLS = [
    "http://koeppen-geiger.vu-wien.ac.at/data/Koeppen-Geiger-ASCII.zip",
    "https://koeppen-geiger.vu-wien.ac.at/data/Koeppen-Geiger-ASCII.zip",
]
KOPPEN_GRID_FILENAME = "Koeppen-Geiger-ASCII.txt"

# ---------------------------------------------------------------------------
# Figures (step 5)
# ---------------------------------------------------------------------------
FIGURE_DPI = 150
WORLD_OUTLINE_GEOJSON_URLS = [
    "https://raw.githubusercontent.com/martynafford/natural-earth-geojson/master/110m/physical/ne_110m_land.json",
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson",
]

REGION_COLORS = {
    "South Asia": "#d95f02",
    "Sub-Saharan Africa": "#1b9e77",
    "MENA": "#7570b3",
    "Central Asia": "#e7298a",
    "East/SE Asia": "#66a61e",
    "North America": "#e6ab02",
    "South America": "#a6761d",
    "Europe/Oceania": "#666666",
}

# ---------------------------------------------------------------------------
# Rotation-optimiser scoring (RQ2: run_rotations.py, RQ3: run_advisor.py)
# ---------------------------------------------------------------------------

# Candidate crops are restricted to those whose ECOCROP absolute
# temperature range fits each site's recent climate (see
# app.data.crop_repo.crops_fitting_climate) -- a frost-killed tropical
# crop shouldn't be a candidate for a cold-winter site, and vice versa.
RESTRICT_TO_CLIMATE_FIT = True

# Rotation slots are evaluated against each site's OWN detected season
# windows (app.science.season_detection) instead of the fixed Pakistan
# calendar -- required for the study to be meaningful outside South Asia,
# including southern-hemisphere sites whose main season crosses the year
# boundary (see app.science.rotation_engine._resolve_season_starts).
USE_DETECTED_SEASONS = True

# Equal-weight default, matching the frontend's DEFAULT_PRIORITIES
# (frontend/src/types/api.ts) -- no single priority is privileged when
# comparing sites/rotations across the study.
DEFAULT_PRIORITIES: dict = {
    "save_water": 0.25,
    "build_soil": 0.25,
    "lower_climate_risk": 0.25,
    "stay_close_to_current": 0.25,
    "income_proxy": None,
}

# (delta_temp_c, rainfall_change_pct) climate-stress scenarios applied in
# RQ2's stress test, from mild to severe.
STRESS_SCENARIOS: list[tuple[float, float]] = [(1.5, -15.0), (3.0, -25.0)]


def rotation_engine_kwargs(**overrides) -> dict:
    """Keyword arguments for app.science.rotation_engine.score_all_rotations
    (or stress_test_rotations) carrying this study's fixed settings, so
    call sites don't have to repeat RESTRICT_TO_CLIMATE_FIT/
    USE_DETECTED_SEASONS/DEFAULT_PRIORITIES by hand. Per-call values
    (climatology, soil_layers, current_crops, lat, lon, top_n, ...) are
    passed in via `overrides`, which take precedence over these defaults
    if a caller ever needs to deviate for a specific site."""
    kwargs: dict = {
        "restrict_to_climate_fit": RESTRICT_TO_CLIMATE_FIT,
        "use_detected_seasons": USE_DETECTED_SEASONS,
        "priorities": DEFAULT_PRIORITIES,
    }
    kwargs.update(overrides)
    return kwargs
