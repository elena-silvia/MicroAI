"""Probe (embeddings, Verify attempt 2): the shared whole-item validators (fix round 1, D2). (1) Subclasses of
EmbeddedChunk, QueryVectors, SparseVector, dict (record), tuple/float (dense), int (sparse index) are refused with
EmbedError by search and is_hit alike; NumPy float32/float64 scalars in a hand-built dense tuple are refused (float64 is
a float subclass). (2) A record mutated after embedding is caught at the next call: identity change (point id no longer
matches), page_start 0, a deleted key, a dense tuple swapped for a list via object.__setattr__; an unsorted hand-built
SparseVector is refused. Exit 0 = correct, 1 = defect."""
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


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d-P", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="t " + cid,
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def vec(*lead):
    return tuple(float(x) for x in list(lead) + [0.0] * (DIM - len(lead)))


def sv():
    return SV.from_pairs([1], [1.0])


def good(cid="a"):
    r = rec(cid)
    return EC(embed.point_id(r), r, vec(1.0), sv())


Q = QV(vec(1.0), sv())
EXPECT = {"doc_id": "d-P", "page": 1}


def expect_embed_error(label, fn):
    try:
        fn()
    except embed.EmbedError:
        return
    except Exception as exc:
        problems.append(f"{label}: {type(exc).__name__} instead of EmbedError: {str(exc)[:80]}")
        return
    problems.append(f"{label}: accepted")


def both(label, item):
    """item must be refused as a corpus item (search, every mode) and as a result (is_hit)."""
    for mode in recall.MODES:
        expect_embed_error(f"{label} search {mode}", lambda: recall.search(Q, [item], part="P", mode=mode, top_k=1))
    expect_embed_error(f"{label} is_hit", lambda: recall.is_hit(EXPECT, [item]))


class EC2(EC): pass
class QV2(QV): pass
class SV2(SV): pass
class D2(dict): pass
class F2(float): pass
class T2(tuple): pass
class I2(int): pass


r = rec("x")
pid = embed.point_id(r)
both("EmbeddedChunk subclass", EC2(pid, r, vec(1.0), sv()))
both("SparseVector subclass in chunk", EC(pid, r, vec(1.0), SV2((1,), (1.0,))))
both("dict subclass record", EC(pid, D2(r), vec(1.0), sv()))
both("float subclass in dense", EC(pid, r, (F2(1.0),) + vec()[1:], sv()))
both("tuple subclass dense", EC(pid, r, T2(vec(1.0)), sv()))
both("int subclass sparse index", EC(pid, r, vec(1.0), SV((I2(1),), (1.0,))))
both("np.float64 dense values", EC(pid, r, tuple(np.float64(x) for x in vec(1.0)), sv()))
both("unsorted hand-built SparseVector", EC(pid, r, vec(1.0), SV((2, 1), (1.0, 1.0))))
for label, q in (("QueryVectors subclass", QV2(Q.dense, Q.sparse)),
                 ("SparseVector subclass in query", QV(Q.dense, SV2((1,), (1.0,)))),
                 ("np.float32 query dense", QV(tuple(np.float32(x) for x in Q.dense), Q.sparse)),
                 ("bool sparse index in query", QV(Q.dense, SV((True,), (1.0,))))):
    for mode in recall.MODES:
        expect_embed_error(f"{label} {mode}", lambda: recall.search(q, [good()], part="P", mode=mode, top_k=1))

# mutation after embedding is caught at the next call
c = good("m"); c.record["chunk_id"] = "m2"; both("identity mutated after embedding", c)
c = good("m"); c.record["page_start"] = 0; both("page_start mutated to 0", c)
c = good("m"); del c.record["register_name"]; both("key deleted after embedding", c)
c = good("m"); object.__setattr__(c, "dense", list(vec(1.0))); both("dense swapped for a list", c)

# control: a valid chunk still works in every mode and as a result
for mode in recall.MODES:
    try:
        got = recall.search(Q, [good()], part="P", mode=mode, top_k=1)
        if [x.record["chunk_id"] for x in got] != ["a"]:
            problems.append(f"control search {mode}: {got!r:.80}")
    except Exception as exc:
        problems.append(f"control search {mode}: {type(exc).__name__}: {str(exc)[:80]}")
if recall.is_hit(EXPECT, [good()]) is not True:
    problems.append("control is_hit: not a hit")

if problems:
    print("DEFECT: " + " | ".join(problems[:6]) + (f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""))
    sys.exit(1)
print("OK: subclasses, NumPy scalars, unsorted sparse and post-embedding mutations refused by search (3 modes) and is_hit")
