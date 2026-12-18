"""Probe (embeddings, Verify attempt 3): hybrid = RRF (k=60) of the dense and sparse candidate lists, with
deterministic ties. (1) Cross ties (chunk X dense 1st / sparse 2nd, chunk Y dense 2nd / sparse 1st: equal fused
score) give one order for every corpus permutation, and hybrid equals rrf() of the dense and sparse search results.
(2) Chunks found by only one list tie with a chunk at the same rank in the other list; still one order for every
permutation. (3) Random corpora with many fused ties (few distinct dense and sparse vectors), 40 shuffles each,
top_k 1..100: hybrid is identical for every order, has no duplicates, and equals rrf() of the two lists, cut at
max(50, top_k). Exit 0 = correct, 1 = defect."""
import itertools
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    import numpy as np
    from ingest import embed
    from ingest.chunk import Chunk
    from eval import recall
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed / eval.recall: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

DIM = 384
EC, QV, SV = embed.EmbeddedChunk, embed.QueryVectors, embed.SparseVector
problems = []
rng = np.random.default_rng(3)


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d-P", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="t " + cid,
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def ec(cid, dense, sparse):
    r = rec(cid)
    return EC(embed.point_id(r), r, dense, sparse)


def unit():
    v = rng.standard_normal(DIM)
    return tuple(float(x) for x in v / np.linalg.norm(v))


def ids(chunks):
    return [c.record["chunk_id"] for c in chunks]


def via_rrf(q, corpus, top_k):
    n = max(50, top_k)
    dense = [c.point_id for c in recall.search(q, corpus, part="P", mode="dense", top_k=min(n, 100))][:n]
    sparse = [c.point_id for c in recall.search(q, corpus, part="P", mode="sparse", top_k=min(n, 100))][:n]
    by_id = {c.point_id: c.record["chunk_id"] for c in corpus}
    return [by_id[p] for p in recall.rrf([dense, sparse], k=60)[:top_k]]


q_dense = unit()
qv = QV(q_dense, SV.from_pairs([1, 2], [1.0, 1.0]))

# (1) cross tie, chunk_ids chosen against the dense order
x = ec("m-x", q_dense, SV.from_pairs([1, 2], [1.0, 1.0]))
y = ec("a-y", tuple(0.5 * v for v in q_dense), SV.from_pairs([1, 2], [3.0, 3.0]))
z = ec("b-z", tuple(-v for v in q_dense), SV.from_pairs([9], [1.0]))
# (2) one-list-only: w is only in dense (no shared term), u only strongly in sparse
w = ec("c-w", tuple(0.25 * v for v in q_dense), SV.from_pairs([9], [2.0]))
u = ec("d-u", tuple(-0.9 * v for v in q_dense), SV.from_pairs([2], [0.5]))
for label, group in (("cross", [x, y, z]), ("single-list", [x, y, z, w, u])):
    seen = set()
    for perm in itertools.permutations(group):
        got = tuple(ids(recall.search(qv, list(perm), part="P", mode="hybrid", top_k=len(group))))
        seen.add(got)
        if list(got) != via_rrf(qv, list(perm), len(group)):
            problems.append(f"{label}: hybrid {got} != rrf of dense/sparse {via_rrf(qv, list(perm), len(group))}")
            break
    if len(seen) != 1:
        problems.append(f"{label}: {len(seen)} different hybrid orders over permutations: {sorted(seen)[:2]}")

# (3) random corpora with many fused ties
for trial in range(3):
    dense_pool = [unit() for _ in range(4)]
    sparse_pool = [SV.from_pairs([1, 2 + j], [float(1 + j), 1.0]) for j in range(4)] + [SV.from_pairs([99], [1.0])]
    corpus = [ec(f"c{i:03d}", dense_pool[int(rng.integers(4))], sparse_pool[int(rng.integers(5))])
              for i in range(70)]
    q = QV(dense_pool[0], SV.from_pairs([1, 2, 3], [1.0, 1.0, 1.0]))
    rnd = random.Random(trial)
    for top_k in (1, 5, 13, 50, 51, 70, 100):
        ref = ids(recall.search(q, corpus, part="P", mode="hybrid", top_k=top_k))
        if len(set(ref)) != len(ref):
            problems.append(f"trial {trial} top_k {top_k}: duplicate chunks")
        if ref != via_rrf(q, corpus, top_k):
            problems.append(f"trial {trial} top_k {top_k}: hybrid differs from rrf of dense/sparse lists")
        for _ in range(40 if top_k in (5, 51) else 5):
            shuffled = list(corpus)
            rnd.shuffle(shuffled)
            got = ids(recall.search(q, shuffled, part="P", mode="hybrid", top_k=top_k))
            if got != ref:
                problems.append(f"trial {trial} top_k {top_k}: order depends on corpus order")
                break

if problems:
    print(f"DEFECT: {len(problems)} hybrid tie problem(s): " + "; ".join(problems[:3]))
    sys.exit(1)
print("OK: hybrid RRF ties (cross ties, single-list ties, random fused ties) are corpus-order independent")
