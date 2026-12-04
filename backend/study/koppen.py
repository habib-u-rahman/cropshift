"""Koppen-Geiger climate classification lookup.

Downloads the Kottek et al. (2006) / Rubel & Kottek 0.5-degree world
Koppen-Geiger ASCII grid once (cached under results/study/cache/koppen/),
then does a nearest-grid-cell lookup per site point. If the download fails
(no network, host unreachable), every site's koppen_class is set to
"not computed" per the study's explicit fallback.
"""

from __future__ import annotations

import io
import zipfile

import httpx
import numpy as np

from study import jsoncache
from study.config import KOPPEN_ASCII_URLS, KOPPEN_GRID_FILENAME

NAMESPACE = "koppen"
GRID_KEY = "grid_v1"

KOPPEN_CLASS_NAMES = {
    "Af": "Tropical, rainforest",
    "Am": "Tropical, monsoon",
    "Aw": "Tropical, savannah",
    "BWh": "Arid, desert, hot",
    "BWk": "Arid, desert, cold",
    "BSh": "Arid, steppe, hot",
    "BSk": "Arid, steppe, cold",
    "Csa": "Temperate, dry summer, hot summer",
    "Csb": "Temperate, dry summer, warm summer",
    "Csc": "Temperate, dry summer, cold summer",
    "Cwa": "Temperate, dry winter, hot summer",
    "Cwb": "Temperate, dry winter, warm summer",
    "Cwc": "Temperate, dry winter, cold summer",
    "Cfa": "Temperate, no dry season, hot summer",
    "Cfb": "Temperate, no dry season, warm summer",
    "Cfc": "Temperate, no dry season, cold summer",
    "Dsa": "Cold, dry summer, hot summer",
    "Dsb": "Cold, dry summer, warm summer",
    "Dsc": "Cold, dry summer, cold summer",
    "Dsd": "Cold, dry summer, very cold winter",
    "Dwa": "Cold, dry winter, hot summer",
    "Dwb": "Cold, dry winter, warm summer",
    "Dwc": "Cold, dry winter, cold summer",
    "Dwd": "Cold, dry winter, very cold winter",
    "Dfa": "Cold, no dry season, hot summer",
    "Dfb": "Cold, no dry season, warm summer",
    "Dfc": "Cold, no dry season, cold summer",
    "Dfd": "Cold, no dry season, very cold winter",
    "ET": "Polar, tundra",
    "EF": "Polar, frost",
}


def _download_grid() -> dict | None:
    cached = jsoncache.load(NAMESPACE, GRID_KEY)
    if cached is not None:
        return cached

    content = None
    last_error = None
    for url in KOPPEN_ASCII_URLS:
        try:
            resp = httpx.get(url, timeout=30, follow_redirects=True)
            resp.raise_for_status()
            content = resp.content
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue

    if content is None:
        return {"ok": False, "error": f"download failed from all mirrors: {last_error}"}

    try:
        z = zipfile.ZipFile(io.BytesIO(content))
        text = z.read(KOPPEN_GRID_FILENAME).decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"could not parse grid archive: {exc}"}

    lats, lons, classes = [], [], []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) != 3:
            continue
        lat_s, lon_s, cls = parts
        lats.append(float(lat_s))
        lons.append(float(lon_s))
        classes.append(cls)

    grid = {"ok": True, "lats": lats, "lons": lons, "classes": classes}
    jsoncache.save(NAMESPACE, GRID_KEY, grid)
    return grid


_grid_cache: dict | None = None


def lookup_koppen_class(lat: float, lon: float) -> dict:
    """Returns {"koppen_class": "Cfa"|"not computed", "koppen_class_name": ..., "source": ...}."""
    global _grid_cache
    if _grid_cache is None:
        _grid_cache = _download_grid()

    if not _grid_cache or not _grid_cache.get("ok"):
        error = _grid_cache.get("error") if _grid_cache else "unknown"
        return {
            "koppen_class": "not computed",
            "koppen_class_name": None,
            "source": f"download/parse failed: {error}",
        }

    grid_lats = np.asarray(_grid_cache["lats"])
    grid_lons = np.asarray(_grid_cache["lons"])
    d2 = (grid_lats - lat) ** 2 + (grid_lons - lon) ** 2
    idx = int(np.argmin(d2))
    cls = _grid_cache["classes"][idx]
    dist_deg = float(np.sqrt(d2[idx]))

    return {
        "koppen_class": cls,
        "koppen_class_name": KOPPEN_CLASS_NAMES.get(cls, "unknown"),
        "nearest_grid_point_distance_deg": round(dist_deg, 3),
        "source": "Kottek et al. 2006 / Rubel & Kottek world Koppen-Geiger map, 0.5-deg ASCII grid "
        "(koeppen-geiger.vu-wien.ac.at), nearest-cell lookup",
    }
