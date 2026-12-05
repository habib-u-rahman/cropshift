"""Step 5 figures: fig_rq1_world.png and fig_rq1_heatmap.png.

No cartopy/geopandas in this environment, so the world map is drawn by hand:
a Natural Earth 1:110m land-polygon GeoJSON (downloaded once, cached) is
rendered as plain equirectangular (lon, lat) patches, with site markers
colored by region, sized by |change|, and edge-colored by sign.
"""

from __future__ import annotations

import httpx
import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

from study import jsoncache
from study.config import FIGURE_DPI, REGION_COLORS, WORLD_OUTLINE_GEOJSON_URLS

NAMESPACE = "world_outline"
GEOJSON_KEY = "ne_110m_land"


def _download_world_outline() -> dict | None:
    cached = jsoncache.load(NAMESPACE, GEOJSON_KEY)
    if cached is not None:
        return cached

    for url in WORLD_OUTLINE_GEOJSON_URLS:
        try:
            resp = httpx.get(url, timeout=30, follow_redirects=True)
            resp.raise_for_status()
            geojson = resp.json()
            jsoncache.save(NAMESPACE, GEOJSON_KEY, geojson)
            return geojson
        except Exception:  # noqa: BLE001
            continue
    return None


def _draw_land(ax):
    geojson = _download_world_outline()
    if geojson is None:
        ax.set_facecolor("#eef2f5")
        ax.text(0, 0, "world outline unavailable (download failed)", ha="center", va="center", fontsize=8, color="#888")
        return

    def polygon_rings(geometry):
        if geometry["type"] == "Polygon":
            yield geometry["coordinates"][0]
        elif geometry["type"] == "MultiPolygon":
            for poly in geometry["coordinates"]:
                yield poly[0]

    for feature in geojson["features"]:
        for ring in polygon_rings(feature["geometry"]):
            patch = mpatches.Polygon(ring, closed=True, facecolor="#e4e8eb", edgecolor="#b8c0c6", linewidth=0.4, zorder=1)
            ax.add_patch(patch)


def _scaled_sizes(abs_values: list[float], min_size: float = 40, max_size: float = 400) -> list[float]:
    arr = np.array([v if v is not None else 0.0 for v in abs_values])
    if arr.max() == 0:
        return [min_size] * len(arr)
    return list(min_size + (arr / arr.max()) * (max_size - min_size))


def plot_world_map(rows: list[dict], out_path: str) -> None:
    """rows: list of {"region", "lat", "lon", "tmax_delta", "rainfall_delta",
    "tmax_era5_confirmed", "rainfall_era5_confirmed"}. A black center dot
    marks a site whose trend for that panel's variable is ERA5-confirmed
    (BH-significant in POWER, same sign AND significant in ERA5-Land)."""

    fig, axes = plt.subplots(2, 1, figsize=(13, 13), dpi=FIGURE_DPI)
    panels = [
        ("tmax_delta", "tmax_era5_confirmed", "Main-season mean Tmax change, P2 (2013-latest) minus P1 (2001-2012) [°C]", axes[0]),
        ("rainfall_delta", "rainfall_era5_confirmed", "Main-season rainfall change, P2 minus P1 [mm/season]", axes[1]),
    ]

    for field, confirmed_field, title, ax in panels:
        _draw_land(ax)
        valid = [r for r in rows if r.get(field) is not None]
        sizes = _scaled_sizes([abs(r[field]) for r in valid])
        for r, size in zip(valid, sizes):
            edge = "#b2182b" if r[field] > 0 else ("#2166ac" if r[field] < 0 else "#888888")
            ax.scatter(
                r["lon"],
                r["lat"],
                s=size,
                color=REGION_COLORS.get(r["region"], "#333333"),
                edgecolor=edge,
                linewidth=1.8,
                zorder=3,
                alpha=0.9,
            )
            if r.get(confirmed_field):
                ax.scatter(r["lon"], r["lat"], s=max(10, size * 0.08), color="black", zorder=4)
        missing = [r for r in rows if r.get(field) is None]
        for r in missing:
            ax.scatter(r["lon"], r["lat"], s=30, color="none", edgecolor="#999999", linewidth=0.8, marker="x", zorder=3)

        ax.set_xlim(-170, 180)
        ax.set_ylim(-55, 65)
        ax.set_title(title, fontsize=11)
        ax.set_xlabel("Longitude")
        ax.set_ylabel("Latitude")
        ax.set_aspect("equal")

    region_handles = [
        Line2D([0], [0], marker="o", color="w", markerfacecolor=c, markersize=9, label=r)
        for r, c in REGION_COLORS.items()
    ]
    sign_handles = [
        Line2D([0], [0], marker="o", color="w", markerfacecolor="#cccccc", markeredgecolor="#b2182b", markeredgewidth=2, markersize=9, label="increase"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor="#cccccc", markeredgecolor="#2166ac", markeredgewidth=2, markersize=9, label="decrease"),
        Line2D([0], [0], marker="o", color="black", markersize=5, linewidth=0, label="ERA5-confirmed"),
        Line2D([0], [0], marker="x", color="#999999", markersize=8, linewidth=0, label="missing / not computed"),
    ]
    fig.legend(
        handles=region_handles + sign_handles,
        loc="lower center",
        ncol=4,
        fontsize=8,
        frameon=False,
        bbox_to_anchor=(0.5, -0.02),
    )
    fig.suptitle("CropShift RQ1 -- site climate change signal (fill = region, edge = sign, size = |magnitude|, black dot = ERA5-confirmed)", fontsize=13)
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    fig.savefig(out_path, dpi=FIGURE_DPI, bbox_inches="tight")
    plt.close(fig)


