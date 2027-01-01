"""Collect public job listings and generate a local shortlist."""

import argparse
import discovery
import search_insights
from discovery import counts as audit
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
import time
from threading import Lock
from urllib.error import HTTPError
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


from local_data import read_json, saved_cards
from incremental import ListingCache

ROOT = Path(__file__).resolve().parent
NEW_MATCH_TARGET = 10
ENDPOINTS = {
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{}?details=true",
    "breezy": "https://{}.breezy.hr/json",
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{}/postings",
}
INDIA = r"\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|chennai|gurugram|gurgaon|noida|delhi|kolkata|kochi|ahmedabad)\b"
OFFICE_CITIES = r"\b(?:bengaluru|bangalore|hyderabad|blr|hyd)\b"
ROLE = r"\b(?:software[- ](?:development[- ])?(?:engineer|developer)|sde|swe|ai/ml engineer|backend|back.end|full.stack|java developer|python developer|(?:machine learning|ml|ai|genai|applied ai|nlp|data) (?:engineer|developer)|computer vision engineer)\b"
SENIOR = r"\b(?:senior|sr\.?|staff|principal|lead|manager|director|architect|iii|iv|(?:engineer|sde)\s*[- ]?[34])\b"
YEARS = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(\+)?(?:\s*(years?|yrs?|months?|mos?)?\s*"
    r"(?:[-–—]|to)\s*(\d+(?:\.\d+)?)\s*(\+)?)?\s*(years?|yrs?|yoe|months?|mos?)\b", re.I)


DEFAULT_TITLES = ROLE, SENIOR


def title_patterns(profile):
    def pattern(key, default):
        value = profile.get(key, default)
        if isinstance(value, list) and all(isinstance(s, str) for s in value):
            value = "|".join(f"(?:{s})" for s in value)
        if not isinstance(value, str) or not value:
            raise ValueError(f"Invalid {key}")
        re.compile(value, re.I)
        return value
    return pattern("target_titles", DEFAULT_TITLES[0]), pattern("exclude_titles", DEFAULT_TITLES[1])


def experience_limits(text):
    text = re.sub(r"\((\d+)\)(?=\s*(?:years?|yrs?)\b)",r"\1",text,flags=re.I)
    for n,word in enumerate("zero one two three four five six seven eight nine ten".split()):
        text = re.sub(r"\b"+word+r"(?=\s+years?\b)",str(n),text,flags=re.I)
    text = re.sub(r"\btwo(?=\s+years?\b)", "2", text, flags=re.I)
    text = re.sub(r"\byear\(s\)", "years", text, flags=re.I)
    for match in YEARS.finditer(text):
        low, plus, unit, high, high_plus, end_unit = match.groups()
        low = float(low) / (12 if (unit or end_unit).lower().startswith("m") else 1)
        high = float(high) / (12 if end_unit.lower().startswith("m") else 1) if high else None
        before = text[max(0, match.start()-65):match.start()]
        if re.search(r"\b(?:graduated|graduation|founded|established)\b[^\d.!?]{0,35}$", before, re.I):
            continue
        context = text[match.end():match.end()+65]
        if not (not context.strip(" .") or high or plus or high_plus or re.search(r"yoe", match[0], re.I)
                or re.match(r"['’]?\s*(?:of\s+)?(?:[\w-]+\s+){0,3}(?:experience|exp|yoe|working|building|developing|required)\b", context, re.I)
                or re.search(r"(?:experience|minimum|at least|exp|requires?|must have)\s*(?:of)?\s*[:=-]?\s*$", before, re.I)):
            continue
        if re.search(r"(?:up to|at most|maximum(?: of)?)\s*$", text[max(0,match.start()-20):match.start()], re.I):
            high, low = high or low, "0"
        yield float(low), max(float(low), float(high or low)), bool(plus or high_plus)


