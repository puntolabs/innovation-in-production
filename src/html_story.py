"""Build the story version of the app: app/story.html (scrolling story first, then the full dashboard).

    python3 -m src.html_story

app/index.html is not touched. This module reads app/template.html (read only) and inserts, before the dashboard's
tab bar, the story markup, CSS and JS from app/story/ (story.html, story.css, story.js). It embeds two data blocks:
  story-b64   small: just what the story's charts need (unpacked first, so the story shows within 1-2 s)
  data-b64    the dashboard data, built with the same functions as src/html_app.py (unpacked after the story is on
              screen: the dashboard's start-up call waits for window.STORY_READY)
Other differences from index.html: the Findings tab is dropped (the story replaces it), and the dashboard state is
kept in the page address (story.js), e.g. story.html#tab=gain&tech=3.1&techlevel=subcategory&level=cbsa.

Story data (data/app/): concentration.parquet, change_cbsa.parquet (cells in config.STORY_GAIN_CELLS),
colocation_cbsa.parquet + colocation_summary.parquet (batteries), investment.parquet (src/investment.py),
ai_patents.parquet (metrics.build_ai_series). Every number in the story text is computed in story.js from this block.
"""
import base64
import datetime
import gzip
import hashlib

import polars as pl

from src import config
from src.geography import COUNTY_GEOJSON, county_geojson, load_cbsa_points
from src.html_app import (STATE_NAMES, CELL_STRIDE, SKIP_CELLS, LEVELS, METRICS, TEMPLATE, _pack, _level_data,
                          _concentration_data, _colocation_data, glossary_values)

APP_DIR = config.ROOT / "app" / "_archive_v1"   # old app archived (v1); the new app is src/html_prodtech.py
STORY_DIR = APP_DIR / "story"
OUT = APP_DIR / "story.html"
NAV_MARK = '<nav id="nav">'
FINDINGS_BUTTON = '<button data-tab="find">Findings</button>'
BRAND, BRAND_STORY = '<div class="brand">PUNTO LABS · Innovation agenda</div>', '<div class="brand">PUNTO LABS</div>'
START_CALL = 'main().catch(err =>'
START_CALL_STORY = ('(window.STORY_READY || Promise.resolve()).then(main)'
                    '.then(() => window.STORY_DASH && window.STORY_DASH()).catch(err =>')


def _dashboard_data():
    """Same dict as html_app.build() (built with its functions)."""
    state = pl.read_parquet(METRICS / "metrics_state.parquet")
    years = sorted(state["year"].unique().to_list())
    order = pl.col("tech_code").str.split(".").list.eval(pl.element().cast(pl.Int32, strict=False))
    techs = {}
    for tl in ["category", "subcategory", "cet"]:
        t = state.filter(pl.col("tech_level") == tl).select("tech_code", "tech_name").unique()
        t = t.sort(order) if tl != "cet" else t.sort("tech_name")
        techs[tl] = [[c, n or c] for c, n in t.iter_rows()]
    return {
        "meta": {"years": years, "basis": state["year_basis"][0], "incomplete_from": config.INCOMPLETE_FROM,
                 "has_mfg": bool((state["mfg_yes"] > 0).any()), "stride": CELL_STRIDE, "skip_cells": SKIP_CELLS,
                 "change_windows": {k: "{}–{}".format(*v) for k, v in config.CHANGE_WINDOWS.items()},
                 "min_patents_change": config.MIN_PATENTS_CHANGE,
                 "assignee_years": "{}–{}".format(*config.TOP_ASSIGNEE_YEARS),
                 "built": datetime.date.today().isoformat(), "glossary": glossary_values()},
        "concentration": _concentration_data(),
        "colocation": _colocation_data(),
        "techs": techs,
        "levels": {lv: _level_data(lv, years, techs) for lv in LEVELS},
    }


