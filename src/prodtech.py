"""Production technology app: application-level tables and app tables (one static window).

    python3 build_prodtech.py        # runs everything below + the HTML build
    python3 -m src.prodtech          # tables only, with checks

Unit = first publication (kind A1) of a utility application (data/processed/apps.parquet, src/pgpub.py), earliest
priority date in config.PRODTECH_WINDOW, published by the latest weekly file (no publication-lag cutoff).
Technology = main CPC code as assigned at publication (pg_cpc_at_issue / weekly XML) = lowest cpc_sequence after
dropping section Y, mapped with Marti's taxonomy (src.taxonomy.assign_groups, longest prefix wins), then to the 7
invention areas in data/reference/taxonomy/prodtech_areas.csv (2.x, 8.x and unmapped -> area_code null).
Geography = inventor city + state -> county -> CBSA (src.stability_apps), US inventors only. prodtech_geo keeps the
1/n inventor weights; the app tables count by config.PRODTECH_COUNTING: "whole" (an application counts once in each
metro with at least one of its inventors; US total = applications with a US inventor) or "fractional" (1/n shares).

Writes
  data/processed/prodtech_apps.parquet   pgpub_id, source, priority_date, published_date, main_cpc_group,
                                         subcategory_code, category_code, area_code, robot_type (A1 only)
  data/processed/prodtech_geo.parquet    pgpub_id x US inventor place: county_fips5, cbsa_code, cbsa_title, cbsa_type,
                                         weight (cbsa_code null = unmatched or outside any CBSA)
  data/app/prodtech_metrics.parquet      metro (Metropolitan Statistical Areas) x technology, plus a US row per
                                         technology: cbsa_code, cbsa_title, lat, lon, tech_level (area / subcategory / robot_type),
                                         tech_code, tech_name, area_code, in_scope, apps, metro_total, share_us,
                                         share_metro, lq, small, rank_share, rank_lq
                                         (subcategories: all 38, in_scope = False for 2.x / 8.x, shown grey in the app)
  data/app/prodtech_orgs.parquet         metro x invention area x top organization: cbsa_code, area_code, cell_apps, small,
                                         share_no_org, top1_share, second_share, top2_share, concentration
                                         (one / two / many players; null if small), rank, org, org_apps, org_share
Denominators: US technology total = all US-inventor applications in the technology (metros, micro areas, rural,
unmatched); metro total and US total for LQ = all applications in the window (8 categories + unmapped).
"""
import polars as pl

from src import config
from src import stability_apps as sa
from src.geography import load_cbsa, load_cbsa_points
from src.load import scan
from src.taxonomy import TAX_DIR, assign_groups, subcategories

PROCESSED = config.PROCESSED_DIR
APP_DATA = config.ROOT / "data" / "app"
APPS = PROCESSED / "prodtech_apps.parquet"
GEO = PROCESSED / "prodtech_geo.parquet"
METRICS = APP_DATA / "prodtech_metrics.parquet"
ORGS = APP_DATA / "prodtech_orgs.parquet"
AREAS_CSV = TAX_DIR / "prodtech_areas.csv"
SUBS_CSV = TAX_DIR / "prodtech_subcategories.csv"
ROBOT_CSV = TAX_DIR / "prodtech_robot_types.csv"
NO_ORG = "(no organization listed)"


# ---------------------------------------------------------------- reference
def areas():
    """prodtech_areas.csv (hand-edited): one row per invention area (A1-A7)."""
    return pl.read_csv(AREAS_CSV, infer_schema=False).sort("area_code")


def area_of_subcategory():
    """subcategory_code -> area_code, from prodtech_areas.csv."""
    return (areas().select("area_code", subcategory_code=pl.col("subcategory_codes").str.split(";"))
            .explode("subcategory_code").with_columns(pl.col("subcategory_code").str.strip_chars()))


def robot_types():
    """prodtech_robot_types.csv: robotics (A1) applications by type, from their main CPC code (longest prefix wins)."""
    return pl.read_csv(ROBOT_CSV, infer_schema=False).sort("type_code")


def robot_type_of(codes):
    """codes: DataFrame with main_cpc_group -> adds robot_type (null if no rule matches)."""
    from src.taxonomy import _longest_prefix_match
    rules = (robot_types().select("type_code", cpc_prefix=pl.col("cpc_prefixes").str.split(";")).explode("cpc_prefix")
             .select(pl.col("cpc_prefix").str.strip_chars(), robot_type="type_code"))
    return _longest_prefix_match(codes, rules, "main_cpc_group", ["robot_type"])


def window():
    import datetime as dt
    return tuple(dt.date.fromisoformat(d) for d in config.PRODTECH_WINDOW)


