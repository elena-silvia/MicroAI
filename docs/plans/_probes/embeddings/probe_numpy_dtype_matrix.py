"""Probe (embeddings, Verify attempt 1): NumPy inputs of every dtype to SparseVector.from_pairs and to embed_chunks /
QueryEmbedder backends. Accepted (converted to plain Python int/float): integer arrays of every int/uint width as
sparse indices, float16/32/64 and int arrays as values and dense rows. Refused with EmbedError: np.bool_ (indices,
values, dense), float indices (even 1.0), complex, negative int8 index, uint64 > 2^32-1, float16 overflow to inf,
0-d arrays, nested lists, 2-D rows, object arrays holding bool, a 10^7-entry sparse vector (refused before copying).
Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    import numpy as np
    from ingest import embed
    from ingest.chunk import Chunk
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

DIM = 384
F = embed.SparseVector.from_pairs
problems = []


def ok(name, fn, check):
    try:
        out = fn()
    except Exception as exc:  # an accepted case must not raise
        problems.append(f"{name}: raised {type(exc).__name__}: {exc}")
        return
    if not check(out):
        problems.append(f"{name}: bad result {out!r}"[:160])


def bad(name, fn):
    try:
        fn()
    except embed.EmbedError:
        return
    except Exception as exc:  # wrong exception type
        problems.append(f"{name}: {type(exc).__name__} instead of EmbedError")
        return
    problems.append(f"{name}: accepted")


def plain(sv, idx, val):
    return (sv.indices == idx and sv.values == val and all(type(i) is int for i in sv.indices)
            and all(type(v) is float for v in sv.values))


for dt in (np.int8, np.int16, np.int32, np.int64, np.uint8, np.uint16, np.uint32, np.uint64):
    for vt in (np.float16, np.float32, np.float64, np.int64):
        ok(f"idx {dt.__name__} val {vt.__name__}",
           lambda: F(np.array([7, 2], dtype=dt), np.array([1, 2], dtype=vt)), lambda sv: plain(sv, (2, 7), (2.0, 1.0)))
bad("idx bool_", lambda: F(np.array([True]), [1.0]))
bad("idx float 1.0", lambda: F(np.array([1.0]), [1.0]))
bad("idx float32 scalar", lambda: F([np.float32(1)], [1.0]))
bad("idx int8 negative", lambda: F(np.array([-1], dtype=np.int8), [1.0]))
bad("idx uint64 max", lambda: F(np.array([2 ** 64 - 1], dtype=np.uint64), [1.0]))
bad("idx 0-d array", lambda: F(np.array(3), [1.0]))
bad("idx of 0-d arrays", lambda: F([np.array(3)], [1.0]))
bad("idx nested list", lambda: F([[1]], [1.0]))
bad("idx 2-D", lambda: F(np.array([[1, 2]]), np.array([[1.0, 2.0]])))
bad("idx object array with bool", lambda: F(np.array([1, True], dtype=object), [1.0, 2.0]))
bad("val bool_", lambda: F([1], np.array([True])))
bad("val complex", lambda: F([1], np.array([1 + 0j])))
bad("val float16 inf", lambda: F([1], np.array([np.inf], dtype=np.float16)))
bad("val nan float32", lambda: F([1], np.array([np.nan], dtype=np.float32)))
bad("huge sparse 10^7", lambda: F(np.arange(10 ** 7), np.ones(10 ** 7)))
ok("max sparse entries", lambda: F(np.arange(embed.MAX_SPARSE_ENTRIES), np.ones(embed.MAX_SPARSE_ENTRIES)),
   lambda sv: len(sv.indices) == embed.MAX_SPARSE_ENTRIES)


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text=f"t {cid}",
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


class Backends:
    def __init__(self, dense_row, sparse_row):
        self.dense_row, self.sparse_row = dense_row, sparse_row

    def dense(self):
        outer = self

        class D:
            def embed_documents(self, texts):
                return np.stack([outer.dense_row] * len(texts)) if isinstance(outer.dense_row, np.ndarray) and \
                    outer.dense_row.ndim == 1 else [outer.dense_row] * len(texts)

            def embed_query(self, text):
                return outer.dense_row
        return D()

    def sparse(self):
        outer = self

        class S:
            def embed_documents(self, texts):
                return [outer.sparse_row] * len(texts)

            def embed_query(self, text):
                return outer.sparse_row
        return S()


good_sparse = (np.array([5, 1], dtype=np.int64), np.array([0.5, 1.5], dtype=np.float32))
for dt in (np.float16, np.float32, np.float64, np.int8, np.int64, np.uint8):
    b = Backends(np.ones(DIM, dtype=dt), good_sparse)
    ok(f"embed_chunks dense {dt.__name__}",
       lambda: embed.embed_chunks([rec("a"), rec("b")], dense=b.dense(), sparse=b.sparse()),
       lambda out: all(type(x) is float and x == 1.0 for e in out for x in e.dense) and
       out[0].sparse.indices == (1, 5) and out[0].sparse.values == (1.5, 0.5))
    ok(f"query dense {dt.__name__}", lambda: embed.QueryEmbedder(b.dense(), b.sparse(), cache_size=0).embed("q"),
       lambda qv: all(type(x) is float for x in qv.dense) and len(qv.dense) == DIM)
for name, row in [("bool_", np.ones(DIM, dtype=np.bool_)), ("complex", np.ones(DIM, dtype=complex)),
                  ("2-D (1,384)", np.ones((1, DIM))), ("(384,1)", np.ones((DIM, 1))), ("0-d", np.array(1.0)),
                  ("nested list", [[1.0]] * DIM), ("float16 inf", np.full(DIM, np.inf, dtype=np.float16)),
                  ("383 dims", np.ones(DIM - 1, dtype=np.float32)), ("10^7 dims", np.ones(10 ** 7, dtype=np.int8))]:
    b = Backends(row, good_sparse)
    bad(f"embed_chunks dense {name}", lambda: embed.embed_chunks([rec("a")], dense=b.dense(), sparse=b.sparse()))
    bad(f"query dense {name}", lambda: embed.QueryEmbedder(b.dense(), b.sparse(), cache_size=0).embed("q"))
for name, sp in [("bool_ idx", (np.array([True]), np.array([1.0]))), ("float idx", (np.array([1.0]), np.array([1.0]))),
                 ("3-tuple", (np.array([1]), np.array([1.0]), np.array([1.0]))), ("0-d pair", np.array(1))]:
    b = Backends(np.ones(DIM, dtype=np.float32), sp)
    bad(f"embed_chunks sparse {name}", lambda: embed.embed_chunks([rec("a")], dense=b.dense(), sparse=b.sparse()))
    bad(f"query sparse {name}", lambda: embed.QueryEmbedder(b.dense(), b.sparse(), cache_size=0).embed("q"))

if problems:
    print(f"DEFECT: {len(problems)} problem(s); first: {problems[0]}")
    sys.exit(1)
print("OK: NumPy dtype matrix (sparse, dense, query) accepted/refused as specified")
