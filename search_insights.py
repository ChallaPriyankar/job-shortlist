"""Local latent semantic indexing, employer discovery and per-posting decisions."""
import json
import re
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import urlopen
from discovery import get, key, counts

def startups():
    rows = json.loads(get("https://yc-oss.github.io/api/companies/hiring.json"))
    return [r["name"] for r in rows if "India" in r.get("regions",[])]

def discover(boards,state,names):
    # Probe only public board indexes, never use an inferred name as an application URL.
    known = {key(x) for b in boards for x in b[1:]}
    known.update(key(r["slug"]) for r in state.get("directory",[]) if r["status"]=="ok" and r["provider"] in ("ashby","lever","greenhouse"))
    found = state.setdefault("local_boards",{})
    tried = state.setdefault("probed",{})
    candidates = {}
    for name in state.get("startups",[])+names:
        slug = key(name)
        if 4 <= len(slug) <= 35 and slug not in known and slug not in found and "hevo" not in slug:
            candidates.setdefault(slug,name)
    def probe(slug):
        for src,url in (("ashby","https://api.ashbyhq.com/posting-api/job-board/{}"),
                        ("lever","https://api.lever.co/v0/postings/{}?mode=json&limit=1"),
                        ("greenhouse","https://boards-api.greenhouse.io/v1/boards/{}/jobs")):
            try:
                with urlopen(url.format(slug),timeout=4) as response:
                    obj = json.load(response)
                rows = obj if src=="lever" else obj["jobs"]
                if rows and isinstance(rows,list) and isinstance(rows[0],dict):
                    return [src,slug,slug]
            except (OSError,ValueError,KeyError,TypeError):
                continue
    batch = sorted(candidates,key=lambda s:tried.get(s,""))[:12]
    with ThreadPoolExecutor(6) as pool:
        for slug,result in zip(batch,pool.map(probe,batch)):
            tried[slug]=datetime.now(timezone.utc).isoformat()
            if result:
                found[slug]=result
    counts["India startup names checked"]=len(batch)
    return [b for slug,b in found.items() if slug not in known]

def embed(jobs,role):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.decomposition import TruncatedSVD
    from sklearn.preprocessing import normalize
    from threadpoolctl import threadpool_limits
    selected = [j for j in jobs if re.search(r'\b(engineer|developer|programmer|programmer analyst|specialist|scientist|mts|sde|swe)\b',j.title,re.I)
                and re.search(r'India|Bengaluru|Bangalore|Hyderabad|remote|worldwide|global|APAC|\b(?:hyd|blr)\b',j.location,re.I) or j.remote]
    if len(selected)<40:
        return
    anchors=["backend software engineer Java Spring Boot SQL REST APIs microservices distributed systems",
             "machine learning engineer Python AI deep learning NLP computer vision LLM models",
             "data engineer Python SQL ETL data pipelines cloud data warehouse",
             "full stack developer web application backend APIs Java Python"]
    docs=[(j.title+" ")*4+j.description[:2500] for j in selected]+anchors
    with threadpool_limits(limits=1):
        x=TfidfVectorizer(max_features=6500,stop_words="english",sublinear_tf=True).fit_transform(docs)
        z=normalize(TruncatedSVD(n_components=min(64,min(x.shape)-1),random_state=42).fit_transform(x))
        scores=(z[:-len(anchors)] @ z[-len(anchors):].T).max(axis=1)
    for job,score in zip(selected,scores):
        if (score>=.54 and not re.search(role,job.title,re.I)
            and re.search(r'\b(engineer|developer|programmer|mts|scientist)\b',job.title,re.I)
            and not re.search(r'sales|support|electrical|hardware|mechanical|network|solutions|security|marketing|mobile|android|ios|front.end|frontend|consultant|customer',job.title,re.I)
            and re.search(r'\b(Java|Python|Spring Boot)\b',job.description,re.I)
            and re.search(r'\b(backend|microservices|machine learning|data pipelines|restful|distributed systems|software development)\b',job.description,re.I)):
            job.semantic=round(float(score),3)

def record(data,now,jobs,shown,new_urls,state,canonical):
    selected={id(j) for j,_ in shown}
    stats={}
    rows=[]
    for j in jobs:
        source=j.source
        c=stats.setdefault(source,Counter())
        c["rows"]+=1
        if j.reason=="Verified":
            c["forms"]+=1
            j.reason=("New" if canonical(j.url) in new_urls else "Existing") if id(j) in selected else "Outside display limit"
            if j.reason=="New":
                c["new"]+=1
        rows.append((now.isoformat(),source,j.company,j.title,j.location,j.url,j.reason,getattr(j,"semantic",None)))
    with closing(sqlite3.connect(data/"decisions.sqlite3",timeout=10)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS decisions (run,source,company,title,location,url,reason,similarity)")
        db.executemany("INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?)",rows)
        db.execute("DELETE FROM decisions WHERE run < datetime('now','-30 days')")
    for source,c in stats.items():
        prior=state.setdefault("performance",{}).setdefault(source,{})
        for field in ("rows","forms","new"):
            prior[field]=round(prior.get(field,0)*.8+c[field],2)
    (data/"source_results.json").write_text(json.dumps(stats,indent=2),encoding="utf8")
