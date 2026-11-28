"""Published applications (PatentsView pgpubs + 2026 weekly files) with priority dates, and Step 0 completeness.

    python3 -m src.pgpub

Unit = one first publication (kind A1) of a utility application. PatentsView covers publications through
2025-12-25; weekly files (src/weekly.py) are added only for publication dates after that, so nothing is counted twice.

Priority date = earliest of: US filing date, foreign priority claims, PCT filing date, US provisionals, US parent
applications (continuation / CIP / division parents). Claim dates after the US filing date or before 1970 are ignored.

Writes:
  data/processed/apps.parquet          pgpub_id, application_id, filing_date, published_date, priority_date,
                                       priority_source, source ("patentsview" / "weekly")
  outputs/completeness_by_priority_month.csv / .png
"""
import polars as pl

from src import config
from src.load import scan

PROCESSED = config.PROCESSED_DIR
OUT = config.ROOT / "outputs"
PV_LAST_PUB = "2025-12-25"
MIN_CLAIM = "1970-01-01"


def _date(c):
    return pl.col(c).str.to_date(strict=False)


def pv_apps():
    pa = (scan("pg_published_application")
          .filter(pl.col("wipo_kind") == "A1")
          .select("pgpub_id", "application_id", filing_date=_date("filing_date"), published_date=_date("published_date")))
    claims = pl.concat([
        scan("pg_foreign_priority").select("pgpub_id", d=_date("filing_date"), t=pl.lit("foreign")),
        scan("pg_pct_data").filter(pl.col("pct_doc_type") == "pct_application")
        .select("pgpub_id", d=_date("published_or_filed_date"), t=pl.lit("pct")),
        scan("pg_us_rel_doc").filter(pl.col("related_doc_type") == "us-provisional-application")
        .select("pgpub_id", d=_date("related_doc_published_date"), t=pl.lit("us_provisional")),
        scan("pg_us_rel_doc").filter(pl.col("related_doc_kind") == "parent-doc")
        .select("pgpub_id", d=_date("related_doc_published_date"), t=pl.lit("us_parent")),
    ])
    claims = pl.concat([claims, gap_fallback_claims(pa)])
    return _with_priority(pa, claims).with_columns(source=pl.lit("patentsview"))


def gap_fallback_claims(pa):
    """pg_us_rel_doc is empty for some publication weeks (Aug 2017, Jul-Oct 2020, Jan-Mar 2021 in the Q4 2025
    release). For publications in those weeks, take US provisional / parent claims from the GRANTED table
    (g_us_rel_doc via g_application.application_id). Applications never granted stay without these claims."""
    rel = scan("pg_us_rel_doc").select("pgpub_id").unique()
    cov = (pa.filter(pl.col("published_date") >= pl.date(2015, 1, 1))
           .join(rel.with_columns(has=pl.lit(True)), on="pgpub_id", how="left")
           .group_by("published_date").agg(cov=pl.col("has").is_not_null().mean())
           .filter(pl.col("cov") < 0.05).select("published_date"))
    gap = pa.join(cov, on="published_date").select("pgpub_id", "application_id")
    grant = scan("g_application").select("application_id", "patent_id")
    g = scan("g_us_rel_doc").filter((pl.col("related_doc_type") == "us-provisional-application") |
                                    (pl.col("related_doc_kind") == "parent-doc"))
    return (gap.join(grant, on="application_id").join(g, on="patent_id")
            .select("pgpub_id", d=_date("related_doc_published_date"),
                    t=pl.when(pl.col("related_doc_type") == "us-provisional-application")
                    .then(pl.lit("us_provisional")).otherwise(pl.lit("us_parent"))))


def weekly_apps():
    w = (pl.scan_parquet(PROCESSED / "weekly" / "apps.parquet")
         .filter(pl.col("kind") == "A1", pl.col("published_date") > pl.lit(PV_LAST_PUB).str.to_date()))
    # weekly priority was computed in src/weekly.py with the same rule
    src = pl.col("priority_source").str.replace(r"^foreign_.*", "foreign").str.replace("filing_date", "filing")
    return w.select("pgpub_id", "application_id", "filing_date", "published_date", "priority_date",
                    priority_source=src, source=pl.lit("weekly"))


