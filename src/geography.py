"""Step 3: attach locations (state, county FIPS, metro/CBSA) with fractional weights."""
import urllib.request
from pathlib import Path

import pandas as pd
import polars as pl

from src.config import REFERENCE_DIR
from src.load import scan

CBSA_URL = ("https://www2.census.gov/programs-surveys/metro-micro/geographies/"
            "reference-files/2023/delineation-files/list1_2023.xlsx")
CBSA_FILE = REFERENCE_DIR / "cbsa_list1_2023.xlsx"

# Map layers for the app (downloaded once into data/reference/).
# County boundaries: Census cartographic boundary file, 2020 vintage, 1:20m. 2020 (not 2023) because PatentsView
# still uses Connecticut's old counties (09001...), which the 2022+ files replace with planning regions.
COUNTY_SHP_URL = "https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_county_20m.zip"
COUNTY_GEOJSON = REFERENCE_DIR / "us_counties_2020_20m.geojson"
# Metro points: Census Gazetteer, CBSA internal points (lat/lon), 2023 delineation (same as CBSA_FILE).
GAZ_CBSA_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2023_Gazetteer/2023_Gaz_cbsa_national.zip"
GAZ_CBSA_FILE = REFERENCE_DIR / "2023_Gaz_cbsa_national.zip"

# The 2023 Census file uses Connecticut's new planning regions, not its old counties.
# PatentsView may still use the old county codes, so map those by hand (approximate).
CT_OLD_COUNTIES = {
    "09001": "14860",  # Fairfield  -> Bridgeport-Stamford-Danbury
    "09003": "25540",  # Hartford   -> Hartford
    "09005": "45860",  # Litchfield -> Torrington (micro)
    "09007": "25540",  # Middlesex  -> Hartford
    "09009": "35300",  # New Haven  -> New Haven
    "09011": "35980",  # New London -> Norwich-New London
    "09013": "25540",  # Tolland    -> Hartford
    "09015": "49340",  # Windham    -> Worcester, MA-CT
}


def load_cbsa():
    """County FIPS (5 digits) -> CBSA code, title, and type (metro / micro)."""
    if not CBSA_FILE.exists():  # small file (~150 KB); Census blocks requests without a User-Agent
        CBSA_FILE.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(CBSA_URL, headers={"User-Agent": "Mozilla/5.0"})
        CBSA_FILE.write_bytes(urllib.request.urlopen(request).read())
    df =pd.read_excel(CBSA_FILE, skiprows=2, dtype=str).dropna(subset=["FIPS County Code"])
    df["county_fips5"] = df["FIPS State Code"].str.zfill(2) + df["FIPS County Code"].str.zfill(3)
    df = df.rename(columns={"CBSA Code": "cbsa_code", "CBSA Title": "cbsa_title",
                            "Metropolitan/Micropolitan Statistical Area": "cbsa_type"})
    df["cbsa_type"] = df["cbsa_type"].str.split().str[0]  # "Metropolitan" / "Micropolitan"
    df = df[["county_fips5", "cbsa_code", "cbsa_title", "cbsa_type"]]

    titles = df.drop_duplicates("cbsa_code").set_index("cbsa_code")
    ct = pd.DataFrame({"county_fips5": list(CT_OLD_COUNTIES), "cbsa_code": list(CT_OLD_COUNTIES.values())})
    ct = ct.join(titles[["cbsa_title", "cbsa_type"]], on="cbsa_code")
    return pl.from_pandas(pd.concat([df, ct], ignore_index=True)).lazy()


