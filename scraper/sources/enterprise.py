"""Enterprise career platforms used by large employers with Indian engineering centres.

Every fetcher has the signature ``fn(company, slug, title_ok) -> list[dict]`` and returns
the normalized dicts built by ``scraper.ats._job``. Listing calls are restricted to India
server-side wherever the platform allows it. Detail calls (descriptions) are made only for
jobs whose title passes ``title_ok`` and run at most 6 at a time per site. Each company is
kept under roughly 1500 requests (listing pages are capped, details are capped at
``config.DETAIL_FETCH_LIMIT``).

Platforms (ats name -> slug format):
    oracle_hcm      host|site            e.g. jpmc.fa.oraclecloud.com|CX_1001
    successfactors  host[|locale[|facet]] e.g. jobs.standardchartered.com|en_GB, careers.hcltech.com||custCountryRegion
    phenom          host/country/lang    e.g. careers.abb/global/en
    radancy         host                 e.g. jobs.citi.com   (TalentBrew sites)
    google          anything             Google Careers (HTML with embedded data)
    apple           locale|location      e.g. en-in|india-INDC
    goldman         anything             higher.gs.com GraphQL
    ibm             anything             IBM careers search index (www-api.ibm.com)
"""
from __future__ import annotations

import html as _html
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote, urljoin

from .. import config
from ..ats import _job, _parallel, strip_html
from ..http import HTTPError, get_json, get_text, post_json

INDIA_GEONAME = "1269750"  # GeoNames id of India, used by TalentBrew location facets
_LIST_CAP = 1500           # max listing rows walked per company before switching to keyword search


def _queries() -> list[str]:
    return list(getattr(config, "WORKDAY_QUERIES", ["software engineer", "developer", "python", "java", "intern"]))


def _detail_cap(items: list) -> list:
    return items[: config.DETAIL_FETCH_LIMIT]


def _join(locs) -> str:
    return " | ".join(dict.fromkeys(x.strip() for x in locs if x and x.strip()))


def _balanced(doc: str, start: int) -> str:
    """Return the inner HTML of the element whose opening tag starts at or before `start`."""
    open_at = doc.rfind("<", 0, start + 1)
    m = re.match(r"<\s*([a-zA-Z0-9]+)[^>]*>", doc[open_at:])
    if not m:
        return ""
    tag = m.group(1).lower()
    pos = open_at + m.end()
    body_start, depth = pos, 1
    pat = re.compile(rf"<\s*(/?)\s*{tag}\b[^>]*?(/?)>", re.I)
    while depth and pos < len(doc):
        n = pat.search(doc, pos)
        if not n:
            return doc[body_start:body_start + 40000]
        if n.group(1):
            depth -= 1
        elif not n.group(2):
            depth += 1
        pos = n.end()
        if depth == 0:
            return doc[body_start:n.start()]
    return doc[body_start:pos]


def _ld_jobposting(doc: str) -> dict:
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', doc, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                return d
    return {}


