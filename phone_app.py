"""Serve the job shortlist over the local Tailscale reverse proxy."""
from html import escape, unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from local_data import read_json, saved_cards
from pathlib import Path
import re
import subprocess
import sys
import time
from threading import Lock, Thread
from urllib.parse import urlsplit

from job_search import applied_urls, canonical_url, experience_fits, unavailable_urls
from availability import current_forms

ROOT = Path(__file__).resolve().parent
MOUNT = "/jobs/"
ASSETS = {
    "app.css": "text/css",
    "app.js": "text/javascript",
    "leaflet.js": "text/javascript",
    "leaflet.css": "text/css",
    "leaflet-LICENSE.txt": "text/plain",
    "map.js": "text/javascript",
    "map.css": "text/css",
    "manifest.webmanifest": "application/manifest+json",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}
LOCK = Lock()
status = "idle"
area_status = "idle"
AREA_FILE = ROOT / "data" / "area_scan.json"


def saved_openings():
    path = ROOT / "data" / "saved_openings.json"
    if not path.exists():
        return ""
    cards = []
    profile = read_json(path.parent / "profile.json")
    applied = applied_urls(path.parent) | unavailable_urls(path.parent)
    approved = current_forms(path.parent)
    for job in saved_cards(path):
        if job["url"] not in approved or not experience_fits(job["title"] + " " + job["details"], profile):
            continue
        url = urlsplit(job["url"])
        if url.scheme != "https" or not url.hostname or canonical_url(job["url"]) in applied:
            continue
        company = escape(job["company"])
        title = escape(job["title"])
        cards.append(
            f'<li data-company="{company}" data-role="{title}" data-location="{escape(job["location"])}">'
            f'<h3>{company} · {title}</h3>'
            f'<p>{escape(job["location"])} · {escape(job["details"])}</p>'
            f'<a href="{escape(job["url"])}" aria-label="Apply at {company} for {title}">Apply at {company}</a></li>'
        )
    if not cards:
        return ""
    return '<section class="saved-openings"><h2>Saved openings</h2>' + '<ul>' + "".join(cards) + "</ul></section>"