# ---------------------------------------------------------------- Step 3
def refresh_weekly_if_needed():
    """Rerun src.weekly and src.pgpub if a weekly zip is newer than the parsed weekly files."""
    zips = list((config.RAW_DIR / "weekly").glob("ipab*.zip"))
    parsed = PROCESSED / "weekly" / "apps.parquet"
    if zips and (not parsed.exists() or max(z.stat().st_mtime for z in zips) > parsed.stat().st_mtime):
        print("weekly zips newer than data/processed/weekly/apps.parquet: rerunning src.weekly and src.pgpub")
        from src import pgpub, weekly
        weekly.main()
        pgpub.main()
    else:
        print("weekly parquet is up to date with data/raw/weekly/")


def window_apps():
    """Applications with priority date in the window, however long they took to publish (no publication-lag
    cutoff: every application published by the latest weekly file counts)."""
    d0, d1 = window()
    return (pl.read_parquet(PROCESSED / "apps.parquet")
            .filter(pl.col("priority_date").is_between(d0, d1))
            .select("pgpub_id", "source", "priority_date", "published_date"))


def main_codes(apps):
    """pgpub_id -> main_cpc_group: lowest cpc_sequence after dropping section Y (both sources; weekly sequence =
    XML order, main-cpc first)."""
    ids = lambda s: apps.filter(pl.col("source") == s).select("pgpub_id").lazy()
    pv = (scan(sa.CPC_TABLE).join(ids("patentsview"), on="pgpub_id", how="semi")
          .select("pgpub_id", "cpc_group", seq=pl.col("cpc_sequence").cast(pl.Int32)))
    wk = (pl.scan_parquet(PROCESSED / "weekly" / "cpc.parquet").join(ids("weekly"), on="pgpub_id", how="semi")
          .select("pgpub_id", "cpc_group", seq=pl.col("cpc_sequence").cast(pl.Int32)))
    cpc = pl.concat([pv, wk]).filter(~pl.col("cpc_group").str.starts_with("Y")).collect(engine="streaming")
    return (cpc.sort("pgpub_id", "seq", "cpc_group").group_by("pgpub_id", maintain_order=True)
            .agg(main_cpc_group=pl.col("cpc_group").first()))


def build_apps():
    apps = window_apps()
    main = main_codes(apps)
    groups = assign_groups(main.select("main_cpc_group").unique().rename({"main_cpc_group": "cpc_group"}))
    out = (apps.join(main, on="pgpub_id", how="left")
           .join(groups.rename({"cpc_group": "main_cpc_group"}), on="main_cpc_group", how="left")
           .with_columns(category_code=pl.col("subcategory_code").str.split(".").list.first().cast(pl.Int32))
           .join(area_of_subcategory(), on="subcategory_code", how="left"))
    rt = robot_type_of(out.filter(pl.col("area_code") == "A1").select("main_cpc_group").unique())
    out = (out.join(rt, on="main_cpc_group", how="left")
           .with_columns(robot_type=pl.when(pl.col("area_code") == "A1").then("robot_type"))
           .select("pgpub_id", "source", "priority_date", "published_date", "main_cpc_group", "subcategory_code",
                   "category_code", "area_code", "robot_type")
           .sort("pgpub_id"))
    out.write_parquet(APPS)
    print(f"wrote {APPS.relative_to(config.ROOT)}: {out.height:,} applications")
    return out


def build_geo(apps=None):
    apps = apps if apps is not None else pl.read_parquet(APPS)
    pvi, wki = sa.inventors()
    # each publication takes its inventors from its own source (the 5 overlap weeks are PatentsView rows)
    src_ids = lambda s: apps.filter(pl.col("source") == s).select("pgpub_id").lazy()
    inv = pl.concat([pvi.join(src_ids("patentsview"), on="pgpub_id", how="semi"),
                     wki.join(src_ids("weekly"), on="pgpub_id", how="semi")])
    cbsa = load_cbsa().collect()
    g = sa.geo_rows(inv, apps.select("pgpub_id"), sa.city_lookup(), cbsa)
    out = (g.select("pgpub_id", "county_fips5", "cbsa_code", "cbsa_title", "cbsa_type", "weight")
           .sort("pgpub_id", "county_fips5", "cbsa_code", "weight", nulls_last=True))
    out.write_parquet(GEO)
    print(f"wrote {GEO.relative_to(config.ROOT)}: {out.height:,} US inventor rows")
    return out


