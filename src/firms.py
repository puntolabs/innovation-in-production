"""Which organizations drive a metro's change in a field? (published applications, 19-month window)

    python3 -m src.firms

Organizations = non-inventor applicants: PatentsView pg_applicant_not_disambiguated (91-95% of publications have one)
and the weekly files' <us-applicants> (95%). Names are normalised (upper case, punctuation and legal suffixes
removed) but not disambiguated. Each application's metro weight (its inventors' fractional share in the metro) is
split equally over its applicant organizations; applications without one go to "(no organization listed)".
Writes outputs/firms_<field>_<metro>.csv.
"""
import polars as pl

from src import config
from src import stability_apps as sa
from src.geography import load_cbsa
from src.load import scan

OUT = config.ROOT / "outputs"
SUFFIX = r"\s+(INC|INCORPORATED|LLC|L L C|CORP|CORPORATION|LTD|LIMITED|CO|COMPANY|GMBH|AG|PBC|LP|PLC|SA|BV)$"


def norm(c):
    e = pl.col(c).str.to_uppercase().str.replace_all(r"[.,&;']", " ").str.replace_all(r"\s+", " ").str.strip_chars()
    for _ in range(2):  # "FOO CO LTD" -> "FOO"
        e = e.str.replace(SUFFIX, "").str.strip_chars()
    return e


def app_orgs():
    pv = (scan("pg_applicant_not_disambiguated").filter(pl.col("raw_applicant_organization").is_not_null())
          .select("pgpub_id", org=norm("raw_applicant_organization")))
    wk = (pl.scan_parquet(sa.PROCESSED / "weekly" / "orgs.parquet").filter(pl.col("role") == "applicant")
          .select("pgpub_id", org=norm("orgname")))
    return pl.concat([pv, wk]).unique().collect(engine="streaming").with_columns(ow=1 / pl.len().over("pgpub_id"))


def metro_rows(field, rule="main", years=(2021, 2024)):
    """Application x metro rows for one field, 19-month window."""
    cbsa = load_cbsa().select("county_fips5", "cbsa_code", "cbsa_title").collect()
    apps = (pl.read_parquet(sa.PROCESSED / "apps.parquet").with_columns(year=pl.col("priority_date").dt.year())
            .filter(pl.col("published_date") <= pl.col("priority_date").dt.offset_by(sa.WINDOW),
                    pl.col("year").is_between(*years)))
    fid = sa.field_ids(apps.select("pgpub_id", "source")).filter((pl.col("field") == field) & (pl.col("rule") == rule))
    pvi, wki = sa.inventors()
    geo = sa.bucket(sa.geo_rows(pl.concat([pvi, wki]), fid.select("pgpub_id").unique(), sa.city_lookup(), cbsa))
    return (fid.join(apps.select("pgpub_id", "year", "source", "priority_date"), on="pgpub_id")
            .join(geo.select("pgpub_id", "cbsa_title", "weight"), on="pgpub_id"))


def firm_table(rows, metro_prefix, orgs, y0=2023, y1=2024, top=12):
    m = rows.filter(pl.col("cbsa_title").str.starts_with(metro_prefix)).join(orgs, on="pgpub_id", how="left").with_columns(
        w=pl.col("weight") * pl.col("ow").fill_null(1.0), org=pl.col("org").fill_null("(no organization listed)"))
    t = (m.group_by("org", "year").agg(pl.col("w").sum()).pivot(on="year", index="org", values="w").fill_null(0.0))
    yrs = sorted(c for c in t.columns if c != "org")
    t = t.select("org", *yrs).with_columns(change=pl.col(str(y1)) - pl.col(str(y0)))
    total_change = float(t["change"].sum())
    t = t.with_columns(pct_of_change=100 * pl.col("change") / total_change).sort("change", descending=True)
    return t, total_change, m


def main():
    orgs = app_orgs()
    rows = metro_rows("robotics_automation")
    pl.Config.set_tbl_rows(30)
    pl.Config.set_fmt_str_lengths(40)
    for metro in ["San Jose", "Orlando"]:
        t, ch, m = firm_table(rows, metro, orgs)
        cov = m.filter(pl.col("org") != "(no organization listed)")["w"].sum() / m["w"].sum()
        print(f"\n{metro}: robotics (main code) change 2023->2024 = {ch:+.1f} applications; "
              f"weight with a named organization {cov:.0%}")
        print(t.head(10).with_columns(pl.exclude("org").round(1)))
        print(t.tail(4).with_columns(pl.exclude("org").round(1)))
        t.write_csv(OUT / f"firms_robotics_{metro.lower().replace(' ', '_')}.csv")
    return rows, orgs


if __name__ == "__main__":
    main()
