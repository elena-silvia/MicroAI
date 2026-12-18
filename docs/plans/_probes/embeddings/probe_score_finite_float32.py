"""Probe (embeddings, Verify attempt 2): score finiteness (fix round 1, D1) at the float32 boundary. (1) Backends
returning NumPy float32 at +-float32 max, the smallest float32 subnormal and 0 go through embed_chunks and
QueryEmbedder and rank in every mode without error (float32 products cannot overflow float64), ties by chunk_id.
(2) Float64 vectors that are finite but overflow: dense dot product -> EmbedError in dense and hybrid; a 10-term BM25
sum of 1e308 weights -> EmbedError in sparse and hybrid; +1e308 * -1e308 terms (inf - inf) -> EmbedError; the same
corpus in the unaffected mode still ranks. Exit 0 = correct, 1 = defect."""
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


class Dense32:
    def __init__(self, val): self.val = val
    def embed_documents(self, texts): return [np.full(DIM, self.val, dtype=np.float32) for _ in texts]
    def embed_query(self, text): return np.full(DIM, self.val, dtype=np.float32)


class Sparse32:
    def __init__(self, val): self.val = val
    def embed_documents(self, texts):
        return [(np.array([1, 2], dtype=np.int64), np.array([self.val, self.val], dtype=np.float32)) for _ in texts]
    def embed_query(self, text): return np.array([1, 2], dtype=np.int64), np.ones(2, dtype=np.int64)


f32 = np.finfo(np.float32)
for val in (f32.max, -f32.max, np.float32(f32.smallest_subnormal), np.float32(0.0)):
    try:
        corpus = embed.embed_chunks([rec("b"), rec("a")], dense=Dense32(val), sparse=Sparse32(val))
        q = embed.QueryEmbedder(Dense32(val), Sparse32(val), cache_size=0).embed("x")
        for mode in recall.MODES:
            got = [c.record["chunk_id"] for c in recall.search(q, corpus, part="P", mode=mode, top_k=2)]
            if got != ["a", "b"]:
                problems.append(f"float32 {float(val)} {mode}: {got}")
    except Exception as exc:
        problems.append(f"float32 {float(val)}: {type(exc).__name__}: {str(exc)[:80]}")


def ranks(label, q, corpus, raising, fine):
    for mode in raising:
        try:
            recall.search(q, corpus, part="P", mode=mode, top_k=1)
            problems.append(f"{label} {mode}: no error")
        except embed.EmbedError:
            pass
        except Exception as exc:
            problems.append(f"{label} {mode}: {type(exc).__name__} instead of EmbedError")
    for mode in fine:
        try:
            recall.search(q, corpus, part="P", mode=mode, top_k=1)
        except Exception as exc:
            problems.append(f"{label} {mode} (unaffected): {type(exc).__name__}: {str(exc)[:60]}")


r = rec("a")
pid = embed.point_id(r)
zero = tuple([0.0] * DIM)
big = tuple([1e200] * DIM)
ranks("dense dot overflow", QV(big, SV.from_pairs([1], [1.0])), [EC(pid, r, big, SV.from_pairs([1], [1.0]))],
      ("dense", "hybrid"), ("sparse",))
ranks("BM25 10-term overflow", QV(zero, SV.from_pairs(range(10), [1.0] * 10)),
      [EC(pid, r, zero, SV.from_pairs(range(10), [1e308] * 10))], ("sparse", "hybrid"), ("dense",))
ranks("BM25 inf - inf", QV(zero, SV.from_pairs([1, 2], [1e308, 1e308])),
      [EC(pid, r, zero, SV.from_pairs([1, 2], [1e308, -1e308]))], ("sparse", "hybrid"), ("dense",))

if problems:
    print("DEFECT: " + " | ".join(problems[:6]) + (f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""))
    sys.exit(1)
print("OK: float32 extremes rank in all modes; float64 overflow (dense dot, BM25 sum, inf-inf) -> EmbedError")
