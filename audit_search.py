"""Read local decision history. No requests or changes to the phone shortlist."""
from pathlib import Path
import sqlite3
import argparse
from contextlib import closing

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--find",help="Search title, company, location, reason or source")
    parser.add_argument("--run",help="Run timestamp prefix, e.g. 2026-12-30")
    parser.add_argument("--limit",type=int,default=25)
    parser.add_argument("--sources",action="store_true")
    args = parser.parse_args()
    path=Path(__file__).parent/"data/decisions.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        run=db.execute("SELECT max(run) FROM decisions WHERE run LIKE ?",((args.run or "")+"%",)).fetchone()[0]
        if not run:
            parser.error("No matching search")
        print(run)
        if args.find:
            rows=db.execute("""SELECT company,title,location,reason,source,url FROM decisions
                WHERE run=? AND instr(lower(company||' '||title||' '||location||' '||reason||' '||source),lower(?))>0
                ORDER BY company,title LIMIT ?""",(run,args.find,args.limit))
        elif args.sources:
            print("Source | collected | displayed | new")
            rows=db.execute("""SELECT source,count(*),sum(reason in ('Existing','New')),sum(reason='New')
                FROM decisions WHERE run=? GROUP BY source ORDER BY 4 DESC,3 DESC,2 DESC LIMIT ?""",(run,args.limit))
        else:
            rows=db.execute("SELECT reason,count(*) FROM decisions WHERE run=? GROUP BY reason ORDER BY 2 DESC",(run,))
        for row in rows:
            print(" | ".join(map(str,row)))

if __name__=="__main__":
    main()
