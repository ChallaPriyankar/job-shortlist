import unittest
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from job_search import Job,rank,ROLE
import discovery
import search_insights as si
from weekday_jobs import employer_link

class Insights(unittest.TestCase):
    def test_gates(self):
        for title,loc,exp,reason in [
            ("Senior Developer","Hyderabad","1","Seniority"),
            ("Accountant","Bengaluru","1","Role mismatch"),
            ("Developer","Delhi","1","Location"),
            ("Developer","Remote India","2-4","Experience")]:
            j=Job("Test",title,loc,exp+" years of experience in Python","https://example.com/job",None,False)
            j.semantic=0 if title=="Accountant" else .95
            self.assertIsNone(rank(j,dict(skills=["Python"],professional_years=1,max_years=2),datetime.now(timezone.utc),30))
            self.assertEqual(j.reason,reason)

    def test_history(self):
        j=Job("Test","Engineer","Bangalore","","https://example.com/job",None,False,"Verified","lever:test")
        state={}
        with tempfile.TemporaryDirectory() as tmp:
            si.record(Path(tmp),datetime.now(timezone.utc),[j],[(j,None)],{j.url},state,str)
            db=sqlite3.connect(Path(tmp)/"decisions.sqlite3")
            self.assertEqual(db.execute("select reason from decisions").fetchone()[0],"New")
            db.close()
        rows=[dict(status="ok",slug=name,provider="lever") for name in ("aaa","test")]
        self.assertEqual(discovery.select([],rows,[],{},1,state["performance"])[0][1],"test")

    def test_workable(self):
        link='<a href="https://apply.workable.com/demo/j/ABC123/">Apply</a>'
        self.assertEqual(employer_link(link),"https://apply.workable.com/demo/j/ABC123/apply/")
        self.assertIsNone(employer_link(link.replace(".com",".com.invalid")))
