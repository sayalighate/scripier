"""Fetchers for public applicant-tracking-system (ATS) job APIs.

Every fetcher returns a list of normalized job dicts:
    company, title, location, remote, description, url, ats, posted, hint
`hint` is optional extra text (e.g. "intern") used for level detection.

`title_ok(title) -> bool` lets fetchers that need a second request per job
(Workday, SmartRecruiters) skip detail calls for irrelevant titles.
"""
from __future__ import annotations

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import quote

from . import config
from .http import HTTPError, get_json, post_json

TitleOk = Callable[[str], bool]
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)  # greenhouse double-escapes
    s = re.sub(r"(?i)<\s*(br|/p|/li|/div|/h\d)\s*/?>", "\n", s)
    s = _TAG.sub(" ", s)
    s = html.unescape(s)
    return _WS.sub(" ", s).strip()


def _job(company, title, location, remote, description, url, ats, posted="", hint=""):
    return {
        "company": company,
        "title": (title or "").strip(),
        "location": (location or "").strip(),
        "remote": bool(remote),
        "description": description or "",
        "url": url or "",
        "ats": ats,
        "posted": posted or "",
        "hint": hint or "",
    }


def _ms_to_date(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).date().isoformat()
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ Greenhouse
def greenhouse(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=40)
    out = []
    for j in data.get("jobs", []):
        locs = [(j.get("location") or {}).get("name", "")]
        locs += [o.get("name", "") for o in j.get("offices") or []]
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        out.append(_job(company, j.get("title"), loc, "remote" in loc.lower(), strip_html(j.get("content")),
                        j.get("absolute_url"), "greenhouse", (j.get("first_published") or j.get("updated_at") or "")[:10]))
    return out


