"""Region x technology x year tables for the app, from the warehouse.

    python3 -m src.metrics                         # all levels, filing-year basis (grant-year fallback)
    python3 -m src.metrics --basis grant           # grant-year basis

Output: data/app/metrics_<level>.parquet with one row per region x tech x year x counting:
  level            state | county | cbsa
  region_id/name
  tech_level       category | subcategory | cet
  tech_code/name
  counting         main (main CPC code) | fractional (all codes); cet rows use 'any'
  year, year_basis, incomplete (filing years still filling up because of grant lag)
  patents          fractional-inventor count
  share_region     patents / region's total (all tech)            -> regional profile
  share_us         patents / US total in that tech                -> map
  lq               share_region / (US tech total / US total)      -> specialization
  mfg_yes/partial  patents whose main CPC code is flagged Yes / Partial (provisional TCCC-based flag)
  mfg_weighted     patents weighted by manufacturing intensity (share of all codes flagged, Yes=1 Partial=.5)
"""
import argparse

import polars as pl

from src import config
from src.taxonomy import subcategories
from src.warehouse import read

APP_DIR = config.ROOT / "data" / "app"
LEVELS = {"state": ("state_fips", "state"), "county": ("county_fips5", "county"), "cbsa": ("cbsa_code", "cbsa_title")}
CET_NAMES = {"ai": "Artificial intelligence", "quantum": "Quantum", "cybersecurity": "Cybersecurity",
             "autonomous_uxs": "Autonomous & uncrewed systems", "hmi_xr": "Human-machine interfaces / XR",
             "directed_energy": "Directed energy", "hypersonics": "Hypersonics", "pnt": "Positioning, navigation & timing",
             "advanced_computing": "Advanced computing", "space": "Space technologies", "gas_turbines": "Gas turbines",
             "generative_ai": "Generative AI"}


def patent_base(basis="filing"):
    """patents with the analysis year. Filing year if available, else grant year."""
    p = read("patents")
    has_filing = p.select(pl.col("filing_year").is_not_null().any()).collect().item()
    if basis == "filing" and not has_filing:
        print("No filing dates yet (download g_application) -> using grant year")
        basis = "grant"
    col = "filing_year" if basis == "filing" else "grant_year"
    years = config.FILING_YEARS if basis == "filing" else config.WAREHOUSE_GRANT_YEARS
    p = p.with_columns(year=pl.col(col)).filter(pl.col("year").is_in(list(years)))
    return p, basis


def tech_weights(patents, counting):
    """patent_id, tech_level, tech_code, tech_weight for every counting scheme requested."""
    subs = subcategories()
    if counting == "main":
        sub = patents.select("patent_id", tech_code="subcategory_code").with_columns(tech_weight=pl.lit(1.0))
    else:
        sub = read("tech_frac").join(patents.select("patent_id"), on="patent_id", how="semi").select(
            "patent_id", tech_code="subcategory_code", tech_weight="weight")
    cat = (sub.join(subs.lazy().select(tech_code="subcategory_code", cat="category_code"), on="tech_code")
           .group_by("patent_id", "cat").agg(pl.col("tech_weight").sum())
           .select("patent_id", tech_code=pl.col("cat").cast(pl.String), tech_weight="tech_weight"))
    return pl.concat([sub.with_columns(tech_level=pl.lit("subcategory")),
                      cat.with_columns(tech_level=pl.lit("category"))], how="diagonal")


def cet_weights(patents):
    """CET tags: CPC rules, plus the text classifier output if present (data/warehouse/cet_text)."""
    tags = read("cet_cpc")
    text_dir = config.ROOT / "data" / "warehouse" / "cet_text"
    if text_dir.exists() and any(text_dir.glob("*.parquet")):
        text = read("cet_text").filter(pl.col("predicted")).select("patent_id", "cet_tag")
        tags = pl.concat([tags, text]).unique()
    return (tags.join(patents.select("patent_id"), on="patent_id", how="semi")
            .select("patent_id", tech_code="cet_tag").with_columns(tech_weight=pl.lit(1.0), tech_level=pl.lit("cet")))


