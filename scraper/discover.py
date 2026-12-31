"""Find which ATS (and slug) each candidate company uses by probing public APIs.

Input:  data/candidates.txt          one company per line: `Name` or `Name | slug1, slug2`
        data/candidates_workday.txt  `Name | host|tenant|site`
Output: data/companies.csv           name,ats,slug,jobs  (merged with what's already there)
        data/not_found.txt           candidates with no public board (skipped next time)
"""
from __future__ import annotations

import csv
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .http import HTTPError, get_json, post_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
COMPANIES = DATA / "companies.csv"
MANUAL = DATA / "companies_manual.csv"
NOT_FOUND = DATA / "not_found.txt"
FIELDS = ["name", "ats", "slug", "jobs"]

_SUFFIX = re.compile(
    r"\b(?:technologies|technology|tech|labs?|software|solutions|systems|india|inc|ltd|limited|pvt|private|"
    r"corp(?:oration)?|company|co|group|global|hq|io|app|official)\b\.?", re.I)


def slug_variants(name: str, extra: list[str]) -> list[str]:
    base = name.lower().replace("&", "and")
    words = re.findall(r"[a-z0-9]+", base)
    core = re.findall(r"[a-z0-9]+", _SUFFIX.sub(" ", base))
    v = list(extra)
    v += ["".join(words), "-".join(words)]
    if core and core != words:
        v += ["".join(core), "-".join(core)]
    if words and words[-1] != "ai" and len(words) == 1:
        v.append(words[0] + "ai")
    return [s for s in dict.fromkeys(x for x in v if x)]


_PROBE_LIMITS = {"workable": threading.Semaphore(3), "smartrecruiters": threading.Semaphore(8)}


_BLOCKED: dict[str, int] = {}  # ats -> number of 429s seen this run
_BLOCK_AFTER = 5               # stop probing an ATS after this many 429s


def _count(ats: str, slug: str) -> int:
    if _BLOCKED.get(ats, 0) >= _BLOCK_AFTER:
        return -2  # this ATS is rate-limiting us; retry on a later run
    sem = _PROBE_LIMITS.get(ats)
    if sem:
        with sem:
            return _count_inner(ats, slug)
    return _count_inner(ats, slug)


