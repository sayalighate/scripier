"""Generic fallback source for custom career sites that publish Google-Jobs structured data.

slug = a careers URL, e.g. ``https://careers.example.com/jobs``.

1. Discover job-page URLs from sitemaps (robots.txt ``Sitemap:`` lines, /sitemap.xml,
   /sitemap_index.xml, /jobs/sitemap.xml and <slug>/sitemap.xml).
2. Otherwise crawl the listing page (plus ``?page=N`` pagination, up to 20 pages) for job links.
3. Fetch each job page (max 600 per company, <=4 in flight per host) and parse
   ``<script type="application/ld+json">`` JobPosting objects, falling back to embedded
   ``__NEXT_DATA__`` / ``window.__INITIAL_STATE__`` JSON.

Only the standard library is used, robots.txt ``Disallow`` rules are honoured for every URL
fetched, and titles visible in the URL slug / anchor text are pre-filtered with ``title_ok``.
"""
from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.robotparser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from .. import config
from ..ats import _job, _parallel, strip_html
from ..http import UA, HTTPError, get_text

ATS = "jsonld"
MAX_JOBS = 600          # job pages fetched per company
MAX_PAGES = 20          # listing pages crawled
MAX_SITEMAPS = 40       # sitemap documents read per company
PER_HOST = 4            # concurrent requests per host (shared across companies)
DISCOVERY_BUDGET = 180  # seconds spent finding job URLs per company
TOTAL_BUDGET = 900      # seconds per company overall
_INDIA_URL = re.compile("|".join(f"(?:{p})" for p in config.INDIA_TERMS) + r"|\bind\b|-ind-|remote", re.I)

_JOBLIKE = re.compile(r"/job|/jobs/|/careers?/|/position|/opening|/vacanc|/requisition|/opportunit", re.I)
_SKIP_EXT = re.compile(r"\.(?:pdf|jpe?g|png|gif|svg|webp|css|js|ico|zip|docx?|xml|gz|mp4)(?:$|\?)", re.I)
_SKIP_PATH = re.compile(
    r"/(?:search|login|signin|sign-in|register|apply|alert|saved|privacy|cookie|terms|faq|blog|news|event|"
    r"benefit|culture|life|team|teams|students?|graduates?|location|locations|categor(?:y|ies)|"
    r"departments?|about|contact|talent-?community|join-?us|how-we-hire|hiring-process)/?$", re.I)
_LD_RX = re.compile(r"<script[^>]+type\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script>", re.I | re.S)
_NEXT_RX = re.compile(r"<script[^>]+id\s*=\s*[\"']__NEXT_DATA__[\"'][^>]*>(.*?)</script>", re.I | re.S)
_STATE_RX = re.compile(r"window\.__(?:INITIAL_STATE|PRELOADED_STATE|APOLLO_STATE|NUXT)__\s*=\s*", re.I)
_A_RX = re.compile(r"<a\b[^>]*?href\s*=\s*([\"'])(.*?)\1[^>]*>(.*?)</a>", re.I | re.S)
_LOC_RX = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</loc>", re.I | re.S)
_URLBLOCK_RX = re.compile(r"<(url|sitemap)>(.*?)</\1>", re.I | re.S)
_LASTMOD_RX = re.compile(r"<lastmod>\s*(.*?)\s*</lastmod>", re.I | re.S)
_TAG_RX = re.compile(r"<[^>]+>")
_COUNTRY = {"IN": "India", "IND": "India", "US": "United States", "USA": "United States",
            "GB": "United Kingdom", "UK": "United Kingdom"}

# ------------------------------------------------------------------ politeness
_host_lock = threading.Lock()
_host_sems: dict[str, threading.BoundedSemaphore] = {}
_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
_robots_sitemaps: dict[str, list[str]] = {}
_robots_lock = threading.Lock()


