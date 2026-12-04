"""Tests for the water_regime input ("irrigated" | "rainfed" |
"supplementary") on score_all_rotations: the same seasonal water deficit
must be treated as a mild irrigation-demand cost under "irrigated" and a
much harsher crop-failure risk under "rainfed", while the default
("supplementary") reproduces the app's original, unchanged formula."""

import calendar

from app.science.rotation_engine import _build_crop_metric_cache, _water_fit_from_deficit

DEFAULT_PRIORITIES = {
    "save_water": 0.25,
    "build_soil": 0.25,
    "lower_climate_risk": 0.25,
    "stay_close_to_current": 0.25,
    "income_proxy": None,
}


def _climatology_from_monthly(tmax_by_month, tmin_by_month, precip_mm_per_day_by_month) -> dict[int, dict]:
    climatology: dict[int, dict] = {}
    doy = 1
    for month in range(1, 13):
        days_in_month = calendar.mdays[month]
        tmax = tmax_by_month[month - 1]
        tmin = tmin_by_month[month - 1]
        precip = precip_mm_per_day_by_month[month - 1]
        tmean = (tmax + tmin) / 2
        for _ in range(days_in_month):
            climatology[doy] = {
                "tmax": tmax,
                "tmin": tmin,
                "tmean": tmean,
                "precip": precip,
                "gwetroot": 0.2,
                "swdwn": 22.0,
                "rh": 40.0,
                "ws": 2.0,
            }
            doy += 1
    return climatology


# A hot, very dry site -- wheat's rabi window here gets almost no rain, so
# every water_regime should see the same large water_deficit_mm; only the
# resulting water_fit SCORE should differ by regime.
WATER_STRESSED_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[22, 24, 28, 32, 36, 38, 36, 36, 34, 30, 26, 22],
    tmin_by_month=[8, 9, 13, 18, 23, 25, 24, 24, 21, 15, 10, 8],
    precip_mm_per_day_by_month=[0.1, 0.1, 0.1, 0.2, 0.2, 0.2, 0.2, 0.2, 0.1, 0.1, 0.1, 0.1],
)


def test_water_fit_from_deficit_formula_shapes():
    # No deficit: every regime scores 100.
    assert _water_fit_from_deficit(0.0, 300.0, "supplementary") == 100.0
    assert _water_fit_from_deficit(0.0, 300.0, "irrigated") == 100.0
    assert _water_fit_from_deficit(0.0, 300.0, "rainfed") == 100.0

    # A large deficit (80% of ETc): irrigated > supplementary > rainfed.
    deficit, etc_total = 240.0, 300.0
    irrigated = _water_fit_from_deficit(deficit, etc_total, "irrigated")
    supplementary = _water_fit_from_deficit(deficit, etc_total, "supplementary")
    rainfed = _water_fit_from_deficit(deficit, etc_total, "rainfed")
    assert irrigated > supplementary > rainfed
    assert irrigated >= 55.0  # irrigation covers the gap -- a cost, not a failure
    assert rainfed == 0.0  # at 80% deficit, an unirrigated crop has effectively failed

    # Default call (no water_regime arg) must match "supplementary" exactly
    # -- this is the pre-existing formula, unchanged, for every caller that
    # doesn't pass the new parameter.
    assert _water_fit_from_deficit(deficit, etc_total) == supplementary


def test_irrigated_regime_scores_higher_than_rainfed_for_the_same_crop_and_climate():
    cache_irrigated = _build_crop_metric_cache(WATER_STRESSED_CLIMATOLOGY, None, lat=31.4, water_regime="irrigated")
    cache_rainfed = _build_crop_metric_cache(WATER_STRESSED_CLIMATOLOGY, None, lat=31.4, water_regime="rainfed")
    cache_default = _build_crop_metric_cache(WATER_STRESSED_CLIMATOLOGY, None, lat=31.4)

    # wheat (rabi) gets almost no rain in this fixture's Nov-Apr window.
    assert cache_irrigated["wheat"]["water_fit"] > cache_default["wheat"]["water_fit"] > cache_rainfed["wheat"]["water_fit"]
    assert cache_irrigated["wheat"]["water_fit"] >= 55.0
    assert cache_rainfed["wheat"]["water_fit"] < 40.0


def test_water_regime_defaults_to_supplementary_and_matches_original_behaviour():
    with_default = _build_crop_metric_cache(WATER_STRESSED_CLIMATOLOGY, None, lat=31.4)
    with_explicit_supplementary = _build_crop_metric_cache(
        WATER_STRESSED_CLIMATOLOGY, None, lat=31.4, water_regime="supplementary"
    )
    assert with_default["wheat"]["water_fit"] == with_explicit_supplementary["wheat"]["water_fit"]
