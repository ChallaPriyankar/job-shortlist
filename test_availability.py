from unittest import TestCase
from availability import has_application
from weekday_jobs import posting, BASE
from job_search import normalize

class AvailabilityTests(TestCase):
    form = '<form><input type="email"><button>Submit application</button></form>'

    def test_expired_even_with_form(self):
        for label in ('Listing has expired', 'Job is closed', 'No longer accepting applications',
                      '<script>{"validThrough":"2021-01-01"}</script>'):
            self.assertFalse(has_application(label + self.form))
        self.assertTrue(has_application(self.form))

    def test_button_is_not_an_application_form(self):
        page = '<script type="application/ld+json">{"@type":"JobPosting","activeJob":true,"expired":false}</script><button>Apply for this job</button>'
        self.assertIsNone(posting(page, BASE+'demo', normalize))
        self.assertFalse(has_application('<form><input><button disabled>Submit application</button></form>'))

    def test_destinations(self):
        from availability import direct_destination
        self.assertFalse(direct_destination(BASE+'demo', 'https://in.linkedin.com/jobs/view/123'))
        self.assertFalse(direct_destination('https://jobs.netapp.com/talentcommunity/apply/1459818500/', 'https://jobs.netapp.com/'))
        self.assertFalse(has_application(self.form.replace('<form>', '<form action="https://www.linkedin.com/jobs/view/123">')))
        self.assertTrue(direct_destination('https://gradiante.in/careers#genai','https://gradiante.in/careers'))

    def test_css_disabled_style_is_not_disabled_control(self):
        self.assertTrue(has_application(self.form.replace('<button>', '<button class="submit disabled:opacity-60">')))
        self.assertFalse(has_application(self.form.replace('<button>', '<button class="submit" disabled="">')))
