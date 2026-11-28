"""Technology taxonomy (Marti's consolidated proposal) as lookup tables.

Three editable CSVs live in data/reference/taxonomy/:
  subclass_map.csv     CPC subclass -> subcategory. Built from Marti's Excel with
                       `python3 -m src.taxonomy` (re-run whenever the Excel changes).
  group_exceptions.csv CPC group-level overrides for split subclasses (A61K, G01N33, B01D53...).
  cet_cpc_rules.csv    CPC prefixes that tag a patent with a CET overlay tag (multi-label).
  tccc_map.csv         WIPO TCCC (35 fields) CPC prefixes, generated from the same Excel (second taxonomy layer).
  tccc_field_flags.csv PROVISIONAL manufacturing flag per TCCC field; every CPC code inherits its field's flag.
  mfg_flag_overrides.csv  Marti's corrections at subclass or group level (cpc_prefix, mfg_flag, note).
  tccc_map.csv         WIPO TCCC (35 fields) CPC prefixes, generated from the same Excel (second taxonomy layer).
  tccc_field_flags.csv PROVISIONAL manufacturing flag per TCCC field -> every CPC code inherits it.
  mfg_flag_overrides.csv  Marti's corrections at subclass or group level (cpc_prefix, mfg_flag, note).

Assignment rule: longest matching prefix wins, so "A61K8/" beats "A61K".
"""
import zipfile
from pathlib import Path

import polars as pl

from src.config import REFERENCE_DIR

TAX_DIR = REFERENCE_DIR / "taxonomy"
TAXONOMY_XLSX = REFERENCE_DIR.parents[1] / "research" / "taxonomy" / "Innovation Agenda _ Taxonomy Proposal.xlsx"
SUBCLASS_MAP = TAX_DIR / "subclass_map.csv"
EXCEPTIONS = TAX_DIR / "group_exceptions.csv"
CET_RULES = TAX_DIR / "cet_cpc_rules.csv"
TCCC_MAP = TAX_DIR / "tccc_map.csv"                  # WIPO TCCC: CPC prefix -> 35 technology fields (generated)
TCCC_FLAGS = TAX_DIR / "tccc_field_flags.csv"        # manufacturing flag per TCCC field (hand-edited, draft)
MFG_OVERRIDES = TAX_DIR / "mfg_flag_overrides.csv"   # Marti's subclass/group-level corrections (hand-edited)
MFG_SCORE = {"Yes": 1.0, "Partial": 0.5, "No": 0.0}