def _investment():
    inv = pl.read_parquet(METRICS / "investment.parquet")
    cap = inv.filter(pl.col("series") == "capex_big_tech")
    act = cap.filter(pl.col("kind") == "actual")
    years = sorted(act["year"].unique().to_list())
    companies = sorted(act["entity"].unique().to_list())
    by = {c: {r["year"]: round(r["value_usd_bn"], 3) for r in act.filter(pl.col("entity") == c).iter_rows(named=True)}
          for c in companies}
    guid = cap.filter(pl.col("kind") == "guidance")
    g_years = sorted(guid["year"].unique().to_list())
    con = inv.filter(pl.col("series") != "capex_big_tech").sort("date")
    dc, ch = (con.filter(pl.col("series") == s) for s in ["construction_data_center", "construction_chips_electronics"])
    return {
        "capex": {"years": years, "companies": companies,
                  "values": {c: [by[c].get(y) for y in years] for c in companies},
                  "n_companies": [sum(1 for c in companies if by[c].get(y) is not None) for y in years],
                  "guidance": [{"year": y, "total": round(guid.filter(pl.col("year") == y)["value_usd_bn"].sum(), 3),
                                "n": guid.filter(pl.col("year") == y).height} for y in g_years],
                  "sources": sorted(cap["source"].unique().to_list())},
        "construction": {"dates": [d.isoformat()[:7] for d in dc["date"]],
                         "data_center": [round(v, 3) for v in dc["value_usd_bn"]],
                         "chips": [round(v, 3) for v in ch["value_usd_bn"]],
                         "flags": [f or "" for f in dc["flag"]],
                         "source": dc["source"][0]},
    }


def _ai():
    a = pl.read_parquet(METRICS / "ai_patents.parquet").sort("filing_year")
    return {"years": a["filing_year"].to_list(), "hardware": [round(x, 2) for x in a["ai_hardware"]],
            "software": [round(x, 2) for x in a["ai_software"]], "adv": [round(x, 2) for x in a["advanced_computing"]],
            "incomplete_from": config.INCOMPLETE_FROM,
            "windows": {k: list(v) for k, v in config.CHANGE_WINDOWS.items()}}


def _buildout():
    """Hook 3: US-inventor patents (fractional), pooled windows, for config.STORY_BUILDOUT (main code; CET: any code)."""
    m = pl.read_parquet(METRICS / "metrics_state.parquet")
    (b0, b1), (a0, a1) = config.CHANGE_WINDOWS["before"], config.CHANGE_WINDOWS["after"]
    rows = []
    for tl, code, label in config.STORY_BUILDOUT:
        d = m.filter(pl.col("tech_level") == tl, pl.col("tech_code") == code,
                     pl.col("counting") == ("any" if tl == "cet" else "main"))
        rows.append({"code": code, "label": label, "before": round(d.filter(pl.col("year").is_between(b0, b1))["patents"].sum(), 1),
                     "after": round(d.filter(pl.col("year").is_between(a0, a1))["patents"].sum(), 1)})
    return rows