def checks_apps(apps=None, geo=None):
    """Step 3 checks. Raises if the window end or uniqueness checks fail."""
    import datetime as dt
    from src.recent_window import last_full_month
    apps = apps if apps is not None else pl.read_parquet(APPS)
    geo = geo if geo is not None else pl.read_parquet(GEO)
    res = {}
    last_pub = pl.read_parquet(PROCESSED / "weekly" / "apps.parquet")["published_date"].max()
    end = last_full_month(last_pub)
    print(f"(1) latest weekly publication {last_pub}; last priority month with at least 19 months of publications: {end:%Y-%m}")
    if end != dt.date(2025, 4, 1):
        raise RuntimeError(f"STOP: expected April 2025 as the last full month, got {end}")
    lagged = apps.with_columns(m=(pl.col("published_date").dt.year() - pl.col("priority_date").dt.year()) * 12
                               + pl.col("published_date").dt.month() - pl.col("priority_date").dt.month())
    print(f"    no publication-lag filter: longest priority-to-publication gap in the table {lagged['m'].max()} months")
    us_ids = geo.group_by("pgpub_id").agg(us=pl.col("weight").sum())
    bym = (apps.join(us_ids, on="pgpub_id", how="left")
           .group_by(priority_month=pl.col("priority_date").dt.truncate("1mo"))
           .agg(apps=pl.len(), us_inventor=pl.col("us").is_not_null().sum(), us_weight=pl.col("us").sum())
           .join(coverage_by_month(last_pub), on="priority_month", how="left").sort("priority_month"))
    with pl.Config(tbl_rows=20):
        print("    applications by priority month (all, with a US inventor, US weight) and the visible share expected "
              "from outputs/publication_lag_curve.csv for each month's age")
        print(bym)
    res["by_month"] = bym
    dup = apps.height - apps["pgpub_id"].n_unique()
    print(f"(2) duplicated pgpub_id: {dup}")
    if dup:
        raise RuntimeError("STOP: pgpub_id appears twice")
    with pl.Config(tbl_rows=20):
        print("(3) applications in the window by source and by category")
        print(apps.group_by("source").agg(pl.len()).sort("source"))
        print(apps.group_by("category_code").agg(pl.len()).sort("category_code", nulls_last=True))
    unm = apps["subcategory_code"].is_null().mean()
    nocpc = apps["main_cpc_group"].is_null().mean()
    print(f"    no taxonomy match: {unm:.2%} (of which no CPC code at all: {nocpc:.2%}); expect < 2%")
    res["unmapped_share"] = unm
    s = geo.group_by("pgpub_id").agg(pl.col("weight").sum())
    print(f"(4) US weight per application: max {s['weight'].max():.6f} (must be <= 1); "
          f"applications with a US inventor: {s.height:,}; US weight total {s['weight'].sum():,.1f}")
    assert s["weight"].max() <= 1 + 1e-9
    f1 = geo.join(apps.filter(pl.col("area_code") == "A1"), on="pgpub_id")["weight"].sum()
    ref = (pl.read_csv(config.ROOT / "outputs" / "recent_window_counts.csv")
           .filter(pl.col("comparison") == "rolling_12m", pl.col("field") == "robotics_automation")["us_frac_apps"][0])
    print(f"(5) A1 US weight {f1:,.1f} vs robotics_automation (B25J+G05B) in recent_window_counts.csv {ref:,.1f}: "
          f"{'OK' if f1 >= ref else 'LOWER - report'}")
    res.update(last_full_month=end, f1_us=f1, f1_ref=ref, n_apps=apps.height,
               cbsa_matched=geo.filter(pl.col("cbsa_code").is_not_null())["weight"].sum() / geo["weight"].sum())
    return res


def coverage_by_month(last_pub=None):
    """Expected visible share per priority month of the window: outputs/publication_lag_curve.csv (US-inventor
    applications, priority years 2017-19) at each month's age = months from the priority month to the month of the
    latest publication (May 2024 -> Nov 2026 = 30)."""
    if last_pub is None:
        last_pub = pl.read_parquet(PROCESSED / "apps.parquet")["published_date"].max()
    lag = pl.read_csv(config.ROOT / "outputs" / "publication_lag_curve.csv")
    d0, d1 = window()
    months = pl.date_range(d0, d1, "1mo", eager=True).alias("priority_month").to_frame()
    return (months.with_columns(age=(last_pub.year - pl.col("priority_month").dt.year()) * 12
                                + last_pub.month - pl.col("priority_month").dt.month())
            .join(lag.select(age=pl.col("months").cast(pl.Int64), expected_visible="us_inventor"), on="age", how="left"))


ROBOT_NOTE = "Robotics: moved to 6.1"