def required_text(text):
    # Only skip explicitly marked optional sections. Resume at mandatory headings,
    # including headings after HTML has been flattened into a single line.
    optional = r"\b(?:nice[- ]to[- ]have|preferred qualifications|bonus points)\b"
    mandatory = (r"\b(?:minimum (?:qualifications|requirements)|required (?:qualifications|skills|experience)"
                 r"|must[- ]haves?|basic qualifications|what you need|requirements(?=\s*:)|mandatory)\b")
    parts = re.split(f"({optional}|{mandatory})", text, flags=re.I)
    keep = [parts[0]]
    for heading, body in zip(parts[1::2], parts[2::2]):
        if re.fullmatch(optional, heading, re.I):
            # A sentence mentioning preferences is not a section heading.
            if re.match(r"\s+(?:are|is|will|would)\b", body, re.I):
                keep.append(body)
                continue
            hard = re.search(r"\b(?:required|must have|at least|minimum|mandatory)\b", body, re.I)
            if not hard:
                continue
        keep.append(heading + body)
    def optional_clause(clause):
        clean = re.sub(r"\bnot\s+required\b", "", clause, flags=re.I)
        return (re.search(r"\b(?:preferred|nice[- ]to[- ]have|bonus|not required)\b", clause, re.I)
                and not re.search(r"\b(?:required|requires?|must|minimum|mandatory|at least)\b", clean, re.I))
    return " ".join(s for s in re.split(r"(?<=[.!?;])\s+|\n+", " ".join(keep)) if not optional_clause(s))


def experience_fits(text, profile):
    actual = profile.get("professional_years", 1)
    for group in re.finditer(r"\b(\d+\+?\s*\[[\d+ /]+\])\s*years?\b",text,re.I):
        if min(map(int,re.findall(r"\d+",group[1]))) > actual:
            return False
    # A mandatory item can share a flattened paragraph with a preferred skill.
    for match in re.finditer(r"\b(\d+)\s*\+\s*(?:years?|yrs?)\s+(?:of\s+)?(?:[\w-]+\s+){0,5}experience\b", text,re.I):
        if int(match[1]) > actual and not re.search(r"preferred|optional|bonus|nice.to.have",text[max(0,match.start()-35):match.end()+25],re.I):
            return False
    cap = profile["max_years"]
    for low, high, _ in experience_limits(required_text(text)):
        if low > actual or high > cap:
            return False
    return True


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


@dataclass
class Job:
    company: str
    title: str
    location: str
    description: str
    url: str
    published: datetime | None
    remote: bool
    reason: str = "Pending"
    source: str = ""
    semantic: float = 0


def normalize(source, company, row):
    if source == "workable":
        title, url = row["title"], row["application_url"]
        places = [place for place in row.get("locations") or [] if not place.get("hidden")]
        if not row.get("locations"):
            places = [row]
        location = "; ".join(", ".join(filter(None, (place.get("city"), place.get("country"))))
                             for place in places)
        description = row["description"]
        published = row.get("published_on")
        remote = row.get("telecommuting") is True
    elif source == "breezy":
        title, url = row["name"], row["url"].rstrip("/") + "/apply"
        geo = row["location"]
        location = ", ".join(filter(None, (geo.get("city"), (geo.get("country") or {}).get("name"))))
        remote = geo.get("is_remote") is True
        description, published = row["description"], row.get("published_date")
    elif source == "greenhouse":
        title = row["title"]
        location = (row.get("location") or {}).get("name")
        description, url = row.get("content"), row.get("absolute_url")
        published = row.get("first_published")
        remote = False
    elif source == "lever":
        title = row["text"]
        categories = row.get("categories") or {}
        location = ", ".join(categories.get("allLocations") or [categories.get("location") or ""])
        sections = [row.get("descriptionPlain") or row.get("description")]
        for item in row.get("lists") or []:
            sections.extend((item.get("text"), item.get("content")))
        sections.append(row.get("additionalPlain") or row.get("additional"))
        description = "\n".join(section for section in sections if section)
        url, published = row.get("applyUrl") or row.get("hostedUrl"), None
        remote = row.get("workplaceType") == "remote"
    elif source == "smartrecruiters":
        title = row["name"]
        geo = row["location"]
        remote = geo.get("remote") is True
        location = ", ".join(filter(None, [geo.get("city"), "India"]))
        sections = row.get("jobAd", {}).get("sections", {})
        description = "\n".join(sections.get(key, {}).get("text", "")
                                for key in ("jobDescription", "qualifications"))
        url, published = row.get("postingUrl"), row.get("releasedDate")
    else:
        title, location = row["title"], row.get("location")
        locations = [location or ""]
        locations.extend(entry.get("location") or "" for entry in row.get("secondaryLocations") or [])
        location = ", ".join(filter(None, locations))
        description = row.get("descriptionPlain") or row.get("descriptionHtml")
        url, published = row.get("applyUrl") or row.get("jobUrl"), row.get("publishedAt")
        remote = row.get("workplaceType") == "Remote" or row.get("isRemote") is True
    if not url or urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
        raise ValueError("Posting has no usable HTTPS application link")
    parser = PlainText()
    parser.feed(unescape(description or ""))
    date = None
    if published:
        try:
            date = datetime.fromisoformat(published)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return Job(company, title, location or "Unknown", " ".join(parser.parts), url, date, remote)


