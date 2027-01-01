from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from incremental import ListingCache
from job_search import collect, rank


class IncrementalTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = ListingCache(Path(tmp.name), {"https://example.org/7"})
        self.addCleanup(self.cache.close)
        self.now = datetime.now(timezone.utc)
        self.rows = []
        for i, (title, city) in enumerate([
                ("Software Engineer", "India"), ("Senior Software Engineer", "Bangalore"),
                ("Recruiter", "Bangalore"), ("Software Engineer", "Remote - USA"),
                ("Data Scientist", "Bengaluru"), ("Software Engineer", "Hyderabad"),
                ("Software Engineer Intern", "Hyderabad"), ("Software Engineer", "Hyderabad")]):
            age = 40 if i == 5 else 1
            self.rows.append(dict(id=i, title=title, location={"name": city}, updated_at="a",
                                  absolute_url=f"https://example.org/{i}",
                                  first_published=(self.now-timedelta(days=age)).isoformat()))

    def run_board(self):
        return collect(("greenhouse", "demo", "Demo"), self.now-timedelta(days=30), self.cache)

    @patch("job_search.fetch_board_json")
    def test_selective_fetch_and_refresh(self, fetch):
        def response(url):
            self.assertNotIn("content=true", url)
            if url.endswith("/jobs"):
                return {"jobs": self.rows}
            return {"id": int(url.split("/")[-1]), "content": "Location: Hyderabad\nPython. 1-2 years of experience."}
        fetch.side_effect = response
        self.rows.append(self.rows[0])
        jobs, errors = self.run_board()
        self.assertEqual((len(jobs), errors, fetch.call_count), (2, 0, 3))
        self.assertTrue(rank(jobs[0], dict(skills=["Python"], max_years=2), self.now, 30))
        self.assertEqual(len(self.run_board()[0]), 2)
        self.assertEqual(fetch.call_count, 4)
        self.rows[0]["updated_at"] = "b"
        self.rows = self.rows[:1]
        self.assertEqual(len(self.run_board()[0]), 1)
        self.assertEqual(fetch.call_count, 6)
        self.cache.excluded.add(self.rows[0]["absolute_url"])
        self.assertEqual(self.run_board(), ([], 0))

    @patch("job_search.fetch_board_json")
    def test_transient_failure(self, fetch):
        page = {"jobs": self.rows[:1]}
        fetch.side_effect = [page, TimeoutError(), page, {"id": 0, "content": "SQL"}]
        self.assertEqual(self.run_board(), ([], 1))
        self.assertEqual(len(self.run_board()[0]), 1)
