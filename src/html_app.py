"""Build the app as one self-contained HTML file: app/index.html.

    python3 -m src.html_app

Reads only data/app/metrics_<level>.parquet (built by build.py) and the two map files in data/reference/
(county GeoJSON, CBSA Gazetteer). The data is embedded gzip-compressed + base64 and unpacked in the browser,
so the page works from a local file with no server. Charts: plotly.js from a CDN (needs internet).
The page layout and logic live in app/template.html; this module only fills in the data.

Per level the browser gets:
  regions  ids, names (and lat/lon for metros)
  totals   region x year matrix of region_total (all-tech patents, for shares and LQ)
  cells    per "<tech_level>|<counting>": flat [region_idx, tech_idx, year_idx, patents, mfg_yes, mfg_partial,
           mfg_weighted, ...] (CELL_STRIDE numbers per cell)
  change   per "<tech_level>|<counting>": flat [region_idx, tech_idx, patents_before, patents_after, share_us_before,
           share_us_after, lq_before, lq_after, share_change_pts, share_change_pts_mfg, ...] (non-small rows only;
           small cells are never shown) from data/app/change_<level>.parquet
  assignees  (state and metro only, to keep the file small) per tech_level: top rows flat [region_idx, tech_idx, rank,
           name_idx, kind_idx, patents, share_of_cell, ...] and cell summary flat [region_idx, tech_idx, cell_patents,
           share_company, share_university, share_government, share_individual, top1_share, top3_share, ...]
plus the concentration table (metros) from data/app/concentration.parquet.
Shares and LQ are computed in the browser after pooling the selected years (never averaged).
"""
import base64
import datetime
import gzip
import json

import polars as pl

from src import config
from src.geography import COUNTY_GEOJSON, county_geojson, load_cbsa_points

APP_DIR = config.ROOT / "app" / "_archive_v1"   # old app archived (v1); the new app is src/html_prodtech.py
TEMPLATE = APP_DIR / "template.html"
OUT = APP_DIR / "index.html"
METRICS = config.ROOT / "data" / "app"
LEVELS = ["state", "cbsa", "county"]
ASSIGNEE_LEVELS = ["state", "cbsa"]           # counties left out of the assignee detail (file size)
SKIP_CELLS = {"county": ["fractional"]}       # counting rules left out per level (keeps app/index.html under ~15 MB)
CELL_STRIDE = 7
KINDS = ["company", "university", "government", "individual"]

STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico", "GU": "Guam", "VI": "U.S. Virgin Islands", "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}


def _pack(obj):
    """JSON -> gzip -> base64 string."""
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.b64encode(gzip.compress(raw, 9)).decode()


def _level_data(level, years, techs):
    m = pl.read_parquet(METRICS / f"metrics_{level}.parquet")
    # one row per region id (county names come in two spellings in the metrics, so names are fixed below)
    regions = m.group_by("region_id").agg(pl.col("region_name").first()).sort("region_id")
    if level == "county":
        gj = json.loads(county_geojson().read_text())
        names = {f["id"]: f"{f['properties']['name']}, {f['properties']['state']}" for f in gj["features"]}
        regions = regions.with_columns(pl.col("region_id").replace_strict(names, default=pl.col("region_name"))
                                       .alias("region_name"))
    out = {"ids": regions["region_id"].to_list()}
    if level == "state":
        out["names"] = [STATE_NAMES.get(a, a) for a in regions["region_name"]]
        out["abbr"] = regions["region_name"].to_list()
    else:
        out["names"] = regions["region_name"].to_list()
    if level == "cbsa":
        pts = regions.join(load_cbsa_points(), left_on="region_id", right_on="cbsa_code", how="left")
        out["lat"] = [round(x, 4) if x is not None else None for x in pts["lat"]]
        out["lon"] = [round(x, 4) if x is not None else None for x in pts["lon"]]

    r_idx = {r: i for i, r in enumerate(out["ids"])}
    y_idx = {y: i for i, y in enumerate(years)}
    tot = m.select("region_id", "year", "region_total").unique(["region_id", "year"])
    totals = [0.0] * (len(out["ids"]) * len(years))
    for rid, y, t in tot.iter_rows():
        totals[r_idx[rid] * len(years) + y_idx[y]] = round(t, 3)
    out["totals"] = totals

    cells = {}
    for (tl, counting), g in m.group_by(["tech_level", "counting"]):
        if counting in SKIP_CELLS.get(level, []):
            continue
        t_idx = {code: i for i, (code, _) in enumerate(techs[tl])}
        flat = []
        for rid, code, y, p, myes, mpart, mw in g.select("region_id", "tech_code", "year", "patents", "mfg_yes",
                                                         "mfg_partial", "mfg_weighted").iter_rows():
            if code not in t_idx:
                continue
            flat.extend([r_idx[rid], t_idx[code], y_idx[y], round(p, 2), round(myes or 0.0, 2),
                         round(mpart or 0.0, 2), round(mw or 0.0, 2)])
        cells[f"{tl}|{counting}"] = flat
    out["cells"] = cells
    out["change"] = _change_data(level, r_idx, techs)
    if level in ASSIGNEE_LEVELS:
        out["assignees"] = _assignee_data(level, r_idx, techs)
    return out


