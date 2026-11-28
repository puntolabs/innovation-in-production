"""Step 1: turn the raw PatentsView TSV files into small parquet files, then load them."""
import zipfile

import polars as pl

from src.config import INTERIM_DIR, RAW_DIR

# Columns we keep from each table. Everything else is dropped when converting.
TABLES = {
    "g_patent": ["patent_id", "patent_type", "patent_date", "patent_title", "withdrawn"],
    "g_cpc_current": ["patent_id", "cpc_sequence", "cpc_type", "cpc_subclass", "cpc_group"],
    "g_inventor_disambiguated": ["patent_id", "inventor_sequence", "inventor_id", "location_id"],
    "g_assignee_disambiguated": ["patent_id", "assignee_sequence", "assignee_id",
                                 "disambig_assignee_organization",
                                 "disambig_assignee_individual_name_last", "assignee_type",
                                 "location_id"],
    "g_location_disambiguated": ["location_id", "disambig_city", "disambig_state",
                                 "disambig_country", "county", "state_fips", "county_fips",
                                 "latitude", "longitude"],
    "g_patent_abstract": ["patent_id", "patent_abstract"],  # optional
    "g_application": ["patent_id", "application_id", "filing_date"],  # filing year; optional until downloaded
    # priority claims for granted patents
    "g_foreign_priority": ["patent_id", "priority_claim_kind", "filing_date", "foreign_country_filed"],
    "g_pct_data": ["patent_id", "published_or_filed_date", "pct_371_date", "pct_doc_type"],
    "g_us_rel_doc": ["patent_id", "related_doc_type", "related_doc_kind", "related_doc_published_date"],
    # pre-grant publications (stability tests, src/pgpub.py)
    "pg_published_application": ["pgpub_id", "application_id", "filing_date", "patent_type", "filing_type",
                                 "published_date", "wipo_kind"],
    "pg_cpc_current": ["pgpub_id", "cpc_sequence", "cpc_type", "cpc_subclass", "cpc_group", "cpc_version_indicator"],
    "pg_cpc_at_issue": ["pgpub_id", "cpc_sequence", "cpc_type", "cpc_subclass", "cpc_group", "cpc_action_date"],
    "pg_inventor_disambiguated": ["pgpub_id", "inventor_sequence", "location_id"],
    "pg_applicant_not_disambiguated": ["pgpub_id", "applicant_sequence", "raw_applicant_organization",
                                       "applicant_type", "applicant_authority"],
    "pg_assignee_disambiguated": ["pgpub_id", "assignee_sequence", "assignee_id", "disambig_assignee_organization",
                                  "disambig_assignee_individual_name_last", "assignee_type"],
    "pg_location_disambiguated": ["location_id", "disambig_city", "disambig_state", "disambig_country", "county",
                                  "state_fips", "county_fips", "latitude", "longitude"],
    "pg_foreign_priority": ["pgpub_id", "priority_claim_kind", "filing_date", "foreign_country_filed"],
    "pg_pct_data": ["pgpub_id", "published_or_filed_date", "pct_371_date", "pct_doc_type"],
    "pg_us_rel_doc": ["pgpub_id", "related_doc_type", "related_doc_kind", "related_doc_published_date"],
}
OPTIONAL_TABLES = {"g_patent_abstract", "g_application", "g_foreign_priority", "g_pct_data", "g_us_rel_doc",
                   "pg_published_application", "pg_cpc_current", "pg_cpc_at_issue", "pg_assignee_disambiguated", "pg_applicant_not_disambiguated", "pg_inventor_disambiguated",
                   "pg_location_disambiguated", "pg_foreign_priority", "pg_pct_data", "pg_us_rel_doc"}


def convert_to_parquet(name, overwrite=False):
    """Unzip data/raw/<name>.tsv.zip and write data/interim/<name>.parquet (only TABLES columns)."""
    out = INTERIM_DIR / f"{name}.parquet"
    if out.exists() and not overwrite:
        print(f"{name}: parquet already exists, skipping")
        return out

    tsv = RAW_DIR / f"{name}.tsv"
    if not tsv.exists():
        zip_path = RAW_DIR / f"{name}.tsv.zip"
        if not zip_path.exists():
            raise FileNotFoundError(f"Download {zip_path.name} into {RAW_DIR}")
        print(f"{name}: unzipping...")
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(RAW_DIR)

    # Read everything as text (infer_schema=False) so odd values never break the read.
    # Empty fields ("") become null, so "missing" always means null downstream.
    lf = pl.scan_csv(tsv, separator="\t", quote_char='"', infer_schema=False,
                     null_values=[""], truncate_ragged_lines=True)
    available = lf.collect_schema().names()
    keep = [c for c in TABLES[name] if c in available]
    missing = set(TABLES[name]) - set(keep)
    if missing:
        print(f"{name}: columns not found and skipped: {missing}")

    INTERIM_DIR.mkdir(parents=True, exist_ok=True)
    print(f"{name}: writing parquet...")
    lf.select(keep).sink_parquet(out)
    return out


def scan(name):
    """Lazy handle on one converted table (nothing is read until .collect())."""
    return pl.scan_parquet(INTERIM_DIR / f"{name}.parquet")


def load_patents(years, patent_types=("utility",)):
    """Granted patents in the given grant years: patent_id, patent_date, year, patent_title."""
    patents = scan("g_patent")
    if "withdrawn" in patents.collect_schema().names():
        patents = patents.filter(pl.col("withdrawn").fill_null("0") != "1")
    return (
        patents
        .with_columns(pl.col("patent_date").str.to_date(strict=False))
        .with_columns(year=pl.col("patent_date").dt.year())
        .filter(pl.col("year").is_in(list(years)),
                pl.col("patent_type").is_in(list(patent_types)))
        .select("patent_id", "patent_date", "year", "patent_title")
    )
