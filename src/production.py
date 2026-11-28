"""Where things are made: Census County Business Patterns (CBP) by technology.

    python3 -m src.production            # download (cached) + build data/app/production_<level>.parquet

Source: Census CBP API (https://api.census.gov/data/<year>/cbp), establishments (ESTAB), employment (EMP) and the
employment noise flag (EMP_N_F: G < 2%, H 2-5%, J >= 5% noise). Needs CENSUS_API_KEY (environment or .env).
Every response is cached as JSON in data/raw/cbp/<year>/<level>_<naics>.json and never downloaded twice.

Technology -> industries: the crosswalk file chosen by config.CROSSWALK_VERSION (config.CROSSWALK_FILES, in
data/reference/taxonomy/; draft hand crosswalks, Marti to check). Subcategories in config.COLOCATION_EXCLUDE are
dropped. A subcategory's production = sum over its NAICS codes x weight. The CBP API uses NAICS 2017 codes for 2019-2023.
An industry can count for more than one subcategory (marked SHARED in the file, or one code nested inside another,
e.g. 3273 inside 327): shared_industries() lists them, and the same plants then count in each.

Geography: queried directly at state and metro (CBSA) level. Counties are left out: CBP county detail drops small
cells (summing counties gives ~80% of state establishments in detailed industries), and co-location is done at
state and metro level only.

Output data/app/production_<level>.parquet, one row per region x subcategory x year:
  region_id, region_name, subcategory_code, year, establishments, employment, employment_flag (True when any of
  the subcategory's industries has >= 5% employment noise), mfg_establishments, mfg_employment (all of NAICS 31-33),
  and, repeated on every row, the pooled config.PRODUCTION_POOL values:
  estab_pool, emp_pool, share_estab, share_emp (share of the US = sum over the level's regions),
  lq_estab, lq_emp (vs. all manufacturing in the region), emp_flag_pool.
Use establishments as the default measure; employment only where not flagged.
"""
import json
import os
import time
import urllib.parse
import urllib.request

import polars as pl

from src import config

CROSSWALK = config.REFERENCE_DIR / "taxonomy" / config.CROSSWALK_FILES[config.CROSSWALK_VERSION]
CACHE = config.RAW_DIR / "cbp"
APP_DIR = config.ROOT / "data" / "app"
API = "https://api.census.gov/data/{year}/cbp"
GEO = {"state": "state", "cbsa": "metropolitan statistical area/micropolitan statistical area", "us": "us"}
ALL_MFG = "31-33"


def api_key():
    """CENSUS_API_KEY from the environment, else from .env in the project root."""
    key = os.environ.get("CENSUS_API_KEY")
    env = config.ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("CENSUS_API_KEY="):
                key = line.split("=", 1)[1].strip()
    if not key:
        raise RuntimeError("Set CENSUS_API_KEY (free key: https://api.census.gov/data/key_signup.html)")
    return key


def crosswalk(path=None):
    """subcategory_code, naics, weight, status, confidence (null in v1, which has no such column), note."""
    cw = pl.read_csv(path or CROSSWALK, schema_overrides={"subcategory_code": pl.String, "naics": pl.String})
    if "confidence" not in cw.columns:
        cw = cw.with_columns(confidence=pl.lit(None, pl.String))
    return (cw.filter(~pl.col("subcategory_code").is_in(config.COLOCATION_EXCLUDE))
            .select("subcategory_code", "naics", "weight", "status", "confidence", "note"))


def shared_industries(cw=None):
    """Industries that count for more than one subcategory: the same code listed twice, or one code nested inside
    another (prefix). One row per (subcategory, naics, other subcategory, other naics, kind = same | nested)."""
    cw = cw if cw is not None else crosswalk()
    rows = cw.select("subcategory_code", "naics").rows()
    out = []
    for s1, n1 in rows:
        for s2, n2 in rows:
            if s1 == s2:
                continue
            if n1 == n2:
                out.append((s1, n1, s2, n2, "same"))
            elif n1.startswith(n2) or n2.startswith(n1):
                out.append((s1, n1, s2, n2, "nested"))
    return pl.DataFrame(out, schema=["subcategory_code", "naics", "other_subcategory", "other_naics", "kind"], orient="row")


def fetch(year, naics, level, retries=3):
    """Rows (list of dicts) for one year x NAICS code x geography level; cached as JSON."""
    path = CACHE / str(year) / f"{level}_{naics}.json"
    if path.exists():
        return json.loads(path.read_text())
    params = {"get": "ESTAB,EMP,EMP_N_F,NAME", "for": f"{GEO[level]}:*", "NAICS2017": naics, "key": api_key()}
    url = API.format(year=year) + "?" + urllib.parse.urlencode(params, safe=":*,")
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                body = r.read().decode()
            break
        except Exception as e:  # network hiccup or rate limit: wait and retry
            if attempt == retries - 1:
                raise RuntimeError(f"CBP {year} {naics} {level}: {e}")
            time.sleep(3 * (attempt + 1))
    rows = []
    if body.strip():  # an empty body means no establishments in any region
        data = json.loads(body)
        rows = [dict(zip(data[0], r)) for r in data[1:]]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))
    return rows


