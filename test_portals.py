import io
import json
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from job_search import collect, normalize


class PortalTests(TestCase):
    def test_workable_locations(self):
        job = normalize("workable", "Demo", {
            "title": "Software Engineer", "description": "<p>Python</p>",
            "locations": [{"city": "Hyderabad", "country": "India"},
                          {"city": "Hidden", "hidden": True}],
            "application_url": "https://apply.workable.com/j/demo/apply",
            "published_on": "2026-12-01", "telecommuting": False,
        })
        self.assertEqual(job.location, "Hyderabad, India")
        self.assertEqual(job.description, "Python")
        self.assertFalse(job.remote)

    def test_breezy_details(self):
        row = {"name": "Data Engineer", "url": "https://demo.breezy.hr/p/test",
               "location": {"is_remote": True, "country": {"name": "India"}}}
        data = json.dumps({"@type": "JobPosting", "description": "<p>SQL</p>"})
        html = f'<script type="application/ld+json">{data}</script>'
        with patch("job_search.fetch_board_json", return_value=[row]), patch(
            "job_search.urlopen", return_value=io.BytesIO(html.encode())
        ):
            jobs, skipped = collect(("breezy", "demo", "Demo"), datetime.now(timezone.utc))
        self.assertEqual(skipped, 0)
        self.assertEqual(jobs[0].description, "SQL")
        self.assertTrue(jobs[0].remote)
        self.assertEqual(jobs[0].url, row["url"] + "/apply")

    def test_workable_rate_limit(self):
        from urllib.error import HTTPError
        from job_search import workable_feed
        url = "https://example.org/feed"
        error = HTTPError(url, 429, "Limited", {"Retry-After": "0"}, None)
        with patch("job_search._workable_next", 0), patch("job_search.time.sleep") as sleep, patch(
            "job_search.fetch_board_json", side_effect=[error, {"jobs": []}]
        ) as fetch:
            self.assertEqual(workable_feed(url), {"jobs": []})
            self.assertEqual(fetch.call_count, 2)
            self.assertGreater(sleep.call_args.args[0], 9)

    def test_workable_long_cooldown(self):
        from urllib.error import HTTPError
        from job_search import workable_feed
        url = "https://example.org/feed"
        error = HTTPError(url, 429, "Limited", {"Retry-After": "120"}, None)
        with patch("job_search._workable_next", 0), patch(
            "job_search.fetch_board_json", side_effect=error
        ) as fetch:
            for _ in range(2):
                with self.assertRaises(OSError):
                    workable_feed(url)
            fetch.assert_called_once()
