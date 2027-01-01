"""Run-local counters and persistent public listing details. Never cache eligibility."""
import hashlib
import json
import sqlite3
import time
from collections import Counter
from threading import Lock


class ListingCache:
    def __init__(self, directory, excluded):
        self.excluded = excluded
        self.counts = Counter()
        self.lock = Lock()
        self.db = sqlite3.connect(directory / "listing_cache.sqlite3", timeout=15, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS details (key TEXT PRIMARY KEY, stamp TEXT, checked REAL, body TEXT)")
        self.db.execute("DELETE FROM details WHERE checked < ?", (time.time()-7*86400,))
        self.db.commit()

    def count(self, label):
        with self.lock:
            self.counts[label] += 1

    def load(self, key, metadata, fetch, *, bulk=False):
        stamp = hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()
        now = time.time()
        with self.lock:
            hit = self.db.execute("SELECT stamp,checked,body FROM details WHERE key=?", (key,)).fetchone()
        if hit and hit[0] == stamp and 0 <= now-hit[1] < (86400 if bulk or metadata.get("updated_at") else 21600):
            self.count("Reused details")
            return json.loads(hit[2])
        self.count("Bulk rows parsed" if bulk else "Detail requests")
        value = fetch()
        if value:
            with self.lock, self.db:
                self.db.execute("INSERT OR REPLACE INTO details VALUES (?,?,?,?)",
                                (key, stamp, now, json.dumps(value)))
        return value

    def close(self):
        self.db.close()
