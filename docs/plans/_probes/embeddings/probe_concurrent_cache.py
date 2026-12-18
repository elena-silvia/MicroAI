"""Probe (embeddings, Verify attempt 1): QueryEmbedder under 8 threads x 300 lookups (20 keys, random extra
whitespace) at capacities 0, 1, 3, 50: no exception, every result is the vector of its own query, hits + misses ==
calls, backend calls == misses, size never above capacity (a watcher thread samples stats() throughout), no duplicate
cache keys, capacity 0 never stores (plan AC4/AC6; the web app serves concurrent requests).
Exit 0 = correct, 1 = defect."""
import random
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

DIM = 384
KEYS = [f"question {i}" for i in range(20)]
SLOT = {k: i for i, k in enumerate(KEYS)}


class Dense:
    def __init__(self):
        self.calls = 0
        self.lock = threading.Lock()

    def embed_documents(self, texts):
        raise AssertionError("not used")

    def embed_query(self, text):
        with self.lock:
            self.calls += 1
        v = [0.0] * DIM
        v[SLOT[text]] = 1.0
        return v


class Sparse:
    def embed_documents(self, texts):
        raise AssertionError("not used")

    def embed_query(self, text):
        return [SLOT[text]], [1.0]


problems = []
for cap in (0, 1, 3, 50):
    dense = Dense()
    qe = embed.QueryEmbedder(dense, Sparse(), cache_size=cap)
    calls, seen_max, stop = [0], [0], [False]
    count_lock = threading.Lock()

    def watcher():
        while not stop[0]:
            s = qe.stats()
            seen_max[0] = max(seen_max[0], s["size"])
            time.sleep(0.0005)

    def worker(seed):
        r = random.Random(seed)
        for _ in range(300):
            k = r.choice(KEYS)
            q = " " * r.randint(0, 2) + k.replace(" ", " \t" * r.randint(1, 2)) + "\n" * r.randint(0, 1)
            try:
                v = qe.embed(q)
                if v.dense[SLOT[k]] != 1.0 or v.sparse.indices != (SLOT[k],):
                    problems.append(f"cap {cap}: wrong vectors for {k!r}")
            except Exception as exc:  # any exception under concurrency is a defect
                problems.append(f"cap {cap}: {type(exc).__name__}: {exc}")
            with count_lock:
                calls[0] += 1

    w = threading.Thread(target=watcher)
    w.start()
    threads = [threading.Thread(target=worker, args=(cap * 100 + i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stop[0] = True
    w.join()
    s = qe.stats()
    if s["hits"] + s["misses"] != calls[0]:
        problems.append(f"cap {cap}: hits+misses {s['hits'] + s['misses']} != calls {calls[0]}")
    if dense.calls != s["misses"]:
        problems.append(f"cap {cap}: backend calls {dense.calls} != misses {s['misses']}")
    if s["size"] > cap or seen_max[0] > cap:
        problems.append(f"cap {cap}: size exceeded capacity (final {s['size']}, max seen {seen_max[0]})")
    if s["capacity"] != cap or (cap == 0 and (s["hits"] or s["size"])):
        problems.append(f"cap {cap}: stats {s}")
    keys = list(qe._cache)
    if len(keys) != len(set(keys)):
        problems.append(f"cap {cap}: duplicate cache keys")

if problems:
    print(f"DEFECT: {len(problems)} problem(s); first: {problems[0]}")
    sys.exit(1)
print("OK: 4 capacities x 8 threads x 300 lookups: counters consistent, capacity never exceeded, no duplicates")