def raw_table(level, years=None, verbose=True):
    """region_id, region_name, naics, year, establishments, employment, emp_noise for every crosswalk code + 31-33."""
    years = list(years or config.PRODUCTION_YEARS)
    codes = sorted(set(crosswalk()["naics"].to_list())) + [ALL_MFG]
    id_col = {"state": "state", "cbsa": GEO["cbsa"], "us": "us"}[level]
    out = []
    for y in years:
        for c in codes:
            for r in fetch(y, c, level):
                out.append((r[id_col], r["NAME"], c, y, int(r["ESTAB"]), int(r["EMP"]), r.get("EMP_N_F")))
        if verbose:
            print(f"  CBP {level} {y}: {len(codes)} codes")
    return pl.DataFrame(out, schema=["region_id", "region_name", "naics", "year", "establishments", "employment",
                                     "emp_noise"], orient="row")


def build(level):
    raw = raw_table(level)
    cw = crosswalk()
    sub = (raw.join(cw, on="naics", how="inner")
           .group_by("region_id", "subcategory_code", "year")
           .agg(establishments=(pl.col("establishments") * pl.col("weight")).sum(),
                employment=(pl.col("employment") * pl.col("weight")).sum(),
                employment_flag=(pl.col("emp_noise") == "J").any()))
    mfg = (raw.filter(pl.col("naics") == ALL_MFG)
           .select("region_id", "year", mfg_establishments="establishments", mfg_employment="employment"))
    names = (raw.sort("year", descending=True).unique("region_id", keep="first")
             .select("region_id", "region_name"))
    df = sub.join(mfg, on=["region_id", "year"], how="left").join(names, on="region_id", how="left")

    # pooled years: sum first, then shares and LQ (never average)
    p0, p1 = config.PRODUCTION_POOL
    pool = (df.filter(pl.col("year").is_between(p0, p1))
            .group_by("region_id", "subcategory_code")
            .agg(estab_pool=pl.col("establishments").sum(), emp_pool=pl.col("employment").sum(),
                 emp_flag_pool=pl.col("employment_flag").any()))
    mfg_pool = (mfg.filter(pl.col("year").is_between(p0, p1)).group_by("region_id")
                .agg(mfg_estab_pool=pl.col("mfg_establishments").sum(), mfg_emp_pool=pl.col("mfg_employment").sum()))
    us_mfg_e, us_mfg_m = mfg_pool["mfg_estab_pool"].sum(), mfg_pool["mfg_emp_pool"].sum()
    pool = (pool.join(mfg_pool, on="region_id", how="left")
            .with_columns(us_e=pl.col("estab_pool").sum().over("subcategory_code"),
                          us_m=pl.col("emp_pool").sum().over("subcategory_code"))
            .with_columns(share_estab=pl.col("estab_pool") / pl.col("us_e"),
                          share_emp=pl.col("emp_pool") / pl.col("us_m"),
                          lq_estab=(pl.col("estab_pool") / pl.col("mfg_estab_pool")) / (pl.col("us_e") / us_mfg_e),
                          lq_emp=(pl.col("emp_pool") / pl.col("mfg_emp_pool")) / (pl.col("us_m") / us_mfg_m))
            .drop("us_e", "us_m", "mfg_estab_pool", "mfg_emp_pool"))
    df = (df.join(pool, on=["region_id", "subcategory_code"], how="left")
          .with_columns(level=pl.lit(level), pool_years=pl.lit(f"{p0}-{p1}"))
          .sort("subcategory_code", "region_id", "year"))
    APP_DIR.mkdir(parents=True, exist_ok=True)
    df.write_parquet(APP_DIR / f"production_{level}.parquet")
    print(f"production_{level}: {df.height:,} rows, {df['region_id'].n_unique()} regions")
    return df


def national_totals():
    """US establishments and employment per subcategory per year (from the US-level query), with the change
    from the previous year; jumps > 20% usually mean a NAICS code change or a data problem."""
    raw = raw_table("us", verbose=False)
    t = (raw.join(crosswalk(), on="naics", how="inner").group_by("subcategory_code", "year")
         .agg(establishments=(pl.col("establishments") * pl.col("weight")).sum(),
              employment=(pl.col("employment") * pl.col("weight")).sum())
         .sort("subcategory_code", "year")
         .with_columns(estab_change=pl.col("establishments") / pl.col("establishments").shift().over("subcategory_code") - 1,
                       emp_change=pl.col("employment") / pl.col("employment").shift().over("subcategory_code") - 1))
    return t.with_columns(jump=(pl.col("estab_change").abs() > 0.2) | (pl.col("emp_change").abs() > 0.2))


if __name__ == "__main__":
    for lv in config.PRODUCTION_LEVELS:
        build(lv)
    print(national_totals())
