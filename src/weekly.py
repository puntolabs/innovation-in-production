"""Parse USPTO weekly application bibliographic files (ipabYYYYMMDD_wkNN.zip) into parquet.

    python3 -m src.weekly

Reads data/raw/weekly/*.zip (one concatenated XML per zip, one <us-patent-application> document each).
Revised files (_r1) replace the original of the same week; exact duplicates such as "x (1).zip" are skipped.
Writes data/processed/weekly/:
  apps.parquet       1 row / publication: pgpub_id, kind, published_date, application_id, appl_type, filing_date,
                     earliest priority date (+ which claim type set it), counts of each claim type, source_file
  cpc.parquet        pgpub_id x CPC: cpc_sequence, cpc_group (same format as g_cpc_current, e.g. "H10P50/20"), is_main
  inventors.parquet  pgpub_id x inventor: inventor_sequence, city, state, country
  orgs.parquet       pgpub_id x organization named as applicant or assignee: role, orgname, city, state, country
Priority date = earliest of: foreign/national priority claims, US provisionals, US parent applications
(continuation / division / CIP parents), PCT filing date; else the US filing date.
"""
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date

import polars as pl

from src import config

WEEKLY_DIR = config.RAW_DIR / "weekly"
OUT_DIR = config.PROCESSED_DIR / "weekly"
DOCTYPE = re.compile(r"<!DOCTYPE[^\[>]*(\[[^\]]*\])?\s*>")


def _d(s):
    """'20240327' -> date, else None (some claims have 00 days/months or junk)."""
    if not s or len(s) != 8 or not s.isdigit():
        return None
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    except ValueError:
        return None


def _t(el, path):
    x = el.find(path)
    return x.text.strip() if x is not None and x.text else None


def week_files():
    """One zip per publication date; _r1 wins over the original; '(1)' copies dropped."""
    files = {}
    for f in sorted(WEEKLY_DIR.glob("ipab*.zip")):
        if " (" in f.name:
            continue
        key = f.name[4:12]
        if key not in files or "_r" in f.name:
            files[key] = f
    return [files[k] for k in sorted(files)]


def parse_doc(xml, source):
    root = ET.fromstring(DOCTYPE.sub("", xml, count=1))
    bib = root.find("us-bibliographic-data-application")
    pub = bib.find("publication-reference/document-id")
    app = bib.find("application-reference")
    pid = _t(pub, "doc-number")
    filing = _d(_t(app, "document-id/date"))

    claims = []  # (date, type)
    for pc in bib.findall("priority-claims/priority-claim"):
        claims.append((_d(_t(pc, "date")), "foreign_" + (pc.get("kind") or "na")))
    rel = bib.find("us-related-documents")
    if rel is not None:
        for p in rel.findall("us-provisional-application/document-id"):
            claims.append((_d(_t(p, "date")), "us_provisional"))
        for p in rel.findall(".//relation/parent-doc/document-id"):
            claims.append((_d(_t(p, "date")), "us_parent"))
    pct = bib.find("pct-or-regional-filing-data/document-id")
    if pct is not None:
        claims.append((_d(_t(pct, "date")), "pct"))
    valid = [(d, t) for d, t in claims if d is not None and (filing is None or d <= filing)]
    if valid:
        prio, src = min(valid)
    else:
        prio, src = filing, "filing_date"

    row = dict(pgpub_id=pid, kind=_t(pub, "kind"), published_date=_d(_t(pub, "date")),
               application_id=_t(app, "document-id/doc-number"), appl_type=app.get("appl-type"),
               filing_date=filing, priority_date=prio, priority_source=src,
               n_foreign=sum(t.startswith("foreign") for _, t in claims),
               n_provisional=sum(t == "us_provisional" for _, t in claims),
               n_parent=sum(t == "us_parent" for _, t in claims), has_pct=any(t == "pct" for _, t in claims),
               n_claims_unparsed=sum(d is None for d, _ in claims), source_file=source)

    cpcs, seq = [], 0
    for block, is_main in (("classifications-cpc/main-cpc", True), ("classifications-cpc/further-cpc", False)):
        for c in bib.findall(block + "/classification-cpc"):
            g = "{}{}{}{}/{}".format(_t(c, "section"), _t(c, "class"), _t(c, "subclass"),
                                     _t(c, "main-group"), _t(c, "subgroup"))
            cpcs.append(dict(pgpub_id=pid, cpc_sequence=seq, cpc_group=g, is_main=is_main))
            seq += 1

    invs = []
    for inv in bib.findall("us-parties/inventors/inventor"):
        a = inv.find("addressbook/address")
        invs.append(dict(pgpub_id=pid, inventor_sequence=int(inv.get("sequence") or 0),
                         city=_t(a, "city") if a is not None else None,
                         state=_t(a, "state") if a is not None else None,
                         country=_t(a, "country") if a is not None else None))
    orgs = []
    for role, path in (("applicant", "us-parties/us-applicants/us-applicant"), ("assignee", "assignees/assignee")):
        for o in bib.findall(path):
            name = _t(o, "addressbook/orgname")
            if name:
                orgs.append(dict(pgpub_id=pid, role=role, orgname=name, city=_t(o, "addressbook/address/city"),
                                 state=_t(o, "addressbook/address/state"),
                                 country=_t(o, "addressbook/address/country")))
    return row, cpcs, invs, orgs


def parse_zip(path):
    with zipfile.ZipFile(path) as z:
        name = [n for n in z.namelist() if n.lower().endswith(".xml")][0]
        text = z.read(name).decode("utf-8")
    docs = ["<?xml " + d for d in text.split("<?xml ")[1:]]
    apps, cpc, inv, org, errors = [], [], [], [], 0
    for d in docs:
        try:
            r, c, i, o = parse_doc(d, path.name)
        except ET.ParseError:
            errors += 1
            continue
        apps.append(r)
        cpc += c
        inv += i
        org += o
    return apps, cpc, inv, org, len(docs), errors


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    A, C, I, O = [], [], [], []
    for f in week_files():
        a, c, i, o, n, err = parse_zip(f)
        O += o
        print(f"  {f.name}: {n:,} docs, {len(a):,} parsed, {err} errors")
        A += a
        C += c
        I += i
    apps = pl.DataFrame(A)
    n0 = apps.height
    apps = apps.unique("pgpub_id", keep="last", maintain_order=True)
    print(f"apps: {n0:,} rows -> {apps.height:,} unique publications")
    pl.DataFrame(C).unique(["pgpub_id", "cpc_sequence"], keep="last").write_parquet(OUT_DIR / "cpc.parquet")
    pl.DataFrame(I).unique(["pgpub_id", "inventor_sequence"], keep="last").write_parquet(OUT_DIR / "inventors.parquet")
    apps.write_parquet(OUT_DIR / "apps.parquet")
    pl.DataFrame(O).unique().write_parquet(OUT_DIR / "orgs.parquet")


if __name__ == "__main__":
    main()