def fetch_board_json(url):
    request = Request(url, headers={"User-Agent": "PersonalJobSearch/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


_workable_lock = Lock()
_workable_next = 0.0


def workable_feed(url):
    global _workable_next
    with _workable_lock:
        for attempt in range(2):
            wait = _workable_next - time.monotonic()
            if wait > 20:
                raise OSError("Workable rate limit active. Try again later.")
            if wait > 0:
                time.sleep(wait)
            _workable_next = time.monotonic() + 3
            try:
                return fetch_board_json(url)
            except HTTPError as error:
                if error.code != 429:
                    raise
                retry = error.headers.get("Retry-After", "")
                delay = int(retry) if retry.isdigit() else 60
                _workable_next = time.monotonic() + max(10, delay)
                if attempt or delay > 20:
                    raise OSError("Workable temporarily rate-limited this feed. Results incomplete.") from error


def candidate_title(title):
    # Fetch details before deciding whether a nonstandard title fits.
    level = re.sub(r"\bmember of technical staff\b", "mts", title, flags=re.I)
    return not re.search(SENIOR, level, re.I) and any(
        re.search(pattern, title, re.I) for pattern in
        (ROLE, discovery.ENGINEERING_TITLE, discovery.MODEL_TITLE))


def plausible_location(job):
    location = job.location.strip()
    if re.search(OFFICE_CITIES, location, re.I) or location.lower() in ("india", "unknown", ""):
        return True
    remote = job.remote or re.search(r"\b(remote|home[- ]based|work from home)\b", location, re.I)
    return bool(remote and (re.search(INDIA + r"|\b(worldwide|global|anywhere|apac|asia.pacific|asia)\b", location, re.I)
                            or re.fullmatch(r"remote|home[- ]based|work from home", location, re.I)))


def screen(job, earliest, cache):
    cache.count("Index rows")
    level = re.sub(r"\bmember of technical staff\b", "mts", job.title, flags=re.I)
    if canonical_url(job.url) in cache.excluded:
        reason = "Previously excluded"
    elif job.published and earliest and job.published < earliest:
        reason = "Expired by age"
    elif re.search(SENIOR, level, re.I) or re.search(r"\bintern(?:ship)?\b", job.title, re.I):
        reason = "Level or internship"
    elif not candidate_title(job.title) and not re.search(r"\b(engineer|developer|programmer|mts|scientist)\b", job.title, re.I):
        reason = "Unrelated title"
    elif not plausible_location(job):
        reason = "Outside locations"
    else:
        return True
    cache.count(reason)
    return False


def smartrecruiters_jobs(url, company, earliest, cache=None):
    jobs, skipped, offset = [], 0, 0
    while True:
        page = fetch_board_json(f"{url}?country=in&limit=100&offset={offset}")
        rows = page["content"]
        for row in rows:
            title, geo = row["name"], row["location"]
            if not cache and not candidate_title(title):
                continue
            if geo.get("remote") is not True and geo.get("city") and not re.search(OFFICE_CITIES, geo["city"], re.I):
                continue
            try:
                published = row.get("releasedDate")
                if published and datetime.fromisoformat(published) < earliest:
                    continue
                endpoint = f"{url}/{row['id']}"
                if cache:
                    preview = normalize("smartrecruiters", company, dict(row, postingUrl=row.get("postingUrl") or endpoint))
                    if not screen(preview, earliest, cache):
                        continue
                def fetch():
                    result = fetch_board_json(endpoint)
                    normalize("smartrecruiters", company, row | result)
                    return result
                detail = cache.load(endpoint, row, fetch) if cache else fetch()
                jobs.append(normalize("smartrecruiters", company, row | detail))
            except (OSError, KeyError, TypeError, ValueError, AttributeError):
                skipped += 1
        offset += len(rows)
        if not rows or offset >= page["totalFound"]:
            return jobs, skipped


def collect(board, earliest, cache=None):
    source, slug, company = board
    if source == "wellfound":
        from wellfound import collect_public
        return collect_public(Job, earliest, ROLE, SENIOR, OFFICE_CITIES,
                              read_json(ROOT / "data/profile.json"), cache)
    if source == "weekday":
        from weekday_jobs import search
        return search(ROOT / "data", normalize, excluded=cache.excluded if cache else ())
    url = ENDPOINTS[source].format(slug)
    if source == "smartrecruiters":
        return smartrecruiters_jobs(url, company, earliest, cache)
    if cache and source == "greenhouse":
        url = url.split("?")[0]
    payload = workable_feed(url) if source == "workable" else fetch_board_json(url)
    rows = payload if source in ("lever", "breezy") else payload["jobs"]
    jobs = []
    skipped = 0
    seen = set()
    for row in rows:
        if source == "ashby" and row.get("isListed") is False:
            continue
        try:
            if cache:
                header = {k:v for k,v in row.items() if k not in (
                    "content", "descriptionPlain", "descriptionHtml", "additionalPlain", "additional", "lists")}
                header["description"] = ""
                preview = normalize(source, company, header)
                if not screen(preview, earliest, cache):
                    continue
                key = source + ":" + slug + ":" + canonical_url(preview.url)
                if key in seen:
                    cache.count("Duplicate URLs")
                    continue
                if source == "greenhouse":
                    def fetch_description():
                        detail = fetch_board_json(f"{url}/{int(row['id'])}")
                        if detail.get("id") != row["id"] or not detail.get("content"):
                            raise ValueError("Invalid job detail")
                        return normalize(source, company, row | detail).description
                    preview.description = cache.load(key, row, fetch_description)
                elif source != "breezy":
                    if source == "workable" and not row.get("description"):
                        raise ValueError("Missing posting details")
                    preview.description = cache.load(key, row, lambda: normalize(source, company, row).description, bulk=True)
                if source != "breezy":
                    jobs.append(preview)
                    seen.add(key)
                    continue
            if source == "breezy":
                if not candidate_title(row["name"]):
                    continue
                if not row["url"].startswith(f"https://{slug}.breezy.hr/p/"):
                    raise ValueError("Unexpected posting URL")
                def fetch_breezy():
                    with urlopen(row["url"], timeout=12) as response:
                        html = response.read().decode("utf-8")
                    for block in re.findall(r'<script[^>]*ld[+]json[^>]*>(.*?)</script>', html, re.S | re.I):
                        posting = json.loads(block)
                        if isinstance(posting, dict) and posting.get("@type") == "JobPosting":
                            return posting["description"]
                row = dict(row, description=cache.load(key, row, fetch_breezy) if cache else fetch_breezy())
            if source in ("workable", "breezy") and not row.get("description"):
                raise ValueError("Missing posting details")
            jobs.append(normalize(source, company, row))
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            skipped += 1
    return jobs, skipped


def canonical_url(url):
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query)
             if not key.startswith("utm_") and key not in {"gh_src", "lever-source"}]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"),
                       urlencode(sorted(query)), ""))


