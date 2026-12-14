"""Find a company's job board when the xlsx gives only a name (and maybe a website).

Tried in order, cheapest first:
  1. Website - homepage Careers/Jobs links, then common paths and subdomains
  2. Web search - careers page or homepage navigation (free, no key)
  3. ATS slug probes, then optional Gemini URL guess as last resort

Result is saved on the company row so later runs skip discovery.
"""
import logging
import re
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .import_companies import detect_ats

log = logging.getLogger("discover")
UA = {"User-Agent": "Mozilla/5.0 (compatible; jobhunt-bot/1.0)"}
SUFFIXES = {
    "inc", "llc", "ltd", "pvt", "private", "limited", "corp", "corporation",
    "co", "company", "technologies", "technology", "tech", "labs", "solutions",
    "systems", "software", "india",
}
BOARD_URL = {
    "greenhouse": "https://boards.greenhouse.io/{}",
    "lever": "https://jobs.lever.co/{}",
    "ashby": "https://jobs.ashbyhq.com/{}",
    "workable": "https://apply.workable.com/{}",
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _same(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na)


def slug_candidates(name: str) -> list[tuple[str, bool]]:
    words = re.findall(r"[a-z0-9]+", name.lower())
    if not words:
        return []
    core = [w for w in words if w not in SUFFIXES] or words
    strong = ["".join(words), "-".join(words), "".join(core), "-".join(core)]
    weak = [core[0]] if len(core[0]) >= 5 else []
    out, seen = [], set()
    for slug, is_strong in [(x, True) for x in strong] + [(x, False) for x in weak]:
        if slug and slug not in seen:
            seen.add(slug)
            out.append((slug, is_strong))
    return out


def _get(url: str, **kw):
    try:
        return httpx.get(url, headers=UA, timeout=15, follow_redirects=True, **kw)
    except Exception:
        return None


def _probe_ats(name: str) -> tuple[str, str] | None:
    for slug, strong in slug_candidates(name):
        r = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
        if r is not None and r.status_code == 200 and _same(r.json().get("name", ""), name):
            return "greenhouse", slug
        r = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        if r is not None and r.status_code == 200 and _same(r.json().get("name", ""), name):
            return "workable", slug
        if not strong:
            continue
        r = _get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
        if r is not None and r.status_code == 200 and isinstance(r.json(), list) and r.json():
            return "lever", slug
        r = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        if r is not None and r.status_code == 200 and r.json().get("jobs"):
            return "ashby", slug
    return None


CAREER_TEXT = re.compile(r"\b(careers?|jobs?|open positions?|job openings?|join (?:us|our team)|work (?:with|at) us)\b", re.I)


def _career_page(response, homepage: str = "") -> bool:
    if response is None or response.status_code != 200:
        return False
    if homepage and str(response.url).rstrip("/") == homepage.rstrip("/"):
        return False  # /careers redirected to the homepage
    soup = BeautifulSoup(response.text, "html.parser")
    headings = " ".join(t.get_text(" ", strip=True) for t in soup.find_all(["title", "h1"]))
    if re.search(r"not found|page missing|404|doesn.t exist", headings, re.I):
        return False
    return bool(CAREER_TEXT.search(soup.get_text(" ", strip=True)))


def _probe_website(site: str) -> str | None:
    """Follow homepage Careers links (including external boards), then try common paths."""
    site = site if "://" in site else "https://" + site
    home = _get(site)
    base = str(home.url) if home is not None and home.status_code == 200 else site
    candidates = []
    if home is not None and home.status_code == 200:
        soup = BeautifulSoup(home.text, "html.parser")
        for link in soup.find_all("a", href=True):
            href = link["href"].strip()
            label = " ".join([link.get_text(" ", strip=True), link.get("aria-label", ""), link.get("title", "")])
            url = urljoin(base, href)
            if urlparse(url).scheme not in ("http", "https") or href.startswith("#"):
                continue
            if CAREER_TEXT.search(label) or re.search(r"/(?:careers?|jobs?)(?:/|$|[?#])", url, re.I):
                candidates.append(url)
    host = urlparse(base).netloc.removeprefix("www.")
    paths = ("/careers", "/jobs", "/career", "/company/careers", "/about/careers", "/join-us")
    candidates.extend(urljoin(base, path) for path in paths)
    candidates.extend([f"https://careers.{host}", f"https://jobs.{host}"])
    for url in list(dict.fromkeys(candidates))[:20]:
        if _career_page(response := _get(url), base):
            return str(response.url)
    return None


def _unwrap_ddg(href: str) -> str:
    """DuckDuckGo HTML results often wrap targets as //duckduckgo.com/l/?uddg=<url>."""
    if "uddg=" in href:
        qs = parse_qs(urlparse(href).query)
        if "uddg" in qs:
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return "https:" + href
    return href


def _search_ddg(name: str) -> str | None:
    """Free DuckDuckGo HTML search — no API key."""
    q = f"{name} official website careers jobs"
    r = _get("https://html.duckduckgo.com/html/", params={"q": q})
    if r is None or r.status_code != 200:
        return None

    # result links
    hrefs = re.findall(r'href="(https?://[^"]+|//duckduckgo\.com/l/\?[^"]+)"', r.text)
    prefer = (
        "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com",
        "/careers", "/jobs", "jobs.", "careers.",
    )
    ranked: list[str] = []
    for h in hrefs:
        url = _unwrap_ddg(h)
        if not url.startswith("http"):
            continue
        host = urlparse(url).netloc.lower()
        if "duckduckgo." in host:
            continue
        ranked.append(url)

    def score(u: str) -> int:
        u_l = u.lower()
        return sum(1 for p in prefer if p in u_l)

    ranked.sort(key=score, reverse=True)
    for url in ranked[:8]:
        resp = _get(url)
        if resp is None or resp.status_code != 200:
            continue
        path = urlparse(str(resp.url)).path.rstrip("/")
        if not path:  # search found the official homepage: inspect its navigation
            if careers := _probe_website(str(resp.url)):
                return careers
        elif _career_page(resp):
            return str(resp.url)
    return None


def _search_gemini_guess(name: str) -> str | None:
    """Last resort: model may recall a common board URL (no live web on free Gemini)."""
    from . import matcher

    try:
        url = matcher.find_careers_url(name)
    except Exception as e:
        log.warning("gemini careers guess for %s failed: %s", name, e)
        return None
    if not url:
        return None
    r = _get(url)
    return str(r.url) if r is not None and r.status_code == 200 else None


def _search(name: str) -> str | None:
    return _search_ddg(name) or _search_gemini_guess(name)


def find(name: str, website: str = "") -> dict | None:
    url, via = (_probe_website(website), "website") if website else (None, "")
    if not url:
        url, via = _search_ddg(name), "web-search"
    if not url:
        hit = _probe_ats(name)
        if hit:
            ats, slug = hit
            return {"careers_url": BOARD_URL[ats].format(slug), "ats": ats,
                    "slug": slug, "via": "ats-probe"}
        url, via = _search_gemini_guess(name), "web-search"
    if not url:
        return None
    ats, slug = detect_ats(url)
    return {"careers_url": url, "ats": ats or "generic", "slug": slug, "via": via}
