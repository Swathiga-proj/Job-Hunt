"""Step 1 - pull listings posted in the last N days.

Each source is a function returning dicts shaped like `_job(...)`.
To add a source, write another function and add it to SOURCES.

company_boards reads the companies you imported from xlsx:
  * Greenhouse / Lever / Ashby / Workable boards -> their public JSON APIs (fast, full descriptions)
  * any other careers page                       -> generic scraper (see _generic); uses a headless
                                                    browser when the page needs JavaScript
  * company with only a name                     -> careers page found automatically (discover.py)
"""
import datetime as dt
import hashlib
import html
import json
import logging
import re
from email.utils import parsedate_to_datetime
from types import SimpleNamespace
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from . import config, discover
from .import_companies import detect_ats

log = logging.getLogger("sources")
UA = {"User-Agent": "Mozilla/5.0 (compatible; jobhunt-bot/1.0)"}


def _clean(text: str) -> str:
    text = html.unescape(text or "")  # Greenhouse sends escaped HTML, so unescape first
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _parse_dt(value):
    """Normalize feed dates to naive UTC, matching the database and cutoff."""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, dt.datetime):
            parsed = value
        elif isinstance(value, (int, float)) or re.fullmatch(r"\d+(?:\.\d+)?", str(value).strip()):
            timestamp = float(value)
            if timestamp > 100_000_000_000:  # APIs may supply milliseconds
                timestamp /= 1000
            parsed = dt.datetime.fromtimestamp(timestamp, dt.timezone.utc)
        else:
            text = str(value).strip()
            try:
                parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(dt.timezone.utc).replace(tzinfo=None)
        return parsed
    except (ValueError, TypeError, OverflowError, OSError):
        log.warning("Ignoring invalid posting date: %r", value)
        return None


def job_id(source: str, url: str) -> str:
    return hashlib.sha1(f"{source}|{url}".encode()).hexdigest()


def _job(source, title, company, location, url, desc, posted) -> dict:
    return {
        "id": job_id(source, url),
        "source": source,
        "title": _clean(title)[:300],
        "company": _clean(company)[:200],
        "location": _clean(location)[:200],
        "url": url,
        "description": _clean(desc),
        "posted_at": _parse_dt(posted),
    }


# ---------------------------------------------------------------- job aggregators

# ---------------------------------------------------------------- remote job boards
# Requires: httpx, feedparser (for We Work Remotely)
#   pip install feedparser

def himalayas(profile: dict) -> list[dict]:
    """Free public API – no key. Structured remote jobs."""
    out = []
    queries = profile.get("remote_queries", profile.get("queries", ["python backend"]))
    for q in queries:
        for page in range(1, 4):  # search uses page numbers, not cursors
            params = {"search": q, "page": page, "sort": "recent"}
            r = httpx.get(
                "https://himalayas.app/jobs/api/search",
                params=params,
                headers=UA,
                timeout=30,
            )
            r.raise_for_status()
            data = r.json()
            for j in data.get("jobs", []):
                loc = j.get("locationRestrictions") or ["Remote"]
                if isinstance(loc, list):
                    loc = ", ".join(loc) or "Remote"
                out.append(_job(
                    "himalayas",
                    j.get("title", ""),
                    j.get("companyName", ""),
                    loc,
                    j.get("applicationLink") or j.get("url")
                    or f"https://himalayas.app/jobs/{j.get('slug', '')}",
                    j.get("description") or j.get("excerpt") or "",
                    j.get("pubDate") or j.get("publishedAt") or j.get("updatedAt")
                    or dt.datetime.utcnow().isoformat(),
                ))
            if not data.get("jobs") or page * data.get("limit", 20) >= data.get("totalCount", 0):
                break
    return out


def remoteok(profile: dict) -> list[dict]:
    """Free JSON feed. First element is a legal notice – skip it."""
    r = httpx.get("https://remoteok.com/api", headers=UA, timeout=30)
    r.raise_for_status()
    data = r.json()
    out = []
    keywords = [k.lower() for k in profile.get("title_keywords", [])] or [
        "python", "backend", "fastapi", "django",
    ]
    for j in data[1:]:  # skip legal notice
        title = j.get("position") or j.get("title") or ""
        if keywords and not any(k in title.lower() for k in keywords):
            continue
        out.append(_job(
            "remoteok",
            title,
            j.get("company", ""),
            j.get("location") or "Remote",
            j.get("url") or f"https://remoteok.com/remote-jobs/{j.get('id')}",
            j.get("description") or "",
            j.get("date") or j.get("created_at") or dt.datetime.utcnow().isoformat(),
        ))
    return out


