"""Probe (embeddings, Verify attempt 1): retrieval edge cases. (1) All-tied corpora (equal dense and sparse scores)
shuffled 30 ways: every mode returns the same top_k, ordered by chunk_id ascending. (2) A part with exactly one chunk:
dense and hybrid return it; sparse returns it only if it shares a query term. (3) BM25 with df = N (term in every
chunk): idf = ln(1 + 0.5/(N + 0.5)) > 0, so chunks still rank by document weight; a rare term outranks a common term
with the same weight. (4) rrf ties keep first-appearance order; empty rankings give []. (5) A part not in the corpus
gives []. Exit 0 = correct, 1 = defect."""
import math
import random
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

DIM = 384
problems = []


def rec(cid, part="P"):
    return Chunk(chunk_id=cid, doc_id="d-" + part, vendor="v", part=part, doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text=f"t {cid}",
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def vec(*lead):
    return tuple(float(x) for x in list(lead) + [0.0] * (DIM - len(lead)))


def ec(cid, dense, sparse, part="P"):
    r = rec(cid, part)
    return embed.EmbeddedChunk(embed.point_id(r), r, dense, embed.SparseVector.from_pairs(list(sparse),
                                                                                            list(sparse.values())))


def ids(res):
    return [c.record["chunk_id"] for c in res]


q = embed.QueryVectors(vec(1.0), embed.SparseVector.from_pairs([1], [1.0]))

# (1) ties
tied = [ec(f"c{i:02d}", vec(0.6, 0.8), {1: 1.0, 9: 2.0}) for i in range(12)]
for mode in recall.MODES:
    outs = set()
    for seed in range(30):
        corpus = tied[:]
        random.Random(seed).shuffle(corpus)
        outs.add(tuple(ids(recall.search(q, corpus, part="P", mode=mode, top_k=5))))
    if outs != {("c00", "c01", "c02", "c03", "c04")}:
        problems.append(f"ties {mode}: {sorted(outs)[:2]}")

# (2) one-chunk part, next to a bigger part
solo_hit = [ec("solo", vec(0.0, 1.0), {1: 0.3}, part="Q")] + tied
solo_miss = [ec("solo", vec(0.0, 1.0), {7: 0.3}, part="Q")] + tied
for mode in recall.MODES:
    if ids(recall.search(q, solo_hit, part="Q", mode=mode, top_k=5)) != ["solo"]:
        problems.append(f"one-chunk part {mode} (shared term) wrong")
for mode in recall.MODES:
    want = [] if mode == "sparse" else ["solo"]
    if ids(recall.search(q, solo_miss, part="Q", mode=mode, top_k=5)) != want:
        problems.append(f"one-chunk part {mode} (no shared term) != {want}")

# (3) BM25 df = N
for n in (1, 2, 5, 40):
    docs = [ec(f"d{i:02d}", vec(1.0), {1: 0.1 * (i + 1)}) for i in range(n)]
    got = ids(recall.search(q, docs, part="P", mode="sparse", top_k=min(n, 100)))
    if got != [f"d{i:02d}" for i in reversed(range(n))]:
        problems.append(f"df=N n={n}: not ranked by doc weight: {got[:4]}")
    if not math.log(1 + 0.5 / (n + 0.5)) > 0:
        problems.append("idf formula not positive")
common = [ec(f"x{i:02d}", vec(1.0), {1: 1.0}) for i in range(9)] + [ec("rare", vec(1.0), {2: 1.0})]
q2 = embed.QueryVectors(vec(1.0), embed.SparseVector.from_pairs([1, 2], [1.0, 1.0]))
if ids(recall.search(q2, common, part="P", mode="sparse", top_k=1)) != ["rare"]:
    problems.append("rare term does not outrank a term in every chunk")

# (4) rrf
for rankings, want in [([["a", "b"], ["b", "a"]], ["a", "b"]), ([["b", "a"], ["a", "b"]], ["b", "a"]),
                       ([], []), ([[], []], []), ([[], ["z"]], ["z"]), ([["a"], ["b"]], ["a", "b"])]:
    got = recall.rrf(rankings)
    if got != want:
        problems.append(f"rrf {rankings} -> {got}, want {want}")

# (5) unknown part
for mode in recall.MODES:
    if recall.search(q, tied, part="NOPE", mode=mode, top_k=5) != []:
        problems.append(f"unknown part {mode} not empty")

if problems:
    print(f"DEFECT: {len(problems)} problem(s); first: {problems[0]}")
    sys.exit(1)
print("OK: ties, one-chunk parts, BM25 df=N, rrf ties and unknown parts behave as specified")