def checks_robotics(apps=None, geo=None):
    """Step 2b checks: what the robotics rows of group_exceptions.csv move into 6.1, per row and from which
    subcategory (old mapping = the same rules without those rows)."""
    from src.taxonomy import EXCEPTIONS, _longest_prefix_match, prefix_rules
    apps = apps if apps is not None else pl.read_parquet(APPS)
    geo = geo if geo is not None else pl.read_parquet(GEO)
    exc = pl.read_csv(EXCEPTIONS, infer_schema=False)
    robot = exc.filter(pl.col("note").str.starts_with(ROBOT_NOTE))
    rules = prefix_rules().select("cpc_prefix", "subcategory_code")
    old_rules = rules.join(robot.select("cpc_prefix"), on="cpc_prefix", how="anti")
    codes = apps.select(cpc_group="main_cpc_group").drop_nulls().unique()
    old = _longest_prefix_match(codes, old_rules, "cpc_group", ["subcategory_code"]).rename(
        {"subcategory_code": "old_sub"})
    row = _longest_prefix_match(codes, robot.select("cpc_prefix", rule=pl.col("cpc_prefix")), "cpc_group", ["rule"])
    us = geo.group_by("pgpub_id").agg(us=pl.col("weight").sum())
    a = (apps.join(old.rename({"cpc_group": "main_cpc_group"}), on="main_cpc_group", how="left")
         .join(row.rename({"cpc_group": "main_cpc_group"}), on="main_cpc_group", how="left")
         .join(us, on="pgpub_id", how="left").with_columns(pl.col("us").fill_null(0.0)))
    moved = a.filter(pl.col("rule").is_not_null(), pl.col("subcategory_code") == "6.1", pl.col("old_sub") != "6.1")
    t = (moved.group_by("rule", "old_sub").agg(apps=pl.len(), us_inventor=pl.col("us").sum())
         .sort("old_sub", "rule"))
    with pl.Config(tbl_rows=30):
        print("(2b) applications moved into 6.1 per row (all, US-inventor weight) and from which subcategory")
        print(t)
    by = moved.group_by("old_sub").agg(us_inventor=pl.col("us").sum()).sort("old_sub")
    gain = moved["us"].sum()
    new_tot = a.group_by("subcategory_code").agg(new=pl.col("us").sum())
    old_tot = a.group_by(subcategory_code="old_sub").agg(old=pl.col("us").sum())
    d = (old_tot.join(new_tot, on="subcategory_code", how="full", coalesce=True).fill_null(0.0)
         .with_columns(change=pl.col("new") - pl.col("old")).filter(pl.col("change").abs() > 1e-9)
         .sort("subcategory_code"))
    print(f"     US-inventor applications 6.1 gains: {gain:,.2f}; change per subcategory:")
    with pl.Config(tbl_rows=30):
        print(d)
    ok = abs(d["change"].sum()) < 1e-6 and set(d["subcategory_code"]) <= {"6.1", "5.4", "6.4", "7.3", "2.1"}
    print(f"     losses = 6.1 gain, only 5.4 / 6.4 / 7.3 / 2.1 fall: {'OK' if ok else 'NO - report'}")
    return dict(moved=t, by_old=by, gain=gain, change=d, ok=ok)


# ---------------------------------------------------------------- Step 4
def tech_list():
    """tech_level, tech_code, tech_name, area_code, in_scope: the 7 invention areas, all 38 subcategories, then the
    robotics types (A1 by main CPC code, prodtech_robot_types.csv)."""
    f = areas().select(tech_level=pl.lit("area"), tech_code="area_code", tech_name="area_name",
                        area_code="area_code", in_scope=pl.lit(True))
    s = (subcategories().join(area_of_subcategory(), on="subcategory_code", how="left")
         .select(tech_level=pl.lit("subcategory"), tech_code="subcategory_code", tech_name="subcategory",
                 area_code="area_code", in_scope=pl.col("area_code").is_not_null()))
    r = robot_types().select(tech_level=pl.lit("robot_type"), tech_code="type_code", tech_name="type_name",
                             area_code=pl.lit("A1"), in_scope=pl.lit(True))
    return pl.concat([f, s, r])


def _long_rows(apps, geo):
    """geo rows x technology (each application counts in its invention area, its subcategory and, for robotics, its
    robotics type)."""
    g = geo.join(apps.select("pgpub_id", "subcategory_code", "area_code", "robot_type"), on="pgpub_id")
    return pl.concat([
        g.filter(pl.col("area_code").is_not_null()).select(
            "pgpub_id", "cbsa_code", "cbsa_type", "weight", tech_level=pl.lit("area"), tech_code="area_code"),
        g.filter(pl.col("subcategory_code").is_not_null()).select(
            "pgpub_id", "cbsa_code", "cbsa_type", "weight", tech_level=pl.lit("subcategory"),
            tech_code="subcategory_code"),
        g.filter(pl.col("robot_type").is_not_null()).select(
            "pgpub_id", "cbsa_code", "cbsa_type", "weight", tech_level=pl.lit("robot_type"), tech_code="robot_type")])


def counting():
    """config.PRODTECH_COUNTING: 'whole' (the app) or 'fractional' (robustness checks)."""
    c = config.PRODTECH_COUNTING
    if c not in ("whole", "fractional"):
        raise ValueError(f"PRODTECH_COUNTING must be 'whole' or 'fractional', not {c!r}")
    return c