# ====================================================================== Oracle HCM
def oracle_hcm(company: str, slug: str, title_ok) -> list[dict]:
    """Oracle Recruiting Cloud (Candidate Experience) sites.

    slug: ``host|site``, e.g. ``jpmc.fa.oraclecloud.com|CX_1001``. `host` is the
    *.oraclecloud.com API host (also works for vanity hosts that proxy /hcmRestApi), and
    `site` is the site number from .../hcmUI/CandidateExperience/en/sites/<site>/...
    List: GET /hcmRestApi/resources/latest/recruitingCEJobRequisitions?finder=findReqs;...
    Detail: GET /hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?finder=ById;...
    """
    host, site = slug.split("|")[:2]
    api = f"https://{host}/hcmRestApi/resources/latest"

    def page(extra: str, offset: int, limit: int = 100) -> dict:
        finder = f"findReqs;siteNumber={site},{extra}limit={limit},offset={offset},sortBy=POSTING_DATES_DESC"
        d = get_json(f"{api}/recruitingCEJobRequisitions?onlyData=true"
                     f"&expand=requisitionList.secondaryLocations&finder={quote(finder, safe='=;,')}", timeout=40)
        return (d.get("items") or [{}])[0]

    # Resolve the India location id from the LOCATIONS facet; fall back to free text.
    loc_filter = 'location="India",'
    try:
        finder = quote(f"findReqs;siteNumber={site},facetsList=LOCATIONS,limit=1", safe="=;,")
        d = get_json(f"{api}/recruitingCEJobRequisitions?onlyData=true&expand=locationsFacet&finder={finder}")
        for f in ((d.get("items") or [{}])[0].get("locationsFacet") or []):
            if (f.get("Name") or "").strip().lower() == "india":
                loc_filter = f"locationId={f['Id']},"
                break
    except Exception:  # noqa: BLE001
        pass

    seen: dict[str, dict] = {}

    def crawl(extra: str, cap: int) -> int:
        first = page(extra, 0)
        total = int(first.get("TotalJobsCount") or 0)
        for r in first.get("requisitionList") or []:
            seen.setdefault(str(r.get("Id")), r)
        offsets = list(range(100, min(total, cap), 100))
        for blk in _parallel(lambda off: page(extra, off).get("requisitionList") or [], offsets, 4):
            for r in blk:
                seen.setdefault(str(r.get("Id")), r)
        return total

    total = crawl(loc_filter, _LIST_CAP)
    if total > _LIST_CAP:
        for q in _queries():
            try:
                crawl(f'{loc_filter}keyword="{q}",', 300)
            except Exception:  # noqa: BLE001
                continue

    def detail(item):
        rid, r = item
        locs = [r.get("PrimaryLocation") or ""] + [s.get("Name", "") for s in r.get("secondaryLocations") or []]
        desc = r.get("ShortDescriptionStr") or ""
        try:
            finder = quote('ById;Id="%s",siteNumber=%s' % (rid, site), safe="=;,")
            d = get_json(f"{api}/recruitingCEJobRequisitionDetails?onlyData=true&expand=all&finder={finder}")
            info = (d.get("items") or [{}])[0]
            desc = "\n".join(strip_html(info.get(k)) for k in
                             ("ExternalQualificationsStr", "ExternalDescriptionStr", "ExternalResponsibilitiesStr")
                             if info.get(k)) or desc
        except Exception:  # noqa: BLE001
            pass
        loc = _join(locs)
        remote = "remote" in (r.get("WorkplaceType") or "").lower() or "remote" in loc.lower()
        hint = " ".join(x for x in [r.get("JobSchedule"), r.get("WorkerType"), r.get("JobType")] if x)
        return _job(company, r.get("Title"), loc, remote, desc,
                    f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{rid}", "oracle_hcm",
                    r.get("PostedDate") or "", hint)

    wanted = [(rid, r) for rid, r in seen.items() if title_ok(r.get("Title") or "")]
    return _parallel(detail, _detail_cap(wanted), 6)


