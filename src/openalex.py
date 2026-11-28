"""OpenAlex feasibility test: can research papers answer "which US metros innovate in production technology?"

    python3 -m src.openalex samples      # step 1: 30-work random sample per candidate topic (for precision labels)
    python3 -m src.openalex pull         # steps 2-4: US works 2023..latest per candidate topic (cursor paging)
    python3 -m src.openalex counts       # step 2: global works by month + works with no institution, per field

API key: OPENALEX_API_KEY in env or .env (free key, $1/day). Without a key requests share a $0.10/day IP budget.
Every response is cached as JSON under data/raw/openalex/ (re-running costs nothing). Usage is logged to
data/raw/openalex/usage.jsonl (credits and USD per call, from the X-RateLimit headers).
"""
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

from src import config

RAW = config.ROOT / "data" / "raw" / "openalex"
API = "https://api.openalex.org"
START = "2023-01-01"

# Our fields -> candidate OpenAlex topics (picked from the full topic list by name, keywords and subfield).
# Patent side: CPC prefixes used for the comparison (any-CPC rule, same as src/stability.py / src/recent_window.py).
FIELDS = {
    "6.1": dict(label="Robotics, automation & control", cpc=["B25J", "G05B", "G05D", "G05F"],
                topics=["T10571", "T10653", "T13382", "T13344", "T10586", "T11741", "T10462", "T11687", "T10868"]),
    "6.2": dict(label="Additive manufacturing", cpc=["B33Y", "B22F10/", "B29C64/"],
                topics=["T10783", "T10705", "T11190"]),
    "6.3": dict(label="Machine tools, metalworking & joining", cpc=["B21", "B23", "B24", "B25B", "B25C", "B25D", "B25F",
                                                                     "B25G", "B25H", "B26", "B27", "B30"],
                topics=["T10188", "T11451", "T10834", "T10723", "T10700", "T10732", "T11301", "T12092"]),
    "6.4": dict(label="Material handling & packaging", cpc=["B65B", "B65C", "B65D", "B65G", "B65H", "B66", "B67"],
                topics=["T13341", "T11814", "T14011"]),
    "6.5": dict(label="Mechanical components, pumps & fluid power", cpc=["F04", "F15", "F16", "F17", "G05G"],
                topics=["T11062", "T11138", "T11372", "T11202", "T10220"]),
    "6.6": dict(label="Textile, paper & printing machinery", cpc=["A41H", "A43D", "A46D", "B31", "B41", "C14B", "D01",
                                                                   "D02", "D03", "D04", "D05", "D06G", "D06H", "D06J",
                                                                   "D06M", "D06P", "D06Q", "D21"],
                topics=["T11595", "T11511", "T11523", "T11208", "T10610"]),
    "chips": dict(label="Chip fabrication", cpc=["H01L21/", "H10P", "G03F", "C30B", "B81C"],
                  topics=["T11338", "T12224", "T10781", "T11527", "T10472", "T11853", "T10460"]),
    "batteries": dict(label="Batteries (incl. fuel cells)", cpc=["H01M"],
                      topics=["T10018", "T10281", "T10663", "T11690", "T10409", "T10311", "T10179"]),
    "materials": dict(label="Materials processing (metals & metallurgy, 4.1)",
                      cpc=["B22C", "B22D", "B22F", "C21", "C22"],
                      topics=["T11126", "T11837", "T12932", "T11087", "T10386", "T10670", "T10840"]),
    "biomfg": dict(label="Biomanufacturing & bioprocessing", cpc=["C12M", "C12P", "C12S"],
                   topics=["T10932", "T11124", "T11617", "T10171", "T11016"]),
    "drones": dict(label="Drones (UAVs)", cpc=["B64U"],
                   topics=["T11133", "T13257", "T10586"]),
}


# Step 1 result: topics kept per field (precision >= 0.7 on a 30-work sample, labels from title+abstract).
# 6.6 and drones have no topic >= 0.7: their best topics are kept only to report them, flagged "no clean match".
MIN_PRECISION = 0.7
NO_CLEAN_MATCH = {"6.6": ["T11511", "T11595"], "drones": ["T11133"]}


