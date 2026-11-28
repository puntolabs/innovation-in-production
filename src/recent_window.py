"""Most recent fully observed priority months (published applications, 19-month window).

    python3 -m src.recent_window

Last priority month with a complete 19-month window = the last month whose final day + 19 months falls before the
next weekly publication date after the latest file (2026-11-26 -> next issue 2026-12-03 -> April 2025).
Same rules as src/stability_apps.py: 19-month window, main CPC (at publication), fractional US inventor counts,
inventor city+state -> county -> CBSA, bootstrap noise (200 draws).
Comparisons (each also run one year earlier as a reference step):
  rolling: May 2024-Apr 2025 vs May 2023-Apr 2024   (ref: May 2023-Apr 2024 vs May 2022-Apr 2023)
  slice:   Jan-Apr 2025 vs Jan-Apr 2024              (ref: Jan-Apr 2024 vs Jan-Apr 2023)
Writes outputs/recent_window_metrics.csv, recent_window_movers.csv, recent_window_top10.csv, recent_window_counts.csv
"""
import datetime as dt

import numpy as np
import polars as pl

from src import config
from src import stability as st
from src import stability_apps as sa
from src.geography import load_cbsa

OUT = config.ROOT / "outputs"
# Semiconductor field consistent across the CPC H10 revisions (H10D at publication from 2025-03-06; H10P/H10W from
# 2026-03): old-scheme codes + old "making devices" group H01L29/66 + every "Manufacture or treatment" subtree of
# H10B/H10D/H10W (list built from the Aug 2026 CPC title file; see data/reference/taxonomy/semis_manufacture_codes_h10.csv)
SEMIS_H10 = pl.read_csv(config.REFERENCE_DIR / "taxonomy" / "semis_manufacture_codes_h10.csv")["cpc_group"].to_list()
SEMIS_V3 = st.FIELDS["semiconductor_fab"] + ["H01L29/66"] + SEMIS_H10
FIELDS7 = {**st.FIELDS,
           "semiconductor_fab_v3": SEMIS_V3,
           "drones": ["B64U"],          # CPC: unmanned aerial vehicles (project CET rule autonomous_uxs)
           "batteries": ["H01M"]}       # config.TECH_GROUPS["batteries"]; includes fuel cells
LABELS7 = {**st.LABELS, "semiconductor_fab_v3": "Semiconductor fab (consistent H10 definition)", "drones": "Drones (UAVs)", "batteries": "Batteries (incl. fuel cells)"}
MIN_METROS = 5   # fewer metros with >=20 applications in both periods -> "too small to read"


def last_full_month(last_pub):
    nxt = last_pub + dt.timedelta(days=7)
    m = dt.date(last_pub.year, last_pub.month, 1)
    while True:
        end = (dt.date(m.year + (m.month == 12), m.month % 12 + 1, 1) - dt.timedelta(days=1))
        if pl.Series([end]).dt.offset_by("19mo")[0] < nxt:
            return m
        m = dt.date(m.year - (m.month == 1), (m.month - 2) % 12 + 1, 1)


def month_range(start, n):
    """n consecutive month starts beginning at start."""
    out, y, mo = [], start.year, start.month
    for _ in range(n):
        out.append(dt.date(y, mo, 1))
        y, mo = y + (mo == 12), mo % 12 + 1
    return out


def shift(m, years):
    return dt.date(m.year + years, m.month, 1)