def _sem(host: str) -> threading.BoundedSemaphore:
    with _host_lock:
        s = _host_sems.get(host)
        if s is None:
            s = _host_sems[host] = threading.BoundedSemaphore(PER_HOST)
        return s


def _origin(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme or 'https'}://{p.netloc}"


def _load_robots(url: str) -> urllib.robotparser.RobotFileParser | None:
    origin = _origin(url)
    with _robots_lock:
        if origin in _robots:
            return _robots[origin]
    rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
    sitemaps: list[str] = []
    try:
        with _sem(urlsplit(origin).netloc):
            txt = get_text(origin + "/robots.txt", timeout=15, retries=1)
        if "<html" in txt[:500].lower():   # soft-404 page instead of robots.txt
            txt = ""
        lines = txt.splitlines()
        rp.parse(lines)
        sitemaps = [l.split(":", 1)[1].strip() for l in lines if l.lower().startswith("sitemap:")]
    except HTTPError as e:
        if e.status in (401, 403):
            rp.disallow_all = True       # stdlib convention: auth-protected robots => stay out
        else:
            rp.allow_all = True
    except Exception:  # noqa: BLE001 - unreachable robots.txt: treat as no rules
        rp.allow_all = True
    with _robots_lock:
        _robots[origin] = rp
        _robots_sitemaps[origin] = sitemaps
    return rp


def _allowed(url: str) -> bool:
    rp = _load_robots(url)
    if rp is None:
        return True
    try:
        return rp.can_fetch(UA, url) and rp.can_fetch("*", url)
    except Exception:  # noqa: BLE001
        return True


def _fetch(url: str, timeout: float = 25) -> str:
    """robots-aware, per-host-throttled GET. Raises PermissionError when robots disallows."""
    if not _allowed(url):
        raise PermissionError(f"robots.txt disallows {url}")
    with _sem(urlsplit(url).netloc):
        return get_text(url, timeout=timeout, retries=1)


# ------------------------------------------------------------------ URL helpers
def _base_domain(host: str) -> str:
    parts = host.lower().split(":")[0].split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _norm(url: str) -> str:
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith(("utm_", "src", "source", "ref", "gh_src"))]
    return urlunsplit((p.scheme, p.netloc.lower(), p.path, urlencode(q), ""))


def _slug_title(url: str) -> str:
    """Words in the last meaningful path segment, if it reads like a title."""
    segs = [s for s in urlsplit(url).path.split("/") if s]
    for seg in reversed(segs):
        words = [w for w in re.split(r"[-_+.,]+|%20", seg) if w.isalpha() and len(w) > 1]
        if len(words) >= 2:
            return " ".join(words)
        if re.search(r"[a-z]", seg, re.I) and not re.fullmatch(r"[A-Za-z]{0,4}[-_]?\d[\w-]*", seg):
            return ""          # a non-title text segment (e.g. 'job'); don't guess further
    return ""


def _looks_like_job(url: str, root: str) -> bool:
    if _SKIP_EXT.search(url):
        return False
    p = urlsplit(url)
    path = p.path.rstrip("/")
    if _SKIP_PATH.search(path + "/"):
        return False
    if not (_JOBLIKE.search(path + "/") or re.search(r"[?&](?:job|jid|req|id|gh_jid)=", url, re.I)):
        return False
    rp = urlsplit(root).path.rstrip("/")
    if path == rp or path in ("/jobs", "/careers", "/career", "/job", "/openings", "/positions"):
        return False
    # a job page usually has an id or a multi-word slug in its last segment
    last = path.rsplit("/", 1)[-1]
    return bool(re.search(r"\d", last) or last.count("-") >= 2 or last.count("_") >= 2
                or re.search(r"[?&](?:job|jid|req|id|gh_jid)=", url, re.I))