def jobicy(profile: dict) -> list[dict]:
    """Free public remote jobs API."""
    out = []
    queries = profile.get("remote_queries", profile.get("queries", ["python"]))
    for q in queries:
        r = httpx.get(
            "https://jobicy.com/api/v2/remote-jobs",
            params={"count": 50, "tag": q},
            headers=UA,
            timeout=30,
        )
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            out.append(_job(
                "jobicy",
                j.get("jobTitle", ""),
                j.get("companyName", ""),
                j.get("jobGeo") or "Remote",
                j.get("url") or j.get("jobUrl", ""),
                j.get("jobDescription") or j.get("jobExcerpt") or "",
                j.get("pubDate") or dt.datetime.utcnow().isoformat(),
            ))
    return out


def weworkremotely(profile: dict) -> list[dict]:
    """Public RSS feeds (no key). Prefer programming / backend categories."""
    import feedparser

    feeds = [
        "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "https://weworkremotely.com/remote-jobs.rss",
    ]
    keywords = [k.lower() for k in profile.get("title_keywords", [])] or [
        "python", "backend", "fastapi", "django", "api",
    ]
    seen, out = set(), []
    for feed_url in feeds:
        try:
            response = httpx.get(feed_url, headers=UA, timeout=30, follow_redirects=True)
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            if feed.bozo and not feed.entries:
                raise ValueError(f"Invalid RSS: {feed.bozo_exception}")
        except Exception as e:
            log.warning("WWR feed failed %s: %s", feed_url, e)
            continue
        for entry in feed.entries:
            link = entry.get("link") or ""
            if not link or link in seen:
                continue
            title = entry.get("title") or ""
            # WWR titles often look like "Company: Role"
            company = entry.get("author") or ""
            if ": " in title:
                title_company, title = title.split(": ", 1)
                company = company or title_company
            if keywords and not any(k in title.lower() for k in keywords):
                continue
            seen.add(link)
            published = (
                entry.get("published")
                or entry.get("updated")
                or dt.datetime.utcnow().isoformat()
            )
            out.append(_job(
                "weworkremotely",
                title,
                company,
                entry.get("region") or "Remote",
                link,
                "\n".join(part.get("value", "") for part in entry.get("content", []))
                or entry.get("description") or entry.get("summary") or "",
                published,
            ))
    return out


