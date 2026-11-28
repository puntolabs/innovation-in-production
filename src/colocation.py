"""Co-location: is a technology invented where it is made? (U6, release sprint step 5c)

    python3 -m src.colocation

Joins, per region x subcategory in the crosswalk (config.CROSSWALK_VERSION; config.COLOCATION_EXCLUDE left out):
  patents     data/app/metrics_<level>.parquet, main code, filing years config.COLOCATION_PATENT_YEARS pooled
  production  data/app/production_<level>.parquet, establishments pooled over config.PRODUCTION_POOL
and computes share of US, LQ, and a typology per region:
  integrated                 patent LQ > 1 and production LQ > 1
  invents more than it makes patent LQ > 1 only
  makes more than it invents production LQ > 1 only
  neither
Per subcategory: overlap index = sum over regions of min(share_patents, share_production) (0 = different places,
1 = the same places) and the Spearman rank correlation of the two shares across regions.

Caveats: patents are located by where inventors live, plants by establishment address; CBP does not publish small
cells, so a missing production value means "not published", treated here as zero; the industry crosswalk is a draft;
co-location is descriptive. State and metro level only.

Writes data/app/colocation_<level>.parquet and data/app/colocation_summary.parquet.
"""
import polars as pl

from src import config
from src.production import crosswalk

APP_DIR = config.ROOT / "data" / "app"
TYPES = ["integrated", "invents more than it makes", "makes more than it invents", "neither"]
MIN_PATENTS = 20        # typology only for regions with enough patents or production to say something
MIN_ESTAB = 3


def _patents(level, subs):
    y0, y1 = config.COLOCATION_PATENT_YEARS
    m = pl.read_parquet(APP_DIR / f"metrics_{level}.parquet").filter(
        pl.col("year").is_between(y0, y1), pl.col("counting") == "main")
    region_tot = (m.select("region_id", "year", "region_total").unique(["region_id", "year"])
                  .group_by("region_id").agg(region_total=pl.col("region_total").sum()))
    us_total = region_tot["region_total"].sum()
    p = (m.filter(pl.col("tech_level") == "subcategory", pl.col("tech_code").is_in(subs))
         .group_by("region_id", subcategory_code="tech_code").agg(patents=pl.col("patents").sum())
         .join(region_tot, on="region_id")
         .with_columns(us_tech=pl.col("patents").sum().over("subcategory_code"))
         .with_columns(share_patents=pl.col("patents") / pl.col("us_tech"),
                       lq_patents=(pl.col("patents") / pl.col("region_total")) / (pl.col("us_tech") / us_total))
         .select("region_id", "subcategory_code", "patents", "share_patents", "lq_patents"))
    names = m.select("region_id", "region_name").unique("region_id")
    return p, names


def _spearman(a, b):
    """Spearman rank correlation of two numeric Series (average ranks for ties)."""
    ra, rb = a.rank("average"), b.rank("average")
    return pl.DataFrame({"a": ra, "b": rb}).select(pl.corr("a", "b")).item()


def build(level):
    subs = sorted(crosswalk()["subcategory_code"].unique().to_list())
    pat, names = _patents(level, subs)
    prod = (pl.read_parquet(APP_DIR / f"production_{level}.parquet")
            .filter(pl.col("estab_pool").is_not_null())
            .unique(["region_id", "subcategory_code"])
            .select("region_id", "subcategory_code", establishments="estab_pool", share_production="share_estab",
                    lq_production="lq_estab"))
    keys = ["region_id", "subcategory_code"]
    df = (pat.join(prod, on=keys, how="full", coalesce=True)
          .with_columns(pl.col("patents", "share_patents", "lq_patents", "establishments", "share_production",
                               "lq_production").fill_null(0))
          .join(names, on="region_id", how="left"))
    # regions that only exist on the production side (e.g. CBP-only metros) keep their CBP name
    prod_names = (pl.read_parquet(APP_DIR / f"production_{level}.parquet").select("region_id", cbp_name="region_name")
                  .unique("region_id"))
    df = (df.join(prod_names, on="region_id", how="left")
          .with_columns(region_name=pl.coalesce("region_name", "cbp_name")).drop("cbp_name"))
    p_hi, m_hi = pl.col("lq_patents") > 1, pl.col("lq_production") > 1
    df = df.with_columns(
        typology=pl.when(p_hi & m_hi).then(pl.lit(TYPES[0])).when(p_hi).then(pl.lit(TYPES[1]))
        .when(m_hi).then(pl.lit(TYPES[2])).otherwise(pl.lit(TYPES[3])),
        small=(pl.col("patents") < MIN_PATENTS) & (pl.col("establishments") < MIN_ESTAB),
        gap_pts=100 * (pl.col("share_patents") - pl.col("share_production")),
        level=pl.lit(level))
    df.write_parquet(APP_DIR / f"colocation_{level}.parquet")

    rows = []
    for sub in subs:
        d = df.filter(pl.col("subcategory_code") == sub)
        counts = d.filter(~pl.col("small")).group_by("typology").len()
        c = dict(counts.rows())
        rows.append({"level": level, "subcategory_code": sub,
                     "overlap_index": float(d.select(pl.min_horizontal("share_patents", "share_production").sum()).item()),
                     "spearman": _spearman(d["share_patents"], d["share_production"]),
                     "n_regions": d.height, "patents": float(d["patents"].sum()),
                     "establishments": float(d["establishments"].sum()),
                     **{f"n_{t.replace(' ', '_')}": int(c.get(t, 0)) for t in TYPES}})
    summ = pl.DataFrame(rows)
    print(f"colocation_{level}: {df.height:,} rows; overlap index by subcategory: "
          + ", ".join(f"{s} {o:.2f}" for s, o in summ.select("subcategory_code", "overlap_index").rows()))
    return df, summ


def build_all():
    summaries = [build(lv)[1] for lv in config.PRODUCTION_LEVELS]
    s = pl.concat(summaries)
    s.write_parquet(APP_DIR / "colocation_summary.parquet")
    return s


if __name__ == "__main__":
    print(build_all())