# ====================================================================== SAP SuccessFactors RMK
def successfactors(company: str, slug: str, title_ok) -> list[dict]:
    """SAP SuccessFactors Recruiting Marketing (RMK) career sites.

    slug: ``host``, ``host|locale`` or ``host|locale|countryFacetField``, e.g. ``careers.wipro.com``,
    ``jobs.standardchartered.com|en_GB`` or ``careers.hcltech.com||custCountryRegion`` (for Unify sites
    whose jobs carry no location text and must be filtered by a country facet instead).
    Newer "Unify" sites: POST /services/recruiting/v1/jobs {location: "India", pageNumber} (10/page).
    Legacy sites: GET /search/?q=&locationsearch=India&startrow=N (HTML table, 25 or 50/page).
    Detail: the public job page, description in the itemprop="description" / .jobdescription element.
    """
    parts = slug.split("|")
    host = parts[0]
    facet = parts[2] if len(parts) > 2 else ""
    base = f"https://{host}"
    first_html = get_text(f"{base}/search/?q=&locationsearch=India&startrow=0", timeout=40)
    m = re.search(r"currentLocale:\s*'([^']+)'", first_html)
    locale = parts[1] if len(parts) > 1 and parts[1] else (m.group(1) if m else "en_US")
    unify = "searchResultsUnify" in first_html or "jobTitle-link" not in first_html
    items: dict[str, dict] = {}

    if unify:
        def page(keywords: str, n: int) -> tuple[list, int]:
            body = {"locale": locale, "pageNumber": n, "sortBy": "", "keywords": keywords,
                    "location": "" if facet else "India", "facetFilters": {facet: ["India"]} if facet else {},
                    "brand": "", "skills": [], "categoryId": 0, "alertId": "", "rcmCandidateId": ""}
            d = post_json(f"{base}/services/recruiting/v1/jobs", body, timeout=40)
            return d.get("jobSearchResult") or [], int(d.get("totalJobs") or 0)

        def add(rows):
            for x in rows:
                r = x.get("response") or {}
                if r.get("id"):
                    items.setdefault(str(r["id"]), r)

        def crawl(keywords: str, cap: int) -> int:
            rows, total = page(keywords, 0)
            add(rows)
            for blk in _parallel(lambda n: page(keywords, n)[0], list(range(1, (min(total, cap) + 9) // 10)), 4):
                add(blk)
            return total

        total = crawl("", _LIST_CAP)
        if total > _LIST_CAP:
            for q in _queries():
                try:
                    crawl(q, 300)
                except Exception:  # noqa: BLE001
                    continue

        def to_row(r):
            title = _html.unescape(r.get("unifiedStandardTitle") or "")
            locs = []
            for k, v in r.items():
                kl = k.lower()
                if ("location" in kl and "coordinates" not in kl) or "city" in kl or "country" in kl:
                    locs += [str(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, (str, int))]
            if facet:
                locs.append("India")
            loc = _join(re.sub(r"<[^>]+>", " ", x) for x in locs)
            url_title = _html.unescape(r.get("unifiedUrlTitle") or r.get("urlTitle") or "job")
            return title, loc, f"{base}/job/{url_title}/{r['id']}-{locale}/", ""
        rows = [to_row(r) for r in items.values()]
    else:
        def parse(doc: str) -> list:
            out = []
            for chunk in re.split(r'<tr class="data-row', doc)[1:]:
                a = re.search(r'href="([^"]*/job/[^"]+)"[^>]*class="jobTitle-link[^"]*"[^>]*>([^<]+)<', chunk) or \
                    re.search(r'class="jobTitle-link[^"]*"[^>]*href="([^"]*/job/[^"]+)"[^>]*>([^<]+)<', chunk)
                if not a:
                    continue
                loc = re.search(r'<span class="jobLocation">\s*(.*?)\s*</span>', chunk, re.S)
                date = re.search(r'<span class="jobDate[^"]*">\s*([^<]+?)\s*<', chunk)
                out.append((_html.unescape(a.group(2)).strip(), strip_html(loc.group(1)) if loc else "",
                            urljoin(base + "/", _html.unescape(a.group(1))), date.group(1).strip() if date else ""))
            return out

        def total_of(doc: str) -> int:
            tot = re.search(r'paginationLabel[^>]*>.*?of\s*<b>\s*([\d,]+)\s*</b>', doc, re.S)
            return int(tot.group(1).replace(",", "")) if tot else 0

        def crawl_legacy(q: str, doc: str, cap: int) -> tuple[list, int]:
            got = parse(doc)
            per = len(got) or 25
            total = total_of(doc)
            starts = list(range(per, min(total, cap), per))
            for blk in _parallel(lambda s: parse(get_text(
                    f"{base}/search/?q={quote(q)}&locationsearch=India&startrow={s}", timeout=40)), starts, 4):
                got += blk
            return got, total

        rows, total = crawl_legacy("", first_html, _LIST_CAP)
        if total > _LIST_CAP:
            for q in _queries():
                try:
                    doc = get_text(f"{base}/search/?q={quote(q)}&locationsearch=India&startrow=0", timeout=40)
                    rows += crawl_legacy(q, doc, 300)[0]
                except Exception:  # noqa: BLE001
                    continue
        rows = list({r[2]: r for r in rows}.values())

    def detail(row):
        title, loc, url, posted = row
        desc = ""
        try:
            doc = get_text(url, timeout=40)
            i = doc.find('itemprop="description"')
            if i < 0:
                i = doc.find('class="jobdescription"')
            if i >= 0:
                desc = strip_html(_balanced(doc, i))
                if len(desc) < 1500:
                    # some sites (e.g. Wipro) put only the company blurb inside the description
                    # element and the actual requirements in siblings after it
                    tail = doc[i: i + 20000]
                    cut = re.search(r"(?i)similar\s+jobs|<footer|apply\s+now\s*</|share\s+this\s+job", tail)
                    desc = strip_html("<x " + (tail[: cut.start()] if cut else tail))
            if not loc:
                lm = re.search(r'itemprop="jobLocation"[^>]*>(.*?)</', doc, re.S)
                loc = strip_html(lm.group(1)) if lm else loc
        except Exception:  # noqa: BLE001
            pass
        return _job(company, title, loc, "remote" in loc.lower(), desc, url, "successfactors", _sf_date(posted))

    wanted = [r for r in rows if title_ok(r[0])]
    return _parallel(detail, _detail_cap(wanted), 6)


def _sf_date(s: str) -> str:
    for fmt in ("%b %d, %Y", "%d %b %Y", "%m/%d/%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except (ValueError, AttributeError):
            continue
    return ""


# ====================================================================== Phenom People
def phenom(company: str, slug: str, title_ok) -> list[dict]:
    """Phenom People career sites (``var phApp`` pages with a /widgets API).

    slug: ``host/country/lang`` as it appears before /search-results, e.g. ``careers.abb/global/en``
    or ``careers.statestreet.com/global/en``.
    List: POST {widgetApiEndpoint} {ddoKey: "refineSearch", selected_fields: {country: ["India"]}}.
    Detail: POST {widgetApiEndpoint} {ddoKey: "jobDetail", jobId}.
    """
    page_url = f"https://{slug.strip('/')}/search-results"
    doc = get_text(page_url, timeout=40)
    m = re.search(r"var phApp = phApp \|\| (\{.*?\});", doc)
    if not m:
        raise ValueError("not a Phenom site (phApp config missing)")
    c = json.loads(m.group(1))
    widgets = c.get("widgetApiEndpoint") or f"https://{slug.split('/')[0]}/widgets"
    base_url = c.get("baseUrl") or f"https://{slug.strip('/')}/"
    common = {"lang": c.get("locale", "en_us"), "deviceType": "desktop", "country": c.get("country", "us")}
    hdrs = {"Referer": page_url, "Origin": c.get("rootDomain") or f"https://{slug.split('/')[0]}"}

    def search(frm: int, countries: list, size: int = 100) -> dict:
        body = dict(common)
        body.update({"pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "", "subsearch": "",
                     "from": frm, "jobs": True, "counts": True, "all_fields": ["country"], "size": size,
                     "clearAll": False, "jdsource": "facets", "isSliderEnable": False,
                     "pageId": c.get("pageId", ""), "siteType": c.get("siteType", "external"), "keywords": "",
                     "global": True, "selected_fields": {"country": countries} if countries else {},
                     "locationData": {}})
        return (post_json(widgets, body, headers=hdrs, timeout=40) or {}).get("refineSearch") or {}

    countries = ["India"]
    first = search(0, countries)
    if not first.get("totalHits"):
        aggs = ((first.get("data") or {}).get("aggregations")) or []
        vals = next((a.get("value") or {} for a in aggs if a.get("field") == "country"), {})
        countries = [k for k in vals if "india" in k.lower() or k.upper() in ("IN", "IND")]
        first = search(0, countries) if countries else {}
    jobs = list((first.get("data") or {}).get("jobs") or [])
    total = int(first.get("totalHits") or 0)
    per = len(jobs) or 10
    for blk in _parallel(lambda f: (search(f, countries).get("data") or {}).get("jobs") or [],
                         list(range(per, min(total, _LIST_CAP), per)), 4):
        jobs += blk
    by_id = {str(j.get("jobId") or j.get("jobSeqNo")): j for j in jobs}

    def detail(item):
        jid, j = item
        desc = j.get("descriptionTeaser") or ""
        try:
            d = post_json(widgets, dict(common, pageName="job", ddoKey="jobDetail", jobId=j.get("jobId")),
                          headers=hdrs, timeout=40)
            info = ((d.get("jobDetail") or {}).get("data") or {}).get("job") or {}
            desc = strip_html(info.get("description") or "") or desc
            for k in ("qualifications", "requirements", "externalQualifications"):
                if info.get(k):
                    desc += "\n" + strip_html(str(info[k]))
        except Exception:  # noqa: BLE001
            pass
        locs = list(j.get("multi_location") or []) or [j.get("location") or j.get("cityStateCountry") or ""]
        if j.get("country"):
            locs.append(j["country"])
        loc = _join(str(x) for x in locs)
        hint = " ".join(str(j.get(k) or "") for k in ("type", "jobType", "contractType", "positionLevel")).strip()
        return _job(company, j.get("title"), loc, "remote" in loc.lower(), desc,
                    f"{base_url}job/{j.get('jobId')}", "phenom", (j.get("postedDate") or "")[:10], hint)

    wanted = [(k, j) for k, j in by_id.items() if title_ok(j.get("title") or "")]
    return _parallel(detail, _detail_cap(wanted), 6)


# ====================================================================== Radancy / TalentBrew
def radancy(company: str, slug: str, title_ok) -> list[dict]:
    """Radancy (TalentBrew) career sites, e.g. jobs.citi.com, careers.unitedhealthgroup.com.

    slug: ``host``, e.g. ``jobs.citi.com``.
    List: GET /search-jobs/results?Location=India&LocationType=2&LocationPath=1269750&RecordsPerPage=100
          (JSON with a rendered HTML fragment; the country facet restricts it to India).
    Detail: the job page's JSON-LD JobPosting.
    """
    host = slug.strip("/")

    def page(n: int) -> tuple[list, int]:
        q = (f"ActiveFacetID=0&CurrentPage={n}&RecordsPerPage=100&Distance=50&RadiusUnitType=2&Keywords="
             f"&Location=India&Latitude=22&Longitude=79&ShowRadius=False&IsPagination=True&CustomFacetName="
             f"&FacetTerm=&FacetType=0&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters"
             f"&SortCriteria=0&SortDirection=0&SearchType=1&LocationType=2&LocationPath={INDIA_GEONAME}")
        d = get_json(f"https://{host}/search-jobs/results?{q}", headers={"X-Requested-With": "XMLHttpRequest"},
                     timeout=40)
        frag = d.get("results") or ""
        tot = re.search(r'data-total-results="(\d+)"', frag)
        out = []
        for chunk in re.split(r"<li\b", frag)[1:]:
            a = re.search(r'href="(/job/[^"]+)"', chunk)
            if not a:
                continue
            t = re.search(r"<h[234][^>]*>(.*?)</h[234]>", chunk, re.S) or \
                re.search(r'href="/job/[^"]+"[^>]*>(.*?)</a>', chunk, re.S)
            loc = re.search(r'class="[^"]*job-location[^"]*"[^>]*>(.*?)</span>', chunk, re.S)
            date = re.search(r'class="[^"]*job-date-posted[^"]*"[^>]*>(.*?)</span>', chunk, re.S)
            title = strip_html(t.group(1)) if t else ""
            out.append({"url": f"https://{host}{a.group(1)}", "title": title,
                        "location": re.sub(r"^\s*Location:\s*", "", strip_html(loc.group(1))) if loc else "",
                        "posted": strip_html(date.group(1)).replace("Posted:", "").strip() if date else ""})
        return out, int(tot.group(1)) if tot else len(out)

    rows, total = page(1)
    pages = list(range(2, (min(total, _LIST_CAP) + 99) // 100 + 1))
    for blk in _parallel(lambda n: page(n)[0], pages, 4):
        rows += blk
    by_url = {r["url"]: r for r in rows if r["title"]}

    def detail(r):
        desc, loc, posted, remote = "", r["location"], _sf_date(r["posted"]), False
        try:
            doc = get_text(r["url"], timeout=40)
            ld = _ld_jobposting(doc)
            desc = strip_html(ld.get("description"))
            posted = (ld.get("datePosted") or "")[:10] or posted
            remote = ld.get("jobLocationType") == "TELECOMMUTE"
            places = ld.get("jobLocation") or []
            for p in places if isinstance(places, list) else [places]:
                a = (p or {}).get("address") or {}
                if isinstance(a, dict):
                    loc = _join([loc, ", ".join(str(a.get(k) or "") for k in
                                                ("addressLocality", "addressRegion", "addressCountry") if a.get(k))])
            if not desc:
                i = doc.find("ats-description")
                desc = strip_html(_balanced(doc, i)) if i >= 0 else ""
        except Exception:  # noqa: BLE001
            pass
        return _job(company, r["title"], loc, remote or "remote" in loc.lower(), desc, r["url"], "radancy", posted)

    wanted = [r for r in by_url.values() if title_ok(r["title"])]
    return _parallel(detail, _detail_cap(wanted), 6)


# ====================================================================== Google
def google(company: str, slug: str, title_ok) -> list[dict]:
    """Google Careers. slug is ignored (use ``google``).

    List: GET https://www.google.com/about/careers/applications/jobs/results?location=India&page=N
    (20 jobs/page, full descriptions embedded in the AF_initDataCallback 'ds:1' block).
    """
    def page(n: int) -> tuple[list, int]:
        doc = get_text(f"https://www.google.com/about/careers/applications/jobs/results?location=India&page={n}",
                       timeout=60)
        m = re.search(r"AF_initDataCallback\(\{key: 'ds:1', hash: '\d+', data:(.*?), sideChannel: \{\}\}\);",
                      doc, re.S)
        if not m:
            return [], 0
        d = json.loads(m.group(1))
        return d[0] or [], int(d[2] or 0) if len(d) > 2 else 0

    jobs, total = page(1)
    for blk in _parallel(lambda n: page(n)[0], list(range(2, min((total + 19) // 20, 75) + 1)), 3):
        jobs += blk
    out, seen = [], set()
    for j in jobs:
        try:
            jid, title = str(j[0]), j[1]
        except (IndexError, TypeError):
            continue
        if jid in seen:
            continue
        seen.add(jid)

        def txt(i):
            try:
                return strip_html(j[i][1])
            except (IndexError, TypeError):
                return ""
        locs = [l[0] for l in (j[9] or []) if l] if len(j) > 9 else []
        posted = ""
        try:
            posted = datetime.fromtimestamp(int(j[12][0]), tz=timezone.utc).date().isoformat()
        except Exception:  # noqa: BLE001
            pass
        desc = "\n".join(x for x in (txt(4), txt(10), txt(3)) if x)
        hint = "early career" if "early career" in (title or "").lower() else ""
        out.append(_job(company, title, _join(locs), "remote" in " ".join(locs).lower(), desc,
                        f"https://www.google.com/about/careers/applications/jobs/results/{jid}", "google", posted, hint))
    return out


# ====================================================================== Apple
def _apple_hydration(doc: str) -> dict:
    m = re.search(r'window\.__staticRouterHydrationData = JSON\.parse\(("(?:[^"\\]|\\.)*")\)', doc)
    return json.loads(json.loads(m.group(1))).get("loaderData", {}) if m else {}


def apple(company: str, slug: str, title_ok) -> list[dict]:
    """Apple Jobs. slug: ``locale|location`` e.g. ``en-in|india-INDC``.

    List: GET https://jobs.apple.com/<locale>/search?location=<location>&page=N (20/page, React hydration JSON).
    Detail: GET https://jobs.apple.com/<locale>/details/<positionId>/<slug> (same hydration JSON).
    """
    locale, location = (slug.split("|") + ["", ""])[:2]
    locale, location = locale or "en-in", location or "india-INDC"

    def page(n: int) -> tuple[list, int]:
        ld = _apple_hydration(get_text(f"https://jobs.apple.com/{locale}/search?location={location}&page={n}",
                                       timeout=40))
        s = ld.get("search") or {}
        return s.get("searchResults") or [], int(s.get("totalRecords") or 0)

    rows, total = page(1)
    for blk in _parallel(lambda n: page(n)[0], list(range(2, min((total + 19) // 20, 75) + 1)), 4):
        rows += blk
    by_id = {str(r.get("positionId") or r.get("id")): r for r in rows}

    def detail(item):
        pid, r = item
        url = f"https://jobs.apple.com/{locale}/details/{pid}/{r.get('transformedPostingTitle') or 'job'}"
        desc = r.get("jobSummary") or ""
        try:
            ld = _apple_hydration(get_text(url, timeout=40))
            jd = next((v.get("jobsData") for v in ld.values() if isinstance(v, dict) and v.get("jobsData")), {}) or {}
            desc = "\n".join(str(jd.get(k) or "") for k in
                             ("minimumQualifications", "description", "responsibilities", "preferredQualifications",
                              "jobSummary") if jd.get(k)) or desc
        except Exception:  # noqa: BLE001
            pass
        locs = [", ".join(x for x in [l.get("name"), l.get("stateProvince"), l.get("countryName")] if x)
                for l in r.get("locations") or []]
        return _job(company, r.get("postingTitle"), _join(locs), r.get("homeOffice") is True, desc, url, "apple",
                    (r.get("postDateInGMT") or "")[:10], (r.get("team") or {}).get("teamName", ""))

    wanted = [(pid, r) for pid, r in by_id.items() if title_ok(r.get("postingTitle") or "")]
    return _parallel(detail, _detail_cap(wanted), 6)


# ====================================================================== Goldman Sachs
_GS_QUERY = """query GetRoles($searchQueryInput: RoleSearchQueryInput!) {
  roleSearch(searchQueryInput: $searchQueryInput) {
    totalCount
    items { roleId corporateTitle jobTitle jobFunction locations { primary state country city }
            division externalSource { sourceId } descriptionHtml }
  }
}"""


def goldman(company: str, slug: str, title_ok) -> list[dict]:
    """Goldman Sachs (higher.gs.com). slug is ignored (use ``gs``).

    List+detail: POST https://api-higher.gs.com/gateway/api/v1/graphql (roleSearch with a LOCATION=India
    filter; descriptions are returned inline, 20 per page).
    """
    def page(n: int) -> dict:
        v = {"searchQueryInput": {"page": {"pageSize": 20, "pageNumber": n},
                                  "sort": {"sortStrategy": "RELEVANCE", "sortOrder": "DESC"},
                                  "filters": [{"filterCategoryType": "LOCATION",
                                               "filters": [{"filter": "India", "subFilters": []}]}],
                                  "experiences": ["EARLY_CAREER", "PROFESSIONAL"], "searchTerm": ""}}
        d = post_json("https://api-higher.gs.com/gateway/api/v1/graphql",
                      {"operationName": "GetRoles", "variables": v, "query": _GS_QUERY},
                      headers={"Origin": "https://higher.gs.com", "Referer": "https://higher.gs.com/"}, timeout=40)
        return ((d or {}).get("data") or {}).get("roleSearch") or {}

    first = page(0)
    items = list(first.get("items") or [])
    total = int(first.get("totalCount") or 0)
    for blk in _parallel(lambda n: page(n).get("items") or [], list(range(1, min((total + 19) // 20, 75))), 4):
        items += blk
    out, seen = [], set()
    for r in items:
        rid = str(r.get("roleId"))
        if rid in seen:
            continue
        seen.add(rid)
        locs = [", ".join(x for x in [l.get("city"), l.get("state"), l.get("country")] if x) for l in r.get("locations") or []]
        src = (r.get("externalSource") or {}).get("sourceId") or rid.split("_")[0]
        hint = "early career" if "EARLY_CAREER" in rid else (r.get("corporateTitle") or "")
        out.append(_job(company, r.get("jobTitle"), _join(locs), False, strip_html(r.get("descriptionHtml")),
                        f"https://higher.gs.com/roles/{src}", "goldman", "", hint))
    return out


# ====================================================================== IBM
def ibm(company: str, slug: str, title_ok) -> list[dict]:
    """IBM Careers. slug is ignored (use ``ibm``).

    List: POST https://www-api.ibm.com/search/api/v2 (the site search index, post_filter
    field_keyword_05 = "India", 100/page). Job pages sit behind a JavaScript bot check, so only the
    listing teaser is used as description; field_keyword_18 ("Entry Level", "Internship", ...) is
    passed as the level hint.
    """
    src = ["_id", "title", "url", "description", "field_keyword_05", "field_keyword_08",
           "field_keyword_17", "field_keyword_18", "field_keyword_19"]

    def page(frm: int) -> dict:
        body = {"appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
                "post_filter": {"term": {"field_keyword_05": "India"}}, "size": 100, "from": frm,
                "sort": [{"_score": "desc"}, {"pageviews": "desc"}], "_source": src}
        return (post_json("https://www-api.ibm.com/search/api/v2", body, timeout=40,
                          headers={"Origin": "https://www.ibm.com", "Referer": "https://www.ibm.com/careers/search"})
                or {}).get("hits") or {}

    first = page(0)
    hits = list(first.get("hits") or [])
    total = int(((first.get("total") or {}).get("value")) or 0)
    for blk in _parallel(lambda f: page(f).get("hits") or [], list(range(100, min(total, 5000), 100)), 4):
        hits += blk
    out, seen = [], set()
    for h in hits:
        s = h.get("_source") or {}
        url = s.get("url") or ""
        if not url or url in seen:
            continue
        seen.add(url)
        loc = _join([s.get("field_keyword_19") or "", s.get("field_keyword_05") or ""])
        remote = "remote" in (s.get("field_keyword_17") or "").lower()
        out.append(_job(company, s.get("title"), loc, remote, strip_html(s.get("description")), url, "ibm", "",
                        s.get("field_keyword_18") or ""))
    return out


FETCHERS = {
    "oracle_hcm": oracle_hcm,
    "successfactors": successfactors,
    "phenom": phenom,
    "radancy": radancy,
    "google": google,
    "apple": apple,
    "goldman": goldman,
    "ibm": ibm,
}
