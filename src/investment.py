"""Investment series for the story's hook (Part B2): money in tech has turned physical.

    python3 -m src.investment            # uses cached downloads in data/raw/investment/
    python3 -m src.investment --refresh  # re-download the Census table (SEC responses are never re-downloaded)

Writes data/app/investment.parquet, long format, one row per series x date:
  series   capex_big_tech | construction_data_center | construction_chips_electronics
  entity   company name (capex) or "US" (construction)
  date     fiscal-year end (capex) or first day of the month (construction)
  year     fiscal year (capex: the calendar year in which the fiscal year ends) or calendar year
  value_usd_bn
  kind     actual | guidance (guidance is typed in by hand in data/reference/investment/capex_guidance.csv)
  flag     construction only: p = preliminary, r = revised (as published)
  source   one line per series (agency, table, date accessed), shown under the story chart

Sources (primary):
  1. SEC EDGAR XBRL company-concept API, us-gaap:PaymentsToAcquirePropertyPlantAndEquipment, annual 10-K values.
     Needs SEC_USER_AGENT ("Company Name contact@email") from the environment or .env. Fair access: one request at a
     time with a pause, every response cached, never downloaded twice; HTTP 403 stops with a message.
     Amazon has no values for that tag after 2017, so its "Purchases of property and equipment" come from
     us-gaap:PaymentsToAcquireProductiveAssets (gross, before proceeds from sales and incentives).
     Microsoft's fiscal year ends in June and Oracle's in May; their values are placed in the year the fiscal year ends.
  2. Census Bureau, Value of Construction Put in Place (C30), private, seasonally adjusted annual rate, monthly:
     "Data center" (under Office) and "Computer/electronic/electrical" (under Manufacturing), table privsatime.xlsx.
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

import polars as pl

from src import config

RAW = config.ROOT / "data" / "raw" / "investment"
GUIDANCE = config.ROOT / "data" / "reference" / "investment" / "capex_guidance.csv"
OUT = config.ROOT / "data" / "app" / "investment.parquet"

SEC_URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/us-gaap/{concept}.json"
SEC_CONCEPT = "PaymentsToAcquirePropertyPlantAndEquipment"
# Amazon reports purchases of property and equipment under a different us-gaap tag since 2017; used only when the
# tag above has no annual values in CAPEX_YEARS
SEC_FALLBACK_CONCEPT = "PaymentsToAcquireProductiveAssets"
COMPANIES = [  # (name in the story, CIK, word that must appear in the name the API returns)
    ("Microsoft", "0000789019", "microsoft"),
    ("Alphabet", "0001652044", "alphabet"),
    ("Amazon", "0001018724", "amazon"),
    ("Meta", "0001326801", "meta platforms"),
    ("Oracle", "0001341439", "oracle"),
]
CAPEX_YEARS = (2019, 2025)

CENSUS_URL = "https://www.census.gov/construction/c30/xlsx/privsatime.xlsx"
CENSUS_FILE = "privsatime.xlsx"
CENSUS_SERIES = {"construction_data_center": "Data center",
                 "construction_chips_electronics": "Computer/ electronic/ electrical"}
CONSTRUCTION_FROM = datetime.date(2019, 1, 1)


def user_agent():
    ua = os.environ.get("SEC_USER_AGENT")
    env = config.ROOT / ".env"
    if not ua and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("SEC_USER_AGENT="):
                ua = line.split("=", 1)[1].strip().strip('"')
    if not ua or "@" not in ua:
        raise RuntimeError('Set SEC_USER_AGENT in .env, e.g. SEC_USER_AGENT="Punto Labs name@domain.com"')
    return ua


def _accessed(path):
    return datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()


def _sec_get(cik, concept):
    """One SEC request, cached. Returns (json or None on 404, cache path)."""
    path = RAW / f"sec_{cik}_{concept}.json"
    if path.exists():
        return json.loads(path.read_text()), path
    missing = RAW / f"sec_{cik}_{concept}.404"
    if missing.exists():
        return None, missing
    req = urllib.request.Request(SEC_URL.format(cik=cik, concept=concept), headers={"User-Agent": user_agent()})
    time.sleep(0.5)  # well under the 10 requests/second limit
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 403:
            sys.exit("SEC returned 403 Forbidden: check SEC_USER_AGENT in .env (format 'Company Name contact@email'). "
                     "Not retrying.")
        if e.code == 404:
            missing.write_text("404")
            return None, missing
        raise
    RAW.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return json.loads(body), path


def _annual(facts):
    """Annual 10-K values from a company-concept response: one per fiscal-year end, latest filing wins."""
    rows = []
    for f in facts["units"]["USD"]:
        if not f.get("form", "").startswith("10-K") or "start" not in f:
            continue
        start, end = datetime.date.fromisoformat(f["start"]), datetime.date.fromisoformat(f["end"])
        if 330 <= (end - start).days <= 400:
            rows.append({"date": end, "value": float(f["val"]), "filed": f["filed"]})
    df = pl.DataFrame(rows).sort("filed").unique("date", keep="last")
    return df.with_columns(year=pl.col("date").dt.year()).sort("date")


def capex():
    out = []
    for name, cik, must in COMPANIES:
        data, path = _sec_get(cik, SEC_CONCEPT)
        concept = SEC_CONCEPT
        if data is not None and _annual(data).filter(pl.col("year").is_between(*CAPEX_YEARS)).is_empty():
            data = None  # tag dropped before CAPEX_YEARS (Amazon stopped using it in 2017)
        if data is None:
            data, path = _sec_get(cik, SEC_FALLBACK_CONCEPT)
            concept = SEC_FALLBACK_CONCEPT
            if data is None:
                sys.exit(f"{name}: neither {SEC_CONCEPT} nor {SEC_FALLBACK_CONCEPT} exists in SEC XBRL. Stopping.")
        got = data.get("entityName", "")
        print(f"CIK {cik}: SEC name '{got}' ({concept})")
        if must not in got.lower():
            sys.exit(f"CIK {cik} returned '{got}', expected {name}. Stopping.")
        a = _annual(data).filter(pl.col("year").is_between(*CAPEX_YEARS))
        fy_note = {"Microsoft": "fiscal year ends in June", "Oracle": "fiscal year ends in May"}.get(name, "fiscal year = calendar year")
        out.append(a.select(
            pl.lit("capex_big_tech").alias("series"), pl.lit(name).alias("entity"), "date", "year",
            (pl.col("value") / 1e9).alias("value_usd_bn"), pl.lit("actual").alias("kind"), pl.lit(None, pl.String).alias("flag"),
            pl.lit(f"SEC EDGAR XBRL, {name} 10-K, us-gaap:{concept} ({fy_note}); accessed {_accessed(path)}").alias("source")))
    return pl.concat(out)


def guidance():
    """Hand-typed 2026 company guidance (left empty until filled in)."""
    if not GUIDANCE.exists():
        GUIDANCE.parent.mkdir(parents=True, exist_ok=True)
        GUIDANCE.write_text("company,year,capex_usd_bn,source,date_accessed\n"
                            + "".join(f"{n},2026,,," + "\n" for n, _, _ in COMPANIES))
    g = pl.read_csv(GUIDANCE, schema_overrides={"capex_usd_bn": pl.Float64, "source": pl.String, "date_accessed": pl.String})
    g = g.filter(pl.col("capex_usd_bn").is_not_null())
    return g.select(pl.lit("capex_big_tech").alias("series"), pl.col("company").alias("entity"),
                    pl.date(pl.col("year"), 12, 31).alias("date"), pl.col("year").cast(pl.Int32),
                    pl.col("capex_usd_bn").alias("value_usd_bn"), pl.lit("guidance").alias("kind"),
                    pl.lit(None, pl.String).alias("flag"),
                    ("Company guidance: " + pl.col("source").fill_null("") + "; accessed " + pl.col("date_accessed").fill_null("")).alias("source"))


def construction(refresh=False):
    import pandas as pd
    path = RAW / CENSUS_FILE
    if refresh or not path.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(CENSUS_URL, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                path.write_bytes(r.read())
        except urllib.error.HTTPError as e:
            sys.exit(f"Could not download {CENSUS_URL} ({e.code}). Download it by hand into {path}.")
    x = pd.read_excel(path, header=None)
    hdr = next(i for i in range(10) if str(x.iloc[i, 0]).strip() == "Date")
    cols = [str(c).replace("\n", " ").strip() for c in x.iloc[hdr]]
    rows = []
    for i in range(hdr + 1, len(x)):
        raw = str(x.iloc[i, 0]).strip()
        try:
            d = datetime.datetime.strptime(raw.rstrip("pr"), "%b-%y").date()
        except ValueError:
            continue
        if d < CONSTRUCTION_FROM:
            continue
        flag = raw[-1] if raw[-1] in "pr" else None
        for series, col in CENSUS_SERIES.items():
            v = x.iloc[i, cols.index(col)]
            rows.append({"series": series, "date": d, "value_usd_bn": float(v) / 1e3, "flag": flag})
    src = (f"Census Bureau, Value of Construction Put in Place (C30), private, seasonally adjusted annual rate, "
           f"table privsatime.xlsx; accessed {_accessed(path)}")
    return (pl.DataFrame(rows).with_columns(entity=pl.lit("US"), year=pl.col("date").dt.year(), kind=pl.lit("actual"),
                                            source=pl.lit(src))
            .select("series", "entity", "date", "year", "value_usd_bn", "kind", "flag", "source").sort("series", "date"))


def build(refresh=False):
    df = pl.concat([capex(), guidance(), construction(refresh)], how="vertical_relaxed")
    df = df.with_columns(pl.col("year").cast(pl.Int32))
    df.write_parquet(OUT)
    print(f"wrote {OUT.relative_to(config.ROOT)} ({df.height} rows)")
    return df


if __name__ == "__main__":
    build(refresh="--refresh" in sys.argv)
