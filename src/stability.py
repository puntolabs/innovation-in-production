"""Test 1: how fast do metro rankings move? (granted patents, US filing year)

    python3 -m src.stability

Five advanced-manufacturing fields, defined by CPC prefixes (a patent is in a field if ANY of its CPC codes matches).
Geography = warehouse `geo` table (inventor location, 1/n inventors, US rows only). Unit = CBSA (metro + micro);
US inventors outside any CBSA go to one "NONMETRO" bucket (kept in the denominator and churn, left out of rankings).

Writes to outputs/:
  stability_metrics_test1.csv   field x step x metric (observed + noise benchmarks)
  top10_test1.csv               top-10 CBSAs per field x period
  censoring_by_field.csv/.png   grants by filing year + estimated completeness from grant lags
  spearman_<field>.png          Spearman by step with the noise band
"""
import numpy as np
import polars as pl
from scipy import sparse
from scipy.stats import spearmanr

from src import config
from src import warehouse as wh
from src.load import scan

OUT = config.ROOT / "outputs"
YEARS = list(range(2016, config.INCOMPLETE_FROM))          # 2016..2021
WINDOWS = [(2016, 2017), (2018, 2019), (2020, 2021)]
MIN_N = 20             # fractional patents in BOTH periods to enter the Spearman
N_SPLITS = 200
SEED = 42
DATA_END = "2025-12-30"  # last grant date in the PatentsView release

# CPC prefixes matched against g_cpc_current.cpc_group (e.g. "B22F10/20"). A trailing "/" pins the main group.
# Semiconductors: H01L21 was moved to H10P in the CPC 2026 revision; g_cpc_current carries both, so we use the union.
FIELDS = {
    "robotics_automation": ["B25J", "G05B"],
    "additive_mfg": ["B33Y", "B22F10/", "B29C64/"],
    "machine_tools_forming_joining": ["B21", "B23", "B24", "B26", "B30"],
    "material_handling": ["B65G", "B66C", "B66F"],
    "semiconductor_fab": ["H01L21/", "H10P", "G03F", "C30B", "B81C"],
}
LABELS = {
    "robotics_automation": "Robotics & automation",
    "additive_mfg": "Additive manufacturing",
    "machine_tools_forming_joining": "Machine tools, forming & joining",
    "material_handling": "In-plant material handling",
    "semiconductor_fab": "Semiconductor fab equipment & processes",
}


# ---------------------------------------------------------------- data
def field_patents():
    """patent_id x field for utility patents in the warehouse with filing years 2015..2024 (any-CPC rule)."""
    pats = wh.read("patents").filter(pl.col("filing_year").is_between(2015, 2024)).select(
        "patent_id", "filing_year", "filing_date", "grant_date")
    cpc = scan("g_cpc_current").select("patent_id", "cpc_group").join(pats.select("patent_id"), on="patent_id", how="semi")
    parts = []
    for f, prefixes in FIELDS.items():
        cond = pl.any_horizontal([pl.col("cpc_group").str.starts_with(p) for p in prefixes])
        parts.append(cpc.filter(cond).select("patent_id").unique().with_columns(field=pl.lit(f)))
    fp = pl.concat(parts).collect(engine="streaming")
    out = fp.join(pats.collect(), on="patent_id", how="inner")
    print(f"  field x patent rows: {fp.height:,}; after join to warehouse patents: {out.height:,}")
    return out


def field_geo(fp):
    """field x patent x CBSA (or NONMETRO) with fractional US weight, filing years 2016..2021."""
    geo = wh.read("geo").select("patent_id", "cbsa_code", "cbsa_title", "weight").collect()
    keep = fp.filter(pl.col("filing_year").is_in(YEARS)).select("field", "patent_id", "filing_year")
    g = keep.join(geo, on="patent_id", how="inner").with_columns(
        cbsa_code=pl.col("cbsa_code").fill_null("NONMETRO"), cbsa_title=pl.col("cbsa_title").fill_null("Non-metro US"))
    n_pat = keep.height
    n_us = g.select("field", "patent_id").unique().height
    w_cbsa = g.filter(pl.col("cbsa_code") != "NONMETRO")["weight"].sum() / g["weight"].sum()
    print(f"  field x patent (2016-21): {n_pat:,}; with >=1 US inventor: {n_us:,} ({n_us / n_pat:.1%})")
    print(f"  US fractional weight matched to a CBSA: {w_cbsa:.2%} (rest = NONMETRO bucket)")
    return g


