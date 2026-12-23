import unittest
from job_search import experience_fits

class ExperienceTests(unittest.TestCase):
    def test_one_year_profile(self):
        profile = {"professional_years": 1, "max_years": 2}
        for accepted, cases in [
            (True, ["0–2 years", "1 to 2 yrs", "1+ years of experience", "up to 2 years", "0-1 YOE"]),
            (False, ["2–4 years", "1-3 years", "2+ years", "2 YOE", "2 years of professional experience", "Experience: 2 years", "MS 0–2 years or BS 1–3 years", "two years of experience", "1.5 years of experience"])]:
            for requirement in cases:
                with self.subTest(requirement=requirement):
                    self.assertEqual(experience_fits(requirement, profile), accepted)
