"""Tests 1-3 on published applications (PatentsView pgpubs + 2026 weekly files).

    python3 -m src.stability_apps

Inputs: data/processed/apps.parquet (src/pgpub.py), weekly parquet (src/weekly.py), pg_* interim tables.
Rules:
  - unit = first publication (A1) of a utility application; time = priority year (src/pgpub.py)
  - equal 19-month window: for Tests 1-2 an application counts only if published within 19 months of its priority
    date, for EVERY cohort, so 2016 and 2024 are observed the same way (cohorts through priority 2024 qualify)
  - geography: inventor city + state -> county -> CBSA, the SAME lookup for PatentsView and weekly rows
    (weekly files have no county); fractional 1/n inventors, US shares only; US inventors outside a CBSA or
    unmatched -> "NONMETRO" bucket (kept in denominators, left out of rankings)
  - fields: src.stability.FIELDS, any-CPC rule (main = first-listed CPC as robustness)
Writes outputs/: stability_metrics.csv, top10_by_field_period.csv, recent_break.csv, partial_2025_2026.csv,
window_validation.csv, source_consistency.csv, spearman_apps_<field>.png
"""
import numpy as np
import polars as pl

from src import config
from src import stability as st
from src.geography import load_cbsa, load_locations
from src.load import scan

PROCESSED = config.PROCESSED_DIR
OUT = config.ROOT / "outputs"
WINDOW = "19mo"
YEARS = list(range(2016, 2025))
WINDOWS2 = [(2016, 2017), (2018, 2019), (2020, 2021), (2022, 2023)]
SEED = 7
# CPC as assigned at publication: identical to the weekly XML codes (checked on the 5 overlap weeks), so every
# cohort and both sources are classified the same way. "pg_cpc_current" (reclassified, codes accumulate) = old run.
CPC_TABLE = "pg_cpc_at_issue"


def _norm_city(c):
    return (pl.col(c).str.to_uppercase().str.replace_all(r"[^A-Z ]", "").str.replace_all(r"\bSAINT\b", "ST")
            .str.replace_all(r"\s+", " ").str.strip_chars())


# ---------------------------------------------------------------- geography
def city_lookup():
    """(city, state) -> county_fips5: the county where most PatentsView pgpub inventors with that city/state sit."""
    loc = load_locations("pg_location_disambiguated").filter(pl.col("country") == "US")
    loc = loc.join(scan("pg_location_disambiguated").select("location_id", "disambig_city"), on="location_id")
    inv = scan("pg_inventor_disambiguated").group_by("location_id").agg(n=pl.len())
    return (loc.join(inv, on="location_id").with_columns(city=_norm_city("disambig_city"))
            .filter(pl.col("county_fips5").is_not_null(), pl.col("city") != "")
            .group_by("city", "state", "county_fips5").agg(pl.col("n").sum())
            .sort("n", descending=True).group_by("city", "state").agg(pl.col("county_fips5").first())
            .collect(engine="streaming"))


def inventors():
    """pgpub_id x inventor: city, state, country (+ PatentsView county for the consistency check)."""
    loc = load_locations("pg_location_disambiguated").join(
        scan("pg_location_disambiguated").select("location_id", "disambig_city"), on="location_id")
    pv = (scan("pg_inventor_disambiguated").join(loc, on="location_id", how="left")
          .select("pgpub_id", city=pl.col("disambig_city"), state="state", country="country",
                  pv_county=pl.col("county_fips5")))
    wk = pl.scan_parquet(PROCESSED / "weekly" / "inventors.parquet").select(
        "pgpub_id", "city", "state", "country", pv_county=pl.lit(None, pl.String))
    return pv, wk


def geo_rows(inv, ids, lookup, cbsa):
    """Fractional US inventor rows with CBSA for the given pgpub_ids."""
    g = (inv.join(ids.lazy(), on="pgpub_id", how="semi").collect(engine="streaming")
         .with_columns(weight=1 / pl.len().over("pgpub_id"))
         .filter(pl.col("country") == "US")
         .with_columns(city=_norm_city("city"))
         .join(lookup, on=["city", "state"], how="left")
         .join(cbsa, on="county_fips5", how="left"))
    return g


