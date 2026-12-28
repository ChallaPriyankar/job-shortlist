import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import weekday_jobs as wd
from job_search import normalize, rank


class WeekdayTests(TestCase):
    def make_page(self, company="Demo", city="Bengaluru", months=12, years="1-2"):
        row = {"@type": "JobPosting", "title": "Software Engineer",
               "description": f"{years} years of experience with Python and Java",
               "jobLocation": [{"address": {"addressRegion": city}}],
               "experienceRequirements": {"monthsOfExperience": months},
               "hiringOrganization": {"name": company}, "datePosted": "2026-12-20T22:00:00Z"}
        return '<script type="application/ld+json" data-next-head="">' + json.dumps(row) + '</script><form><input><button>Submit application</button></form>'

    def test_filters(self):
        def score(**opts):
            job = wd.posting(self.make_page(**opts), wd.BASE+"test", normalize)
            return job and rank(job, {"max_years": 2, "professional_years": 1, "skills": ["Python"]},
                                datetime(2026,12,21,tzinfo=timezone.utc), 1)
        self.assertTrue(score())
        for opts in (dict(company="Hevo Data"), dict(city="Mumbai"), dict(months=24), dict(years="1-3")):
            self.assertIsNone(score(**opts))

    def test_rotation(self):
        link = wd.BASE+"sitemaps/jobs/software_engineering-0.xml"
        maps = {wd.BASE+"sitemap.xml": [(link,"")], link: [(wd.BASE+"a","2"),(wd.BASE+"b","1")]}
        with TemporaryDirectory() as folder, patch.object(wd,"entries",side_effect=maps.__getitem__), patch.object(wd,"read",return_value=self.make_page()), patch.object(wd,"LIMIT",1):
            for slug in ("a","b"):
                jobs, errors = wd.search(Path(folder), normalize)
                self.assertEqual(errors,0)
                self.assertEqual(jobs[0].url,wd.BASE+slug)

    def test_retry_and_profile_change(self):
        link = wd.BASE+"sitemaps/jobs/software_engineering-0.xml"
        maps = {wd.BASE+"sitemap.xml": [(link,"")], link: [(wd.BASE+"a","2")]}
        page = self.make_page()
        with TemporaryDirectory() as folder, patch.object(wd,"entries",side_effect=maps.__getitem__), patch.object(wd,"read",side_effect=[page.split("<form>")[0], page, page]):
            data = Path(folder)
            self.assertFalse(wd.search(data, normalize)[0])
            self.assertTrue(wd.search(data, normalize)[0])
            self.assertFalse(wd.search(data, normalize)[0])
            (data/"profile.json").write_text('{"skills":["Java"]}')
            self.assertTrue(wd.search(data, normalize)[0])