def build(level, basis="filing"):
    rid, rname = LEVELS[level]
    patents, basis = patent_base(basis)
    geo = read("geo").filter(pl.col(rid).is_not_null()).select("patent_id", region_id=rid, region_name=rname,
                                                                state_abbr="state", geo_weight="weight")
    flags = patents.select("patent_id", "year", "mfg_flag", "mfg_intensity")
    parts = []
    for counting in ["main", "fractional"]:
        tw = tech_weights(patents, counting).with_columns(counting=pl.lit(counting))
        if counting == "main":
            tw = pl.concat([tw, cet_weights(patents).with_columns(counting=pl.lit("any"))], how="diagonal")
        parts.append(tw)
    tw = pl.concat(parts, how="diagonal")

    # cells are keyed by region_id only; names are attached afterwards, one per region (see region_names)
    cells = ["region_id", "tech_level", "tech_code", "counting", "year"]
    df = (geo.join(flags, on="patent_id").join(tw, on="patent_id")
          .with_columns(w=pl.col("geo_weight") * pl.col("tech_weight"))
          .group_by(cells).agg(patents=pl.col("w").sum(),
                               mfg_yes=pl.col("w").filter(pl.col("mfg_flag") == "Yes").sum(),
                               mfg_partial=pl.col("w").filter(pl.col("mfg_flag") == "Partial").sum(),
                               mfg_weighted=(pl.col("w") * pl.col("mfg_intensity").fill_null(0)).sum())
          .collect(engine="streaming"))

    # totals for shares / LQ (all-tech total per region-year = every patent once)
    region_tot = (geo.join(flags, on="patent_id").group_by("region_id", "year")
                  .agg(region_total=pl.col("geo_weight").sum()).collect(engine="streaming"))
    us_tot = region_tot.group_by("year").agg(us_total=pl.col("region_total").sum())
    us_tech = df.group_by("tech_level", "tech_code", "counting", "year").agg(us_tech=pl.col("patents").sum())
    df = (df.join(region_tot, on=["region_id", "year"]).join(us_tot, on="year")
          .join(us_tech, on=["tech_level", "tech_code", "counting", "year"])
          .with_columns(share_region=pl.col("patents") / pl.col("region_total"),
                        share_us=pl.col("patents") / pl.col("us_tech"))
          .with_columns(lq=pl.col("share_region") / (pl.col("us_tech") / pl.col("us_total")))
          .with_columns(level=pl.lit(level), year_basis=pl.lit(basis),
                        incomplete=(pl.lit(basis) == "filing") & (pl.col("year") >= config.INCOMPLETE_FROM)))

    names = pl.concat([
        subcategories().select(tech_code="subcategory_code", tech_name="subcategory"),
        subcategories().select(tech_code=pl.col("category_code").cast(pl.String), tech_name="category").unique(),
        pl.DataFrame({"tech_code": list(CET_NAMES), "tech_name": list(CET_NAMES.values())})])
    df = df.join(names, on="tech_code", how="left").join(region_names(level, geo), on="region_id", how="left")
    APP_DIR.mkdir(parents=True, exist_ok=True)
    df.write_parquet(APP_DIR / f"metrics_{level}.parquet")
    print(f"metrics_{level}: {df.height:,} rows ({basis} year)")
    return df


def region_names(level, geo):
    """One name per region_id. Counties: Census name ('Middlesex County, CT'); PatentsView spells county names
    two ways ('Middlesex' / 'Middlesex County'), which used to split a county into two rows. Fallback for ids
    the Census file lacks: the most common PatentsView spelling plus the state."""
    names = (geo.group_by("region_id").agg(region_name=pl.col("region_name").drop_nulls().mode().first(),
                                           state_abbr=pl.col("state_abbr").drop_nulls().mode().first())
             .collect())
    if level == "county":
        from src.geography import county_names
        names = (names.join(county_names(), on="region_id", how="left")
                 .with_columns(region_name=pl.coalesce("census_name",
                                                       pl.concat_str("region_name", pl.lit(", "), "state_abbr"),
                                                       "region_name")))
    return names.select("region_id", "region_name")