def _change_data(level, r_idx, techs):
    path = METRICS / f"change_{level}.parquet"
    if not path.exists():
        return {}
    c = pl.read_parquet(path).filter(~pl.col("small"))
    out = {}
    for (tl, counting), g in c.group_by(["tech_level", "counting"]):
        t_idx = {code: i for i, (code, _) in enumerate(techs[tl])}
        flat = []
        for row in g.select("region_id", "tech_code", "patents_before", "patents_after", "share_us_before",
                            "share_us_after", "lq_before", "lq_after", "share_change_pts",
                            "share_change_pts_mfg").iter_rows():
            if row[0] not in r_idx or row[1] not in t_idx:
                continue
            flat.extend([r_idx[row[0]], t_idx[row[1]], round(row[2], 1), round(row[3], 1), round(row[4], 5),
                         round(row[5], 5), round(row[6] or 0, 3), round(row[7] or 0, 3), round(row[8], 3),
                         round(row[9] or 0, 3)])
        out[f"{tl}|{counting}"] = flat
    return out


def _assignee_data(level, r_idx, techs):
    path = METRICS / f"top_assignees_{level}.parquet"
    if not path.exists():
        return None
    a = pl.read_parquet(path)
    names = sorted(a["assignee_name"].unique().to_list())
    n_idx = {n: i for i, n in enumerate(names)}
    k_idx = {k: i for i, k in enumerate(KINDS)}
    rows, cells = {}, {}
    for (tl,), g in a.group_by(["tech_level"]):
        t_idx = {code: i for i, (code, _) in enumerate(techs[tl])}
        flat, summ = [], []
        for rid, code, rank, name, kind, p, sh in g.select("region_id", "tech_code", "rank", "assignee_name",
                                                            "assignee_kind", "patents", "share_of_cell").iter_rows():
            if rid in r_idx and code in t_idx:
                flat.extend([r_idx[rid], t_idx[code], rank, n_idx[name], k_idx[kind], round(p, 1), round(sh, 4)])
        cs = g.unique(["region_id", "tech_code"]).select(
            "region_id", "tech_code", "cell_patents", "share_company", "share_university", "share_government",
            "share_individual", "top1_share", "top3_share")
        for row in cs.iter_rows():
            if row[0] in r_idx and row[1] in t_idx:
                summ.extend([r_idx[row[0]], t_idx[row[1]], round(row[2], 1)] + [round(x or 0, 4) for x in row[3:]])
        rows[tl], cells[tl] = flat, summ
    return {"names": names, "kinds": KINDS, "rows": rows, "cells": cells}


TYPOLOGY = ["integrated", "invents more than it makes", "makes more than it invents", "neither"]


def _colocation_data():
    """Co-location (patents vs. production) for the 'Invented vs. made' tab: state and metro level, every subcategory in the crosswalk.
    Per level: names (own list: some production-only regions have no patents) and per subcategory flat rows
    [name_idx, share_patents, share_production, lq_patents, lq_production, typology_idx, patents, establishments, small]."""
    summ_path = METRICS / "colocation_summary.parquet"
    if not summ_path.exists():
        return None
    from src import config as cfg
    out = {"typology": TYPOLOGY, "patent_years": "{}–{}".format(*cfg.COLOCATION_PATENT_YEARS),
           "production_years": "{}–{}".format(*cfg.PRODUCTION_POOL), "levels": {}}
    summ = pl.read_parquet(summ_path)
    out["summary"] = [{"level": r["level"], "code": r["subcategory_code"], "overlap": round(r["overlap_index"], 4),
                       "spearman": round(r["spearman"], 3) if r["spearman"] is not None else None}
                      for r in summ.iter_rows(named=True)]
    for level in ["state", "cbsa"]:
        c = pl.read_parquet(METRICS / f"colocation_{level}.parquet")
        names = sorted(c["region_name"].fill_null("").unique().to_list())
        n_idx = {n: i for i, n in enumerate(names)}
        rows = {}
        for (sub,), g in c.group_by(["subcategory_code"]):
            flat = []
            for r in g.iter_rows(named=True):
                flat.extend([n_idx[r["region_name"] or ""], round(r["share_patents"], 6), round(r["share_production"], 6),
                             round(r["lq_patents"], 3), round(r["lq_production"], 3), TYPOLOGY.index(r["typology"]),
                             round(r["patents"], 1), int(r["establishments"]), int(r["small"])])
            rows[sub] = flat
        out["levels"][level] = {"names": names, "rows": rows}
    out["crosswalk"] = _crosswalk_meta()
    return out


