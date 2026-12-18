"""Probe (embeddings): no log record on any logger (DEBUG and up) carries query text, over 300 random queries with
hits, misses, cache off, and failing queries (plan §8: user query text is never written to logs).
Exit 0 = correct, 1 = defect."""
import logging
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed: {exc}")
    sys.exit(1)


class Grab(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.blobs = []

    def emit(self, record):
        self.blobs.append(record.getMessage() + " " + repr(record.args) + " " + repr(vars(record)))


class D:
    def embed_documents(self, texts):
        return [[1.0] + [0.0] * 383 for _ in texts]

    def embed_query(self, text):
        return [1.0] + [0.0] * 383


class S:
    def embed_documents(self, texts):
        return [([1], [1.0]) for _ in texts]

    def embed_query(self, text):
        return [1], [1.0]


grab = Grab()
root = logging.getLogger()
root.addHandler(grab)
root.setLevel(logging.DEBUG)
logging.getLogger("microai.embed").setLevel(logging.DEBUG)
rng = random.Random(11)
secrets = [f"qx{rng.randrange(10**9):09d}zz" for _ in range(40)]
for cap in (0, 3, 50):
    qe = embed.QueryEmbedder(D(), S(), cache_size=cap)
    for _ in range(100):
        q = " ".join(rng.sample(secrets, 3))
        if rng.random() < 0.1:
            q = q + " " + "y" * embed.MAX_QUERY_CHARS        # over-long -> EmbedError
        try:
            qe.embed(q)
        except embed.EmbedError:
            pass
root.removeHandler(grab)
if not grab.blobs:
    print("DEFECT: no log records at all (AC6 requires hit/miss INFO logs on microai.embed)")
    sys.exit(1)
for b in grab.blobs:
    for s in secrets:
        if s in b:
            print(f"DEFECT: query text leaked into a log record: {b[:120]}")
            sys.exit(1)
print(f"OK: {len(grab.blobs)} log records, none carries query text")
sys.exit(0)