def _semis_check():
    """Did the top chip patenters move their inventors abroad? Subcategory 1.1, main code, windows as in Gaining ground.
    For the config.SEMIS_CHECK_TOP largest US-inventor patenters (before window): all their 1.1 patents (any inventor
    country) and the US-inventor part, per window. Relocation is measured with fixed firm weights: each firm's
    US-inventor share after, weighted by its size before, vs. the share before (the pooled share would also move when
    the mix of firms changes, e.g. GlobalFoundries shrinking). 'clear' = that share moved less than
    SEMIS_CHECK_MAX_SHIFT and the firms explain at least SEMIS_CHECK_MIN_EXPLAINED of the US decline: then the decline
    is firms patenting less, not relocation, and the story says so; otherwise the bar shows without a sentence."""
    from src import warehouse
    (b0, b1), (a0, a1) = config.CHANGE_WINDOWS["before"], config.CHANGE_WINDOWS["after"]
    win = (pl.when(pl.col("filing_year").is_between(b0, b1)).then(pl.lit("before"))
           .when(pl.col("filing_year").is_between(a0, a1)).then(pl.lit("after")))
    p = (warehouse.read("patents").filter(pl.col("subcategory_code") == "1.1").with_columns(w=win)
         .filter(pl.col("w").is_not_null()).select("patent_id", "w", "us_share").collect(engine="streaming"))
    a = warehouse.read("assignees").select("patent_id", "assignee_name", "weight").collect(engine="streaming")
    d = p.join(a, on="patent_id", how="left").with_columns(pl.col("weight").fill_null(1.0))
    g = (d.group_by("assignee_name", "w").agg(total=pl.col("weight").sum(), us=(pl.col("weight") * pl.col("us_share")).sum())
         .pivot(on="w", index="assignee_name", values=["total", "us"]).fill_null(0.0))
    top = g.filter(pl.col("assignee_name").is_not_null()).sort("us_before", descending=True).head(config.SEMIS_CHECK_TOP)
    us = {w: float(p.filter(pl.col("w") == w)["us_share"].sum()) for w in ["before", "after"]}
    world = {w: int(p.filter(pl.col("w") == w).height) for w in ["before", "after"]}
    sh_b = top["us_before"].sum() / top["total_before"].sum()
    sh_a = top["us_after"].sum() / top["total_after"].sum()          # pooled (moves with the firm mix too)
    fixed = (top.filter(pl.col("total_after") > 0)
             .select(((pl.col("us_after") / pl.col("total_after")) * pl.col("total_before")).sum() / pl.col("total_before").sum()).item())
    explained = (top["us_before"].sum() - top["us_after"].sum()) / (us["before"] - us["after"]) if us["before"] > us["after"] else None
    clear = explained is not None and abs(fixed - sh_b) < config.SEMIS_CHECK_MAX_SHIFT and explained >= config.SEMIS_CHECK_MIN_EXPLAINED
    firms = [[r["assignee_name"], round(r["total_before"], 1), round(r["total_after"], 1), round(r["us_before"], 1), round(r["us_after"], 1)]
             for r in top.iter_rows(named=True)]
    # exceptions: firms whose own US-inventor share fell by more than SEMIS_EXCEPTION_DROP (largest fall first)
    drops = [(f[0], f[3] / f[1] - f[4] / f[2]) for f in firms if f[1] > 0 and f[2] > 0]
    exceptions = [n for n, d in sorted(drops, key=lambda x: -x[1]) if d > config.SEMIS_EXCEPTION_DROP]
    # US patents overall (every patent once, main code), same windows
    m = pl.read_parquet(METRICS / "metrics_state.parquet").filter(pl.col("tech_level") == "category", pl.col("counting") == "main")
    us_all = {"before": float(m.filter(pl.col("year").is_between(b0, b1))["patents"].sum()),
              "after": float(m.filter(pl.col("year").is_between(a0, a1))["patents"].sum())}
    return {"us": us, "world": world, "top_us_share": [round(sh_b, 4), round(sh_a, 4)], "fixed_weight_share": [round(sh_b, 4), round(fixed, 4)],
            "exceptions": exceptions, "us_all": us_all, "steady_band": config.STORY_STEADY_BAND,
            "explained": round(explained, 4) if explained is not None else None, "clear": bool(clear), "firms": firms}


def _change():
    ch = pl.read_parquet(METRICS / "change_cbsa.parquet").filter(
        pl.col("tech_level") == "subcategory", pl.col("counting") == "main")
    pts = load_cbsa_points().select(region_id="cbsa_code", lat="lat", lon="lon")
    ch = ch.join(pts, on="region_id", how="left")
    cells, maps = [], {}
    for rid, code, label in config.STORY_GAIN_CELLS:
        r = ch.filter(pl.col("region_id") == rid, pl.col("tech_code") == code).row(0, named=True)
        cells.append({"region_id": rid, "name": r["region_name"], "code": code, "tech": r["tech_name"], "label": label,
                      "before": round(r["patents_before"], 1), "after": round(r["patents_after"], 1),
                      "pts": round(r["share_change_pts"], 3), "small": r["small"],
                      "lat": r["lat"], "lon": r["lon"]})
        if code not in maps:
            m = ch.filter(pl.col("tech_code") == code, ~pl.col("small"), pl.col("lat").is_not_null())
            maps[code] = {"names": m["region_name"].to_list(), "lat": [round(x, 3) for x in m["lat"]],
                          "lon": [round(x, 3) for x in m["lon"]], "after": [round(x, 1) for x in m["patents_after"]],
                          "pts": [round(x, 3) for x in m["share_change_pts"]]}
    return {"windows": {k: "{}–{}".format(*v) for k, v in config.CHANGE_WINDOWS.items()},
            "min_patents": config.MIN_PATENTS_CHANGE, "cells": cells, "maps": maps}