def build_subclass_map(xlsx=TAXONOMY_XLSX, out=SUBCLASS_MAP):
    """Read sheet '3. Extended Taxonomy' and write subclass_map.csv."""
    import pandas as pd
    df = pd.read_excel(xlsx, sheet_name="3. Extended Taxonomy", dtype=str).iloc[:, :4]
    df.columns = ["category", "subcategory_full", "cpc_prefix", "subclass_title"]
    df = df.dropna(subset=["category", "cpc_prefix"])
    df["cpc_prefix"] = df["cpc_prefix"].str.strip()
    df["subcategory_code"] = df["subcategory_full"].str.split(" ", n=1).str[0]
    df["subcategory"] = df["subcategory_full"].str.split(" ", n=1).str[1]
    df["category_code"] = df["subcategory_code"].str.split(".").str[0].astype(int)
    df = df[["cpc_prefix", "category_code", "category", "subcategory_code", "subcategory", "subclass_title"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(f"wrote {out.name}: {len(df)} subclasses, {df.subcategory_code.nunique()} subcategories")
    return df


def subcategories():
    """One row per subcategory: codes and names (the taxonomy itself)."""
    return (pl.read_csv(SUBCLASS_MAP, infer_schema=False)
            .select("category_code", "category", "subcategory_code", "subcategory")
            .unique().with_columns(pl.col("category_code").cast(pl.Int32))
            .sort(pl.col("subcategory_code").str.split(".").list.eval(pl.element().cast(pl.Int32))))


def prefix_rules():
    """All prefix -> subcategory rules (subclass map + group exceptions), with names."""
    sub = pl.read_csv(SUBCLASS_MAP, infer_schema=False).select("cpc_prefix", "subcategory_code")
    exc = pl.read_csv(EXCEPTIONS, infer_schema=False).select("cpc_prefix", "subcategory_code")
    # exceptions replace any identical subclass-level prefix (e.g. A61K)
    rules = pl.concat([sub.join(exc, on="cpc_prefix", how="anti"), exc])
    return rules.join(subcategories(), on="subcategory_code", how="left")


def _longest_prefix_match(codes, rules, code_col, value_cols):
    """codes: DataFrame with `code_col` (e.g. 'H01M10/0525'). rules: cpc_prefix + value_cols.
    Returns codes with value_cols from the longest matching prefix (null if none)."""
    lengths = sorted(rules["cpc_prefix"].str.len_chars().unique().to_list(), reverse=True)
    out = codes.with_columns([pl.lit(None, dtype=pl.String).alias(c) for c in value_cols])
    for n in lengths:  # longest first; only fill rows still empty
        r = rules.filter(pl.col("cpc_prefix").str.len_chars() == n)
        hit = (codes.with_columns(cpc_prefix=pl.col(code_col).str.slice(0, n))
               .join(r, on="cpc_prefix", how="inner").select([code_col] + value_cols))
        out = out.join(hit, on=code_col, how="left", suffix="_n").with_columns(
            [pl.coalesce(c, f"{c}_n").alias(c) for c in value_cols]).drop([f"{c}_n" for c in value_cols])
    return out


def assign_groups(groups):
    """groups: DataFrame with column cpc_group (no spaces). Adds subcategory_code."""
    return _longest_prefix_match(groups, prefix_rules().select("cpc_prefix", "subcategory_code"),
                                 "cpc_group", ["subcategory_code"])


def cet_tags_for_groups(groups):
    """Long table cpc_group -> cet_tag for every matching CET rule (a group can have several tags)."""
    rules = pl.read_csv(CET_RULES, infer_schema=False).select("cet_tag", "cpc_prefix")
    parts = []
    for n in sorted(rules["cpc_prefix"].str.len_chars().unique().to_list()):
        r = rules.filter(pl.col("cpc_prefix").str.len_chars() == n)
        parts.append(groups.with_columns(cpc_prefix=pl.col("cpc_group").str.slice(0, n))
                     .join(r, on="cpc_prefix").select("cpc_group", "cet_tag"))
    return pl.concat(parts).unique()


def build_tccc_map(xlsx=TAXONOMY_XLSX, out=TCCC_MAP):
    """Sheet '1. TCCCWIPO Taxonomy' -> tccc_map.csv (cpc_prefix, tccc_field_no, tccc_sector, tccc_field).
    'H04N 3/%' becomes prefix 'H04N3/', 'F21H%' becomes 'F21H', 'H10%' becomes 'H10'."""
    import pandas as pd
    df = pd.read_excel(xlsx, sheet_name="1. TCCCWIPO Taxonomy", dtype=str).iloc[:, :3]
    df.columns = ["tccc_sector", "tccc_field", "codes"]
    df = df.dropna(subset=["codes"]).reset_index(drop=True)
    df["tccc_field_no"] = df.index + 1
    df["cpc_prefix"] = df["codes"].str.split(";")
    df = df.explode("cpc_prefix")
    df["cpc_prefix"] = df["cpc_prefix"].str.replace("%", "").str.replace(" ", "").str.strip()
    df = df[["cpc_prefix", "tccc_field_no", "tccc_sector", "tccc_field"]]
    df.to_csv(out, index=False)
    print(f"wrote {out.name}: {len(df)} prefixes, {df.tccc_field_no.nunique()} fields")
    return df


def assign_tccc(groups):
    """Adds tccc_field_no (string) to a DataFrame with cpc_group."""
    rules = pl.read_csv(TCCC_MAP, infer_schema=False).select("cpc_prefix", "tccc_field_no")
    return _longest_prefix_match(groups, rules, "cpc_group", ["tccc_field_no"])


def mfg_rules():
    """Effective manufacturing-flag rules: TCCC field flags expanded to CPC prefixes (provisional draft),
    refined by mfg_flag_overrides.csv. Longest prefix wins; an override replaces an identical draft prefix."""
    draft = (pl.read_csv(TCCC_MAP, infer_schema=False)
             .join(pl.read_csv(TCCC_FLAGS, infer_schema=False).select("tccc_field_no", "mfg_flag"), on="tccc_field_no")
             .select("cpc_prefix", "mfg_flag"))
    over = (pl.read_csv(MFG_OVERRIDES, infer_schema=False).select("cpc_prefix", "mfg_flag")
            .filter(pl.col("cpc_prefix").is_not_null()))
    bad = over.filter(~pl.col("mfg_flag").is_in(list(MFG_SCORE)))
    if bad.height:
        raise ValueError(f"mfg_flag must be Yes/Partial/No: {bad}")
    return pl.concat([draft.join(over, on="cpc_prefix", how="anti"), over])


def assign_mfg(groups):
    """Adds mfg_flag (Yes/Partial/No; null if no rule) to a DataFrame with cpc_group."""
    return _longest_prefix_match(groups, mfg_rules(), "cpc_group", ["mfg_flag"])


def load_cpc_titles():
    """CPC subclass -> title, from the newest CPCTitleList*.zip in data/reference (empty table if missing).
    Download from https://www.cooperativepatentclassification.org/cpcSchemeAndDefinitions/bulk"""
    files = sorted(REFERENCE_DIR.glob("CPCTitleList*.zip"))
    if not files:
        print("No CPC title file in data/reference/ - titles left empty")
        return pl.DataFrame(schema={"cpc_subclass": pl.String, "subclass_title": pl.String})
    rows = []
    with zipfile.ZipFile(files[-1]) as z:
        for name in z.namelist():
            if name.endswith(".txt"):
                for line in z.read(name).decode("utf-8", "ignore").splitlines():
                    parts = line.split("\t")
                    if len(parts[0]) == 4:  # subclass rows look like "H01M<tab><tab>title"
                        rows.append((parts[0], parts[-1].strip()))
    return pl.DataFrame(rows, schema=["cpc_subclass", "subclass_title"], orient="row").unique("cpc_subclass")


if __name__ == "__main__":
    build_subclass_map()
    build_tccc_map()
    print(subcategories())
