"""Fetchers for ATS platforms common with Indian companies.

Every endpoint here is public and unauthenticated (the same JSON/HTML the
company's own career page loads). Fetchers that need one detail request per
job only make it for titles where `title_ok(title)` is True, through
`_parallel` with at most 6 workers.

Slug formats are documented on each fetcher. Companies live in
data/companies_india_ats.csv.

Not supported:
  * Darwinbox (*.darwinbox.in): every path, including the candidate APIs and
    robots.txt, returns a Cloudflare managed JS challenge (HTTP 403), so there
    is no plain-HTTPS endpoint to use.
  * ats.rippling.com is behind the same kind of challenge; Rippling's public
    board API on api.rippling.com is used instead.
"""
from __future__ import annotations

import html as _html
import json
import re
import threading
from urllib.parse import quote

from .. import config
from ..ats import _job, _parallel, strip_html
from ..http import HTTPError, get_json, get_text

_COUNTRY = {"IN": "India", "IND": "India", "US": "United States", "USA": "United States", "GB": "United Kingdom",
            "UK": "United Kingdom", "DE": "Germany", "SG": "Singapore", "AE": "United Arab Emirates"}


def _country(c) -> str:
    if isinstance(c, dict):
        c = c.get("name") or c.get("id") or ""
    c = (c or "").strip()
    return _COUNTRY.get(c.upper(), c)


def _join(*parts) -> str:
    return ", ".join(dict.fromkeys(str(p).strip() for p in parts if p and str(p).strip()))


def _locs(items) -> str:
    return " | ".join(dict.fromkeys(x for x in items if x))


def _wanted(items, title_of, title_ok):
    out = [x for x in items if title_ok(title_of(x) or "")]
    return out[: config.DETAIL_FETCH_LIMIT]


# ------------------------------------------------------------------ JSON-LD helpers
_LD = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.S | re.I)


def _ld_jobposting(page: str) -> dict:
    """Return the first schema.org JobPosting object embedded in an HTML page."""
    for block in _LD.findall(page):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                t = d.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    return d
                if "@graph" in d:
                    stack.append(d["@graph"])
    return {}


def _ld_location(jp: dict) -> tuple[str, bool]:
    locs = []
    jl = jp.get("jobLocation") or []
    for place in jl if isinstance(jl, list) else [jl]:
        a = (place or {}).get("address") or {}
        if isinstance(a, str):
            locs.append(a)
        else:
            locs.append(_join(a.get("addressLocality"), a.get("addressRegion"), _country(a.get("addressCountry"))))
    req = jp.get("applicantLocationRequirements") or []
    for r in req if isinstance(req, list) else [req]:
        if isinstance(r, dict) and r.get("name"):
            locs.append(_country(r["name"]))
    remote = "TELECOMMUTE" in str(jp.get("jobLocationType") or "").upper()
    if remote:
        locs.append("Remote")
    return _locs(locs), remote


# ------------------------------------------------------------------ Keka Hire
def keka(company: str, slug: str, title_ok) -> list[dict]:
    """Keka Hire career portal (https://{sub}.keka.com/careers/).

    slug: the keka subdomain, e.g. "gokwik". Endpoint (full descriptions included,
    same call the default portal's app.min.js makes):
    GET https://{sub}.keka.com/careers/api/jobs/default/active
    """
    base = f"https://{slug}.keka.com/careers/"
    data = get_json(f"{base}api/jobs/default/active", timeout=40)
    out = []
    for j in data or []:
        locs = [_join(l.get("city") or l.get("name"), l.get("state"), l.get("countryName") or _country(l.get("countryCode")))
                for l in j.get("jobLocations") or []]
        loc = _locs(locs)
        desc = strip_html(j.get("description"))
        if j.get("experience"):
            desc = f"Experience: {j['experience']}\n{desc}"
        if j.get("skillNames"):
            desc += "\nSkills: " + ", ".join(j["skillNames"])
        title = j.get("title") or ""
        out.append(_job(company, title, loc, "remote" in (loc + " " + title).lower(), desc,
                        f"{base}jobdetails/{j.get('id')}", "keka", (j.get("publishedOn") or "")[:10]))
    return out