def _colocation():
    sub = config.STORY_COLOCATION_SUB
    c = pl.read_parquet(METRICS / "colocation_cbsa.parquet").filter(pl.col("subcategory_code") == sub)
    s = pl.read_parquet(METRICS / "colocation_summary.parquet").filter(
        pl.col("level") == "cbsa", pl.col("subcategory_code") == sub)
    typ = ["integrated", "invents more than it makes", "makes more than it invents", "neither"]
    rows = [[r["region_name"] or "", round(r["share_patents"], 6), round(r["share_production"], 6),
             typ.index(r["typology"]), int(r["small"]), round(r["patents"], 1), int(r["establishments"]),
             round(r["lq_patents"], 4), round(r["lq_production"], 4)]
            for r in c.iter_rows(named=True)]
    return {"code": sub, "overlap": round(s["overlap_index"].item(), 4), "rows": rows,
            "patent_years": "{}–{}".format(*config.COLOCATION_PATENT_YEARS),
            "production_years": "{}–{}".format(*config.PRODUCTION_POOL)}


def _regions():
    st = pl.read_parquet(METRICS / "metrics_state.parquet").select("region_name").unique()
    cb = pl.read_parquet(METRICS / "metrics_cbsa.parquet").select("region_name").unique()
    return {"state": sorted(STATE_NAMES.get(a, a) for a in st["region_name"]),
            "cbsa": sorted(cb["region_name"].drop_nulls().to_list())}


def story_data():
    conc = _concentration_data()
    keep = lambda r: r["kind"] in ("comparison", "cet") or (r["kind"] == "subcategory" and r["code"] == "1.1")
    conc["rows"] = [r for r in conc["rows"] if keep(r)]
    return {"built": datetime.date.today().isoformat(), "glossary": glossary_values(), "concentration": conc, "investment": _investment(),
            "ai": _ai(), "buildout": _buildout(), "semis_check": _semis_check(),
            "change": _change(), "colocation": _colocation(), "regions": _regions()}