# ---------------------------------------------------------------- fields
def field_ids(apps_ids, fields=None):
    """pgpub_id x field x rule (any / main). fields: {name: [CPC prefixes]}, default src.stability.FIELDS."""
    fields = fields or st.FIELDS
    seq = pl.col("cpc_sequence").cast(pl.Int32)
    pvc = (scan(CPC_TABLE).select("pgpub_id", "cpc_group", seq=seq)
           .with_columns(is_main=pl.col("seq") == pl.col("seq").min().over("pgpub_id")).drop("seq"))
    wkc = pl.scan_parquet(PROCESSED / "weekly" / "cpc.parquet").select("pgpub_id", "cpc_group", "is_main")
    cpc = pl.concat([pvc.join(apps_ids.filter(pl.col("source") == "patentsview").lazy(), on="pgpub_id", how="semi"),
                     wkc.join(apps_ids.filter(pl.col("source") == "weekly").lazy(), on="pgpub_id", how="semi")])
    parts = []
    for f, prefixes in fields.items():
        cond = pl.any_horizontal([pl.col("cpc_group").str.starts_with(p) for p in prefixes])
        hit = cpc.filter(cond)
        parts.append(hit.select("pgpub_id").unique().with_columns(field=pl.lit(f), rule=pl.lit("any")))
        parts.append(hit.filter("is_main").select("pgpub_id").unique().with_columns(field=pl.lit(f), rule=pl.lit("main")))
    return pl.concat(parts).collect(engine="streaming")


# ---------------------------------------------------------------- metric engine


def run_steps(gf, periods, steps, rng, label_cols):
    """gf: rows for one field with 'year' column. periods: {label: [years]}. steps: [(type, p0, p1)]."""
    titles = dict(gf.select("cbsa_code", "cbsa_title").unique("cbsa_code").iter_rows())
    names = sorted(titles)
    vec, nz, tops = {}, {}, []
    for lab, ys in periods.items():
        sub = gf.filter(pl.col("year").is_in(ys))
        d = dict(sub.group_by("cbsa_code").agg(pl.col("weight").sum()).iter_rows())
        vec[lab] = np.array([d.get(n, 0.0) for n in names])
        h, b = st.noise(sub.select(patent_id="pgpub_id", cbsa_code="cbsa_code", weight="weight"), names, rng)
        nz[lab] = {**st.summarize(h, "noise_half"), **st.summarize(b, "noise_boot")}
        sh = vec[lab] / vec[lab].sum()
        order = [i for i in np.argsort(-sh) if names[i] != "NONMETRO"][:10]
        tops += [dict(**label_cols, period=lab, rank=r + 1, cbsa_code=names[i], cbsa_title=titles[names[i]],
                      share_pct=100 * sh[i], frac_apps=vec[lab][i]) for r, i in enumerate(order)]
    rows = []
    for kind, p0, p1 in steps:
        m = st.compare(vec[p0], vec[p1], names)
        m["max_change_cbsa"] = titles[m["max_change_cbsa"]]
        noise = {k: (nz[p0][k] + nz[p1][k]) / 2 for k in nz[p0]}
        rows.append(dict(**label_cols, step_type=kind, period_from=p0, period_to=p1,
                         n_from=float(vec[p0].sum()), n_to=float(vec[p1].sum()), **m, **noise))
    return rows, tops, vec, names, titles


def bucket(g):
    return g.with_columns(cbsa_code=pl.col("cbsa_code").fill_null("NONMETRO"),
                          cbsa_title=pl.col("cbsa_title").fill_null("Non-metro / unmatched US"))


