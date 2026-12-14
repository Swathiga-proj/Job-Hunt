"""Import target companies from an .xlsx file.

CLI:   python -m app.import_companies data/target_companies.xlsx
       python -m app.import_companies --template data/target_companies.xlsx   (blank template)
Web:   upload the same file on the review page (/companies).

Columns (header names are case-insensitive; only Company is required):
  Company | Careers URL | Website | Keywords | Active   (ATS and Slug columns are optional extras)
Leave Careers URL blank and the app finds the careers page itself (see discover.py).
Careers URL can be ANY job board / careers page link. Greenhouse, Lever, Ashby and Workable links are
read through their APIs (detected for you); any other page is scraped.
Company can be left blank when a URL is given.
"""
import re
import sys
from urllib.parse import urlparse

from openpyxl import Workbook, load_workbook

from .db import Company, Session, init_db

ATS_PATTERNS = [
    ("greenhouse", re.compile(r"greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)")),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)")),
]

ALIASES = {
    "company": "name", "companies": "name", "name": "name", "company name": "name",
    "careers url": "careers_url", "careers": "careers_url", "url": "careers_url",
    "careers page": "careers_url", "careers_url": "careers_url",
    "website": "website", "domain": "website", "homepage": "website", "site": "website",
    "ats": "ats", "slug": "slug", "keywords": "keywords", "active": "active",
    "remote scope": "remote_scope",
    "remote_scope": "remote_scope",
    "scope": "remote_scope",
}
GLOBAL_SCOPES = ("GLOBAL", "EU / EEA + US", "EU / EEA (SOME GLOBAL)")

def is_global_scope(scope: str) -> bool:
    s = (scope or "").upper()
    return "GLOBAL" in s or ("EU" in s and "US" in s)

def detect_ats(url: str) -> tuple[str, str]:
    for ats, pat in ATS_PATTERNS:
        m = pat.search(url or "")
        if m:
            return ats, m.group(1)
    return "", ""


def import_xlsx(source) -> dict:
    """`source` is a path or a file-like object. Upserts companies by name."""
    init_db()
    ws = load_workbook(source, read_only=True, data_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = [ALIASES.get(str(h or "").strip().lower()) for h in next(rows)]
    if not any(h in header for h in ("name", "careers_url", "website")):
        raise ValueError("The sheet needs a 'Company' column (or 'Careers URL' / 'Website') in the first row.")

    added = updated = 0
    to_discover: list[str] = []
    with Session() as s:
        for row in rows:
            d = {h: (str(v).strip() if v is not None else "") for h, v in zip(header, row) if h}
            if not d.get("name"):  # link only: name it after the site
                link = d.get("careers_url") or d.get("website")
                if link:
                    d["name"] = urlparse(link if "//" in link else "//" + link).netloc.removeprefix("www.")
            if not d.get("name"):
                continue
            ats, slug = d.get("ats", "").lower(), d.get("slug", "")
            if not (ats and slug):
                ats, slug = detect_ats(d.get("careers_url", ""))
            if not ats and d.get("careers_url"):
                ats = "generic"  # any other careers page: scraped
            active = d.get("active", "yes").lower() not in ("no", "n", "false", "0")
            c = s.query(Company).filter(Company.name.ilike(d["name"])).first()
            if c is None and d.get("careers_url"):
                # Repair a name previously inferred from a URL-only import.
                host = urlparse(d["careers_url"]).netloc.removeprefix("www.")
                c = s.query(Company).filter(Company.name.ilike(host),
                                            Company.careers_url == d["careers_url"]).first()
                if c is not None:
                    c.name = d["name"]
            if c:
                updated += 1
            else:
                c = Company(name=d["name"])
                s.add(c)
                added += 1
            c.careers_url = d.get("careers_url", "")
            c.website = d.get("website", "")
            c.ats, c.slug = ats, slug
            c.keywords = d.get("keywords", "")
            c.active = active
            if "remote_scope" in d:
                c.remote_scope = d["remote_scope"]
            if not ats:
                to_discover.append(d["name"])
        s.commit()
    return {"added": added, "updated": updated, "to_discover": to_discover}


def make_template(path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Target companies"
    ws.append(["Company", "Careers URL", "Website", "Keywords", "Active"])
    ws.append(["Example Greenhouse Co", "https://boards.greenhouse.io/examplecompany", "", "ios, swift", "yes"])
    ws.append(["Example Custom Site", "https://example.com/careers", "", "", "yes"])
    ws.append(["Example Name Only", "", "", "", "yes"])  # the app finds the careers page itself
    ws.append(["Example With Website", "", "https://example.com", "python, backend", "yes"])
    for col, w in zip("ABCDE", (28, 52, 30, 28, 8)):
        ws.column_dimensions[col].width = w
    wb.save(path)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--template":
        make_template(sys.argv[2])
        print("Template written to", sys.argv[2])
    elif len(sys.argv) == 2:
        print(import_xlsx(sys.argv[1]))
    else:
        print(__doc__)
