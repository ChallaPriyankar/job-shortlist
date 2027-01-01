"""Read public Wellfound search results and confirm details on each listing."""
import json
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.request import Request, urlopen

from availability import closed, visible


def read(path):
    url = "https://wellfound.com/" + path
    with urlopen(Request(url, headers={"User-Agent": "PersonalJobSearch/1.0"}), timeout=10) as response:
        if response.geturl().rstrip("/") != url:
            raise ValueError("Unexpected Wellfound redirect")
        return response.read().decode()


def index(path):
    html = read(path)
    block = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not block:
        raise ValueError("Wellfound index unavailable")
    state = json.loads(block[1])["props"]["pageProps"]["apolloState"]["data"]
    return [v for k, v in state.items() if k.startswith("JobListingSearchResult:")]


def detail(row, job_type, earliest, cities, profile):
    path = f"jobs/{row['id']}-{row['slug']}"
    if not re.fullmatch(r"jobs/\d+-[\w-]+", path):
        raise ValueError("Invalid listing path")
    html = read(path)
    if closed(html):
        return
    blocks = re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    post = next((p for p in map(json.loads, blocks)
                 if isinstance(p, dict) and p.get("@type") == "JobPosting"), None)
    if not post or str(post["identifier"]["value"]) != str(row["id"]):
        raise ValueError("Missing or mismatched job")
    date = datetime.fromisoformat(post["datePosted"])
    if not date.tzinfo or not earliest <= date <= datetime.now(timezone.utc):
        return
    if post.get("employmentType") != "FULL_TIME":
        return
    requirements = post.get("experienceRequirements") or {}
    description = visible(post["description"])
    if isinstance(requirements, str):
        description += " Experience: " + visible(requirements)
        if re.search(r"\b\d+\s*months?", requirements, re.I):
            raise ValueError("Unstructured month requirement")
        requirements = {}
    months = requirements.get("monthsOfExperience") or 0
    if (max(months / 12, row.get("yearsExperienceMin") or 0) > profile["professional_years"]
            or (row.get("yearsExperienceMax") or 0) > profile["max_years"]):
        return
    local = [s for s in row["locationNames"] if re.search(cities, s, re.I)]
    remote = row.get("acceptedRemoteLocationNames") or []
    if local:
        location = ", ".join(local)
    elif row.get("remote") and remote:
        location = "Remote - " + ", ".join(remote)
    else:
        return
    from weekday_jobs import employer_link
    destination = employer_link(html)
    return job_type(post["hiringOrganization"]["name"], post["title"], location,
                    description, destination or "https://wellfound.com/" + path, date, not local)


def collect_public(job_type, earliest, role, senior, cities, profile, cache=None):
    candidates, jobs, errors, pages = {}, [], 0, 0
    for city in ("bangalore", "hyderabad", "india"):
        for category in ("backend-engineer", "software-engineer", "machine-learning-engineer", "full-stack-developer"):
            try:
                rows = index(f"role/l/{category}/{city}")
                for r in rows:
                    if (r["jobType"] == "full-time" and re.search(role, r["title"], re.I)
                            and not re.search(senior, r["title"], re.I)
                            and (r.get("yearsExperienceMin") or 0) <= profile["professional_years"]
                            and (r.get("yearsExperienceMax") or 0) <= profile["max_years"]
                            and (r.get("liveStartAt") or 0) >= earliest.timestamp()):
                        candidates[r["id"]] = r
                pages += bool(rows)
            except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
                errors += 1
    if not pages:
        raise ValueError("No readable Wellfound indexes")
    for row in candidates.values():
        try:
            if cache:
                from dataclasses import asdict
                url = f"https://wellfound.com/jobs/{row['id']}-{row['slug']}"
                if url in cache.excluded:
                    continue
                def fetch():
                    item = detail(row, job_type, earliest, cities, profile)
                    if item:
                        return dict(asdict(item), published=item.published.isoformat())
                record = cache.load(url, {"row": row, "profile": profile}, fetch)
                if not record:
                    continue
                record["published"] = datetime.fromisoformat(record["published"])
                if record["published"] < earliest:
                    continue
                job = job_type(**record)
            else:
                job = detail(row, job_type, earliest, cities, profile)
            if job:
                jobs.append(job)
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
            errors += 1
    print(f"Wellfound: {pages}/12 indexes with results, {len(candidates)} candidates, {len(jobs)} collected, {errors} errors")
    return jobs, errors
