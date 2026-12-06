"""Per-site SPAM crop-share extraction (RQ2/RQ3 preparation step).

For each site in sites.json, samples a gridded global crop-area product at
the 10 km cell containing the site's coordinates and at the mean of the
surrounding 3x3 cell neighbourhood (~30 km box), converts each crop's area
into a *share of total cropped area* at that location, and flags crops at
or above GROWN_CROP_SHARE_THRESHOLD_PCT as "grown crops" for that site.

DATA SOURCE -- IMPORTANT SUBSTITUTION, read before using this output
----------------------------------------------------------------------
The brief asked for IFPRI MapSPAM 2020 **harvested area, all technologies**
from Harvard Dataverse (https://doi.org/10.7910/DVN/SWPENT). That exact
file is NOT what this script reads, for a concrete reason discovered while
building this pipeline:

  Every data file in that Dataverse entry (confirmed via its API metadata,
  Dec 2026) is gated behind a mandatory "Guestbook" response -- a web form
  (name/institution/country/intended use) that Harvard Dataverse requires
  per-file before any download, including through its REST API
  (`/api/access/datafile/<id>` returns HTTP 400 "You may not download this
  file without the required Guestbook response" with no documented
  unauthenticated/scriptable way to submit one). That gate could not be
  passed non-interactively, and this script does not fabricate a person's
  identity to submit a web form on their behalf -- so the official
  harvested-area file was not downloaded. See REPORT note in the task
  summary for how to finish this manually if the true harvested-area
  numbers are needed.

  As a substitute, this script uses SPAM2020 v2r2 **physical area, all
  technologies**, mirrored by FAO as public, ungated per-crop GeoTIFFs at
  https://storage.googleapis.com/fao-gismgr-afirm-data/DATA/AFIRM/MAPSET/SPAM2020-PHYSICAL-AREA/
  (same underlying SPAM2020 v2r2 model run as the Dataverse release; FAO
  catalog record https://data.fao.org/catalog/iso/3757ea29-7c21-419e-a9d0-46e0b268049e).
  "Physical area" (land actually under the crop) differs from "harvested
  area" (area actually harvested, which exceeds physical area wherever a
  field is cropped more than once a year) -- for single-cropped sites they
  are close; for any of this study's double-cropped sites (e.g. Faisalabad,
  Ludhiana, Shijiazhuang, Nile Delta, Fergana) physical-area shares will
  under-represent a crop's true share of cropping activity. This
  distinction is recorded in every output row via the `area_variable`
  column rather than silently relabelled.

All 46 SPAM2020 crop-code GeoTIFFs (ALL-technology layer) were downloaded
into SPAM_DIR by this same work session; see that directory for the raw
files and `spam_download_log.json` for exactly which URLs were fetched.

Run as `python -m study.spam_extract` from the `backend/` directory.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from study.config import CACHE_DIR, RESULTS_DIR, SITES_FILE

SPAM_DIR = CACHE_DIR / "spam"
OUTPUT_CSV = RESULTS_DIR / "spam_sites.csv"
RQ1_SITES_CSV = RESULTS_DIR / "rq1_sites.csv"

AREA_VARIABLE = "physical_area"  # see module docstring: substituted for harvested_area
TECHNOLOGY = "ALL"  # sum of irrigated + rainfed + subsistence, i.e. "all technologies"
SPAM_FILENAME_TEMPLATE = "SPAM2020-PHYSICAL-AREA.{code}.ALL.tif"

GROWN_CROP_SHARE_THRESHOLD_PCT = 10.0

# SPAM2020 v2r2 4-letter crop code -> this app's crops.json id.
# "exact": SPAM tracks this crop on its own.
# "grouped": SPAM lumps this crop into a broader catch-all category together
# with other crops not individually tracked, so the extracted share is for
# the whole group, not this crop alone.
SPAM_CODE_TO_CROP_IDS: dict[str, list[tuple[str, str]]] = {
    "WHEA": [("wheat", "exact")],
    "RICE": [("rice", "exact")],
    "MAIZ": [("maize", "exact")],
    "COTT": [("cotton", "exact")],
    "SUGC": [("sugarcane", "exact")],
    "CHIC": [("chickpea", "exact")],
    "LENT": [("lentil", "exact")],
    "SORG": [("sorghum", "exact")],
    "PMIL": [("pearl_millet", "exact")],
    # SPAM "rapeseed/canola" (RAPE) is the closest match to this app's
    # combined "mustard / canola (rapeseed-mustard)" crop entry.
    "RAPE": [("mustard", "exact")],
    "POTA": [("potato", "exact")],
    "SOYB": [("soybean", "exact")],
    "BARL": [("barley", "exact")],
    "GROU": [("groundnut", "exact")],
    "COWP": [("cowpea", "exact")],
    "BEAN": [("common_bean", "exact")],
    "SUNF": [("sunflower", "exact")],
    "CASS": [("cassava", "exact")],
    "SWPO": [("sweet_potato", "exact")],
    # SPAM's "other pulses" (OPUL) catch-all is the nearest match for both
    # mungbean and faba bean -- neither has its own SPAM crop code, so both
    # share one group-level share figure (duplicated across both rows,
    # flagged "grouped").
    "OPUL": [("mungbean", "grouped"), ("faba_bean", "grouped")],
    # SPAM's "other cereals" (OCER) catch-all is the nearest match for tef,
    # which has no dedicated SPAM crop code.
    "OCER": [("tef", "grouped")],
}

# crops.json ids with no SPAM crop code or catch-all group at all (not even
# an approximate one) -- berseem clover is a fodder/cover legume outside
# SPAM's commodity-crop classification.
UNMAPPED_CROPS_JSON_IDS = ["berseem_clover"]


def _load_sites() -> list[dict]:
    with open(SITES_FILE, encoding="utf-8") as f:
        return json.load(f)


def _load_rq1_chosen_coords() -> dict[str, tuple[float, float]]:
    """Read-only lookup of the RQ1-chosen site coordinate (chosen_lat/
    chosen_lon in rq1_sites.csv), so RQ2/RQ3 sample the exact same point
    RQ1 analysed rather than an arbitrary sites.json candidate. Never
    writes to this file -- it belongs to the RQ1 pipeline. Falls back
    silently (per-site) if the file is missing, unreadable, or doesn't yet
    have a row for a given site_id (e.g. RQ1 still running)."""
    coords: dict[str, tuple[float, float]] = {}
    if not RQ1_SITES_CSV.exists():
        return coords
    try:
        with open(RQ1_SITES_CSV, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                sid = row.get("site_id")
                lat, lon = row.get("chosen_lat"), row.get("chosen_lon")
                if sid and sid not in coords and lat and lon:
                    try:
                        coords[sid] = (float(lat), float(lon))
                    except ValueError:
                        continue
    except (OSError, csv.Error):
        return {}
    return coords


def _site_coord(site: dict, rq1_coords: dict[str, tuple[float, float]]) -> tuple[float, float, str]:
    sid = site["id"]
    if sid in rq1_coords:
        lat, lon = rq1_coords[sid]
        return lat, lon, "rq1_chosen"
    candidates = site.get("candidates", [])
    if candidates:
        return candidates[0]["lat"], candidates[0]["lon"], "sites_json_candidate_0_fallback"
    raise ValueError(f"site {sid} has no candidates and no rq1_sites.csv coordinate")


def _sample_raster(path: Path, lat: float, lon: float) -> dict:
    """Returns the cell value and the nodata-excluding 3x3 neighbourhood
    mean (~30 km box centred on the site) for one crop's GeoTIFF."""
    import rasterio

    with rasterio.open(path) as ds:
        nodata = ds.nodata
        row, col = ds.index(lon, lat)
        if not (0 <= row < ds.height and 0 <= col < ds.width):
            return {"cell_ha": None, "neighbourhood_mean_ha": None, "nodata": True}
        arr = ds.read(
            1,
            window=rasterio.windows.Window(
                col_off=max(col - 1, 0),
                row_off=max(row - 1, 0),
                width=min(3, ds.width - max(col - 1, 0)),
                height=min(3, ds.height - max(row - 1, 0)),
            ),
        )
        cell_val = ds.read(1, window=rasterio.windows.Window(col, row, 1, 1))[0, 0]
        cell_is_nodata = nodata is not None and cell_val <= nodata + 1.0
        valid = arr[arr > (nodata + 1.0 if nodata is not None else -1e30)]
        nbhd_mean = float(np.mean(valid)) if valid.size > 0 else None
        return {
            "cell_ha": None if cell_is_nodata else float(cell_val),
            "neighbourhood_mean_ha": nbhd_mean,
            "nodata": cell_is_nodata,
        }


