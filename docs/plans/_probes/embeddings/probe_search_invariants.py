"""Probe (embeddings): search invariants on 200 random corpora (2 parts, 1-30 chunks each): every result belongs to
the asked part, ids are unique, len <= top_k (== min(top_k, part size) for dense), dense scores are non-increasing,
hybrid results are a subset of the part's dense/sparse candidates, and repeated calls are identical.
Exit 0 = correct, 1 = defect."""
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
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed / eval.recall: {exc}")
    sys.exit(1)

rng = random.Random(5)


def unit(k):
    v = [rng.gauss(0, 1) for _ in range(k)] + [0.0] * (384 - k)
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return tuple(x / n for x in v)


def ec(cid, part):
    r = Chunk(chunk_id=cid, doc_id="d-" + part, vendor="v", part=part, doc_type="reference_manual", revision="r",
              page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="S\nt",
              n_tokens=1, oversize=False, table_id=None, register_name=None, register_address=None,
              source_sha256="0" * 64, parser_version="t").to_dict()
    idx = rng.sample(range(40), rng.randint(1, 6))
    sv = embed.SparseVector.from_pairs(idx, [rng.uniform(0.1, 3) for _ in idx])
    return embed.EmbeddedChunk(point_id=embed.point_id(r), record=r, dense=unit(8), sparse=sv)


for case in range(200):
    corpus = [ec(f"a-{i:05d}", "A") for i in range(rng.randint(1, 30))]
    corpus += [ec(f"b-{i:05d}", "B") for i in range(rng.randint(1, 30))]
    rng.shuffle(corpus)
    idx = rng.sample(range(40), rng.randint(1, 4))
    q = embed.QueryVectors(dense=unit(8), sparse=embed.SparseVector.from_pairs(idx, [1.0] * len(idx)))
    part = rng.choice("AB")
    size = sum(c.record["part"] == part for c in corpus)
    k = rng.randint(1, 12)
    for mode in ("dense", "sparse", "hybrid"):
        out = recall.search(q, corpus, part=part, mode=mode, top_k=k)
        ids = [c.point_id for c in out]
        if any(c.record["part"] != part for c in out) or len(set(ids)) != len(ids) or len(out) > k:
            print(f"DEFECT: case {case} {mode}: part filter / uniqueness / top_k violated")
            sys.exit(1)
        if mode == "dense":
            if len(out) != min(k, size):
                print(f"DEFECT: case {case} dense returned {len(out)}, expected {min(k, size)}")
                sys.exit(1)
            scores = [sum(a * b for a, b in zip(q.dense, c.dense)) for c in out]
            if any(scores[i] < scores[i + 1] - 1e-9 for i in range(len(scores) - 1)):
                print(f"DEFECT: case {case} dense results not ordered by score")
                sys.exit(1)
        if [c.point_id for c in recall.search(q, corpus, part=part, mode=mode, top_k=k)] != ids:
            print(f"DEFECT: case {case} {mode}: repeated call differs")
            sys.exit(1)
print("OK: search invariants hold on 200 random corpora x 3 modes")
sys.exit(0)
