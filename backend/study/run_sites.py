"""CropShift RQ1: 24-site global climate-shift study.

Run from backend/:
    python -m study.run_sites

Resumable: every slow upstream fetch (MODIS NDVI, NASA POWER, Open-Meteo
ERA5-Land, the Koppen-Geiger grid, the world-outline GeoJSON) is cached
permanently under results/study/cache/, independent of the app's own
7-day-TTL cache. Killing and re-running this script picks up where it left
off -- only missing/failed fetches are retried.

RQ1 corrections (2026-12-05):
  1. Season windows are now PRIMARILY from published crop calendars
     (study/crop_calendars.json via study/season_calendar.py), with
     NDVI-detected seasons kept as a validation check, not the source of
     truth (see season_calendar.validate_against_ndvi).
  2. NDVI peak detection uses adaptive (site-amplitude-scaled) prominence
     and a trough-anchored cropping-year cut (study/climate_stats.py,
     study/crop_intensity.py) instead of a fixed absolute threshold and
     calendar-Jan-1 cut.
  3. Every BH-significant POWER trend is cross-checked against the same
     variable/season computed from ERA5-Land (study/climate_stats.py's
     analyze_era5_season + classify_era5_confirmation).
  4. Significance is reported at both BH alpha=0.05 (primary) and 0.10
     (sensitivity) -- see study/config.py's BH_ALPHA_PRIMARY/_SENSITIVITY.
"""

from __future__ import annotations

import asyncio
import csv
import datetime as dt
import json
import traceback
from pathlib import Path

import numpy as np

from app.clients.power_client import latest_full_year
from study import climate_stats, crop_intensity, era5, jsoncache, koppen, ndvi_full, season_calendar, site_selection
from study.config import (
    BH_ALPHA_PRIMARY,
    BH_ALPHA_SENSITIVITY,
    ERA5_CONFIRMATION_ALPHA,
    PERIOD1_END,
    PERIOD1_START,
    PERIOD2_START,
    PM_DEFAULT_ELEVATION_M,
    RESULTS_DIR,
    SITES_FILE,
    STUDY_VARIABLES,
)
from study.power_fetch import fetch_power
from study.stats_bh import benjamini_hochberg

LOG_PATH = RESULTS_DIR / "progress.log"


def log(msg: str) -> None:
    line = f"[{dt.datetime.utcnow().isoformat(timespec='seconds')}Z] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_sites() -> list[dict]:
    with open(SITES_FILE, encoding="utf-8") as f:
        return json.load(f)


