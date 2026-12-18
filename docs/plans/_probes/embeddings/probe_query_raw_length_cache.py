"""Probe (embeddings, Verify attempt 2): raw query length vs the cache (fix round 1, O2). With "hello world" cached:
a raw query of exactly MAX_QUERY_CHARS that normalizes to it is a hit; one more space -> EmbedError although its
normalized form is cached; whitespace-only over the limit, whitespace-only, a 20 MB query and a str subclass -> EmbedError.
Refused queries change no counter, no cache entry, and call no backend; the cache never holds a key over the limit.
Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

DIM = 384
L = embed.MAX_QUERY_CHARS
calls = []
problems = []


class Dense:
    def embed_documents(self, texts): raise AssertionError("not used")
    def embed_query(self, text): calls.append(text); return [0.5] + [0.0] * (DIM - 1)


class Sparse:
    def embed_documents(self, texts): raise AssertionError("not used")
    def embed_query(self, text): return [1], [1.0]


qe = embed.QueryEmbedder(Dense(), Sparse(), cache_size=4)
first = qe.embed("hello world")
at_limit = "hello" + " " * (L - 10) + "world"
try:
    if qe.embed(at_limit) is not first:
        problems.append("raw == limit: not served from the cache")
except Exception as exc:
    problems.append(f"raw == limit: {type(exc).__name__}: {str(exc)[:60]}")
if qe.stats() != {"hits": 1, "misses": 1, "size": 1, "capacity": 4} or len(calls) != 1:
    problems.append(f"after hit: {qe.stats()} calls={len(calls)}")
before = (qe.stats(), list(qe._cache), len(calls))
S = type("S", (str,), {})
for label, query in (("limit + 1 (normalized form cached)", at_limit + " "), ("whitespace-only over limit", " " * (L + 1)),
                     ("whitespace-only", " \t\n"), ("20 MB", "x" * 20_000_000), ("str subclass", S("hello world"))):
    try:
        qe.embed(query)
        problems.append(f"{label}: accepted")
    except embed.EmbedError:
        pass
    except Exception as exc:
        problems.append(f"{label}: {type(exc).__name__}")
    if (qe.stats(), list(qe._cache), len(calls)) != before:
        problems.append(f"{label}: state changed {qe.stats()}")
if any(len(key) > L for key in qe._cache):
    problems.append("cache key over the limit")
try:
    if embed.normalize_query("a" * L) != "a" * L:
        problems.append("normalize_query changed a limit-length query")
except Exception as exc:
    problems.append(f"normalize_query at limit: {type(exc).__name__}")

if problems:
    print("DEFECT: " + " | ".join(problems[:6]))
    sys.exit(1)
print("OK: raw length checked before the cache; refused queries leave counters, cache and backends untouched")
