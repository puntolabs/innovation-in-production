# Build plan — patents × taxonomy → app

How to use: each step has a goal, inputs/outputs, checks, and a **prompt to paste into Claude Code**.
Claude Code reads `CLAUDE.md` automatically; the prompts assume it.
Agenda step numbers (1–10) refer to the sprint table in `research/Agenda Innovación.docx`.

---------------------------------------------------------------------------------------------------
## Status (21 Nov 2026)

| Piece | File | State |
|---|---|---|
| Raw → parquet | `src/load.py` | ✅ (added optional `g_application` for filing dates) |
| Taxonomy lookup | `src/taxonomy.py`, `data/reference/taxonomy/*.csv` | ✅ 657 subclasses → 38 subcategories, 15 group exceptions, 39 CET rules |
| Patent warehouse | `src/warehouse.py` | ✅ **full build done**: grant years 2015–2025, 3.6M patents, ~45 s on a small VM (see `data/warehouse/`) |
| App metrics | `src/metrics.py` | ✅ state / county / CBSA × category / subcategory / CET, counts + shares + LQ |
| Pipeline runner | `build.py` | ✅ |
| Streamlit skeleton | `app/app.py` | ✅ runs; map (states), profile, rankings, placeholders |
| Filing year | `g_application` | ✅ loaded; app tables are on filing-year basis 2015–2024 (US-inventor patents filed: 2021 140k → 2023 77k → 2024 27k, grant lag) |
| Taxonomy coverage (A1) | `notebooks/03_taxonomy_coverage.ipynb`, `src/coverage.py` | ✅ 0.0011% of patents unmapped; 8 subcategories too small for metro maps; decisions for Marti at the end of the notebook |
| Warehouse checks (A2) | `notebooks/04_warehouse_checks.ipynb` | ✅ state totals match the old 2023 table; geo weights OK; 6 of 7 hubs in top 5 — Rochester, MN / 5.4 does not (IBM is 63% of its patents), reported as is |
| Metro & county maps (A3) | `app/app.py`, `src/geography.py` | ✅ county choropleth (Census 2020 boundaries, old CT counties) + metro bubbles (Gazetteer 2023); LQ diverging 0.25–4; < 1 s per view. County names fixed in `src/metrics.py` (one Census name per FIPS; were split across two spellings) |
| HTML app | `app/template.html`, `src/html_app.py` → `app/index.html` | ✅ replaces Streamlit (21 Nov): one self-contained file (~10 MB, data embedded gzip), Punto Labs style; map / profile / rankings; plotly + fonts from CDN |
| Manufacturing flag | `tccc_field_flags.csv` + `mfg_flag_overrides.csv` | 🟡 PROVISIONAL, in the app: flag per WIPO TCCC field inherited by every CPC code + 8 group-level corrections. Marti to review (step 5) |

### First findings from the 2023 test run (grant year)
- **Coverage is complete for main codes**: only 2 of 312,067 patents have an unmapped main code (C12Y, an enzyme indexing scheme).
- **Unmapped codes are indexing schemes** (F05D, C01P, E05Y, F05B, B60Y, …, 15 subclasses). They are never main codes and are
  skipped in fractional counting. Decision for Marti: leave unmapped (recommended) or map them.
- **New 2026 CPC subclasses H10P and H10W** (moved out of H01L) are big (1.3M + 0.5M code rows) and are caught by the `H10` prefix → 1.1.
- **Additive manufacturing (6.2, B33Y) almost never appears as the main code** (32 patents in 2023): B33Y is mostly an additional code.
  The main-code rule undercounts it; in the app, show 6.2 with fractional/any-code counting, or turn it into a CET-style overlay tag.
- **Sanity checks pass**: Detroit leads Road/rail/marine vehicles (LQ 9.3), Boston leads Pharmaceuticals (LQ 2.9),
  semiconductors cluster in San Jose, Portland (Intel), Albany (GlobalFoundries/IBM), Phoenix and Boise (Micron).

