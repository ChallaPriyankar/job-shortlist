import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from email.message import Message

import job_search as j
import phone_app as phone
from availability import verification
from local_data import read_json


class ReviewTests(TestCase):
    @patch("availability._check_once", side_effect=["HTTP 502", "verified", "closed"])
    def test_gateway_retry(self, check):
        self.assertEqual(verification({}), "verified")
        self.assertEqual(verification({}), "closed")
        self.assertEqual(check.call_count, 3)

    def test_title_configuration(self):
        import re
        role, exclude = j.title_patterns({"target_titles": ["Platform Engineer", "DevOps"],
                                         "exclude_titles": "SDET|in test"})
        self.assertRegex("Platform Engineer I", role)
        self.assertRegex("Developer in test", exclude)
        self.assertFalse(re.search(j.title_patterns({})[0], "Platform Engineer I"))

    def test_experience(self):
        profile = {"max_years": 2, "professional_years": 1}
        for line in ("Founded 12 years in the making ... 0-1 years",
                     "5 years in the market and 0-2 years of experience required",
                     "Graduated within the last 3 years. Experience with Python is a plus.",
                     "3 years of experience preferred but not required",
                     "3 years of experience is a bonus", "Requires 6 months to 1 year of experience"):
            self.assertTrue(j.experience_fits(line, profile), line)
        for line in ("Minimum 18 months of experience", "6 months to 3 years of experience",
                     "Minimum 3 years of experience, Python preferred"):
            self.assertFalse(j.experience_fits(line, profile), line)
        self.assertEqual(list(j.experience_limits("Requires 6 months to 1 year of experience")),
                         [(0.5, 1, False)])

    def test_local_data(self):
        with TemporaryDirectory() as tmp, patch.object(phone, "ROOT", Path(tmp)):
            data = Path(tmp) / "data"
            data.mkdir()
            url = "https://x.com/jobs/1"
            def save(name, value):
                path = data / (name + ".json")
                path.write_text(json.dumps(value), encoding="utf-8-sig")
                return path
            save("applied_urls", [url + "/?utm_source=a"])
            self.assertIn(j.canonical_url(url), j.applied_urls(data))
            save("profile", {"max_years": 2})
            save("saved_openings", [None, {"title": "Developer", "url": url+"2"}])
            path = save("verified_saved", [url+"2"])
            os.utime(path, (1, 1))
            with self.assertLogs(level="WARNING"):
                html = phone.saved_openings()
            self.assertEqual("", html)
            os.utime(path, None)
            with self.assertLogs(level="WARNING"):
                self.assertIn("Developer", phone.saved_openings())
            path.write_text("{")
            with self.assertRaisesRegex(ValueError, "verified_saved.json"):
                read_json(path)

    def test_hosts(self):
        app = object.__new__(phone.App)
        app.headers = Message()
        app.headers["Host"] = "evil.example"
        with patch.object(app, "send_error") as error:
            app.do_GET()
            app.do_POST()
            self.assertEqual(error.call_count, 2)
            error.assert_called_with(421)
        app.headers.replace_header("Host", "localhost:8512")
        self.assertTrue(app.valid_host())

    @patch("availability.urlopen", side_effect=TimeoutError)
    def test_timeout(self, fetch):
        self.assertEqual(verification({"url": "https://example.com/job"}), "timeout")