def kept_topics():
    """{field: [topics]} from data/raw/openalex/precision.parquet."""
    import polars as pl
    p = pl.read_parquet(RAW / "precision.parquet").filter(pl.col("prec") >= MIN_PRECISION)
    out = {f: p.filter(pl.col("field") == f)["topic"].to_list() for f in FIELDS}
    out.update(NO_CLEAN_MATCH)
    return out


# ---------------------------------------------------------------- API
def api_key():
    k = os.environ.get("OPENALEX_API_KEY")
    if not k and (config.ROOT / ".env").exists():
        for line in (config.ROOT / ".env").read_text().splitlines():
            if line.startswith("OPENALEX_API_KEY="):
                k = line.split("=", 1)[1].strip().strip('"')
    return k


def get(path, params, cache=True):
    """GET API/path?params; cached by URL (without the key). Returns parsed JSON."""
    q = urllib.parse.urlencode(params, safe=":|,*")
    tag = hashlib.md5(f"{path}?{q}".encode()).hexdigest()
    f = RAW / "cache" / f"{tag}.json.gz"
    if cache and f.exists():
        return json.loads(gzip.decompress(f.read_bytes()))
    key = api_key()
    url = f"{API}/{path}?{q}" + (f"&api_key={key}" if key else "")
    for attempt in range(5):
        try:
            r = urllib.request.urlopen(url, timeout=60)
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 4:
                time.sleep(2 ** attempt)
                continue
            raise
    h = {k.lower(): v for k, v in r.headers.items()}
    d = json.load(r)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(gzip.compress(json.dumps(d).encode()))
    with open(RAW / "usage.jsonl", "a") as u:
        u.write(json.dumps(dict(t=dt.datetime.now().isoformat(timespec="seconds"), path=path, keyed=bool(key),
                                credits=h.get("x-ratelimit-credits-used"), usd=h.get("x-ratelimit-cost-usd"),
                                remaining_usd=h.get("x-ratelimit-remaining-usd"))) + "\n")
    return d


def usage():
    """Calls, credits and USD spent per day (from usage.jsonl)."""
    import polars as pl
    f = RAW / "usage.jsonl"
    if not f.exists():
        return None
    u = pl.read_ndjson(f).with_columns(day=pl.col("t").str.slice(0, 10),
                                       credits=pl.col("credits").cast(pl.Int64, strict=False),
                                       usd=pl.col("usd").cast(pl.Float64, strict=False))
    return u.group_by("day", "keyed").agg(calls=pl.len(), credits=pl.col("credits").sum(), usd=pl.col("usd").sum(),
                                         remaining_usd_last=pl.col("remaining_usd").last()).sort("day")


def abstract(inv):
    if not inv:
        return ""
    pos = sorted((i, w) for w, ii in inv.items() for i in ii)
    return " ".join(w for _, w in pos)


# ---------------------------------------------------------------- step 1: samples
def all_topics():
    return sorted({t for f in FIELDS.values() for t in f["topics"]})


def samples(n=30, seed=7):
    """Random sample of n works (2019+) per candidate topic, primary topic = that topic."""
    out = []
    for t in all_topics():
        d = get("works", {"filter": f"primary_topic.id:{t},from_publication_date:2019-01-01,type:article|conference-paper",
                          "sample": n, "seed": seed, "per_page": n,
                          "select": "id,title,abstract_inverted_index,publication_year"})
        for w in d["results"]:
            out.append(dict(topic=t, work=w["id"].split("/")[-1], year=w["publication_year"], title=w["title"] or "",
                            abstract=abstract(w.get("abstract_inverted_index"))[:700]))
    json.dump(out, open(RAW / "samples.json", "w"))
    print(f"{len(out)} sampled works over {len(all_topics())} topics -> {RAW / 'samples.json'}")
    return out