def pooled(level, years, tech_level="subcategory", counting="main", min_patents=20):
    """Pool metrics_<level> over `years`, then compute shares and LQ (never average yearly LQs).
    One row per region x tech with patents, share_region, share_us, lq, rank_count, rank_lq.
    rank_lq only ranks cells with >= min_patents (smaller cells get null, as in the app rankings)."""
    m = pl.read_parquet(APP_DIR / f"metrics_{level}.parquet").filter(
        pl.col("tech_level") == tech_level, pl.col("counting") == counting, pl.col("year").is_in(list(years)))
    cell = m.group_by("region_id", "region_name", "tech_code", "tech_name").agg(pl.col("patents").sum())
    region_tot = (m.select("region_id", "year", "region_total").unique()
                  .group_by("region_id").agg(region_total=pl.col("region_total").sum()))
    us_total = region_tot["region_total"].sum()
    us_tech = cell.group_by("tech_code").agg(us_tech=pl.col("patents").sum())
    return (cell.join(region_tot, on="region_id").join(us_tech, on="tech_code")
            .with_columns(share_region=pl.col("patents") / pl.col("region_total"),
                          share_us=pl.col("patents") / pl.col("us_tech"))
            .with_columns(lq=pl.col("share_region") / (pl.col("us_tech") / us_total))
            .with_columns(rank_count=pl.col("patents").rank("min", descending=True).over("tech_code"),
                          rank_lq=pl.when(pl.col("patents") >= min_patents).then(pl.col("lq"))
                          .rank("min", descending=True).over("tech_code")))



def _pool_window(m, years, count_col):
    """Pool one window of years: sum counts, then shares and LQ (never average yearly LQs).
    m = metrics rows for one level; count_col = 'patents' or 'mfg_yes'.
    Returns region x tech_level x tech_code x counting with patents, share_us, share_region, lq."""
    w = m.filter(pl.col("year").is_between(*years))
    cell = (w.group_by("region_id", "tech_level", "tech_code", "counting")
            .agg(patents=pl.col(count_col).sum()))
    # region totals (all technologies, every patent once) are repeated on each row: take one per region-year
    region_tot = (w.select("region_id", "year", "region_total").unique(["region_id", "year"])
                  .group_by("region_id").agg(region_total=pl.col("region_total").sum()))
    us_total = region_tot["region_total"].sum()
    return (cell.join(region_tot, on="region_id", how="left")
            .with_columns(us_tech=pl.col("patents").sum().over("tech_level", "tech_code", "counting"))
            .with_columns(share_us=pl.col("patents") / pl.col("us_tech"),
                          share_region=pl.col("patents") / pl.col("region_total"))
            .with_columns(lq=pl.col("share_region") / (pl.col("us_tech") / us_total))
            .select("region_id", "tech_level", "tech_code", "counting", "patents", "share_us", "share_region", "lq"))


