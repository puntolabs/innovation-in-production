"""Write outputs/REPORT.docx from the stability outputs (src/pgpub.py, src/stability_apps.py).

    python3 -m src.report_stability

Numbers in the table are read from the CSVs; the findings text is written by hand from those numbers.
"""
import polars as pl
from docx import Document
from docx.shared import Inches, Pt

from src import config
from src.stability import FIELDS, LABELS

OUT = config.ROOT / "outputs"

FINDINGS = [
    "Metro shares move more than sampling noise almost every year. In 39 of 40 field-year steps (2016→2024), churn "
    "(share of activity that changes metro) is above the 95th percentile of the noise benchmark. The top-10 list "
    "moves much less: on average 5.0 (material handling) to 9.4 (semiconductors) of the top 10 stay, within about "
    "1.7 metros of what noise alone produces. Membership of the top group is fairly stable; each metro's share "
    "moves by several points.",
    "A two-year-old map is only slightly worse than a one-year-old one. Comparing year t with t+2 (the data lag) "
    "gives median churn of 0.17 in semiconductors (t+1: 0.16), 0.25 in robotics (0.24) and 0.31 in machine tools "
    "(0.29). In granted patents, rank correlation drops by at most 0.08 from a one- to a two-year gap.",
    "Semiconductors show no recent break. Measured as churn beyond noise, the step into 2024 is inside the range of "
    "earlier steps in all three comparisons (e.g. 0.07 vs earlier max 0.10). The largest 2023→2024 move is San Jose "
    "−6.1 pp (Albany +2.7 pp); earlier one-year swings were as large (San Jose +9.4 pp in 2022→2023, Albany −9.0 pp "
    "in 2019→2020). With the any-code rule the field shrinks in 2026 publications (see caveats), so that variant is "
    "not used for this conclusion.",
    "Robotics and machine tools show a recent break, but in robotics it rests largely on two firms. Churn beyond "
    "noise in the step into 2024 exceeds every earlier step in all three comparisons (robotics 0.12 vs earlier max "
    "0.09; machine tools 0.13 vs 0.11). Robotics' two biggest movers are firm stories: San Jose +6.2 pp is robot "
    "hardware (B25J 22.5 → 72.9 applications; control systems G05B 26.4 → 24.2), with Figure AI the largest "
    "contributor (+17 of +48 applications, 35%) and the rest spread over Toyota Research Institute, NVIDIA, Honda, "
    "Intrinsic and Collaborative Robotics; Orlando (+28 applications) is entirely Digital Global Systems "
    "(0 → 32), mostly control systems (26 of 33 main codes in G05B13). Without both firms the robotics break is at "
    "the edge (0.093 vs 0.092 year-on-year) or inside the range (t vs t+2). Material handling exceeds the earlier "
    "range in 2 of 3 comparisons and additive manufacturing in 1 of 3, both on 170–370 applications a year.",
    "Annual rankings from published applications are thin. With the 19-month window and the main-code rule, fields "
    "have about 170–960 US applications per year; at most 9 metros reach 20 applications, and none or one in "
    "additive manufacturing and material handling, so their rank correlation cannot be computed. Use two-year "
    "windows or granted patents for those fields.",
]

CAVEATS = [
    "Publication lag: the 18-month rule does not hold. Only 53% of a priority cohort with US inventors is "
    "published within 19 months (81% by 4 years, 93% by 6), mainly because of PCT national-phase entries and "
    "continuations. Tests 1–2 therefore count, for every cohort alike, only applications published within 19 months; "
    "priority 2025 is excluded.",
    "The 19-month subset is a consistent but not unbiased lens: in 2016–19 its metro ranking matches the full "
    "eventual ranking (Spearman 0.83–0.98) but differs from late publishers by more than noise "
    "(e.g. Albany's semiconductor share is 5.2 pp lower in the subset).",
    "Classification: CPC codes as assigned at publication (PatentsView pg_cpc_at_issue), which are identical to the "
    "weekly-file codes on all 33,981 publications of the 5 overlap weeks. PatentsView 'current' CPC was not used "
    "because it adds codes to older applications over time. Main CPC code is the primary rule.",
    "CPC 2026 revision: from March 2026, publications are coded in the new H10 scheme; the share of publications in "
    "the semiconductor field drops from about 2.8% to 2.0% under the any-code rule (1.3% to 1.2% under the main-code "
    "rule), while the share with any H01L/H10 code is unchanged (~8%). This affects 2024 priorities from July "
    "onwards and Test 3.",
    "PatentsView gap: pg_us_rel_doc is empty for 29 publication weeks (Aug 2017, Jul–Oct 2020, Jan–Mar 2021). "
    "US provisional/parent claims were filled from granted patents; about 5–10% of 2019–2020 priorities may "
    "still carry a too-late priority date.",
    "Not published: applications with a non-publication request (US-only filers) and those abandoned before "
    "publication never appear.",
    "Inventor location is not plant location. Geography is inventor city + state matched to county "
    "(99.3% of US inventor weight matched; 97.6% to a CBSA; weekly rows 95.6%).",
    "Firm attribution: organizations are the non-inventor applicants (PatentsView pg_applicant_not_disambiguated, "
    "91–95% of publications; weekly files 95%), names normalised but not disambiguated (outputs/firms_robotics_*.csv). "
    "PatentsView's assignee table covers only ~34% of publications and was not used.",
    "Small fields: additive manufacturing and material handling rankings are dominated by sampling noise; "
    "the noise benchmark (bootstrap, same sample size) is reported next to every metric.",
    "Test 3 counts by publication date ('disclosed in'), not invention date: Jan–Nov 2026 vs Jan–Nov 2025 "
    "publications. Churn is above noise in every field (semiconductors: San Jose −8.4 pp), but the 2026 CPC "
    "revision falls inside this comparison.",
]


