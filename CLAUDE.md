# CLAUDE.md — Innovation agenda (Punto Labs)

Read this first. Project documents are **Word files** in `docs/` (read them with python-docx, comments in word/comments.xml):
`The geography of US production technology.docx` (the two-pager: question, scope, comments from Vicky and Paula),
`Claude Code instructions - production technology app.docx` (how the current app was built, step by step),
`Claude Code instructions - production technology app, round 2.docx` and `…, round 3.docx`, `…, round 4.docx` (review changes), `Production technology app - build notes.docx` (numbers from the checks, open points; the Round 4 section is current), plus older ones (`Build plan.docx`,
`Use cases.docx`, `CET labeling guide.docx`, `Claude Code instructions - release sprint.docx`).
**Don't create .md documentation**: write docs as .docx (python-docx); this CLAUDE.md is the only .md (README.md points here).
Old markdown versions are in `docs/_archive_md/` (outdated, don't edit).

## The question
**Which US metro areas are generating innovation in production technologies today, and which of those technologies
does each place specialize in?** "Production technology" = innovation in how things are made (robots, factory automation,
additive manufacturing, machine tools, fabrication equipment and processes, biomanufacturing, materials processing, plus
strategic hardware such as drones and batteries). "Today" = inventions first filed May 2024 – April 2025.
Audiences: companies (where is my technology invented, who invents it, where are talent and partners?) and governments
(what is my region strong or specialized in? which regions lead?).
Output: one self-contained HTML page (`app/index.html`, Punto Labs house style), shared as work in progress for feedback.
**OpenAlex (research papers) is on hold**: the research layer is not in the app; don't import `src/openalex.py` there.

## Layout
```
research/                 agenda + Marti's taxonomy (Excel/Word) — read-only inputs
data/raw/                 PatentsView TSV(.zip) + USPTO weekly application zips (data/raw/weekly/) — never edit
data/processed/           apps.parquet (src/pgpub.py), weekly/ (src/weekly.py), prodtech_apps / prodtech_geo (src/prodtech.py)
data/reference/taxonomy/  editable CSVs: subclass_map, group_exceptions, prodtech_areas, prodtech_subcategories, prodtech_robot_types, ...
data/app/                 small tables the app reads: prodtech_metrics.parquet, prodtech_orgs.parquet (+ old app tables)
src/prodtech.py           CURRENT: window applications -> invention areas -> metros -> metrics + organizations (+ checks)
src/html_prodtech.py      CURRENT: embeds the data into app/template.html -> app/index.html (+ checks of the page)
app/template.html         CURRENT page: layout, style, logic (edit this; never edit app/index.html by hand)
app/screenshots/          screenshots of the current page
app/_archive_v1/          OLD dashboard (states/counties/years, granted patents) + story page; still builds, not updated
build_prodtech.py         CURRENT one command: tables + checks + app/index.html
build.py                  OLD granted-patent pipeline (taxonomy -> warehouse -> metrics); no longer builds any HTML
run_pipeline.py           OLDEST prototype. Keep, don't extend.
notebooks/                exploration + checks, numbered NN_name.ipynb
```

## Data model (the contract between steps)
| table | grain | columns |
|---|---|---|
| `data/processed/prodtech_apps.parquet` | application in the window | pgpub_id, source (patentsview/weekly), priority_date, published_date, main_cpc_group, subcategory_code, category_code, area_code (null for 2.x, 8.x, unmapped), robot_type (A1 only, R1–R7) |
| `data/processed/prodtech_geo.parquet` | application × US inventor | pgpub_id, county_fips5, cbsa_code, cbsa_title, cbsa_type, weight (1/n inventors; null cbsa = unmatched / outside a CBSA) |
| `data/app/prodtech_metrics.parquet` | metro (MSA) × technology, + US row (cbsa_code "US") | cbsa_code, cbsa_title, lat, lon, tech_level (area/subcategory/robot_type), tech_code, tech_name, area_code, in_scope, apps, metro_total, share_us, share_metro, lq, small, rank_share, rank_lq |
| `data/app/prodtech_orgs.parquet` | metro × invention area × top organization | cbsa_code, cbsa_title, area_code, cell_apps, small, share_no_org, top1_share, second_share, top2_share, concentration (one / two / many; null if small), rank, org, org_apps, org_share |

Invention areas are numbered (`display_code`) and listed from most to fewest US-inventor applications (1 = semiconductors,
7 = robotics); internal codes A1–A7 don't change. Technologies in the metrics: the 7 invention areas (A1–A7), all 38 subcategories (in_scope = False for 2.x and 8.x) and the
7 robotics types R1–R7 (`prodtech_robot_types.csv`: A1 applications by main CPC code, longest prefix wins). The page embeds
only the areas, the 30 subcategories inside them (2.x, 8.x and 6.1 are not embedded; 2.x/8.x count only in totals) and the
robotics types. Codes in the data are Marti's taxonomy codes (joins); the page shows `display_code` (numbered by invention
area in size order: 1.1 = Marti's 1.1, 2.1 = Marti's 5.1, 6.1 = Marti's 6.2, ...; robotics types have no number) and Marti's
code only in the hover. `cet_areas` and `spotlight_subcategory` (display codes) stay in `prodtech_areas.csv` but are not shown or embedded.
Upstream: `data/processed/apps.parquet` (one row per A1 publication, priority date, source) from `src/pgpub.py`;
weekly parquet from `src/weekly.py`; inventors / city lookup from `src/stability_apps.py`; applicant organizations from `src/firms.app_orgs()`.

## Methodology rules (don't change without asking)
- **Unit**: first publication (kind A1) of a US utility patent application. Sources: PatentsView pre-grant tables
  (publications through 2025-12-25) + USPTO weekly application files (after that, through 2026-11-26).
- **Time**: static window, not a filter: earliest priority date in `config.PRODTECH_WINDOW` (May 2024 – April 2025).
  Every application published by the latest weekly file counts, however long it took to publish (no publication-lag cutoff).
  The window end = last priority month with at least 19 months of publications (`recent_window.last_full_month`); the build
  stops if it isn't April 2025. Coverage is uneven: about 59% of May 2024 filings visible vs about 52% of April 2025
  (`outputs/publication_lag_curve.csv`, `prodtech.coverage_by_month`); the page says so.
- **Technology**: CPC as assigned at publication (pg_cpc_at_issue / weekly XML). Main code = lowest cpc_sequence after
  **dropping section Y**, mapped with Marti's taxonomy (`subclass_map.csv` + `group_exceptions.csv`, longest prefix wins,
  `src.taxonomy.assign_groups`). One invention area per application.
  Six groups of robotic CPC codes (surgical robots, warehouse/order picking, pick-and-place grippers, legged robots, AGVs,
  G06N3/008) are moved to 6.1 in `group_exceptions.csv` (note "Robotics: moved to 6.1 ..."), **pending Marti's review**;
  deleting a row restores the old mapping.
