"""CLI entry point.

    python -m scraper run                      # scrape all companies -> output/*.csv
    python -m scraper run --ats greenhouse     # only some ATS types (comma separated)
    python -m scraper run --company razorpay   # only companies whose name contains this (merged into outputs)
    python -m scraper discover                 # find ATS slugs for data/candidates.txt
    python -m scraper discover --only "Zeta,CRED"
    python -m scraper add "Company Name" lever companyslug
"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    # show progress live even when output is piped (e.g. by an AI CLI)
    sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(prog="python -m scraper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="scrape companies and write CSVs")
    r.add_argument("--ats", help="comma-separated ATS filter, e.g. greenhouse,lever")
    r.add_argument("--company", help="substring filter on company name")
    r.add_argument("--limit", type=int, help="only the first N companies (quick test)")
    r.add_argument("--replace", action="store_true", help="with filters: overwrite outputs instead of merging")

    d = sub.add_parser("discover", help="probe ATS APIs to find company slugs")
    d.add_argument("--only", help="comma-separated candidate names to (re)probe")
    d.add_argument("--fresh", action="store_true", help="ignore existing data/companies.csv and re-probe all")

    a = sub.add_parser("add", help="add a company manually to data/companies_manual.csv")
    a.add_argument("name")
    a.add_argument("ats", help="fetcher name, e.g. greenhouse, lever, ashby, workday, eightfold, or a plugin source")
    a.add_argument("slug")

    args = ap.parse_args(argv)
    if args.cmd == "run":
        from .main import run
        ats = set(args.ats.split(",")) if args.ats else None
        return run(ats, args.company, args.limit, False if args.replace else None)
    if args.cmd == "discover":
        from .discover import discover
        only = [x.strip() for x in args.only.split(",")] if args.only else None
        return discover(only, args.fresh)
    if args.cmd == "add":
        from .discover import add_manual
        return add_manual(args.name, args.ats, args.slug)
    return 2


if __name__ == "__main__":
    sys.exit(main())