# ---------------------------------------------------------------- steps 2-4: US works
WORK_SELECT = "id,publication_date,primary_topic,authorships,type"


def pull_topic(t, start=START):
    """All works with primary topic t, >=1 US institution, published from `start`.
    Cursor paging with a key; page paging without one (fine below 10,000 works per topic)."""
    flt = (f"primary_topic.id:{t},from_publication_date:{start},"
           f"authorships.institutions.country_code:US,type:article|conference-paper|preprint")
    rows, cur, page = [], "*", 1
    while True:
        p = {"filter": flt, "per_page": 200, "select": WORK_SELECT}
        p.update({"cursor": cur} if api_key() else {"page": page})
        d = get("works", p)
        rows += d["results"]
        if not d["results"] or len(rows) >= d["meta"]["count"]:
            return rows
        cur, page = d["meta"].get("next_cursor"), page + 1


def pull():
    """Flatten to authorship rows: work x author x institution (one row per author with no institution)."""
    import polars as pl
    recs = []
    for t in sorted({t for ts in kept_topics().values() for t in ts}):
        ws = pull_topic(t)
        for w in ws:
            auths = w.get("authorships") or []
            n = len(auths) or 1
            for a in auths:
                insts = a.get("institutions") or []
                if not insts:
                    recs.append(dict(work=w["id"].split("/")[-1], topic=t, pub_date=w["publication_date"], n_auth=n,
                                     inst=None, inst_type=None, inst_name=None, country=None, aw=1 / n, iw=1.0))
                for i in insts:
                    recs.append(dict(work=w["id"].split("/")[-1], topic=t, pub_date=w["publication_date"], n_auth=n,
                                     inst=(i.get("id") or "").split("/")[-1] or None, inst_type=i.get("type"),
                                     inst_name=i.get("display_name"),
                                     country=i.get("country_code"), aw=1 / n, iw=1 / len(insts)))
        print(f"  {t}: {len(ws):,} US works")
    df = pl.DataFrame(recs, infer_schema_length=None)
    df.write_parquet(RAW / "us_authorships.parquet")
    print(f"{df['work'].n_unique():,} works, {df.height:,} authorship rows -> us_authorships.parquet")
    return df


def institutions(ids):
    """Institution geo for a list of ids (batched OR filter, 50 per call)."""
    out = []
    ids = sorted(set(i for i in ids if i))
    for k in range(0, len(ids), 50):
        chunk = ids[k:k + 50]
        d = get("institutions", {"filter": "openalex:" + "|".join(chunk), "per_page": 50,
                                 "select": "id,display_name,type,country_code,geo"})
        for r in d["results"]:
            g = r.get("geo") or {}
            out.append(dict(inst=r["id"].split("/")[-1], name=r["display_name"], type=r["type"],
                            country=r.get("country_code"), lat=g.get("latitude"), lon=g.get("longitude"),
                            city=g.get("city"), region=g.get("region")))
    return out


# ---------------------------------------------------------------- step 2: completeness counts
def month_starts(start=START, end=None):
    end = end or dt.date.today()
    y, m = int(start[:4]), int(start[5:7])
    while dt.date(y, m, 1) <= end:
        yield dt.date(y, m, 1)
        y, m = y + (m == 12), m % 12 + 1


def counts():
    """Global works per candidate topic x publication month, all and with no institution at all (two group_by calls
    per month over all candidate topics). US counts by month come from the pulled works."""
    import calendar
    import polars as pl
    tf = "primary_topic.id:" + "|".join(all_topics())
    rows = []
    for m in month_starts():
        last = dt.date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])
        base = f"{tf},from_publication_date:{m},to_publication_date:{last},type:article|conference-paper|preprint"
        for kind, flt in [("all", base), ("no_inst", base + ",institutions_distinct_count:0")]:
            d = get("works", {"filter": flt, "group_by": "primary_topic.id", "per_page": 200})
            rows += [dict(month=m, kind=kind, topic=g["key"].split("/")[-1], works=g["count"]) for g in d["group_by"]]
    df = pl.DataFrame(rows).pivot(values="works", index=["month", "topic"], columns="kind").fill_null(0)
    df.write_parquet(RAW / "month_counts.parquet")
    print(f"{df.height} topic x month rows -> month_counts.parquet")
    return df




