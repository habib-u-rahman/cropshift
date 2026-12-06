"""CropShift RQ2: rotation-optimiser rankings vs SPAM/literature cropping
systems, climate-stress resilience, and a restrict_to_climate_fit ablation.

Run from backend/:
    python -m study.run_rotations

For each of the 24 sites (same chosen point RQ1 already settled on, from
results/study/rq1_sites.csv):
  1. Score all candidate rotations (app.science.rotation_engine.
     score_all_rotations) with this study's fixed settings (study/config.py:
     restrict_to_climate_fit=True, use_detected_seasons=True, equal
     priority weights) -- top-10 ranking + Pareto-optimal set.
  2. Validate the top-10 against SPAM 2020 grown-crop flags
     (results/study/spam_sites.csv) and against the literature crop
     calendar (study/crop_calendars.json, via study/season_calendar.py).
  3. Re-score the baseline top-10 under each of config.STRESS_SCENARIOS
     (+1.5C/-15%, +3.0C/-25%) for a resilience score.
  4. Ablation: repeat (1) with restrict_to_climate_fit=False, to see
     whether the ECOCROP climate-fit filter actually changes rankings/
     SPAM agreement.

Resumable: NASA POWER and ISRIC SoilGrids fetches are cached permanently
under results/study/cache/ (study/power_fetch.py, study/soil_fetch.py;
POWER is in most cases already warm from the RQ1 run, since it's the same
site points and date range) -- killing and re-running this script
re-fetches only what's missing. The rotation-scoring itself is pure local
computation (no upstream calls), so a restart simply recomputes it, fast,
from whatever's on disk.
"""

from __future__ import annotations

import asyncio
import csv
import datetime as dt
import json
import statistics
import traceback
from pathlib import Path

from app.clients.power_client import latest_full_year
from app.science.climatology import build_doy_climatology
from app.science.rotation_engine import SLOTS, score_all_rotations, stress_test_rotations
from study import power_fetch, season_calendar, soil_fetch
from study.config import PERIOD1_START, PERIOD2_START, RESULTS_DIR, SITES_FILE, STRESS_SCENARIOS, rotation_engine_kwargs

LOG_PATH = RESULTS_DIR / "progress.log"
RQ1_SITES_CSV = RESULTS_DIR / "rq1_sites.csv"
SPAM_SITES_CSV = RESULTS_DIR / "spam_sites.csv"

SUB_SCORE_KEYS = ["water_fit", "heat_risk", "soil_health", "soil_suitability", "land_use"]