async def process_site(site: dict, end_year: int) -> dict:
    site_id = site["id"]

    log(f"[{site_id}] site selection (MODIS NDVI candidate screening)...")
    selection = await site_selection.select_site_point(site)
    chosen = selection.get("chosen")

    if not chosen:
        log(f"[{site_id}] FAILED: no candidate point produced usable NDVI data")
        return {"site": site, "selection": selection, "status": "failed_no_point"}

    lat, lon = chosen["lat"], chosen["lon"]
    log(f"[{site_id}] chosen point ({lat}, {lon}) -- status={selection['selection_status']}, peak_ndvi={chosen['evidence'].get('peak_ndvi')}")

    koppen_result = koppen.lookup_koppen_class(lat, lon)

    log(f"[{site_id}] fetching NASA POWER daily series {PERIOD1_START}-{end_year}...")
    power = await fetch_power(lat, lon, PERIOD1_START, end_year)
    if not power.get("ok"):
        log(f"[{site_id}] FAILED: NASA POWER -- {power.get('error')}")
        return {
            "site": site,
            "selection": selection,
            "koppen": koppen_result,
            "status": "failed_power",
            "error": power.get("error"),
        }

    log(f"[{site_id}] fetching ERA5-Land (Open-Meteo archive) daily series...")
    era5_result = await era5.fetch_era5_daily(lat, lon, f"{PERIOD1_START}-01-01", f"{end_year}-12-31")
    elevation_m = era5_result.get("elevation_m") if era5_result.get("ok") else None
    if elevation_m is None:
        elevation_m = PM_DEFAULT_ELEVATION_M

    log(f"[{site_id}] fetching full 2001-{end_year} MODIS NDVI series (cropping intensity + season validation)...")
    ndvi_full_result = await ndvi_full.fetch_full_ndvi(lat, lon)

    if not ndvi_full_result.get("ok"):
        log(f"[{site_id}] WARNING: full NDVI series failed -- {ndvi_full_result.get('error')}; season detection falls back to whole-year window")
        ndvi_seasons = climate_stats.detect_seasons([], site["candidate_crops"])
        crop_int = {"ok": False, "error": ndvi_full_result.get("error")}
    else:
        if ndvi_full_result.get("failed_windows"):
            log(f"[{site_id}] WARNING: {len(ndvi_full_result['failed_windows'])} NDVI chunk window(s) still failed after retries -- {ndvi_full_result['failed_windows']}")
        ndvi_seasons = climate_stats.detect_seasons(ndvi_full_result["points"], site["candidate_crops"])
        crop_int = crop_intensity.compute_peaks_per_year(ndvi_full_result["points"])

    # RQ1 correction #1: published crop calendars are PRIMARY; NDVI-detected
    # seasons are kept only as a validation cross-check, not the source of
    # the climate-statistics season window.
    calendar_seasons = season_calendar.primary_seasons_for_site(site_id, site["candidate_crops"])
    seasons = calendar_seasons if calendar_seasons else ndvi_seasons
    season_source = "crop_calendar" if calendar_seasons else "ndvi_fallback_no_calendar_entry"
    ndvi_validation = season_calendar.validate_against_ndvi(site_id, site["candidate_crops"], ndvi_seasons)

    season_analysis = {}
    for season in seasons:
        power_series = climate_stats.compute_season_year_series(power["series"], season, lat, elevation_m)
        analysis = climate_stats.analyze_season(power_series, end_year)

        era5_analysis = None
        if era5_result.get("ok"):
            era5_series = climate_stats.compute_season_year_series_era5(era5_result["series"], season)
            era5_analysis = climate_stats.analyze_era5_season(era5_series, end_year)

        season_analysis[season["label"]] = {"season": season, "analysis": analysis, "era5_analysis": era5_analysis}

    if era5_result.get("ok"):
        crosscheck = era5.cross_check_power_era5(power["series"], era5_result["series"])
        annual_agreement = era5.annual_change_sign_agreement(
            power["series"], era5_result["series"], PERIOD1_START, PERIOD1_END, PERIOD2_START, end_year
        )
    else:
        crosscheck = {"ok": False, "error": era5_result.get("error")}
        annual_agreement = None

    log(f"[{site_id}] done ({len(seasons)} season(s), source={season_source}, NDVI validation agreement={ndvi_validation.get('agreement_pct')})")

    return {
        "site": site,
        "chosen_lat": lat,
        "chosen_lon": lon,
        "selection": selection,
        "koppen": koppen_result,
        "elevation_m": elevation_m,
        "seasons": seasons,
        "season_source": season_source,
        "ndvi_seasons": ndvi_seasons,
        "ndvi_validation": ndvi_validation,
        "season_analysis": season_analysis,
        "crop_intensity": crop_int,
        "era5_crosscheck": crosscheck,
        "era5_annual_agreement": annual_agreement,
        "status": "ok",
    }


def _primary_season_label(result: dict) -> str | None:
    site = result["site"]
    primary_crop = site["candidate_crops"][0]
    for season in result.get("seasons", []):
        if season["crop_id"] == primary_crop:
            return season["label"]
    return result["seasons"][0]["label"] if result.get("seasons") else None


