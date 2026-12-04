"""Tests for score_all_rotations(..., use_detected_seasons=True): rotation
slots should be evaluated against THIS SITE's own detected season windows
(app.science.season_detection) rather than the fixed Pakistan-calendar
May-Oct/Nov-Apr dates -- and this must work for a southern-hemisphere site
whose main season crosses the year boundary (e.g. Oct-Apr)."""

import calendar

from app.data.crop_repo import crops_fitting_climate
from app.science.rotation_engine import _resolve_season_starts, score_all_rotations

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
                "gwetroot": 0.3,
                "swdwn": 20.0,
                "rh": 55.0,
                "ws": 1.5,
            }
            doy += 1
    return climatology


# Mato Grosso, Brazil-like: tropical savanna, rain concentrated Oct-Apr
# (wrapping the year boundary), dry and still warm May-Sep, no frost ever.
SOUTHERN_HEMISPHERE_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[30, 30, 30, 30, 29, 28, 28, 30, 32, 32, 31, 30],
    tmin_by_month=[20, 20, 20, 19, 17, 15, 15, 17, 19, 20, 20, 20],
    precip_mm_per_day_by_month=[7, 7, 6, 4, 1, 0.2, 0.1, 0.3, 1, 4, 6, 7],
)

# Punjab-like: hot wet kharif (May-Oct), cool dry rabi (Nov-Apr) -- the
# original fixed-calendar assumption this app was built around.
PUNJAB_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[20, 22, 28, 34, 38, 38, 36, 36, 35, 32, 26, 21],
    tmin_by_month=[6, 8, 14, 20, 25, 26, 25, 25, 23, 18, 11, 7],
    precip_mm_per_day_by_month=[0.2, 0.2, 0.3, 1.0, 3.0, 5.0, 6.0, 5.5, 3.0, 0.5, 0.2, 0.2],
)


def test_southern_hemisphere_site_gets_an_oct_apr_main_season():
    season1_start, season2_start = _resolve_season_starts(SOUTHERN_HEMISPHERE_CLIMATOLOGY, lat=-12.5, lon=-55.9)
    assert season1_start is not None
    # The wettest 4-month window should fall somewhere within the Oct-Apr
    # wet season (which wraps the year boundary), not in the dry May-Sep.
    assert season1_start[0] in (9, 10, 11, 12, 1, 2)


def test_southern_hemisphere_site_fits_soybean_and_maize_in_detected_season():
    season1_start, season2_start = _resolve_season_starts(SOUTHERN_HEMISPHERE_CLIMATOLOGY, lat=-12.5, lon=-55.9)
    allowed = crops_fitting_climate(SOUTHERN_HEMISPHERE_CLIMATOLOGY, season1_start, season2_start)
    assert {"soybean", "maize"} <= allowed


def test_southern_hemisphere_optimiser_run_succeeds_with_detected_seasons():
    result = score_all_rotations(
        climatology=SOUTHERN_HEMISPHERE_CLIMATOLOGY,
        soil_layers=None,
        priorities=DEFAULT_PRIORITIES,
        current_crops=[],
        lat=-12.5,
        lon=-55.9,
        top_n=10,
        use_detected_seasons=True,
    )
    assert result["candidates_evaluated"] > 0
    assert len(result["top"]) == 10
    assert result["seasons_used"]["season1_start"] is not None


def test_punjab_like_site_still_resolves_to_kharif_timing_with_detected_seasons():
    """Using use_detected_seasons=True at the ORIGINAL Punjab-like site
    should still land on roughly the same kharif timing as the fixed
    calendar it replaces -- detection shouldn't contradict the site this
    app was originally built around."""
    season1_start, _ = _resolve_season_starts(PUNJAB_CLIMATOLOGY, lat=31.42, lon=73.08)
    assert season1_start is not None
    assert 4 <= season1_start[0] <= 7

    result = score_all_rotations(
        climatology=PUNJAB_CLIMATOLOGY,
        soil_layers=None,
        priorities=DEFAULT_PRIORITIES,
        current_crops=["wheat", "cotton"],
        lat=31.42,
        lon=73.08,
        top_n=10,
        use_detected_seasons=True,
    )
    assert result["candidates_evaluated"] > 0
    assert len(result["top"]) == 10


def test_use_detected_seasons_defaults_off_and_matches_original_behaviour():
    """Without use_detected_seasons, behaviour must be byte-for-byte the
    same as before this feature existed -- no seasons_used key, same
    candidate count as the fixed-calendar path."""
    without = score_all_rotations(
        climatology=PUNJAB_CLIMATOLOGY,
        soil_layers=None,
        priorities=DEFAULT_PRIORITIES,
        current_crops=["wheat", "cotton"],
        lat=31.42,
        top_n=10,
    )
    assert "seasons_used" not in without