# ---------------------------------------------------------------- metrics
def compare(a, b, names, eligible=None):
    """a, b: arrays of CBSA weights (same index; last item may be NONMETRO). Returns the Test 1 metrics."""
    sa, sb = a / a.sum(), b / b.sum()
    metro = np.array([n != "NONMETRO" for n in names])
    elig = (a >= MIN_N) & (b >= MIN_N) & metro if eligible is None else eligible
    rho = spearmanr(sa[elig], sb[elig]).correlation if elig.sum() >= 5 else np.nan
    ta = set(np.argsort(-np.where(metro, sa, -1))[:10])
    tb = set(np.argsort(-np.where(metro, sb, -1))[:10])
    d = np.where(metro, sb - sa, 0)
    i = int(np.argmax(np.abs(d)))
    return dict(spearman=rho, n_metros_spearman=int(elig.sum()), top10_overlap=len(ta & tb),
                max_abs_change_pp=100 * abs(d[i]), max_change_signed_pp=100 * d[i], max_change_cbsa=names[i],
                churn=0.5 * np.abs(sb - sa).sum())


def noise(sub, names, rng):
    """Split the patents of one period into two random halves N_SPLITS times; metrics between halves.
    Also a bootstrap version: two full-size resamples with replacement (same sample size as the real comparison)."""
    pids = sub["patent_id"].unique().sort()
    pidx = {p: i for i, p in enumerate(pids.to_list())}
    nidx = {n: i for i, n in enumerate(names)}
    rows = np.array([pidx[p] for p in sub["patent_id"].to_list()])
    cols = np.array([nidx[n] for n in sub["cbsa_code"].to_list()])
    M = sparse.csr_matrix((sub["weight"].to_numpy(), (rows, cols)), shape=(len(pids), len(names)))
    full = np.asarray(M.sum(axis=0)).ravel()
    metro = np.array([n != "NONMETRO" for n in names])
    # same metro set as the real comparison would use for this period: >=MIN_N in the full period
    elig = (full >= MIN_N) & metro
    half, boot = [], []
    for _ in range(N_SPLITS):
        m = rng.random(len(pids)) < 0.5
        a = np.asarray(M[m].sum(axis=0)).ravel()
        b = np.asarray(M[~m].sum(axis=0)).ravel()
        half.append(compare(a, b, names, eligible=elig))
        c1 = np.bincount(rng.integers(0, len(pids), len(pids)), minlength=len(pids))
        c2 = np.bincount(rng.integers(0, len(pids), len(pids)), minlength=len(pids))
        boot.append(compare(M.T @ c1, M.T @ c2, names, eligible=elig))
    return pl.DataFrame(half), pl.DataFrame(boot)


def summarize(df, prefix):
    out = {}
    for m in ["spearman", "top10_overlap", "churn"]:
        v = df[m].drop_nans().drop_nulls().to_numpy()
        if v.size == 0:  # too few metros for any split (tiny field-period)
            out[f"{prefix}_{m}_p05"] = out[f"{prefix}_{m}_median"] = out[f"{prefix}_{m}_p95"] = float("nan")
            continue
        out[f"{prefix}_{m}_p05"], out[f"{prefix}_{m}_median"], out[f"{prefix}_{m}_p95"] = np.percentile(v, [5, 50, 95])
    return out


def period_weights(g, years):
    return g.filter(pl.col("filing_year").is_in(list(years)))