def counted_places(geo, how=None):
    """One row per application x place it counts in: pgpub_id, cbsa_code, cbsa_title, cbsa_type, weight.
    whole: weight 1 for each metro (CBSA) with at least one inventor of the application (a 5-inventor application in
           one metro counts 1); inventors outside any CBSA or unmatched give one row with cbsa_code null.
    fractional: weight = the application's 1/n inventor shares summed per place."""
    how = how or counting()
    g = (geo.group_by("pgpub_id", "cbsa_code", maintain_order=True)
         .agg(pl.col("cbsa_title").first(), pl.col("cbsa_type").first(), weight=pl.col("weight").sum()))
    if how == "whole":
        g = g.with_columns(weight=pl.lit(1.0))
    return g.sort("pgpub_id", "cbsa_code", nulls_last=True)


def us_units(geo, how=None):
    """One row per application with at least one US inventor: pgpub_id, weight (whole: 1; fractional: its US share)."""
    how = how or counting()
    u = geo.group_by("pgpub_id").agg(weight=pl.col("weight").sum())
    if how == "whole":
        u = u.with_columns(weight=pl.lit(1.0))
    return u.with_columns(cbsa_code=pl.lit(None, pl.String), cbsa_type=pl.lit(None, pl.String)).sort("pgpub_id")


def build_metrics(how=None, write=True):
    """Metro x technology table. Counting rule from config.PRODTECH_COUNTING (or `how`):
    metro count = applications counted in the metro (counted_places); US count = applications with a US inventor
    (us_units); US share = metro count / US count in the technology; LQ = (metro count in the technology / metro
    count in all technologies, 2.x / 8.x / unmapped included) / (US count in the technology / US count overall)."""
    how = how or counting()
    apps, geo = pl.read_parquet(APPS), pl.read_parquet(GEO)
    techs = tech_list()
    places, units = counted_places(geo, how), us_units(geo, how)
    us_all = units["weight"].sum()
    us_tech = _long_rows(apps, units).group_by("tech_level", "tech_code").agg(us_tech=pl.col("weight").sum())
    metro = places.filter(pl.col("cbsa_type") == "Metropolitan")
    metros = (metro.group_by("cbsa_code").agg(pl.col("cbsa_title").first(), metro_total=pl.col("weight").sum())
              .join(load_cbsa_points().select("cbsa_code", "lat", "lon"), on="cbsa_code", how="left"))
    cell = (_long_rows(apps, metro).group_by("cbsa_code", "tech_level", "tech_code")
            .agg(apps=pl.col("weight").sum()))
    grid = metros.join(techs, how="cross").join(cell, on=["cbsa_code", "tech_level", "tech_code"], how="left")
    us = techs.with_columns(cbsa_code=pl.lit("US"), cbsa_title=pl.lit("United States"), metro_total=pl.lit(us_all),
                            lat=pl.lit(None, pl.Float64), lon=pl.lit(None, pl.Float64))
    us = us.join(us_tech.rename({"us_tech": "apps"}), on=["tech_level", "tech_code"], how="left")
    m = (pl.concat([grid, us.select(grid.columns)])
         .with_columns(pl.col("apps").fill_null(0.0))
         .join(us_tech, on=["tech_level", "tech_code"], how="left")
         .with_columns(pl.col("us_tech").fill_null(0.0))
         .with_columns(share_us=pl.when(pl.col("us_tech") > 0).then(pl.col("apps") / pl.col("us_tech")),
                       share_metro=pl.col("apps") / pl.col("metro_total"))
         .with_columns(lq=pl.when(pl.col("us_tech") > 0)
                       .then(pl.col("share_metro") / (pl.col("us_tech") / us_all)),
                       small=pl.col("apps") < config.PRODTECH_MIN_APPS))
    is_metro = pl.col("cbsa_code") != "US"
    rank = lambda c: (pl.when(~pl.col("small") & is_metro)
                      .then(pl.col(c).rank("ordinal", descending=True).over("tech_level", "tech_code", "small", is_metro))
                      .cast(pl.Int32))
    m = (m.sort("tech_level", "tech_code", "cbsa_code")
         .with_columns(rank_share=rank("share_us"), rank_lq=rank("lq"))
         .select("cbsa_code", "cbsa_title", "lat", "lon", "tech_level", "tech_code", "tech_name", "area_code",
                 "in_scope", "apps", "metro_total", "share_us", "share_metro", "lq", "small", "rank_share", "rank_lq")
         .sort("tech_level", "tech_code", "cbsa_code"))
    if write:
        APP_DATA.mkdir(parents=True, exist_ok=True)
        m.write_parquet(METRICS)
        print(f"wrote {METRICS.relative_to(config.ROOT)} ({how} counting): {m.height:,} rows, {metros.height} metros")
    return m


