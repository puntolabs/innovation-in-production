"""Word report for the OpenAlex feasibility test (reads the cached results of src/openalex.py).

    python3 -m src.openalex_report      -> docs/OpenAlex feasibility test.docx
                                           data/reference/taxonomy/openalex_topic_map.csv (kept topics per field)
"""
import json
import pickle

import polars as pl
from docx import Document
from docx.shared import Pt, RGBColor

from src import config
from src import openalex as oa

DOC = config.ROOT / "docs" / "OpenAlex feasibility test.docx"

VERDICT = {
    "6.1": ("Usable, different (research) map",
            "Clean topics, ~2,000 US papers a year, no publication lag. Papers point to university robotics hubs "
            "(Boston, Pittsburgh, Atlanta, Ann Arbor); patents to company hubs (San Jose, San Francisco, Detroit, Austin)."),
    "6.2": ("Usable, different (research) map",
            "Clean topics and good volume, but the paper map is national labs and universities (Knoxville/ORNL, "
            "State College, Albuquerque, College Station); only 2 of the patent top 10 overlap."),
    "6.3": ("Usable, different (research) map (thin)",
            "Very clean topics but only ~600 US papers a year; Knoxville and Columbus (ORNL, Ohio State/EWI) lead "
            "papers, Milwaukee and Chicago lead patents. Rank correlation with patents ~0."),
    "6.4": ("Not usable", "No OpenAlex topic covers packaging or handling equipment; the two clean topics "
                          "(conveyors, elevators) have ~5 US papers a year."),
    "6.5": ("Not usable", "Clean but narrow topics (gears/bearings, hydraulics, tribology), ~190 US papers a year; "
                          "one lab (Purdue, 13%) dominates the ranking."),
    "6.6": ("Not usable", "No clean topic (best 0.67, textiles only); nothing on paper or printing machinery."),
    "chips": ("Usable as a recent signal (narrow scope)",
              "Closest to the patent map (rank correlation 0.46, 6 of 10 top metros shared, San Jose ~25% in both) and "
              "56% of papers have a company author. Covers lithography and 3D integration only (~500 papers a year)."),
    "batteries": ("Usable, different (research) map",
                  "Largest and cleanest field (~3,000 US papers a year, precision 0.9+). Rankings are stable and change "
                  "can be measured, but the map differs: Detroit has 30% of patents and 3% of papers; Chicago (Argonne) "
                  "leads papers."),
    "materials": ("Usable, different (research) map (thin)",
                  "Clean metallurgy topics, ~400 US papers a year; paper and patent rankings are unrelated "
                  "(negative rank correlation)."),
    "biomfg": ("Usable, different (research) map (thin)",
               "Only 2 clean topics (metabolic engineering, biofuels), ~430 US papers a year; 6 of 10 top metros shared "
               "with patents but rank correlation low."),
    "drones": ("Not usable", "No clean topic: the 'UAV' topic is mostly wireless networks and edge computing "
                             "(precision 0.40)."),
}


def tbl(doc, header, rows, widths=None, size=8):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = str(h)
        for p in c.paragraphs:
            for r in p.runs:
                r.font.bold = True
                r.font.size = Pt(size)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = "" if v is None else str(v)
            for p in cells[i].paragraphs:
                for r in p.runs:
                    r.font.size = Pt(size)
    return t


def fmt(x, d=0, pct=False):
    if x is None or x != x:
        return "–"
    return f"{x:.{d}f}" + ("%" if pct else "")