def _with_priority(apps, claims):
    c = (claims.join(apps.select("pgpub_id", "filing_date"), on="pgpub_id")
         .filter(pl.col("d").is_not_null(), pl.col("d") >= pl.lit(MIN_CLAIM).str.to_date(),
                 pl.col("d") <= pl.col("filing_date"))
         .sort("d").group_by("pgpub_id").agg(pl.col("d").first().alias("claim_date"), pl.col("t").first().alias("claim_type")))
    return (apps.join(c, on="pgpub_id", how="left")
            .with_columns(priority_date=pl.min_horizontal("claim_date", "filing_date"),
                          priority_source=pl.when(pl.col("claim_date") < pl.col("filing_date"))
                          .then(pl.col("claim_type")).otherwise(pl.lit("filing")))
            .drop("claim_date", "claim_type"))


def build_apps():
    pv = pv_apps().collect(engine="streaming")
    wk = weekly_apps().collect()
    print(f"  PatentsView A1 publications: {pv.height:,}; weekly A1 after {PV_LAST_PUB}: {wk.height:,}")
    apps = pl.concat([pv.select(wk.columns), wk.with_columns(pl.col("pgpub_id").cast(pl.String))])
    n0 = apps.height
    apps = apps.unique("application_id", keep="first", maintain_order=True)
    print(f"  dedup by application_id: {n0:,} -> {apps.height:,}")
    PROCESSED.mkdir(parents=True, exist_ok=True)
    apps.write_parquet(PROCESSED / "apps.parquet")
    return apps


def us_flag(apps):
    """True if the publication has >=1 US inventor (PatentsView locations; weekly: address country)."""
    loc = scan("pg_location_disambiguated").select("location_id", us=pl.col("disambig_country") == "US")
    pv = (scan("pg_inventor_disambiguated").join(loc, on="location_id", how="left").group_by("pgpub_id")
          .agg(pl.col("us").fill_null(False).any()).filter("us").select("pgpub_id").collect(engine="streaming"))
    wk = (pl.read_parquet(PROCESSED / "weekly" / "inventors.parquet").filter(pl.col("country") == "US")
          .select("pgpub_id").unique())
    ids = pl.concat([pv, wk]).unique()["pgpub_id"]
    return apps.with_columns(us_inventor=pl.col("pgpub_id").is_in(ids.implode()))


def lag_curve(apps):
    """Share of a cohort published within m months of priority (priority years 2017-2019, observed >=6 years)."""
    c = apps.filter(pl.col("priority_date").dt.year().is_between(2017, 2019)).with_columns(
        lag=(pl.col("published_date") - pl.col("priority_date")).dt.total_days() / 30.44)
    rows = []
    for m in range(0, 85):
        rows.append(dict(months=m, all=c.select((pl.col("lag") <= m).mean()).item(),
                         us_inventor=c.filter("us_inventor").select((pl.col("lag") <= m).mean()).item()))
    return pl.DataFrame(rows)


def completeness(apps):
    """Counts by priority month, PatentsView only vs PatentsView + weekly; empirical cut-off."""
    a = apps.filter(pl.col("priority_date") >= pl.date(2015, 1, 1)).with_columns(
        month=pl.col("priority_date").dt.truncate("1mo"))
    us = a.filter("us_inventor").group_by("month").agg(n_us_inventor_pv_plus_weekly=pl.len())
    both = a.group_by("month").agg(n_pv_plus_weekly=pl.len()).join(us, on="month", how="left")
    pv = a.filter(pl.col("source") == "patentsview").group_by("month").agg(n_pv_only=pl.len())
    t = both.join(pv, on="month", how="left").fill_null(0).sort("month")
    # benchmark: same calendar month, mean of 2017-2019 (fully published, pre-COVID)
    base = (t.filter(pl.col("month").dt.year().is_between(2017, 2019))
            .group_by(pl.col("month").dt.month().alias("m"))
            .agg(base=pl.col("n_pv_plus_weekly").mean(), base_us=pl.col("n_us_inventor_pv_plus_weekly").mean()))
    t = (t.with_columns(m=pl.col("month").dt.month()).join(base, on="m").drop("m").sort("month")
         .with_columns(idx_pv_only=pl.col("n_pv_only") / pl.col("base"),
                       idx_pv_plus_weekly=pl.col("n_pv_plus_weekly") / pl.col("base"),
                       idx_us_inventor=pl.col("n_us_inventor_pv_plus_weekly") / pl.col("base_us")))
    return t


