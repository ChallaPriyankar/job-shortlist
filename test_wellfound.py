import json
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from job_search import Job, OFFICE_CITIES, needs_review, rank
from wellfound import detail


class WellfoundTests(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.profile = dict(professional_years=1, max_years=2, skills=["Python"])
        self.row = dict(id="123", slug="software-engineer", locationNames=["Bengaluru"])
        self.post = {"@type": "JobPosting", "identifier": {"value": "123"},
                     "title": "Software Engineer", "hiringOrganization": {"name": "Example"},
                     "datePosted": self.now.isoformat(), "employmentType": "FULL_TIME",
                     "description": "Python, 1-2 years of experience."}

    def match(self):
        html = '<script type="application/ld+json">' + json.dumps(self.post) + '</script>'
        with patch("wellfound.read", return_value=html):
            job = detail(self.row, Job, self.now - timedelta(days=30), OFFICE_CITIES, self.profile)
        return job and rank(job, self.profile, self.now, 30, include_review=True)

    def test_public_listing_is_review_only(self):
        self.assertTrue(needs_review(self.match()))
        self.row.update(locationNames=[], remote=True, acceptedRemoteLocationNames=["USA"])
        self.assertIsNone(self.match())
        self.row.update(acceptedRemoteLocationNames=["India"])
        self.assertTrue(needs_review(self.match()))

    def test_exclusions(self):
        for key, value in [("employmentType", "INTERN"),
                           ("experienceRequirements", {"monthsOfExperience": 24}),
                           ("experienceRequirements", "3 years of experience"),
                           ("description", "Python. 1-3 years of experience."),
                           ("datePosted", (self.now - timedelta(days=31)).isoformat())]:
            with self.subTest(key=key), patch.dict(self.post, {key: value}):
                self.assertIsNone(self.match())