def build_orgs(how=None):
    """Metro x invention area: top organizations, share with no organization, concentration ("who drives it").
    whole: an organization's share = share of the metro's applications in the area that name it (an application
           with two organizations counts for both); top-two share = share naming either of the two; no-organization
           share = share naming none.
    fractional: the metro's weight is split equally over an application's organizations."""
    from src.firms import app_orgs
    how = how or counting()
    apps, geo = pl.read_parquet(APPS), pl.read_parquet(GEO)
    orgs = app_orgs().join(apps.select("pgpub_id"), on="pgpub_id", how="semi")
    m = (counted_places(geo, how).filter(pl.col("cbsa_type") == "Metropolitan")
         .join(apps.filter(pl.col("area_code").is_not_null()).select("pgpub_id", "area_code"), on="pgpub_id")
         .join(orgs, on="pgpub_id", how="left")
         .with_columns(named=pl.col("org").is_not_null()))
    keys = ["cbsa_code", "area_code"]
    if how == "whole":
        m = m.with_columns(w=pl.col("weight"))
        per_app = m.unique(["pgpub_id", "cbsa_code"]).select(*keys, "pgpub_id", "cbsa_title", "named", "w")
        cells = per_app.group_by(keys).agg(pl.col("cbsa_title").first(), cell_apps=pl.col("w").sum(),
                                           no_org=pl.col("w").filter(~pl.col("named")).sum())
    else:
        m = m.with_columns(w=pl.col("weight") * pl.col("ow").fill_null(1.0))
        cells = m.group_by(keys).agg(pl.col("cbsa_title").first(), cell_apps=pl.col("w").sum(),
                                     no_org=pl.col("w").filter(~pl.col("named")).sum())
    cells = cells.with_columns(share_no_org=pl.col("no_org") / pl.col("cell_apps"),
                               small=pl.col("cell_apps") < config.PRODTECH_MIN_APPS).drop("no_org")
    by_org = (m.filter("named").group_by(*keys, "org").agg(org_apps=pl.col("w").sum())
              .sort([*keys, "org_apps", "org"], descending=[False, False, True, False])
              .with_columns(rank=pl.int_range(1, pl.len() + 1).over(keys).cast(pl.Int32)))
    if how == "whole":
        # top two = applications naming the first or the second organization (counted once)
        two = (m.join(by_org.filter(pl.col("rank") <= 2).select(*keys, "org", "rank"), on=[*keys, "org"])
               .group_by(*keys, "pgpub_id").agg(pl.col("w").first(), r1=(pl.col("rank") == 1).any()))
        tops = two.group_by(keys).agg(top1=pl.col("w").filter("r1").sum(), top2=pl.col("w").sum())
    else:
        tops = (by_org.group_by(keys).agg(top1=pl.col("org_apps").filter(pl.col("rank") == 1).sum(),
                                          top2=pl.col("org_apps").filter(pl.col("rank") <= 2).sum()))
    cells = (cells.join(tops, on=keys, how="left")
             .with_columns(top1_share=pl.col("top1").fill_null(0.0) / pl.col("cell_apps"),
                           top2_share=pl.col("top2").fill_null(0.0) / pl.col("cell_apps"))
             .join(by_org.filter(pl.col("rank") == 2).select(*keys, second=pl.col("org_apps")), on=keys, how="left")
             .with_columns(second_share=pl.col("second").fill_null(0.0) / pl.col("cell_apps"))
             # who drives it: big player(s) when top one >= BIG_TOP1 or top two >= BIG_TOP2; two if the second's share is
             # at least half the first's, else one; many otherwise; null for metros under PRODTECH_MIN_APPS
             .with_columns(concentration=pl.when(pl.col("small")).then(pl.lit(None, pl.String))
                           .when((pl.col("top1_share") >= config.PRODTECH_BIG_TOP1) |
                                 (pl.col("top2_share") >= config.PRODTECH_BIG_TOP2))
                           .then(pl.when(pl.col("second_share") >= pl.col("top1_share") / 2)
                                 .then(pl.lit("two")).otherwise(pl.lit("one")))
                           .otherwise(pl.lit("many")))
             .drop("top1", "top2", "second"))
    out = (cells.join(by_org.filter(pl.col("rank") <= config.PRODTECH_TOP_ORGS), on=keys, how="left")
           .with_columns(org_share=pl.col("org_apps") / pl.col("cell_apps"))
           .select("cbsa_code", "cbsa_title", "area_code", "cell_apps", "small", "share_no_org", "top1_share",
                   "second_share", "top2_share", "concentration", "rank", "org", "org_apps", "org_share")
           .sort("area_code", "cbsa_code", "rank", nulls_last=True))
    out.write_parquet(ORGS)
    print(f"wrote {ORGS.relative_to(config.ROOT)} ({how} counting): {out.height:,} rows; concentration: "
          + ", ".join(f"{k} {v}" for k, v in sorted(cells.group_by("concentration").len().rows(), key=str)))
    return out