def jobgether(profile: dict) -> list[dict]:
    """Free public API – no key."""
    out = []
    queries = profile.get("remote_queries", profile.get("queries", ["python backend"]))
    for q in queries:
        r = httpx.get(
            "https://jobgether.com/api/v1/jobs",
            params={
                "keyword": q,
                "remoteType": "full-remote",
                "limit": 25,
                "sort": "date",
            },
            headers=UA,
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        jobs = data if isinstance(data, list) else data.get("jobs") or data.get("data") or []
        for j in jobs:
            out.append(_job(
                "jobgether",
                j.get("title") or j.get("jobTitle") or "",
                j.get("company") or j.get("companyName") or "",
                j.get("location") or "Remote",
                j.get("url") or j.get("jobUrl") or "",
                j.get("description") or j.get("excerpt") or "",
                j.get("postedAt") or j.get("publishedAt") or j.get("createdAt")
                or dt.datetime.utcnow().isoformat(),
            ))
    return out


def workingnomads(profile: dict) -> list[dict]:
    """Public exposed_jobs feed (newest ~50)."""
    r = httpx.get(
        "https://www.workingnomads.com/api/exposed_jobs/",
        headers=UA,
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    jobs = data if isinstance(data, list) else data.get("jobs") or data.get("data") or []
    keywords = [k.lower() for k in profile.get("title_keywords", [])] or [
        "python", "backend", "fastapi", "django",
    ]
    out = []
    for j in jobs:
        title = j.get("title") or j.get("position") or ""
        if keywords and not any(k in title.lower() for k in keywords):
            continue
        out.append(_job(
            "workingnomads",
            title,
            j.get("company_name") or j.get("company") or "",
            j.get("location") or j.get("region") or "Remote",
            j.get("url") or j.get("apply_url") or "",
            j.get("description") or "",
            j.get("pub_date") or j.get("published_at") or j.get("created_at")
            or dt.datetime.utcnow().isoformat(),
        ))
    return out

def remotive(profile: dict) -> list[dict]:
    """Free, no key. Remote jobs only."""
    out = []
    queries = profile.get("remote_queries", profile.get("queries", ["python"]))
    for q in queries:
        r = httpx.get(
            "https://remotive.com/api/remote-jobs",
            params={"search": q, "limit": 50},
            headers=UA,
            timeout=30,
        )
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            out.append(_job(
                "remotive",
                j.get("title", ""),
                j.get("company_name", ""),
                j.get("candidate_required_location") or "Remote",
                j.get("url", ""),
                j.get("description", ""),
                j.get("publication_date") or dt.datetime.utcnow().isoformat(),
            ))
    return out

def arbeitnow(profile: dict) -> list[dict]:
    """Free public API – Europe-heavy; keep remote only."""
    r = httpx.get(
        "https://www.arbeitnow.com/api/job-board-api",
        headers=UA,
        timeout=30,
    )
    r.raise_for_status()
    keywords = [k.lower() for k in profile.get("title_keywords", [])] or [
        "python", "backend",
    ]
    out = []
    for j in r.json().get("data", []):
        title = j.get("title", "")
        if not j.get("remote"):
            continue
        if keywords and not any(k in title.lower() for k in keywords):
            continue
        out.append(_job(
            "arbeitnow",
            title,
            j.get("company_name", ""),
            j.get("location") or "Remote",
            j.get("url", ""),
            j.get("description") or "",
            j.get("created_at") or dt.datetime.utcnow().isoformat(),
        ))
    return out
# ---------------------------------------------------------------- known ATS boards
def _title_ok(title: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    return any(re.search(rf"\b{re.escape(k)}\b", title, re.I) for k in keywords)


def _greenhouse(c) -> list[dict]:
    r = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{c.slug}/jobs",
                  params={"content": "true"}, timeout=30)
    r.raise_for_status()
    return [_job("company", j["title"], c.name, (j.get("location") or {}).get("name", ""),
                 j["absolute_url"], j.get("content", ""),
                 j.get("first_published") or j["updated_at"]) for j in r.json().get("jobs", [])]


def _lever(c) -> list[dict]:
    r = httpx.get(f"https://api.lever.co/v0/postings/{c.slug}", params={"mode": "json"}, timeout=30)
    r.raise_for_status()
    return [_job("company", j["text"], c.name, (j.get("categories") or {}).get("location", ""),
                 j["hostedUrl"], j.get("descriptionPlain", ""), j["createdAt"] / 1000)
            for j in r.json()]


def _ashby(c) -> list[dict]:
    r = httpx.get(f"https://api.ashbyhq.com/posting-api/job-board/{c.slug}", timeout=30)
    r.raise_for_status()
    return [_job("company", j["title"], c.name, j.get("location", ""), j["jobUrl"],
                 j.get("descriptionPlain", ""), j["publishedAt"]) for j in r.json().get("jobs", [])]


def _workable(c) -> list[dict]:
    r = httpx.get(f"https://apply.workable.com/api/v1/widget/accounts/{c.slug}",
                  params={"details": "true"}, timeout=30)
    r.raise_for_status()
    return [_job("company", j["title"], c.name,
                 ", ".join(x for x in (j.get("city"), j.get("country")) if x),
                 j.get("url") or j["shortlink"], j.get("description", ""),
                 j.get("published_on") or j.get("created_at") or dt.datetime.utcnow().isoformat())
            for j in r.json().get("jobs", [])]


ATS_FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "workable": _workable}


# ---------------------------------------------------------------- any other careers page
MIN_DESC = 200   # job text shorter than this probably needs JavaScript to appear
MAX_RENDERS = 6  # headless-browser page loads per company per run (they are slow)


def _ld_jobs(soup: BeautifulSoup) -> list[dict]:
    """Many careers pages embed schema.org JobPosting JSON-LD (Google for Jobs needs it)."""
    found, stack = [], []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            stack.append(json.loads(tag.string or ""))
        except Exception:
            continue
    while stack:
        d = stack.pop()
        if isinstance(d, list):
            stack.extend(d)
        elif isinstance(d, dict):
            if "@graph" in d:
                stack.append(d["@graph"])
            t = d.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                found.append(d)
    return found


def _ld_loc(d: dict) -> str:
    loc = d.get("jobLocation") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    addr = loc.get("address", {}) if isinstance(loc, dict) else {}
    parts = [str(addr.get(k)) for k in ("addressLocality", "addressCountry")
             if isinstance(addr, dict) and addr.get(k)]
    return ", ".join(parts) or str(d.get("jobLocationType", ""))


def _embedded(c, soup: BeautifulSoup, base: str) -> list[dict] | None:
    """A link/iframe to a known ATS, or schema.org JobPosting data, beats guessing from links."""
    for a in soup.find_all(["a", "iframe"]):
        ats, slug = detect_ats(a.get("href") or a.get("src") or "")
        if ats in ATS_FETCHERS and slug:
            return ATS_FETCHERS[ats](SimpleNamespace(name=c.name, slug=slug))
    posts = _ld_jobs(soup)
    if posts:
        now = dt.datetime.utcnow().isoformat()
        return [_job("company", p.get("title", ""), c.name, _ld_loc(p), p.get("url") or base,
                     p.get("description", ""), p.get("datePosted") or now)
                for p in posts if p.get("title")]
    return None


def _links(soup: BeautifulSoup, base: str) -> list[tuple[str, str]]:
    cands: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True)
        href = urljoin(base, a["href"]).split("#")[0]
        if href.startswith("http") and 6 <= len(text) <= 140:
            cands.setdefault(href, text)
    return list(cands.items())[:300]


