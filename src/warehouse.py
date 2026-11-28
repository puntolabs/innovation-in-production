"""Patent-level warehouse: one tidy fact table per concept, partitioned by grant year.

    python3 -m src.warehouse                 # grant years in config.WAREHOUSE_GRANT_YEARS
    python3 -m src.warehouse --year 2023     # one grant year (fast test)

Writes data/warehouse/<table>/grant_year=<YYYY>.parquet for:
  patents        1 row / patent: dates, filing_year, main CPC, subcategory + TCCC field (main-code rule),
                 mfg_flag (main code) and mfg_intensity (all codes, Yes=1 Partial=.5 No=0)
  tech_frac      patent x subcategory with fractional weight over all non-Y, mapped CPC subclasses
  cet_cpc        patent x CET tag from CPC rules (any code; multi-label)
  geo            patent x US inventor location, weight = 1/total inventors (foreign share dropped)
  assignees      patent x assignee
Everything downstream (metrics, app, classifier) reads these tables, never the raw files.
"""
import argparse

import polars as pl

from src import config
from src.geography import load_locations
from src.load import scan
from src.taxonomy import MFG_SCORE, assign_groups, assign_mfg, assign_tccc, cet_tags_for_groups

WAREHOUSE = config.ROOT / "data" / "warehouse"
TABLE_NAMES = ["patents", "tech_frac", "cet_cpc", "geo", "assignees"]


def _filing_dates():
    """patent_id -> filing_date from g_application (null table if not downloaded yet)."""
    path = config.INTERIM_DIR / "g_application.parquet"
    if not path.exists():
        print("  g_application not found -> filing_year falls back to null (use grant_year)")
        return None
    return (pl.scan_parquet(path).select("patent_id", pl.col("filing_date").str.to_date(strict=False))
            .group_by("patent_id").agg(pl.col("filing_date").min()))


def build_year(year):
    pats = (scan("g_patent")
            .filter(pl.col("patent_type").is_in(config.PATENT_TYPES),
                    pl.col("patent_date").str.starts_with(str(year)),
                    pl.col("withdrawn").fill_null("0") != "1")
            .select("patent_id", grant_date=pl.col("patent_date").str.to_date(strict=False), title="patent_title"))
    ids = pats.select("patent_id")

    # --- CPC: drop Y section; main = lowest remaining sequence -----------------------------
    cpc = (scan("g_cpc_current").join(ids, on="patent_id", how="semi")
           .filter(~pl.col("cpc_subclass").str.starts_with("Y"))
           .select("patent_id", pl.col("cpc_sequence").cast(pl.Int32), "cpc_type", "cpc_subclass", "cpc_group")
           .collect(engine="streaming"))
    ug = cpc.select("cpc_group").unique()
    groups = (assign_groups(ug).join(assign_mfg(ug), on="cpc_group").join(assign_tccc(ug), on="cpc_group"))
    cpc = cpc.join(groups, on="cpc_group", how="left")
    main = (cpc.filter(pl.col("cpc_sequence") == pl.col("cpc_sequence").min().over("patent_id"))
            .unique("patent_id")
            .select("patent_id", main_cpc_group="cpc_group", main_subclass="cpc_subclass",
                    subcategory_code="subcategory_code", mfg_flag="mfg_flag",
                    tccc_field_no=pl.col("tccc_field_no").cast(pl.Int32)))
    # manufacturing intensity: mean flag score over all the patent's (non-Y, flagged) codes; Yes=1, Partial=.5, No=0
    intensity = (cpc.with_columns(s=pl.col("mfg_flag").replace_strict(MFG_SCORE, default=None, return_dtype=pl.Float64))
                 .group_by("patent_id").agg(mfg_intensity=pl.col("s").mean()))

    # fractional: equal weight per distinct mapped subcategory among all codes (indexing codes are unmapped)
    tech_frac = (cpc.filter(pl.col("subcategory_code").is_not_null())
                 .select("patent_id", "subcategory_code").unique()
                 .with_columns(weight=1 / pl.len().over("patent_id")))
    cet = cet_tags_for_groups(cpc.select("cpc_group").unique()).join(
        cpc.select("patent_id", "cpc_group"), on="cpc_group").select("patent_id", "cet_tag").unique()

    # --- geography: inventors, fractional; keep US rows only ---------------------------------
    inv = (scan("g_inventor_disambiguated").join(ids, on="patent_id", how="semi")
           .select("patent_id", "location_id").with_columns(weight=1 / pl.len().over("patent_id"))
           .join(load_locations(), on="location_id", how="left"))
    inv = inv.collect(engine="streaming")
    n_inv = inv.group_by("patent_id").agg(n_inventors=pl.len(),
                                          us_share=pl.col("weight").filter(pl.col("country") == "US").sum())
    geo = (inv.filter(pl.col("country") == "US")
           .group_by("patent_id", "state", "state_fips", "county_fips5", "county", "cbsa_code", "cbsa_title", "cbsa_type")
           .agg(pl.col("weight").sum()))

    assignees = (scan("g_assignee_disambiguated").join(ids, on="patent_id", how="semi")
                 .select("patent_id", "assignee_id", "assignee_type",
                         assignee_name=pl.coalesce("disambig_assignee_organization",
                                                   "disambig_assignee_individual_name_last"))
                 .with_columns(weight=1 / pl.len().over("patent_id"))
                 .collect(engine="streaming"))

    # --- patents fact table ------------------------------------------------------------------
    patents = (pats.collect().join(main, on="patent_id", how="left").join(intensity, on="patent_id", how="left")
               .join(n_inv, on="patent_id", how="left"))
    fd = _filing_dates()
    if fd is not None:
        patents = patents.join(fd.join(ids, on="patent_id", how="semi").collect(), on="patent_id", how="left")
    else:
        patents = patents.with_columns(filing_date=pl.lit(None, dtype=pl.Date))
    patents = patents.with_columns(grant_year=pl.col("grant_date").dt.year().cast(pl.Int32),
                                   filing_year=pl.col("filing_date").dt.year().cast(pl.Int32),
                                   category_code=pl.col("subcategory_code").str.split(".").list.first().cast(pl.Int32),
                                   has_us_inventor=pl.col("us_share").fill_null(0) > 0)
    out = {"patents": patents, "tech_frac": tech_frac, "cet_cpc": cet, "geo": geo, "assignees": assignees}
    for name, df in out.items():
        d = WAREHOUSE / name
        d.mkdir(parents=True, exist_ok=True)
        df.write_parquet(d / f"grant_year={year}.parquet")
    print(f"{year}: {patents.height:,} patents | {patents['has_us_inventor'].sum():,} with US inventor | "
          f"unmapped main code: {patents['subcategory_code'].null_count()} | no mfg flag: {patents['mfg_flag'].null_count()} | filing date null: "
          f"{patents['filing_date'].null_count():,}")
    return out


def read(name):
    """Lazy scan of one warehouse table across all built grant years."""
    return pl.scan_parquet(WAREHOUSE / name / "*.parquet")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int)
    a = ap.parse_args()
    for y in ([a.year] if a.year else list(config.WAREHOUSE_GRANT_YEARS)):
        build_year(y)
