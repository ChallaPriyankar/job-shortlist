"""Fail closed for saved listings and aggregator pages without an application form."""
import json
from local_data import read_json
from urllib.error import HTTPError, URLError
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def visible(html):
    html = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", html, flags=re.I|re.S)
    return " ".join(unescape(re.sub("<[^>]+>", " ", html)).split())


def closed(html):
    text = visible(html)
    if re.search(r"\b(?:no longer (?:accepting|available|open)|(?:listing|job|role|position|vacancy|applications?) (?:is |has |are |have |been )*(?:closed|expired|filled|unavailable)|not accepting applications|application deadline (?:has )?passed)\b", text, re.I):
        return True
    for date in re.findall(r'"validThrough"\s*:\s*"([^"]+)"', html):
        try:
            deadline = datetime.fromisoformat(date)
            if len(date) == 10:
                deadline = deadline.replace(hour=23, minute=59, second=59)
            if deadline.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                return True
        except ValueError:
            return True
    return False


def direct_destination(original, final):
    source, dest = urlsplit(original), urlsplit(final)
    host = (dest.hostname or "").lower().rstrip(".")
    if dest.scheme != "https" or not host or host == "linkedin.com" or host.endswith(".linkedin.com"):
        return False
    if source.hostname == "jobs.weekday.works" and host != source.hostname:
        return False
    if dest.path.rstrip("/").lower() in ("", "/jobs", "/careers", "/search", "/jobs/search"):
        return (source.hostname, source.path.rstrip("/"), source.query) == (host, dest.path.rstrip("/"), dest.query)
    return True


def has_application(html):
    if closed(html):
        return False
    for form in re.findall(r"<form\b.*?</form>", html, re.S | re.I):
        if re.search(r"""\b(?:form)?action\s*=\s*["']?(?:https?:)?//(?:[a-z0-9-]+\.)*linkedin\.com(?:/|["'])""", form, re.I):
            continue
        if (re.search(r"<input\b", form, re.I)
                and re.search(r"(?:submit|send) (?:your )?application", visible(form), re.I)
                and not re.search(r"""<button\b(?:[^>"']|"[^"]*"|'[^']*')*?\sdisabled(?=[\s=>/])""", form, re.I)):
            return True
    return False


VERNOSOFT = "https://www.vernosoft.com/careers"


def vernosoft_form(title):
    import subprocess
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        try:
            result = subprocess.run([
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                "--headless=new", "--no-first-run", "--disable-sync", "--disable-extensions",
                "--user-data-dir=" + profile, "--virtual-time-budget=9000", "--dump-dom", VERNOSOFT
            ], capture_output=True, timeout=22, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.SubprocessError:
            return False
    html = result.stdout.decode("utf8", errors="replace")
    role = re.escape(title)
    return (not closed(html) and bool(re.search("0-2 Years Experience " + role + ".{0,400}Gurgaon/Remote", visible(html)))
            and any(has_application(form) and re.search(r"<option[^>]*>" + role + "</option>", form)
                    and 'type="file"' in form and 'type="submit"' in form
                    for form in re.findall(r"<form\b.*?</form>", html, re.S | re.I)))


def ashby_controls(url, html):
    # Ashby uses a JS application panel without a native form element.
    if not re.fullmatch(r"https://jobs\.ashbyhq\.com/[\w.-]+/[\da-fA-F-]{36}/application/?(?:\?.*)?",url) or closed(html):
        return False
    from bs4 import BeautifulSoup
    doc = BeautifulSoup(html, "html.parser")
    return bool(doc.select_one('input[type=email]:not([disabled])')
                and doc.select_one('input[type=file]:not([disabled])')
                and any(b.get_text(" ",strip=True).lower()=="submit application"
                        for b in doc.select('button:not([disabled]):not([aria-disabled=true])')))


def rendered_form(url, words):
    import shutil
    import subprocess
    from tempfile import TemporaryDirectory

    chrome = shutil.which("google-chrome") or shutil.which("chromium") or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if not Path(chrome).is_file():
        return False
    with TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        try:
            result = subprocess.run([
                chrome, "--headless=new", "--no-first-run", "--disable-sync", "--disable-extensions",
                "--user-data-dir=" + profile, "--virtual-time-budget=9000", "--dump-dom", url
            ], capture_output=True, timeout=23, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return False
    html = result.stdout.decode("utf8", errors="replace")
    text = visible(html).casefold()
    return result.returncode == 0 and all(w in text for w in words) and (has_application(html) or ashby_controls(url,html))


def verify(card):
    return verification(card) == "verified"


def verification(card):
    result = _check_once(card)
    if result in ("HTTP 502", "HTTP 503", "HTTP 504", "timeout"):
        return _check_once(card)
    return result


def _check_once(card):
    try:
        req = Request(card["url"], headers={"User-Agent": "PersonalJobSearch/1.0"})
        with urlopen(req, timeout=8) as response:
            final = response.geturl()
            if not direct_destination(card["url"], final):
                return "redirect to non-direct page"
            html = response.read().decode("utf8", errors="replace")
        if card["url"] == VERNOSOFT:
            return "verified" if vernosoft_form(card["title"]) else "no form found"
        words = re.findall(r"[a-z0-9]+", card["title"].casefold())
        text = visible(html).casefold()
        if not words or closed(html):
            return "closed"
        if all(w in text for w in words) and has_application(html):
            return "verified"
        host = urlsplit(card["url"]).hostname
        if host in ("apply.workable.com", "job-boards.greenhouse.io", "boards.greenhouse.io",
                    "jobs.ashbyhq.com", "jobs.smartrecruiters.com") and not re.search(r"<form\b", html, re.I):
            return "verified" if rendered_form(final, words) else "no form found"
        return "no form found"
    except HTTPError as exc:
        return "closed" if exc.code in (404, 410) else f"HTTP {exc.code}"
    except (HTTPException, OSError, ValueError) as exc:
        return "timeout" if isinstance(getattr(exc, "reason", exc), TimeoutError) else type(exc).__name__


def check_saved(data, cards):
    with ThreadPoolExecutor(4) as pool:
        passed = [card["url"] for card, ok in zip(cards, pool.map(verify, cards)) if ok]
    with NamedTemporaryFile("w", dir=data, delete=False) as tmp:
        json.dump(passed, tmp)
    Path(tmp.name).replace(data / "verified_saved.json")
    print(f"Saved application forms verified: {len(passed)}/{len(cards)}")


def current_forms(data, include_stale=False):
    path = data / "verified_saved.json"
    if path.exists() and (include_stale or datetime.now().timestamp() - path.stat().st_mtime < 86400):
        return set(read_json(path, []))
    return set()
