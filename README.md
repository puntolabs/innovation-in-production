> **Start here: read [`CLAUDE.md`](CLAUDE.md).** The current app is the one-page production technology map (`python3 build_prodtech.py` → `app/index.html`); the old dashboard is archived in `app/_archive_v1/`.

# US patent data layer

> **Nov 2026 — new pipeline.** Technology now comes from Marti's taxonomy (8 categories, 38 subcategories, CET tags) via
> `build.py` → `src/taxonomy.py` → `src/warehouse.py` → `src/metrics.py` → `src/html_app.py` → `app/index.html` (HTML app). Start with **`CLAUDE.md`** and
> **`docs/Claude Code instructions - release sprint.docx`** (next steps with ready-to-paste Claude Code prompts). The sections below describe the original prototype
> (`run_pipeline.py`), which is kept for comparison.

Builds tidy tables of **region × technology × year → patent counts** from USPTO PatentsView
bulk data, for the manufacturing-innovation app.

## Setup (Mac)

Works with Python 3.9+ (tested on the Mac's built-in `/usr/bin/python3`, 3.9.6).

```bash
python3 -m pip install -r requirements.txt
```

In VS Code, pick that Python 3.9 as the notebook kernel.

## 1. Download the data (manual, needs a free USPTO.gov login)

PatentsView moved to the USPTO Open Data Portal in March 2026. Sign in and open
<https://data.uspto.gov/bulkdata/datasets/pvgpatdis> (granted patents, disambiguated tables).
Download these files into `data/raw/` (keep the file names):

| File | Approx. size (zipped) | Needed for |
|---|---|---|
| `g_patent.tsv.zip` | ~0.25 GB | patents, grant date, title |
| `g_cpc_current.tsv.zip` | ~0.5 GB | technology (CPC codes) |
| `g_inventor_disambiguated.tsv.zip` | ~0.35 GB | inventor locations |
| `g_assignee_disambiguated.tsv.zip` | ~0.1 GB | assignees (+ their locations) |
| `g_location_disambiguated.tsv.zip` | small | city, state, county FIPS |
| `g_patent_abstract.tsv.zip` *(optional)* | ~1.5 GB | keyword search in abstracts |

Sizes are estimates from the old PatentsView site. Note the data release date shown on the page.
The Census metro (CBSA) file is downloaded automatically to `data/reference/`.

## 2. Run

**Test year first (notebook):** open `notebooks/01_exploration.ipynb` and run all cells.
It converts the raw files to parquet (once), runs `config.TEST_YEAR`, saves test tables,
and shows the sanity checks.

**CPC overlap + labeling sample:** `notebooks/02_cpc_overlap_and_sample.ipynb` (test year, US-inventor patents).
Writes `data/processed/labeling_sample_<year>.xlsx`. For subclass titles put `CPCTitleList<yyyymm>.zip` from
<https://www.cooperativepatentclassification.org/cpcSchemeAndDefinitions/bulk> in `data/reference/`; for abstracts
download `g_patent_abstract.tsv.zip` into `data/raw/`. Then re-run the notebook.

**Full range (script, from the project folder):**

```bash
python3 run_pipeline.py              # all years in config.YEARS (2015–2024)
python3 run_pipeline.py --year 2023  # a single year
```

## Settings

Everything is in [`src/config.py`](src/config.py): years, technology groups (CPC prefixes),
keywords, inventor vs. assignee geography, utility patents only, etc.

## How it works

| Step | File | What it does |
|---|---|---|
| 1 | `src/load.py` | unzip TSV → parquet with only needed columns; load patents by grant year |
| 2 | `src/filters.py` | optional keyword filter; tag patents with tech groups by CPC prefix |
| 3 | `src/geography.py` | attach inventor (or assignee) location, county FIPS, CBSA; fractional weights |
| 4 | `src/aggregate.py` | aggregate to state / county / CBSA × tech group × year; save |

`run_pipeline.py` runs steps 1–4 in order; the notebook does the same steps one at a time.

## Output (`data/processed/`, Parquet + CSV)

`patents_by_{state|county|cbsa}_{inventor|assignee}_{years}`, one row per region × tech_group × year:

| Column | Meaning |
|---|---|
| region columns | `state, state_fips` / `county_fips5, county, state` / `cbsa_code, cbsa_title, cbsa_type` |
| `tech_group` | from `config.TECH_GROUPS`; `all_patents` = every patent (for shares) |
| `year` | grant year |
| `patent_count` | **fractional** count: a patent with 3 inventors gives 1/3 to each inventor's place |
| `patent_count_whole` | patents with at least one inventor in the region (counts each once) |
| `n_unique_assignees` | distinct assignees on those patents |
| `top_assignees` | top 3 assignees by fractional count, e.g. `GM (12.5); Ford (8.0)` |

## Things to know

- **US only.** Foreign inventors keep their share of a patent but are left out of the tables, so
  US regions add up to the US share of each patent, not 1.
- **Groups overlap.** A patent can be in several tech groups; don't add groups together.
- **Year = grant year.** Filing year would need `g_application` (not used yet).
- **Metros.** CBSA from the Census 2023 delineation (metro + micro areas). Rural counties have no CBSA.
  Connecticut's old county codes are mapped by hand in `geography.py`.
- **Disk.** Unzipped TSVs in `data/raw/` can be deleted once `data/interim/*.parquet` exists.