def build_change(level, windows=None, min_patents=None):
    """Who is gaining ground: compare two pooled windows of filing years (config.CHANGE_WINDOWS).

    Reads data/app/metrics_<level>.parquet, writes data/app/change_<level>.parquet with one row per
    region x tech_level x tech_code x counting:
      patents_before/after, share_us_before/after, share_change_pts (after - before, percentage points),
      share_region_before/after, lq_before/after, lq_change, growth_pct (count growth, %),
      share_change_pts_mfg (same, counting only patents whose main code is flagged manufacturing = Yes),
      small = True when either window has < MIN_PATENTS_CHANGE patents (hide in the app).
    """
    windows = windows or config.CHANGE_WINDOWS
    min_patents = config.MIN_PATENTS_CHANGE if min_patents is None else min_patents
    m = pl.read_parquet(APP_DIR / f"metrics_{level}.parquet")
    keys = ["region_id", "tech_level", "tech_code", "counting"]
    b = _pool_window(m, windows["before"], "patents")
    a = _pool_window(m, windows["after"], "patents")
    df = (b.join(a, on=keys, how="full", coalesce=True, suffix="_after")
          .rename({"patents": "patents_before", "share_us": "share_us_before",
                   "share_region": "share_region_before", "lq": "lq_before"}))
    df = df.with_columns(pl.col("patents_before", "patents_after", "share_us_before", "share_us_after",
                                "share_region_before", "share_region_after").fill_null(0))
    mb = _pool_window(m, windows["before"], "mfg_yes").select(keys + [pl.col("share_us").alias("s_mfg_b")])
    ma = _pool_window(m, windows["after"], "mfg_yes").select(keys + [pl.col("share_us").alias("s_mfg_a")])
    df = (df.join(mb, on=keys, how="left").join(ma, on=keys, how="left")
          .with_columns(share_change_pts=100 * (pl.col("share_us_after") - pl.col("share_us_before")),
                        lq_change=pl.col("lq_after") - pl.col("lq_before"),
                        growth_pct=pl.when(pl.col("patents_before") > 0)
                        .then(100 * (pl.col("patents_after") / pl.col("patents_before") - 1)),
                        share_change_pts_mfg=100 * (pl.col("s_mfg_a").fill_nan(0).fill_null(0)
                                                    - pl.col("s_mfg_b").fill_nan(0).fill_null(0)),
                        small=(pl.col("patents_before") < min_patents) | (pl.col("patents_after") < min_patents))
          .drop("s_mfg_b", "s_mfg_a"))
    names = (m.select("region_id", "region_name").unique("region_id")
             .join(m.select("tech_level", "tech_code", "tech_name").unique(["tech_level", "tech_code"]),
                   how="cross"))
    df = (df.join(names, on=["region_id", "tech_level", "tech_code"], how="left")
          .with_columns(level=pl.lit(level),
                        window_before=pl.lit("{}-{}".format(*windows["before"])),
                        window_after=pl.lit("{}-{}".format(*windows["after"]))))
    df.write_parquet(APP_DIR / f"change_{level}.parquet")
    print(f"change_{level}: {df.height:,} rows ({df['small'].sum():,} small)")
    return df

def _concentration_row(kind, code, name, region_ids, region_names, counts, all_regions, n_points):
    """Concentration of one group's patents across metros.
    counts: patents per region (aligned with region_ids). all_regions: every metro in the level (Lorenz base)."""
    import numpy as np
    order = np.argsort(-counts)
    c, ids = counts[order], [region_names[i] for i in order]
    total = c.sum()
    share = c / total if total > 0 else c * 0
    cum = np.cumsum(share)
    # Lorenz curve: metros sorted from smallest to largest (zeros included), cumulative share of patents
    full = np.zeros(all_regions)
    full[:len(c)] = np.sort(c)[::-1]
    asc = np.sort(full)
    lc = np.cumsum(asc) / total if total > 0 else np.zeros(all_regions)
    xs = [i / n_points for i in range(1, n_points + 1)]
    ys = [float(lc[max(0, int(round(x * all_regions)) - 1)]) for x in xs]
    return {"group_kind": kind, "group_code": code, "group_name": name, "patents": float(total),
            "n_metros": int((c > 0).sum()), "top5_share": float(share[:5].sum()), "top10_share": float(share[:10].sum()),
            "top20_share": float(share[:20].sum()),
            # three tiers for the stacked bars: top 5 metros / next 15 / everywhere else (sum to 1)
            "tier_top5": float(share[:5].sum()), "tier_next15": float(share[5:20].sum()),
            "tier_rest": float(1 - share[:20].sum()) if total > 0 else 0.0,
            "tier_top5_names": ids[:5], "tier_next15_names": ids[5:20],
            "metros_for_50pct": int(np.searchsorted(cum, 0.5 - 1e-12) + 1) if total > 0 else None,
            "hhi": float(((100 * share) ** 2).sum()), "top5_names": ids[:5],
            "lorenz_x": xs, "lorenz_y": ys}