- **Invention areas (7)** (the word is *invention area*, never field / technology field / innovation area), defined in
  `data/reference/taxonomy/prodtech_areas.csv` (hand-edited by Marti/Paula; code never hard-codes area lists):
  A1 Robotics, automation & control = 6.1 · A2 Advanced manufacturing & machinery = 6.2–6.6 · A3 Semiconductors,
  electronics & sensing = cat. 1 · A4 Energy & clean technologies = cat. 3 · A5 Advanced materials & chemicals = cat. 4 ·
  A6 Biotechnology & health = cat. 5 · A7 Aerospace, transport & defense = cat. 7. Out of scope: cat. 2 (Computing, AI &
  communications) and cat. 8 (Others), but they stay in all-technology totals. The CSV keeps a spotlight subcategory and CET
  areas per invention area (not shown since round 4 / 2); plain-English descriptions there and in `prodtech_subcategories.csv`.
- **Geography**: inventor city + state → county → CBSA (`stability_apps.city_lookup`, same for both sources), US inventors
  only. Map and ranking show Metropolitan Statistical Areas only. Micro, rural and unmatched US inventors stay in the US
  denominators.
- **Counting (round 3): whole counting by metro** (`config.PRODTECH_COUNTING = "whole"`): an application counts once in each
  metro where at least one of its inventors lives (5 inventors in one metro = 1; inventors in two metros = 1 in each, so metro
  shares can add up to more than 100%); US count = applications with at least one US inventor. All counts are integers.
  `prodtech_geo` keeps the 1/n weights; `prodtech.counted_places()` / `us_units()` apply the rule. "fractional" (1/n
  inventors) stays available for robustness checks (`prodtech.compare_counting()`).
