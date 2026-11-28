"""Step 4: aggregate to region x tech_group x year and save."""
import polars as pl

from src.config import PROCESSED_DIR

# Columns that identify a region at each level.
LEVELS = {
    "state":  ["state", "state_fips"],
    "county": ["county_fips5", "county", "state"],
    "cbsa":   ["cbsa_code", "cbsa_title", "cbsa_type"],
}


def aggregate(patents, tech, locations, assignees, level, top_n=3):
    """US regions only. Output columns:
    <region cols>, tech_group, year,
    patent_count        fractional count (a patent's weight split across its places)
    patent_count_whole  patents with at least one inventor/assignee in the region
    n_unique_assignees  distinct assignees on those patents
    top_assignees       top N assignees by fractional count, e.g. "Tesla (12.5); GM (8.0)"
    """
    region = LEVELS[level]
    cell = region + ["tech_group", "year"]

    # One row per (region, tech group, year, patent) with the region's share of that patent.
    per_patent = (
        locations
        .filter(pl.col("country") == "US", pl.col(region[0]).is_not_null())
        .join(tech, on="patent_id")
        .join(patents.select("patent_id", "year"), on="patent_id")
        .group_by(cell + ["patent_id"])
        .agg(pl.col("weight").sum())
    )

    counts = per_patent.group_by(cell).agg(
        patent_count=pl.col("weight").sum(),
        patent_count_whole=pl.col("patent_id").n_unique(),
    )

    with_assignees = per_patent.join(assignees, on="patent_id")
    n_assignees = with_assignees.group_by(cell).agg(n_unique_assignees=pl.col("assignee_id").n_unique())
    top = (
        with_assignees
        .group_by(cell + ["assignee_name"]).agg(pl.col("weight").sum())
        .with_columns(label=pl.format("{} ({})", "assignee_name", pl.col("weight").round(1)))
        .group_by(cell)
        .agg(top_assignees=pl.col("label").sort_by("weight", descending=True).head(top_n).str.join("; "))
    )

    return (
        counts
        .join(n_assignees, on=cell, how="left", nulls_equal=True)
        .join(top, on=cell, how="left", nulls_equal=True)
        .with_columns(pl.col("n_unique_assignees").fill_null(0))
        .sort(["tech_group", "year", "patent_count"], descending=[False, False, True])
        .collect()
    )


def save(df, name):
    """Write data/processed/<name>.parquet and .csv."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    df.write_parquet(PROCESSED_DIR / f"{name}.parquet")
    df.write_csv(PROCESSED_DIR / f"{name}.csv")
    print(f"saved {name}: {df.height:,} rows")