# ---------------------------------------------------------------- step 5: patent side
def patent_side():
    """Published applications, priority years 2023-2024, 19-month window (same rules as src/stability_apps.py),
    field by CPC prefixes in FIELDS (main and any rule), fractional US inventors -> CBSA. Writes patent_cbsa.parquet."""
    import polars as pl
    from src import stability_apps as sa
    from src.geography import load_cbsa
    apps = pl.read_parquet(sa.PROCESSED / "apps.parquet")
    a = apps.filter(pl.col("priority_date").dt.year().is_in([2023, 2024]),
                    pl.col("published_date") <= pl.col("priority_date").dt.offset_by(sa.WINDOW))
    fid = sa.field_ids(a.select("pgpub_id", "source"), {f: s["cpc"] for f, s in FIELDS.items()})
    cbsa = load_cbsa().select("county_fips5", "cbsa_code", "cbsa_title").collect()
    pvi, wki = sa.inventors()
    geo = sa.bucket(sa.geo_rows(pl.concat([pvi, wki]), fid.select("pgpub_id").unique(), sa.city_lookup(), cbsa))
    out = (fid.join(a.select("pgpub_id", year=pl.col("priority_date").dt.year()), on="pgpub_id")
           .join(geo.select("pgpub_id", "cbsa_code", "cbsa_title", "weight"), on="pgpub_id")
           .group_by("field", "rule", "year", "cbsa_code", "cbsa_title").agg(apps=pl.col("weight").sum()))
    out.write_parquet(RAW / "patent_cbsa.parquet")
    print(out.group_by("field", "rule").agg(pl.col("apps").sum()).sort("field", "rule"))
    return out


# ---------------------------------------------------------------- step 4: geography
def inst_geo(ids):
    """US institution -> lat/lon -> county (point in polygon, Census 2020 counties) -> CBSA. Cached as parquet."""
    import polars as pl
    from shapely.geometry import Point, shape
    from shapely.strtree import STRtree
    from src.geography import load_cbsa
    f = RAW / "institutions_geo.parquet"
    have = pl.read_parquet(f) if f.exists() else None
    todo = sorted(set(ids) - set(have["inst"].to_list() if have is not None else []))
    if todo:
        new = pl.DataFrame(institutions(todo), infer_schema_length=None)
        have = new if have is None else pl.concat([have, new], how="diagonal_relaxed")
        have.write_parquet(f)
    gj = json.load(open(config.REFERENCE_DIR / "us_counties_2020_20m.geojson"))
    polys = [shape(ft["geometry"]) for ft in gj["features"]]
    fips = [ft["properties"]["id"] for ft in gj["features"]]
    tree = STRtree(polys)
    county = []
    for lat, lon in zip(have["lat"].to_list(), have["lon"].to_list()):
        c = None
        if lat is not None and lon is not None:
            pt = Point(lon, lat)
            for i in tree.query(pt):
                if polys[i].contains(pt):
                    c = fips[i]
                    break
        county.append(c)
    cbsa = load_cbsa().select("county_fips5", "cbsa_code", "cbsa_title").collect()
    return have.with_columns(county_fips5=pl.Series(county, dtype=pl.String)).join(cbsa, on="county_fips5", how="left")