# ------------------------------------------------------------------ sitemaps
def _sitemap_urls(root: str, deadline: float = 0) -> list[tuple[str, str]]:
    """Return [(url, lastmod)] for job-like URLs found in sitemaps."""
    deadline = deadline or time.time() + DISCOVERY_BUDGET
    origin = _origin(root)
    _load_robots(root)
    seeds = list(_robots_sitemaps.get(origin, []))
    path = urlsplit(root).path.rstrip("/")
    seeds += [origin + "/sitemap.xml", origin + "/sitemap_index.xml", origin + "/jobs/sitemap.xml"]
    if path and path != "/jobs":
        seeds.append(origin + path + "/sitemap.xml")
    queue, seen, found = list(dict.fromkeys(seeds)), set(), {}
    root_dom = _base_domain(urlsplit(root).netloc)
    while queue and len(seen) < MAX_SITEMAPS and time.time() < deadline:
        sm = queue.pop(0)
        if sm in seen or sm.lower().endswith(".gz"):
            continue
        seen.add(sm)
        try:
            xml = _fetch(sm, timeout=30)
        except Exception:  # noqa: BLE001
            continue
        if "<urlset" not in xml and "<sitemapindex" not in xml:
            continue
        for kind, block in _URLBLOCK_RX.findall(xml):
            m = _LOC_RX.search(block)
            if not m:
                continue
            loc = html.unescape(m.group(1).strip())
            if kind.lower() == "sitemap":
                # follow child sitemaps; prefer job-ish ones first
                if re.search(r"job|career|position|opening|vacanc|requisition", loc, re.I):
                    queue.insert(0, loc)
                elif not re.search(r"blog|news|image|video|product|post|tag|author|press", loc, re.I):
                    queue.append(loc)
                continue
            try:
                if _base_domain(urlsplit(loc).netloc) != root_dom or not _looks_like_job(loc, root):
                    continue
            except ValueError:
                continue
            if True:
                lm = _LASTMOD_RX.search(block)
                found.setdefault(_norm(loc), lm.group(1) if lm else "")
    items = list(found.items())
    # if many links live under the careers path, keep just those (big corporate sitemaps)
    if path:
        under = [x for x in items if urlsplit(x[0]).path.startswith(path + "/")]
        if len(under) >= 3:
            items = under
    items = _prefer_english(items)
    # India-looking URLs first, then newest
    items.sort(key=lambda x: x[1], reverse=True)
    items.sort(key=lambda x: not _INDIA_URL.search(x[0]))
    return items


# ------------------------------------------------------------------ listing crawl
def _page_url(root: str, n: int) -> str:
    p = urlsplit(root)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k != "page"] + [("page", str(n))]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def _listing_links(root: str, page_html: str) -> dict[str, str]:
    root_dom = _base_domain(urlsplit(root).netloc)
    out: dict[str, str] = {}
    for _, href, inner in _A_RX.findall(page_html):
        href = html.unescape(href.strip())
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        try:
            u = urljoin(root, href)
            if not u.startswith("http") or _base_domain(urlsplit(u).netloc) != root_dom:
                continue
            ok = _looks_like_job(u, root)
        except ValueError:
            continue
        if ok:
            text = re.sub(r"\s+", " ", html.unescape(_TAG_RX.sub(" ", inner))).strip()
            out.setdefault(_norm(u), text[:200])
    return out


# ------------------------------------------------------------------ JSON-LD parsing
def _loads(raw: str):
    raw = raw.strip()
    if raw.startswith("<!--"):
        raw = raw[4:]
    if raw.endswith("-->"):
        raw = raw[:-3]
    raw = raw.strip().rstrip(";")
    try:
        return json.loads(raw, strict=False)
    except Exception:  # noqa: BLE001
        try:   # common breakage: raw newlines/tabs or trailing commas
            fixed = re.sub(r",\s*([}\]])", r"\1", re.sub(r"[\x00-\x1f]", " ", raw))
            return json.loads(fixed, strict=False)
        except Exception:  # noqa: BLE001
            return None


