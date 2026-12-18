"""Probe (embeddings, Verify attempt 2): evaluate validates the corpus once (fix round 1, D2 cost). On a 300-chunk
corpus with 12 questions, check_embedded_chunk runs once per corpus item plus once per returned result (is_hit), never
once per corpus item per question or mode; check_query_vectors runs once per question; a bad corpus item is refused
before the first query is embedded. Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
    from ingest.chunk import Chunk
    from eval import recall
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed / eval.recall: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

DIM, N, NQ, K = 384, 300, 12, 5
problems = []


def rec(i, part):
    return Chunk(chunk_id=f"c{i:05d}", doc_id="d-" + part, vendor="v", part=part, doc_type="reference_manual",
                 revision="r", page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t",
                 embed_text=f"t {i}", n_tokens=2, oversize=False, table_id=None, register_name=None,
                 register_address=None, source_sha256="0" * 64, parser_version="t").to_dict()


def vec(i):
    v = [0.0] * DIM
    v[i % DIM] = 1.0
    return tuple(v)


corpus = []
for i in range(N):
    r = rec(i, "A" if i % 2 else "B")
    corpus.append(embed.EmbeddedChunk(embed.point_id(r), r, vec(i), embed.SparseVector.from_pairs([i % 7, 100], [1.0, 0.5])))
embedded = []


class Dense:
    def embed_documents(self, texts): raise AssertionError("not used")
    def embed_query(self, text): embedded.append(text); return list(vec(len(text)))


class Sparse:
    def embed_documents(self, texts): raise AssertionError("not used")
    def embed_query(self, text): return [100], [1.0]


golden = [{"id": f"g{i}", "question": f"question number {i}", "part": "A" if i % 2 else "B",
           "expect": {"doc_id": "d-A", "page": 1}} for i in range(NQ)]
counts = {"chunk": 0, "query": 0}
orig_chunk, orig_query = recall.check_embedded_chunk, recall.check_query_vectors


def count_chunk(*a, **kw):
    counts["chunk"] += 1
    return orig_chunk(*a, **kw)


def count_query(*a, **kw):
    counts["query"] += 1
    return orig_query(*a, **kw)


recall.check_embedded_chunk, recall.check_query_vectors = count_chunk, count_query
try:
    details = recall.evaluate(golden, corpus, embed.QueryEmbedder(Dense(), Sparse(), cache_size=0), k=K)
    most = N + NQ * len(recall.MODES) * K
    first_run = counts["chunk"]
    if not N <= counts["chunk"] <= most:
        problems.append(f"check_embedded_chunk ran {counts['chunk']} times, expected {N}..{most}")
    if counts["query"] != NQ:
        problems.append(f"check_query_vectors ran {counts['query']} times, expected {NQ}")
    if len(details) != NQ:
        problems.append(f"{len(details)} details")
    # bad item refused before any embedding
    embedded.clear()
    bad = list(corpus)
    bad[-1] = embed.EmbeddedChunk(bad[-1].point_id, dict(bad[-1].record, page_start=0), bad[-1].dense, bad[-1].sparse)
    try:
        recall.evaluate(golden, bad, embed.QueryEmbedder(Dense(), Sparse(), cache_size=0), k=K)
        problems.append("bad corpus item accepted")
    except embed.EmbedError:
        if embedded:
            problems.append(f"{len(embedded)} queries embedded before the corpus was refused")
finally:
    recall.check_embedded_chunk, recall.check_query_vectors = orig_chunk, orig_query

if problems:
    print("DEFECT: " + " | ".join(problems))
    sys.exit(1)
print(f"OK: corpus validated once ({first_run} item checks for {N} chunks x {NQ} questions x 3 modes)")