def build_bh_families(results: list[dict]) -> tuple[dict, dict]:
    """Collects every Mann-Whitney p-value into one family and every
    Mann-Kendall p-value (including cropping intensity) into a second
    family, BH-corrects each ONCE (p_adj doesn't depend on alpha), and
    returns lookup dicts keyed by (site_id, season_label_or_'cropint',
    variable) -> {"p_raw","p_adj","significant_a05","significant_a10"}."""

    mw_keys, mw_pvals = [], []
    mk_keys, mk_pvals = [], []

    for r in results:
        if r["status"] != "ok":
            continue
        site_id = r["site"]["id"]
        for season_label, payload in r["season_analysis"].items():
            for var in STUDY_VARIABLES:
                stats = payload["analysis"][var]
                mw_keys.append((site_id, season_label, var))
                mw_pvals.append(stats["mw_p_raw"])
                mk_keys.append((site_id, season_label, var))
                mk_pvals.append(stats["mk_p_raw"])

        if r["crop_intensity"].get("ok"):
            mk_keys.append((site_id, "cropint", "peaks_per_year"))
            mk_pvals.append(r["crop_intensity"]["mk_p_raw"])

    mw_bh = benjamini_hochberg(mw_pvals, alpha=BH_ALPHA_PRIMARY)
    mk_bh = benjamini_hochberg(mk_pvals, alpha=BH_ALPHA_PRIMARY)

    def _augment(entry: dict | None) -> dict:
        if entry is None or entry.get("p_adj") is None:
            return {"p_raw": None, "p_adj": None, "significant_a05": False, "significant_a10": False}
        return {
            "p_raw": entry["p_raw"],
            "p_adj": entry["p_adj"],
            "significant_a05": bool(entry["p_adj"] < BH_ALPHA_PRIMARY),
            "significant_a10": bool(entry["p_adj"] < BH_ALPHA_SENSITIVITY),
        }

    mw_lookup = {k: _augment(v) for k, v in zip(mw_keys, mw_bh)}
    mk_lookup = {k: _augment(v) for k, v in zip(mk_keys, mk_bh)}
    return mw_lookup, mk_lookup


def build_era5_confirmations(results: list[dict], mk_lookup: dict) -> dict:
    """For every (site, season, var) whose POWER Mann-Kendall trend is
    BH-significant at the SENSITIVITY alpha (0.10 -- the more inclusive
    set; the primary-alpha subset is tagged within it via significant_a05),
    classifies the ERA5 cross-check. Returns
    {(site_id, season_label, var): "confirmed"|"same_sign_not_significant"|
     "contradicted"|"not_confirmable"}."""

    out = {}
    for r in results:
        if r["status"] != "ok":
            continue
        site_id = r["site"]["id"]
        for season_label, payload in r["season_analysis"].items():
            for var in STUDY_VARIABLES:
                mk_adj = mk_lookup.get((site_id, season_label, var))
                if not mk_adj or not mk_adj["significant_a10"]:
                    continue
                power_slope = payload["analysis"][var]["sen_slope_per_decade"]
                era5_stats = (payload.get("era5_analysis") or {}).get(var)
                label = climate_stats.classify_era5_confirmation(power_slope, era5_stats, ERA5_CONFIRMATION_ALPHA)
                out[(site_id, season_label, var)] = label
    return out


