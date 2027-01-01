"""Discover employer boards from public indexes. Never follow directory-provided URLs."""
import json
from pathlib import Path
import re
from concurrent.futures import ThreadPoolExecutor
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from collections import Counter

counts = Counter()
DIRECTORY = "https://raw.githubusercontent.com/moonie0201/ats-directory/main/companies.jsonl"
INDIA = "https://raw.githubusercontent.com/landedjobs/india-tech-jobs/main/jobs.json"

def key(name):
    return re.sub("[^a-z0-9]", "", name.lower())

def get(url):
    with urlopen(Request(url, headers={"User-Agent":"PersonalJobSearch/1.0"}), timeout=12) as r:
        return r.read(10000000).decode()

def india():
    return [j["company"] for j in json.loads(get(INDIA))]

def bangalore():
    from bs4 import BeautifulSoup
    doc = BeautifulSoup(get("https://9180.tech/jobs"), "html.parser")
    return [x.get_text(strip=True).split("·")[0].strip() for x in doc.select('a[href^="/jobs/"] h2 + p')]

def directory():
    return [json.loads(line) for line in get(DIRECTORY).splitlines() if line.strip()]

def select(boards, rows, names, state, limit=360, performance=None):
    known = {key(v) for _,slug,name in boards for v in (slug,name)}
    local = {key(n):n for n in names}
    pool = {}
    for item in rows:
        slug, src = item.get("slug"), item.get("provider")
        if (src not in ("ashby","lever","greenhouse") or item.get("status")!="ok"
            or not isinstance(slug,str) or not re.fullmatch("[A-Za-z0-9_-]{1,80}",slug)):
            continue
        k = key(slug)
        if k and k not in known and "hevo" not in k:
            pool.setdefault(k,[src,slug,local.get(k,slug)])
    counts["Directory employers beyond fixed list"] = len(pool)
    def yield_score(k):
        c=(performance or {}).get(":".join(pool[k][:2]),{})
        return (c.get("new",0)*3+c.get("forms",0))/(100+c.get("rows",0))
    order = sorted(pool,key=lambda k:(k not in local, -yield_score(k), not state.get(k,{}).get("relevant"),
                                      state.get(k,{}).get("last",""),k))
    return [pool[k] for k in order[:limit]]

def expand(boards,data,failures):
    cache = data/"discovery.json"
    state = json.loads(cache.read_text(encoding="utf8")) if cache.exists() else {}
    from search_insights import startups, discover
    with ThreadPoolExecutor(4) as pool:
        tasks = {f.__name__:pool.submit(f) for f in (directory,india,bangalore,startups)}
        for name,future in tasks.items():
            try:
                result = future.result()
                if not result:
                    raise ValueError("empty index")
                state[name] = result
            except Exception as e:
                failures.append(f"{name} discovery: {e}")
    names = state.get("india",[])+state.get("bangalore",[])
    local = discover(boards,state,names)
    counts["India index boards"] = len(local)
    extra = local + select(boards+local,state.get("directory",[]),names+state.get("startups",[]),
                           state.setdefault("history",{}),performance=state.get("performance"))
    counts["Additional boards attempted"] = len(extra)
    return extra,state

def save(data,state):
    with NamedTemporaryFile("w",dir=data,delete=False,encoding="utf8") as f:
        json.dump(state,f)
    Path(f.name).replace(data/"discovery.json")

ENGINEERING_TITLE = r"\b(?:product engineer|platform engineer|founding engineer|member of technical staff|technology analyst|application developer|systems? engineer|programmer analyst|technical associate|cloud developer|development engineer)\b"
MODEL_TITLE = r"\b(?:data scientist|applied scientist)\b"


def engineering(title,description):
    if re.search(MODEL_TITLE, title, re.I):
        return all(re.search(pattern, description, re.I) for pattern in (
            r"\b(?:python|pytorch|tensorflow)\b",
            r"\b(?:deep learning|machine learning|ML)\b",
            r"\b(?:train(?:ed|ing)?|fine[- ]tun(?:e|ed|ing))\b",
            r"\bmodels?\b[^.!?\n]{0,65}\bproduction\b|\bdeploy(?:ed|ing)?\b[^.!?\n]{0,50}\bmodels?\b"))
    if not re.search(ENGINEERING_TITLE,title,re.I):
        return False
    return (bool(re.search(r"\b(?:software|api[s]?|microservices|backend|full.stack|distributed systems|web applications|coding)\b",description,re.I))
            and bool(re.search(r"\b(?:java|python|spring|golang|typescript|javascript|programming|c\+\+)\b",description,re.I)))

def dashboard():
    return "<details><summary>How the search narrowed down</summary><ul>" + "".join(
        f"<li>{label} · {value:,}</li>" for label,value in counts.items()) + "</ul></details>"