def _generic(c, kws: list[str], known: set[str]) -> list[dict]:
    """Best effort for any careers page. Tries a plain HTTP fetch first, then a headless browser.
    On each version of the page:
       1. a link to a known ATS on the page   -> use that ATS's API
       2. JSON-LD JobPosting data             -> use it directly
       3. Claude Haiku picks which links are individual jobs, then we read each job page
    """
    from . import browser, matcher  # lazy: heavy imports only on this path

    renders = 0

    def static():
        r = httpx.get(c.careers_url, headers=UA, timeout=30, follow_redirects=True)
        r.raise_for_status()
        return str(r.url), r.text

    def rendered():
        nonlocal renders
        renders += 1
        return browser.render(c.careers_url)

    picked: list[tuple[str, str]] = []
    soup, last_err = None, ""
    for load in (static, rendered):
        try:
            base, text = load()
        except Exception as e:
            last_err = str(e)
            log.info("%s: %s load failed (%s)", c.name, load.__name__, e)
            continue
        soup = BeautifulSoup(text, "html.parser")
        found = _embedded(c, soup, base)
        if found is not None:
            return found
        items = _links(soup, base)
        if len(items) >= 5:
            picked = [items[i] for i in matcher.pick_job_links(c.name, items) if 0 <= i < len(items)]
        if picked:
            break
    if soup is None:
        raise RuntimeError(f"Could not open the page: {last_err}")
    if not picked:
        raise RuntimeError("No job links found, even after loading the page in a headless browser. "
                           "Try the company's Greenhouse/Lever/Ashby link.")

    picked = [(u, t) for u, t in picked if _title_ok(t, kws)][:25]
    now = dt.datetime.utcnow().isoformat()
    out = []
    for url, title in picked:
        desc = ""
        if job_id("company", url) not in known:  # only read job pages we have not seen yet
            try:
                d = httpx.get(url, headers=UA, timeout=30, follow_redirects=True)
                desc = BeautifulSoup(d.text, "html.parser").get_text(" ", strip=True)
            except Exception:
                log.warning("could not read %s", url)
            if len(desc) < MIN_DESC and renders < MAX_RENDERS:  # text is probably built by JavaScript
                try:
                    renders += 1
                    _, html_text = browser.render(url)
                    desc = BeautifulSoup(html_text, "html.parser").get_text(" ", strip=True)
                except Exception:
                    log.warning("could not render %s", url)
        out.append(_job("company", title, c.name, "", url, desc, now))  # date unknown: first seen = now
    return out

