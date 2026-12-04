"""Tests for site-level season detection (app.science.season_detection),
covering the 3 synthetic climate types item 2 of the globalisation task
asked for: a South Asian monsoon site (kharif/rabi labels expected), a
bimodal tropical site outside South Asia (generic main/second season
labels), and a temperate site with a real winter (cool_season label)."""

import calendar

from app.science.season_detection import detect_seasons


def _climatology_from_monthly(tmax_by_month, tmin_by_month, precip_mm_per_day_by_month) -> dict[int, dict]:
    """Builds a day-of-year climatology (the same dict[doy] -> {...} shape
    app.science.climatology.build_doy_climatology produces) from 12 flat
    monthly values, repeating each month's value across every day in it."""
    climatology: dict[int, dict] = {}
    doy = 1
    for month in range(1, 13):
        days_in_month = calendar.mdays[month]
        tmax = tmax_by_month[month - 1]
        tmin = tmin_by_month[month - 1]
        precip = precip_mm_per_day_by_month[month - 1]
        tmean = (tmax + tmin) / 2
        for _ in range(days_in_month):
            climatology[doy] = {"tmax": tmax, "tmin": tmin, "tmean": tmean, "precip": precip}
            doy += 1
    return climatology


def test_south_asian_monsoon_site_is_labelled_kharif_rabi():
    """Faisalabad-like: hot wet monsoon (peaking Jun-Jul), cool dry winter."""
    tmax = [20, 22, 28, 34, 38, 38, 36, 36, 35, 32, 26, 21]
    tmin = [6, 8, 14, 20, 25, 26, 25, 25, 23, 18, 11, 7]
    precip = [0.2, 0.2, 0.3, 1.0, 3.0, 5.0, 6.0, 5.5, 3.0, 0.5, 0.2, 0.2]
    clim = _climatology_from_monthly(tmax, tmin, precip)

    seasons = detect_seasons(clim, lat=31.42, lon=73.08)
    names = {s["name"] for s in seasons}

    assert "kharif" in names
    assert "rabi" in names
    main = next(s for s in seasons if s["name"] == "kharif")
    assert 4 <= main["start_month"] <= 7  # the wet window starts somewhere in spring/early summer


def test_bimodal_tropical_site_outside_south_asia_gets_generic_labels():
    """Kenya-like highland: long rains (Mar-May) and short rains (Oct-Dec),
    warm all year (no real winter), outside the South Asia bounding box."""
    tmax = [26, 27, 27, 26, 25, 24, 23, 24, 25, 26, 25, 25]
    tmin = [14, 14, 14, 14, 13, 12, 11, 12, 13, 14, 14, 14]
    precip = [2, 2, 6, 8, 6, 1, 0.5, 0.5, 1, 4, 5, 3]
    clim = _climatology_from_monthly(tmax, tmin, precip)

    seasons = detect_seasons(clim, lat=0.5, lon=35.3)
    names = {s["name"] for s in seasons}

    assert "kharif" not in names and "rabi" not in names
    assert "main_season" in names
    assert "second_season" in names
    assert "cool_season" not in names  # annual temperature range is too small to count as a real winter


def test_temperate_site_gets_a_cool_season():
    """Castilla-y-Leon-like: winter-concentrated rain, a real cold winter
    and hot dry summer -- outside South Asia, so no kharif/rabi labels."""
    tmax = [10, 12, 16, 19, 23, 28, 32, 32, 27, 20, 14, 10]
    tmin = [0, 1, 4, 6, 10, 14, 17, 17, 13, 8, 3, 1]
    precip = [3, 3, 3, 2, 2, 1, 0.5, 0.5, 1.5, 3, 3.5, 3.5]
    clim = _climatology_from_monthly(tmax, tmin, precip)

    seasons = detect_seasons(clim, lat=41.6, lon=-4.7)
    names = {s["name"] for s in seasons}

    assert "kharif" not in names and "rabi" not in names
    assert "cool_season" in names
    cool = next(s for s in seasons if s["name"] == "cool_season")
    # The coldest 3-month window should fall around Dec-Feb, not mistakenly
    # land on a summer window just because winter was already claimed by
    # the rainiest-window search.
    assert cool["start_month"] in (11, 12, 1) or cool["end_month"] in (1, 2, 3)


def test_detect_seasons_returns_empty_list_for_all_null_climatology():
    clim = {doy: {"tmax": None, "tmin": None, "tmean": None, "precip": None} for doy in range(1, 366)}
    assert detect_seasons(clim, lat=31.42, lon=73.08) == []
