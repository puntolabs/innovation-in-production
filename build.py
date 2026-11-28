"""One command for the whole patent pipeline (new taxonomy-based version).

    python3 build.py                 # taxonomy -> warehouse (all grant years) -> app metrics
    python3 build.py --year 2023     # quick test on one grant year
    python3 build.py --skip-warehouse  # only rebuild metrics + app/index.html (e.g. after Marti updates the flag table)

The older run_pipeline.py (TECH_GROUPS by CPC prefix, grant year) still works and is kept for comparison.
"""
import argparse

from src import config, metrics, taxonomy, warehouse
from src.load import OPTIONAL_TABLES, TABLES, convert_to_parquet

ap = argparse.ArgumentParser()
ap.add_argument("--year", type=int)
ap.add_argument("--skip-warehouse", action="store_true")
ap.add_argument("--basis", default="filing", choices=["filing", "grant"])
a = ap.parse_args()

taxonomy.build_subclass_map()
for name in TABLES:
    try:
        convert_to_parquet(name)
    except FileNotFoundError as e:
        if name in OPTIONAL_TABLES:
            print(f"{name}: optional, not downloaded ({e})")
        else:
            raise
if not a.skip_warehouse:
    for y in ([a.year] if a.year else list(config.WAREHOUSE_GRANT_YEARS)):
        warehouse.build_year(y)
for level in metrics.LEVELS:
    metrics.build(level, a.basis)
for level in metrics.LEVELS:
    metrics.build_change(level)      # "gaining ground": two pooled windows of filing years
metrics.build_concentration()        # top-5 share, metros for 50%, HHI, tiers (top 5 / next 15 / rest), Lorenz (metros)
for level in metrics.LEVELS:
    metrics.build_top_assignees(level)  # who patents here: top 10 assignees per region x technology
# manufacturing layer (CBP): uses the cached API responses in data/raw/cbp/ (downloads only what's missing; needs
# CENSUS_API_KEY for that). Skipped with a message if the data can't be fetched, so the patent build never breaks.
try:
    from src import colocation, production
    for level in config.PRODUCTION_LEVELS:
        production.build(level)
    colocation.build_all()
except Exception as e:
    print(f"manufacturing layer skipped: {e}")
metrics.build_ai_series()           # AI-tagged patents by filing year, hardware vs. software main code (story)
# investment series for the story's hook (SEC + Census, cached in data/raw/investment/; needs SEC_USER_AGENT once)
try:
    from src import investment
    investment.build()
except BaseException as e:   # sys.exit on SEC 403 included: never break the patent build
    print(f"investment series skipped: {e}")
# The old dashboard (app/_archive_v1/) is no longer rebuilt here: run `python3 -m src.html_app` / `python3 -m src.html_story`
# by hand if needed. The current app (production technology, one page) is built by build_prodtech.py.