# ------------------------------------------------------------------ Lever
def lever(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    host = "api.lever.co"
    if slug.startswith("eu:"):
        host, slug = "api.eu.lever.co", slug[3:]
    data = get_json(f"https://{host}/v0/postings/{slug}?mode=json", timeout=40)
    out = []
    for j in data or []:
        cat = j.get("categories") or {}
        locs = list(cat.get("allLocations") or []) or [cat.get("location") or ""]
        if j.get("country"):
            locs.append(j["country"] == "IN" and "India" or j["country"])
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        parts = [j.get("descriptionPlain") or ""]
        for lst in j.get("lists") or []:
            parts.append(f"{lst.get('text', '')}\n{strip_html(lst.get('content'))}")
        parts.append(j.get("additionalPlain") or "")
        remote = (j.get("workplaceType") == "remote") or "remote" in loc.lower()
        out.append(_job(company, j.get("text"), loc, remote, "\n".join(parts), j.get("hostedUrl"), "lever",
                        _ms_to_date(j.get("createdAt")), cat.get("commitment", "")))
    return out


# ------------------------------------------------------------------ Ashby
def ashby(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=false", timeout=40)
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""]
        locs += [s.get("location", "") for s in j.get("secondaryLocations") or []]
        country = (((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry")) or ""
        if country:
            locs.append(country)
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        remote = bool(j.get("isRemote")) or j.get("workplaceType") == "Remote"
        out.append(_job(company, j.get("title"), loc, remote, j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
                        j.get("jobUrl"), "ashby", (j.get("publishedAt") or "")[:10], j.get("employmentType", "")))
    return out


# ------------------------------------------------------------------ SmartRecruiters
def smartrecruiters(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    base = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    items, offset = [], 0
    while True:
        page = get_json(f"{base}?limit=100&offset={offset}&country=in")
        content = page.get("content") or []
        items += content
        offset += len(content)
        if not content or offset >= page.get("totalFound", 0) or offset >= 1000:
            break
    out, details = [], 0
    for j in items:
        title = j.get("name", "")
        if not title_ok(title):
            continue
        l = j.get("location") or {}
        loc = ", ".join(x for x in [l.get("city"), l.get("region"), "India" if l.get("country") == "in" else l.get("country")] if x)
        desc, url = "", f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}"
        if details < config.DETAIL_FETCH_LIMIT:
            details += 1
            try:
                d = get_json(f"{base}/{j.get('id')}")
                secs = ((d.get("jobAd") or {}).get("sections")) or {}
                desc = "\n".join(strip_html((secs.get(k) or {}).get("text")) for k in
                                 ("jobDescription", "qualifications", "additionalInformation"))
                url = d.get("postingUrl") or url
            except Exception:  # noqa: BLE001
                pass
        hint = ((j.get("experienceLevel") or {}).get("label")) or ""
        out.append(_job(company, title, loc, l.get("remote"), desc, url, "smartrecruiters",
                        (j.get("releasedDate") or "")[:10], hint))
    return out


# ------------------------------------------------------------------ Workable
def workable(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true", timeout=40)
    out = []
    for j in data.get("jobs", []):
        locs = [", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)]
        for l in j.get("locations") or []:
            locs.append(", ".join(x for x in [l.get("city"), l.get("region"), l.get("country")] if x))
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        out.append(_job(company, j.get("title"), loc, j.get("telecommuting"), strip_html(j.get("description")),
                        j.get("url") or j.get("shortlink"), "workable", (j.get("published_on") or "")[:10],
                        j.get("experience", "")))
    return out


# ------------------------------------------------------------------ Recruitee
def recruitee(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    data = get_json(f"https://{slug}.recruitee.com/api/offers/", timeout=40)
    out = []
    for j in data.get("offers", []):
        if j.get("status") not in (None, "published"):
            continue
        loc = " | ".join(x for x in [j.get("location"), j.get("country")] if x)
        desc = strip_html(j.get("description")) + "\n" + strip_html(j.get("requirements"))
        out.append(_job(company, j.get("title"), loc, j.get("remote"), desc, j.get("careers_url"), "recruitee",
                        (j.get("published_at") or "")[:10], j.get("experience_code", "")))
    return out


# ------------------------------------------------------------------ Workday
def workday(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    """slug format: host|tenant|site  e.g. nvidia.wd5.myworkdayjobs.com|nvidia|NVIDIAExternalCareerSite"""
    host, tenant, site = slug.split("|")
    api = f"https://{host}/wday/cxs/{tenant}/{site}"
    seen: dict[str, dict] = {}
    for q in config.WORKDAY_QUERIES:
        offset = 0
        while offset < 200:
            try:
                page = post_json(f"{api}/jobs", {"appliedFacets": {}, "limit": 20, "offset": offset,
                                                 "searchText": f"{q} India"})
            except HTTPError:
                break
            posts = page.get("jobPostings") or []
            for p in posts:
                if p.get("externalPath") and p["externalPath"] not in seen:
                    seen[p["externalPath"]] = p
            offset += 20
            if len(posts) < 20 or offset >= (page.get("total") or 0):
                break
    def detail(item):
        path, p = item
        info = (get_json(f"{api}{path}") or {}).get("jobPostingInfo") or {}
        locs = [info.get("location") or p.get("locationsText") or ""] + list(info.get("additionalLocations") or [])
        country = (info.get("country") or {}).get("descriptor", "")
        if country:
            locs.append(country)
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        return _job(company, p.get("title", ""), loc, "remote" in loc.lower(), strip_html(info.get("jobDescription")),
                    info.get("externalUrl") or f"https://{host}/{site}{path}", "workday",
                    info.get("startDate") or "", info.get("timeType", ""))

    wanted = [(path, p) for path, p in seen.items() if title_ok(p.get("title", ""))]
    return _parallel(detail, wanted[: config.DETAIL_FETCH_LIMIT], 6)


# ------------------------------------------------------------------ Amazon (custom)
def amazon(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    seen: dict[str, dict] = {}
    for q in config.AMAZON_QUERIES:
        offset = 0
        while offset < 500:
            page = get_json(f"https://www.amazon.jobs/en/search.json?base_query={quote(q)}&country=IND"
                            f"&result_limit=100&offset={offset}&sort=recent")
            jobs = page.get("jobs") or []
            for j in jobs:
                seen.setdefault(j.get("id_icims") or j.get("id"), j)
            offset += 100
            if len(jobs) < 100 or offset >= (page.get("hits") or 0):
                break
    out = []
    for j in seen.values():
        # basic quals first so the experience parser sees required years before preferred
        desc = "\n".join(strip_html(j.get(k)) for k in ("basic_qualifications", "description", "preferred_qualifications"))
        hint = "intern" if j.get("is_intern") else ("university" if j.get("university_job") else "")
        out.append(_job(company, j.get("title"), j.get("normalized_location") or j.get("location"), False, desc,
                        "https://www.amazon.jobs" + (j.get("job_path") or ""), "amazon", j.get("posted_date", ""), hint))
    return out


# ------------------------------------------------------------------ Eightfold (Microsoft, Netflix, ...)
def _parallel(fn, items, workers: int = 8) -> list:
    """Run fn over items with a small thread pool; drop None results and errors."""
    out = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for r in pool.map(lambda x: _safe(fn, x), items):
            if r is not None:
                out.append(r)
    return out


def _safe(fn, x):
    try:
        return fn(x)
    except Exception:  # noqa: BLE001
        return None


def eightfold(company: str, slug: str, title_ok: TitleOk) -> list[dict]:
    """slug format: host|domain|api  where api is 'pcsx' or 'v2'."""
    parts = slug.split("|")
    host, domain = parts[0], parts[1]
    api = parts[2] if len(parts) > 2 else "v2"
    seen: dict[str, dict] = {}

    def page(q: str, start: int) -> tuple[list, int]:
        path = "api/pcsx/search" if api == "pcsx" else "api/apply/v2/jobs"
        d = get_json(f"https://{host}/{path}?domain={domain}&query={quote(q)}&location=India&start={start}&num=10")
        body = d.get("data", d) if api == "pcsx" else d
        return body.get("positions") or [], int(body.get("count") or 0)

    def crawl(q: str, cap: int) -> None:
        try:
            posts, total = page(q, 0)
        except HTTPError:
            return
        for p in posts:
            seen.setdefault(str(p.get("id")), p)
        starts = list(range(10, min(total, cap), 10))
        for posts in _parallel(lambda st: page(q, st)[0], starts, 6):
            for p in posts:
                seen.setdefault(str(p.get("id")), p)

    # One unfiltered pass over all India jobs; only fall back to keyword
    # searches when the company has too many to list.
    crawl("", 2000)
    try:
        total = page("", 0)[1]
    except Exception:  # noqa: BLE001
        total = 0
    if total > 2000:
        for q in config.EIGHTFOLD_QUERIES:
            crawl(q, 300)

    def detail(item):
        pid, p = item
        title = p.get("name") or p.get("posting_name") or ""
        locs = list(p.get("standardizedLocations") or []) + list(p.get("locations") or [])
        if p.get("location"):
            locs.append(p["location"])
        desc, url = p.get("job_description") or "", ""
        try:
            if api == "pcsx":
                info = (get_json(f"https://{host}/api/pcsx/position_details?domain={domain}&position_id={pid}")
                        or {}).get("data") or {}
                desc = info.get("jobDescription") or desc
                url = info.get("publicUrl") or f"https://{host}{p.get('positionUrl', '')}"
            else:
                info = get_json(f"https://{host}/api/apply/v2/jobs/{pid}?domain={domain}") or {}
                desc = info.get("job_description") or desc
                url = info.get("canonicalPositionUrl") or p.get("canonicalPositionUrl") or ""
        except Exception:  # noqa: BLE001
            pass
        url = url or f"https://{host}/careers/job/{pid}?domain={domain}"
        loc = " | ".join(dict.fromkeys(x for x in locs if x))
        remote = (p.get("workLocationOption") or p.get("work_location_option") or "") == "remote"
        ts = p.get("postedTs") or p.get("t_create")
        return _job(company, title, loc, remote, strip_html(desc), url, "eightfold",
                    _ms_to_date(int(ts) * 1000) if ts else "")

    wanted = [(pid, p) for pid, p in seen.items() if title_ok(p.get("name") or p.get("posting_name") or "")]
    return _parallel(detail, wanted[: config.DETAIL_FETCH_LIMIT], 8)


FETCHERS: dict[str, Callable[[str, str, TitleOk], list[dict]]] = {
    "eightfold": eightfold,
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
    "recruitee": recruitee,
    "workday": workday,
    "amazon": amazon,
}


# ------------------------------------------------------------------ plug-in sources
# Every module in scraper/sources/ may export FETCHERS = {"ats_name": fn}; they are
# merged here so new methods can be added without touching this file.
def _load_plugins() -> None:
    import importlib
    import pkgutil
    from . import sources
    for m in pkgutil.iter_modules(sources.__path__):
        if m.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"{sources.__name__}.{m.name}")
        except Exception as e:  # noqa: BLE001 - a broken plugin must not stop the run
            print(f"warning: source plugin {m.name} failed to load: {e}")
            continue
        FETCHERS.update(getattr(mod, "FETCHERS", {}))


_load_plugins()