def compare_counting():
    """Round 3 check: whole vs fractional counting by metro (printed; returns the tables for the build notes)."""
    w, f = build_metrics("whole", write=False), build_metrics("fractional", write=False)
    res = {}
    met = lambda x: x.filter(pl.col("cbsa_code") != "US", pl.col("tech_level") == "area")
    a1 = {k: met(x).filter(pl.col("tech_code") == "A1") for k, x in [("whole", w), ("fractional", f)]}
    res["a1"] = {k: (x.filter(~pl.col("small")).height, x.sort("apps", descending=True).row(0, named=True))
                 for k, x in a1.items()}
    for k, (n, top) in res["a1"].items():
        print(f"    robotics, {k}: {n} metros with {config.PRODTECH_MIN_APPS}+ applications; largest "
              f"{top['cbsa_title']} {top['apps']:,.1f}")
    rows = []
    for code in sorted(met(w)["tech_code"].unique()):
        r = [code]
        for col in ["share_us", "lq"]:
            tops = []
            for x in (w, f):
                y = met(x).filter(pl.col("tech_code") == code, ~pl.col("small"))
                tops.append(set(y.sort(col, "cbsa_code", descending=[True, False]).head(config.PRODTECH_TOP_METROS)["cbsa_code"]))
            r.append(len(tops[0] & tops[1]))
        r.append(met(w).filter(pl.col("tech_code") == code)["share_us"].sum())
        r.append(met(f).filter(pl.col("tech_code") == code)["share_us"].sum())
        rows.append(r)
    t = pl.DataFrame(rows, schema=["area", "same_top15_share", "same_top15_lq", "metro_share_sum_whole",
                                   "metro_share_sum_fractional"], orient="row")
    print(f"    top {config.PRODTECH_TOP_METROS} metros (20+ applications) in common, whole vs fractional, and sum of "
          f"metro US shares")
    print(t)
    res["table"] = t
    return res


def checks_metrics():
    """Step 4 checks (report, don't fix)."""
    import random
    m, o, apps, geo = (pl.read_parquet(METRICS), pl.read_parquet(ORGS), pl.read_parquet(APPS),
                       pl.read_parquet(GEO))
    res = {}
    met = m.filter(pl.col("cbsa_code") != "US")
    us = m.filter(pl.col("cbsa_code") == "US")
    how = counting()
    places, units = counted_places(geo, how), us_units(geo, how)
    s = (met.group_by("tech_level", "tech_code").agg(metro_share=pl.col("share_us").sum())
         .join(us.select("tech_level", "tech_code", "apps"), on=["tech_level", "tech_code"]).filter(pl.col("apps") > 0))
    res["metro_share_areas"] = dict(s.filter(pl.col("tech_level") == "area").select("tech_code", "metro_share").rows())
    if how == "fractional":
        nm = (_long_rows(apps, geo).filter(pl.col("cbsa_type").fill_null("") != "Metropolitan")
              .group_by("tech_level", "tech_code").agg(nonmetro=pl.col("weight").sum()))
        s = s.join(nm, on=["tech_level", "tech_code"], how="left").with_columns(
            total=pl.col("metro_share") + pl.col("nonmetro").fill_null(0) / pl.col("apps"))
        print(f"(a) share_us summed over metros: max {s['metro_share'].max():.4f} (<= 1); metros + non-metro: "
              f"min {s['total'].min():.6f}, max {s['total'].max():.6f} (= 1)")
        assert s["metro_share"].max() <= 1 + 1e-9 and (s["total"] - 1).abs().max() < 1e-9
    else:
        # whole counting: an application counts in every metro of its inventors, so the sum can pass 100%
        print("(a) whole counting: sum of metro US shares per invention area (can be above 100%): " +
              ", ".join(f"{k} {100 * v:.1f}%" for k, v in sorted(res["metro_share_areas"].items())))
        ints = m.select((pl.col("apps") - pl.col("apps").round()).abs().max()).item()
        print(f"    all counts are integers: max distance to an integer {ints:.1e}")
        assert ints < 1e-9
    assert (us.filter(pl.col("apps") > 0)["lq"] - 1).abs().max() < 1e-9
    print(f"(b) LQ of the US row = 1 for every technology: OK")
    # (c) LQ by hand for 3 random non-zero cells
    us_all = units["weight"].sum()
    random.seed(3)
    cand = met.filter(pl.col("apps") > 0, pl.col("tech_level") == "area")
    hand = []
    for i in random.sample(range(cand.height), 3):
        r = cand.row(i, named=True)
        ids = apps.filter(pl.col("area_code") == r["tech_code"]).select("pgpub_id")
        cell = places.filter(pl.col("cbsa_code") == r["cbsa_code"]).join(ids, on="pgpub_id")["weight"].sum()
        mt = places.filter(pl.col("cbsa_code") == r["cbsa_code"])["weight"].sum()
        ust = units.join(ids, on="pgpub_id")["weight"].sum()
        lq = (cell / mt) / (ust / us_all)
        hand.append((r["cbsa_title"], r["tech_code"], round(cell, 3), round(lq, 4), round(r["lq"], 4)))
        assert abs(lq - r["lq"]) < 1e-9
    print("(c) LQ recomputed by hand (metro, invention area, apps, LQ by hand, LQ in parquet):")
    for h in hand:
        print("    ", h)
    res["lq_hand"] = hand
    # (d) top 10 vs recent_window_top10.csv
    ref = pl.read_csv(config.ROOT / "outputs" / "recent_window_top10.csv", infer_schema_length=0).filter(
        pl.col("comparison") == "rolling_12m", pl.col("period") == "2024-05..2025-04")
    res["top10"] = {}
    for f, rf in [("A1", "robotics_automation"), ("A3", "semiconductor_fab_v3")]:
        # same basis as the reference: rank among all metros by share (the reference had no 20-app floor)
        t = met.filter(pl.col("tech_level") == "area", pl.col("tech_code") == f).sort("share_us", descending=True).head(10)
        r = ref.filter(pl.col("field") == rf).sort(pl.col("rank").cast(pl.Int32))
        common = len(set(t["cbsa_code"]) & set(r["cbsa_code"]))
        print(f"(d) {f} top 10 by US share vs {rf}: {common} of 10 in common (expect >= 7)")
        side = pl.DataFrame({"rank": list(range(1, 11)), f: [f"{a} ({100 * b:.1f}%, {c:.0f})" for a, b, c in
                                                             t.select("cbsa_title", "share_us", "apps").rows()],
                             rf: [f"{a} ({float(b):.1f}%)" for a, b in r.select("cbsa_title", "share_pct").rows()]})
        with pl.Config(tbl_rows=12, fmt_str_lengths=60, tbl_width_chars=200):
            print(side)
        res["top10"][f] = (common, side)
    sj = met.filter(pl.col("tech_code") == "A1").sort("share_us", descending=True).head(3)["cbsa_title"].to_list()
    print(f"    San Jose in the top 3 of A1: {any(x.startswith('San Jose') for x in sj)} ({sj})")
    res["sj_top3"] = any(x.startswith("San Jose") for x in sj)
    a1 = apps.filter(pl.col("area_code") == "A1")
    print(f"    robotics applications without a type: {a1['robot_type'].is_null().sum()} of {a1.height}")
    rt = (met.filter(pl.col("tech_level") == "robot_type").group_by("cbsa_code").agg(types=pl.col("apps").sum())
          .join(met.filter(pl.col("tech_code") == "A1").select("cbsa_code", a1="apps"), on="cbsa_code"))
    diff = (rt["types"] - rt["a1"]).abs().max()
    print(f"    robotics by type adds up to each metro's robotics total: max difference {diff:.2e} over {rt.height} metros")
    assert diff < 1e-9 and a1["robot_type"].is_null().sum() == 0
    n_a1 = met.filter(pl.col("tech_code") == "A1", ~pl.col("small")).height
    print(f"    A1 metros with {config.PRODTECH_MIN_APPS}+ applications ({how} counting): {n_a1}")
    res["a1_metros"] = n_a1
    res.update(checks_concentration(o))
    return res


