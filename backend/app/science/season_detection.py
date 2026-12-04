"""Site-level growing-season detection from a day-of-year climatology.

The rotation engine's internal slot labels ("kharif"/"rabi") and the
climate-shift endpoint's fixed Nov-Apr/May-Oct default season months
(app/science/climate.py, DEFAULT_SEASONS) are specific to the South Asian
monsoon calendar this app originally targeted, and changing either would
touch a large amount of already-tested, Pakistan-anchored code. This module
adds a separate, additive capability: given any site's climatology, detect
the real rainy/cool season windows from the data itself, so a farm in Kenya
or Spain doesn't get labelled with a South Asian calendar it doesn't have.

Detection approach (deliberately simple and explainable, not a full
climate-classification model):
  1. Build a 12-month rainfall and temperature profile from the day-of-year
     climatology.
  2. Find the wettest contiguous run of months ("main season"). If a second,
     separate wet peak exists at least 3 months away from the first and
     carries at least `SECOND_SEASON_MIN_SHARE` of the main season's total
     rainfall, report it too ("second season") -- this is what a bimodal
     tropical rainfall regime (e.g. parts of East Africa) looks like.
  3. If the annual temperature range is wide enough to matter
     (`COOL_SEASON_MIN_RANGE_C`), report the coldest contiguous quarter as a
     "cool season" (relevant for temperate/highland/arid sites with a real
     winter; not reported for sites that stay warm all year).
  4. Label the result "kharif"/"rabi" if the site's main-season timing and
     location match the classic South Asian summer-monsoon pattern (main
     wet season centred on the northern-hemisphere summer, site within the
     South Asia bounding box); otherwise use the generic labels above.
"""

from __future__ import annotations

import calendar

SECOND_SEASON_MIN_SHARE = 0.4
COOL_SEASON_MIN_RANGE_C = 12.0

# Generous bounding box covering Pakistan, India, Bangladesh, Nepal, Sri
# Lanka -- the South Asian summer-monsoon region this app originally
# targeted (its demo farm, Faisalabad, sits at lat 31.3, lon 73.2).
SOUTH_ASIA_BOUNDS = {"lat_min": 5.0, "lat_max": 37.0, "lon_min": 60.0, "lon_max": 92.0}

MONTH_DAY_RANGES = []
_cursor = 1
for _month in range(1, 13):
    # Non-leap-year lengths (Feb=28): app.science.climatology builds its
    # day-of-year climatology on a fixed 365-day cycle (leap day folded into
    # day 365), so month boundaries here must line up with that same
    # 365-day calendar, not a 366-day one.
    _length = calendar.mdays[_month]
    MONTH_DAY_RANGES.append((_cursor, _cursor + _length - 1))
    _cursor += _length


def _monthly_means(climatology: dict[int, dict]) -> list[dict]:
    """[{"month": 1-12, "precip_mm": total-for-month, "tmean": .., "tmin": .., "tmax": ..}, ...]"""
    months = []
    for month, (start_doy, end_doy) in enumerate(MONTH_DAY_RANGES, start=1):
        days = [climatology.get(d, {}) for d in range(start_doy, end_doy + 1)]
        precip_vals = [d["precip"] for d in days if d.get("precip") is not None]
        tmean_vals = [d["tmean"] for d in days if d.get("tmean") is not None]
        tmin_vals = [d["tmin"] for d in days if d.get("tmin") is not None]
        tmax_vals = [d["tmax"] for d in days if d.get("tmax") is not None]
        months.append(
            {
                "month": month,
                "precip_mm": round(sum(precip_vals), 1) if precip_vals else 0.0,
                "tmean": round(sum(tmean_vals) / len(tmean_vals), 2) if tmean_vals else None,
                "tmin": round(sum(tmin_vals) / len(tmin_vals), 2) if tmin_vals else None,
                "tmax": round(sum(tmax_vals) / len(tmax_vals), 2) if tmax_vals else None,
            }
        )
    return months