def _walk(obj, depth=0):
    if depth > 12:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            if isinstance(v, (dict, list)):
                yield from _walk(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, depth + 1)


def _is_posting(d: dict) -> bool:
    t = d.get("@type")
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.lower().endswith("jobposting") for x in types)


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return ", ".join(x for x in (_text(i) for i in v) if x)
    if isinstance(v, dict):
        for k in ("name", "value", "@value", "description", "text"):
            if v.get(k):
                return _text(v[k])
    return ""


def _country(v) -> str:
    s = _text(v).strip()
    return _COUNTRY.get(s.upper(), s)


def _place(p) -> str:
    if isinstance(p, str):
        return p
    if not isinstance(p, dict):
        return ""
    a = p.get("address")
    if isinstance(a, list):
        a = a[0] if a else None
    if isinstance(a, str):
        return a
    if isinstance(a, dict):
        bits = [_text(a.get("addressLocality")), _text(a.get("addressRegion")), _country(a.get("addressCountry"))]
        s = ", ".join(dict.fromkeys(b.strip() for b in bits if b and b.strip()))
        if s:
            return s
    return _text(p.get("name"))


def _experience(v) -> str:
    if not v:
        return ""
    if isinstance(v, list):
        return "\n".join(_experience(x) for x in v)
    if isinstance(v, dict):
        m = v.get("monthsOfExperience")
        try:
            if m not in (None, ""):
                y = float(m) / 12
                return f"Experience: {y:g}+ years"
        except (TypeError, ValueError):
            pass
        return strip_html(_text(v.get("description") or v.get("name")))
    return "Experience: " + strip_html(str(v))


def _from_posting(company: str, d: dict, page_url: str) -> dict | None:
    title = strip_html(_text(d.get("title") or d.get("name")))
    if not title:
        return None
    locs = d.get("jobLocation")
    locs = locs if isinstance(locs, list) else [locs] if locs else []
    loc_parts = [_place(p) for p in locs]
    alr = d.get("applicantLocationRequirements")
    alr = alr if isinstance(alr, list) else [alr] if alr else []
    req = [x for x in (_text(a) if not isinstance(a, dict) else (_text(a.get("name")) or _place(a)) for a in alr) if x]
    jlt = _text(d.get("jobLocationType")).upper()
    remote = "TELECOMMUTE" in jlt or "REMOTE" in jlt
    if remote:
        loc_parts.append("Remote" + (f" ({', '.join(_country(r) for r in req)})" if req else ""))
    else:
        loc_parts += [_country(r) for r in req]
    location = " | ".join(dict.fromkeys(x.strip() for x in loc_parts if x and x.strip()))
    desc = [strip_html(_text(d.get("description")))]
    for k in ("qualifications", "responsibilities", "skills", "educationRequirements"):
        if d.get(k):
            desc.append(strip_html(_text(d.get(k))))
    exp = _experience(d.get("experienceRequirements"))
    if exp:
        desc.append(exp)
    emp = _text(d.get("employmentType"))
    url = d.get("url") if isinstance(d.get("url"), str) and d["url"].startswith("http") else page_url
    posted = _text(d.get("datePosted"))[:10]
    return _job(company, title, location, remote, "\n".join(x for x in desc if x), url, ATS, posted, emp)


# ------------------------------------------------------------------ embedded app state
_TITLE_KEYS = ("title", "jobTitle", "job_title", "postingTitle", "Posting_Title", "positionName", "position",
               "Job_Opening_Name")
_JOBBY_KEYS = ("jobId", "job_id", "requisitionId", "reqId", "employmentType", "jobType", "Job_Type", "department",
               "applyUrl", "postedDate", "datePosted", "jobCode", "experience", "workplaceType")
_LOC_KEYS = ("location", "locations", "jobLocation", "city", "City", "cityName", "locationName", "primaryLocation",
             "workLocation", "office", "offices", "Country1", "country")
