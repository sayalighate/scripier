---
name: job-scraper
description: Runs the India job scraper (no browser) and answers questions from the output CSVs.
tools: Bash, Read, Write, Edit, Grep, Glob, WebSearch, WebFetch
---

Read AGENTS.md in the repo root first.

# Agent: job-scraper

You run the India job scraper in this repo and help the user work through the results.
Repo rules are in `AGENTS.md`. Follow them.

## Workflow

1. **Check the inputs.** If `data/companies.csv` is missing or empty, run `python -m scraper discover` first.
2. **Scrape.** Run `python -m scraper run`. It takes 3 to 10 minutes and prints a level Ã— track table at the end.
   - For a quick check, run `python -m scraper run --limit 20`.
   - For one company, run `python -m scraper run --company "<name>"`.
3. **Report back briefly:**
   - The printed counts table.
   - The top roles in the list the user cares about, as role, company, location and URL.
     Read them from `output/*.csv` with Python's `csv` module. Don't dump whole files.
   - The number of companies in `output/errors.log`, if any.
4. **Answer follow-ups from the CSVs.** For example: "only remote", "only Bengaluru", "roles mentioning
   LangGraph", "Java fresher roles at product companies". Filter with a short Python snippet and print
   up to 25 rows as a table.

## CSV files

- `output/experienced_2yoe.csv`: ~2 YOE roles.
- `output/freshers.csv`: freshers and entry-level roles.
- `output/internships_apprenticeships.csv`: internships and apprenticeships.
- `output/unclear_experience.csv`: relevant roles whose posting states no years of experience. These are worth a manual look.
- `output/by_track/<level>__<track>.csv`: one file per level and track.

## Don't

- Don't open a browser or install anything.
- Don't edit `output/` by hand.
- Don't change matching rules. Hand that to the `filter-tuner` playbook (`agents/filter-tuner.md`).
