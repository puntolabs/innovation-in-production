"""Build the production technology app as one self-contained HTML file: app/index.html.

    python3 -m src.html_prodtech

Reads data/app/prodtech_metrics.parquet and prodtech_orgs.parquet (src/prodtech.py) and the two hand-edited CSVs
prodtech_areas.csv / prodtech_subcategories.csv. Layout and logic live in app/template.html; this module only fills
in the data, embedded gzip-compressed + base64 (unpacked in the browser, so the page works from a local file).
Charts: plotly.js from a CDN (needs internet). Every number shown in the page comes from these tables as is
(no recomputation in the browser except sums and sorting). gzip mtime is fixed, so rebuilding gives the same file.

Embedded data (D):
  meta     window label, thresholds from src/config.py, last publication date, expected visible share of the first
           and last priority month (outputs/publication_lag_curve.csv)
  areas    [code, name, display code, description, [subcategory codes]], in display order (1 = most US-inventor
           applications); cet_areas and spotlight_subcategory stay in prodtech_areas.csv but are not embedded
  techs    [code, name, level, area_code, in_scope, description, display code]: the 7 invention areas, the 31
           subcategories inside them (2.x and 8.x are not embedded: they only count in the totals), the robotics types.
           Codes are Marti's taxonomy codes (used for joins); the page shows display codes (numbered by invention area)
  metros   ids, names, lat, lon, metro_total (Metropolitan Statistical Areas with >= 1 application)
  cells    per tech index: flat [apps, share_us, lq, small] per metro (metro order)
  us       per tech index: [apps, share of all US applications]
  orgs     names; per invention area code: per metro index -> [cell_apps, share_no_org, top1, second, top2,
           who drives it (1 = one big player, 2 = two, 0 = many, -1 = under the minimum),
           [[name_idx, org_apps, org_share], ...]]
"""
import base64
import gzip
import json
import math

import polars as pl

from src import config
from src import prodtech as pt

APP_DIR = config.ROOT / "app"
TEMPLATE = APP_DIR / "template.html"
OUT = APP_DIR / "index.html"


def _pack(obj):
    """JSON -> gzip (mtime 0, so the output is reproducible) -> base64 string."""
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode()


def _r(x, d):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, d)


def window_label():
    import datetime as dt
    d0, d1 = (dt.date.fromisoformat(d) for d in config.PRODTECH_WINDOW)
    return f"{d0:%B %Y} – {d1:%B %Y}"