_DESC_KEYS = ("description", "jobDescription", "Job_Description", "descriptionHtml", "content", "summary", "body")
_URL_KEYS = ("url", "applyUrl", "jobUrl", "absolute_url", "hostedUrl", "canonicalUrl", "link", "href")
_DATE_KEYS = ("datePosted", "postedDate", "postedOn", "publishedAt", "Date_Opened", "createdAt", "created_at",
              "updatedAt")
_HIDDEN_RX = re.compile(r"<input[^>]+value\s*=\s*\"(\[\{&#34;.*?|\{&#34;.*?|\[\{&quot;.*?|\{&quot;.*?)\"", re.S)


def _state_blobs(page: str):
    m = _NEXT_RX.search(page)
    if m:
        d = _loads(html.unescape(m.group(1)) if m.group(1).lstrip().startswith("&") else m.group(1))
        if d is not None:
            yield d
    for m in _STATE_RX.finditer(page):
        try:
            obj, _ = json.JSONDecoder(strict=False).raw_decode(page[m.end():m.end() + 3_000_000])
            yield obj
        except Exception:  # noqa: BLE001
            continue
    for raw in _HIDDEN_RX.findall(page):   # e.g. Zoho Recruit keeps its job list in a hidden input
        if len(raw) > 200:
            d = _loads(html.unescape(raw))
            if d is not None:
                yield d


def _loc_text(v) -> str:
    if isinstance(v, list):
        return " | ".join(x for x in (_loc_text(i) for i in v[:10]) if x)
    if isinstance(v, dict):
        if "address" in v:
            return _place(v)
        bits = [_text(v.get(k)) for k in ("city", "name", "label", "state", "region", "country")]
        return ", ".join(dict.fromkeys(b for b in bits if b))
    return _text(v)


def _from_state(company: str, page: str, page_url: str, single: bool) -> list[dict]:
    out = []
    for blob in _state_blobs(page):
        for d in _walk(blob):
            title = next((d[k] for k in _TITLE_KEYS if isinstance(d.get(k), str) and d[k].strip()), None)
            if not title and isinstance(d.get("name"), str) and any(k in d for k in _JOBBY_KEYS):
                title = d["name"]
            if not title or len(title) > 150:
                continue
            locs = [_loc_text(d[k]) for k in _LOC_KEYS if d.get(k) and not isinstance(d.get(k), bool)]
            location = ", ".join(dict.fromkeys(x for x in locs if x))
            if not location:
                continue
            desc = next((d[k] for k in _DESC_KEYS if isinstance(d.get(k), str)), "")
            url = next((d[k] for k in _URL_KEYS if isinstance(d.get(k), str)), "")
            url = urljoin(page_url, url) if url else page_url
            posted = next((str(d[k])[:10] for k in _DATE_KEYS if d.get(k)), "")
            remote = bool(d.get("isRemote") or d.get("remote") or d.get("Remote_Job")) or "remote" in location.lower()
            hint = _text(d.get("employmentType") or d.get("jobType") or d.get("Job_Type") or d.get("type"))
            out.append(_job(company, strip_html(title), location, remote, strip_html(desc), url, ATS,
                            posted if re.match(r"\d{4}-\d\d-\d\d", posted) else "", hint))
    if single and out:   # a detail page: the richest object is the job itself
        out.sort(key=lambda j: len(j["description"]), reverse=True)
        return out[:1]
    return out


# ------------------------------------------------------------------ schema.org microdata (SAP SuccessFactors etc.)
_MD_RX = {k: re.compile(r"<(\w+)[^>]*\bitemprop\s*=\s*[\"']%s[\"'][^>]*>" % k, re.I)
          for k in ("title", "description", "datePosted", "addressLocality", "addressRegion", "addressCountry",
                    "employmentType", "experienceRequirements", "jobLocation")}