- **Measures**: US share = metro's applications in the technology ÷ all US applications in it. LQ = technology's share of
  the metro's applications (all 8 categories + unmapped) ÷ its share of all US applications. Words: LQ > 1.25 "more specialized than
  the US", 0.8–1.25 "close to the US average", < 0.8 "less specialized than the US". Cells with < `PRODTECH_MIN_APPS` (20) applications: grey, unranked. The ranking always shows
  `PRODTECH_TOP_METROS` (15) bars: ranked metros first, then (if fewer) the largest grey metros by applications, below a divider.
- **Organizations**: applicant organizations, normalised names, not disambiguated; an organization's share = share of the
  metro's applications in the area that name it (an application naming two organizations counts for both; top two = share
  naming either); "(no organization listed)" is never a top organization. **Who drives it** (`concentration`, replaces the hub flag in
  round 4): big player(s) when the top organization is on ≥ `PRODTECH_BIG_TOP1` (30%) of the metro's applications in the area or
  the top two on ≥ `PRODTECH_BIG_TOP2` (50%); "two" if the second's share is at least half the first's, else "one"; "many" otherwise;
  metros with 20+ applications only. The page never says "hub" or "spotlight".
- Shares/LQ are computed on the pooled window, never averaged.

## Coding conventions
- polars (lazy, `collect(engine="streaming")`) for data; pandas only for Excel. The app is HTML only (no Streamlit).
- Process big PatentsView tables lazily / one year at a time (the full CPC tables are tens of millions of rows).
- Python 3.9 compatible (Paula's Mac uses `/usr/bin/python3` 3.9). No `match`, no `X | Y` type hints.
- Notebooks import from `src/`; reused logic goes into a module. Every notebook ends with a **"Checks"** section.
- Settings live in `src/config.py` (PRODTECH_* block for the current app). Secrets come from env vars / `.env`, never committed.
- Charts: blues for sequential data, one highlight colour; label axes in plain English; no gridlines (keep LQ = 1 line, zero baseline).
  Page wording describes what is shown, not what is left out; never "apps" (always "applications"); application counts are
  whole numbers with thousands separators; banned words are checked by `html_prodtech.checks()`. Every number on the page comes from
  the parquet tables as is; every block has a one-sentence interpretation computed from the data and (i) tooltips.
- The build is reproducible: rebuilding gives a byte-identical app/index.html (gzip mtime fixed).

## Commands
```bash
python3 -m pip install -r requirements.txt
python3 build_prodtech.py             # current app: tables + printed checks + app/index.html (~10 s)
python3 build_prodtech.py --html      # only rebuild app/index.html after editing app/template.html
python3 -c "from src import html_prodtech as h; h.checks()"   # page vs parquet, totals, banned words, size
python3 -m src.weekly && python3 -m src.pgpub                 # after adding weekly zips (build_prodtech does it automatically)
python3 build.py                      # OLD granted-patent pipeline; python3 -m src.html_app rebuilds app/_archive_v1/index.html
```

## People
Paula: data pipeline + app (HTML, Punto Labs style). Marti: taxonomy, manufacturing flag, invention area definitions. Vicky: validates use cases and interpretation.
