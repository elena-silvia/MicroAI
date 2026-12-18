"""Probe (embeddings, Verify attempt 3): a dense score that overflows (inf) or becomes NaN (inf - inf) raises
EmbedError in dense and hybrid mode wherever the row sits: rows 0, 2047, 2048, 4095 and 4096 of a 4097-row corpus
(first, last of block 1, first of block 2, last of block 2, alone in block 3). Sparse mode on the same corpus still
ranks. It is still EmbedError (not FloatingPointError) under np.seterr(all="raise"), and NumPy's global error state
is unchanged afterwards. Exit 0 = correct, 1 = defect."""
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


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d-P", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="t " + cid,
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def ec(cid, dense):
    r = rec(cid)
    return EC(embed.point_id(r), r, dense, SP)


query = QV(tuple([1e200] * DIM), SP)
small = tuple([1e-3] * DIM)                                         # 384 * 1e-3 * 1e200: finite
rows = {"inf": tuple([1e200] * DIM),                                # 1e400: overflow to inf
        "nan": tuple([1e200] * (DIM // 2) + [-1e200] * (DIM // 2))}  # inf + (-inf) = NaN
base = [ec(f"f{i:06d}", small) for i in range(4097)]


def expect_error(label, corpus, mode):
    try:
        recall.search(query, corpus, part="P", mode=mode, top_k=1)
        problems.append(f"{label} {mode}: no error")
    except embed.EmbedError:
        pass
    except Exception as exc:
        problems.append(f"{label} {mode}: {type(exc).__name__} instead of EmbedError")


try:
    recall.search(query, base, part="P", mode="dense", top_k=1)     # control: no bad row -> ranks
except Exception as exc:
    problems.append(f"control corpus: {type(exc).__name__}: {str(exc)[:60]}")

for kind, bad in rows.items():
    for pos in (0, 2047, 2048, 4095, 4096):
        corpus = list(base)
        corpus[pos] = ec("zz", bad)
        for mode in ("dense", "hybrid"):
            expect_error(f"{kind} at row {pos}", corpus, mode)
        if pos == 4096:
            try:
                recall.search(query, corpus, part="P", mode="sparse", top_k=1)
            except Exception as exc:
                problems.append(f"{kind} sparse (unaffected): {type(exc).__name__}")

before = np.geterr()
old = np.seterr(all="raise")
try:
    corpus = list(base[:2049])
    corpus[2048] = ec("zz", rows["inf"])
    expect_error("seterr raise, inf at row 2048", corpus, "dense")
    tiny = QV(tuple([1e-200] * DIM), SP)                             # underflow only: must still rank
    try:
        recall.search(tiny, [ec("a", tuple([1e-200] * DIM))], part="P", mode="dense", top_k=1)
    except Exception as exc:
        problems.append(f"seterr raise, underflow: {type(exc).__name__}")
    if np.geterr() != {"divide": "raise", "over": "raise", "under": "raise", "invalid": "raise"}:
        problems.append(f"search changed the caller's NumPy error state: {np.geterr()}")
finally:
    np.seterr(**old)
if np.geterr() != before:
    problems.append("NumPy error state not restored")

if problems:
    print(f"DEFECT: {len(problems)} problem(s): " + "; ".join(problems[:3]))
    sys.exit(1)
print("OK: inf/NaN dense scores raise EmbedError in every 2048-row block (dense, hybrid), also under seterr raise")