def rule_cutoff(last_pub):
    """Last priority month with at least 18 full months of publications after its end."""
    import datetime as dt
    y, m = last_pub.year, last_pub.month - 18
    while m <= 0:
        y, m = y - 1, m + 12
    return dt.date(y, m, 1)


def plot(t, lag, cut_pv, cut_wk):
    import matplotlib.pyplot as plt
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(13, 4.8), gridspec_kw=dict(width_ratios=[1.6, 1]))
    x = t["month"].to_list()
    ax.plot(x, t["idx_pv_plus_weekly"], color="#08519c", lw=2, label="All, PatentsView + 2026 weekly files")
    ax.plot(x, t["idx_us_inventor"], color="#d95f02", lw=1.6, label="With a US inventor, PatentsView + weekly")
    ax.plot(x, t["idx_pv_only"], color="#9ecae1", lw=2, ls="--", label="All, PatentsView only (published to Dec 2025)")
    for c, lab in [(cut_pv, "18-month rule, PatentsView only"), (cut_wk, "18-month rule, with weekly files")]:
        ax.axvline(c, color="0.5", lw=1, ls=":")
        ax.text(c, 1.25, " " + lab, color="0.3", fontsize=7, va="top", rotation=90)
    ax.axhline(1, color="0.7", lw=0.8)
    ax.axhline(0.9, color="0.7", lw=0.8, ls="--")
    ax.set_ylim(0, 1.3)
    ax.set_xlabel("Priority month (earliest claimed filing date)")
    ax.set_ylabel("Published applications\n(same month in 2017-19 = 1)")
    ax.set_title("Applications published so far, by priority month", fontsize=11)
    ax.legend(frameon=False, fontsize=7.5, loc="lower left")
    ax2.plot(lag["months"], lag["all"], color="#08519c", lw=2, label="All")
    ax2.plot(lag["months"], lag["us_inventor"], color="#d95f02", lw=1.6, label="With a US inventor")
    ax2.axvline(18, color="0.5", lw=1, ls=":")
    ax2.set_xlabel("Months from priority date to publication")
    ax2.set_ylabel("Share of cohort published")
    ax2.set_title("How long publication takes (priority years 2017-19)", fontsize=11)
    ax2.set_ylim(0, 1)
    ax2.legend(frameon=False, fontsize=8, loc="lower right")
    for a_ in (ax, ax2):
        for s_ in ("top", "right"):
            a_.spines[s_].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "completeness_by_priority_month.png", dpi=150)
    plt.close(fig)


def main():
    OUT.mkdir(exist_ok=True)
    apps = build_apps()
    print(apps.group_by("source").agg(pl.len(), pub_max=pl.col("published_date").max()))
    differs = apps.select((pl.col("priority_date") < pl.col("filing_date")).mean()).item()
    print(f"  priority date differs from filing date: {differs:.1%}")
    print(apps.group_by("priority_source").agg(pl.len()).sort("len", descending=True))
    apps = us_flag(apps)
    apps.write_parquet(PROCESSED / "apps.parquet")
    t = completeness(apps)
    lag = lag_curve(apps)
    lag.write_csv(OUT / "publication_lag_curve.csv")
    t.write_csv(OUT / "completeness_by_priority_month.csv")
    last_pv = apps.filter(pl.col("source") == "patentsview")["published_date"].max()
    last_wk = apps["published_date"].max()
    cut_pv, cut_wk = rule_cutoff(last_pv), rule_cutoff(last_wk)
    print(f"  18-month rule cut-off: PatentsView only {cut_pv}, with weekly {cut_wk}")
    plot(t, lag, cut_pv, cut_wk)
    return t


if __name__ == "__main__":
    main()
