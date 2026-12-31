# India Job Scraper: agent instructions

This file is read automatically by AI coding CLIs (Codex, Kiro, Copilot CLI, Cursor, Amp, and
others). Claude Code reads it through `CLAUDE.md`, and Gemini CLI reads it through `GEMINI.md`.

## What this repo does

It pulls open roles from company career sites through their **public ATS JSON APIs**
(Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Workday, Eightfold, Amazon). It keeps only
roles that are **in India or remote-from-India** and writes them to CSV.

It **never opens a browser**. Everything is plain HTTPS using only the Python standard library.
There is nothing to install, so do not add dependencies.

The target profile is Python, GenAI, agentic AI, backend and Java roles, at two levels:
- **~2 years of experience**: required minimum of 1 to 3 years, or "II"-level titles.
- **Freshers, interns and apprentices.**

## Commands (Python 3.9+, no setup)

```bash
python -m scraper run                       # scrape everything -> output/*.csv   (can take 30-120 min)
python -m scraper run --limit 20            # quick smoke test
python -m scraper run --company razorpay    # one company (substring match)
python -m scraper run --ats greenhouse,lever
python -m scraper discover                  # find ATS boards for new names in data/candidates.txt
python -m scraper discover --only "Zeta,CRED"   # re-probe specific names
python -m scraper add "Acme" greenhouse acme    # add a known board by hand
```

Wrappers: `./run.ps1` (Windows) and `./run.sh` (macOS/Linux) run `discover` then `run`.

## Output (`output/`)

| File | Contents |
|---|---|
| `experienced_2yoe.csv` | Roles that need about 2 YOE |
| `freshers.csv` | Fresher, entry-level, graduate, trainee, "SDE I" roles |
| `internships_apprenticeships.csv` | Internships and apprenticeships |
| `unclear_experience.csv` | Relevant roles whose posting doesn't state experience |
| `by_track/<level>__<track>.csv` | The same rows split per track: `genai_agentic`, `java`, `python_backend`, `software_engineer` |
| `all_matches.csv` | Everything above in one file |
| `live_matches.csv` | Rows appended as each company finishes, so you can watch progress or keep partial results if a run stops. The files above are also rewritten every 20 companies |
| `errors.log` | Companies whose API failed on this run |

The columns are `role, company, skills, job_url, track, level, experience, location, remote, posted, source`.
`skills` holds the stack keywords found in the posting.

## Layout

```
scraper/config.py     <- ALL matching rules: tracks, excluded titles, levels, skills, cities. Tune here.
scraper/filters.py    location / track / level / skill classification
scraper/ats.py        one fetcher per ATS -> normalized job dict
scraper/discover.py   probes ATS APIs to map company names -> (ats, slug)
scraper/main.py       orchestration + CSV writing
data/candidates.txt          company names to probe (append freely)
data/candidates_workday.txt  Workday tenants: Name | host|tenant|site
data/candidates_eightfold.txt Eightfold sites: Name | host|domain|pcsx-or-v2
data/companies.csv           discovered boards (generated; safe to edit)
data/companies_manual.csv    hand-added boards (never overwritten)
data/not_found.txt           names with no public board (skipped by discover)
agents/*.md                  role playbooks for the agents below
```

## Agents

Each agent is a playbook in `agents/`. Pick one by what the user asks:

| Agent | Use when the user says | Playbook |
|---|---|---|
| `job-scraper` | "find jobs", "run the scraper", "what's new", "show fresher roles at X" | `agents/job-scraper.md` |
| `company-scout` | "add more companies", "why is X missing", "find startups hiring GenAI" | `agents/company-scout.md` |
| `filter-tuner` | "too many senior roles", "add Go/Rust", "include Kolkata", "wrong level for X" | `agents/filter-tuner.md` |

If your CLI has no agent switching, read the matching playbook and follow it.

## Rules for any agent working here

1. Use only the Python standard library. No Selenium, Playwright or browser automation, and no
   `pip install`.
2. Don't scrape LinkedIn, Naukri, Indeed, Glassdoor or Wellfound. Their terms forbid it. Use
   company ATS endpoints only.
3. Keep request volume polite. Use the configured worker counts and don't remove retry backoff.
4. Don't hand-edit files in `output/`. They are regenerated on every run.
5. After changing `config.py` or `filters.py`, run `python -m scraper run --limit 30` and report
   how the counts moved.
6. To add a company, append it to `data/candidates.txt` and run `discover --only "<Name>"`. Don't
   guess slugs straight into `companies.csv`.
