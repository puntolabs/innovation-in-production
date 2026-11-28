"""Step 2: pick patents by keyword and tag them with technology groups (CPC prefixes)."""
import re

import polars as pl

from src.load import scan


def filter_keywords(patents, keywords, search_abstracts=False):
    """Keep patents whose title (and optionally abstract) contains any keyword (case-insensitive)."""
    if not keywords:
        return patents
    pattern = "(?i)" + "|".join(re.escape(k) for k in keywords)
    text = pl.col("patent_title").fill_null("")
    if search_abstracts:
        patents = patents.join(scan("g_patent_abstract"), on="patent_id", how="left")
        text = text + " " + pl.col("patent_abstract").fill_null("")
    return patents.filter(text.str.contains(pattern)).select("patent_id", "patent_date",
                                                             "year", "patent_title")


def tag_tech_groups(patents, tech_groups, main_cpc_only=False, include_all=False):
    """Return one row per (patent_id, tech_group). A patent can be in several groups."""
    cpc = scan("g_cpc_current").join(patents.select("patent_id"), on="patent_id", how="semi")
    if main_cpc_only:
        cpc = cpc.filter(pl.col("cpc_sequence") == "0")
    code = pl.col("cpc_group").str.replace_all(" ", "")  # e.g. "H01M10/0525"

    parts = []
    for group, prefixes in tech_groups.items():
        matches = pl.any_horizontal([code.str.starts_with(p) for p in prefixes])
        parts.append(
            cpc.filter(matches).select("patent_id").unique()
            .with_columns(tech_group=pl.lit(group))
        )
    if include_all:
        parts.append(patents.select("patent_id").with_columns(tech_group=pl.lit("all_patents")))
    return pl.concat(parts)