# ------------------------------------------------------------------ Zoho Recruit
_ZJOBS_INPUT = re.compile(r'<input type="hidden" value="([^"]*)" id="jobs"')
_ZJOBS_JS = re.compile(r"var jobs = JSON\.parse\('((?:[^'\\]|\\.)*)'\)")


def _js_unescape(s: str) -> str:
    def rep(m):
        e = m.group(1)
        if e[0] == "x":
            return chr(int(e[1:], 16))
        if e[0] == "u" and len(e) == 5:
            return chr(int(e[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}.get(e, e)
    return re.sub(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", rep, s, flags=re.S)


def _zoho_jobs(page: str) -> list[dict]:
    m = _ZJOBS_INPUT.search(page)
    if m:
        return json.loads(_html.unescape(m.group(1)), strict=False)
    m = _ZJOBS_JS.search(page)
    if m:
        return json.loads(_js_unescape(m.group(1)), strict=False)
    return []


def zoho(company: str, slug: str, title_ok) -> list[dict]:
    """Zoho Recruit career site.

    slug: the subdomain on zohorecruit.in ("leapsurge"), or a full host for other
    data centres ("acme.zohorecruit.com", "acme.zohorecruit.eu"). Append
    "/PageName" if the career page is not "Careers" ("acme/Jobs").
    List: GET https://{host}/jobs/{page}  (jobs JSON embedded in a hidden input,
    descriptions truncated). Detail: GET https://{host}/jobs/{page}/{id}
    (jobs JSON embedded via JSON.parse, full description).
    """
    host, _, page_name = slug.partition("/")
    if "." not in host:
        host += ".zohorecruit.in"
    page_name = page_name or "Careers"
    base = f"https://{host}/jobs/{page_name}"
    jobs = [j for j in _zoho_jobs(get_text(base, timeout=60)) if j.get("Publish", True) is not False]

    def title(j):
        return j.get("Posting_Title") or j.get("Job_Opening_Name") or ""

    def detail(j):
        info = j
        try:
            got = _zoho_jobs(get_text(f"{base}/{j['id']}", timeout=60))
            info = got[0] if got else j
        except Exception:  # noqa: BLE001
            pass
        loc = _join(info.get("City"), info.get("State"), info.get("Country"))
        remote = bool(info.get("Remote_Job"))
        parts = []
        if info.get("Work_Experience"):
            parts.append(f"Experience: {info['Work_Experience']}")
        parts.append(strip_html(info.get("Job_Description")))
        for k in ("Requirements", "Required_Skills", "Benefits"):
            if info.get(k):
                parts.append(strip_html(str(info[k])))
        return _job(company, title(info) or title(j), loc + (" | Remote" if remote else ""), remote, "\n".join(parts),
                    f"{base}/{j['id']}", "zoho", info.get("Date_Opened") or "", info.get("Job_Type") or "")

    return _parallel(detail, _wanted(jobs, title, title_ok), 4)


# ------------------------------------------------------------------ Freshteam
def freshteam(company: str, slug: str, title_ok) -> list[dict]:
    """Freshteam job portal.

    slug: the freshteam subdomain, e.g. "cashflo-talent" (https://cashflo-talent.freshteam.com/jobs).
    Endpoint (full descriptions included): GET https://{sub}.freshteam.com/hire/widgets/jobs.json
    """
    host = slug if "." in slug else f"{slug}.freshteam.com"
    data = get_json(f"https://{host}/hire/widgets/jobs.json", timeout=40)
    branches = {b.get("id"): b for b in data.get("branches") or []}
    out = []
    for j in data.get("jobs") or []:
        if j.get("deleted"):
            continue
        b = branches.get(j.get("branch_id")) or {}
        loc = _join(b.get("name"), b.get("city"), b.get("state"), _country(b.get("country_code")))
        remote = bool(j.get("remote"))
        locs = [loc]
        if remote:
            locs += ["Remote", str(j.get("preferred_remote_job_locations") or "")]
        hint = "intern" if str(j.get("job_type")) == "3" else ""
        out.append(_job(company, j.get("title"), _locs(locs), remote, strip_html(j.get("description")),
                        f"https://{host}/jobs/{j.get('unique_id')}", "freshteam", (j.get("created_at") or "")[:10], hint))
    return out


# ------------------------------------------------------------------ BambooHR
def bamboohr(company: str, slug: str, title_ok) -> list[dict]:
    """BambooHR careers page.

    slug: the bamboohr subdomain, e.g. "saltmine" (https://saltmine.bamboohr.com/careers).
    List: GET https://{sub}.bamboohr.com/careers/list
    Detail: GET https://{sub}.bamboohr.com/careers/{id}/detail
    """
    base = f"https://{slug}.bamboohr.com/careers"
    items = (get_json(f"{base}/list") or {}).get("result") or []

    def detail(j):
        l = j.get("location") or {}
        al = j.get("atsLocation") or {}
        loc = _join(l.get("city") or al.get("city"), l.get("state") or al.get("state") or al.get("province"),
                    al.get("country"))
        desc, posted = "", ""
        try:
            jo = ((get_json(f"{base}/{j['id']}/detail") or {}).get("result") or {}).get("jobOpening") or {}
            dl = jo.get("location") or {}
            loc = _join(dl.get("city") or l.get("city"), dl.get("state") or l.get("state"),
                        dl.get("addressCountry") or al.get("country")) or loc
            desc = strip_html(jo.get("description"))
            if jo.get("minimumExperience"):
                desc = f"Experience: {jo['minimumExperience']}\n{desc}"
            posted = (jo.get("datePosted") or "")[:10]
        except Exception:  # noqa: BLE001
            pass
        remote = bool(j.get("isRemote")) or str(j.get("locationType")) == "1"
        return _job(company, j.get("jobOpeningName"), loc + (" | Remote" if remote else ""), remote, desc,
                    f"{base}/{j['id']}", "bamboohr", posted, j.get("employmentStatusLabel") or "")

    return _parallel(detail, _wanted(items, lambda j: j.get("jobOpeningName"), title_ok), 6)


# ------------------------------------------------------------------ Breezy HR
def breezy(company: str, slug: str, title_ok) -> list[dict]:
    """Breezy HR portal.

    slug: the breezy subdomain, e.g. "transak-inc" (https://transak-inc.breezy.hr/).
    List: GET https://{sub}.breezy.hr/json
    Detail: the job page's JSON-LD JobPosting (https://{sub}.breezy.hr/p/{friendly_id}).
    """
    items = get_json(f"https://{slug}.breezy.hr/json", timeout=40) or []

    def detail(j):
        locs = []
        for l in (j.get("locations") or [j.get("location") or {}]):
            locs.append(_join(l.get("city"), (l.get("state") or {}).get("name") if isinstance(l.get("state"), dict) else l.get("state"),
                              _country(l.get("country"))) or l.get("name") or "")
            if l.get("is_remote"):
                locs.append("Remote")
        url = j.get("url") or f"https://{slug}.breezy.hr/p/{j.get('friendly_id')}"
        desc = ""
        try:
            page = get_text(url)
            desc = _ld_jobposting(page).get("description") or ""
            if not desc:  # older postings have no JSON-LD
                i = page.find('class="description"')
                k = page.find('class="apply-container"', i)
                if i >= 0:
                    desc = page[i: k if k > i else i + 20000].split(">", 1)[-1]
            desc = strip_html(desc)
        except Exception:  # noqa: BLE001
            pass
        remote = any((l or {}).get("is_remote") for l in (j.get("locations") or [j.get("location") or {}]))
        return _job(company, j.get("name"), _locs(locs), remote, desc, url, "breezy",
                    (j.get("published_date") or "")[:10], (j.get("type") or {}).get("name", ""))

    return _parallel(detail, _wanted(items, lambda j: j.get("name"), title_ok), 6)


# ------------------------------------------------------------------ Teamtailor
def teamtailor(company: str, slug: str, title_ok) -> list[dict]:
    """Teamtailor career site.

    slug: the teamtailor subdomain ("bearingpointindia") or a custom career host
    ("careers.acme.com"). Endpoint (JSON Feed with full JobPosting data):
    GET https://{host}/jobs.json   (follows next_url pages)
    """
    host = slug if "." in slug else f"{slug}.teamtailor.com"
    url, out, pages = f"https://{host}/jobs.json", [], 0
    while url and pages < 20:
        pages += 1
        feed = get_json(url, timeout=40)
        for it in feed.get("items") or []:
            jp = it.get("_jobposting") or {}
            loc, remote = _ld_location(jp)
            desc = strip_html(it.get("content_html") or jp.get("description"))
            out.append(_job(company, it.get("title") or jp.get("title"), loc, remote, desc, it.get("url"),
                            "teamtailor", (it.get("date_published") or jp.get("datePosted") or "")[:10],
                            str(jp.get("employmentType") or "")))
        url = feed.get("next_url")
    return out


# ------------------------------------------------------------------ Personio
_PXML_POS = re.compile(r"<position>(.*?)</position>", re.S)


def _xml_text(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", block, re.S)
    if not m:
        return ""
    v = m.group(1).strip()
    if v.startswith("<![CDATA["):
        v = v[9:-3]
    return _html.unescape(v)


def _poffice(name: str) -> str:
    """Personio office names like "IN_Bangalore" -> "IN Bangalore, India"."""
    name = re.sub(r"[_]+", " ", _html.unescape(name or "")).strip()
    if re.match(r"(?i)IN\b", name) and "india" not in name.lower():
        name = f"{name[2:].strip() or 'India'}, India"
    return name


def personio(company: str, slug: str, title_ok) -> list[dict]:
    """Personio job page.

    slug: the personio subdomain ("evorait-in" -> evorait-in.jobs.personio.de) or a
    full host ("acme.jobs.personio.com").
    Primary: GET https://{host}/xml?language=en (full descriptions).
    Fallback when the XML feed is disabled (404): GET https://{host}/search.json
    plus the job page HTML (https://{host}/job/{id}) for the description.
    """
    host = slug if "." in slug else f"{slug}.jobs.personio.de"
    base = f"https://{host}"
    try:
        xml = get_text(f"{base}/xml?language=en", timeout=40)
    except HTTPError as e:
        if e.status != 404:
            raise
        xml = ""
    out = []
    if "<position>" in xml or "<workzag-jobs" in xml:
        for blk in _PXML_POS.findall(xml):
            offices = [_xml_text(blk, "office")]
            offices += re.findall(r"<office>(.*?)</office>", _xml_text(blk, "additionalOffices") or "")
            offices = [_poffice(o) for o in offices]
            descs = []
            for d in re.findall(r"<jobDescription>(.*?)</jobDescription>", blk, re.S):
                descs.append(_xml_text(d, "name") + "\n" + strip_html(_xml_text(d, "value")))
            title = _xml_text(blk, "name")
            loc = _locs(offices)
            hint = " ".join(x for x in [_xml_text(blk, "seniority"), _xml_text(blk, "employmentType")] if x)
            if _xml_text(blk, "yearsOfExperience"):
                descs.insert(0, "Experience: " + _xml_text(blk, "yearsOfExperience"))
            out.append(_job(company, title, loc, "remote" in loc.lower(), "\n".join(descs),
                            f"{base}/job/{_xml_text(blk, 'id')}?language=en", "personio",
                            _xml_text(blk, "createdAt")[:10], hint))
        return out

    items = get_json(f"{base}/search.json", timeout=40) or []

    def detail(j):
        desc = j.get("description") or ""
        url = f"{base}/job/{j.get('id')}?language=en"
        try:
            page = get_text(url)
            i = page.find("jobDescription")
            k = page.find("</main>", i) if i >= 0 else -1
            if i >= 0:
                desc = strip_html(page[i: k if k > i else i + 20000].split(">", 1)[-1])
        except Exception:  # noqa: BLE001
            pass
        loc = _locs(_poffice(o) for o in (j.get("offices") or [j.get("office") or ""]))
        return _job(company, j.get("name"), loc, "remote" in loc.lower(), desc, url, "personio", "",
                    " ".join(x for x in [j.get("seniority"), j.get("employment_type")] if x))

    return _parallel(detail, _wanted(items, lambda j: j.get("name"), title_ok), 6)


# ------------------------------------------------------------------ Pinpoint
def pinpoint(company: str, slug: str, title_ok) -> list[dict]:
    """Pinpoint careers site.

    slug: the pinpoint subdomain, e.g. "hiverhq" (https://hiverhq.pinpointhq.com).
    Endpoint (full descriptions included): GET https://{sub}.pinpointhq.com/postings.json
    """
    data = get_json(f"https://{slug}.pinpointhq.com/postings.json", timeout=40)
    out = []
    for j in data.get("data") or []:
        l = j.get("location") or {}
        loc = _join(l.get("name"), l.get("city"), l.get("province"))
        remote = j.get("workplace_type") == "remote"
        parts = [strip_html(j.get(k)) for k in ("description", "key_responsibilities", "skills_knowledge_expertise")]
        out.append(_job(company, j.get("title"), loc + (" | Remote" if remote else ""), remote, "\n".join(parts),
                        j.get("url"), "pinpoint", "", j.get("employment_type_text") or ""))
    return out


# ------------------------------------------------------------------ Rippling ATS
def rippling(company: str, slug: str, title_ok) -> list[dict]:
    """Rippling ATS job board (https://ats.rippling.com/{board}/jobs).

    slug: the board name, e.g. "tylsemi". ats.rippling.com is behind a
    Cloudflare challenge, so this uses Rippling's public board API:
    List:   GET https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs
    Detail: GET https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs/{uuid}
    """
    api = f"https://api.rippling.com/platform/api/ats/v1/board/{quote(slug)}/jobs"
    items = get_json(api, timeout=40) or []

    def detail(j):
        locs = [(j.get("workLocation") or {}).get("label", "")]
        desc, posted, remote = "", "", False
        try:
            d = get_json(f"{api}/{j['uuid']}") or {}
            dd = d.get("description") or {}
            desc = "\n".join(strip_html(v) for v in (dd.values() if isinstance(dd, dict) else [dd]) if isinstance(v, str))
            for wl in d.get("workLocations") or []:
                locs.append(wl if isinstance(wl, str) else (wl.get("label") or wl.get("name") or ""))
            posted = (d.get("createdOn") or d.get("createdAt") or "")[:10]
            remote = "remote" in str(d.get("workplaceType") or d.get("locationType") or "").lower()
        except Exception:  # noqa: BLE001
            pass
        loc = _locs(locs)
        return _job(company, j.get("name"), loc, remote or "remote" in loc.lower(), desc,
                    j.get("url") or f"https://ats.rippling.com/{slug}/jobs/{j['uuid']}", "rippling", posted,
                    str((j.get("employmentType") or {}).get("label", "")) if isinstance(j.get("employmentType"), dict) else "")

    return _parallel(detail, _wanted(items, lambda j: j.get("name"), title_ok), 6)


# ------------------------------------------------------------------ JazzHR
_JAZZ_ROW = re.compile(r'href="/apply/jobs/details/(\w+)[^"]*"[^>]*>(.*?)</a>(?:(?!</tr>).)*?</td>\s*<td[^>]*>(.*?)</td>', re.S)


def jazzhr(company: str, slug: str, title_ok) -> list[dict]:
    """JazzHR (applytojob.com) job board.

    slug: the applytojob subdomain, e.g. "digitalgreen" (https://digitalgreen.applytojob.com/apply/jobs).
    List: the HTML job table at /apply/jobs. Detail: the JSON-LD JobPosting on
    /apply/jobs/details/{id}.
    """
    base = f"https://{slug}.applytojob.com/apply"
    page = get_text(f"{base}/jobs", timeout=40)
    rows = list({m[0]: (m[0], strip_html(m[1]), strip_html(m[2])) for m in _JAZZ_ROW.findall(page)}.values())

    def detail(r):
        jid, title, loc = r
        url = f"{base}/jobs/details/{jid}"
        page = get_text(url)
        jp = _ld_jobposting(page)
        desc = jp.get("description") or ""
        if not desc:  # some boards omit the JobPosting JSON-LD
            i = page.find('class="job_description"')
            k = page.find('id="how_to_apply"', i)
            if i >= 0:
                desc = page[i: k if k > i else i + 20000].split(">", 1)[-1]
        lloc, remote = _ld_location(jp)
        loc = loc or lloc
        return _job(company, jp.get("title") or title, loc, remote or "remote" in (loc + title).lower(),
                    strip_html(desc), jp.get("url") or url, "jazzhr",
                    (jp.get("datePosted") or "")[:10], str(jp.get("experienceRequirements") or jp.get("employmentType") or ""))

    return _parallel(detail, _wanted(rows, lambda r: r[1], title_ok), 6)


# ------------------------------------------------------------------ Recruiterflow
def _rf_jobs(node, out):
    if isinstance(node, dict):
        if "job_id" in node and "job_name" in node:
            out.setdefault(node["job_id"], node)
            return
        for v in node.values():
            _rf_jobs(v, out)
    elif isinstance(node, list):
        for v in node:
            _rf_jobs(v, out)


def recruiterflow(company: str, slug: str, title_ok) -> list[dict]:
    """Recruiterflow careers page.

    slug: the company path, e.g. "nile" (https://recruiterflow.com/nile/jobs).
    List: `window.jobsList` JSON embedded in /{slug}/jobs. Detail: the JSON-LD
    JobPosting on /{slug}/jobs/{job_id}.
    """
    base = f"https://recruiterflow.com/{slug}/jobs"
    page = get_text(base, timeout=40)
    i = page.find("window.jobsList")
    if i < 0:
        raise ValueError("recruiterflow: jobsList not found")
    start = page.index("=", i) + 1
    while page[start].isspace():
        start += 1
    data, _ = json.JSONDecoder(strict=False).raw_decode(page, start)
    found: dict = {}
    _rf_jobs(data, found)

    def detail(j):
        url = f"{base}/{j['job_id']}"
        jp = _ld_jobposting(get_text(url))
        loc, remote = _ld_location(jp)
        loc = loc or j.get("details") or ""
        remote = remote or (j.get("remote_type") or "").lower() == "remote"
        if remote and "remote" not in loc.lower():
            loc = _locs([loc, "Remote"])
        return _job(company, j.get("job_name"), loc, remote, strip_html(jp.get("description")), url,
                    "recruiterflow", (j.get("last_opened") or jp.get("datePosted") or "")[:10],
                    j.get("employment_type") or "")

    return _parallel(detail, _wanted(list(found.values()), lambda j: j.get("job_name"), title_ok), 6)


def _polite(fetchers: dict, limits: dict) -> dict:
    """Cap how many companies on the same platform are fetched at once.

    config.ATS_CONCURRENCY has no entries for these platforms, so main.py would
    otherwise run up to config.WORKERS boards of one platform in parallel.
    Combined with <=6 detail workers per board this keeps each platform at a
    modest request rate.
    """
    out = {}
    for name, fn in fetchers.items():
        sem = threading.Semaphore(limits.get(name, 3))

        def wrapped(company, slug, title_ok, _fn=fn, _sem=sem):
            with _sem:
                return _fn(company, slug, title_ok)
        wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
        out[name] = wrapped
    return out


# Single-request platforms get 4 boards at a time; ones that make a detail
# request per job get 2 (2 boards x <=6 detail workers).
FETCHERS = _polite({
    "keka": keka,
    "zoho": zoho,
    "freshteam": freshteam,
    "bamboohr": bamboohr,
    "breezy": breezy,
    "teamtailor": teamtailor,
    "personio": personio,
    "pinpoint": pinpoint,
    "rippling": rippling,
    "jazzhr": jazzhr,
    "recruiterflow": recruiterflow,
}, {"keka": 4, "freshteam": 4, "teamtailor": 4, "pinpoint": 4, "personio": 3,
    "zoho": 2, "bamboohr": 2, "breezy": 2, "rippling": 2, "jazzhr": 2, "recruiterflow": 2})
