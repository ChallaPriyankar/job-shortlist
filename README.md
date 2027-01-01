# Job Shortlist

A local Python tool for finding early-career software and AI jobs across employer boards. It combines listings into a ranked HTML report so you can review requirements and apply directly without repeatedly checking each site.

Office and hybrid searches focus on Bengaluru and Hyderabad. Remote roles can come from anywhere. Check the eligibility notes when hiring from India is unclear.

## Quick start

Use Python 3.11+ and an internet connection for live searches. Python uses only the standard library. The optional web interface uses plain JavaScript, CSS and bundled Leaflet 1.9.4. No package installation, API key or environment file is required.

From the project root in PowerShell, create a private profile once.

```powershell
New-Item -ItemType Directory -Force data | Out-Null
if (!(Test-Path data/profile.json)) { Copy-Item profile.example.json data/profile.json }
```

Edit `data/profile.json` before searching. For example, a candidate with one year of experience looking at roles requiring up to two years might use this input.

```json
{
  "professional_years": 1,
  "max_years": 2,
  "skills": ["Python", "SQL", "JavaScript", "Git"]
}
```

Edit `boards.json` to adjust coverage. Each entry contains a source, board identifier and display name, for example `["greenhouse", "gleanwork", "Glean"]`. The collectors do not send your profile to job boards.

```powershell
python job_search.py
Invoke-Item data/shortlist.html
```

The main report shows up to 20 shortlisted jobs and 20 manual review candidates. The shortlist prefers scores of 65 or more and allows scores down to 60 when needed. Review candidates may score lower and include unclear experience, graduation or remote hiring requirements. SQLite tracks previously shown links. No applications are submitted.

Wellfound coverage is limited to the first public result page for four role categories across Bangalore, Hyderabad and India. The collector checks listing dates and structured experience fields before normal ranking. Public listings do not establish that an application form is accessible. These links appear only in the main report's manual review section. No Wellfound login or credentials are used.

| Example command | Output |
| --- | --- |
| `python job_search.py --today-only` | `data/shortlist-24h.html` requires a publication timestamp within 24 hours and defaults to a minimum score of 65 |
| `python job_search.py --max-age 7 --min-score 70` | Updates the main report with a seven-day age limit for dated listings and a score threshold of 70 |
| `python job_search.py --area-scan` | Writes map candidates to `data/area_scan.json` without updating shortlist history |

## How it works

```mermaid
flowchart LR
    B[Configured boards] --> C[Collect and normalize]
    C --> R[Filter and rank]
    P[Local profile] --> R
    R --> V[Deduplicate and check application forms]
    V --> S[HTML shortlist]
    H[(SQLite history)] <--> S
    V --> A[Area scan JSON]
    S --> W[Local web interface]
    A --> W
```

| Path | Purpose |
| --- | --- |
| `job_search.py` | CLI, board collection, ranking and reporting |
| `weekday_jobs.py` | Weekday listing discovery and rotation |
| `availability.py` | Application page checks and saved link verification |
| `phone_app.py`, `phone/` | Local HTTP server, browser assets, map and Leaflet license |
| `boards.json`, `profile.example.json` | Board list and starter profile |
| `data/` | Private profile, reports, history and optional saved or excluded links |
| `test_*.py` | Offline tests for experience filters, application checks and Weekday parsing |

## Incremental searches

Each run reads current board indexes. Greenhouse uses its summary endpoint first. SmartRecruiters, Breezy and Wellfound also filter summaries before requesting details. Lever, Ashby and Workable send full feeds, so screening there saves parsing work but cannot reduce the initial download. Weekday uses a separate sitemap cache and a bounded batch.

The local `data/listing_cache.sqlite3` stores public details keyed by source, URL and a fingerprint of the listing. Changed metadata triggers a fresh read. Unchanged details are refreshed after six hours, or 24 hours for bulk rows and records with update timestamps. Entries older than seven days are pruned at startup. A failed download does not replace a good entry or extend its lifetime. Only listings present on the current feeds are reused. Ranking, exclusions and application checks run again.

The search breakdown distinguishes screened index rows, detail requests, bulk rows parsed, reused details and postings passed to ranking. Index and cache counters cover the collectors using each stage, not every raw listing on all sites. The decision history contains postings that reached ranking.

## Optional local dashboard

The dashboard accepts only `127.0.0.1:8512`, `localhost:8512` and the exact private Tailscale DNS name configured in `data/phone_host.json` as `{"hostname":"device.example.ts.net"}`. The environment variable `JOB_SEARCH_TAILNET_HOST` overrides that file. Other hosts receive HTTP 421. Saved openings verified over 24 hours ago carry a stale-status warning.

Optional `target_titles` and `exclude_titles` in `data/profile.json` replace the respective default patterns. Each accepts a case-insensitive Python regular expression or a list of expressions. Keep these fields absent to retain the original role and seniority filters. Profile changes invalidate the Weekday cache.

The report separates uncertain application forms from confirmed closures. Timeouts and missing forms appear under “Could not verify, check manually”. Closed listings and non-direct redirects are excluded. See `data/verification.log` for failed shortlist checks. A listing in a public feed alone does not confirm an accessible application form.

Run `python phone_app.py` and open [Job Shortlist](http://127.0.0.1:8512/jobs/) on the same computer. Stop with Ctrl+C. The server binds to loopback and has no user authentication. Keep it private. Scheduling and phone access through a private proxy require separate setup.

| Route | Action |
| --- | --- |
| GET /jobs/ | Display the shortlist and map controls |
| GET /jobs/status | Read refresh status |
| POST /jobs/refresh | Start a background search |
| GET /jobs/area | Read area scan status and results |
| POST /jobs/area | Request an area scan |

Both POST routes require the header `X-Job-Search: refresh`. Searches contact external sites. Viewing map tiles sends requests to OpenStreetMap.

## Testing and limitations

Run `python -m unittest discover -v` offline. Tests use synthetic inputs and mocks.

- Keyword and form checks can miss valid openings. Verify requirements, availability and work authorization on the employer site.
- The default age limit is 30 days. Undated listings may appear outside the 24-hour mode.
- The Vernosoft check expects Windows and Chrome at `C:\Program Files\Google\Chrome\Application\chrome.exe`.
- Map pins represent approximate neighborhoods. A city alone cannot establish an office address.
- Keep generated reports and job content private. Review each source's terms before collecting or redistributing listings. Preserve the [Leaflet notice](phone/leaflet-LICENSE.txt) and [OpenStreetMap attribution](https://www.openstreetmap.org/copyright).

Source references include [Greenhouse](https://developers.greenhouse.io/job-board.html), [Lever](https://github.com/lever/postings-api), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api), and [SmartRecruiters](https://developers.smartrecruiters.com/docs/endpoints).

Possible improvements include configurable city filters and offline tests for additional board formats.

## License

[MIT](LICENSE). Bundled Leaflet files retain their [own license](phone/leaflet-LICENSE.txt).