def summary(r):
    prec = pl.read_parquet(oa.RAW / "precision.parquet")
    kt = oa.kept_topics()
    py = r["per_year"]
    month = r["month"].with_columns(m=pl.col("month").dt.month())
    rows = []
    for f, spec in oa.FIELDS.items():
        p = prec.filter(pl.col("field") == f, pl.col("topic").is_in(kt[f]))
        yr = {y: c for y, c in py.filter(pl.col("field") == f).select("year", "us_works").iter_rows()}
        mm = month.filter(pl.col("field") == f, pl.col("m") != 1)   # January = year-only dates, left out
        miss_23 = mm.filter(pl.col("month").dt.year() == 2023).select(pl.col("no_inst").sum() / pl.col("all").sum()).item()
        miss_rec = mm.filter(pl.col("month") >= pl.date(2026, 6, 1)).select(
            pl.col("no_inst").sum() / pl.col("all").sum()).item()
        ind = r["industry"].filter(pl.col("field") == f).row(0, named=True)
        c = r["comparison"].filter(pl.col("field") == f).row(0, named=True)
        rc = r["recent"].filter(pl.col("field") == f).row(0, named=True)
        rows.append(dict(field=f, label=spec["label"], n_topics=len(kt[f]), precision=p["prec"].mean(),
                         y2023=yr.get(2023), y2024=yr.get(2024), y2025=yr.get(2025), y2026=yr.get(2026),
                         company=ind["pct_company"], only_edu=ind["pct_only_edu_facility"],
                         miss_2023=100 * miss_23, miss_recent=100 * miss_rec,
                         rho=c["spearman_10_either"], rho_n=c["metros_10plus_either"], top10=c["top10_overlap"],
                         churn=rc["churn"], churn_noise95=rc["noise_boot_churn_p95"],
                         top10_2524=rc["top10_overlap"], top10_noise05=rc["noise_boot_top10_overlap_p05"],
                         verdict=VERDICT[f][0], why=VERDICT[f][1]))
    return pl.DataFrame(rows)