_CONTENT_RX = re.compile(r"\bcontent\s*=\s*[\"']([^\"']*)[\"']", re.I)
_LABEL_LOC_RX = re.compile(r"(?:Job\s+)?Locations?\s*:?\s*(?:&nbsp;|\W){0,3}\s*</span>\s*<span[^>]*>([^<]{2,200})<", re.I)
_GEO_RX = re.compile(r"class\s*=\s*[\"'][^\"']*jobGeoLocation[^\"']*[\"'][^>]*>([^<]{2,200})<", re.I)


def _md(page: str, key: str, rich: bool = False) -> str:
    m = _MD_RX[key].search(page)
    if not m:
        return ""
    c = _CONTENT_RX.search(m.group(0))
    if c:
        return html.unescape(c.group(1)).strip()
    tail = page[m.end(): m.end() + (60000 if rich else 2000)]
    if rich:   # description: cut at the next layout block / footer
        cut = re.search(r"<div class=\"joblayouttoken|<footer|</main>|itemprop=", tail, re.I)
        tail = tail[: cut.start()] if cut else tail
    else:
        tail = tail.split(f"</{m.group(1)}>", 1)[0]
    return strip_html(tail)


def _from_microdata(company: str, page: str, page_url: str) -> dict | None:
    if not (re.search(r"itemtype\s*=\s*[\"']https?://schema\.org/JobPosting", page, re.I)
            or (_MD_RX["title"].search(page) and _MD_RX["description"].search(page))):
        return None
    title = _md(page, "title")
    if not title:
        return None
    loc = ", ".join(x for x in (_md(page, k) for k in ("addressLocality", "addressRegion", "addressCountry")) if x)
    if not loc:
        m = _GEO_RX.search(page) or _LABEL_LOC_RX.search(page)
        loc = html.unescape(m.group(1)).strip() if m else ""
    desc = _md(page, "description", rich=True)
    exp = _md(page, "experienceRequirements")
    posted = _md(page, "datePosted")[:10]
    return _job(company, title, loc, "remote" in loc.lower(), desc + ("\n" + exp if exp else ""), page_url, ATS,
                posted if re.match(r"\d{4}-\d\d-\d\d", posted) else "", _md(page, "employmentType"))


_INDIA_XL = re.compile(r"\b(?:Inde|Indien|Indie|\u00cdndia|Indi\u00eb|\u30a4\u30f3\u30c9|\u5370\u5ea6)\b")
_LOCALE_SEG = re.compile(r"^/([a-z]{2})(?:[-_][a-zA-Z]{2})?(?:/|$)")


