"""One command for the production technology app (one page, one static window).

    python3 build_prodtech.py            # tables (src/prodtech.py) + checks + app/index.html (src/html_prodtech.py)
    python3 build_prodtech.py --html     # only rebuild app/index.html from the existing tables

Reruns src.weekly + src.pgpub first if a new weekly zip landed in data/raw/weekly/.
After editing data/reference/taxonomy/prodtech_areas.csv or the PRODTECH_* settings in src/config.py, run the full
command. The old dashboard (app/_archive_v1/) is built by build.py / src/html_app.py and is no longer updated.
"""
import argparse

from src import html_prodtech, prodtech

ap = argparse.ArgumentParser()
ap.add_argument("--html", action="store_true", help="only rebuild app/index.html")
a = ap.parse_args()

if not a.html:
    prodtech.main()      # Step 3-4: prodtech_apps, prodtech_geo, prodtech_metrics, prodtech_orgs (+ printed checks)
html_prodtech.build()    # app/index.html
