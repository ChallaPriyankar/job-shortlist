from unittest import TestCase
from datetime import datetime, timezone
import discovery
from weekday_jobs import employer_link
from job_search import Job, rank

class DiscoveryTests(TestCase):
    def test_selection(self):
        rows = [dict(provider="lever",slug=s,status="ok") for s in
                ("abc","local","hevo-data","prior","../bad","abc")]
        chosen = discovery.select([["ashby","prior","Prior"]],rows,["Local"],{})
        self.assertEqual(chosen,[["lever","local","Local"],["lever","abc","abc"]])

    def test_employer(self):
        url="https://job-boards.greenhouse.io/acme/jobs/123"
        link=f'<a href="{url}">Apply now</a>'
        self.assertEqual(employer_link(link),url)
        for invalid in (link.replace(".io/",".io.example.com/"),link+link.replace("123","456"),"Job expired"+link):
            self.assertIsNone(employer_link(invalid))

    def test_new_titles(self):
        def check(title="Product Engineer",city="Hyderabad",years="1-2"):
            job=Job("ACME",title,city,f"Java backend. {years} years of experience","https://example.org/jobs/1",None,False)
            return rank(job,dict(professional_years=1,max_years=2,skills=["Java"]),datetime.now(timezone.utc),30)
        self.assertTrue(check())
        self.assertTrue(check("Member of Technical Staff","Bangalore"))
        self.assertTrue(check(city="Remote India"))
        self.assertFalse(check(city="Remote US"))
        self.assertFalse(check(city="Chennai"))
        self.assertFalse(check(years="2-4"))
        self.assertFalse(check("Senior Member of Technical Staff"))

    def test_experience(self):
        from job_search import experience_fits
        for text in ("6+ [4+ / 2+] years of work-related experience","Minimum of seven (7) years of progressively responsible experience","2+ years of full stack development experience (adjust as needed)"):
            self.assertFalse(experience_fits(text,{"max_years":2,"professional_years":1}))

    def test_ashby(self):
        from availability import ashby_controls
        url="https://jobs.ashbyhq.com/demo/"+"a"*36+"/application"
        html="<input type=email><input type=file><button>Submit Application</button>"
        self.assertTrue(ashby_controls(url,html))
        self.assertFalse(ashby_controls(url,html.replace("<button","<button disabled")))
        self.assertFalse(ashby_controls(url,"Job expired"+html))
