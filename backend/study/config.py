"""Single source of truth for study-run settings, so every script in
backend/study/ (run_sites.py, run_rotations.py, run_advisor.py,
make_summary.py) scores rotations with identical settings. Change a value
here, not in the individual scripts, so RQ1-RQ3 results stay comparable.
"""

from __future__ import annotations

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