def unavailable_urls(data):
    return {canonical_url(url) for name in ("unavailable_urls.json", "dismissed_urls.json")
            for url in read_json(data / name, [])}


def applied_urls(data):
    path = data / "applied_urls.json"
    return {canonical_url(url) for url in read_json(path, [])}


def rank(job, profile, now, max_age, *, include_review=False):
    from availability import direct_destination
    if not direct_destination(job.url, job.url):
        job.reason = "Unsupported link"
        audit[job.reason] += 1
        return None
    if re.search(r"\bhevo\b", job.company, re.I):
        job.reason = "Excluded employer"
        audit[job.reason] += 1
        return None
    role, senior = title_patterns(profile)
    level_title = re.sub(r"\bmember of technical staff\b", "mts", job.title, flags=re.I)
    if re.search(senior, level_title, re.I):
        job.reason = "Seniority"
        audit[job.reason] += 1
        return None
    if not (re.search(role, job.title, re.I) or job.semantic
            or discovery.engineering(job.title, job.description)):
        job.reason = "Role mismatch"
        audit[job.reason] += 1
        return None
    if re.search(r"\b(?:intern|internship)\b", job.title, re.I):
        job.reason = "Internship"
        audit[job.reason] += 1
        return None
    location = job.location
    if not job.remote and location.strip().lower() == "india":
        # Only use an explicit location field, never an employer's office list in prose.
        field = re.search(r"(?im)^[ \t]*(?:job |work )?locations?[ \t]*:[ \t]*([^\n.;]{1,160})", job.description)
        if field:
            cities = [city.strip() for city in re.split(r"[,/|]", field[1])
                      if re.fullmatch(OFFICE_CITIES, city.strip(), re.I)]
            if cities:
                location = job.location = ", ".join(cities) + ", India"
    office_required = re.search(r"\b(?:hybrid|on.site|in.office)\b", location, re.I)
    remote = not office_required and (job.remote or bool(re.search(r"\b(?:remote|home[- ]based|work from home)\b", location, re.I)))
    india = bool(re.search(INDIA, location, re.I))
    global_remote = bool(re.search(r"\b(?:worldwide|global|anywhere)\b", location, re.I))
    regional_remote = bool(re.search(r"\b(?:apac|asia.pacific|asia)\b", location, re.I))
    if remote and re.search(
            r"\b(?:u\.?s\.?a?\.? citizenship (?:is )?required|must be (?:an? )?(?:u\.?s\.? citizen|based in (?:the )?(?:us\b|united states|canada|uk\b))|(?:us|usa|united states|canada|uk)[ -]only)\b",
            job.description, re.I):
        job.reason = "Location"
        audit[job.reason] += 1
        return None
    if not remote and re.search(OFFICE_CITIES, location, re.I):
        location_score = 10
        eligibility = "Bengaluru or Hyderabad listed. Confirm office and work authorization requirements."
    elif remote and india:
        location_score = 10
        eligibility = "Remote with India location listed. Confirm work authorization requirements."
    elif remote and (global_remote or regional_remote or re.fullmatch(r"remote|home[- ]based|work from home|unknown", location.strip(), re.I)):
        location_score = 6
        eligibility = "Remote. Confirm that the employer can hire in India."
    else:
        job.reason = "Location"
        audit[job.reason] += 1
        return None
    requirements = required_text(job.description)
    years = [low for low, _, _ in experience_limits(requirements)]
    if not experience_fits(job.title + " " + job.description, profile):
        job.reason = "Experience"
        audit[job.reason] += 1
        return None
    early_career = bool(years or re.search(r"\b(?:junior|associate|graduate|entry.level|early[- ]careers?|(?:engineer|sde|swe)\s*(?:-\s*)?(?:i|1))\b", job.title, re.I))
    if not include_review and not early_career and not re.search(r"freshers?|new grad|entry.level|early[- ]careers? (?:role|position|opportunity)", requirements, re.I):
        job.reason = "Early career unclear"
        audit[job.reason] += 1
        return None
    age = (now - job.published).total_seconds() / 86400 if job.published else None
    if age is not None and age > max_age:
        job.reason = "Too old"
        audit[job.reason] += 1
        return None
    content = f"{job.title} {job.description}"
    aliases = {"rest": r"REST(?:ful)?", "llm": r"LLMs?|large language models?",
               "microservices": r"micro[- ]?services?", "postgresql": r"Postgres(?:QL)?",
               "ci/cd": r"CI\s*[/\-]\s*CD", "spring boot": r"Spring[- ]?Boot"}
    matched = [skill for skill in profile["skills"]
               if re.search(r"(?<!\w)(?:" + aliases.get(skill.lower(), re.escape(skill)) + r")(?!\w)", content, re.I)]
    if "Spring Boot" in matched and "Spring" in matched:
        matched.remove("Spring")
    if "GCP" in matched and "Google Cloud" in matched:
        matched.remove("Google Cloud")
    if not matched:
        job.reason = "No matching skills"
        audit[job.reason] += 1
        return None
    score = (
        min(35, len(matched) * 7) + (25 if early_career else 12)
        + 20 + location_score + (5 if re.search(r"bachelor|computer science", requirements, re.I) else 0)
        + (5 if age is not None and age <= 3 else 2 if age is not None else 0)
    )
    if years:
        experience = f"Detected experience minimum: {max(years):g} year(s). Check the posting."
    elif early_career:
        experience = "Early-career title. Experience requirement unclear."
    else:
        experience = "Experience requirement unclear."
    cohort = re.search(r"\b20\d{2}(?:\s*(?:and|or|/|,)\s*20\d{2})?\s+graduates?\b", job.description, re.I)
    if cohort:
        eligibility += f" Confirm graduation requirement ({cohort[0]})."
    if urlsplit(job.url).hostname == "wellfound.com":
        eligibility += " Wellfound listing only. Application form unverified, sign-in may be required."
    return score, matched, eligibility, experience


