"""All settings live here. Change this file, not the modules."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"              # downloaded PatentsView *.tsv.zip files go here
INTERIM_DIR = ROOT / "data" / "interim"      # parquet copies of the raw tables (built by load.py)
PROCESSED_DIR = ROOT / "data" / "processed"  # final tables for the app
REFERENCE_DIR = ROOT / "data" / "reference"  # Census CBSA file

YEARS = range(2015, 2025)   # grant years 2015–2024 (end is exclusive)
TEST_YEAR = 2023

GEO_SOURCE = "inventor"     # "inventor" (default) or "assignee"
PATENT_TYPES = ["utility"]  # PatentsView patent_type values to keep
MAIN_CPC_ONLY = False       # True = only the first-listed CPC code counts
INCLUDE_ALL_PATENTS = True  # adds tech_group "all_patents" (useful for shares / specialization)

KEYWORDS = []               # e.g. ["lithium", "solid-state"]; empty = no keyword filter
SEARCH_ABSTRACTS = False    # True needs g_patent_abstract (~1.5 GB zipped)

# Technology groups = lists of CPC prefixes. A prefix can be a subclass ("H01M")
# or a group ("B29C64"). A patent can fall in several groups.
TECH_GROUPS = {
    "batteries":              ["H01M"],
    "semiconductors":         ["H01L", "H10B", "H10D", "H10K", "H10N"],
    "ev_automotive":          ["B60L", "B60K", "B60W", "B62D"],
    "additive_manufacturing": ["B33Y", "B29C64", "B22F10"],
    "robotics":               ["B25J"],
    "solar_pv":               ["H02S", "H10F", "H01L31"],
}

# --- Warehouse (src/warehouse.py) -----------------------------------------------------------
# Grant years to build. Filing-year tables for 2015–2024 need grants through 2025 (filing->grant lag);
# patents filed before 2015 are kept in the warehouse and filtered out in metrics.
WAREHOUSE_GRANT_YEARS = range(2015, 2026)
FILING_YEARS = range(2015, 2025)      # years shown in the app (filing-year basis)
INCOMPLETE_FROM = 2022                # filing years >= this are flagged incomplete (grant lag)

# --- Change metrics: "Who is gaining ground?" (src/metrics.py build_change) ----------------------
# Two pooled windows of filing years (inclusive). Pooled because single years are noisy; the "after" window
# stops at 2021 because later filing years are still being granted.
CHANGE_WINDOWS = {"before": (2015, 2017), "after": (2019, 2021)}
MIN_PATENTS = 20                      # map, profile and rankings: cells with fewer patents are grey / left out of rankings
MIN_PATENTS_CHANGE = 20               # cells with fewer patents in either window are flagged small

# --- Concentration metrics (src/metrics.py build_concentration) ---------------------------------
# Metro level (CBSA), filing years pooled (inclusive). Complete years only.
CONCENTRATION_YEARS = (2017, 2021)
SOFTWARE_IT_SUBCATEGORIES = ["2.1", "2.2", "2.4"]   # AI, computing, business IT: the "software/IT" comparison group
MIN_PATENTS_CONCENTRATION = 300                     # groups with fewer patents get n_flag = True (too small to say much)
LORENZ_POINTS = 50

# --- Top assignees per region x technology (src/metrics.py build_top_assignees) ----------------
TOP_ASSIGNEE_YEARS = (2017, 2021)     # filing years pooled (inclusive)
TOP_ASSIGNEE_N = 10                   # assignees kept per region x technology cell
# Assignee kind, checked in this order (case-insensitive regex on the assignee name; edit freely):
#   university -> government -> individual -> company
ASSIGNEE_UNIVERSITY_REGEX = (r"universit|college|institute of technology|regents|board of trustees|polytechnic"
                             r"|research foundation|foundation for .*research|alumni research|hospital|medical center")
ASSIGNEE_GOVERNMENT_REGEX = (r"united states of america|department of|national laborator|secretary of"
                             r"|government|laboratory")
# "laboratory" also matches firms ("Semiconductor Energy Laboratory Co., Ltd."): names with a company suffix stay companies
ASSIGNEE_COMPANY_SUFFIX_REGEX = r"\b(inc|llc|l\.l\.c|ltd|limited|corp|corporation|co\.|company|gmbh|ag|s\.a\.|plc|lp|llp)\b"
ASSIGNEE_GOVERNMENT_TYPES = ["6", "7", "8", "9", "16", "17", "18", "19"]   # PatentsView assignee_type codes
ASSIGNEE_INDIVIDUAL_TYPES = ["4", "5", "14", "15"]

# --- Manufacturing layer: where things are made (src/production.py, src/colocation.py) ---------
PRODUCTION_YEARS = range(2019, 2024)  # County Business Patterns years downloaded (inclusive of 2023)
PRODUCTION_POOL = (2022, 2023)        # years pooled for production shares and LQs. Not 2021: CBP metro codes switch to
                                      # the 2023 CBSA delineation in 2022 (e.g. Cleveland 17460 -> 17410), the one our
                                      # patent metros use; mixing delineations would split metros whose code changed
COLOCATION_PATENT_YEARS = (2017, 2021)  # filing years pooled on the patent side
PRODUCTION_LEVELS = ["state", "cbsa"]   # counties left out: CBP county detail drops small cells (~20% of establishments)
# Technology -> industry crosswalk used by src/production.py (files in data/reference/taxonomy/).
#   "v1"        subcategory_naics.csv: first hand draft, 12 focus subcategories (kept as an option)
#   "v2_draft"  subcategory_naics_v2_draft.csv: all manufacturing subcategories, with a confidence column
CROSSWALK_FILES = {"v1": "subcategory_naics.csv", "v2_draft": "subcategory_naics_v2_draft.csv"}
CROSSWALK_VERSION = "v2_draft"
# Left out of production and co-location even if a crosswalk lists them: AI (2.1) and business IT (2.4) are software,
# with no manufacturing industry to compare against
COLOCATION_EXCLUDE = ["2.1", "2.4"]

# --- Story version (app/story.html, src/html_story.py) ---
AI_SERIES_YEARS = (2015, 2024)             # AI-tagged patents by filing year; years >= INCOMPLETE_FROM shown faded
# Gaining-ground highlights, in story order: (CBSA code, subcategory, short technology label used in the sentences)
STORY_GAIN_CELLS = [("31080", "3.1", "battery"), ("14260", "1.1", "semiconductor"),
                    ("33340", "6.1", "robotics"), ("38300", "6.1", "robotics")]
STORY_COLOCATION_SUB = "3.1"               # batteries scatter in step 4 (metros)
# Hook 3: technologies the physical build-out runs on (tech_level, code, label); change 2015-17 vs. 2019-21
STORY_BUILDOUT = [("subcategory", "1.1", "Semiconductors"), ("subcategory", "3.2", "Power electronics & grids"),
                  ("subcategory", "3.1", "Batteries"), ("subcategory", "3.5", "Thermal & cooling"),
                  ("cet", "advanced_computing", "Data center / AI chip hardware")]
# Semiconductor check before the story explains the 1.1 decline: did the top chip patenters move inventors abroad?
SEMIS_CHECK_TOP = 10              # largest US-inventor 1.1 patenters in the "before" window
SEMIS_CHECK_MAX_SHIFT = 0.03      # "not relocation" if their US-inventor share, each firm held at its 2015-17 size, moves < 3 points ...
SEMIS_CHECK_MIN_EXPLAINED = 0.5   # ... and they explain at least half of the US decline
SEMIS_EXCEPTION_DROP = 0.05       # top-10 firms whose own US-inventor share fell by more than this (5 points) are named
STORY_STEADY_BAND = 0.05          # "held steady" when US patents overall changed by less than this (5%)

# --- Production technology app (src/prodtech.py, src/html_prodtech.py, build_prodtech.py) ---------------------------
# Static window of earliest priority dates (inclusive). Every application published by the latest weekly file counts,
# however long it took to publish (no publication-lag cutoff). The window ends at the last priority month with at least
# 19 months of publications (src/recent_window.last_full_month). Invention areas: data/reference/taxonomy/prodtech_areas.csv
PRODTECH_WINDOW = ("2024-05-01", "2025-04-30")
PRODTECH_COUNTING = "whole"    # "whole": an application counts once in each metro with at least one of its inventors
                               # (US total = applications with a US inventor); "fractional": 1/n inventor shares
                               # (kept for robustness checks)
PRODTECH_MIN_APPS = 20        # metro x technology cells with fewer applications: grey on the map, out of the ranking
PRODTECH_BIG_TOP1 = 0.30      # "who drives it": a big player when the top organization is on >= 30% of the metro's
PRODTECH_BIG_TOP2 = 0.50      # applications in the area, or the top two on >= 50%; two big players if the second's share
                              # is at least half the first's, else one; many players when neither threshold is met
PRODTECH_TOP_METROS = 15      # metros in the ranking
PRODTECH_TOP_ORGS = 5         # organizations listed per metro x invention area