### Open taxonomy decisions (for Marti; edit `group_exceptions.csv`)
1. A61K default set to **5.3 Pharmaceuticals**, A61K 8 (cosmetics) to 4.5 — Excel listed the whole subclass under 4.5.
2. H10F (solar cells) → keep in 1.1 or move to 3.3 Renewables? H10K (organic electronics) → 1.1 or 1.4?
3. B01D 53 → whole group in 3.6 (TCCC uses only 53/34–53/72).
4. Indexing-scheme subclasses (list above) → leave unmapped?

---------------------------------------------------------------------------------------------------
## Phase A — Patent data infrastructure

### A1. Coverage notebook (agenda step 4) → `notebooks/03_taxonomy_coverage.ipynb`
Goal: document that every patent lands somewhere and show the size of each subcategory.
Checks: % patents with unmapped main code (< 0.01%); list of unmapped subclasses with code counts and titles;
patents per subcategory, main vs. fractional, 2015–2025; subcategories with < 1,000 patents/yr flagged as "too small for metro maps".

> **Prompt:** Create `notebooks/03_taxonomy_coverage.ipynb`. Use `src.taxonomy` and `src.load.scan` (one grant year at a time,
> 2015–2025, to keep memory low). Show: (1) share of patents whose main CPC (first non-Y code) has no subcategory, by year;
> (2) table of unmapped CPC subclasses with number of code rows, number of patents and title (titles from
> `data/reference/CPCTitleList*.zip`, reuse `load_cpc_titles` from notebook 02 by moving it into `src/taxonomy.py`);
> (3) patents per subcategory per year under the main-code rule and the fractional rule, with a bar chart of the 2023 shares
> and a scatter main vs. fractional share (label outliers like 6.2 Additive manufacturing); (4) H10 subclasses breakdown.
> End with a "Checks" section and a short markdown "Decisions for Marti" list. Save the tables to `data/processed/coverage_*.csv`.

### A2. Full warehouse build + checks → `notebooks/04_warehouse_checks.ipynb`
The full build already ran once (21 Nov). Goal: validate it in a notebook.
Checks: patents per filing year (expect falling counts after ~2021 = grant lag); share of patents with US inventor (~45–50%);
sum of geo weights per patent ≤ 1; hubs (Detroit/vehicles, Boston/pharma, San Jose/semis, Houston/oil & gas E21B in 8.2,
Seattle/aircraft, Rochester MN/medical devices, Wichita/aircraft); state totals vs. the old `patents_by_state_inventor_2023.csv` (±1%).

> **Prompt:** Run `python3 build.py --year 2023` and compare `data/app/metrics_state.parquet` (grant basis, tech_level=category,
> summed) with the old `data/processed/patents_by_state_inventor_2023.csv` (tech_group = all_patents) — they must match within 1%.
> Then run the full `python3 build.py` and create `notebooks/04_warehouse_checks.ipynb` with: filing→grant lag distribution
> (histogram of grant_date − filing_date), patents per filing year with incomplete years shaded, a table of known hubs
> (see BUILD_PLAN A2 list) showing their rank and LQ in the expected subcategory, and asserts on geo weights. If any hub is not
> in the top 5 by LQ or count, stop and report it to me rather than "fixing" it.

### A3. Maps for metros and counties
Goal: the app map works for CBSA and county.
> **Prompt:** In `app/app.py`, replace the CBSA/county placeholder: counties as a plotly choropleth with the Census county
> GeoJSON (download once to `data/reference/`, keyed by 5-digit FIPS); metros as a bubble map on CBSA internal points from the
> Census Gazetteer file (download once to `data/reference/`, add a small loader in `src/geography.py`). Bubble size = patents,
> colour = LQ (diverging around 1, capped at 0.25–4). Keep load time < 2 s.