def published_within_day(job, now):
    return job.published is not None and 0 <= (now - job.published).total_seconds() <= 86_400


def location_hint(job):
    office_hint = re.search(r"(?im)\b(?:office location|work location|job location|office address|location)\s*:\s*([^.;\n|]{2,100})", job.description)
    return office_hint[1].strip() if office_hint else ""


def report(path, matches, failures, count, total_boards, successful_boards, now, today_only, new_urls):
    messages = "".join(f"<li>{escape(error)}</li>" for error in failures)
    fresh_count = sum(published_within_day(job, now) for job, _ in matches)
    coverage = ("Only postings with a source publication timestamp in the last 24 hours are shown."
                if today_only else "New matches appear first, with priority given to jobs published in the last 24 hours.")
    target = "" if today_only else f" · {len(new_urls)} new matches (target {NEW_MATCH_TARGET})"
    rows, review = [], []
    for job, (score, skills, eligibility, experience) in matches:
        date = job.published.strftime("%Y-%m-%d %H:%M %Z") if job.published else "Unknown"
        if published_within_day(job, now):
            date += " (last 24 hours)"
        new_label = " <small>New match</small>" if canonical_url(job.url) in new_urls else ""
        cells = [str(score), job.company, job.location, date, ", ".join(skills), f"{eligibility} {experience}"]
        hint = escape(location_hint(job))
        group = review if needs_review((score, skills, eligibility, experience)) else rows
        if "Could not verify" in eligibility:
            continue
        group.append(
            f'<tr><th scope="row"><a href="{escape(job.url)}"><span data-area="{hint}">{escape(job.title)}</span></a>{new_label}</th>'
            + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>"
        )
    def section(title, entries):
        body = "".join(entries) or '<tr><td colspan="7">No jobs in this section.</td></tr>'
        return f"""<section><h2>{title} ({len(entries)})</h2>
<div class="table"><table><thead><tr><th>Job</th><th>Score</th><th>Company</th><th>Location</th>
<th>Published</th><th>Matched skills</th><th>Eligibility and experience</th></tr></thead>
<tbody>{body}</tbody></table></div></section>"""
    html = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Job shortlist</title>
