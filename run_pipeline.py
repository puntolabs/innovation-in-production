"""Build the app tables for all years in src/config.py (or one year with --year).

    python run_pipeline.py              # full range from config.YEARS
    python run_pipeline.py --year 2023  # one year (writes *_2023 files)
"""
import argparse

from src import config
from src.aggregate import LEVELS, aggregate, save
from src.filters import filter_keywords, tag_tech_groups
from src.geography import load_assignees, patent_locations
from src.load import TABLES, convert_to_parquet, load_patents

parser = argparse.ArgumentParser()
parser.add_argument("--year", type=int, help="run a single grant year")
args = parser.parse_args()
years = [args.year] if args.year else list(config.YEARS)
suffix = f"_{args.year}" if args.year else f"_{years[0]}_{years[-1]}"

# 1. Raw TSV -> parquet (only done once; skipped if the parquet exists)
for name in TABLES:
    if name == "g_patent_abstract" and not config.SEARCH_ABSTRACTS:
        continue
    convert_to_parquet(name)

# 2. Patents, filters, technology groups
patents = load_patents(years, config.PATENT_TYPES)
patents = filter_keywords(patents, config.KEYWORDS, config.SEARCH_ABSTRACTS)
tech = tag_tech_groups(patents, config.TECH_GROUPS, config.MAIN_CPC_ONLY, config.INCLUDE_ALL_PATENTS)

# 3. Geography + assignees
locations = patent_locations(patents, config.GEO_SOURCE)
assignees = load_assignees(patents)

# 4. Aggregate and save one table per geographic level
for level in LEVELS:
    table = aggregate(patents, tech, locations, assignees, level)
    save(table, f"patents_by_{level}_{config.GEO_SOURCE}{suffix}")