def checks_concentration(o=None):
    """Round 4: cells per 'who drives it' label and invention area, examples, Omaha in robotics."""
    o = o if o is not None else pl.read_parquet(ORGS)
    cells = o.unique(["cbsa_code", "area_code"]).filter(pl.col("concentration").is_not_null())
    t = (cells.group_by("area_code").agg(*[(pl.col("concentration") == k).sum().alias(k) for k in ("one", "two", "many")])
         .sort("area_code"))
    t = pl.concat([t, t.select(pl.lit("all").alias("area_code"), pl.col("one").sum(), pl.col("two").sum(),
                               pl.col("many").sum())])
    print("(e) who drives it: metro x invention area cells (20+ applications) per label")
    with pl.Config(tbl_rows=10):
        print(t)
    top = o.filter(pl.col("rank") == 1).select("cbsa_title", "area_code", "cell_apps", "concentration", "org",
                                               "top1_share", "second_share", "top2_share")
    ex = {}
    for k in ("one", "two", "many"):
        e = top.filter(pl.col("concentration") == k).sort("cell_apps", descending=True).head(5)
        ex[k] = e
        print(f"    examples, {k}:")
        with pl.Config(tbl_rows=6, fmt_str_lengths=40, tbl_width_chars=200):
            print(e)
    omaha = top.filter(pl.col("area_code") == "A1", pl.col("cbsa_title").str.starts_with("Omaha"))
    print(f"    Omaha in robotics: {omaha.rows(named=True)}")
    return dict(concentration=t, concentration_examples=ex, omaha=omaha)


def main():
    refresh_weekly_if_needed()
    apps = build_apps()
    geo = build_geo(apps)
    checks_apps(apps, geo)
    checks_robotics(apps, geo)
    print(f"counting rule: {counting()} (config.PRODTECH_COUNTING)")
    compare_counting()
    build_metrics()
    build_orgs()
    checks_metrics()


if __name__ == "__main__":
    main()