def build_concentration(years=None, level="cbsa"):
    """How concentrated is each technology across metros? (U4 critical technologies, U5 dispersion)

    Reads data/app/metrics_<level>.parquet, pools filing years config.CONCENTRATION_YEARS, and writes
    data/app/concentration.parquet with one row per group:
      group_kind  category | subcategory | cet       every technology (main code; CET = any code)
                  mfg_flag                           main code flagged Yes / Partial / No (provisional flag)
                  comparison                         all (every patent once, main code),
                                                     software_it (subcategories config.SOFTWARE_IT_SUBCATEGORIES)
                                                     vs. manufacturing_yes (flag = Yes)
      patents, n_metros (with any patents), top5_share, top10_share, metros_for_50pct,
      hhi (metro shares in %, squared and summed: 10,000 = one metro), top5_names,
      top20_share and three tiers for stacked bars: tier_top5 (= top5_share), tier_next15 (= top20 - top5),
      tier_rest (= 1 - top20), with tier_top5_names / tier_next15_names,
      lorenz_x / lorenz_y (cumulative share of metros, smallest first, vs. cumulative share of patents),
      n_flag = True when patents < config.MIN_PATENTS_CONCENTRATION (too small to say much).
    Shares are of patents located in metros (patents in rural counties are outside every CBSA).
    """
    import numpy as np
    years = years or config.CONCENTRATION_YEARS
    m = pl.read_parquet(APP_DIR / f"metrics_{level}.parquet").filter(pl.col("year").is_between(*years))
    regions = m.select("region_id", "region_name").unique("region_id").sort("region_id")
    rid = regions["region_id"].to_list()
    rname = dict(zip(rid, regions["region_name"].to_list()))
    n_all = len(rid)

    def counts(frame, col):
        g = frame.group_by("region_id").agg(x=pl.col(col).sum()).filter(pl.col("x") > 0)
        return [rname[r] for r in g["region_id"]], g["x"].to_numpy(), g["region_id"].to_list()

    rows = []
    def add(kind, code, name, frame, col="patents"):
        names_, c, ids_ = counts(frame, col)
        rows.append(_concentration_row(kind, code, name, ids_, names_, c, n_all, config.LORENZ_POINTS))

    techs = m.select("tech_level", "tech_code", "tech_name").unique().sort("tech_level", "tech_code")
    for tl, code, name in techs.iter_rows():
        counting = "any" if tl == "cet" else "main"
        add(tl, code, name, m.filter(pl.col("tech_level") == tl, pl.col("tech_code") == code, pl.col("counting") == counting))
    # manufacturing flag groups: every patent once = category level, main code
    cat = m.filter(pl.col("tech_level") == "category", pl.col("counting") == "main").with_columns(
        mfg_no=pl.col("patents") - pl.col("mfg_yes") - pl.col("mfg_partial"))
    for code, col in [("Yes", "mfg_yes"), ("Partial", "mfg_partial"), ("No", "mfg_no")]:
        add("mfg_flag", code, f"Manufacturing flag = {code}", cat, col)
    sw = m.filter(pl.col("tech_level") == "subcategory", pl.col("counting") == "main",
                  pl.col("tech_code").is_in(config.SOFTWARE_IT_SUBCATEGORIES))
    add("comparison", "software_it", "Software / IT (" + ", ".join(config.SOFTWARE_IT_SUBCATEGORIES) + ")", sw)
    add("comparison", "manufacturing_yes", "Manufacturing (flag = Yes)", cat, "mfg_yes")
    add("comparison", "all", "All patents", cat)

    df = (pl.DataFrame(rows)
          .with_columns(n_flag=pl.col("patents") < config.MIN_PATENTS_CONCENTRATION,
                        level=pl.lit(level), years=pl.lit("{}-{}".format(*years))))
    df.write_parquet(APP_DIR / "concentration.parquet")
    print(f"concentration: {df.height} groups ({df['n_flag'].sum()} flagged small), {level}, filing years {years[0]}-{years[1]}")
    return df

