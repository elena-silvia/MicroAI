"""Probe (embeddings, Verify attempt 3): dense ranking matches a straightforward float64 reference. For corpora of
2100 rows (crossing the 2048-row block) with exact duplicates, near-duplicates (1e-9 noise) and random unit vectors,
float64 and float32-derived, the dense top 100 equals the order by (-math.fsum(d*q), chunk_id). A difference is
allowed only between two chunks whose reference scores are within 1e-12. Exact duplicates come out contiguous, in
chunk_id order. Exit 0 = correct, 1 = defect."""
import math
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

DIM, N, TOP = 384, 2100, 100
EC, QV, SV = embed.EmbeddedChunk, embed.QueryVectors, embed.SparseVector
SP = SV.from_pairs([1], [1.0])
problems = []
rng = np.random.default_rng(5)


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d-P", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="t " + cid,
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def unit(f32):
    v = rng.standard_normal(DIM)
    v = v / np.linalg.norm(v)
    return tuple(float(x) for x in (v.astype(np.float32) if f32 else v))


for trial in range(4):
    f32 = trial % 2 == 1
    q = unit(f32)
    near = tuple(float(x) for x in (0.9 * np.asarray(q) + 0.1 * np.asarray(unit(f32))))   # high-scoring seed
    vecs = []
    for _ in range(N):
        r = rng.random()
        if r < 0.1:
            vecs.append(near)
        elif r < 0.4:
            vecs.append(tuple(float(x) for x in np.asarray(near) + rng.standard_normal(DIM) * 1e-9))
        else:
            vecs.append(unit(f32))
    ids = [f"c{i:05d}" for i in rng.permutation(N)]
    corpus = []
    for cid, v in zip(ids, vecs):
        r = rec(cid)
        corpus.append(EC(embed.point_id(r), r, v, SP))
    ref = {c.record["chunk_id"]: math.fsum(x * y for x, y in zip(c.dense, q)) for c in corpus}
    try:
        got = [c.record["chunk_id"] for c in recall.search(QV(q, SP), corpus, part="P", mode="dense", top_k=TOP)]
    except Exception as exc:
        problems.append(f"trial {trial}: {type(exc).__name__}: {str(exc)[:60]}")
        continue
    want = sorted(ref, key=lambda k: (-ref[k], k))[:TOP]
    for pos, (a, b) in enumerate(zip(got, want)):
        if a != b and abs(ref[a] - ref[b]) > 1e-12:
            problems.append(f"trial {trial} ({'f32' if f32 else 'f64'}) rank {pos}: {a} ({ref[a]!r}) vs {b} ({ref[b]!r})")
            break
    dups = {c.record["chunk_id"] for c in corpus if c.dense == near}
    idx = [i for i, cid in enumerate(got) if cid in dups]
    if [got[i] for i in idx] != sorted(got[i] for i in idx) or (idx and idx != list(range(idx[0], idx[0] + len(idx)))):
        problems.append(f"trial {trial}: exact duplicates not contiguous in chunk_id order")

if problems:
    print(f"DEFECT: {len(problems)} ranking difference(s) vs float64 reference: " + "; ".join(problems[:3]))
    sys.exit(1)
print(f"OK: dense top {TOP} matches the math.fsum float64 reference (4 trials x {N} rows, float64 and float32)")