def main():
    r = pickle.load(open(oa.RAW / "results.pkl", "rb"))
    s = summary(r)
    prec = pl.read_parquet(oa.RAW / "precision.parquet")
    kt = oa.kept_topics()
    topics = {t["id"].split("/")[-1]: t for t in json.load(open(oa.RAW / "topics.json"))}
    use = oa.usage()

    # editable topic map (the one CSV this test writes)
    tm = prec.with_columns(kept=pl.struct("field", "topic").map_elements(
        lambda x: x["topic"] in kt[x["field"]], return_dtype=pl.Boolean),
        subfield=pl.col("topic").map_elements(lambda t: topics[t]["subfield"]["display_name"], return_dtype=pl.String))
    tm = tm.with_columns(note=pl.when(pl.col("field").is_in(list(oa.NO_CLEAN_MATCH)) & pl.col("kept"))
                         .then(pl.lit("no clean match; kept for reporting only")).otherwise(pl.lit("")))
    tm.select("field", "topic", pl.col("name").alias("topic_name"), "subfield", pl.col("n").alias("sample_n"),
              pl.col("prec").round(2).alias("precision"), "kept", "note").sort("field", "precision", descending=[False, True]
              ).write_csv(config.REFERENCE_DIR / "taxonomy" / "openalex_topic_map.csv")

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(10)
    doc.add_heading("OpenAlex feasibility test: can research papers show where production-technology innovation "
                    "happens, and how recently?", 0)
    doc.add_paragraph("Punto Labs · Innovation agenda · work in progress, 27 Nov 2026. Code: src/openalex.py, "
                      "src/openalex_report.py. Cached API responses: data/raw/openalex/.")

    doc.add_heading("Bottom line", 1)
    for b in [
        "OpenAlex is timely: papers appear with almost no lag, unlike patents' 18-month publication lag. The share of "
        "records with no institution rises from ~10% (2023) to ~15% (Jun–Nov 2026), so the latest months lose a few "
        "percent of papers to missing affiliations. That is a small, fixable under-count, not a censoring problem. "
        "Robotics is the worst case (12% → 20%).",
        "But it draws a different map. US paper rankings by metro correlate weakly with patent rankings "
        "(Spearman −0.3 to 0.46; typically 0.2–0.4). Papers point to universities and national labs (Oak Ridge/Knoxville, "
        "Purdue/Lafayette, Argonne/Chicago, Texas A&M, Penn State); patents point to company clusters (Detroit, San Jose, "
        "Milwaukee, Hartford). Only 4–25% of papers have a company author, except chip fabrication (56%).",
        "So OpenAlex does not answer our question better than patents. It adds a research stage (U6: lab vs workshop vs "
        "factory), and for batteries, robotics and additive manufacturing it is big enough to track year-on-year "
        "change in the research map. Chip fabrication is the only field where papers look like an early proxy for the "
        "patent map, and it covers lithography and 3D integration only.",
        "Coverage gaps: no clean OpenAlex topic for drones, textile/paper/printing machinery (6.6) or "
        "material handling and packaging (6.4); 6.5 is too thin.",
    ]:
        doc.add_paragraph(b, style="List Bullet")

    doc.add_heading("Results per field", 1)
    tbl(doc, ["Field", "Topics kept", "Precision", "US papers 2023 / 24 / 25 / 26*", "% with company author",
              "% no institution (2023 → Jun–Nov 2026)", "Rank corr. with patents (metros)", "Top-10 overlap",
              "Verdict"],
        [[f"{x['field']} {x['label']}", x["n_topics"], fmt(x["precision"], 2),
          f"{x['y2023']} / {x['y2024']} / {x['y2025']} / {x['y2026']}", fmt(x["company"], 0, True),
          f"{fmt(x['miss_2023'], 0, True)} → {fmt(x['miss_recent'], 0, True)}",
          f"{fmt(x['rho'], 2)} ({x['rho_n']})", f"{x['top10']}/10", x["verdict"]] for x in s.iter_rows(named=True)])
    doc.add_paragraph("* 2026 = Jan–Nov. US papers = articles, conference papers and preprints whose primary topic is a "
                      "kept topic and with ≥1 US institution. Precision = mean share of on-topic works in a 30-work "
                      "random sample per kept topic. % no institution = global works in the kept topics with no "
                      "institution at all, January left out (year-only dates pile up on 1 Jan). Rank correlation = "
                      "Spearman of metro shares, 2023–2024 pooled, metros with ≥10 papers or ≥10 patent applications.")
    for x in s.iter_rows(named=True):
        p = doc.add_paragraph()
        p.add_run(f"{x['field']} {x['label']} — {x['verdict']}. ").bold = True
        p.add_run(x["why"])

    doc.add_heading("1. Field mapping: candidate topics and precision", 1)
    doc.add_paragraph("Candidates were picked from the full list of 4,516 OpenAlex topics (name, keywords, subfield). "
                      "For each, 30 random works (2019+, primary topic = that topic) were labelled from title and abstract "
                      "against a written definition of our field (the CPC scope of Marti's subcategory). Rule: keep "
                      "topics with precision ≥ 0.7. The editable result is data/reference/taxonomy/openalex_topic_map.csv. "
                      "'Materials processing' was defined as 4.1 Metals & metallurgy (B22, C21, C22) for this test.")
    rows = []
    for x in prec.sort("field", "prec", descending=[False, True]).iter_rows(named=True):
        rows.append([x["field"], x["topic"], x["name"], fmt(x["prec"], 2),
                     "kept" if x["topic"] in kt[x["field"]] and x["field"] not in oa.NO_CLEAN_MATCH
                     else ("best available, no clean match" if x["topic"] in kt[x["field"]] else "")])
    tbl(doc, ["Field", "Topic", "Topic name", "Precision", "Decision"], rows, size=7)
    doc.add_paragraph("What the off-topic works were: supercapacitors (T10179), antibody therapeutics (T11016), "
                      "warehouse layout optimisation (T11814), generic motor diagnostics (T10220), hydro-turbine "
                      "cavitation (T11202), organ-on-chip (T11190), laser physics (T10732), UAV networking (T11133), "
                      "device physics without a fabrication angle (T11853, T10472, T10781).")

    doc.add_heading("2. Recency and completeness", 1)
    doc.add_paragraph("US papers per year hold steady or grow through 2026, which is already at or above 2025 for "
                      "most fields with a month to go, so there is no visible publication lag. Missing affiliations do rise in the latest months "
                      "(table below), so recent shares carry a few points of under-count. Global share of works "
                      "with no institution, by month (January left out):")
    m = r["month"].filter(pl.col("month").dt.month() != 1).with_columns(
        q=pl.col("month").dt.year().cast(str) + "-Q" + ((pl.col("month").dt.month() - 1) // 3 + 1).cast(str))
    q = m.group_by("field", "q").agg((100 * pl.col("no_inst").sum() / pl.col("all").sum()).alias("v")).sort("q")
    qs = q["q"].unique().sort().to_list()
    rows = []
    for f in oa.FIELDS:
        d = dict(q.filter(pl.col("field") == f).select("q", "v").iter_rows())
        rows.append([f] + [fmt(d.get(k), 0) for k in qs])
    tbl(doc, ["Field"] + qs, rows, size=7)
    h = r["month"].with_columns(p=pl.col("month").dt.year().cast(str) + pl.when(pl.col("month").dt.month() > 6)
                                .then(pl.lit("H2")).otherwise(pl.lit("H1")))
    h = h.group_by("field", "p").agg(v=100 * (pl.col("us_any_author_missing") * pl.col("us_works")).sum()
                                     / pl.col("us_works").sum()).sort("p")
    ps = h["p"].unique().sort().to_list()
    doc.add_paragraph("US papers with at least one author lacking an institution (%), by half-year:")
    tbl(doc, ["Field"] + ps, [[f] + [fmt(dict(h.filter(pl.col("field") == f).select("p", "v").iter_rows()).get(k), 0)
                                     for k in ps] for f in oa.FIELDS if f != "6.4"], size=7)
    doc.add_paragraph("Flat for most fields. Robotics (9% in 2023 to ~20% in 2026) and drones (8% to 18%) rise in "
                      "2026, probably because these fields have many preprints whose affiliations are filled in "
                      "later. For those fields the latest months under-count US papers by roughly a tenth.")

    doc.add_heading("3. Industry vs academia", 1)
    tbl(doc, ["Field", "US papers 2023–26", "% ≥1 company author", "% only education / facility"],
        [[x["field"], x["works"], fmt(x["pct_company"], 1, True), fmt(x["pct_only_edu_facility"], 1, True)]
         for x in r["industry"].sort("field").iter_rows(named=True)])
    doc.add_paragraph("Institution type from OpenAlex (company, education, facility = labs incl. national labs, "
                      "government, healthcare, nonprofit). Authors from any country count.")

    doc.add_heading("4. Geography", 1)
    im = r["inst_match"]
    doc.add_paragraph(f"{im['n_us_inst']:,} US institutions; {fmt(im['pct_coords'], 1, True)} have coordinates; "
                      f"{fmt(im['pct_cbsa'], 1, True)} fall in a CBSA (county by point-in-polygon, Census 2020 "
                      "counties, 2023 CBSA delineation). Counts are fractional: each paper is split 1/n over its "
                      "authors and each author over their institutions; only US institutions are kept.")
    tbl(doc, ["Field", "US fractional papers", "% weight with coordinates", "% weight in a CBSA"],
        [[x["field"], fmt(x["us_weight"], 0), fmt(x["pct_inst_coords"], 1, True), fmt(x["pct_in_cbsa"], 1, True)]
         for x in r["match"].sort("field").iter_rows(named=True)])

    doc.add_heading("5. Comparison with patents, 2023–2024", 1)
    doc.add_paragraph("Patents = published applications, priority years 2023–2024, 19-month window, field by CPC "
                      "prefixes (any code), fractional US inventors, inventor city → county → CBSA (same rules as the "
                      "patent stability tests).")
    tbl(doc, ["Field", "Papers (frac.)", "Applications (frac.)", "Spearman, ≥10 either (n)", "Spearman, ≥20 both (n)",
              "Top-10 overlap"],
        [[x["field"], fmt(x["oa_frac_2023_24"], 0), fmt(x["pat_frac_2023_24"], 0),
          f"{fmt(x['spearman_10_either'], 2)} ({x['metros_10plus_either']})",
          f"{fmt(x['spearman'], 2)} ({x['metros_20plus_both']})", x["top10_overlap"]]
         for x in r["comparison"].iter_rows(named=True)])
    doc.add_paragraph("Top 10 metros, share of US total (%):")
    t = r["tops"]
    rows = []
    for f in ["6.1", "6.2", "6.3", "chips", "batteries", "materials", "biomfg"]:
        for src in ["papers", "patents"]:
            x = t.filter(pl.col("field") == f, pl.col("source") == src)
            rows.append([f, src, "; ".join(f"{a.split(',')[0].split('-')[0]} {b:.1f}"
                                          for a, b in zip(x["metro"], x["share_pct"]))])
    tbl(doc, ["Field", "Source", "Top 10"], rows, size=7)

    doc.add_heading("6. Recent signal: 2025 vs 2024 (papers)", 1)
    doc.add_paragraph("Same metrics as the patent tests. The noise benchmark compares two bootstrap resamples of "
                      "the same year (200 draws): observed movement inside the noise band means no detectable change. "
                      "Spearman needs ≥5 metros with ≥20 papers in both years.")
    tbl(doc, ["Field", "Papers 2024 / 2025", "Spearman (noise 5–50%)", "Top-10 overlap (noise 5%)",
              "Churn (noise 95%)", "Largest mover (pp)"],
        [[x["field"], f"{x['n_2024']:.0f} / {x['n_2025']:.0f}",
          f"{fmt(x['spearman'], 2)} ({fmt(x['noise_boot_spearman_p05'], 2)}–{fmt(x['noise_boot_spearman_median'], 2)})",
          f"{x['top10_overlap']} ({fmt(x['noise_boot_top10_overlap_p05'], 1)})",
          f"{fmt(x['churn'], 3)} ({fmt(x['noise_boot_churn_p95'], 3)})",
          f"{x['max_change_cbsa'].split(',')[0]} {x['max_change_signed_pp']:+.1f}"]
         for x in r["recent"].filter(~pl.col("field").is_in(["6.4"])).iter_rows(named=True)])
    doc.add_paragraph("Reading: robotics, batteries and additive manufacturing have rankings stable enough to read "
                      "change. Their 2025 churn sits just above the noise band, so there is some real movement "
                      "(e.g. San Jose +2.3 pp in robotics research), but it is small. Smaller fields (chips, "
                      "materials, biomanufacturing, 6.3) are close to the noise band. Year-on-year changes there "
                      "should be pooled over two years before reading them.")

    doc.add_heading("API usage", 1)
    tot = use.select(pl.col("calls").sum(), pl.col("usd").sum()).row(0)
    doc.add_paragraph(f"{tot[0]} calls, ${tot[1]:.3f} in total (1 credit = $0.0001 per list/group_by call). Run "
                      "without an API key: the anonymous daily budget is $0.10 per IP, while a free key gives $1/day. "
                      "Every response is cached, so re-running costs nothing. The topic list and month counts used "
                      "group_by. The US works pull (36,815 works, 185 pages) was the largest part.")
    doc.add_heading("Caveats", 1)
    for b in ["Primary topic only: a paper counts in one topic. Precision labels were made by an LLM from title and "
              "abstract (30 per topic); about ±0.15 sampling error per topic.",
              "Field definitions on the two sides differ (topics vs CPC prefixes). Part of the low correlation is "
              "scope, not geography, especially for chips (topics cover lithography/3D-IC, CPC covers all fab).",
              "Institution geography = the institution's main location (a company's HQ for corporate authors).",
              "'Materials processing' was taken as 4.1 Metals & metallurgy; Marti to confirm."]:
        doc.add_paragraph(b, style="List Bullet")
    doc.save(DOC)
    print(f"-> {DOC}")
    return s


if __name__ == "__main__":
    print(main().select("field", "precision", "y2025", "company", "miss_2023", "miss_recent", "rho", "top10", "verdict"))