### A4. Manufacturing flag integration + validation (agenda steps 5–6, with Marti)
Provisional flag is live (TCCC field level). Marti reviews `tccc_field_flags.csv` and adds subclass/group corrections to
`mfg_flag_overrides.csv`; priority fields to split: 6 Computer technology, 10 Measurement, 12 Control, 2 Audio-visual, 3 Telecom,
14/15 chemistry & biotech (all currently uniform). Then `python3 build.py` and
`notebooks/05_mfg_flag_validation.ipynb`: share of patents Yes/Partial/No by subcategory; agreement with the
Goldschlag–Lybbert–Zolas crosswalk (share of probability mass in NAICS 31–33 per CPC subclass) and with the hand-labeled sample.
> **Prompt:** Create `notebooks/05_mfg_flag_validation.ipynb`. Load the effective flag rules with `src.taxonomy.mfg_rules()` / `assign_mfg()` and the GLZ
> CPC→NAICS crosswalk (I'll put it in `data/reference/`; ask me for the file name). Per CPC subclass compute the GLZ manufacturing
> share (NAICS 31–33). Show a box plot of GLZ share by flag value, a confusion matrix with GLZ share binned (≥0.7 Yes, 0.3–0.7
> Partial, <0.3 No), and the 20 biggest disagreements weighted by patent counts. Then compare with the hand labels in
> `data/processed/labeling_sample_2023.xlsx` (column `manufacturing_flag`) once filled.

---------------------------------------------------------------------------------------------------
## Phase B — Use cases and app (agenda steps 8–9)
See `docs/USE_CASES.md` for the questions and the screen sketch. The skeleton already runs on the 2023 tables.

> **Prompt:** Read `docs/USE_CASES.md`. Update `app/app.py` so each use case listed there as "MVP" can be answered in ≤ 3 clicks.
> Add: a "Compare regions" mode in Regional profile (up to 3 regions, LQ bars side by side); a growth column (CAGR of first vs. last
> 3 pooled years) in Rankings; the CET toggle "CPC rules only / CPC + text classifier" once `cet_text` exists; a footer with a
> feedback form link from `st.secrets["FEEDBACK_URL"]`. Keep the app reading only `data/app/*.parquet`; keep each file < 50 MB
> (drop counting="fractional" for counties if needed). Then add `app/README.md` with Streamlit Community Cloud deploy steps.

---------------------------------------------------------------------------------------------------
## Phase C — CET text classifier (AI labels → model → all patents)
Why: CET technologies such as AI models, quantum, cybersecurity and hypersonics can't be separated at CPC subclass level,
and CPC group rules miss many cases (e.g. "LLM", "scramjet"). Plan: an LLM labels a sample using the guide in
`docs/CET_LABELING_GUIDE.md`, a cheap text model learns from those labels, and the model scores every patent.

### C1. Labeling sample → `notebooks/06_cet_labeling.ipynb`, module `src/cet_label.py`
- Sample ~6,000 US-inventor patents, filed 2015–2024, stratified so that rare tags have positives:
  2,000 random + 2,500 CPC-rule positives (cet_cpc, spread across tags) + 1,500 keyword candidates (regex list per tag on
  title+abstract, e.g. `scramjet|hypersonic`, `large language model|transformer`, `qubit`). Keep `sample_stratum` and sampling weights.
- Label with the Anthropic **Message Batches API** (50% cheaper), the cheapest current Claude Haiku model (compare with Sonnet on a 300-patent
  quality comparison), prompt = guide + title + abstract + CPC codes, JSON output `{tags: [...], rationale: "..."}`.
  Cache every response in `data/labels/cet_llm_labels.parquet` (never relabel what's cached).
- Hand-check 200 (Marti): agreement per tag; fix the guide if a tag's precision < 0.8 and relabel that tag only.
> **Prompt:** Create `src/cet_label.py` and `notebooks/06_cet_labeling.ipynb` following BUILD_PLAN C1 and `docs/CET_LABELING_GUIDE.md`.
> Abstracts are in `data/interim/g_patent_abstract.parquet` (1.7 GB — filter with a semi-join on the sampled patent_ids, lazily).
> Use the Anthropic Batches API with ANTHROPIC_API_KEY from the environment, `tool_use` or JSON-only output validated against the tag
> list, retries for failed items, and a dry-run mode that labels 20 patents synchronously first. Print the cost estimate before submitting
> the batch and ask me to confirm. Export a 200-row stratified `data/labels/hand_check.xlsx` with empty columns for Marti.

### C2. Classifier → `notebooks/07_cet_classifier.ipynb`, module `src/cet_model.py`
- Features: TF-IDF on title + abstract (1–2 grams, ~200k features) + one-hot CPC subclasses and the CPC-rule tags as features.
  Model: one-vs-rest logistic regression (class_weight="balanced"). Optional upgrade: sentence embeddings
  (`all-MiniLM-L6-v2` or `bge-small`) + logistic regression; keep whichever wins on held-out F1.
- Eval: 5-fold CV on LLM labels (weighted back to the population with sampling weights), plus the 200 hand labels.
  Per tag: precision, recall, F1; choose the threshold per tag for precision ≥ 0.85.
- Score every patent grant year by year → `data/warehouse/cet_text/grant_year=YYYY.parquet` (patent_id, cet_tag, score, predicted).
  `src/metrics.py` already merges `cet_text` when it exists.
- Report: patents per tag under CPC rules vs. text model vs. union; top metros per tag before/after.
> **Prompt:** Create `src/cet_model.py` (train, save with joblib to `models/`, score in chunks of 100k abstracts) and
> `notebooks/07_cet_classifier.ipynb` following BUILD_PLAN C2. Write predictions to `data/warehouse/cet_text/`. Then rerun
> `python3 build.py --skip-warehouse` and add a section comparing the AI tag map before/after the classifier.

---------------------------------------------------------------------------------------------------
## Phase D — Research layer: OpenAlex (secondary)
Story: **where the lab is vs. where the workshop/factory is**, per technology.

### D1. Topic → taxonomy crosswalk
OpenAlex classifies works into ~4,500 topics (→ subfields → fields → domains). Build `data/reference/taxonomy/openalex_topic_map.csv`
(topic_id, subcategory_code or "none", cet_tags, confidence) by having an LLM read each topic's name, description and keywords together with
the written definition of each subcategory (ask Marti for the definitions; the taxonomy needs them for exactly this reason). Allow "none":
much research (e.g. sociology) has no manufacturing counterpart. Hand-check the 300 largest US topics.

### D2. Counts by institution → region
- Use the API's `group_by` to avoid downloading millions of works: for each topic, `/works?filter=publication_year:2015-2024,
  authorships.institutions.country_code:US,primary_topic.id:<T>&group_by=authorships.institutions.id` (paginate with cursor).
  This gives whole counts per institution (fractional counting would need the snapshot; note it as a limitation).
- Institutions → lat/lon (OpenAlex `geo`) → county FIPS (point-in-polygon with the county GeoJSON from A3) → CBSA, state.
- Output `data/app/research_<level>.parquet` with the same columns as the patent metrics (papers instead of patents).
> **Prompt:** Create `src/openalex.py` and `notebooks/08_openalex_research_layer.ipynb` following BUILD_PLAN D1–D2. Use `pyalex` with
> `OPENALEX_EMAIL` from env (polite pool), cache every API response to `data/raw/openalex/` as JSON, and start with the topics mapped to
> 1.1, 3.1, 5.2, 5.3, 6.1 to test. Check: MIT/Harvard → Boston CBSA, Stanford → San Jose CBSA, Univ. of Michigan → Ann Arbor.

### D3. Stage-gap view
In the app tab "Research vs. patents": for a technology, scatter of regions with x = share of US papers, y = share of US patents
(log-log, 45° line). Above the line = invention-heavy ("workshop"), below = research-heavy ("lab"). Later add manufacturing
employment (Census CBP by NAICS via the GLZ crosswalk) as the third stage, the "factory".

---------------------------------------------------------------------------------------------------
## Phase E — Projections and forward-looking measures (explore)
Order of value and difficulty:
1. **Nowcast incomplete filing years** (needed anyway). Estimate the filing→grant completion curve from history by subcategory:
   share of a filing cohort granted within k years. Corrected count = observed / completeness(k). Show with bands; hide years
   where completeness < 50%. Better source later: pre-grant publications (`pg_published`, ~18 months after filing) cover recent years.
2. **Momentum measures** (descriptive, robust): 5-year CAGR, change in share of US, change in LQ; quadrant chart
   "specialized & growing / specialized & declining / emerging / weak".
3. **Short-run trajectories**: Poisson/negative-binomial on region×tech counts with region and tech trends, 2–3 years ahead with
   intervals; backtest by fitting 2015–2018 and predicting 2019–2020. Present as "if trends continue", never as a forecast.
4. **Leading indicators** (research question, later): do papers in a region-tech predict patents 3–5 years later (panel with lags,
   region and year fixed effects)? Does a "lab without factory" pattern persist?
> **Prompt:** Create `notebooks/09_projections.ipynb` following BUILD_PLAN E1–E3, using `src.warehouse.read("patents")` and
> `data/app/metrics_*.parquet`. Put reusable functions (completion curve, nowcast, CAGR, backtest) in `src/projections.py`.
> Include a backtest table (MAPE by subcategory at state level) and conclude with which measure is reliable enough for the app.

---------------------------------------------------------------------------------------------------
## Phase G — Use-case metrics and the manufacturing layer (see `docs/USE_CASES.md`)
Front ends: the static HTML app (`app/template.html` → `python3 -m src.html_app` → `app/index.html`) and Streamlit (`app/app.py`).
Add views to the HTML app first.

### G1. Change + concentration metrics (U3, U4, U5) — small
> **Prompt:** Read `docs/USE_CASES.md`. In `src/metrics.py` add (1) a change table: for each region × tech, pooled windows 2015–17 vs.
> 2019–21 (filing year; set in `config.CHANGE_WINDOWS`), with share-of-US change in points, LQ change and count growth, hiding cells with
> < 20 patents in either window → `data/app/change_<level>.parquet`; (2) a concentration table per tech and per mfg_flag group: top-5 and
> top-10 metro share, number of metros for 50%, HHI → `data/app/concentration.parquet`. Check that the numbers match the
> "First evidence" section of USE_CASES.md. Then add a "Gaining ground" tab and a concentration card on the map to the HTML app,
> each with a one-line interpretation, and rebuild `app/index.html`.

### G2. Manufacturing layer: CBP loader + hand crosswalk — medium
> **Prompt:** Follow "Pipeline for the manufacturing layer" in `docs/USE_CASES.md`, steps 1–2A. Create `src/production.py` that downloads
> Census County Business Patterns 2017–2023 (API, NAICS 31–33, county level, establishments + employment + noise flags; cache JSON in
> `data/raw/cbp/`; handle the NAICS 2017 → 2022 code changes), maps counties to CBSA/state with `src/geography.py`, and builds
> `data/app/production_<level>.parquet` for the subcategories in `data/reference/taxonomy/subcategory_naics.csv` (create that file
> with the draft codes from USE_CASES.md and mark every row `draft`). Notebook `notebooks/10_production_layer.ipynb` with checks:
> Detroit tops vehicle production, Boise/Phoenix/Portland appear in semiconductors, Indiana/North Carolina in pharma.

### G3. Co-location metrics + view — medium
> **Prompt:** Create `src/colocation.py` that joins patent metrics and production metrics per region × subcategory (pooled 2017–2021),
> computes shares, LQs, the region typology and the overlap index described in USE_CASES.md → `data/app/colocation_<level>.parquet`
> and `colocation_summary.parquet`. Add a "Lab, workshop, factory" tab to the HTML app (scatter share_patents vs. share_production with
> a 45° line, typology table, overlap index headline, caveats). Notebook `notebooks/11_colocation.ipynb` ranking technologies by overlap.

### G4. GLZ crosswalk for full coverage — medium
> **Prompt:** Using the GLZ CPC→NAICS concordance (ask me for the file), compute subcategory → NAICS 31–33 weights from the patents'
> main CPC codes, write `data/reference/taxonomy/subcategory_naics_glz.csv`, compare with the hand crosswalk, and let
> `src/production.py` use either (setting in config).

---------------------------------------------------------------------------------------------------
## Phase F — Launch (agenda step 10)
Methods note (1 page) generated from `CLAUDE.md` rules + coverage numbers; 2–3 findings with charts; "what's in progress"; feedback form.