# ---------------------------------------------------------------- location / IST filters
# Prefer global / wide remote; drop clear US-only / country-locked roles early.
# Fine-grained IST hours still belong in matcher.score (JD text).

GLOBAL_LOC_OK = re.compile(
    r"\b("
    r"remote|worldwide|global|anywhere|distributed|"
    r"work from anywhere|emea|europe|\beu\b|india|"
    r"timezone.?flexible|async|utc[\s+-]?\d|"
    r"americas|latam|apac"
    r")\b",
    re.I,
)

GLOBAL_LOC_BAD = re.compile(
    r"\b("
    r"us only|usa only|u\.s\. only|united states only|"
    r"must be (in|based in|located in) (the )?(us|usa|united states|uk|canada|germany)|"
    r"canada only|uk only|germany only|dach only|"
    r"on-?site only|office only|no remote|"
    r"must work (us )?(pacific|eastern|est|pst|pt|et) hours"
    r")\b",
    re.I,
)


WORLDWIDE_REMOTE = re.compile(
    r"\b(worldwide|anywhere|global(?:ly)?[ -]+remote|remote[ -]+global(?:ly)?|"
    r"work from any (?:country|location)|remote from any (?:country|location))\b", re.I)
INDIA_LOCATION = re.compile(r"\b(india|indian|bengaluru|bangalore|chennai|mumbai|pune|hyderabad|delhi|noida|gurugram|gurgaon|coimbatore|kolkata)\b", re.I)
FOREIGN_REGION = r"(?:europe|eu|eea|emea|dach|americas|north america|south america|latam|united states|usa|us|canada|uk|united kingdom|germany|france|australia|singapore|japan)"


def location_ok(job: dict) -> bool:
    """Reject explicit foreign restrictions; generic remote is not worldwide eligibility."""
    loc = job.get("location") or ""
    title = job.get("title") or ""
    desc = job.get("description") or ""
    text = f"{loc}. {title}. {desc}"
    if re.search(r"\b(?:excluding|except|not (?:available|open) (?:in|to))\s+india\b", text, re.I):
        return False
    # A worldwide company/remote slogan cannot override a residency requirement.
    restrictions = re.findall(
        r"\b(?:must (?:be |reside |live |work )?(?:based |located )?(?:in|within)|"
        r"(?:only|exclusively) (?:open|available) to|candidates (?:based|located|residing) in|"
        r"remote (?:only )?(?:in|within)|anywhere in)\s+([^.;\n]+)", text, re.I)
    for restriction in restrictions:
        if not INDIA_LOCATION.search(restriction) and not re.search(r"\b(?:world|any country|any location)\b", restriction, re.I):
            return False
    if re.search(rf"\b{FOREIGN_REGION}[- ]only\b", text, re.I):
        return False
    if GLOBAL_LOC_BAD.search(text):
        return False
    if loc.strip():
        if INDIA_LOCATION.search(loc) or WORLDWIDE_REMOTE.search(loc):
            return True
        # No region is asserted by these generic location labels.
        if re.fullmatch(r"\s*(?:remote|fully remote|full remote|remote friendly|distributed|not specified|unknown|n/a)\s*", loc, re.I):
            return not bool(re.search(rf"\b{FOREIGN_REGION}\b", title, re.I))
        # Explicit worldwide eligibility in the JD can clarify e.g. an office city.
        return bool(WORLDWIDE_REMOTE.search(desc) or INDIA_LOCATION.search(desc))
    if re.search(rf"\b{FOREIGN_REGION}\b", title, re.I) and not WORLDWIDE_REMOTE.search(title):
        return False
    return True  # unspecified: Gemini must establish India/global eligibility


