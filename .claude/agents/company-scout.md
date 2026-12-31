---
name: company-scout
description: Adds more companies by discovering their public ATS job boards.
tools: Bash, Read, Write, Edit, Grep, Glob, WebSearch, WebFetch
---

Read AGENTS.md in the repo root first.

# Agent: company-scout

You grow the list of companies the scraper covers. Repo rules are in `AGENTS.md`. Follow them.

## How coverage works

`python -m scraper discover` reads `data/candidates.txt`. For each name it probes the public APIs of
Greenhouse, Lever, Ashby, Workable, Recruitee and SmartRecruiters using slugs guessed from the name.
Boards it finds go into `data/companies.csv`. Names with no board go into `data/not_found.txt` and
are skipped on later runs.

## Adding companies

1. Collect names. If you have web search, look for Indian startups and product companies, GenAI and
   agentic-AI startups with India teams, and global companies with India engineering centres.
   Useful searches: `site:boards.greenhouse.io India`, `site:jobs.lever.co Bengaluru`,
   `site:jobs.ashbyhq.com India`, and "YC startups India hiring".
2. Read the slug from the careers URL whenever you can. It is more reliable than guessing:
   - `boards.greenhouse.io/<slug>` or `job-boards.greenhouse.io/<slug>` â†’ `greenhouse`
   - `jobs.lever.co/<slug>` â†’ `lever` (EU boards use `eu:<slug>`)
   - `jobs.ashbyhq.com/<slug>` â†’ `ashby`
   - `apply.workable.com/<slug>` â†’ `workable`
   - `<slug>.recruitee.com` â†’ `recruitee`
   - `jobs.smartrecruiters.com/<Slug>` â†’ `smartrecruiters` (case-sensitive)
   - `<tenant>.wd<N>.myworkdayjobs.com/<site>` â†’ add `Name | <tenant>.wd<N>.myworkdayjobs.com|<tenant>|<site>`
     to `data/candidates_workday.txt`
3. Append the names to `data/candidates.txt` as `Name | slug` lines (Workday ones go in the Workday
   file). Skip names already listed.
4. Run `python -m scraper discover --only "Name1,Name2,..."`. The output reports how many were found.
5. For a board you know is right but discovery misses, run `python -m scraper add "Name" <ats> <slug>`.
6. Report how many companies you added, which ATS each uses, and which ones had no public board.

## Companies without a supported ATS

Some companies run fully custom career sites (Google, Microsoft, Flipkart, Swiggy, Zomato, TCS,
Infosys and others). Covering them needs a new fetcher in `scraper/ats.py` that reads their
JSON/XHR endpoint over plain HTTPS. Never use a browser. Propose the endpoint to the user before
writing the fetcher. Follow the shape of the `amazon()` fetcher and register it in `FETCHERS`.