# ---------------------------------------------------------------- main
def main():
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(SEED)
    cbsa = load_cbsa().select("county_fips5", "cbsa_code", "cbsa_title").collect()
    lookup = city_lookup()
    print(f"city lookup: {lookup.height:,} US city/state pairs")

    apps = pl.read_parquet(PROCESSED / "apps.parquet").with_columns(
        in_window=pl.col("published_date") <= pl.col("priority_date").dt.offset_by(WINDOW),
        year=pl.col("priority_date").dt.year())
    print(f"apps: {apps.height:,}")
    fid = field_ids(apps.select("pgpub_id", "source"))
    print(f"field x app rows: {fid.height:,}")
    print(fid.group_by("field", "rule").agg(pl.len()).sort("field", "rule"))
    pv_inv, wk_inv = inventors()
    inv = pl.concat([pv_inv, wk_inv])
    ids = fid.select("pgpub_id").unique()
    geo = geo_rows(inv, ids, lookup, cbsa)

    # --- match rates / source consistency (log) ---------------------------------------------
    w_all = geo["weight"].sum()
    w_cty = geo.filter(pl.col("county_fips5").is_not_null())["weight"].sum()
    w_cbsa = geo.filter(pl.col("cbsa_code").is_not_null())["weight"].sum()
    pvrows = geo.filter(pl.col("pv_county").is_not_null())
    agree = (pvrows["county_fips5"] == pvrows["pv_county"]).mean()
    wk_ids = apps.filter(pl.col("source") == "weekly").select("pgpub_id")
    wk_geo = geo.join(wk_ids, on="pgpub_id", how="semi")
    cons = [dict(check="US inventor weight matched to a county (city+state lookup)", value=w_cty / w_all),
            dict(check="US inventor weight matched to a CBSA", value=w_cbsa / w_all),
            dict(check="weekly rows: US weight matched to a county",
                 value=wk_geo.filter(pl.col("county_fips5").is_not_null())["weight"].sum() / wk_geo["weight"].sum()),
            dict(check="PatentsView rows: lookup county = PatentsView county", value=agree)]
    # overlap weeks: weekly files vs PatentsView for the same publications (2025-11-27 .. 2025-12-25)
    wk_all = pl.read_parquet(PROCESSED / "weekly" / "apps.parquet").filter(
        pl.col("published_date") <= pl.date(2025, 12, 25), pl.col("kind") == "A1").select("pgpub_id")
    pv_over = apps.filter(pl.col("source") == "patentsview").join(wk_all, on="pgpub_id", how="semi")
    wk_over_c = pl.scan_parquet(PROCESSED / "weekly" / "cpc.parquet").join(wk_all.lazy(), on="pgpub_id", how="semi").collect()
    pv_over_c = scan(CPC_TABLE).join(wk_all.lazy(), on="pgpub_id", how="semi").select("pgpub_id", "cpc_group").collect(engine="streaming")
    pv_over_c = pv_over_c.join(scan(CPC_TABLE).join(wk_all.lazy(), on="pgpub_id", how="semi")
                               .select("pgpub_id", "cpc_group", seq=pl.col("cpc_sequence").cast(pl.Int32))
                               .with_columns(is_main=pl.col("seq") == pl.col("seq").min().over("pgpub_id"))
                               .drop("seq").collect(engine="streaming"), on=["pgpub_id", "cpc_group"], how="left")
    for rule in ["any", "main"]:
        for f, prefixes in st.FIELDS.items():
            cond = pl.any_horizontal([pl.col("cpc_group").str.starts_with(p) for p in prefixes])
            if rule == "main":
                cond = cond & pl.col("is_main").fill_null(False)
            a = set(wk_over_c.filter(cond)["pgpub_id"].to_list())
            b = set(pv_over_c.filter(cond)["pgpub_id"].to_list())
            cons.append(dict(check=f"overlap weeks, {rule} rule, {f}: in field per weekly XML / per PatentsView / both",
                             value=len(a & b) / max(1, len(a | b)), detail=f"{len(a)} / {len(b)} / {len(a & b)}"))
    wk_prio = pl.read_parquet(PROCESSED / "weekly" / "apps.parquet").join(wk_all, on="pgpub_id", how="semi")
    pvp = pv_over.select("pgpub_id", pv_prio="priority_date").join(
        wk_prio.select("pgpub_id", wk_prio="priority_date"), on="pgpub_id")
    cons.append(dict(check="overlap weeks: same priority date in weekly XML and PatentsView",
                     value=(pvp["pv_prio"] == pvp["wk_prio"]).mean(), detail=f"n={pvp.height}"))
    pl.DataFrame(cons, schema_overrides={"detail": pl.String}).write_csv(OUT / "source_consistency.csv")
    print(pl.DataFrame(cons, schema_overrides={"detail": pl.String}))

    geo = bucket(geo).select("pgpub_id", "cbsa_code", "cbsa_title", "weight")
    rows_all = fid.join(apps.select("pgpub_id", "year", "in_window", "published_date"), on="pgpub_id").join(
        geo, on="pgpub_id")
    print(f"field x app x place rows: {rows_all.height:,}")

    # --- validation: 19-month subset vs late publications, priority 2016-2019 -----------------
    val = []
    for f in st.FIELDS:
        g = rows_all.filter((pl.col("field") == f) & (pl.col("rule") == "any") & pl.col("year").is_between(2016, 2019))
        names = sorted(g["cbsa_code"].unique().to_list())
        titles = dict(g.select("cbsa_code", "cbsa_title").unique("cbsa_code").iter_rows())
        vs = {}
        for lab, cond in [("window", pl.col("in_window")), ("late", ~pl.col("in_window")), ("all", pl.lit(True))]:
            d = dict(g.filter(cond).group_by("cbsa_code").agg(pl.col("weight").sum()).iter_rows())
            vs[lab] = np.array([d.get(n, 0.0) for n in names])
        for a, b in [("window", "late"), ("window", "all")]:
            m = st.compare(vs[a], vs[b], names)
            m["max_change_cbsa"] = titles[m["max_change_cbsa"]]
            val.append(dict(field=f, compare=f"{a} vs {b}", n_a=vs[a].sum(), n_b=vs[b].sum(),
                            share_in_window=vs["window"].sum() / vs["all"].sum(), **m))
    val = pl.DataFrame(val)
    val.write_csv(OUT / "window_validation.csv")
    print(val.select("field", "compare", "share_in_window", "spearman", "n_metros_spearman", "top10_overlap",
                     "churn", "max_change_signed_pp", "max_change_cbsa"))

    # --- Tests 1-2 -------------------------------------------------------------------------
    periods = {str(y): [y] for y in YEARS}
    periods.update({f"{a}-{b}": [a, b] for a, b in WINDOWS2})
    steps = ([("annual", str(y), str(y + 1)) for y in YEARS[:-1]] +
             [("gap2", str(y), str(y + 2)) for y in YEARS[:-2]] +
             [("2yr", f"{a[0]}-{a[1]}", f"{b[0]}-{b[1]}") for a, b in zip(WINDOWS2, WINDOWS2[1:])] +
             [("2yr", "2022-2023", "2024")])
    win = rows_all.filter("in_window")
    metrics, tops, movers = [], [], []
    for rule in ["any", "main"]:
        for f in st.FIELDS:
            print(f"Tests 1-2: {f} ({rule})")
            gf = win.filter((pl.col("field") == f) & (pl.col("rule") == rule))
            r, t, vec, names, titles = run_steps(gf, periods, steps, rng, dict(field=f, rule=rule))
            metrics += r
            tops += t
            if True:
                for p0, p1 in [("2023", "2024"), ("2022-2023", "2024")]:
                    s0, s1 = vec[p0] / vec[p0].sum(), vec[p1] / vec[p1].sum()
                    for i, n in enumerate(names):
                        if n != "NONMETRO":
                            movers.append(dict(field=f, rule=rule, period_from=p0, period_to=p1, cbsa_code=n, cbsa_title=titles[n],
                                               frac_from=vec[p0][i], frac_to=vec[p1][i], share_from_pct=100 * s0[i],
                                               share_to_pct=100 * s1[i], change_pp=100 * (s1[i] - s0[i])))
    m = pl.DataFrame(metrics)
    m.write_csv(OUT / "stability_metrics.csv")
    pl.DataFrame(tops).write_csv(OUT / "top10_by_field_period.csv")

    # recent break: latest step vs earlier steps of the same type
    rb = []
    for rule, f in [(r_, f_) for r_ in ["main", "any"] for f_ in st.FIELDS]:
        for kind, latest in [("annual", ("2023", "2024")), ("gap2", ("2022", "2024")), ("2yr", ("2022-2023", "2024"))]:
            s = m.filter((pl.col("field") == f) & (pl.col("rule") == rule) & (pl.col("step_type") == kind))
            last = s.filter((pl.col("period_from") == latest[0]) & (pl.col("period_to") == latest[1])).row(0, named=True)
            prev = s.filter(~((pl.col("period_from") == latest[0]) & (pl.col("period_to") == latest[1])))
            rec = dict(field=f, rule=rule, step_type=kind, latest_step=f"{latest[0]}->{latest[1]}", n_earlier_steps=prev.height)
            for met, worse in [("spearman", "low"), ("top10_overlap", "low"), ("churn", "high"), ("max_abs_change_pp", "high")]:
                vals = prev[met].cast(pl.Float64).fill_nan(None).drop_nulls()  # per metric: skip only its own NaNs
                lo, hi = (vals.min(), vals.max()) if vals.len() else (None, None)
                v = last[met]
                if v is None or v != v or lo is None:
                    rec.update({f"{met}_latest": v, f"{met}_earlier_min": lo, f"{met}_earlier_max": hi,
                                f"{met}_outside": None})
                    continue
                rec.update({f"{met}_latest": v, f"{met}_earlier_min": lo, f"{met}_earlier_max": hi,
                            f"{met}_outside": (v < lo) if worse == "low" else (v > hi)})
            # churn beyond noise: fair across steps with different sample sizes (e.g. 2-year window -> single year)
            ex = (prev["churn"].cast(pl.Float64) - prev["noise_boot_churn_median"].cast(pl.Float64))
            ex_last = last["churn"] - last["noise_boot_churn_median"]
            rec.update(churn_excess_latest=ex_last, churn_excess_earlier_max=ex.max(),
                       churn_excess_earlier_median=ex.median(), churn_excess_outside=ex_last > ex.max())
            rec["spearman_below_noise_p05"] = last["spearman"] < last["noise_boot_spearman_p05"]
            rec["churn_above_noise_p95"] = last["churn"] > last["noise_boot_churn_p95"]
            rec["max_change_cbsa_latest"] = last["max_change_cbsa"]
            rec["max_change_signed_pp_latest"] = last["max_change_signed_pp"]
            rb.append(rec)
    rb = pl.DataFrame(rb)
    rb.write_csv(OUT / "recent_break.csv")
    mv = pl.DataFrame(movers)
    mv.write_csv(OUT / "recent_movers_by_field.csv")

    # --- Test 3: by publication date, Jan 1 - Nov 26/27 -------------------------------------
    t3 = []
    allpub = fid.join(apps.select("pgpub_id", "published_date"), on="pgpub_id").join(
        geo, on="pgpub_id")
    jan_nov = allpub.with_columns(year=pl.col("published_date").dt.year()).filter(
        pl.col("year").is_in([2025, 2026]),
        pl.col("published_date").dt.ordinal_day() <= 331)  # through Nov 27 2025 / Nov 26 2026 (48 weekly issues)
    for rule, f in [(r_, f_) for r_ in ["main", "any"] for f_ in st.FIELDS]:
        gf = jan_nov.filter((pl.col("field") == f) & (pl.col("rule") == rule))
        r, t, *_ = run_steps(gf, {"pub 2025 Jan-Nov": [2025], "pub 2026 Jan-Nov": [2026]},
                             [("disclosed_in", "pub 2025 Jan-Nov", "pub 2026 Jan-Nov")], rng,
                             dict(field=f, rule=rule))
        t3 += r
        tops += [dict(x, period=x["period"]) for x in t]
    pl.DataFrame(t3).write_csv(OUT / "partial_2025_2026.csv")
    pl.DataFrame(tops).write_csv(OUT / "top10_by_field_period.csv")
    plot(m, "main", "")
    plot(m, "any", "_anycpc")
    return m, rb, mv, pl.DataFrame(t3), val