def refresh(area=False):
    global status, area_status
    try:
        executable = Path(sys.executable)
        if executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        command = [str(executable), str(ROOT / "job_search.py")]
        if area:
            command.append("--area-scan")
        run = subprocess.run(command,
                             cwd=ROOT, timeout=270, capture_output=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = "done" if run.returncode == 0 else "failed"
    except (OSError, subprocess.TimeoutExpired):
        result = "failed"
    with LOCK:
        if area:
            area_status = result
        else:
            status = result


def area_result(start):
    global area_status
    with LOCK:
        if area_status == "running":
            return {"status": "running"}
        if AREA_FILE.exists() and time.time() - AREA_FILE.stat().st_mtime < 600:
            result = read_json(AREA_FILE, {})
            excluded = applied_urls(AREA_FILE.parent) | unavailable_urls(AREA_FILE.parent)
            result["jobs"] = [c for c in result["jobs"] if canonical_url(c["url"]) not in excluded]
            return dict(result, status="done")
        if start and status != "running":
            area_status = "running"
            Thread(target=refresh, args=(True,), daemon=True).start()
        return {"status": "busy" if status == "running" else area_status}


def page():
    report = ROOT / "data" / "shortlist.html"
    content = report.read_text(encoding="utf-8") if report.exists() else (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width"><title>Job shortlist</title>'
        '<main><h1>Job shortlist</h1><p>Refresh to find jobs.</p></main></html>'
    )
    applied = applied_urls(report.parent) | unavailable_urls(report.parent)
    if report.exists() and time.time() - report.stat().st_mtime >= 86400:
        content = content.split("<main>", 1)[0] + (
            "<main><h1>Job shortlist</h1><p>Checks are over 24 hours old. "
            "Refresh jobs to recheck application forms.</p></main></html>"
        )
    content = re.sub(
        r'<tr><th scope="row"><a href="([^"]+)">.*?</tr>',
        lambda row: "" if (canonical_url(unescape(row[1])) in applied
                            or urlsplit(row[1]).hostname == "wellfound.com"
                            or "Could not verify" in row[0]) else row[0],
        content, flags=re.S,
    )
    content = content.replace("<tbody></tbody>",
        '<tbody><tr><td colspan="7">No remaining matches from this run.</td></tr></tbody>')
    return content.replace("<main>", """
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icon-192.png">
<link rel="apple-touch-icon" href="icon-192.png">
<meta name="theme-color" content="#182e36">
<link rel="stylesheet" href="app.css">
<link rel="stylesheet" href="leaflet.css">
<link rel="stylesheet" href="map.css">
<script src="app.js" defer></script>
<script src="leaflet.js" defer></script>
<script src="map.js" defer></script>
<main>""", 1).replace("</h1>", """</h1>
<div class="viewbar">
<div id="views" role="group" aria-label="Job view" hidden>
<button id="listBtn" aria-pressed="true" aria-controls="listPane">☰ List</button>
<button id="mapBtn" aria-pressed="false" aria-controls="mapPane">◎ Map</button>
</div>
<button id="refresh" type="button">Refresh jobs</button>
</div><span id="status" role="status"></span>
<section id="mapPane" aria-label="Jobs by location" hidden>
<div id="cities" role="group" aria-label="Choose a location"></div>
<div id="canvas"><div id="jobMap" aria-label="Job area map"></div>
<button id="resetMap">Recenter</button></div>
<div id="areaTools" hidden>
<select id="areaJump" aria-label="Zoom to neighbourhood"></select>
<button id="areaSearch">Search this area</button>
<button id="areaClear" hidden>Show all</button>
</div>
<div id="areaStatus" role="status"></div>
<p id="mapNote" role="status"></p>
<div id="places"></div></section>
<div id="listPane">""" + saved_openings(), 1).replace("</main>", "</div></main>", 1)


class App(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        if sys.stderr is not None:
            super().log_message(format, *args)

    def send(self, body, content_type, code=200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        path = urlsplit(self.path).path
        return path[len(MOUNT):] if path.startswith(MOUNT) else path.lstrip("/")

    def valid_host(self):
        allowed = {"127.0.0.1:8512", "localhost:8512"}
        tail = (os.getenv("JOB_SEARCH_TAILNET_HOST") or read_json(ROOT / "data/phone_host.json", {}).get("hostname", "")).lower().rstrip(".")
        if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+\.ts\.net", tail):
            allowed.update((tail, tail + ":443"))
        hosts = self.headers.get_all("Host", [])
        if len(hosts) == 1 and hosts[0].lower() in allowed:
            return True
        self.send_error(421)
        return False

    def do_GET(self):
        if not self.valid_host():
            return
        route = self.route()
        if urlsplit(self.path).path == "/jobs":
            self.send_response(308)
            self.send_header("Location", MOUNT)
            self.end_headers()
        elif not route:
            try:
                self.send(page().encode("utf-8"), "text/html; charset=utf-8")
            except ValueError:
                self.send_error(500, "Invalid local job data")
        elif route in ASSETS:
            self.send((ROOT / "phone" / route).read_bytes(), ASSETS[route])
        elif route == "area":
            self.send(json.dumps(area_result(False)).encode(), "application/json")
        elif route == "status":
            with LOCK:
                self.send(json.dumps({"status": status}).encode(), "application/json")
        else:
            self.send_error(404)

    def do_POST(self):
        global status
        if not self.valid_host():
            return
        if self.route() not in ("refresh", "area"):
            self.send_error(404)
            return
        if self.headers.get("X-Job-Search") != "refresh":
            self.send_error(403)
            return
        if self.route() == "area":
            self.send(json.dumps(area_result(True)).encode(), "application/json")
            return
        with LOCK:
            if area_status == "running":
                self.send(b'{"status":"busy"}', "application/json", 409)
                return
            if status != "running":
                status = "running"
                Thread(target=refresh, daemon=True).start()
        self.send(b'{"status":"running"}', "application/json", 202)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8512), App).serve_forever()