def data():
    m = pl.read_parquet(pt.METRICS)
    o = pl.read_parquet(pt.ORGS)
    f = pt.areas()
    subs = pl.read_csv(pt.SUBS_CSV, infer_schema=False).select("subcategory_code", "display_code", "description_plain")
    techs = pt.tech_list().join(subs.rename({"subcategory_code": "tech_code"}), on="tech_code", how="left")
    techs = techs.join(f.select(tech_code="area_code", fdesc="description_plain"), on="tech_code", how="left").with_columns(
        desc=pl.coalesce("description_plain", "fdesc"))
    techs = techs.join(f.select(tech_code="area_code", adisp="display_code"), on="tech_code", how="left").with_columns(
        disp=pl.coalesce("display_code", "adisp"))
    # nothing outside the 7 invention areas is embedded (2.x / 8.x count only in the totals)
    techs = techs.filter(pl.col("in_scope"), (pl.col("tech_level") != "subcategory") | pl.col("disp").is_not_null())
    tech_rows = techs.select("tech_code", "tech_name", "tech_level", "area_code", "in_scope", "desc", "disp").rows()
    t_idx = {(lv, c): i for i, (c, _, lv, *_r_) in enumerate(tech_rows)}

    met = m.filter(pl.col("cbsa_code") != "US")
    metros = (met.select("cbsa_code", "cbsa_title", "lat", "lon", "metro_total").unique("cbsa_code")
              .sort("metro_total", "cbsa_code", descending=[True, False]))
    ids = metros["cbsa_code"].to_list()
    r_idx = {c: i for i, c in enumerate(ids)}
    cells = [[0] * (4 * len(ids)) for _ in tech_rows]
    met = met.join(techs.select(tech_level="tech_level", tech_code="tech_code"), on=["tech_level", "tech_code"], how="semi")
    for c, lv, code, a, su, lq, sm in met.select("cbsa_code", "tech_level", "tech_code", "apps", "share_us", "lq",
                                                  "small").iter_rows():
        i, r = t_idx[(lv, code)], r_idx[c]
        cells[i][4 * r:4 * r + 4] = [_r(a, 2), _r(su, 6), _r(lq, 4), int(sm)]
    us = [None] * len(tech_rows)
    for lv, code, a, sm in m.filter(pl.col("cbsa_code") == "US").join(
            techs.select("tech_level", "tech_code"), on=["tech_level", "tech_code"], how="semi").select("tech_level", "tech_code", "apps",
                                                                      "share_metro").iter_rows():
        us[t_idx[(lv, code)]] = [_r(a, 2), _r(sm, 6)]

    names = sorted(o["org"].drop_nulls().unique().to_list())
    n_idx = {n: i for i, n in enumerate(names)}
    orgs = {}
    for (fc, c), g in o.sort("rank", nulls_last=True).group_by(["area_code", "cbsa_code"], maintain_order=True):
        if c not in r_idx:
            continue
        h = g.row(0, named=True)
        top = [[n_idx[x["org"]], _r(x["org_apps"], 2), _r(x["org_share"], 4)]
               for x in g.filter(pl.col("org").is_not_null()).iter_rows(named=True)]
        drive = {None: -1, "many": 0, "one": 1, "two": 2}[h["concentration"]]
        orgs.setdefault(fc, {})[r_idx[c]] = [_r(h["cell_apps"], 2), _r(h["share_no_org"], 4), _r(h["top1_share"], 4),
                                             _r(h["second_share"], 4), _r(h["top2_share"], 4), drive, top]
    orgs = {fc: {str(k): v for k, v in sorted(d.items())} for fc, d in sorted(orgs.items())}

    apps = pl.read_parquet(pt.APPS)
    built = apps["published_date"].max()
    cov = pt.coverage_by_month(built)
    return {
        "meta": {"window": window_label(), "min_apps": config.PRODTECH_MIN_APPS,
                 "big_top1": config.PRODTECH_BIG_TOP1, "big_top2": config.PRODTECH_BIG_TOP2,
                 "top_metros": config.PRODTECH_TOP_METROS, "top_orgs": config.PRODTECH_TOP_ORGS,
                 "last_pub": f"{built.day} {built:%b %Y}", "cov_first": _r(cov["expected_visible"][0], 4),
                 "cov_last": _r(cov["expected_visible"][-1], 4), "age_first": int(cov["age"][0]),
                 "age_last": int(cov["age"][-1]),
                 "first_month": f"{cov['priority_month'][0]:%B %Y}", "last_month": f"{cov['priority_month'][-1]:%B %Y}"},
        "areas": [[r["area_code"], r["area_name"], r["display_code"], r["description_plain"],
                   [x.strip() for x in r["subcategory_codes"].split(";")]]
                  for r in f.sort(pl.col("display_code").cast(pl.Int32)).iter_rows(named=True)],
        "techs": [list(t) for t in tech_rows],
        "metros": {"ids": ids, "names": metros["cbsa_title"].to_list(),
                   "lat": [_r(x, 4) for x in metros["lat"]], "lon": [_r(x, 4) for x in metros["lon"]],
                   "total": [_r(x, 2) for x in metros["metro_total"]]},
        "cells": cells,
        "us": us,
        "orgs": {"names": names, "cells": orgs},
    }


def build(out=OUT):
    html = TEMPLATE.read_text().replace("__DATA_B64__", _pack(data()))
    out.write_text(html)
    print(f"wrote {out.relative_to(config.ROOT)} ({out.stat().st_size / 1e6:.2f} MB)")
    return out


if __name__ == "__main__":
    build()


def page_data(path=OUT):
    """Decode the data block embedded in app/index.html."""
    import re
    m = re.search(r'<script id="data-b64" type="application/octet-stream">([^<]+)</script>', path.read_text())
    return json.loads(gzip.decompress(base64.b64decode(m.group(1))))