# ---------------------------------------------------------------- analysis (steps 2-6)
def analysis(seed=11):
    """Everything the report needs, from the cached pulls. Returns a dict of polars tables (no files besides
    data/raw/openalex/results.json for the report)."""
    import numpy as np
    import polars as pl
    from scipy.stats import spearmanr
    from src import stability as st
    rng = np.random.default_rng(seed)
    kt = kept_topics()
    tf = pl.DataFrame([dict(field=f, topic=t) for f, ts in kt.items() for t in ts])
    au = pl.read_parquet(RAW / "us_authorships.parquet").join(tf, on="topic")
    au = au.with_columns(date=pl.col("pub_date").str.to_date(), w=pl.col("aw") * pl.col("iw"))
    au = au.with_columns(year=pl.col("date").dt.year(), month=pl.col("date").dt.truncate("1mo"))
    works = au.select("field", "work", "year", "month").unique()

    # step 2: US works by month + missing affiliations (global no-institution share; US works: authors w/o inst)
    us_month = works.group_by("field", "month").agg(us_works=pl.len())
    mc = pl.read_parquet(RAW / "month_counts.parquet").join(tf, on="topic").group_by("field", "month").agg(
        pl.col("all").sum(), pl.col("no_inst").sum())
    auth = au.select("field", "work", "month", "n_auth", "inst").with_columns(noinst=pl.col("inst").is_null())
    us_miss = (auth.group_by("field", "work", "month").agg(pl.col("noinst").any().alias("any_missing"))
               .group_by("field", "month").agg(us_any_author_missing=pl.col("any_missing").mean()))
    month = (mc.join(us_month, on=["field", "month"], how="left").join(us_miss, on=["field", "month"], how="left")
             .with_columns(global_no_inst=pl.col("no_inst") / pl.col("all")).sort("field", "month"))
    per_year = works.group_by("field", "year").agg(us_works=pl.len()).sort("field", "year")

    # step 3: industry vs academia (US works, 2023+; institution types of all authors, any country)
    types = au.filter(pl.col("inst").is_not_null()).group_by("field", "work").agg(
        company=(pl.col("inst_type") == "company").any(),
        only_edu=pl.col("inst_type").is_in(["education", "facility"]).all())
    ind = types.group_by("field").agg(works=pl.len(), pct_company=100 * pl.col("company").mean(),
                                      pct_only_edu_facility=100 * pl.col("only_edu").mean())
    ind_y = types.join(works.select("field", "work", "year").unique(["field", "work"]), on=["field", "work"]).group_by(
        "field", "year").agg(pct_company=100 * pl.col("company").mean()).sort("field", "year")

    # step 4: geography (US institution weight = 1/n authors x 1/n institutions of that author)
    us = au.filter(pl.col("country") == "US")
    geo = inst_geo(us["inst"].unique().to_list())
    us = us.join(geo.select("inst", "lat", "county_fips5", "cbsa_code", "cbsa_title"), on="inst", how="left")
    match = us.group_by("field").agg(
        us_weight=pl.col("w").sum(),
        pct_inst_coords=100 * (pl.col("w") * pl.col("lat").is_not_null()).sum() / pl.col("w").sum(),
        pct_in_cbsa=100 * (pl.col("w") * pl.col("cbsa_code").is_not_null()).sum() / pl.col("w").sum())
    inst_match = dict(n_us_inst=geo.filter(pl.col("country") == "US").height,
                      pct_coords=100 * geo["lat"].is_not_null().mean(),
                      pct_cbsa=100 * geo["cbsa_code"].is_not_null().mean())
    us = st_bucket(us)

    # step 5: OpenAlex vs patents, 2023-2024 pooled, CBSA shares
    pat = pl.read_parquet(RAW / "patent_cbsa.parquet").filter(pl.col("rule") == "any")
    comp, tops = [], []
    for f in FIELDS:
        a = us.filter(pl.col("field") == f, pl.col("year").is_in([2023, 2024])).group_by("cbsa_code").agg(
            oa=pl.col("w").sum(), title=pl.col("cbsa_title").first())
        b = pat.filter(pl.col("field") == f).group_by("cbsa_code").agg(pt=pl.col("apps").sum(),
                                                                      title_p=pl.col("cbsa_title").first())
        j = a.join(b, on="cbsa_code", how="full", coalesce=True).with_columns(
            pl.col("oa", "pt").fill_null(0), title=pl.coalesce("title", "title_p"))
        j = j.with_columns(s_oa=pl.col("oa") / pl.col("oa").sum(), s_pt=pl.col("pt") / pl.col("pt").sum()).filter(
            pl.col("cbsa_code") != "NONMETRO")
        el = j.filter(pl.col("oa") >= 20, pl.col("pt") >= 20)
        rho = spearmanr(el["s_oa"], el["s_pt"]).correlation if el.height >= 5 else None
        el10 = j.filter((pl.col("oa") >= 10) | (pl.col("pt") >= 10))
        rho_all = spearmanr(el10["s_oa"], el10["s_pt"]).correlation if el10.height >= 5 else None
        t_oa = j.sort("s_oa", descending=True).head(10)
        t_pt = j.sort("s_pt", descending=True).head(10)
        comp.append(dict(field=f, metros_20plus_both=el.height, spearman=rho, metros_10plus_either=el10.height,
                         spearman_10_either=rho_all,
                         top10_overlap=len(set(t_oa["cbsa_code"]) & set(t_pt["cbsa_code"])),
                         oa_frac_2023_24=float(a["oa"].sum()), pat_frac_2023_24=float(b["pt"].sum())))
        tops += [dict(field=f, source="papers", rank=i + 1, metro=r["title"], share_pct=100 * r["s_oa"])
                 for i, r in enumerate(t_oa.iter_rows(named=True))]
        tops += [dict(field=f, source="patents", rank=i + 1, metro=r["title"], share_pct=100 * r["s_pt"])
                 for i, r in enumerate(t_pt.iter_rows(named=True))]

    # step 6: 2025 vs 2024 (papers), with the bootstrap noise benchmark of src/stability.py
    rec, movers = [], []
    for f in FIELDS:
        g = us.filter(pl.col("field") == f, pl.col("year").is_in([2024, 2025]))
        titles = dict(g.select("cbsa_code", "cbsa_title").unique("cbsa_code").iter_rows())
        names = sorted(titles)
        vec = {}
        nz = {}
        for y in [2024, 2025]:
            sub = g.filter(pl.col("year") == y)
            d = dict(sub.group_by("cbsa_code").agg(pl.col("w").sum()).iter_rows())
            vec[y] = np.array([d.get(n, 0.0) for n in names])
            h, bt = st.noise(sub.select(patent_id="work", cbsa_code="cbsa_code", weight="w"), names, rng)
            nz[y] = st.summarize(bt, "noise_boot")
        m = st.compare(vec[2024], vec[2025], names)
        m["max_change_cbsa"] = titles[m["max_change_cbsa"]]
        rec.append(dict(field=f, n_2024=float(vec[2024].sum()), n_2025=float(vec[2025].sum()), **m,
                        **{k: (nz[2024][k] + nz[2025][k]) / 2 for k in nz[2024]}))
        s0, s1 = vec[2024] / vec[2024].sum(), vec[2025] / vec[2025].sum()
        for i, n in enumerate(names):
            if n != "NONMETRO" and (vec[2024][i] >= 20 or vec[2025][i] >= 20):
                movers.append(dict(field=f, metro=titles[n], w2024=vec[2024][i], w2025=vec[2025][i],
                                   change_pp=100 * (s1[i] - s0[i])))
    return dict(month=month, per_year=per_year, industry=ind, industry_year=ind_y, match=match,
                inst_match=inst_match, comparison=pl.DataFrame(comp), tops=pl.DataFrame(tops),
                recent=pl.DataFrame(rec), movers=pl.DataFrame(movers), geo=geo)


def st_bucket(df):
    import polars as pl
    return df.with_columns(cbsa_code=pl.col("cbsa_code").fill_null("NONMETRO"),
                           cbsa_title=pl.col("cbsa_title").fill_null("Non-metro / no coordinates"))


if __name__ == "__main__":
    {"samples": samples, "pull": pull, "counts": counts, "patents": patent_side}[sys.argv[1]]()
    print(usage())
