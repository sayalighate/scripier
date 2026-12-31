"""Location, track, level and skill classification."""
from __future__ import annotations

import re

from . import config


def _compile(patterns: list[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


_EXCLUDE = _compile(config.EXCLUDE_TITLE)
_TRACK_TITLE = {k: _compile(v["title"]) for k, v in config.TRACKS.items()}
_TRACK_DESC = {k: [re.compile(p, re.I) for p in v["desc"]] for k, v in config.TRACKS.items()}
_INTERN = _compile(config.INTERN_TITLE)
_FRESHER = _compile(config.FRESHER_TITLE)
_EXPER = _compile(config.EXPERIENCED_TITLE)
_INDIA = _compile(config.INDIA_TERMS)
_REMOTE = _compile(config.REMOTE_TERMS)
_REMOTE_OK = _compile(config.REMOTE_REGION_OK)
_PY_TITLE = re.compile(r"python|django|fast\s?api|flask", re.I)
_SKILLS = [(name, re.compile(p, re.I)) for name, p in config.SKILLS.items()]

# Countries/regions that, when named next to "remote", mean India is NOT eligible.
_OTHER_REGION = re.compile(
    r"\b(?:us|usa|u\.s\.|united\s+states|canada|uk|united\s+kingdom|europe|eu|emea|germany|france|spain|"
    r"netherlands|poland|ireland|portugal|brazil|mexico|latam|americas|north\s+america|australia|"
    r"new\s+zealand|singapore|japan|philippines|vietnam|indonesia|israel|uae|dubai|south\s+africa|"
    r"argentina|colombia|chile|romania|ukraine|serbia|italy|sweden|switzerland|est|pst|cet)\b", re.I)


# ------------------------------------------------------------------ title
def title_relevant(title: str) -> bool:
    """Cheap pre-check used before expensive detail requests."""
    if not title or _EXCLUDE.search(title):
        return False
    return any(rx.search(title) for rx in _TRACK_TITLE.values())


def track_for(title: str, desc: str) -> str | None:
    if _EXCLUDE.search(title):
        return None
    for key in config.TRACK_ORDER:
        if _TRACK_TITLE[key].search(title):
            if key == "python_backend" and not _PY_TITLE.search(title):
                upgrades = ["genai_agentic", "java"]  # plain "Backend Engineer": check the stack
            elif key == "software_engineer":
                upgrades = config.TRACK_ORDER[:-1]
            else:
                return key
            # generic title: upgrade if the description is clearly one stack
            best, hits = key, 0
            if key == "python_backend":
                hits = sum(len(rx.findall(desc)) for rx in _TRACK_DESC[key])
            for other in upgrades:
                n = sum(len(rx.findall(desc)) for rx in _TRACK_DESC[other])
                if n > hits:
                    best, hits = other, n
            return best if best != key and hits >= config.UPGRADE_MIN_HITS else key
    return None


# ------------------------------------------------------------------ location
def india_eligible(location: str, remote: bool, desc: str) -> tuple[bool, bool]:
    """Return (eligible, is_remote)."""
    loc = location or ""
    is_remote = remote or bool(_REMOTE.search(loc))
    if _INDIA.search(loc):
        return True, is_remote
    if is_remote:
        if _REMOTE_OK.search(loc) and not _OTHER_REGION.search(loc):
            return True, True
        if not loc.strip() or re.fullmatch(r"(?i)\s*(?:fully\s+)?remote\s*", loc):
            # bare "Remote": accept only if the description says India is fine
            head = desc[:4000]
            if re.search(r"(?i)\b(?:remote|work\s+from)\b[^.\n]{0,80}\bindia\b|\bindia\b[^.\n]{0,80}\bremote\b", head):
                return True, True
    return False, is_remote


# ------------------------------------------------------------------ experience
_NUM = r"(\d{1,2}(?:\.\d)?)"
_YEARS = re.compile(
    rf"(?:(?:minimum|min\.?|at\s+least|atleast|over)\s+(?:of\s+)?)?{_NUM}\s*(\+|plus)?\s*"
    rf"(?:(?:-|–|—|to)\s*{_NUM}\s*\+?\s*)?(?:years?|yrs?)\b", re.I)
_EXP_CONTEXT = re.compile(r"experience|exp\b|work(?:ing)?|industry|professional|hands[\s-]on|background|track\s+record", re.I)
_FRESH_TEXT = re.compile(
    r"\bfreshers?\b|\b0\s*(?:-|–|to)\s*[12]\s*(?:years?|yrs?)|\bno\s+(?:prior\s+)?experience\s+(?:is\s+)?required|"
    r"\brecent\s+graduates?\b|\bnew\s+grad(?:uate)?s?\b|\bgraduating\s+in\s+20\d\d|\b20(?:24|25|26|27)\s+(?:batch|pass[\s-]?outs?|graduates?)",
    re.I)
_WORDNUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
            "nine": "9", "ten": "10"}
_WORDNUM_RX = re.compile(r"\b(" + "|".join(_WORDNUM) + r")\b(?=\s*\+?\s*(?:\(\d+\)\s*)?(?:years?|yrs?))", re.I)


def experience_years(text: str) -> tuple[float | None, str]:
    """Return (required_min_years, matched_snippet). Uses the largest minimum found
    in an experience context, which approximates the *required* bar."""
    text = _WORDNUM_RX.sub(lambda m: _WORDNUM[m.group(1).lower()], text)
    best: float | None = None
    snippet = ""
    for m in _YEARS.finditer(text):
        lo = float(m.group(1))
        if lo > 25:
            continue
        window = text[max(0, m.start() - 60): m.end() + 60]
        if not _EXP_CONTEXT.search(window):
            continue
        if re.search(r"(?i)\b(?:founded|old|ago|anniversary|warranty|journey|since)\b", window):
            continue
        if best is None or lo > best:
            best, snippet = lo, m.group(0).strip()
    return best, snippet


def level_for(title: str, desc: str, hint: str = "") -> tuple[str | None, str]:
    """Return (level, experience_text). level None means 'too senior, drop'."""
    h = (hint or "").lower()
    if _INTERN.search(title) or "intern" in h or "apprentice" in h:
        return "intern", "Internship"
    years, snip = experience_years(desc)
    if _FRESHER.search(title) or "university" in h or "entry" in h or "graduate" in h:
        if years is not None and years > config.EXP_MAX_YEARS:
            return None, snip
        if years is not None and years >= config.EXP_MIN_YEARS:
            return "experienced", snip  # junior-sounding title but asks for 1-3 years
        return "fresher", snip or "Entry level"
    if years is not None:
        if years < config.EXP_MIN_YEARS:
            return "fresher", snip
        if years <= config.EXP_MAX_YEARS:
            return "experienced", snip
        return None, snip
    if _FRESH_TEXT.search(desc):
        return "fresher", "Freshers / new grads"
    if _EXPER.search(title) or "mid" in h or "associate" == h:
        return "experienced", "Level II"
    return "unclear", ""


# ------------------------------------------------------------------ skills
def skills_in(text: str) -> list[str]:
    found = [name for name, rx in _SKILLS if rx.search(text)]
    # drop the generic "Spring" when "Spring Boot" is present
    if "Spring Boot" in found and "Spring" in found:
        found.remove("Spring")
    return found


def classify(job: dict) -> dict | None:
    """Return a CSV row dict, or None when the job doesn't fit."""
    title, desc = job["title"], job["description"]
    track = track_for(title, desc)
    if not track:
        return None
    ok, is_remote = india_eligible(job["location"], job["remote"], desc)
    if not ok:
        return None
    level, exp = level_for(title, desc, job.get("hint", ""))
    if not level:
        return None
    return {
        "role": title,
        "company": job["company"],
        "skills": ", ".join(skills_in(f"{title}\n{desc}")),
        "job_url": job["url"],
        "track": config.TRACKS[track]["label"],
        "level": config.LEVELS[level],
        "experience": exp,
        "location": job["location"][:200],
        "remote": "yes" if is_remote else "no",
        "posted": job["posted"],
        "source": job["ats"],
        "_track": track,
        "_level": level,
    }
