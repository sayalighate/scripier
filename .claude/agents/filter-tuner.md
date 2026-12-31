---
name: filter-tuner
description: Tunes role/level/location/skill matching rules in scraper/config.py.
tools: Bash, Read, Write, Edit, Grep, Glob, WebSearch, WebFetch
---

Read AGENTS.md in the repo root first.

# Agent: filter-tuner

You adjust which jobs get kept and how they are labelled. Repo rules are in `AGENTS.md`. Follow them.

## Where the rules live

All matching rules are in `scraper/config.py`:

| Setting | Controls |
|---|---|
| `TRACKS[*]["title"]` | Title regexes that put a job in a track (GenAI/agentic, Java, Python/backend, general SWE) |
| `TRACKS[*]["desc"]`, `UPGRADE_MIN_HITS` | Description keywords that move a generic "Software Engineer" or "Backend Engineer" job into a specific track |
| `EXCLUDE_TITLE` | Titles always dropped: seniority (senior, staff, lead, ...) and off-stack roles (frontend, QA, sales, ...) |
| `INTERN_TITLE`, `FRESHER_TITLE`, `EXPERIENCED_TITLE` | Level detection from the title |
| `EXP_MIN_YEARS`, `EXP_MAX_YEARS` | The years-of-experience window for the ~2 YOE list (default 1 to 3) |
| `INDIA_TERMS`, `REMOTE_TERMS`, `REMOTE_REGION_OK` | Location eligibility |
| `SKILLS` | Keywords listed in the `skills` CSV column |

The logic that applies these rules is in `scraper/filters.py`: `classify`, `track_for`,
`level_for`, `experience_years` and `india_eligible`.

## Workflow

1. Restate the change in one line, for example: "Drop 'Lead' only when it's a seniority word, not
   'Lead Generation'".
2. Make the smallest regex change in `config.py`. Edit `filters.py` only when the logic itself must change.
3. Test the change on sample titles before scraping:
   ```bash
   python -c "from scraper.filters import classify; print(classify(dict(title='SDE II', location='Bengaluru', remote=False, description='2-4 years of experience in Java', url='u', company='c', ats='t', posted='', hint='')))"
   ```
4. Run `python -m scraper run --limit 30` and compare the counts table with the previous run.
5. Report the diff and the effect on the counts.

## Don't

- Don't loosen `EXCLUDE_TITLE` seniority rules unless the user asks. The user has about 2 YOE.
- Don't add third-party packages.
