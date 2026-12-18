"""Probe (embeddings, Verify attempt 3): dense scores do not depend on row position or on the 2048-row blocks (build 3,
D3). (1) Through `search` (dense, hybrid): bit-identical dense vectors placed on both sides of block boundaries
(rows 0/1, 2047, 2048, 4095, 4096) in corpora of exactly 2048, 2049, 4096 and 4097 rows come out in chunk_id
ascending order, whatever their row order. (2) A row scored alone gives the same bits as at rows 0, 1, 2047, 2048,
2049, 4095 and 4096 of 2049- and 4097-row corpora (one row per kind), for float64 unit vectors, float32-derived vectors, and very large
and very small magnitudes. Exit 0 = correct, 1 = defect."""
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
SP = SV.from_pairs([1], [1.0])
problems = []
rng = np.random.default_rng(20261218)


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d-P", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="t " + cid,
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def ec(cid, dense):
    r = rec(cid)
    return EC(embed.point_id(r), r, dense, SP)


def tup(v):
    return tuple(float(x) for x in v)


def unit():
    v = rng.standard_normal(DIM)
    return v / np.linalg.norm(v)


q = tup(unit())
tie = tup(unit().astype(np.float32))          # float32-derived, not exactly representable sums
filler_vec = tup(-0.5 * np.asarray(q))          # strictly lower score than any tie row
filler = [ec(f"f{i:06d}", filler_vec) for i in range(4097)]

# (1) public search: ties straddling block boundaries; tie names chosen so chunk_id order is the reverse of row order
for size, rows in ((2048, (2047, 0)), (2048, (2047, 1)), (2049, (2048, 2047)), (2049, (0, 2048)),
                   (4096, (4095, 2048, 2047, 0)), (4097, (4096, 4095, 2048, 1))):
    corpus = list(filler[:size])
    names = []
    for j, row in enumerate(rows):
        names.append(f"a{j}")
        corpus[row] = ec(f"a{j}", tie)
    for mode in ("dense", "hybrid"):
        try:
            got = [c.record["chunk_id"] for c in recall.search(QV(q, SP), corpus, part="P", mode=mode,
                                                                 top_k=len(rows) + 1)]
        except Exception as exc:
            problems.append(f"search size {size} rows {rows} {mode}: {type(exc).__name__}: {str(exc)[:60]}")
            continue
        if got[:len(rows)] != sorted(names) or not got[-1].startswith("f"):
            problems.append(f"search size {size} rows {rows} {mode}: {got}")

# (2) bitwise position invariance of a row's score
kinds = {
    "f64": lambda: tup(unit()),
    "f32": lambda: tup(unit().astype(np.float32)),
    "big": lambda: tup(rng.standard_normal(DIM) * 1e150),
    "tiny": lambda: tup(rng.standard_normal(DIM) * 1e-160),
}
for kind, make in kinds.items():
    probe_rows = [make()]
    alone = [recall._row_scores([p], q)[0] for p in probe_rows]
    for size in (2049, 4097):
        others = [make() for _ in range(size)]
        for pos in sorted({0, 1, 2047, 2048, 2049, 4095, 4096} & set(range(size))):
            for p, a in zip(probe_rows, alone):
                rows = list(others)
                rows[pos] = p
                s = recall._row_scores(rows, q)[pos]
                if s != a:
                    problems.append(f"{kind} size {size} row {pos}: {s!r} != alone {a!r}")

if problems:
    print(f"DEFECT: {len(problems)} position-dependent result(s): " + "; ".join(problems[:3]))
    sys.exit(1)
print("OK: ties across 2048-row block boundaries ordered by chunk_id; row scores bit-identical at every position")