def _wettest_window(months: list[dict], window_len: int, exclude: set[int] | None = None) -> tuple[list[int], float]:
    """The `window_len`-consecutive-month window (cyclic across Dec->Jan)
    with the highest total rainfall, skipping any month index in `exclude`.
    Returns (month numbers in the window, total rainfall)."""
    exclude = exclude or set()
    best_months: list[int] = []
    # -inf, not e.g. -1.0: this function is also used with NEGATED values
    # (the cool-season search passes -(tmean) so "wettest" means "coldest"),
    # whose totals are already large negative numbers -- a finite sentinel
    # above the true minimum would silently return no window at all.
    best_total = float("-inf")
    for start in range(12):
        window_months = [((start + i) % 12) + 1 for i in range(window_len)]
        if any(m in exclude for m in window_months):
            continue
        total = sum(months[m - 1]["precip_mm"] for m in window_months)
        if total > best_total:
            best_total = total
            best_months = window_months
    return best_months, best_total


def _months_to_window(month_numbers: list[int]) -> dict:
    return {"start_month": month_numbers[0], "end_month": month_numbers[-1]}


def _is_south_asian_monsoon(main_season_months: list[int], lat: float, lon: float | None) -> bool:
    if lon is None:
        return False
    in_box = (
        SOUTH_ASIA_BOUNDS["lat_min"] <= lat <= SOUTH_ASIA_BOUNDS["lat_max"]
        and SOUTH_ASIA_BOUNDS["lon_min"] <= lon <= SOUTH_ASIA_BOUNDS["lon_max"]
    )
    if not in_box:
        return False
    # Classic kharif timing: main wet season centred on the N-hemisphere
    # summer (roughly May-October).
    return any(5 <= m <= 10 for m in main_season_months)


def detect_seasons(climatology: dict[int, dict], lat: float, lon: float | None = None) -> list[dict]:
    """Returns a list of {"name", "kind", "start_month", "end_month"}
    season windows detected from the climatology, ordered main season first.
    `kind` is one of "main_season"/"second_season"/"cool_season" (or
    "kharif"/"rabi" when the site matches the South Asian monsoon pattern,
    in which case `kind` and `name` are the same value)."""
    months = _monthly_means(climatology)
    if not any(m["tmean"] is not None for m in months):
        return []  # no usable data at all (e.g. climate data unavailable for this site)
    seasons: list[dict] = []

    main_months, main_total = _wettest_window(months, window_len=4)
    if not main_months:
        return []

    south_asian = _is_south_asian_monsoon(main_months, lat, lon)
    main_name = "kharif" if south_asian else "main_season"
    seasons.append({"name": main_name, "kind": main_name, **_months_to_window(main_months)})

    second_months, second_total = _wettest_window(months, window_len=3, exclude=set(main_months))
    has_second_wet_season = (
        bool(second_months) and main_total > 0 and (second_total / main_total) >= SECOND_SEASON_MIN_SHARE
    )
    rabi_assigned = False
    if has_second_wet_season:
        second_name = "rabi" if south_asian else "second_season"
        seasons.append({"name": second_name, "kind": second_name, **_months_to_window(second_months)})
        rabi_assigned = south_asian

    tmeans = [m["tmean"] for m in months if m["tmean"] is not None]
    if tmeans and (max(tmeans) - min(tmeans)) >= COOL_SEASON_MIN_RANGE_C:
        # Deliberately NOT excluding main/second-season months here: "cool"
        # is a temperature axis, independent of the rainfall axis that
        # picked main/second season, and the two legitimately overlap in
        # many real climates (e.g. a Mediterranean site's wettest months
        # ARE its coldest months -- excluding them would starve this search
        # down to only the warm months left over and pick the least-hot
        # summer window as "the cool season", which is backwards).
        cool_months, _ = _wettest_window(
            [{"month": m["month"], "precip_mm": -(m["tmean"] if m["tmean"] is not None else 0)} for m in months],
            window_len=3,
        )
        if cool_months and not rabi_assigned:
            # For a South Asian site, rabi already labels the cool/dry
            # season -- only non-South-Asian sites (or a South Asian site
            # whose rainfall pattern didn't trigger the rabi path above,
            # e.g. a near-unimodal monsoon with little winter rain at all)
            # get a separate "cool_season"/"rabi" entry from this path.
            cool_name = "rabi" if south_asian else "cool_season"
            seasons.append({"name": cool_name, "kind": cool_name, **_months_to_window(cool_months)})

    return seasons