def main():
    rng = np.random.default_rng(11)
    apps = pl.read_parquet(sa.PROCESSED / "apps.parquet")
    last_pub = apps["published_date"].max()
    end = last_full_month(last_pub)
    print(f"latest publication {last_pub}; last priority month with a full 19-month window: {end:%Y-%m}")

    roll1 = month_range(dt.date(end.year - 1, end.month, 1), 12)[1:] + [end]          # May 2024 .. Apr 2025
    roll0 = [shift(m, -1) for m in roll1]
    roll_ref = [shift(m, -2) for m in roll1]
    sl1 = month_range(dt.date(end.year, 1, 1), end.month)                              # Jan .. Apr 2025
    sl0 = [shift(m, -1) for m in sl1]
    sl_ref = [shift(m, -2) for m in sl1]
    fmt = lambda ms: f"{ms[0]:%Y-%m}..{ms[-1]:%Y-%m}"
    defs = {"rolling_12m": [(fmt(roll0), roll0), (fmt(roll1), roll1), (fmt(roll_ref), roll_ref)],
            "same_months": [(fmt(sl0), sl0), (fmt(sl1), sl1), (fmt(sl_ref), sl_ref)]}

    months = sorted({m for v in defs.values() for _, ms in v for m in ms})
    a = (apps.with_columns(month=pl.col("priority_date").dt.truncate("1mo"))
         .filter(pl.col("published_date") <= pl.col("priority_date").dt.offset_by(sa.WINDOW),
                 pl.col("month").is_in(months)))
    print(f"applications in the months used (19-month window): {a.height:,}")
    fid = sa.field_ids(a.select("pgpub_id", "source"), FIELDS7).filter(pl.col("rule") == "main")
    print(fid.group_by("field").agg(pl.len()).sort("field"))
    cbsa = load_cbsa().select("county_fips5", "cbsa_code", "cbsa_title").collect()
    pvi, wki = sa.inventors()
    geo = sa.bucket(sa.geo_rows(pl.concat([pvi, wki]), fid.select("pgpub_id").unique(), sa.city_lookup(), cbsa))
    rows = fid.join(a.select("pgpub_id", "month"), on="pgpub_id").join(
        geo.select("pgpub_id", "cbsa_code", "cbsa_title", "weight"), on="pgpub_id")

    metrics, tops, movers, counts = [], [], [], []
    for comp, ((l0, m0), (l1, m1), (lr, mr)) in defs.items():
        for f in FIELDS7:
            g = rows.filter(pl.col("field") == f)
            # code periods as integers for run_steps: 0 = earlier, 1 = latest, -1 = reference year
            g = g.with_columns(year=pl.when(pl.col("month").is_in(m1)).then(1)
                               .when(pl.col("month").is_in(m0)).then(0)
                               .when(pl.col("month").is_in(mr)).then(-1).otherwise(None)).filter(pl.col("year").is_not_null())
            periods = {l1: [1], l0: [0], lr: [-1]}
            steps = [("latest", l0, l1), ("reference", lr, l0)]
            r, t, vec, names, titles = sa.run_steps(g, periods, steps, rng, dict(comparison=comp, field=f))
            metrics += r
            tops += [x for x in t if x["period"] in (l0, l1)]
            s0, s1 = vec[l0] / vec[l0].sum(), vec[l1] / vec[l1].sum()
            for i, n in enumerate(names):
                if n != "NONMETRO":
                    movers.append(dict(comparison=comp, field=f, period_from=l0, period_to=l1, cbsa_title=titles[n],
                                       apps_from=vec[l0][i], apps_to=vec[l1][i], share_from_pct=100 * s0[i],
                                       share_to_pct=100 * s1[i], change_pp=100 * (s1[i] - s0[i])))
            elig = int(((vec[l0] >= 20) & (vec[l1] >= 20) & np.array([n != "NONMETRO" for n in names])).sum())
            counts.append(dict(comparison=comp, field=f, period=l1, us_frac_apps=float(vec[l1].sum()),
                               us_frac_apps_prev=float(vec[l0].sum()), metros_20plus_both=elig,
                               too_small_to_read=elig < MIN_METROS))
    m = pl.DataFrame(metrics)
    m.write_csv(OUT / "recent_window_metrics.csv")
    pl.DataFrame(tops).write_csv(OUT / "recent_window_top10.csv")
    pl.DataFrame(movers).write_csv(OUT / "recent_window_movers.csv")
    pl.DataFrame(counts).write_csv(OUT / "recent_window_counts.csv")
    return m


if __name__ == "__main__":
    main()