def _crosswalk_meta():
    """Per subcategory: its industries [naics, confidence, short name], the lowest confidence, and the industries it
    shares with other subcategories [naics, other subcategory, other naics, same|nested] (shown as caveats)."""
    from src.production import crosswalk, shared_industries
    cw = crosswalk()
    short = lambda n: (n or "").split(";")[0].split(" - ")[0].split(" (")[0].strip()
    rank = {"low": 0, "medium": 1, "high": 2}
    sh = shared_industries(cw)
    meta = {}
    for (sub,), g in cw.group_by(["subcategory_code"]):
        conf = [c for c in g["confidence"].to_list() if c]
        meta[sub] = {"codes": [[n, c, short(t)] for n, c, t in g.select("naics", "confidence", "note").rows()],
                     "confidence": min(conf, key=lambda c: rank.get(c, 0)) if conf else None,
                     "shared": [list(r) for r in sh.filter(pl.col("subcategory_code") == sub)
                                .select("naics", "other_subcategory", "other_naics", "kind").rows()]}
    return {"version": config.CROSSWALK_VERSION, "subs": meta}


def _concentration_data():
    path = METRICS / "concentration.parquet"
    if not path.exists():
        return None
    c = pl.read_parquet(path)
    # share of US patents (inventor-weighted, main code) that fall in a metro or micro area, same years
    y0, y1 = (int(y) for y in c["years"][0].split("-"))
    tot = {lv: pl.read_parquet(METRICS / f"metrics_{lv}.parquet").filter(
        pl.col("year").is_between(y0, y1), pl.col("tech_level") == "category", pl.col("counting") == "main")["patents"].sum()
        for lv in ["state", "cbsa"]}
    return {"years": c["years"][0], "metro_share": round(tot["cbsa"] / tot["state"], 4), "rows": [
        {"kind": r["group_kind"], "code": r["group_code"], "name": r["group_name"], "patents": round(r["patents"], 1),
         "n_metros": r["n_metros"], "top5": round(r["top5_share"], 4), "top10": round(r["top10_share"], 4),
         "m50": r["metros_for_50pct"], "hhi": round(r["hhi"], 1), "top5_names": r["top5_names"],
         "tiers": [round(r["tier_top5"], 5), round(r["tier_next15"], 5), round(r["tier_rest"], 5)],
         "next15_names": r["tier_next15_names"],
         "small": r["n_flag"]} for r in c.iter_rows(named=True)]}


def glossary_values(concentration=None, colocation=None):
    """Numbers used inside the glossary texts (app/template.html, puntoGlossary), from src/config.py and the data,
    so the explanations stay right if settings change. Shared by app/index.html and app/story.html."""
    conc = concentration if concentration is not None else _concentration_data()
    co = colocation if colocation is not None else _colocation_data()
    fmt = lambda w: "{}–{}".format(*w)
    return {"min_patents": config.MIN_PATENTS, "min_patents_change": config.MIN_PATENTS_CHANGE,
            "incomplete_from": config.INCOMPLETE_FROM,
            "concentration_years": fmt(config.CONCENTRATION_YEARS), "assignee_years": fmt(config.TOP_ASSIGNEE_YEARS),
            "window_before": fmt(config.CHANGE_WINDOWS["before"]), "window_after": fmt(config.CHANGE_WINDOWS["after"]),
            "last_after_year": config.CHANGE_WINDOWS["after"][1],
            "production_years": co["production_years"] if co else fmt(config.PRODUCTION_POOL),
            "rural_share": "{:.1f}%".format(100 * (1 - conc["metro_share"])) if conc else None}


def build(out=OUT):
    state = pl.read_parquet(METRICS / "metrics_state.parquet")
    conc, coloc = _concentration_data(), _colocation_data()
    years = sorted(state["year"].unique().to_list())
    order = pl.col("tech_code").str.split(".").list.eval(pl.element().cast(pl.Int32, strict=False))
    techs = {}
    for tl in ["category", "subcategory", "cet"]:
        t = state.filter(pl.col("tech_level") == tl).select("tech_code", "tech_name").unique()
        t = t.sort(order) if tl != "cet" else t.sort("tech_name")
        techs[tl] = [[c, n or c] for c, n in t.iter_rows()]
    data = {
        "meta": {"years": years, "basis": state["year_basis"][0], "incomplete_from": config.INCOMPLETE_FROM,
                 "has_mfg": bool((state["mfg_yes"] > 0).any()), "stride": CELL_STRIDE, "skip_cells": SKIP_CELLS,
                 "change_windows": {k: "{}–{}".format(*v) for k, v in config.CHANGE_WINDOWS.items()},
                 "min_patents_change": config.MIN_PATENTS_CHANGE,
                 "assignee_years": "{}–{}".format(*config.TOP_ASSIGNEE_YEARS),
                 "built": datetime.date.today().isoformat(),
                 "glossary": glossary_values(conc, coloc)},
        "concentration": conc,
        "colocation": coloc,
        "techs": techs,
        "levels": {lv: _level_data(lv, years, techs) for lv in LEVELS},
    }
    county_geojson()
    html = (TEMPLATE.read_text()
            .replace("__DATA_B64__", _pack(data))
            .replace("__COUNTIES_B64__", base64.b64encode(gzip.compress(COUNTY_GEOJSON.read_bytes(), 9)).decode()))
    out.write_text(html)
    print(f"wrote {out.relative_to(config.ROOT)} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


if __name__ == "__main__":
    build()
