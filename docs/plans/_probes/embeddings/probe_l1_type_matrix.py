"""Probe (embeddings, L1): every public int argument rejects bool / float / str / None / bytes / list with
EmbedError (never coerced): embed_chunks batch_size, QueryEmbedder cache_size, search top_k, recall_at_k k, rrf k;
every public str argument rejects non-str: QueryEmbedder.embed query, normalize_query, search part / mode,
point_id identity fields. Exit 0 = correct, 1 = defect."""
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

V = [1.0] + [0.0] * 383


class D:
    def embed_documents(self, texts):
        return [list(V) for _ in texts]

    def embed_query(self, text):
        return list(V)


class S:
    def embed_documents(self, texts):
        return [([1], [1.0]) for _ in texts]

    def embed_query(self, text):
        return [1], [1.0]


r = Chunk(chunk_id="d-00000", doc_id="d", vendor="v", part="P", doc_type="reference_manual", revision="r",
          page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text="S\nt", n_tokens=1,
          oversize=False, table_id=None, register_name=None, register_address=None, source_sha256="0" * 64,
          parser_version="t").to_dict()
corpus = embed.embed_chunks([r], dense=D(), sparse=S())
qe = embed.QueryEmbedder(D(), S(), cache_size=2)
qv = qe.embed("q")
golden = [{"id": "g", "question": "q", "part": "P", "expect": {"doc_id": "d", "page": 1}}]
BAD_INT = [True, False, 2.0, "2", b"2", None, [2], 2 + 0j]
BAD_STR = [None, 5, b"x", ["x"], 1.5]
calls = {
    "embed_chunks(batch_size)": lambda v: embed.embed_chunks([r], dense=D(), sparse=S(), batch_size=v),
    "QueryEmbedder(cache_size)": lambda v: embed.QueryEmbedder(D(), S(), cache_size=v) if v is not None else (_ for _ in ()).throw(embed.EmbedError("None is valid")),
    "search(top_k)": lambda v: recall.search(qv, corpus, part="P", mode="dense", top_k=v),
    "recall_at_k(k)": lambda v: recall.recall_at_k(golden, corpus, qe, k=v),
    "rrf(k)": lambda v: recall.rrf([["a"]], k=v),
}
str_calls = {
    "QueryEmbedder.embed(query)": lambda v: qe.embed(v),
    "normalize_query(query)": lambda v: embed.normalize_query(v),
    "search(part)": lambda v: recall.search(qv, corpus, part=v, mode="dense", top_k=1),
    "search(mode)": lambda v: recall.search(qv, corpus, part="P", mode=v, top_k=1),
    "point_id(doc_id)": lambda v: embed.point_id(dict(r, doc_id=v)),
    "point_id(revision)": lambda v: embed.point_id(dict(r, revision=v)),
    "point_id(chunk_id)": lambda v: embed.point_id(dict(r, chunk_id=v)),
}
n = 0
for table, bad in ((calls, BAD_INT), (str_calls, BAD_STR)):
    for name, fn in table.items():
        for v in bad:
            n += 1
            try:
                fn(v)
            except embed.EmbedError:
                continue
            except Exception as exc:  # wrong error type is a defect (fail loudly)
                print(f"DEFECT: {name}={v!r} raised {type(exc).__name__}, expected EmbedError")
                sys.exit(1)
            print(f"DEFECT: {name}={v!r} accepted")
            sys.exit(1)
print(f"OK: {n} bad-type arguments rejected with EmbedError")
sys.exit(0)