def story_numbers(sd):
    """Table of the story's key numbers vs. the expected values in the instructions (printed by build())."""
    cap = sd["investment"]["capex"]
    tot = {y: sum(v[i] or 0 for v in cap["values"].values()) for i, y in enumerate(cap["years"])}
    con = sd["investment"]["construction"]
    dc_max = max(range(len(con["dates"])), key=lambda i: con["data_center"][i])
    ch_max = max(range(len(con["dates"])), key=lambda i: con["chips"][i])
    ai = sd["ai"]
    win = lambda key, lo, hi: sum(v for y, v in zip(ai["years"], key) if lo <= y <= hi)
    tot_ai = [h + s for h, s in zip(ai["hardware"], ai["software"])]
    (b0, b1), (a0, a1) = ai["windows"]["before"], ai["windows"]["after"]
    hw = lambda y: ai["hardware"][ai["years"].index(y)] / tot_ai[ai["years"].index(y)]
    rows_c = {(r["kind"], r["code"]): r for r in sd["concentration"]["rows"]}
    mf, sw = rows_c[("comparison", "manufacturing_yes")], rows_c[("comparison", "software_it")]
    out = [
        ("Big tech capex 2025 ($bn, fiscal years)", round(tot[2025], 1), "> 400 (press, calendar 2025)"),
        ("Capex 2025 / 2019", round(tot[2025] / tot[2019], 2), "-"),
        (f"Data center construction, max ({con['dates'][dc_max]}, $bn SAAR)", con["data_center"][dc_max], "~85 record in Aug 2026"),
        ("Data center construction, Aug 2026", con["data_center"][con["dates"].index("2026-08")] if "2026-08" in con["dates"] else None, "~85"),
        (f"Chip/electronics plant construction, peak ({con['dates'][ch_max]})", con["chips"][ch_max], "~126, mid-2024"),
        ("  ... latest vs. peak (%)", round(100 * (con["chips"][-1] / con["chips"][ch_max] - 1), 1), "< -50"),
        (f"AI patents {b0}-{b1}", round(win(tot_ai, b0, b1)), "8,516"),
        (f"AI patents {a0}-{a1}", round(win(tot_ai, a0, a1)), "26,509"),
        ("  growth (%)", round(100 * (win(tot_ai, a0, a1) / win(tot_ai, b0, b1) - 1)), "+211"),
    ] + [(f"Hook 3 bar: {r['label']} ({r['code']})", f"{r['before']:,.0f} -> {r['after']:,.0f} ({100 * (r['after'] / r['before'] - 1):+.0f}%)",
          {"advanced_computing": "1,067 -> 2,206 (+107%)", "1.1": "-21% (shown after the check)"}.get(r["code"], "not in the pasted summary"))
         for r in sd["buildout"]] + [
        ("Semis check: top-10 US-inventor share, pooled",
         f"{100 * sd['semis_check']['top_us_share'][0]:.1f}% -> {100 * sd['semis_check']['top_us_share'][1]:.1f}%", "moves with firm mix"),
        ("Semis check: top-10 US-inventor share, fixed firm weights",
         f"{100 * sd['semis_check']['fixed_weight_share'][0]:.1f}% -> {100 * sd['semis_check']['fixed_weight_share'][1]:.1f}%", "< 3 pts = not relocation"),
        ("Semis check: share of US decline explained by top 10", f"{100 * (sd['semis_check']['explained'] or 0):.0f}%", ">= 50%"),
        ("Semis check: clear (sentence shown)", str(sd["semis_check"]["clear"]), "-"),
        ("Semis check: firms whose US share fell > 5 pts", ", ".join(sd["semis_check"]["exceptions"]), "onsemi, Texas Instruments"),
        ("US patents overall, change (%)", round(100 * (sd["semis_check"]["us_all"]["after"] / sd["semis_check"]["us_all"]["before"] - 1), 1), "held steady"),
        ("Manufacturing: metros for half", mf["m50"], "17"),
        ("Software: metros for half", sw["m50"], "6"),
        ("Manufacturing outside top 20 (%)", round(100 * mf["tiers"][2], 1), "45 (A1: 44.9)"),
        ("Software outside top 20 (%)", round(100 * sw["tiers"][2], 1), "22 (A1: 21.5)"),
        ("Manufacturing top-5 share (%)", round(100 * mf["top5"], 1), "24"),
    ]
    for c in sd["change"]["cells"]:
        out.append((f"{c['name']} {c['code']}: share change (pts), patents", f"{c['pts']:+.2f}, {c['before']:.0f} -> {c['after']:.0f}",
                    {"31080": "+4.2, 106 -> 236", "14260": "+3.8, 753 -> 1,123", "33340": "~+1.0", "38300": "~+0.6"}.get(c["region_id"], "")))
    out.append(("Batteries overlap index (metros)", sd["colocation"]["overlap"], "0.51"))
    return pl.DataFrame(out, schema=["story number", "data", "expected"], orient="row")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def build(out=OUT):
    index = APP_DIR / "index.html"
    before = _sha(index)
    sd = story_data()
    tpl = TEMPLATE.read_text()
    for mark in (NAV_MARK, FINDINGS_BUTTON, START_CALL, BRAND, "</head>"):
        if tpl.count(mark) != 1:
            raise RuntimeError(f"app/template.html changed: expected exactly one '{mark}'")
    css = (STORY_DIR / "story.css").read_text()
    markup = (STORY_DIR / "story.html").read_text()
    js = (STORY_DIR / "story.js").read_text()
    story_block = (f'<script id="story-b64" type="application/octet-stream">{_pack(sd)}</script>\n'
                   f'{markup}\n<script>\n{js}\n</script>\n')
    county_geojson()
    html = (tpl.replace("<title>US Manufacturing Innovation Map</title>", "<title>Where US manufacturing innovation happens</title>")
               .replace(BRAND, BRAND_STORY)
               .replace("</head>", f"<style>\n{css}\n</style>\n</head>")
               .replace(NAV_MARK, story_block + NAV_MARK)
               .replace(FINDINGS_BUTTON, "")
               .replace(START_CALL, START_CALL_STORY)
               .replace("__DATA_B64__", _pack(_dashboard_data()))
               .replace("__COUNTIES_B64__", base64.b64encode(gzip.compress(COUNTY_GEOJSON.read_bytes(), 9)).decode()))
    out.write_text(html)
    if _sha(index) != before:
        raise RuntimeError("app/index.html changed while building the story version")
    print(f"wrote {out.relative_to(config.ROOT)} ({out.stat().st_size / 1e6:.1f} MB; story block "
          f"{len(_pack(sd)) / 1e3:.0f} kB); app/index.html unchanged (sha256 {before[:12]})")
    with pl.Config(tbl_rows=40, fmt_str_lengths=70, tbl_width_chars=160):
        print(story_numbers(sd))
    return out


if __name__ == "__main__":
    build()