def _download(url, path):
    """Download once (Census blocks requests without a User-Agent)."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        path.write_bytes(urllib.request.urlopen(request).read())
        print(f"downloaded {path.name} ({path.stat().st_size / 1e6:.1f} MB)")
    return path


def county_geojson():
    """Path to the county GeoJSON (feature id = 5-digit FIPS, properties: name, state).
    Built once from the Census shapefile; needs geopandas only for that first build."""
    if not COUNTY_GEOJSON.exists():
        import tempfile
        import geopandas as gpd
        with tempfile.TemporaryDirectory() as tmp:
            zpath = _download(COUNTY_SHP_URL, Path(tmp) / "counties.zip")
            g = gpd.read_file(f"zip://{zpath}")
        g = g.to_crs(4326)
        g["geometry"] = g.geometry.simplify(0.005, preserve_topology=True)  # ~500 m; keeps the file small
        g = g.rename(columns={"GEOID": "id", "NAMELSAD": "name", "STUSPS": "state"})[["id", "name", "state", "geometry"]]
        g = g.set_index("id", drop=False)
        import json
        gj = json.loads(g.to_json(drop_id=False, to_wgs84=True))
        rnd = lambda c: [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], 3), round(c[1], 3)]
        for f in gj["features"]:  # 3 decimals (~100 m) is plenty at national zoom and halves the file
            f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
            f.pop("bbox", None)
        COUNTY_GEOJSON.write_text(json.dumps(gj, separators=(",", ":")))
        print(f"wrote {COUNTY_GEOJSON.name}: {len(g)} counties ({COUNTY_GEOJSON.stat().st_size / 1e6:.1f} MB)")
    return COUNTY_GEOJSON


def county_names():
    """5-digit county FIPS -> 'Name County, ST' from the Census county boundaries (one name per county).
    PatentsView spells county names inconsistently ('McNairy' / 'McNairy County'), so names come from here."""
    import json
    gj = json.loads(county_geojson().read_text())
    return pl.DataFrame([(f["id"], f"{f['properties']['name']}, {f['properties']['state']}") for f in gj["features"]],
                        schema=["region_id", "census_name"], orient="row")


def load_cbsa_points():
    """CBSA code -> name, internal point lat/lon (Census Gazetteer 2023)."""
    _download(GAZ_CBSA_URL, GAZ_CBSA_FILE)
    df = pd.read_csv(GAZ_CBSA_FILE, sep="\t", dtype={"GEOID": str}, compression="zip")
    df.columns = [c.strip() for c in df.columns]
    return pl.from_pandas(df.rename(columns={"GEOID": "cbsa_code", "NAME": "cbsa_name",
                                             "INTPTLAT": "lat", "INTPTLONG": "lon"})[["cbsa_code", "cbsa_name", "lat", "lon"]])


def load_locations(table="g_location_disambiguated"):
    """PatentsView locations with clean 2-digit state FIPS and 5-digit county FIPS, plus CBSA.
    table: "g_location_disambiguated" (granted) or "pg_location_disambiguated" (pre-grant)."""
    as_int = lambda c: pl.col(c).cast(pl.Float64, strict=False).cast(pl.Int64)  # handles "6" and "6.0"
    state, county = as_int("state_fips"), as_int("county_fips")
    # county_fips is sometimes only the 3-digit county part; add the state part if so.
    fips5 = pl.when(county < 1000).then(state * 1000 + county).otherwise(county)
    return (
        scan(table)
        .with_columns(
            country=pl.col("disambig_country"),
            state=pl.col("disambig_state"),
            state_fips=state.cast(pl.String).str.zfill(2),
            county_fips5=fips5.cast(pl.String).str.zfill(5),
        )
        .join(load_cbsa(), on="county_fips5", how="left")
        .select("location_id", "country", "state", "state_fips", "county", "county_fips5",
                "cbsa_code", "cbsa_title", "cbsa_type")
    )


def patent_locations(patents, source="inventor"):
    """One row per (patent, inventor) or (patent, assignee), with location and a weight.

    weight = 1 / number of inventors (or assignees) on the patent, so each patent
    adds up to 1 across all its places (fractional counting).
    """
    table = {"inventor": "g_inventor_disambiguated", "assignee": "g_assignee_disambiguated"}[source]
    people = (
        scan(table)
        .join(patents.select("patent_id"), on="patent_id", how="semi")
        .select("patent_id", "location_id")
        .with_columns(weight=1 / pl.len().over("patent_id"))
    )
    return people.join(load_locations(), on="location_id", how="left")


def load_assignees(patents):
    """patent_id, assignee_id, assignee_name (organization, or last name for individuals)."""
    return (
        scan("g_assignee_disambiguated")
        .join(patents.select("patent_id"), on="patent_id", how="semi")
        .select(
            "patent_id", "assignee_id",
            assignee_name=pl.coalesce("disambig_assignee_organization",
                                      "disambig_assignee_individual_name_last"),
        )
    )
