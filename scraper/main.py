"""Scrape every company in data/companies.csv and write filtered CSVs to output/."""
from __future__ import annotations

import csv
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import config
from .ats import FETCHERS
from .filters import classify, title_relevant

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "output"
COLUMNS = ["role", "company", "skills", "job_url", "track", "level", "experience", "location", "remote", "posted", "source"]
LEVEL_FILES = {
    "experienced": "experienced_2yoe.csv",
    "fresher": "freshers.csv",
    "intern": "internships_apprenticeships.csv",
    "unclear": "unclear_experience.csv",
}


def load_companies() -> list[dict]:
    rows: list[dict] = []
    # companies.csv (discovered), companies_manual.csv, and companies_<source>.csv from plugins
    for p in sorted(DATA.glob("companies*.csv")):
        with p.open(newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("ats") and r.get("slug") and not r["name"].startswith("#"):
                    rows.append({"name": r["name"].strip(), "ats": r["ats"].strip(), "slug": r["slug"].strip()})
    seen, uniq = set(), []
    for r in rows:
        key = (r["ats"], r["slug"].lower())
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    return uniq


_LIMITS = {ats: threading.Semaphore(n) for ats, n in config.ATS_CONCURRENCY.items()}


def _scrape_one(c: dict) -> tuple[dict, list[dict], str | None]:
    sem = _LIMITS.get(c["ats"])
    try:
        if sem:
            with sem:
                jobs = FETCHERS[c["ats"]](c["name"], c["slug"], title_relevant)
        else:
            jobs = FETCHERS[c["ats"]](c["name"], c["slug"], title_relevant)
        return c, jobs, None
    except Exception as e:  # noqa: BLE001
        return c, [], f"{type(e).__name__}: {e}"


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig so Excel opens it with the right encoding
    try:
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    except PermissionError:
        print(f"  warning: {path.name} is open in another program (Excel?); skipped writing it")


def append_csv(path: Path, rows: list[dict]) -> None:
    try:
        with path.open("a", newline="", encoding="utf-8-sig") as f:
            csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore").writerows(rows)
    except PermissionError:
        pass  # file is open in Excel; the full files are still written at the end


def write_outputs(rows: list[dict], errors: list[str]) -> list[dict]:
    """Dedupe rows and (re)write every output CSV. Returns the deduped rows."""
    by_url: dict[str, dict] = {}
    for r in rows:  # some companies list the same job twice
        by_url.setdefault(r["job_url"] or f"{r['company']}|{r['role']}|{r['location']}", r)
    rows = sorted(by_url.values(), key=lambda r: (r["_track"], r["company"].lower(), r["role"].lower()))
    for level, fname in LEVEL_FILES.items():
        lvl_rows = [r for r in rows if r["_level"] == level]
        write_csv(OUT / fname, lvl_rows)
        for track in config.TRACK_ORDER:
            write_csv(OUT / "by_track" / f"{level}__{track}.csv", [r for r in lvl_rows if r["_track"] == track])
    write_csv(OUT / "all_matches.csv", rows)
    (OUT / "errors.log").write_text("\n".join(errors), encoding="utf-8")
    return rows


def _load_previous(skip_companies: set[str]) -> list[dict]:
    """Rows from the last all_matches.csv, minus companies being re-scraped now."""
    path = OUT / "all_matches.csv"
    if not path.exists():
        return []
    track_of = {v["label"]: k for k, v in config.TRACKS.items()}
    level_of = {v: k for k, v in config.LEVELS.items()}
    out = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["company"] in skip_companies or r["track"] not in track_of or r["level"] not in level_of:
                continue
            r["_track"], r["_level"] = track_of[r["track"]], level_of[r["level"]]
            out.append(r)
    return out


def run(only_ats: set[str] | None = None, only_company: str | None = None, limit: int | None = None,
        merge: bool | None = None) -> int:
    companies = load_companies()
    if only_ats:
        companies = [c for c in companies if c["ats"] in only_ats]
    if only_company:
        companies = [c for c in companies if only_company.lower() in c["name"].lower()]
    if limit:
        companies = companies[:limit]
    if not companies:
        print("No companies to scrape. Run `python -m scraper discover` first.", file=sys.stderr)
        return 1

    print(f"Scraping {len(companies)} companies with {config.WORKERS} workers...")
    t0 = time.time()
    rows: list[dict] = []
    errors: list[str] = []
    total_jobs = 0
    live = OUT / "live_matches.csv"   # appended after every company, so results survive a crash/stop
    OUT.mkdir(exist_ok=True)
    write_csv(live, [])
    with ThreadPoolExecutor(max_workers=config.WORKERS) as pool:
        futs = [pool.submit(_scrape_one, c) for c in companies]
        for i, fut in enumerate(as_completed(futs), 1):
            c, jobs, err = fut.result()
            if err:
                errors.append(f"{c['name']} [{c['ats']}:{c['slug']}] {err}")
            total_jobs += len(jobs)
            kept = [r for r in (classify(j) for j in jobs) if r]
            rows += kept
            if kept:
                append_csv(live, kept)
            if kept or i % 25 == 0:
                print(f"  [{i}/{len(companies)}] {c['name']}: {len(jobs)} jobs, {len(kept)} matched")
            if i % config.SAVE_EVERY == 0:
                write_outputs(rows, errors)  # refresh the per-level CSVs mid-run

    if merge is None:
        merge = bool(only_ats or only_company or limit)  # partial run: keep everyone else's results
    if merge:
        prev = _load_previous({c["name"] for c in companies})
        print(f"Merging with {len(prev)} rows kept from the previous run (use --replace to overwrite).")
        rows = prev + rows
    rows = write_outputs(rows, errors)

    print(f"\nDone in {time.time() - t0:.0f}s. Scanned {total_jobs} jobs, kept {len(rows)}.")
    print(f"{'level':<14}" + "".join(f"{t:>20}" for t in config.TRACK_ORDER) + f"{'total':>8}")
    for level, fname in LEVEL_FILES.items():
        counts = [sum(1 for r in rows if r["_level"] == level and r["_track"] == t) for t in config.TRACK_ORDER]
        print(f"{level:<14}" + "".join(f"{n:>20}" for n in counts) + f"{sum(counts):>8}   -> output/{fname}")
    if errors:
        print(f"{len(errors)} companies failed; see output/errors.log")
    return 0