def run_field(g, field, rng):
    gf = g.filter(pl.col("field") == field)
    titles = dict(gf.select("cbsa_code", "cbsa_title").unique("cbsa_code").iter_rows())
    names = sorted(titles)
    periods = [(str(y), [y]) for y in YEARS] + [(f"{a}-{b}", [a, b]) for a, b in WINDOWS]

    vec, noise_sum, tops = {}, {}, []
    for label, ys in periods:
        sub = period_weights(gf, ys)
        s = sub.group_by("cbsa_code").agg(pl.col("weight").sum())
        d = dict(s.iter_rows())
        vec[label] = np.array([d.get(n, 0.0) for n in names])
        h, b = noise(sub.select("patent_id", "cbsa_code", "weight"), names, rng)
        noise_sum[label] = {**summarize(h, "noise_half"), **summarize(b, "noise_boot"),
                            "n_patents_us_frac": float(vec[label].sum())}
        sh = vec[label] / vec[label].sum()
        order = [i for i in np.argsort(-sh) if names[i] != "NONMETRO"][:10]
        tops += [dict(field=field, period=label, rank=r + 1, cbsa_code=names[i], cbsa_title=titles[names[i]],
                      share_pct=100 * sh[i], frac_patents=vec[label][i]) for r, i in enumerate(order)]

    # "gap2" = year t vs t+2: matches the ~18-24 month data lag (how wrong is a two-year-old map?)
    steps = [("annual", str(y), str(y + 1)) for y in YEARS[:-1]] + \
            [("gap2", str(y), str(y + 2)) for y in YEARS[:-2]] + \
            [("2yr", f"{a[0]}-{a[1]}", f"{b[0]}-{b[1]}") for a, b in zip(WINDOWS, WINDOWS[1:])]
    rows = []
    for kind, p0, p1 in steps:
        m = compare(vec[p0], vec[p1], names)
        m["max_change_cbsa"] = titles[m["max_change_cbsa"]]
        # noise band for a step = the two periods' benchmarks averaged
        nz = {k: (noise_sum[p0][k] + noise_sum[p1][k]) / 2 for k in noise_sum[p0] if k.startswith("noise")}
        rows.append(dict(field=field, step_type=kind, period_from=p0, period_to=p1,
                         n_from=noise_sum[p0]["n_patents_us_frac"], n_to=noise_sum[p1]["n_patents_us_frac"], **m, **nz))
    return rows, tops


# ---------------------------------------------------------------- censoring
def censoring(fp):
    """Grants by filing year per field, plus estimated completeness of each filing year:
    share of the 2016 cohort granted within the time the later cohort has had (filing date -> DATA_END)."""
    end = pl.lit(DATA_END).str.to_date()
    allp = wh.read("patents").filter(pl.col("filing_year").is_between(2015, 2024)).select(
        "patent_id", "filing_year", "filing_date", "grant_date").collect().with_columns(field=pl.lit("all_patents"))
    d = pl.concat([fp.select(allp.columns), allp]).with_columns(lag=(pl.col("grant_date") - pl.col("filing_date")).dt.total_days())
    counts = d.group_by("field", "filing_year").agg(n=pl.len())
    rows = []
    for f in d["field"].unique().to_list():
        ref = np.sort(d.filter((pl.col("field") == f) & (pl.col("filing_year") == 2016))["lag"].to_numpy())
        for y in range(2016, 2025):
            avail = (np.datetime64(DATA_END) - np.datetime64(f"{y}-07-01")).astype(int)  # mid-year cohort
            rows.append(dict(field=f, filing_year=y, est_completeness=np.searchsorted(ref, avail, side="right") / len(ref)))
    out = counts.join(pl.DataFrame(rows), on=["field", "filing_year"]).sort("field", "filing_year")
    base = out.filter(pl.col("filing_year").is_between(2017, 2019)).group_by("field").agg(n_1719=pl.col("n").mean())
    out = out.join(base, on="field").with_columns(index_vs_2017_19=pl.col("n") / pl.col("n_1719"))
    return out


