"""Taxonomy coverage: does every patent land in a subcategory, and how big is each one?

Used by notebooks/03_taxonomy_coverage.ipynb. Reads the warehouse (main-code and fractional
assignment, exactly as the app uses them) and, for code-level detail, the raw CPC table one
grant year at a time (the full CPC table is ~60M rows).
"""
import polars as pl

from src import config
from src.load import scan
from src.taxonomy import assign_groups
from src.warehouse import read


def subclass_stats_year(year):
    """One grant year, one row per CPC subclass (section Y dropped, as in the warehouse):
    code_rows, unmapped_code_rows, patents_any (patents with >=1 code in the subclass),
    patents_main (patents whose main code is in the subclass), patents_main_unmapped."""
    pats = read("patents").filter(pl.col("grant_year") == year).select("patent_id", "main_subclass", "subcategory_code")
    cpc = (scan("g_cpc_current").join(pats.select("patent_id"), on="patent_id", how="semi")
           .filter(~pl.col("cpc_subclass").str.starts_with("Y"))
           .select("patent_id", "cpc_subclass", "cpc_group")
           .collect(engine="streaming"))
    groups = assign_groups(cpc.select("cpc_group").unique())
    cpc = cpc.join(groups, on="cpc_group", how="left")
    codes = cpc.group_by("cpc_subclass").agg(
        code_rows=pl.len(),
        unmapped_code_rows=pl.col("subcategory_code").is_null().sum(),
        patents_any=pl.col("patent_id").n_unique())
    main = (pats.collect().group_by(cpc_subclass="main_subclass")
            .agg(patents_main=pl.len(), patents_main_unmapped=pl.col("subcategory_code").is_null().sum()))
    return (codes.join(main, on="cpc_subclass", how="full", coalesce=True)
            .with_columns(pl.col(c).fill_null(0).cast(pl.Int64) for c in
                          ["code_rows", "unmapped_code_rows", "patents_any", "patents_main", "patents_main_unmapped"])
            .with_columns(grant_year=pl.lit(year, dtype=pl.Int32)))


def subclass_stats(years=config.WAREHOUSE_GRANT_YEARS, verbose=True):
    """subclass_stats_year for every year, stacked."""
    out = []
    for y in years:
        out.append(subclass_stats_year(y))
        if verbose:
            print(y, "done")
    return pl.concat(out)


def unmapped_main_by_year():
    """Per grant year: patents, patents whose main code has no subcategory, share."""
    return (read("patents").group_by("grant_year")
            .agg(patents=pl.len(), unmapped_main=pl.col("subcategory_code").is_null().sum(),
                 no_cpc=pl.col("main_subclass").is_null().sum())
            .with_columns(share_unmapped=pl.col("unmapped_main") / pl.col("patents"))
            .sort("grant_year").collect(engine="streaming"))


def subcategory_counts():
    """Patents per subcategory x grant year under the main-code rule and the fractional rule."""
    main = (read("patents").filter(pl.col("subcategory_code").is_not_null())
            .group_by("grant_year", "subcategory_code")
            .agg(main=pl.len().cast(pl.Float64), main_us=pl.col("has_us_inventor").sum().cast(pl.Float64)))
    years = read("patents").select("patent_id", "grant_year")
    frac = (read("tech_frac").join(years, on="patent_id")
            .group_by("grant_year", "subcategory_code").agg(fractional=pl.col("weight").sum()))
    return (main.join(frac, on=["grant_year", "subcategory_code"], how="full", coalesce=True)
            .with_columns(pl.col("main", "main_us", "fractional").fill_null(0))
            .with_columns(share_main=pl.col("main") / pl.col("main").sum().over("grant_year"),
                          share_fractional=pl.col("fractional") / pl.col("fractional").sum().over("grant_year"))
            .sort("grant_year", "subcategory_code").collect(engine="streaming"))