def write_sites_csv(results: list[dict], mw_lookup: dict, mk_lookup: dict, era5_conf: dict, out_path: Path) -> None:
    base_cols = [
        "site_id", "site_name", "country", "region", "local_language",
        "water_regime", "water_regime_source",
        "chosen_lat", "chosen_lon", "selection_status", "ndvi_threshold_applied",
        "ndvi_peak_at_chosen", "n_candidates_tried",
        "koppen_class", "koppen_class_name", "koppen_source",
        "elevation_m",
        "season_source", "ndvi_validation_count_matches", "ndvi_validation_agreement_pct",
        "season_label", "season_is_primary", "season_crop_id",
        "season_start_month", "season_start_day", "season_end_month", "season_end_day",
        "season_detection_method", "season_calendar_source_citation", "season_calendar_verified",
    ]
    var_cols = []
    for var in STUDY_VARIABLES:
        var_cols += [
            f"{var}_p1_mean", f"{var}_p2_mean", f"{var}_delta", f"{var}_n_years_p1", f"{var}_n_years_p2",
            f"{var}_mw_p_raw", f"{var}_mw_p_adj", f"{var}_mw_significant_a05", f"{var}_mw_significant_a10",
            f"{var}_mk_trend", f"{var}_mk_p_raw", f"{var}_mk_p_adj", f"{var}_mk_significant_a05", f"{var}_mk_significant_a10",
            f"{var}_sen_slope_per_decade",
            f"{var}_era5_sen_slope_per_decade", f"{var}_era5_mk_p_raw", f"{var}_era5_confirmation",
        ]
    rainfall_cv_cols = ["seasonal_rainfall_mm_cv_pct_p1", "seasonal_rainfall_mm_cv_pct_p2"]
    cropint_cols = [
        "cropping_intensity_mean_peaks_per_year", "cropping_intensity_mk_trend",
        "cropping_intensity_mk_p_raw", "cropping_intensity_mk_p_adj",
        "cropping_intensity_mk_significant_a05", "cropping_intensity_mk_significant_a10",
        "cropping_intensity_sen_slope_per_decade",
    ]
    status_cols = ["status", "error"]

    header = base_cols + var_cols + rainfall_cv_cols + cropint_cols + status_cols

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)

        for r in results:
            site = r["site"]
            common_fail = [
                site["id"], site["name"], site["country"], site["region"], site["local_language"],
                site["water_regime"], site["water_regime_source"],
            ]

            if r["status"] != "ok":
                row = common_fail + [None] * (len(header) - len(common_fail) - 2) + [r["status"], r.get("error", "")]
                writer.writerow(row)
                continue

            selection = r["selection"]
            chosen = selection["chosen"]
            koppen_result = r["koppen"]
            cropint = r["crop_intensity"]
            primary_label = _primary_season_label(r)
            ndvi_val = r["ndvi_validation"]

            cropint_key = (site["id"], "cropint", "peaks_per_year")
            cropint_mk_adj = mk_lookup.get(cropint_key, {"p_adj": None, "significant_a05": False, "significant_a10": False})

            if cropint.get("ok"):
                cropint_vals = [
                    cropint["mean_peaks_per_year"], cropint["mk_trend"], cropint["mk_p_raw"],
                    cropint_mk_adj["p_adj"], cropint_mk_adj["significant_a05"], cropint_mk_adj["significant_a10"],
                    cropint["sen_slope_per_decade"],
                ]
            else:
                cropint_vals = [None, None, None, None, False, False, None]

            season_common = [
                chosen["lat"], chosen["lon"], selection["selection_status"], selection["threshold_applied"],
                chosen["evidence"].get("peak_ndvi"), len(selection["candidates_tried"]),
                koppen_result["koppen_class"], koppen_result["koppen_class_name"], koppen_result["source"],
                r["elevation_m"],
                r["season_source"], ndvi_val.get("count_matches"), ndvi_val.get("agreement_pct"),
            ]

            if not r["seasons"]:
                row = common_fail + season_common + [None] * (len(base_cols) - len(common_fail) - len(season_common)) \
                    + [None] * len(var_cols) + [None, None] + cropint_vals + ["no_season_detected", ""]
                writer.writerow(row)
                continue

            for season_label, payload in r["season_analysis"].items():
                season = payload["season"]
                analysis = payload["analysis"]
                era5_analysis = payload.get("era5_analysis") or {}

                row = common_fail + season_common + [
                    season_label, season_label == primary_label, season["crop_id"],
                    season["start_month"], season["start_day"], season["end_month"], season["end_day"],
                    season["detection"], season.get("calendar_source_citation"), season.get("calendar_verified"),
                ]

                for var in STUDY_VARIABLES:
                    stats = analysis[var]
                    mw_adj = mw_lookup.get((site["id"], season_label, var), {"p_adj": None, "significant_a05": False, "significant_a10": False})
                    mk_adj = mk_lookup.get((site["id"], season_label, var), {"p_adj": None, "significant_a05": False, "significant_a10": False})
                    era5_stats = era5_analysis.get(var, {})
                    row += [
                        stats["p1_mean"], stats["p2_mean"], stats["delta"], stats["n_years_p1"], stats["n_years_p2"],
                        stats["mw_p_raw"], mw_adj["p_adj"], mw_adj["significant_a05"], mw_adj["significant_a10"],
                        stats["mk_trend"], stats["mk_p_raw"], mk_adj["p_adj"], mk_adj["significant_a05"], mk_adj["significant_a10"],
                        stats["sen_slope_per_decade"],
                        era5_stats.get("sen_slope_per_decade"), era5_stats.get("mk_p_raw"),
                        era5_conf.get((site["id"], season_label, var), "not_confirmable" if var not in climate_stats.ERA5_CONFIRMABLE_VARS else None),
                    ]

                rainfall_stats = analysis["seasonal_rainfall_mm"]
                row += [rainfall_stats["cv_pct_p1"], rainfall_stats["cv_pct_p2"]]
                row += cropint_vals
                row += ["ok", ""]
                writer.writerow(row)