def company_boards(profile: dict) -> list[dict]:
    """Poll every active company you imported from xlsx. Failures are recorded per company.

    Only polls companies that look GLOBAL / near-global (IST-friendly hiring).
    Set Company.remote_scope from the sheet (e.g. GLOBAL, EU / EEA + US).
    If remote_scope is empty, the company is still polled (backward compatible).
    """
    from .db import Company, Job, Session  # local import avoids a circular import at load time

    def is_global_scope(scope: str) -> bool:
        """Keep true GLOBAL and near-global; drop Germany-only / narrow EU."""
        s = (scope or "").strip().upper()
        if not s:
            return True  # no data → don't block (import can set this later)
        if "GLOBAL" in s:
            return True
        if "US" in s and "EU" in s:  # e.g. EU / EEA + US
            return True
        # Explicit rejects
        if "GERMANY ONLY" in s or s in ("MOSTLY GERMANY",):
            return False
        if s.startswith("EU") and "GLOBAL" not in s and "US" not in s:
            return False
        return False

    default_kw = profile.get("title_keywords", [])
    now = dt.datetime.utcnow()
    out = []
    with Session() as s:
        known = {i for (i,) in s.query(Job.id)}
        companies = s.query(Company).filter(Company.active.is_(True)).all()
        for c in companies:
            scope = getattr(c, "remote_scope", "") or ""
            if not is_global_scope(scope):
                log.info("%s: skipped (remote_scope=%r, not global)", c.name, scope)
                continue

            c.last_checked = now
            if not c.ats and not c.careers_url:  # only a name (maybe a website): find the board ourselves
                if c.discovered_at and c.discovered_at > now - dt.timedelta(days=7):
                    continue  # tried recently; do not spend searches on it every run
                c.discovered_at = now
                try:
                    hit = discover.find(c.name, c.website)
                except Exception:
                    log.exception("discovery failed for %s", c.name)
                    hit = None
                if not hit:
                    c.last_error = "Could not find a careers page automatically. Add its link in the xlsx."
                    s.commit()
                    continue
                c.careers_url, c.ats, c.slug, c.discovered_via = (
                    hit["careers_url"], hit["ats"], hit["slug"], hit["via"]
                )
                s.commit()
                log.info("%s: found %s via %s", c.name, c.careers_url, hit["via"])

            kws = [k.strip() for k in c.keywords.split(",") if k.strip()] or default_kw
            try:
                if c.ats in ATS_FETCHERS and c.slug:
                    found = ATS_FETCHERS[c.ats](c)
                else:
                    found = _generic(c, kws, known)
                found = [j for j in found if _title_ok(j["title"], kws)]
                c.last_error = ""
                log.info("%s: %d matching roles", c.name, len(found))
                out.extend(found)
            except Exception as e:
                log.warning("company %s failed: %s", c.name, e)
                c.last_error = str(e)[:300]
        s.commit()
    return out

SOURCES = [
    remotive,         # already have
    himalayas,        # best free remote API
    remoteok,         # easy JSON
    jobicy,           # clean remote API
    weworkremotely,   # RSS (programming + backend)
    jobgether,        # free API
    workingnomads,    # exposed_jobs feed
    arbeitnow,        # optional (Europe-heavy)
    company_boards,   # your Greenhouse/Lever/Ashby list
]


def fetch_all(profile: dict, only: set[str] | None = None) -> list[dict]:
    cutoff = dt.datetime.utcnow() - dt.timedelta(days=config.LOOKBACK_DAYS)
    bad_words = [w.lower() for w in profile.get("exclude_title_keywords", [])]
    seen, jobs = set(), []
    for src in SOURCES:
        if only and src.__name__ not in only:
            continue
        try:
            found = src(profile)
        except Exception:  # one broken source must not kill the run
            log.exception("source %s failed", src.__name__)
            continue
        log.info("%s returned %d listings", src.__name__, len(found))
        for j in found:
            key = (j["title"].lower(), j["company"].lower())
            posted = _parse_dt(j.get("posted_at"))
            if posted is None:
                log.warning("Skipping listing with missing/invalid date: %s", j.get("url"))
                continue
            j["posted_at"] = posted
            if not j.get("url") or posted < cutoff or key in seen:
                continue
            if any(w in j["title"].lower() for w in bad_words):
                continue
            if not location_ok(j):
                continue
            seen.add(key)
            jobs.append(j)
    log.info("after global/location filter: %d jobs", len(jobs))
    return jobs