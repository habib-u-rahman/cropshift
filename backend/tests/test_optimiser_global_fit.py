"""Tests that the rotation optimiser's opt-in climate-fit restriction
(score_all_rotations(..., restrict_to_climate_fit=True)) runs successfully
for sites with very different climates, and that it actually changes the
candidate crop pool in climate-plausible ways: a frost-killed tropical crop
shouldn't be a candidate for a site with a real winter, and a crop whose
absolute range can't stand the heat shouldn't be a candidate for a very hot
arid site."""

import calendar

from app.data.crop_repo import crops_fitting_climate
from app.science.rotation_engine import score_all_rotations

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
                "rh": 50.0,
                "ws": 2.0,
            }
            doy += 1
    return climatology


# Warm lowland tropical site (coastal-Nigeria-like): warm nights year-round,
# no frost -- deliberately warmer than a highland site like Kitale, Kenya,
# since cassava's ECOCROP absolute minimum temperature (15C) needs nights
# that don't dip as low as a cooler highland's.
TROPICAL_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[31, 32, 32, 32, 31, 29, 28, 28, 29, 30, 31, 31],
    tmin_by_month=[23, 24, 25, 25, 24, 23, 22, 22, 23, 23, 23, 23],
    precip_mm_per_day_by_month=[1, 2, 4, 6, 9, 10, 8, 7, 9, 6, 2, 1],
)

# A hot arid site (Sahel-like): very hot, very little rain.
ARID_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[33, 36, 39, 42, 44, 43, 40, 39, 41, 40, 36, 33],
    tmin_by_month=[16, 18, 21, 25, 28, 28, 26, 25, 25, 23, 19, 16],
    precip_mm_per_day_by_month=[0.0, 0.0, 0.0, 0.1, 0.5, 2.0, 4.0, 4.0, 1.5, 0.1, 0.0, 0.0],
)

# A cold temperate site (Poltava, Ukraine-like): real freezing winter.
TEMPERATE_CLIMATOLOGY = _climatology_from_monthly(
    tmax_by_month=[-3, -2, 4, 14, 21, 25, 27, 26, 20, 12, 4, -2],
    tmin_by_month=[-9, -9, -3, 4, 10, 14, 15, 14, 9, 3, -2, -7],
    precip_mm_per_day_by_month=[1.3, 1.1, 1.2, 1.3, 1.6, 2.2, 2.6, 2.0, 1.3, 1.3, 1.5, 1.5],
)


def _run(climatology, lat):
    return score_all_rotations(
        climatology=climatology,
        soil_layers=None,
        priorities=DEFAULT_PRIORITIES,
        current_crops=[],
        lat=lat,
        top_n=10,
        restrict_to_climate_fit=True,
    )


def test_tropical_site_runs_and_excludes_nothing_absurd():
    result = _run(TROPICAL_CLIMATOLOGY, lat=1.0)
    assert result["candidates_evaluated"] > 0
    assert len(result["top"]) == 10
    allowed = crops_fitting_climate(TROPICAL_CLIMATOLOGY)
    # Warm-climate staples must still be candidates at a warm tropical site.
    assert {"cassava", "rice", "maize"} <= allowed


def test_arid_hot_site_runs_and_keeps_heat_tolerant_crops():
    result = _run(ARID_CLIMATOLOGY, lat=15.0)
    assert result["candidates_evaluated"] > 0
    assert len(result["top"]) == 10
    allowed = crops_fitting_climate(ARID_CLIMATOLOGY)
    # Very heat-tolerant cereals/legumes should fit; faba bean (absolute max
    # 28C) should not survive this site's scorching growing-season window.
    assert "pearl_millet" in allowed or "sorghum" in allowed
    assert "faba_bean" not in allowed


def test_temperate_cold_winter_site_runs_and_excludes_frost_killed_crops():
    result = _run(TEMPERATE_CLIMATOLOGY, lat=49.6)
    assert result["candidates_evaluated"] > 0
    assert len(result["top"]) == 10
    allowed = crops_fitting_climate(TEMPERATE_CLIMATOLOGY)
    # Cassava (frost-killed, absolute min 15C) is sown in May per
    # SOWING_START regardless of site -- at this site May is still cold
    # enough that cassava should not pass the filter.
    assert "cassava" not in allowed
    # Cold-hardy cool-season crops should still fit.
    assert "barley" in allowed or "wheat" in allowed


def test_restrict_to_climate_fit_can_only_shrink_the_candidate_pool():
    """Sanity check that the opt-in filter is additive/restrictive, never
    expansive, relative to the unrestricted (default) behaviour."""
    unrestricted = score_all_rotations(
        climatology=ARID_CLIMATOLOGY,
        soil_layers=None,
        priorities=DEFAULT_PRIORITIES,
        current_crops=[],
        lat=15.0,
        top_n=10,
        restrict_to_climate_fit=False,
    )
    restricted = _run(ARID_CLIMATOLOGY, lat=15.0)
    assert restricted["candidates_evaluated"] <= unrestricted["candidates_evaluated"]