def assignee_kind(name, atype):
    """Polars expression: company | university | government | individual (patterns in src/config.py)."""
    n = name.str.to_lowercase()
    return (pl.when(name.is_null()).then(pl.lit("individual"))
            .when(n.str.contains(config.ASSIGNEE_UNIVERSITY_REGEX)).then(pl.lit("university"))
            .when(atype.is_in(config.ASSIGNEE_GOVERNMENT_TYPES)
                  | (n.str.contains(config.ASSIGNEE_GOVERNMENT_REGEX)
                     & ~n.str.contains(config.ASSIGNEE_COMPANY_SUFFIX_REGEX))).then(pl.lit("government"))
            .when(atype.is_in(config.ASSIGNEE_INDIVIDUAL_TYPES)).then(pl.lit("individual"))
            .otherwise(pl.lit("company")))


NO_ASSIGNEE = "(no assignee: owned by the inventors)"


def build_top_assignees(level, years=None, top_n=None):
    """Who patents here? Top assignees per region x technology (U7, supports U1).

    From warehouse assignees x geo x patents, filing years config.TOP_ASSIGNEE_YEARS pooled, for every
    region x tech_level x tech_code (category / subcategory = main code; cet = any CPC rule).
    Weight = geo weight (inventor share in the region) x assignee weight (1 / number of assignees).
    Patents with no assignee belong to their inventors: counted as kind "individual" under NO_ASSIGNEE.

    Writes data/app/top_assignees_<level>.parquet, the top config.TOP_ASSIGNEE_N assignees per cell:
      region_id, region_name, tech_level, tech_code, rank, assignee_name, assignee_kind, patents, share_of_cell
    and, repeated on each row of the cell, the cell summary:
      cell_patents, share_company, share_university, share_government, share_individual,
      top1_share, top3_share (dependency on a few firms).
    """
    years = years or config.TOP_ASSIGNEE_YEARS
    top_n = top_n or config.TOP_ASSIGNEE_N
    rid = LEVELS[level][0]
    pats = (read("patents").filter(pl.col("filing_year").is_between(*years))
            .select("patent_id", "subcategory_code", category=pl.col("category_code").cast(pl.String)))
    geo = (read("geo").filter(pl.col(rid).is_not_null())
           .select("patent_id", region_id=rid, geo_w="weight").join(pats.select("patent_id"), on="patent_id", how="semi"))
    asg = (read("assignees").select("patent_id", "assignee_name", "assignee_type", asg_w="weight")
           .with_columns(assignee_kind=assignee_kind(pl.col("assignee_name"), pl.col("assignee_type"))))
    base = (geo.join(asg, on="patent_id", how="left")
            .with_columns(w=pl.col("geo_w") * pl.col("asg_w").fill_null(1.0),
                          assignee_name=pl.col("assignee_name").fill_null(NO_ASSIGNEE),
                          assignee_kind=pl.col("assignee_kind").fill_null("individual"))
            .select("patent_id", "region_id", "assignee_name", "assignee_kind", "w"))
    techs = pl.concat([
        pats.select("patent_id", tech_code="subcategory_code").with_columns(tech_level=pl.lit("subcategory")),
        pats.select("patent_id", tech_code="category").with_columns(tech_level=pl.lit("category")),
        read("cet_cpc").join(pats.select("patent_id"), on="patent_id", how="semi")
        .select("patent_id", tech_code="cet_tag").with_columns(tech_level=pl.lit("cet")),
    ]).filter(pl.col("tech_code").is_not_null())
    cell_keys = ["region_id", "tech_level", "tech_code"]
    by_asg = (base.join(techs, on="patent_id")
              .group_by(cell_keys + ["assignee_name", "assignee_kind"]).agg(patents=pl.col("w").sum())
              .collect(engine="streaming"))
    summary = (by_asg.group_by(cell_keys).agg(
        cell_patents=pl.col("patents").sum(),
        **{f"share_{k}": pl.col("patents").filter(pl.col("assignee_kind") == k).sum()
           for k in ["company", "university", "government", "individual"]}))
    ranked = (by_asg.filter(pl.col("assignee_name") != NO_ASSIGNEE)
              .with_columns(rank=pl.col("patents").rank("ordinal", descending=True).over(cell_keys).cast(pl.Int32)))
    top3 = (ranked.filter(pl.col("rank") <= 3).group_by(cell_keys)
            .agg(top1=pl.col("patents").filter(pl.col("rank") == 1).sum(), top3=pl.col("patents").sum()))
    summary = (summary.join(top3, on=cell_keys, how="left")
               .with_columns([(pl.col(f"share_{k}") / pl.col("cell_patents")).alias(f"share_{k}")
                              for k in ["company", "university", "government", "individual"]]
                             + [(pl.col("top1").fill_null(0) / pl.col("cell_patents")).alias("top1_share"),
                                (pl.col("top3").fill_null(0) / pl.col("cell_patents")).alias("top3_share")])
               .drop("top1", "top3"))
    names = pl.read_parquet(APP_DIR / f"metrics_{level}.parquet", columns=["region_id", "region_name"]).unique("region_id")
    out = (ranked.filter(pl.col("rank") <= top_n)
           .join(summary, on=cell_keys, how="left")
           .with_columns(share_of_cell=pl.col("patents") / pl.col("cell_patents"))
           .join(names, on="region_id", how="left")
           .select("region_id", "region_name", "tech_level", "tech_code", "rank", "assignee_name", "assignee_kind",
                   "patents", "share_of_cell", "cell_patents", "share_company", "share_university", "share_government",
                   "share_individual", "top1_share", "top3_share")
           .sort(cell_keys + ["rank"])
           .with_columns(level=pl.lit(level), years=pl.lit("{}-{}".format(*years))))
    out.write_parquet(APP_DIR / f"top_assignees_{level}.parquet")
    print(f"top_assignees_{level}: {out.height:,} rows, {summary.height:,} cells")
    return out