def plot_heatmap(
    site_labels: list[str],
    variable_labels: list[str],
    slope_matrix: np.ndarray,
    significant_matrix: np.ndarray,
    out_path: str,
    confirmed_matrix: np.ndarray | None = None,
) -> None:
    """slope_matrix, significant_matrix: shape (n_sites, n_vars). Cells with
    significant_matrix == False get a hatch overlay (not BH-significant at
    alpha=0.05). confirmed_matrix (same shape, optional): a black dot marks
    a cell whose trend is also ERA5-confirmed."""

    n_sites, n_vars = slope_matrix.shape
    fig, ax = plt.subplots(figsize=(max(8, n_vars * 1.3), max(8, n_sites * 0.35)), dpi=FIGURE_DPI)

    finite = slope_matrix[np.isfinite(slope_matrix)]
    vmax = np.nanpercentile(np.abs(finite), 95) if finite.size else 1.0
    vmax = vmax if vmax > 0 else 1.0

    im = ax.imshow(slope_matrix, cmap="RdBu_r", vmin=-vmax, vmax=vmax, aspect="auto")

    for i in range(n_sites):
        for j in range(n_vars):
            if np.isnan(slope_matrix[i, j]):
                ax.add_patch(mpatches.Rectangle((j - 0.5, i - 0.5), 1, 1, facecolor="#dddddd", edgecolor="#bbbbbb"))
            elif not significant_matrix[i, j]:
                ax.add_patch(mpatches.Rectangle((j - 0.5, i - 0.5), 1, 1, facecolor="none", edgecolor="#555555", hatch="///", linewidth=0.3))
            if confirmed_matrix is not None and confirmed_matrix[i, j]:
                ax.scatter([j], [i], s=18, color="black", zorder=5)

    ax.set_xticks(range(n_vars))
    ax.set_xticklabels(variable_labels, rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(n_sites))
    ax.set_yticklabels(site_labels, fontsize=8)
    title = "CropShift RQ1 -- Sen's slope per decade (full series Mann-Kendall), hatched = not significant after BH (alpha=0.05)"
    if confirmed_matrix is not None:
        title += ", black dot = ERA5-confirmed"
    ax.set_title(title, fontsize=10)

    cbar = fig.colorbar(im, ax=ax, shrink=0.6)
    cbar.set_label("Sen's slope per decade")

    fig.tight_layout()
    fig.savefig(out_path, dpi=FIGURE_DPI, bbox_inches="tight")
    plt.close(fig)
