"""RQ1 correction #1: published crop-calendar planting/harvest windows
(backend/study/crop_calendars.json) as the PRIMARY season definition for
climate statistics, with NDVI-detected seasons (climate_stats.detect_seasons)
kept as a VALIDATION check rather than the primary source.

Rationale: NDVI-detected peaks are an indirect, noisy proxy for the actual
growing calendar (as RQ1 correction #2's peak-detection bugs demonstrated),
whereas USDA FAS IPAD / GEOGLAM / FAO GIEWS / national crop calendars are
direct, sourced records of when each crop is actually planted and harvested.
Using them as the season window means the climate statistics (P1 vs P2
Tmax/rainfall/etc.) are computed over the calendar period that actually
matters agronomically, independent of whether this particular MODIS pixel's
NDVI signal was clean enough to detect that season on its own.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
from pathlib import Path

from study.config import STUDY_DIR

CALENDAR_FILE = STUDY_DIR / "crop_calendars.json"

_calendar_cache: list[dict] | None = None


def _load() -> list[dict]:
    global _calendar_cache
    if _calendar_cache is None:
        if not CALENDAR_FILE.exists():
            _calendar_cache = []
        else:
            with open(CALENDAR_FILE, encoding="utf-8") as f:
                _calendar_cache = json.load(f)
    return _calendar_cache


def _doy(month: int, day: int) -> int:
    d = dt.date(2001, month, day)  # non-leap reference year, 365-day calendar elsewhere in study/
    return d.timetuple().tm_yday


def entries_for_site(site_id: str) -> list[dict]:
    return [e for e in _load() if e["site_id"] == site_id]


def primary_seasons_for_site(site_id: str, candidate_crop_ids: list[str]) -> list[dict]:
    """Returns season windows in the same shape as
    climate_stats.detect_seasons' output, built from crop_calendars.json
    (planting_month_start -> harvest_month_end), one per calendar entry for
    this site. Falls back to [] (caller should then use NDVI detection) if
    the site has no calendar entries at all."""

    entries = entries_for_site(site_id)
    if not entries:
        return []

    seasons = []
    for i, e in enumerate(entries):
        start_month, start_day = e["planting_month_start"], 1
        end_month = e["harvest_month_end"]
        end_day = calendar.monthrange(2001, end_month)[1]

        start_doy = _doy(start_month, start_day)
        end_doy = _doy(end_month, end_day)

        label_suffix = f"_{e['season_name']}" if e.get("season_name") else ""
        seasons.append(
            {
                "label": f"season_{i + 1}",
                "crop_id": e["crop_id"],
                "season_name": e.get("season_name"),
                "start_doy": start_doy,
                "end_doy": end_doy,
                "start_month": start_month,
                "start_day": start_day,
                "end_month": end_month,
                "end_day": end_day,
                "peak_doy": None,
                "peak_ndvi": None,
                "detection": f"crop_calendar{label_suffix}",
                "calendar_source_type": e.get("source_type"),
                "calendar_source_citation": e.get("source_citation"),
                "calendar_source_url": e.get("source_url"),
                "calendar_verified": e.get("verified"),
            }
        )

    # candidate_crop_ids order determines "primary" (first) for reporting
    # consistency with the NDVI path's _primary_season_label.
    def sort_key(s):
        try:
            return candidate_crop_ids.index(s["crop_id"])
        except ValueError:
            return len(candidate_crop_ids)

    seasons.sort(key=sort_key)
    for i, s in enumerate(seasons):
        s["label"] = f"season_{i + 1}"
    return seasons


def _expected_peak_month(entry: dict) -> float:
    """Midpoint month of the planting->harvest window (circular), used as
    the calendar's proxy for "when NDVI should peak" -- NDVI peaks near
    peak vegetative biomass, roughly mid-season, not at harvest itself."""
    start_doy = _doy(entry["planting_month_start"], 1)
    end_month = entry["harvest_month_end"]
    end_doy = _doy(end_month, calendar.monthrange(2001, end_month)[1])
    span = (end_doy - start_doy) % 365
    mid_doy = (start_doy + span / 2) % 365 + 1
    return dt.date(2001, 1, 1) + dt.timedelta(days=mid_doy - 1)


def validate_against_ndvi(site_id: str, candidate_crop_ids: list[str], ndvi_seasons: list[dict]) -> dict:
    """Per-site validation record: does NDVI detect the same NUMBER of
    seasons as the calendar lists, and does each NDVI peak fall within +-1
    calendar month of the calendar's expected (mid-season) peak?

    Returns {"n_calendar_seasons", "n_ndvi_seasons", "count_matches",
    "season_matches": [{"crop_id", "calendar_mid_month", "ndvi_peak_month",
    "within_1_month"} ...], "agreement_pct"} or {"skipped": "no calendar
    entries"} if this site has no crop_calendars.json entries."""

    entries = entries_for_site(site_id)
    if not entries:
        return {"skipped": "no calendar entries for this site"}

    n_calendar = len(entries)
    n_ndvi = len(ndvi_seasons)
    count_matches = n_calendar == n_ndvi

    ndvi_by_crop = {s["crop_id"]: s for s in ndvi_seasons}
    season_matches = []
    n_within = 0
    for e in entries:
        expected_mid = _expected_peak_month(e)
        ndvi_season = ndvi_by_crop.get(e["crop_id"])
        if ndvi_season is None or ndvi_season.get("peak_doy") is None:
            season_matches.append(
                {
                    "crop_id": e["crop_id"],
                    "season_name": e.get("season_name"),
                    "calendar_mid_month": expected_mid.month,
                    "ndvi_peak_month": None,
                    "within_1_month": False,
                    "note": "NDVI did not detect a distinct season for this crop",
                }
            )
            continue

        ndvi_peak_date = dt.date(2001, 1, 1) + dt.timedelta(days=(ndvi_season["peak_doy"] - 1) % 365)
        # Circular month distance (Dec vs Jan = 1 month apart, not 11).
        diff = abs(ndvi_peak_date.month - expected_mid.month)
        circ_diff = min(diff, 12 - diff)
        within = circ_diff <= 1
        n_within += int(within)
        season_matches.append(
            {
                "crop_id": e["crop_id"],
                "season_name": e.get("season_name"),
                "calendar_mid_month": expected_mid.month,
                "ndvi_peak_month": ndvi_peak_date.month,
                "within_1_month": within,
            }
        )

    agreement_pct = round(100 * n_within / n_calendar, 1) if n_calendar else None

    return {
        "n_calendar_seasons": n_calendar,
        "n_ndvi_seasons": n_ndvi,
        "count_matches": count_matches,
        "season_matches": season_matches,
        "agreement_pct": agreement_pct,
    }