def log(msg: str) -> None:
    line = f"[{dt.datetime.utcnow().isoformat(timespec='seconds')}Z] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_sites() -> list[dict]:
    with open(SITES_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_chosen_points() -> dict[str, tuple[float, float]]:
    """site_id -> (chosen_lat, chosen_lon), reusing RQ1's site-selection
    output instead of re-running NDVI candidate screening."""
    if not RQ1_SITES_CSV.exists():
        raise FileNotFoundError(f"{RQ1_SITES_CSV} not found -- run `python -m study.run_sites` first")
    points: dict[str, tuple[float, float]] = {}
    with open(RQ1_SITES_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sid = row["site_id"]
            if sid in points or row["status"] != "ok":
                continue
            points[sid] = (float(row["chosen_lat"]), float(row["chosen_lon"]))
    return points


def load_spam_ground_truth() -> dict[str, set[str]]:
    """site_id -> set of crops.json crop ids that MapSPAM 2020 flags as
    grown (cell or surrounding-neighbourhood area share over threshold --
    see study/spam_extract.py)."""
    ground_truth: dict[str, set[str]] = {}
    if not SPAM_SITES_CSV.exists():
        log(f"WARNING: {SPAM_SITES_CSV} not found -- SPAM validation will be skipped")
        return ground_truth
    with open(SPAM_SITES_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["is_grown_crop_cell"] == "True" or row["is_grown_crop_neighbourhood"] == "True":
                ground_truth.setdefault(row["site_id"], set()).add(row["crops_json_id"])
    return ground_truth


def _top_crop_set(result: dict, n: int = 10) -> set[str]:
    crops: set[str] = set()
    for candidate in result["top"][:n]:
        for v in candidate["rotation"].values():
            if v:
                crops.add(v)
    return crops


def _hit_rate(ground_truth: set[str], top_crops: set[str]) -> float | None:
    if not ground_truth:
        return None
    return round(100.0 * len(ground_truth & top_crops) / len(ground_truth), 1)


def _jaccard_pct(a: set, b: set) -> float | None:
    union = a | b
    if not union:
        return None
    return round(100.0 * len(a & b) / len(union), 1)


def _season_calendar_crosscheck(seasons_used: dict | None, calendar_seasons: list[dict]) -> dict:
    """Does the rotation engine's own detected season1/season2 start month
    (app.science.season_detection, via use_detected_seasons=True) fall
    within +-1 calendar month of each literature crop's planting month in
    crop_calendars.json? Mirrors study/season_calendar.validate_against_ndvi's
    circular-month-distance check, applied to the optimiser's own season
    resolution instead of NDVI peaks -- a cross-check, not an override: the
    optimiser still decides its own season windows from climatology."""
    if not seasons_used or not calendar_seasons:
        return {"skipped": True, "matches": [], "agreement_pct": None}

    engine_months = [
        m[0] for m in (seasons_used.get("season1_start"), seasons_used.get("season2_start")) if m
    ]
    matches = []
    for cs in calendar_seasons:
        cal_month = cs["start_month"]
        best = min((min(abs(em - cal_month), 12 - abs(em - cal_month)) for em in engine_months), default=None)
        matches.append(
            {
                "crop_id": cs["crop_id"],
                "calendar_start_month": cal_month,
                "closest_engine_month_distance": best,
                "within_1_month": bool(best is not None and best <= 1),
            }
        )
    n_within = sum(1 for m in matches if m["within_1_month"])
    return {
        "skipped": False,
        "matches": matches,
        "agreement_pct": round(100.0 * n_within / len(matches), 1) if matches else None,
    }


async def process_site(site: dict, lat: float, lon: float, end_year: int) -> dict:
    site_id = site["id"]
    current_crops = site["candidate_crops"]
    water_regime = site["water_regime"]

    log(f"[{site_id}] fetching NASA POWER + ISRIC SoilGrids for ({lat}, {lon})...")
    power = await power_fetch.fetch_power(lat, lon, PERIOD1_START, end_year)
    climatology = build_doy_climatology(power["series"], recent_start_year=PERIOD2_START) if power.get("ok") else None
    if climatology is None:
        log(f"[{site_id}] WARNING: NASA POWER unavailable ({power.get('error')}) -- scores fall back to neutral climate assumptions")

    soil = await soil_fetch.fetch_soil(lat, lon)
    soil_layers = soil["layers"] if soil.get("ok") and not soil.get("all_null") and not soil.get("any_null") else None
    if soil_layers is None:
        log(
            f"[{site_id}] WARNING: ISRIC SoilGrids unusable (ok={soil.get('ok')}, "
            f"all_null={soil.get('all_null')}, any_null={soil.get('any_null')}) -- soil sub-scores fall back to neutral"
        )

    calendar_seasons = season_calendar.primary_seasons_for_site(site_id, current_crops)

    baseline_kwargs = rotation_engine_kwargs(lat=lat, lon=lon, water_regime=water_regime, top_n=10)
    baseline = score_all_rotations(climatology, soil_layers, current_crops=current_crops, **baseline_kwargs)

    ablation_kwargs = rotation_engine_kwargs(
        lat=lat, lon=lon, water_regime=water_regime, top_n=10, restrict_to_climate_fit=False
    )
    ablation = score_all_rotations(climatology, soil_layers, current_crops=current_crops, **ablation_kwargs)

    stress_results = {}
    for delta_temp_c, rainfall_change_pct in STRESS_SCENARIOS:
        stress_kwargs = rotation_engine_kwargs(lat=lat, lon=lon, water_regime=water_regime, top_n=10)
        stress_results[(delta_temp_c, rainfall_change_pct)] = stress_test_rotations(
            climatology,
            soil_layers,
            current_crops=current_crops,
            delta_temp_c=delta_temp_c,
            rainfall_change_pct=rainfall_change_pct,
            **stress_kwargs,
        )

    season_crosscheck = _season_calendar_crosscheck(baseline.get("seasons_used"), calendar_seasons)

    log(
        f"[{site_id}] done -- {baseline['candidates_evaluated']} candidates (baseline), "
        f"{ablation['candidates_evaluated']} (no climate-fit restriction), "
        f"season-calendar agreement={season_crosscheck.get('agreement_pct')}%"
    )

    return {
        "site": site,
        "lat": lat,
        "lon": lon,
        "status": "ok",
        "baseline": baseline,
        "ablation": ablation,
        "stress_results": stress_results,
        "calendar_seasons": calendar_seasons,
        "season_crosscheck": season_crosscheck,
        "soil_usable": soil_layers is not None,
        "climatology_usable": climatology is not None,
    }


def _rotation_row(site: dict, variant: str, rank: int, candidate: dict) -> list:
    return (
        [site["id"], site["name"], site["region"], site["water_regime"], variant, rank]
        + [candidate["rotation"].get(slot) for slot in SLOTS]
        + [candidate["sub_scores"][k] for k in SUB_SCORE_KEYS]
        + [
            candidate["base_score_0_100"],
            candidate["priority_weighted_score_0_100"],
            "; ".join(candidate["reasons"]),
            "; ".join(candidate["warnings"]),
        ]
    )


ROTATION_HEADER = (
    ["site_id", "site_name", "region", "water_regime", "variant", "rank"]
    + SLOTS
    + SUB_SCORE_KEYS
    + ["base_score_0_100", "priority_weighted_score_0_100", "reasons", "warnings"]
)


def write_top_rotations_csv(results: list[dict], out_path: Path) -> None:
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(ROTATION_HEADER)
        for r in results:
            if r["status"] != "ok":
                continue
            site = r["site"]
            for variant, key in (("baseline", "baseline"), ("no_climate_fit_restriction", "ablation")):
                for rank, candidate in enumerate(r[key]["top"], 1):
                    writer.writerow(_rotation_row(site, variant, rank, candidate))


def write_pareto_csv(results: list[dict], out_path: Path) -> None:
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["pareto_rank" if c == "rank" else c for c in ROTATION_HEADER])
        for r in results:
            if r["status"] != "ok":
                continue
            site = r["site"]
            for variant, key in (("baseline", "baseline"), ("no_climate_fit_restriction", "ablation")):
                for rank, candidate in enumerate(r[key]["pareto_optimal"], 1):
                    writer.writerow(_rotation_row(site, variant, rank, candidate))


def write_spam_validation_csv(results: list[dict], ground_truth: dict[str, set[str]], out_path: Path) -> None:
    header = [
        "site_id", "site_name", "water_regime", "variant",
        "n_spam_grown_crops", "spam_grown_crops", "spam_matched_in_top10", "spam_hit_rate_pct", "spam_missed",
        "n_literature_crops", "literature_crops", "literature_matched_in_top10", "literature_hit_rate_pct", "literature_missed",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in results:
            if r["status"] != "ok":
                continue
            site = r["site"]
            spam_gt = ground_truth.get(site["id"], set())
            literature_gt = set(site["candidate_crops"])
            for variant, key in (("baseline", "baseline"), ("no_climate_fit_restriction", "ablation")):
                top_crops = _top_crop_set(r[key])
                spam_matched = spam_gt & top_crops
                lit_matched = literature_gt & top_crops
                writer.writerow(
                    [
                        site["id"], site["name"], site["water_regime"], variant,
                        len(spam_gt), ",".join(sorted(spam_gt)), len(spam_matched), _hit_rate(spam_gt, top_crops),
                        ",".join(sorted(spam_gt - top_crops)),
                        len(literature_gt), ",".join(sorted(literature_gt)), len(lit_matched), _hit_rate(literature_gt, top_crops),
                        ",".join(sorted(literature_gt - top_crops)),
                    ]
                )


def write_stress_test_csv(results: list[dict], out_path: Path) -> None:
    header = (
        ["site_id", "site_name", "water_regime", "delta_temp_c", "rainfall_change_pct", "resilience_rank"]
        + SLOTS
        + ["baseline_score_0_100", "stressed_score_0_100", "score_drop", "resilience_score_0_100"]
    )
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in results:
            if r["status"] != "ok":
                continue
            site = r["site"]
            for (delta_temp_c, rainfall_change_pct), stress_result in r["stress_results"].items():
                for rank, row in enumerate(stress_result["results"], 1):
                    writer.writerow(
                        [site["id"], site["name"], site["water_regime"], delta_temp_c, rainfall_change_pct, rank]
                        + [row["rotation"].get(slot) for slot in SLOTS]
                        + [
                            row["baseline_score_0_100"],
                            row["stressed_score_0_100"],
                            row["score_drop"],
                            row["resilience_score_0_100"],
                        ]
                    )


def write_ablation_summary_csv(results: list[dict], ground_truth: dict[str, set[str]], out_path: Path) -> None:
    header = [
        "site_id", "site_name", "water_regime",
        "candidates_evaluated_baseline", "candidates_evaluated_no_climate_fit_restriction",
        "top1_baseline", "top1_no_climate_fit_restriction", "top1_same",
        "top10_crop_set_jaccard_pct",
        "spam_hit_rate_baseline_pct", "spam_hit_rate_no_climate_fit_restriction_pct", "spam_hit_rate_delta_pct",
        "season_calendar_agreement_pct",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in results:
            if r["status"] != "ok":
                continue
            site = r["site"]
            baseline, ablation = r["baseline"], r["ablation"]
            top1_b = baseline["top"][0]["rotation"] if baseline["top"] else None
            top1_a = ablation["top"][0]["rotation"] if ablation["top"] else None
            top10_b, top10_a = _top_crop_set(baseline), _top_crop_set(ablation)
            spam_gt = ground_truth.get(site["id"], set())
            hit_b, hit_a = _hit_rate(spam_gt, top10_b), _hit_rate(spam_gt, top10_a)
            writer.writerow(
                [
                    site["id"], site["name"], site["water_regime"],
                    baseline["candidates_evaluated"], ablation["candidates_evaluated"],
                    json.dumps(top1_b), json.dumps(top1_a), top1_b == top1_a,
                    _jaccard_pct(top10_b, top10_a),
                    hit_b, hit_a, (round(hit_a - hit_b, 1) if hit_a is not None and hit_b is not None else None),
                    r["season_crosscheck"].get("agreement_pct"),
                ]
            )


def log_summary(results: list[dict], ground_truth: dict[str, set[str]]) -> None:
    ok_results = [r for r in results if r["status"] == "ok"]
    if not ok_results:
        log("No sites completed successfully -- skipping summary stats")
        return

    spam_hits_baseline = [
        h for r in ok_results
        if (h := _hit_rate(ground_truth.get(r["site"]["id"], set()), _top_crop_set(r["baseline"]))) is not None
    ]
    lit_hits_baseline = [
        h for r in ok_results
        if (h := _hit_rate(set(r["site"]["candidate_crops"]), _top_crop_set(r["baseline"]))) is not None
    ]
    log(
        f"SPAM top-10 hit-rate (baseline, n={len(spam_hits_baseline)} sites with SPAM ground truth): "
        f"mean={statistics.mean(spam_hits_baseline):.1f}% median={statistics.median(spam_hits_baseline):.1f}%"
        if spam_hits_baseline else "SPAM top-10 hit-rate: no sites had usable SPAM ground truth"
    )
    log(
        f"Literature-calendar top-10 hit-rate (baseline, n={len(lit_hits_baseline)}): "
        f"mean={statistics.mean(lit_hits_baseline):.1f}% median={statistics.median(lit_hits_baseline):.1f}%"
        if lit_hits_baseline else "Literature-calendar top-10 hit-rate: no sites had candidate crops"
    )

    for delta_temp_c, rainfall_change_pct in STRESS_SCENARIOS:
        resiliences = [
            row["resilience_score_0_100"]
            for r in ok_results
            for row in r["stress_results"].get((delta_temp_c, rainfall_change_pct), {}).get("results", [])
        ]
        if resiliences:
            log(
                f"Stress scenario (+{delta_temp_c}C, {rainfall_change_pct}% rainfall): "
                f"mean resilience={statistics.mean(resiliences):.1f} median={statistics.median(resiliences):.1f} "
                f"min={min(resiliences):.1f} (n={len(resiliences)} rotations across {len(ok_results)} sites)"
            )

    top1_same_count = sum(
        1 for r in ok_results
        if r["baseline"]["top"] and r["ablation"]["top"]
        and r["baseline"]["top"][0]["rotation"] == r["ablation"]["top"][0]["rotation"]
    )
    log(
        f"Ablation (restrict_to_climate_fit True vs False): top-1 rotation unchanged at "
        f"{top1_same_count}/{len(ok_results)} sites"
    )


def _json_safe_results(results: list[dict]) -> list[dict]:
    """json.dump can't serialize dict keys that aren't str/int/float/bool/
    None -- `stress_results` is keyed by (delta_temp_c, rainfall_change_pct)
    tuples, so stringify just that one dict's keys before dumping."""
    safe = []
    for r in results:
        r2 = dict(r)
        if "stress_results" in r2:
            r2["stress_results"] = {f"{dtc}_{rp}": v for (dtc, rp), v in r2["stress_results"].items()}
        safe.append(r2)
    return safe


async def main() -> None:
    sites = load_sites()
    chosen_points = load_chosen_points()
    ground_truth = load_spam_ground_truth()
    end_year = latest_full_year()
    log(
        f"CropShift RQ2 study starting: {len(sites)} sites, stress scenarios={STRESS_SCENARIOS}, "
        f"POWER/climatology through {end_year}"
    )

    results = []
    for site in sites:
        site_id = site["id"]
        point = chosen_points.get(site_id)
        if point is None:
            log(f"[{site_id}] SKIPPED: no successful RQ1 site-selection point found")
            results.append({"site": site, "status": "skipped_no_chosen_point"})
            continue
        lat, lon = point
        try:
            result = await process_site(site, lat, lon, end_year)
        except Exception as exc:  # noqa: BLE001
            log(f"[{site_id}] CRASHED: {exc}\n{traceback.format_exc()}")
            result = {"site": site, "status": "crashed", "error": str(exc)}
        results.append(result)

    log("All sites processed. Writing CSVs...")
    write_top_rotations_csv(results, RESULTS_DIR / "rq2_top_rotations.csv")
    write_pareto_csv(results, RESULTS_DIR / "rq2_pareto.csv")
    write_spam_validation_csv(results, ground_truth, RESULTS_DIR / "rq2_spam_validation.csv")
    write_stress_test_csv(results, RESULTS_DIR / "rq2_stress_test.csv")
    write_ablation_summary_csv(results, ground_truth, RESULTS_DIR / "rq2_ablation_summary.csv")

    log_summary(results, ground_truth)

    with open(RESULTS_DIR / "rq2_raw_results.json", "w", encoding="utf-8") as f:
        json.dump(_json_safe_results(results), f, indent=2, default=str)

    n_ok = sum(1 for r in results if r["status"] == "ok")
    log(f"Done. {n_ok}/{len(sites)} sites completed successfully. Outputs in {RESULTS_DIR}")


if __name__ == "__main__":
    asyncio.run(main())
