"""Step 6 phase A real-model checks for ingest/embed.py (plan docs/plans/2026-12-18-embeddings, T17 / AC9).

LAPTOP ONLY: needs the FastEmbed models (`BAAI/bge-small-en-v1.5`, `Qdrant/bm25`) downloaded from Hugging Face and
the chunk files in data/chunks/*.jsonl (create them with `python -m ingest.chunk --all`).
Marked `model` (excluded by default once pyproject.toml registers it). Run: `python -m pytest -q -m model`.
The agent workspace cannot download models (Hugging Face 403), so these tests never pass there.
Missing chunk files FAIL loudly (no skip). `ingest.embed` is imported inside tests (Appendix B).
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

pytestmark = pytest.mark.model

ROOT = Path(__file__).resolve().parents[1]
CHUNKS = ROOT / "data" / "chunks"


_CACHE: dict = {}


def _backends():
    """Real backends, loaded once per module. Called inside tests (not a fixture), so on Base the test FAILS with
    ImportError instead of erroring in setup."""
    from ingest import embed  # inside: new module on Base (Appendix B)
    if "b" not in _CACHE:
        _CACHE["b"] = embed.load_backends()
    return _CACHE["b"]


def _norm(v) -> float:
    return math.sqrt(sum(float(x) * float(x) for x in v))


def test_t17_dense_dim_unit_norm_deterministic():
    """T17 / AC9: real dense vectors are 384-dim, unit length (±1e-3) and identical for the same text twice."""
    backends = _backends()
    dense, _ = backends
    texts = ["UART_CONF0_REG controls parity and stop bits.", "FIFO trigger level settings register"]
    a = dense.embed_documents(texts)
    b = dense.embed_documents(texts)
    assert len(a) == 2
    for va, vb in zip(a, b):
        assert len(va) == 384
        assert abs(_norm(va) - 1.0) <= 1e-3
        assert [float(x) for x in va] == [float(x) for x in vb]
    q = dense.embed_query("How do I set the baud rate?")
    assert len(q) == 384 and abs(_norm(q) - 1.0) <= 1e-3


def test_t17_bm25_register_name_non_empty():
    """T17 / AC9: BM25 gives a non-empty sparse vector for a register name (query and document side)."""
    backends = _backends()
    _, sparse = backends
    idx, val = sparse.embed_query("UART_CONF0_REG")
    assert len(idx) > 0 and len(idx) == len(val)
    docs = sparse.embed_documents(["UART_CONF0_REG"])
    assert len(docs) == 1 and len(docs[0][0]) > 0


def test_t17_query_embedder_real():
    """T17 / AC4, AC9: QueryEmbedder over the real backends returns validated vectors and caches."""
    backends = _backends()
    from ingest import embed
    dense, sparse = backends
    qe = embed.QueryEmbedder(dense, sparse, cache_size=10)
    a = qe.embed("What is the reset value of UART_CLKDIV_REG?")
    b = qe.embed("What is the reset value of  UART_CLKDIV_REG?")
    assert a == b and len(a.dense) == 384 and len(a.sparse.indices) > 0
    assert qe.stats()["hits"] == 1


def test_t17_real_chunk_files_load_and_embed():
    """T17 / AC9: every data/chunks/*.jsonl loads and embeds with zero errors (one EmbeddedChunk per record)."""
    backends = _backends()
    from ingest import embed
    files = sorted(CHUNKS.glob("*.jsonl"))
    if not files:
        pytest.fail(f"no chunk files in {CHUNKS} (run python -m ingest.chunk --all first)")
    records = embed.load_chunks(files)
    assert records
    dense, sparse = backends
    out = embed.embed_chunks(records, dense=dense, sparse=sparse)
    assert len(out) == len(records)
    assert len({e.point_id for e in out}) == len(out)
    assert all(len(e.dense) == 384 and abs(_norm(e.dense) - 1.0) <= 1e-3 for e in out)