# ---------------------------------------------------------------- plots
def plot_censoring(c):
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 4.5))
    blues = plt.cm.Blues(np.linspace(0.35, 0.9, len(FIELDS)))
    for col, f in zip(blues, FIELDS):
        s = c.filter(pl.col("field") == f)
        ax.plot(s["filing_year"], s["index_vs_2017_19"], color=col, marker="o", ms=3, label=LABELS[f])
    s = c.filter(pl.col("field") == "all_patents")
    ax.plot(s["filing_year"], s["index_vs_2017_19"], color="#d95f02", lw=2.2, label="All utility patents")
    ax.axvspan(2021.5, 2024.5, color="0.9", zorder=0)
    ax.text(2023, 0.95, "excluded\n(incomplete)", ha="center", fontsize=8, color="0.4")
    ax.axhline(1, color="0.6", lw=0.8)
    ax.set_xlabel("US filing year")
    ax.set_ylabel("Granted patents (2017-19 average = 1)")
    ax.set_title("Granted patents by filing year (data through Dec 2025)")
    ax.legend(fontsize=7, frameon=False, loc="lower left")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "censoring_by_field.png", dpi=150)
    plt.close(fig)


def plot_spearman(m, step_type="annual", suffix=""):
    import matplotlib.pyplot as plt
    for f in FIELDS:
        s = m.filter((pl.col("field") == f) & (pl.col("step_type") == step_type))
        x = np.arange(s.height)
        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.fill_between(x, s["noise_half_spearman_p05"], s["noise_half_spearman_p95"], color="#c6dbef", step=None,
                        label="Noise, half-split (5-95%)")
        ax.fill_between(x, s["noise_boot_spearman_p05"], s["noise_boot_spearman_p95"], color="#6baed6", alpha=0.6,
                        label="Noise, bootstrap same size (5-95%)")
        ax.plot(x, s["spearman"], color="#08306b", marker="o", lw=2, label="Observed, " + ("consecutive years" if step_type == "annual" else "two years apart"))
        for xi, (r, n) in enumerate(zip(s["spearman"], s["n_metros_spearman"])):
            ax.annotate(f"{r:.2f}\n({n} metros)", (xi, r), textcoords="offset points", xytext=(0, 8), ha="center", fontsize=7)
        ax.set_xticks(x)
        ax.set_xticklabels([f"{a}→{b}" for a, b in zip(s["period_from"], s["period_to"])])
        ax.set_ylim(min(0.3, float(np.nanmin(s["noise_half_spearman_p05"])) - 0.05), 1.05)
        ax.set_xlabel("Filing-year comparison")
        ax.set_ylabel("Rank correlation of metro shares")
        ax.set_title(LABELS[f], fontsize=11)
        ax.legend(fontsize=7, frameon=False, loc="lower left")
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        fig.tight_layout()
        fig.savefig(OUT / f"spearman{suffix}_{f}.png", dpi=150)
        plt.close(fig)


def main(max_lag_days=None):
    """max_lag_days: robustness run keeping only patents granted within this many days of filing, so every
    filing year 2016-2021 has the same observation window (removes differential right-censoring)."""
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(SEED)
    print("Field membership (any CPC)...")
    fp = field_patents()
    if max_lag_days is not None:
        n0 = fp.height
        fp = fp.filter((pl.col("grant_date") - pl.col("filing_date")).dt.total_days() <= max_lag_days)
        print(f"  equal-window run: kept {fp.height:,} of {n0:,} field x patent rows (lag <= {max_lag_days} days)")
        g = field_geo(fp)
        rows = []
        for f in FIELDS:
            rows += run_field(g, f, rng)[0]
        m = pl.DataFrame(rows)
        m.write_csv(OUT / "stability_metrics_test1_equal_window.csv")
        return m, None
    print(fp.group_by("field").agg(pl.len()).sort("field"))
    c = censoring(fp)
    c.write_csv(OUT / "censoring_by_field.csv")
    plot_censoring(c)
    g = field_geo(fp)
    rows, tops = [], []
    for f in FIELDS:
        print(f"Metrics: {f}")
        r, t = run_field(g, f, rng)
        rows += r
        tops += t
    m = pl.DataFrame(rows)
    m.write_csv(OUT / "stability_metrics_test1.csv")
    pl.DataFrame(tops).write_csv(OUT / "top10_test1.csv")
    plot_spearman(m)
    plot_spearman(m, "gap2", "_gap2")
    return m, c


if __name__ == "__main__":
    import sys
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