<style>body{{font:16px system-ui;margin:2rem;color:#192333}} table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;padding:.7rem;vertical-align:top;border-bottom:1px solid #ddd}}
thead{{background:#edf1f6}} .table{{overflow-x:auto}}</style>
<main><h1>Job shortlist</h1>
<p>{now:%Y-%m-%d %H:%M UTC} · {successful_boards}/{total_boards} boards reached · {count} postings collected · {len(matches)} matches shown ({len(review)} for eligibility review) · {fresh_count} published in the last 24 hours{target}</p>
{discovery.dashboard()}
<p>{coverage} Open the original posting to verify eligibility before applying.</p>
{f"<details><summary>Collection issues</summary><ul>{messages}</ul></details>" if messages else ""}
{section("Shortlist", rows)}
{section("Manual review", review)}
</main></html>"""
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(html)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_shortlist(path, matches, failures, counts, now, today_only, use_score_fallback):
    if today_only:
        report(path, matches[:15], failures, *counts, now, True, set())
        return matches[:15], 0

    with closing(sqlite3.connect(path.parent / "shortlist_history.sqlite3", timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS shown (url TEXT PRIMARY KEY)")
        seen = {url for (url,) in db.execute("SELECT url FROM shown")}
        if path.exists():
            previous_links = re.findall(r'<a href="(https://[^"]+)">', path.read_text(encoding="utf-8"))
            seen.update(canonical_url(unescape(url)) for url in previous_links)
        saved = path.parent / "saved_openings.json"
        if saved.exists():
            seen.update(canonical_url(job["url"]) for job in saved_cards(saved))
        if use_score_fallback:
            preferred = [entry for entry in matches if entry[1][0] >= 65]
            new_preferred = sum(canonical_url(job.url) not in seen for job, _ in preferred)
            if new_preferred >= NEW_MATCH_TARGET:
                matches = preferred
        matches.sort(key=lambda entry: (
            canonical_url(entry[0].url) in seen, use_score_fallback and entry[1][0] < 65,
        ))
        shortlist = ([entry for entry in matches if not needs_review(entry[1])][:20]
                     + [entry for entry in matches if needs_review(entry[1])][:20])
        urls = {canonical_url(job.url) for job, _ in shortlist}
        new_urls = urls - seen
        for job,_ in shortlist:
            job.is_new = canonical_url(job.url) in new_urls
        report(path, shortlist, failures, *counts, now, False, new_urls)
        db.executemany("INSERT OR IGNORE INTO shown VALUES (?)", ((url,) for url in seen | urls))
    return shortlist, len(new_urls)


def needs_review(result):
    _, _, eligibility, experience = result
    return ("Could not verify" in eligibility or "Wellfound listing" in eligibility or "can hire in India" in eligibility or "Confirm graduation" in eligibility
            or "requirement unclear" in experience)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-score", type=int, choices=range(101), metavar="0–100",
                        help="Override the minimum relevance score")
    parser.add_argument("--max-age", type=int, default=30, metavar="DAYS")
    parser.add_argument("--today-only", action="store_true", help="Require a source publication timestamp in the last 24 hours")
    parser.add_argument("--area-scan", action="store_true", help="Export all eligible map candidates without updating shortlist history")
    args = parser.parse_args()
    if args.max_age < 0:
        parser.error("--max-age must be nonnegative")
    minimum_score = args.min_score
    if minimum_score is None:
        minimum_score = 65 if args.today_only else 60

    data = ROOT / "data"
    profile = read_json(data / "profile.json")
    boards = read_json(ROOT / "boards.json")
    if not profile or not boards:
        parser.error("Missing profile or boards configuration")
    global ROLE, SENIOR
    ROLE, SENIOR = title_patterns(profile)
    now = datetime.now(timezone.utc)
    failures, jobs = [], []
    successful_boards = 0
    audit.clear()
    extra, state = discovery.expand(boards,data,failures)
    boards.extend(extra)
    dynamic = {tuple(board) for board in extra}
    cache = ListingCache(data, applied_urls(data) | unavailable_urls(data))
    with closing(cache), ThreadPoolExecutor(max_workers=12) as pool:
        earliest = now - timedelta(days=min(args.max_age, 1) if args.today_only else args.max_age)
        # Start paced requests early so other collectors can run during cooldowns.
        order = sorted(boards, key=lambda board: board[0] != "workable")
        pending = {tuple(board): pool.submit(collect, board, earliest, cache) for board in order}
        futures = [(board, pending[tuple(board)]) for board in boards]
        for board, future in futures:
            _, slug, company = board
            if tuple(board) in dynamic:
                history = state["history"][discovery.key(slug)] = {"last":now.isoformat()}
            try:
                collected, skipped = future.result()
            except Exception as error:
                failures.append(f"{company}: {type(error).__name__}: {error}")
                continue
            successful_boards += 1
            if tuple(board) in dynamic:
                audit["Additional boards reached"] += 1
                history["relevant"] = any(re.search(OFFICE_CITIES,j.location,re.I) or
                    (j.remote and re.search(INDIA+"|worldwide|global",j.location,re.I)) for j in collected)
            for j in collected:
                j.source = ":".join(board[:2])
            jobs.extend(collected)
            if skipped:
                failures.append(f"{company}: skipped {skipped} unavailable or malformed records")

    try:
        audit.update(cache.counts)
        search_insights.embed(jobs,ROLE)
    except (ImportError,ValueError) as error:
        failures.append(f"Semantic matching unavailable: {error}")
    audit["Semantic role suggestions"] = sum(bool(j.semantic) for j in jobs)
    audit["Postings collected"] = len(jobs)
    matches = []
    for job in jobs:
        if args.today_only and not published_within_day(job, now):
            job.reason = "Outside 24 hours"
            audit[job.reason] += 1
            continue
        result = rank(job, profile, now, args.max_age, include_review=not args.area_scan)
        # Missing experience costs ranking points. Keep these in review only,
        # respecting explicit score overrides and the strict daily/map modes.
        if result and (result[0] >= minimum_score or (
                args.min_score is None and not args.today_only and not args.area_scan
                and needs_review(result))):
            if result[0] < minimum_score:
                result = (*result[:3], result[3] + " Below shortlist score threshold.")
            matches.append((job, result))
        elif result:
            job.reason = "Below score threshold"
            audit[job.reason] += 1
    audit["Candidates before exclusions"] = len(matches)
    matches.sort(key=lambda entry: (
        not needs_review(entry[1]),
        published_within_day(entry[0], now),
        entry[0].published is not None and (now - entry[0].published).total_seconds() <= 7 * 86_400,
        entry[1][0],
        entry[0].published or datetime.min.replace(tzinfo=timezone.utc),
    ), reverse=True)
    applied = applied_urls(data)
    shortlist, urls, identities = [], applied | unavailable_urls(data), set()
    saved = data / "saved_openings.json"
    area_cards = []
    if saved.exists():
        from availability import check_saved, current_forms
        cards = list(saved_cards(saved))
        if args.area_scan:
            from availability import verify
            candidates = [c for c in cards if canonical_url(c["url"]) not in urls
                          and not re.search(r"\bhevo\b", c["company"], re.I)
                          and experience_fits(c["title"] + " " + c["details"], profile)]
            with ThreadPoolExecutor(4) as pool:
                for c, ok in zip(candidates, pool.map(verify, candidates)):
                    if ok:
                        area_cards.append(dict(company=c["company"], role=c["title"], location=c["location"],
                                               info=c["location"] + " · " + c["details"], url=c["url"]))
                        urls.add(canonical_url(c["url"]))
        elif not args.today_only:
            check_saved(data, [c for c in cards if canonical_url(c["url"]) not in urls
                        and experience_fits(c["title"] + " " + c["details"], profile)])
        if not args.area_scan:
            urls.update(canonical_url(url) for url in current_forms(data))
    print(f"Before exclusions: {len(matches)} candidates, {sum(needs_review(r) for _, r in matches)} for review, "
          f"{sum(canonical_url(j.url) in applied for j, _ in matches)} already applied")
    prior = set(urls)
    dismissed = {canonical_url(u) for u in read_json(data/"dismissed_urls.json", [])}
    for job, result in matches:
        url = canonical_url(job.url)
        if url in prior:
            reason = "Already applied" if url in applied else "Dismissed" if url in dismissed else "Saved or unavailable"
            job.reason=reason
            audit[reason] += 1
            continue
        identity = tuple(" ".join(value.casefold().split()) for value in (job.company, job.title, job.location))
        if url in urls or identity in identities:
            job.reason = "Duplicate"
            audit[job.reason] += 1
            continue
        if urlsplit(url).hostname == "wellfound.com":
            job.reason = "Discovery only, no direct form"
            audit[job.reason] += 1
            continue
        urls.add(url)
        identities.add(identity)
        shortlist.append((job, result))
    # Discovery-only pages cannot establish a working application form.
    shortlist = [entry for entry in shortlist if urlsplit(entry[0].url).hostname != "wellfound.com"]
    if shortlist:
        from availability import verification
        verified = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            checks = pool.map(verification, ({"title": job.title, "url": job.url} for job, _ in shortlist))
            for (job, result), reason in zip(shortlist, checks):
                job.reason = "Verified" if reason=="verified" else "Form check: "+reason
                if reason == "verified":
                    verified.append((job, result))
                    continue
                audit["Form verification failed"] += 1
                message = f"{job.company} - {job.title}: {reason}"
                print(message.encode("ascii", "backslashreplace").decode())
                with (data / "verification.log").open("a", encoding="utf-8") as log:
                    log.write(f"{now.isoformat()} {message}\n")
        print(f"Application forms verified: {len(verified)}/{len(shortlist)}")
        shortlist = verified
    audit["Verified forms"] = len(shortlist)
    print(dict(audit))
    if args.area_scan:
        if not successful_boards:
            return 1
        for job, (_, skills, eligibility, experience) in shortlist:
            hint = location_hint(job)
            date = job.published.strftime("%d %b %Y") if job.published else "Date unknown"
            area_cards.append(dict(company=job.company, role=job.title, location=job.location,
                hint=hint, url=job.url, remote=eligibility.startswith("Remote"),
                info=" · ".join([job.location, date, ", ".join(skills), experience])))
        with NamedTemporaryFile("w", dir=data, delete=False) as tmp:
            json.dump(dict(jobs=area_cards, reached=successful_boards, total=len(boards),
                           scanned=len(jobs), time=datetime.now(timezone.utc).isoformat()), tmp)
        Path(tmp.name).replace(data / "area_scan.json")
        print(f"Area search: {successful_boards}/{len(boards)} boards, {len(jobs)} postings, {len(area_cards)} verified candidates")
        return 0
    path = data / ("shortlist-24h.html" if args.today_only else "shortlist.html")
    if not successful_boards and path.exists():
        print("No boards reached. Kept the previous shortlist.")
        for failure in failures:
            print(failure)
        return 1
    shortlist, new_count = write_shortlist(
        path, shortlist, failures, (len(jobs), len(boards), successful_boards), now,
        args.today_only, args.min_score is None,
    )
    if not args.today_only:
        search_insights.record(data,now,jobs,shortlist,{canonical_url(j.url) for j,_ in shortlist if j.is_new},state,canonical_url)
        discovery.save(data,state)
    fresh_count = sum(published_within_day(job, now) for job, _ in shortlist)
    print(f"{successful_boards}/{len(boards)} boards reached. {len(jobs)} postings collected. "
          f"{len(shortlist)} matches shown, including {fresh_count} published in the last 24 hours.")
    if not args.today_only:
        print(f"{new_count} new matches (target {NEW_MATCH_TARGET}).")
    print(path)
    for failure in failures:
        print(failure)
    return 0 if successful_boards else 1


if __name__ == "__main__":
    raise SystemExit(main())
