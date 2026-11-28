"""Small matplotlib helpers for notebooks (house colours: blues for magnitude, terracotta/blue around 1 for LQ)."""
import json

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import PolyCollection
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

from src.geography import county_geojson, load_cbsa_points

BLUE, TERRA, NAVY, GREY, LINE = "#2A6FBF", "#A8432F", "#0E2742", "#8A8F98", "#D8DCE3"
LQ_CMAP = LinearSegmentedColormap.from_list("lq", [TERRA, "#F2F3F5", BLUE])


def us_basemap(ax, lower48=True):
    """Light county outlines of the lower 48 states as a base map (from the cached Census county GeoJSON)."""
    gj = json.loads(county_geojson().read_text())
    polys = []
    for f in gj["features"]:
        if lower48 and f["properties"]["state"] in ("AK", "HI", "PR"):
            continue
        g = f["geometry"]
        rings = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        polys += [np.array(r[0]) for r in rings]
    ax.add_collection(PolyCollection(polys, facecolor="#F7F8FA", edgecolor="white", linewidth=0.2))
    ax.set_xlim(-125, -66.5); ax.set_ylim(24, 50); ax.set_aspect(1.25); ax.axis("off")


def metro_bubbles(ax, df, size_col, lq_col, title, max_size=900, min_count=None):
    """Bubbles on CBSA internal points: size = size_col, colour = LQ (log scale, 0.25-4). df: polars, region_id = CBSA."""
    pts = df.join(load_cbsa_points(), left_on="region_id", right_on="cbsa_code", how="inner").sort(size_col, descending=True)
    us_basemap(ax)
    v = pts[size_col].to_numpy().astype(float)
    lq = np.log2(np.clip(pts[lq_col].fill_null(1).to_numpy(), 0.25, 4))
    sc = ax.scatter(pts["lon"], pts["lat"], s=max_size * v / v.max(), c=lq, cmap=LQ_CMAP, norm=TwoSlopeNorm(0, -2, 2),
                    edgecolors=GREY, linewidths=0.4, alpha=0.9)
    cb = plt.colorbar(sc, ax=ax, fraction=0.025, pad=0.01, ticks=np.log2([0.25, 0.5, 1, 2, 4]))
    cb.ax.set_yticklabels(["0.25", "0.5", "1", "2", "4"]); cb.set_label("LQ")
    ax.set_title(title, loc="left", fontsize=11)
    return pts