def _count_inner(ats: str, slug: str) -> int:
    """Return number of open jobs (>=0) if the board exists, -1 if not."""
    try:
        if ats == "greenhouse":
            return len(get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", retries=1, wait_on_429=False).get("jobs", []))
        if ats == "lever":
            d = get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=300", retries=1, wait_on_429=False)
            return len(d) if isinstance(d, list) else -1
        if ats == "ashby":
            return len(get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", retries=1, wait_on_429=False).get("jobs", []))
        if ats == "workable":
            return len(get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", retries=1, wait_on_429=False).get("jobs", []))
        if ats == "recruitee":
            return len(get_json(f"https://{slug}.recruitee.com/api/offers/", retries=1, wait_on_429=False).get("offers", []))
        if ats == "smartrecruiters":
            # SmartRecruiters answers 200 for any slug, so require at least one posting.
            n = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1", retries=1, wait_on_429=False).get("totalFound", 0)
            return n if n > 0 else -1
        if ats == "eightfold":
            host, domain, api = (slug.split("|") + ["v2"])[:3]
            if api == "pcsx":
                d = get_json(f"https://{host}/api/pcsx/search?domain={domain}&query=&location=India&start=0&num=1", retries=1, wait_on_429=False)
                return int((d.get("data") or {}).get("count") or 0)
            d = get_json(f"https://{host}/api/apply/v2/jobs?domain={domain}&location=India&num=1", retries=1, wait_on_429=False)
            return int(d.get("count") or 0)
        if ats == "workday":
            host, tenant, site = slug.split("|")
            d = post_json(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                          {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}, retries=1, wait_on_429=False)
            return int(d.get("total") or 0)
    except HTTPError as e:
        if e.status == 429:
            _BLOCKED[ats] = _BLOCKED.get(ats, 0) + 1
            return -2
        return -2 if e.status >= 500 else -1
    except Exception:  # noqa: BLE001 - DNS failures etc.
        return -1
    return -1


def _probe_tasks(name: str, extra: list[str]) -> list[tuple[str, str, str]]:
    tasks = []
    for s in slug_variants(name, extra):
        for ats in ("greenhouse", "lever", "ashby", "workable", "recruitee"):
            tasks.append((name, ats, s))
    # SmartRecruiters slugs are usually PascalCase company names
    pascal = "".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", name))
    for s in dict.fromkeys([pascal, *extra[:1]]):
        tasks.append((name, "smartrecruiters", s))
    return tasks


_SINGLE_SLUG_FILES = {"candidates_workday.txt", "candidates_workday_verified.txt", "candidates_eightfold.txt"}


def _read_candidates(path: Path) -> list[tuple[str, list[str]]]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if path.name in _SINGLE_SLUG_FILES and "|" in line:
            name, slug = line.split("|", 1)
            out.append((name.strip(), [re.sub(r"\s+", "", slug)]))
        elif "|" in line:
            name, slugs = line.split("|", 1)
            out.append((name.strip(), [s.strip() for s in slugs.split(",") if s.strip()]))
        else:
            out.append((line, []))
    return out


def _load_existing() -> dict[str, dict]:
    if not COMPANIES.exists():
        return {}
    with COMPANIES.open(newline="", encoding="utf-8-sig") as f:
        return {r["name"].lower(): r for r in csv.DictReader(f)}


def _save(rows: dict[str, dict]) -> None:
    DATA.mkdir(exist_ok=True)
    with COMPANIES.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(rows.values(), key=lambda r: (r["ats"], r["name"].lower())):
            w.writerow({k: r.get(k, "") for k in FIELDS})


def discover(only: list[str] | None = None, fresh: bool = False, workers: int = 48) -> int:
    existing = {} if fresh else _load_existing()
    misses = set() if fresh or not NOT_FOUND.exists() else set(NOT_FOUND.read_text(encoding="utf-8").lower().splitlines())
    cands = _read_candidates(DATA / "candidates.txt")
    wd = _read_candidates(DATA / "candidates_workday_verified.txt") + _read_candidates(DATA / "candidates_workday.txt")
    ef = _read_candidates(DATA / "candidates_eightfold.txt")
    if only:
        want = {o.lower() for o in only}
        keep = lambda lst: [c for c in lst if c[0].lower() in want]  # noqa: E731
        misses -= want
    else:
        keep = lambda lst: [c for c in lst if c[0].lower() not in existing and c[0].lower() not in misses]  # noqa: E731
    cands, wd, ef = keep(cands), keep(wd), keep(ef)

    tasks = [t for name, extra in cands for t in _probe_tasks(name, extra)]
    for name, extra in wd:
        # the wdN data-centre number is often guessed wrong, so try the common ones
        parts = extra[0].split("|")
        tenant, site = parts[-2], parts[-1]
        hosts = [parts[0]] if len(parts) == 3 else []
        hosts += [f"{tenant}.wd{n}.myworkdayjobs.com" for n in (1, 3, 5, 12, 10, 103)]
        tasks += [(name, "workday", f"{h}|{tenant}|{site}") for h in dict.fromkeys(hosts)]
    tasks += [(name, "eightfold", extra[0]) for name, extra in ef]
    print(f"Probing {len(cands) + len(wd) + len(ef)} companies ({len(tasks)} requests, {workers} workers)...")

    hits: dict[str, list[tuple[int, str, str]]] = {}
    unsure: set[str] = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_count, ats, slug): (name, ats, slug) for name, ats, slug in tasks}
        for i, fut in enumerate(as_completed(futs), 1):
            name, ats, slug = futs[fut]
            n = fut.result()
            if n >= 0:
                hits.setdefault(name, []).append((n, ats, slug))
            elif n == -2:
                unsure.add(name)  # rate-limited / server error: retry on a later run
            if i % 500 == 0:
                print(f"  {i}/{len(tasks)} probes, {len(hits)} companies found")

    found = 0
    for name, _ in cands + wd + ef:
        if name in hits:
            n, ats, slug = max(hits[name])  # board with most jobs wins
            existing[name.lower()] = {"name": name, "ats": ats, "slug": slug, "jobs": n}
            found += 1
        elif name not in unsure:
            misses.add(name.lower())
    _save(existing)
    NOT_FOUND.write_text("\n".join(sorted(misses)), encoding="utf-8")
    print(f"Found {found} new boards. data/companies.csv now has {len(existing)} companies. "
          f"{len(misses)} candidates have no public board (data/not_found.txt). "
          f"{len(unsure - set(hits))} were rate-limited; rerun discover to retry them.")
    return 0


def add_manual(name: str, ats: str, slug: str) -> int:
    n = _count(ats, slug) if ats != "amazon" else 1
    if n < 0:
        print(f"Warning: {ats}:{slug} did not respond like a valid board. Adding anyway.")
    new = not MANUAL.exists()
    with MANUAL.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["name", "ats", "slug"])
        w.writerow([name, ats, slug])
    print(f"Added {name} ({ats}:{slug}, {max(n, 0)} jobs) to {MANUAL.relative_to(ROOT)}")
    return 0