def checks(seed=5):
    """Step 7 checks: displayed values vs parquet, totals add up, size, banned words. Prints tables."""
    import random
    import re
    D = page_data()
    m, o = pl.read_parquet(pt.METRICS), pl.read_parquet(pt.ORGS)
    t_idx = {t[0]: i for i, t in enumerate(D["techs"])}
    rnd = random.Random(seed)
    rows = []
    met = m.filter(pl.col("cbsa_code") != "US", pl.col("apps") > 0, pl.col("tech_code").is_in(list(t_idx)))
    for i in rnd.sample(range(met.height), 7):
        r = met.row(i, named=True)
        k = D["metros"]["ids"].index(r["cbsa_code"])
        a, su, lq, sm = D["cells"][t_idx[r["tech_code"]]][4 * k:4 * k + 4]
        for name, page, src, d in [("applications", a, r["apps"], 2), ("US share", su, r["share_us"], 6), ("LQ", lq, r["lq"], 4)]:
            rows.append((r["cbsa_title"], r["tech_code"], name, page, round(src, d), page == round(src, d)))
    oo = o.filter(pl.col("org").is_not_null())
    for i in rnd.sample(range(oo.height), 3):
        r = oo.row(i, named=True)
        k = str(D["metros"]["ids"].index(r["cbsa_code"]))
        c = D["orgs"]["cells"][r["area_code"]][k]
        x = c[6][r["rank"] - 1]
        rows.append((r["cbsa_title"], r["area_code"], f"org #{r['rank']} share", f"{D['orgs']['names'][x[0]]} {x[2]}",
                     f"{r['org']} {round(r['org_share'], 4)}", D["orgs"]["names"][x[0]] == r["org"] and x[2] == round(r["org_share"], 4)))
    t = pl.DataFrame(rows, schema=["metro", "tech", "value", "page", "parquet", "match"], orient="row")
    with pl.Config(tbl_rows=30, fmt_str_lengths=60, tbl_width_chars=200):
        print("(1) 10 random displayed values vs data/app/prodtech_*.parquet")
        print(t)
    ok1 = bool(t["match"].all())
    # (2) totals: A1-A7 + out of scope (2.x, 8.x) + unmapped = all US applications
    us = m.filter(pl.col("cbsa_code") == "US")
    areas = us.filter(pl.col("tech_level") == "area")["apps"].sum()
    out = us.filter(pl.col("tech_level") == "subcategory", ~pl.col("in_scope"))["apps"].sum()
    apps, geo = pl.read_parquet(pt.APPS), pl.read_parquet(pt.GEO)
    units = pt.us_units(geo)     # same counting rule as the metrics (config.PRODTECH_COUNTING)
    unm = units.join(apps.filter(pl.col("subcategory_code").is_null()), on="pgpub_id")["weight"].sum()
    total = units["weight"].sum()
    print(f"(2) A1-A7 {areas:,.2f} + out of scope {out:,.2f} + unmapped {unm:,.2f} = {areas + out + unm:,.2f}; "
          f"all US applications {total:,.2f}")
    ok2 = abs(areas + out + unm - total) < 1e-6
    # (4) visible text: template text outside <style>/<script> code + the strings in the data
    html = TEMPLATE.read_text()
    body = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    texts = " ".join(re.findall(r"[`\"]([^`\"]*)[`\"]", body)) + " " + re.sub(r"<[^>]+>", " ", body)
    data_txt = " ".join(t[1] + " " + (t[5] or "") for t in D["techs"]) + " " + " ".join(
        f[1] + " " + f[3] for f in D["areas"])
    bad = {}
    for w in ["openalex", "papers", "research paper", "state", "counties", "county", "grant year", "manufacturing flag"]:
        hits = sorted(set(re.findall(r".{0,25}" + w + r".{0,25}", (texts + " " + data_txt).lower())))
        hits = [h for h in hits if not ("united states" in h or "state_" in h or "states:" in h)]
        if hits:
            bad[w] = hits
    # round 2 (Steps 3, 7, 7c, 8): case-insensitive words, plus a few case-sensitive ones
    alltxt = texts + " " + data_txt
    for w in ["draft", "innovation agenda", r"\bfixed\b", "not a filter", "19 months", "19-month", "pub_window",
              "technology field", "innovation area", "left out", "excluded", "robustness", "cleaned but not merged",
              "link to come", "published or granted", "critical", "emerging", r"\bcet\b", "out of scope", "show all",
              "hub", "spotlight", "not reliable", "unreliable", "a reliable",
              "how to read this page", "split equally", "0.5 for each", "less than 100%", "so what: what the region",
              r"\d\.\d+ applications"]:
        hits = sorted(set(re.findall(r".{0,25}" + w + r".{0,25}", alltxt, flags=re.I)))
        if hits:
            bad[w] = hits
    for w in ["Others", "Computing, AI", r"\bfields?\b"]:
        hits = sorted(set(re.findall(r".{0,25}" + w + r".{0,25}", alltxt)))
        if hits:
            bad[w] = hits
    print(f"(4) banned words in the page text: {bad if bad else 'none'}")
    size = OUT.stat().st_size / 1e6
    print(f"    app/index.html {size:.2f} MB (must be < 3 MB)")
    return dict(values=t, ok_values=ok1, ok_totals=ok2, totals=(areas, out, unm, total), banned=bad, size_mb=size)