def table_rows():
    m = pl.read_csv(OUT / "stability_metrics.csv", infer_schema_length=0).filter(pl.col("rule") == "main")
    num = ["spearman", "churn", "noise_boot_churn_median", "noise_boot_churn_p95", "top10_overlap",
           "noise_boot_top10_overlap_median", "n_to", "n_metros_spearman"]
    m = m.with_columns([pl.col(c).cast(pl.Float64) for c in num])
    rb = pl.read_csv(OUT / "recent_break.csv", infer_schema_length=0).filter(pl.col("rule") == "main")
    t3 = pl.read_csv(OUT / "partial_2025_2026.csv", infer_schema_length=0).filter(pl.col("rule") == "main")
    rows = []
    for f in FIELDS:
        a = m.filter((pl.col("field") == f) & (pl.col("step_type") == "annual"))
        g = m.filter((pl.col("field") == f) & (pl.col("step_type") == "gap2"))
        rho = g.filter(pl.col("spearman").is_not_nan())
        rho_txt = (f"{rho['spearman'].median():.2f} ({int(rho['n_metros_spearman'].median())})"
                   if rho.height else "n/a")
        br = rb.filter(pl.col("field") == f)
        n_out = br.filter(pl.col("churn_excess_outside") == "true").height
        flags = [f"{n_out} of {br.height}"]
        t = t3.filter(pl.col("field") == f).row(0, named=True)
        rows.append([
            LABELS[f],
            f"{a['n_to'].median():.0f}",
            rho_txt,
            f"{g['top10_overlap'].mean():.1f} ({g['noise_boot_top10_overlap_median'].mean():.0f})",
            f"{g['churn'].median():.2f} ({g['noise_boot_churn_median'].median():.2f})",
            flags[0],
            f"{float(t['churn']):.2f} ({float(t['noise_boot_churn_median']):.2f})",
        ])
    return rows


def main():
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(9.5)
    doc.add_heading("How stable is the geography of US advanced-manufacturing invention?", level=1)
    doc.add_paragraph(
        "US metro (CBSA) shares of published patent applications by priority year, 2016–2024, five fields; "
        "PatentsView pre-grant publications (to Dec 2025) + USPTO weekly files (Jan–Nov 2026). Fractional inventor "
        "counts, US inventors only; main CPC code; only applications published within 19 months of priority. "
        "Noise benchmark = two bootstrap resamples of the same period (200 draws). Measures movement up to 2024 only.")

    hdr = ["Field", "US apps / year", "Rank corr. t→t+2, median (metros)", "Top-10 kept t→t+2 (noise)",
           "Churn t→t+2 (noise)", "Latest step: churn above noise beyond all earlier steps", "Disclosed 2026 vs 2025: churn (noise)"]
    rows = table_rows()
    tbl = doc.add_table(rows=1, cols=len(hdr))
    tbl.style = "Light Grid Accent 1"
    for i, h in enumerate(hdr):
        tbl.rows[0].cells[i].text = h
    for r in rows:
        cells = tbl.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = v
    for row in tbl.rows:
        for c in row.cells:
            for p in c.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(8)
    doc.add_paragraph("Churn = half the sum of absolute share changes across metros (0 = identical, 1 = no overlap). "
                      "Noise = median of the same metric between two resamples of one period. Latest-step column: number of "
                      "comparison types (t→t+1, t→t+2, two-year window) in which churn minus noise for the step into 2024 "
                      "exceeds every earlier step.").runs[0].font.size = Pt(8)

    doc.add_heading("Findings", level=2)
    for f in FINDINGS:
        doc.add_paragraph(f, style="List Number")
    doc.add_heading("Caveats", level=2)
    for c in CAVEATS:
        doc.add_paragraph(c, style="List Bullet")

    doc.add_page_break()
    doc.add_heading("Charts", level=2)
    doc.add_paragraph("Completeness: applications published so far by priority month, and publication lag.")
    doc.add_picture(str(OUT / "completeness_by_priority_month.png"), width=Inches(6.5))
    for f in FIELDS:
        doc.add_picture(str(OUT / f"spearman_apps_{f}.png"), width=Inches(6.5))
    doc.add_paragraph("Files: stability_metrics.csv, top10_by_field_period.csv, recent_break.csv, "
                      "recent_movers_by_field.csv, partial_2025_2026.csv, window_validation.csv, "
                      "source_consistency.csv, completeness_by_priority_month.csv. Code: src/weekly.py, src/pgpub.py, "
                      "src/stability_apps.py.")
    doc.save(OUT / "REPORT.docx")
    for r in rows:
        print(" | ".join(r))


if __name__ == "__main__":
    main()
