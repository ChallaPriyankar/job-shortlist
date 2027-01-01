"""Bounded public Weekday sitemap discovery and JobPosting extraction."""
from concurrent.futures import ThreadPoolExecutor
from availability import has_application, direct_destination
from html import unescape
from http.client import HTTPException
import json
import hashlib
from local_data import read_json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

BASE = "https://jobs.weekday.works/"
LIMIT = 60


def read(url):
    with urlopen(Request(url, headers={"User-Agent": "PersonalJobSearch/1.0"}), timeout=8) as response:
        if not direct_destination(url, response.geturl()):
            raise ValueError("Unverified Weekday redirect")
        return response.read().decode("utf-8")


def entries(url):
    try:
        root = ET.fromstring(read(url))
    except ET.ParseError as exc:
        raise ValueError("Invalid Weekday sitemap") from exc
    for node in root:
        yield node.findtext("{*}loc", ""), node.findtext("{*}lastmod", "")


def employer_link(html):
    # Accept only a single explicit application anchor on a known ATS.
    from urllib.parse import urlsplit
    from availability import visible, closed
    if closed(html):
        return None
    links = set()
    for attrs,body in re.findall(r"<a\b([^>]*)>(.*?)</a>", html, re.I|re.S):
        if not re.search(r"\b(?:apply|application|company website)\b",visible(body),re.I):
            continue
        match = re.search(r"""(?:^|\s)href=["']([^"']+)["']""",attrs,re.I)
        if not match:
            continue
        parts = urlsplit(unescape(match[1]))
        if parts.scheme != "https":
            continue
        path = parts.path.rstrip("/")
        if parts.netloc in ("jobs.ashbyhq.com","jobs.lever.co"):
            if not re.fullmatch(r"/[\w.-]+/[a-fA-F0-9-]{36}(/apply|/application)?",path):
                continue
            path = "/".join(path.split("/")[:3]) + ("/apply" if "lever" in parts.netloc else "/application")
        elif parts.netloc == "apply.workable.com" and re.fullmatch(r"/[\w.-]+/j/[a-zA-Z0-9]+(?:/apply)?",path):
            path = path.removesuffix("/apply")+"/apply/"
        elif parts.netloc in ("job-boards.greenhouse.io","boards.greenhouse.io"):
            if not re.fullmatch(r"/[\w.-]+/jobs/\d+",path):
                continue
        else:
            continue
        links.add("https://"+parts.netloc+path)
    return next(iter(links)) if len(links)==1 else None


def posting(html, url, normalize):
    for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S | re.I):
        row = json.loads(raw)
        if row.get("@type") == "JobPosting":
            break
    else:
        raise ValueError("Missing JobPosting")
    # Weekday can show an Apply button even when the destination has expired.
    if not has_application(html):
        url = employer_link(html)
        if not url:
            return None
    locations = row.get("jobLocation") or row.get("applicantLocationRequirements") or []
    if isinstance(locations, dict):
        locations = [locations]
    parts = []
    for loc in locations:
        address = loc.get("address") or loc
        parts.extend(str(address[k]) for k in ("addressLocality", "addressRegion", "addressCountry", "name") if address.get(k))
    job = normalize("weekday", row["hiringOrganization"]["name"], {
        "title": row["title"], "location": ", ".join(parts),
        "descriptionHtml": row["description"], "jobUrl": url,
        "publishedAt": row["datePosted"], "isRemote": row.get("jobLocationType") == "TELECOMMUTE",
    })
    if not job.published:
        raise ValueError("Invalid datePosted")
    if job.location.lower() == "india" and re.search(r"\b(?:remote (?:\w+ ){0,3}(?:engineer|developer|role|position)|fully remote|work from home|location: remote)\b", job.description, re.I):
        job.remote = True
    exp = row.get("experienceRequirements")
    if isinstance(exp, dict) and exp.get("monthsOfExperience") is not None:
        years = float(exp["monthsOfExperience"]) / 12
        job.description = f"{years:g} years of experience. " + job.description
    if re.search(r"\bhevo\b", job.company, re.I) or "INTERN" in str(row.get("employmentType", "")):
        return None
    return job


def search(data, normalize, excluded=()):
    deadline = monotonic() + 65
    cache = data / "weekday_checked.json"
    profile = read_json(data / "profile.json", {})
    fingerprint = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
    state = read_json(cache, {})
    checked = state.get("checked", {}) if state.get("profile") == fingerprint else {}
    maps = [u for u, _ in entries(BASE + "sitemap.xml")
            if re.fullmatch(r"sitemaps/jobs/(?:software_engineering|data_ml_ai)-\d+\.xml", u.removeprefix(BASE)) and u.startswith(BASE)]
    groups = [[], []]
    current = {}
    errors = 0
    for link in maps:
        try:
            for url, stamp in entries(link):
                if not url.startswith(BASE) or url in current or url.rstrip("/") in excluded:
                    continue
                current[url] = stamp
                if checked.get(url) != stamp:
                    groups[int("data_ml_ai" in link)].append(url)
        except (HTTPException, OSError, ValueError):
            errors += 1
    if not current:
        raise ValueError("No Weekday sitemap entries")
    for group in groups:
        group.sort(key=lambda u: current[u], reverse=True)
    previous = data / "shortlist.html"
    urls = []
    if previous.exists():
        urls = [unescape(u) for u in re.findall(r'href="(https://jobs\.weekday\.works/[^"]+)"', previous.read_text(encoding="utf8"))]
    for i in range(LIMIT):
        urls.extend(group[i] for group in groups if i < len(group))
    urls = [u for u in dict.fromkeys(urls) if u in current][:LIMIT]
    jobs = []

    def fetch(url):
        if monotonic() >= deadline:
            return None, False
        try:
            html = read(url)
            if not has_application(html) and not employer_link(html):
                return None, None
            return posting(html, url, normalize), True
        except HTTPError as exc:
            return None, exc.code in (404, 410)
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError):
            return None, False

    with ThreadPoolExecutor(3) as pool:
        for url, (job, ok) in zip(urls, pool.map(fetch, urls)):
            if ok and url in current:
                checked[url] = current[url]
            if job:
                jobs.append(job)
            if ok is None:
                checked.pop(url, None)
            elif not ok:
                errors += 1
    if urls and errors >= len(urls) and not jobs:
        raise ValueError("Weekday listing checks failed")
    with NamedTemporaryFile("w", dir=data, delete=False) as tmp:
        json.dump({"profile": fingerprint, "checked": {u: checked[u] for u in current if u in checked}}, tmp)
    Path(tmp.name).replace(cache)
    print(f"Weekday: {len(current)} indexed, {len(urls)} selected, {len(jobs)} collected, {errors} failed or deferred.")
    return jobs, errors