def extract() -> list[dict]:
    sites = _load_sites()
    rq1_coords = _load_rq1_chosen_coords()
    available_codes = sorted(
        code for code in SPAM_CODE_TO_CROP_IDS if (SPAM_DIR / SPAM_FILENAME_TEMPLATE.format(code=code)).exists()
    )
    missing_codes = sorted(set(SPAM_CODE_TO_CROP_IDS) - set(available_codes))

    rows: list[dict] = []
    for site in sites:
        sid = site["id"]
        lat, lon, coord_source = _site_coord(site, rq1_coords)

        per_code_cell: dict[str, float] = {}
        per_code_nbhd: dict[str, float] = {}
        per_code_nodata: dict[str, bool] = {}
        for code in available_codes:
            path = SPAM_DIR / SPAM_FILENAME_TEMPLATE.format(code=code)
            sample = _sample_raster(path, lat, lon)
            per_code_cell[code] = sample["cell_ha"] or 0.0
            per_code_nbhd[code] = sample["neighbourhood_mean_ha"] or 0.0
            per_code_nodata[code] = sample["nodata"]

        total_cell_ha = sum(per_code_cell.values())
        total_nbhd_ha = sum(per_code_nbhd.values())
        site_is_ocean_or_nodata = all(per_code_nodata.values())

        for code in available_codes:
            cell_ha = per_code_cell[code]
            nbhd_ha = per_code_nbhd[code]
            cell_share_pct = round(100.0 * cell_ha / total_cell_ha, 3) if total_cell_ha > 0 else None
            nbhd_share_pct = round(100.0 * nbhd_ha / total_nbhd_ha, 3) if total_nbhd_ha > 0 else None
            for crop_id, mapping_type in SPAM_CODE_TO_CROP_IDS[code]:
                rows.append(
                    {
                        "site_id": sid,
                        "site_name": site["name"],
                        "lat": lat,
                        "lon": lon,
                        "coord_source": coord_source,
                        "spam_crop_code": code,
                        "crops_json_id": crop_id,
                        "mapping_type": mapping_type,
                        "area_variable": AREA_VARIABLE,
                        "technology": TECHNOLOGY,
                        "cell_area_ha": round(cell_ha, 2),
                        "neighbourhood_mean_area_ha": round(nbhd_ha, 2),
                        "cell_share_pct": cell_share_pct,
                        "neighbourhood_share_pct": nbhd_share_pct,
                        "is_grown_crop_cell": (cell_share_pct is not None and cell_share_pct >= GROWN_CROP_SHARE_THRESHOLD_PCT),
                        "is_grown_crop_neighbourhood": (nbhd_share_pct is not None and nbhd_share_pct >= GROWN_CROP_SHARE_THRESHOLD_PCT),
                        "cell_is_nodata_ocean": per_code_nodata[code],
                        "candidate_crop_in_sites_json": crop_id in site.get("candidate_crops", []),
                    }
                )

        for crop_id in UNMAPPED_CROPS_JSON_IDS:
            rows.append(
                {
                    "site_id": sid,
                    "site_name": site["name"],
                    "lat": lat,
                    "lon": lon,
                    "coord_source": coord_source,
                    "spam_crop_code": None,
                    "crops_json_id": crop_id,
                    "mapping_type": "unmapped_no_spam_equivalent",
                    "area_variable": AREA_VARIABLE,
                    "technology": TECHNOLOGY,
                    "cell_area_ha": None,
                    "neighbourhood_mean_area_ha": None,
                    "cell_share_pct": None,
                    "neighbourhood_share_pct": None,
                    "is_grown_crop_cell": None,
                    "is_grown_crop_neighbourhood": None,
                    "cell_is_nodata_ocean": site_is_ocean_or_nodata,
                    "candidate_crop_in_sites_json": crop_id in site.get("candidate_crops", []),
                }
            )

    if missing_codes:
        print(f"WARNING: {len(missing_codes)} SPAM crop code(s) had no downloaded raster and were skipped: {missing_codes}")
    return rows


def main() -> None:
    rows = extract()
    fieldnames = list(rows[0].keys()) if rows else []
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows ({OUTPUT_CSV})")


if __name__ == "__main__":
    main()