def plot(m, rule, suffix):
    import matplotlib.pyplot as plt
    for f in st.FIELDS:
        fig, axes = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
        for ax, kind, ttl in [(axes[0], "annual", "Year t vs t+1"), (axes[1], "gap2", "Year t vs t+2 (the data lag)")]:
            s = m.filter((pl.col("field") == f) & (pl.col("rule") == rule) & (pl.col("step_type") == kind))
            x = np.arange(s.height)
            ax.fill_between(x, s["noise_half_spearman_p05"], s["noise_half_spearman_p95"], color="#c6dbef",
                            label="Noise, half-split (5-95%)")
            ax.fill_between(x, s["noise_boot_spearman_p05"], s["noise_boot_spearman_p95"], color="#6baed6", alpha=0.6,
                            label="Noise, bootstrap same size (5-95%)")
            ax.plot(x, s["spearman"], color="#08306b", marker="o", lw=2, label="Observed")
            ax.plot(x[-1], s["spearman"][-1], marker="o", ms=10, mfc="none", mec="#d95f02", mew=2,
                    label="Latest step (into 2024)")
            for xi, (r, n) in enumerate(zip(s["spearman"], s["n_metros_spearman"])):
                ax.annotate(f"{r:.2f}\n({n})", (xi, r), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=6.5)
            ax.set_xticks(x)
            ax.set_xticklabels([f"{a[2:]}→{b[2:]}" for a, b in zip(s["period_from"], s["period_to"])], fontsize=8)
            ax.set_title(ttl, fontsize=10)
            ax.set_xlabel("Priority-year comparison")
            for sp in ("top", "right"):
                ax.spines[sp].set_visible(False)
        axes[0].set_ylim(-0.2, 1.05)
        axes[0].set_ylabel("Rank correlation of metro shares\n(metros with >=20 apps in both)")
        axes[0].legend(fontsize=7, frameon=False, loc="lower left")
        fig.suptitle(f"{st.LABELS[f]}: published applications, 19-month window, "
                     f"{'main CPC code' if rule == 'main' else 'any CPC code'}", fontsize=11)
        fig.tight_layout()
        fig.savefig(OUT / f"spearman_apps{suffix}_{f}.png", dpi=150)
        plt.close(fig)


if __name__ == "__main__":
    main()
