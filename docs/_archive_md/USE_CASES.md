# Use cases — what the app answers now, what it needs next

Draft 21 Nov 2026, for Vicky and Marti. Based on the 18 Nov meeting with Vicky and the first full patent build.
The previous draft is in `USE_CASES_v0.md`.

## Framing (from the 18 Nov meeting)
- **Why now:** the tech chain is becoming more physical. Each dollar that goes into AI ends up in semiconductors, data centers and
  energy, plus robotics and drones. The question is where the **epicenters** are.
- **Sub-questions Vicky raised:** which regions **consolidated capabilities over the last 5–10 years**; **co-location**
  (where things are made vs. where the innovation for them happens, knowing that production also depends on cost, land, labour and risk);
  later, **metrics that anticipate** (prediction/projection, correlation not causation).
- **Lesson from the National Security Economy Dashboard:** too many cuts makes a tool hard to use. Users ask "so what?".
  → Each view answers **one question** and ends with an **interpretation line**. Few filters.
- **Format:** a weekly mini-app + post. The view doesn't have to be a dashboard (scrollytelling is an option for the post).

## Use cases

Status: ✅ **Now** = the app answers it today · 🟡 **Small add** = the data is there, a metric or view is missing · 🔴 **New data** = needs a new source.

| # | Question | Audience | View | Key measure | Status |
|---|---|---|---|---|---|
| U1 | **Where is innovation in X happening?** | Companies | Map + Rankings, manufacturing filter | patents, share of US, LQ | ✅ Now |
| U2 | **What is my region strong in?** | Governments | Regional profile | LQ × size; % manufacturing | ✅ Now (peer comparison 🟡) |
| U3 | **Who is gaining ground?** | Both; post findings | Rankings "change" + profile trend | change in share of US, LQ change, growth | 🟡 Small add |
| U4 | **Where is critical-technology (CET) innovation, and how concentrated is it?** | Policy (defense, industrial) | Map with CET tags + concentration card | top-5 share, number of metros for 50% | 🟡 for CPC-ruled tags; 🔴 for hypersonics, directed energy, generative AI (needs the text classifier) |
| U5 | **Is manufacturing-tied innovation more spread out than software?** | Post; governments outside the big hubs | Concentration chart (Lorenz / "metros for 50%") | top-5/10 share, HHI by flag | 🟡 Small add (numbers below already computed) |
| U6 | **Co-location: research vs. patents vs. manufacturing** — where is the lab, the workshop, the factory? | Both; the most novel view | Stage comparison per technology + region typology | shares per stage, overlap index | 🔴 New data (OpenAlex + manufacturing employment + crosswalk) |
| U7 | Who drives a region: companies vs. universities; one firm or many? | Governments | Profile: top assignees, concentration | assignee shares | 🟡 (assignees already in the warehouse) |
| U8 | Commercial vs. exploratory patents (Vicky) | Both | Filter | renewal (maintenance fees paid), assignee type | 🔴 later (USPTO maintenance-fee file) |
| U9 | Does co-location predict growth? (anticipation; Paula's thesis link) | Research note | Not an app view | panel: co-location at t → growth t+5 | 🔴 after U6 |

## First evidence (filing years 2017–2021, metros, provisional manufacturing flag)

**U5 Dispersion — yes, clearly.** Manufacturing-tied patents are much less concentrated than software/IT patents:

| Group | Top-5 metros | Top-10 metros | Metros needed for 50% | HHI |
|---|---|---|---|---|
| Manufacturing flag = Yes | 24% | 38% | 17 | 205 |
| Software / IT (2.1 AI, 2.2 computing, 2.4 business IT) | 50% | 65% | 6 | 702 |

**U4 Critical technologies — very concentrated.** Top-5 metro share: advanced computing 61%, AR/VR & HMI 60%, AI 53%, quantum 52%,
autonomy 47%, cybersecurity 46%, PNT 45%, space 42%, directed energy 34%. Hypersonics has only 41 patents under CPC rules → needs the
text classifier before showing it.

**U3 Gaining ground — good stories (change in share of US patents, 2015–17 vs. 2019–21):**
- Batteries: **Los Angeles** +4.2 points (106 → 236 patents); Chicago and Milwaukee also up.
- Semiconductors: **Boise** +3.8 points (Micron); Raleigh up.
- Robotics & automation: San Francisco, Boston, **Milwaukee** (+1.0), **Pittsburgh**.
- Aircraft, drones & spacecraft: **Colorado Springs**, Dallas–Fort Worth, **Burlington VT** (4 → 51 patents).
- Caveat: the later window is less complete (grant lag). Shares are fairly robust to that; counts aren't. Use shares, show the caveat.

## a) What the app answers today
- U1 and U2 fully (HTML app `app/index.html` and Streamlit `app/app.py`): map, rankings and profile by category / subcategory / CET tag,
  with the manufacturing filter (Yes, Yes+Partial, intensity-weighted).
- U3 partly: the profile shows the trend, but there is no "change" ranking.
- U4 partly: CET maps work for CPC-ruled tags; no concentration measure in the app.

## b) What we need to add
| Need | For | Effort | How |
|---|---|---|---|
| Change metrics (share-of-US change, LQ change, growth) between two pooled windows, complete years only | U3 | Small (metrics + 1 table/view) | `src/metrics.py` + new "Gaining ground" tab |
| Concentration metrics (top-5/10 share, metros for 50%, HHI) per technology and by flag + one chart | U4, U5 | Small | `src/metrics.py` → `data/app/concentration.parquet`; card in Map tab, chart in a "Findings" tab |
| Top assignees and type (company / university / government) per region × tech | U7, U1 | Small | already in `warehouse/assignees` |
| CET text classifier | U4 (rare tags) | Medium | BUILD_PLAN phase C |
| Research layer (OpenAlex) | U6 | Medium | BUILD_PLAN phase D |
| **Manufacturing layer + crosswalk** | U6 | Medium | **pipeline below (BUILD_PLAN phase G)** |
| Maintenance fees | U8 | Small–medium | later |

---------------------------------------------------------------------------------------------------
## Pipeline for the manufacturing layer (co-location)

**Goal:** for each technology (our 38 subcategories, mainly the manufacturing ones) and each region, a measure of **where production
happens**, comparable with patents (workshop) and papers (lab).

### 1. Source: where manufacturing happens
| Source | What | Geography | Pros | Cons |
|---|---|---|---|---|
| **Census County Business Patterns (CBP)** — recommended for the MVP | establishments + employment by NAICS (up to 6 digits) | county → CBSA, state | free API, annual, every county; **establishment counts are never suppressed** | employment noise-infused / flagged in small cells; ~2-year lag (latest ≈ 2023) |
| BLS QCEW | employment + wages by NAICS | county | quarterly, more current | disclosure suppression in many county × 6-digit cells |
| Announced new plants (e.g. Clean Investment Monitor for batteries/EV/solar; CHIPS Act awards for semis) | facility-level investment announcements | point → county | forward-looking ("where the factory is going") — ties to projections | only some sectors; announcements ≠ operations |

MVP: CBP 2017–2023, NAICS 31–33 at 4–6 digits. Use **establishments** as the robust measure, employment where not flagged.
Later: announced plants as a "next factory" layer for batteries, semis and solar.

### 2. Crosswalk: technology → manufacturing industries
Two options. Do A first for the key sectors, then B for full coverage and to check A.
- **A. Hand map for ~10 focus subcategories** (transparent, fast): e.g. 3.1 Batteries → NAICS 335910 (battery mfg; 335911/335912 before NAICS 2022); 1.1 Semiconductors →
  334413 (semiconductors), 333242 (semiconductor machinery); 6.1 Robotics → 3332/3339 machinery and 3345 control instruments (exact 6-digit code for industrial robots to verify);
  7.1 Aircraft → 336411–336419; 5.4 Medical devices → 3391, 334510; 5.3 Pharma → 3254; 3.3 Renewables → 333611, 334413 (PV);
  6.3 Machine tools → 3335; 7.3 Vehicles → 3361–3363; 4.3 Polymers → 3252, 326. File: `data/reference/taxonomy/subcategory_naics.csv`
  (subcategory_code, naics, weight, note). Marti reviews. All NAICS codes above are a first draft to check against the NAICS manual.
- **B. Data-driven, from the Goldschlag–Lybbert–Zolas CPC→NAICS concordance** (the one we also use to validate the flag):
  weight(subcategory, NAICS) = average NAICS probability over the subcategory's patents (main CPC), keeping NAICS 31–33 only.
  Production for technology X in region r = Σ_NAICS weight(X, NAICS) × establishments(r, NAICS).

### 3. Co-location metrics (per technology, per region)
- Shares of the US per stage: `share_research`, `share_patents`, `share_production`.
- **Region typology** (per technology): LQ > 1 in research only = "lab"; patents only = "workshop"; production only = "factory";
  patents + production = "integrated"; all three = "full chain".
- **Overlap index per technology** = Σ_r min(share_patents_r, share_production_r) (0 = no overlap, 1 = same places).
  It answers "how co-located is invention with production in batteries vs. semis vs. pharma?"
- Rank correlation across regions between stages (Spearman) as a robustness check.
- Later: distance-based measure (share of patents within 100 km of a production cluster), which avoids the metro-boundary problem.

### 4. Outputs and views
- `data/app/production_<level>.parquet` (same columns as patent metrics: region, tech, year, establishments, employment, shares, LQ).
- `data/app/colocation_<level>.parquet` (region × tech: three shares, three LQs, typology) and `colocation_summary.parquet` (overlap index per tech).
- **View "Lab, workshop, factory":** pick a technology → map with three layers / a scatter of share_patents vs. share_production
  (45° line; above = invents more than it makes, below = makes more than it invents) + typology table + the overlap index as a headline.

### 5. Caveats to show
- Patents are located by **inventor residence**, plants by **establishment location**. Commuting zones blur metro boundaries.
- The crosswalk is probabilistic; NAICS industries don't match technologies one-to-one.
- CBP employment is noisy in small cells → use establishments for small metros.
- Co-location is descriptive; it doesn't say that one causes the other.

### Order of work
1. CBP loader + hand crosswalk A for 10 focus subcategories → first co-location view (patents vs. production). *No OpenAlex needed.*
2. GLZ crosswalk B → all manufacturing subcategories; compare with A.
3. OpenAlex (phase D) → add the research stage = full lab/workshop/factory view.
4. Announced plants → "next factory" layer; link to projections (U9).

---------------------------------------------------------------------------------------------------
## Proposal for the WIP release (next week)
- **App:** U1, U2 (as now) + U3 "Gaining ground" + U4/U5 concentration card. One interpretation line per view.
- **Post storyline (3 findings):** (1) manufacturing innovation is far more spread out than software (17 vs. 6 metros for half);
  (2) critical technologies are highly concentrated (top-5 metros hold 50–60% of AI, quantum, XR, advanced computing);
  (3) who is gaining ground (LA in batteries, Boise in semis, Milwaukee/Pittsburgh in robotics, Burlington VT in aircraft).
- **"In progress" teaser:** lab vs. workshop vs. factory (co-location) — asks readers which technologies and regions they'd want first.