def write_crosscheck_csv(results: list[dict], out_path: Path) -> None:
    header = [
        "site_id", "site_name", "lat", "lon",
        "daily_tmax_r", "daily_tmax_bias_c", "daily_tmax_n",
        "daily_tmin_r", "daily_tmin_bias_c", "daily_tmin_n",
        "monthly_rainfall_r", "monthly_rainfall_bias_mm", "monthly_rainfall_n_months",
        "annual_tmax_power_delta", "annual_tmax_era5_delta", "annual_tmax_sign_agrees",
        "annual_rainfall_power_delta", "annual_rainfall_era5_delta", "annual_rainfall_sign_agrees",
        "status", "error",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in results:
            site = r["site"]
            if r["status"] != "ok":
                writer.writerow([site["id"], site["name"], None, None] + [None] * 15 + [r["status"], r.get("error", "")])
                continue

            cc = r["era5_crosscheck"]
            agree = r["era5_annual_agreement"]

            if cc.get("error") or agree is None:
                writer.writerow(
                    [site["id"], site["name"], r["chosen_lat"], r["chosen_lon"]] + [None] * 15
                    + ["failed_era5", cc.get("error", "")]
                )
                continue

            row = [
                site["id"], site["name"], r["chosen_lat"], r["chosen_lon"],
                cc["daily_tmax"]["r"], cc["daily_tmax"]["bias"], cc["daily_tmax"]["n"],
                cc["daily_tmin"]["r"], cc["daily_tmin"]["bias"], cc["daily_tmin"]["n"],
                cc["monthly_rainfall"]["r"], cc["monthly_rainfall"]["bias"], cc["n_common_months"],
                agree["annual_mean_tmax"]["power"]["delta"], agree["annual_mean_tmax"]["era5"]["delta"],
                agree["annual_mean_tmax"]["sign_agrees"],
                agree["annual_rainfall"]["power"]["delta"], agree["annual_rainfall"]["era5"]["delta"],
                agree["annual_rainfall"]["sign_agrees"],
                "ok", "",
            ]
            writer.writerow(row)


def write_ndvi_validation_summary(results: list[dict], out_path: Path) -> None:
    rows = []
    n_with_calendar = 0
    n_count_match = 0
    all_agreements = []
    for r in results:
        if r["status"] != "ok":
            continue
        site = r["site"]
        val = r["ndvi_validation"]
        if val.get("skipped"):
            rows.append({"site_id": site["id"], "site_name": site["name"], "skipped": val["skipped"]})
            continue
        n_with_calendar += 1
        n_count_match += int(val["count_matches"])
        if val.get("agreement_pct") is not None:
            all_agreements.append(val["agreement_pct"])
        rows.append({"site_id": site["id"], "site_name": site["name"], **val})

    summary = {
        "n_sites_with_calendar": n_with_calendar,
        "n_sites_season_count_matches": n_count_match,
        "overall_mean_agreement_pct": round(float(np.mean(all_agreements)), 1) if all_agreements else None,
        "sites": rows,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, default=str)


def build_figures(results: list[dict], mk_lookup: dict, era5_conf: dict, out_dir: Path) -> None:
    from study import figures

    world_rows = []
    for r in results:
        site = r["site"]
        if r["status"] != "ok" or not r.get("seasons"):
            world_rows.append({"region": site["region"], "lat": None, "lon": None, "tmax_delta": None, "rainfall_delta": None, "tmax_era5_confirmed": False})
            continue
        primary_label = _primary_season_label(r)
        analysis = r["season_analysis"][primary_label]["analysis"]
        world_rows.append(
            {
                "region": site["region"],
                "lat": r["chosen_lat"],
                "lon": r["chosen_lon"],
                "tmax_delta": analysis["mean_tmax_c"]["delta"],
                "rainfall_delta": analysis["seasonal_rainfall_mm"]["delta"],
                "tmax_era5_confirmed": era5_conf.get((site["id"], primary_label, "mean_tmax_c")) == "confirmed",
                "rainfall_era5_confirmed": era5_conf.get((site["id"], primary_label, "seasonal_rainfall_mm")) == "confirmed",
            }
        )
    world_rows = [r for r in world_rows if r["lat"] is not None]
    figures.plot_world_map(world_rows, str(out_dir / "fig_rq1_world.png"))

    heatmap_vars = STUDY_VARIABLES + ["cropping_intensity"]
    site_labels, slope_rows, sig_rows, confirmed_rows = [], [], [], []
    for r in results:
        if r["status"] != "ok" or not r.get("seasons"):
            continue
        site = r["site"]
        primary_label = _primary_season_label(r)
        analysis = r["season_analysis"][primary_label]["analysis"]
        site_labels.append(f"{site['name']} ({site['country']})")

        slopes, sigs, confirmed = [], [], []
        for var in STUDY_VARIABLES:
            stats = analysis[var]
            slopes.append(stats["sen_slope_per_decade"] if stats["sen_slope_per_decade"] is not None else np.nan)
            mk_adj = mk_lookup.get((site["id"], primary_label, var), {"significant_a05": False})
            sigs.append(bool(mk_adj["significant_a05"]))
            confirmed.append(era5_conf.get((site["id"], primary_label, var)) == "confirmed")

        cropint = r["crop_intensity"]
        if cropint.get("ok"):
            slopes.append(cropint["sen_slope_per_decade"] if cropint["sen_slope_per_decade"] is not None else np.nan)
            mk_adj = mk_lookup.get((site["id"], "cropint", "peaks_per_year"), {"significant_a05": False})
            sigs.append(bool(mk_adj["significant_a05"]))
            confirmed.append(False)  # cropping intensity has no ERA5 equivalent
        else:
            slopes.append(np.nan)
            sigs.append(False)
            confirmed.append(False)

        slope_rows.append(slopes)
        sig_rows.append(sigs)
        confirmed_rows.append(confirmed)

    if site_labels:
        figures.plot_heatmap(
            site_labels, heatmap_vars, np.array(slope_rows, dtype=float), np.array(sig_rows, dtype=bool),
            str(out_dir / "fig_rq1_heatmap.png"),
            confirmed_matrix=np.array(confirmed_rows, dtype=bool),
        )


async def main() -> None:
    sites = load_sites()
    end_year = latest_full_year()
    log(f"CropShift RQ1 study starting: {len(sites)} sites, POWER/NDVI through {end_year}")

    results = []
    for site in sites:
        try:
            result = await process_site(site, end_year)
        except Exception as exc:  # noqa: BLE001
            log(f"[{site['id']}] CRASHED: {exc}\n{traceback.format_exc()}")
            result = {"site": site, "status": "crashed", "error": str(exc)}
        results.append(result)

    log("All sites processed. Running Benjamini-Hochberg correction (alpha=0.05 primary, 0.10 sensitivity)...")
    mw_lookup, mk_lookup = build_bh_families(results)

    log("Classifying ERA5 trend confirmation for BH-significant POWER trends...")
    era5_conf = build_era5_confirmations(results, mk_lookup)
    n_confirmed = sum(1 for v in era5_conf.values() if v == "confirmed")
    n_same_sign = sum(1 for v in era5_conf.values() if v == "same_sign_not_significant")
    n_contradicted = sum(1 for v in era5_conf.values() if v == "contradicted")
    n_not_confirmable = sum(1 for v in era5_conf.values() if v == "not_confirmable")
    log(f"ERA5 confirmation (of {len(era5_conf)} BH-significant-at-0.10 POWER trends): "
        f"confirmed={n_confirmed} same_sign_not_significant={n_same_sign} contradicted={n_contradicted} not_confirmable={n_not_confirmable}")

    log("Writing rq1_sites.csv...")
    write_sites_csv(results, mw_lookup, mk_lookup, era5_conf, RESULTS_DIR / "rq1_sites.csv")

    log("Writing rq1_crosscheck.csv...")
    write_crosscheck_csv(results, RESULTS_DIR / "rq1_crosscheck.csv")

    log("Writing rq1_ndvi_validation.json...")
    write_ndvi_validation_summary(results, RESULTS_DIR / "rq1_ndvi_validation.json")

    log("Building figures...")
    try:
        build_figures(results, mk_lookup, era5_conf, RESULTS_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"Figure generation failed: {exc}\n{traceback.format_exc()}")

    with open(RESULTS_DIR / "rq1_raw_results.json", "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str)

    n_ok = sum(1 for r in results if r["status"] == "ok")
    log(f"Done. {n_ok}/{len(sites)} sites completed successfully. Outputs in {RESULTS_DIR}")


if __name__ == "__main__":
    asyncio.run(main())
