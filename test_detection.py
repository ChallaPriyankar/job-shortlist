from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from availability import verify
from job_search import Job, rank, needs_review


class DetectionTests(TestCase):
    def test_explicit_office_field(self):
        self.assertTrue(self.match(location="India", details="Location: Pune/Hyderabad/Bengaluru\nPython. 1-2 years of experience"))
        for field in ("Offices in Hyderabad", "Location: Mumbai", "Location: Pune\nClients in Bangalore"):
            self.assertIsNone(self.match(location="India", details=field+"\nPython. 1-2 years of experience"))

    def test_production_ml_title(self):
        from job_search import candidate_title
        details = "Deep learning in Python. Train a model in production. 1-2 years of experience."
        self.assertTrue(self.match("Data Scientist", details=details))
        self.assertIsNone(self.match("Data Scientist", details="Python, SQL, dashboards. 1-2 years of experience."))
        self.assertIsNone(self.match("Senior Data Scientist", details=details))
        self.assertIsNone(self.match("Data Scientist", details=details.replace("1-2", "2-4")))
        self.assertTrue(candidate_title("Member of Technical Staff"))
        self.assertFalse(candidate_title("Senior Member of Technical Staff"))

    def test_skill_variants(self):
        now = datetime.now(timezone.utc)
        job = Job("Demo", "Software Engineer I", "Bangalore", "RESTful APIs, LLMs, Postgres, CI / CD",
                  "https://example.org/job/1", now, False)
        profile = dict(max_years=2, skills=["REST", "LLM", "PostgreSQL", "CI/CD", "Java"])
        self.assertEqual(rank(job, profile, now, 30)[1], profile["skills"][:-1])

    def test_manual_review_preserves_hard_limits(self):
        now = datetime.now(timezone.utc)
        def check(details, city="BLR"):
            job = Job("Example", "Software Engineer", city, "Python, SQL. " + details,
                      "https://example.org/job/1", now, False)
            return rank(job, {"professional_years": 1, "max_years": 2,
                              "skills": ["Python", "SQL"]}, now, 30, include_review=True)
        self.assertTrue(needs_review(check("")))
        self.assertFalse(needs_review(check("1-2 years of experience", "HYD")))
        self.assertIsNone(check("2+ years of experience"))
        self.assertIsNone(check("1-3 years of experience"))
        self.assertIsNone(check("", "Remote - USA"))
        self.assertIsNone(check("", "Pune"))

    def match(self, title="Software Engineer", location="Bengaluru",
              details="Python, SQL. 1-2 years of experience.", days=1):
        now = datetime.now(timezone.utc)
        job = Job("Example", title, location, details, "https://example.org/job/1",
                  now - timedelta(days=days), False)
        return rank(job, {"professional_years": 1, "max_years": 2,
                          "skills": ["Python", "SQL"]}, now, 30)

    def test_remote_and_cohort(self):
        result = self.match("Graduate Software Engineer", "Home based - Worldwide",
                            "2026 and 2027 Graduate Software Engineers. Python, SQL.")
        self.assertIn("can hire in India", result[2])
        self.assertIn("2026 and 2027", result[2])
        for location in ("Home based - UK", "Remote, United States", "Hybrid, Pune"):
            self.assertIsNone(self.match(location=location))

    def test_equivalent_titles(self):
        for title in ("SWE I", "Software-Engineer (Early Careers)", "Junior AI/ML Engineer"):
            self.assertIsNotNone(self.match(title, details="Python, SQL"))
        for title in ("Senior SWE", "SWE Intern", "Sales Associate"):
            self.assertIsNone(self.match(title))
        self.assertIsNone(self.match("Software Engineer (Early Careers)", days=31))
        self.assertIsNone(self.match(details="Python, SQL"))

    def test_required_and_preferred(self):
        base = "Python, SQL. Required experience: 1 year. Preferred qualifications: 3 years of experience."
        self.assertIsNotNone(self.match(details=base))
        for extra in (" Minimum requirements: 2+ years.", " Must have 3 years of experience.",
                      " Required experience: 2 years."):
            self.assertIsNone(self.match(details=base + extra))
        self.assertIsNone(self.match(details="Python. Preferred qualifications are a bonus. Minimum requirements: 8+ years."))
        self.assertIsNone(self.match(details="Python. 1-3 years of experience."))

    @patch("availability.rendered_form", return_value=True)
    @patch("availability.urlopen")
    def test_browser_only_for_unrendered_forms(self, fetch, render):
        card = {"title": "Full Stack Developer", "url": "https://apply.workable.com/j/demo/apply"}
        page = fetch.return_value.__enter__.return_value
        page.geturl.return_value = "https://careers.example.org/j/demo/apply"
        page.read.return_value = b"<html>Loading</html>"
        self.assertTrue(verify(card))
        render.assert_called_once_with(page.geturl.return_value, ["full", "stack", "developer"])
        for html in (b"Job is closed", b"<form><input><button disabled>Submit application</button></form>"):
            page.read.return_value = html
            self.assertFalse(verify(card))
        self.assertEqual(render.call_count, 1)