def build_ai_series(years=None):
    """AI-tagged US patents by filing year, split by the patent's main code: hardware = main code flagged
    manufacturing Yes, software = Partial or No (provisional flag). US fractional count (sum of us_share), any CPC
    rule for the AI tag. Also the advanced-computing tag (data center / AI chips) as a total.
    Writes data/app/ai_patents.parquet: filing_year, ai, ai_hardware, ai_software, hardware_share, advanced_computing,
    incomplete."""
    from src import warehouse
    y0, y1 = years or config.AI_SERIES_YEARS
    p = (warehouse.read("patents").select("patent_id", "filing_year", "mfg_flag", "us_share")
         .filter(pl.col("filing_year").is_between(y0, y1), pl.col("us_share") > 0))
    tags = warehouse.read("cet_cpc").filter(pl.col("cet_tag").is_in(["ai", "advanced_computing"])).select("patent_id", "cet_tag").unique()
    d = tags.join(p, on="patent_id").collect(engine="streaming")
    ai = d.filter(pl.col("cet_tag") == "ai")
    out = (ai.group_by("filing_year").agg(
              ai=pl.col("us_share").sum(),
              ai_hardware=pl.col("us_share").filter(pl.col("mfg_flag") == "Yes").sum())
           .with_columns(ai_software=pl.col("ai") - pl.col("ai_hardware"))
           .with_columns(hardware_share=pl.col("ai_hardware") / pl.col("ai"))
           .join(d.filter(pl.col("cet_tag") == "advanced_computing").group_by("filing_year")
                 .agg(advanced_computing=pl.col("us_share").sum()), on="filing_year", how="left")
           .with_columns(incomplete=pl.col("filing_year") >= config.INCOMPLETE_FROM)
           .sort("filing_year"))
    out.write_parquet(APP_DIR / "ai_patents.parquet")
    print(f"ai_patents: filing years {y0}-{y1}, hardware share {out['hardware_share'][0]:.1%} -> "
          f"{out.filter(pl.col('filing_year') == config.CHANGE_WINDOWS['after'][1])['hardware_share'].item():.1%}")
    return out

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--basis", default="filing", choices=["filing", "grant"])
    a = ap.parse_args()
    for lv in LEVELS:
        build(lv, a.basis)