def _prefer_english(items: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Multi-language sitemaps list each job once per locale; keep English (or unprefixed) copies."""
    def lang(u):
        m = _LOCALE_SEG.match(urlsplit(u).path)
        return m.group(1).lower() if m else ""
    langs = [lang(u) for u, _ in items]
    if not any(l and l != "en" for l in langs) or not any(l in ("", "en") for l in langs):
        return items
    return [x for x, l in zip(items, langs) if l in ("", "en")]


def _fix_location(j: dict) -> dict:
    # SuccessFactors / Phenom often use ISO-3 country codes ("Mumbai, IND")
    loc = html.unescape(j["location"])
    loc = re.sub(r"\bIND\b|\bIN$", "India", loc)
    j["location"] = _INDIA_XL.sub("India", loc)
    j["title"] = html.unescape(j["title"])
    return j


def _parse_page(company: str, page: str, page_url: str, single: bool) -> list[dict]:
    jobs = []
    for raw in _LD_RX.findall(page):
        data = _loads(html.unescape(raw) if "&quot;" in raw[:200] else raw)
        if data is None:
            continue
        for d in _walk(data):
            if _is_posting(d):
                j = _from_posting(company, d, page_url)
                if j:
                    jobs.append(j)
    if not jobs and single:
        j = _from_microdata(company, page, page_url)
        jobs = [j] if j else []
    if not jobs:
        jobs = _from_state(company, page, page_url, single)
    return [_fix_location(j) for j in jobs]


# ------------------------------------------------------------------ fetcher
_GENERIC_ANCHOR = re.compile(r"^(?:apply|view|details?|read|learn|know|see|more|job|jobs|open|explore|click|"
                             r"share|save)\b", re.I)


def _keep(url: str, texts: list[str], title_ok) -> bool:
    """False only when some visible title signal exists and none of them is relevant."""
    signals = [t for t in texts if t and 2 <= len(t.split()) <= 25 and not _GENERIC_ANCHOR.match(t)]
    st = _slug_title(url)
    if st:
        signals.append(st)
    return not signals or any(title_ok(t) for t in signals)


def _crawl_listing(company: str, root: str, t0: float, cands: dict[str, list[str]]) -> list[dict]:
    listing_jobs: list[dict] = []
    seen_pages: set[int] = set()
    for n in range(1, MAX_PAGES + 1):
        if n > 1 and time.time() > t0 + DISCOVERY_BUDGET:
            break
        url = root if n == 1 else _page_url(root, n)
        try:
            page = _fetch(url)
        except Exception:  # noqa: BLE001
            if n == 1:
                raise
            break
        sig = hash(page[:20000] + page[-5000:])
        if sig in seen_pages:
            break
        seen_pages.add(sig)
        before = len(cands) + len(listing_jobs)
        for u, text in _listing_links(root, page).items():
            cands.setdefault(u, []).append(text)
        listing_jobs += _parse_page(company, page, url, single=False)
        if len(cands) + len(listing_jobs) == before or len(cands) >= MAX_JOBS * 3:
            break
    return listing_jobs


def jsonld(company: str, slug: str, title_ok) -> list[dict]:
    root = slug.strip()
    if not root.startswith("http"):
        root = "https://" + root
    t0 = time.time()
    parsed: dict[str, list[dict]] = {}

    def detail(u: str):
        if u in parsed:
            return parsed[u]
        if time.time() > t0 + TOTAL_BUDGET:
            return None
        try:
            page = _fetch(u)
        except Exception:  # noqa: BLE001
            return None
        parsed[u] = _parse_page(company, page, u, single=True)
        return parsed[u]

    def prioritise(cands: dict[str, list[str]]) -> list[str]:
        wanted = [u for u, texts in cands.items() if _keep(u, texts, title_ok)]
        wanted.sort(key=lambda u: not (_INDIA_URL.search(u) or any(_INDIA_URL.search(t) for t in cands[u])))
        return wanted

    # (a) sitemaps; sanity-check a few URLs so a sitemap of non-job pages doesn't hide the listing
    cands: dict[str, list[str]] = {u: [] for u, _ in _sitemap_urls(root, t0 + DISCOVERY_BUDGET)}
    listing_jobs: list[dict] = []
    if cands:
        probe = prioritise(cands)[:3] or list(cands)[:3]
        if not any(_parallel(detail, probe, PER_HOST)):
            cands = {}
    # (b) listing crawl, also catches JobPosting ItemLists / app state embedded in the listing
    if not cands:
        listing_jobs = _crawl_listing(company, root, t0, cands)

    # (c) job pages
    wanted = prioritise(cands)[:MAX_JOBS]
    jobs = [j for lst in _parallel(detail, wanted, PER_HOST) for j in lst]
    jobs += listing_jobs
    by_key: dict[tuple, dict] = {}
    for j in jobs:
        by_key.setdefault((j["title"].lower(), j["location"].lower(), j["url"]), j)
    out = list(by_key.values())
    if not out and not cands:
        raise ValueError(f"no JobPosting data or job links found at {root}")
    if not out and parsed:
        raise ValueError(f"{len(parsed)} job pages fetched from {root} but none had JobPosting data "
                         "(JS-rendered?)")
    return out


FETCHERS = {"jsonld": jsonld}
