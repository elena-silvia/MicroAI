"""Step 6 phase B real-server tests for ingest/index.py (plan docs/plans/2026-12-18-qdrant-index, T18 / AC9).

Needs a running Qdrant server at QDRANT_URL (default http://127.0.0.1:6333; laptop: `docker compose up -d qdrant`).
Marked `qdrant` (excluded by default once the marker is registered); run with `python -m pytest -q -m qdrant`.
Each test uses a temporary collection `microai_test_<uuid hex>` that is dropped in teardown. Synthetic vectors and
synthetic chunk records only (no models, no vendor text). `ingest.index` is imported INSIDE tests (Appendix B).
"""

from __future__ import annotations

import math
import os
import uuid
import warnings

import pytest

from ingest import embed as E
from ingest.chunk import Chunk

pytestmark = pytest.mark.qdrant

DIM = 384


def _index():
    from ingest import index  # inside: new module on Base (Appendix B)
    return index


@pytest.fixture
def temp():
    """Collects (client, collection) pairs created by a test and drops them afterwards."""
    made = []
    yield made
    for client, name in made:
        try:
            if client.collection_exists(name):
                client.delete_collection(name)
        except Exception as exc:  # server gone: report, do not mask the test's own result
            warnings.warn(f"could not drop temporary collection {name}: {type(exc).__name__}: {exc}")
        finally:
            client.close()


def _server(temp, index):
    environ = {"QDRANT_URL": os.environ.get("QDRANT_URL", "http://127.0.0.1:6333")}
    if os.environ.get("QDRANT_API_KEY"):
        environ["QDRANT_API_KEY"] = os.environ["QDRANT_API_KEY"]
    client = index.connect(index.target_from_env("local", environ))
    client.get_collections()             # precondition: the server answers (else this test fails here, loudly)
    name = "microai_test_" + uuid.uuid4().hex
    temp.append((client, name))
    return client, name


def _record(n, *, doc="doc-a", part="P1", rev="v1.0") -> dict:
    return Chunk(chunk_id=f"{doc}-{n:05d}", doc_id=doc, vendor="acme", part=part, doc_type="reference_manual",
                 revision=rev, page_start=400 + n, page_end=400 + n, section_path=("7 UART", f"7.{n} S"),
                 chunk_type="text", text=f"Synthetic {doc} {n}.", embed_text=f"{part} synthetic {doc} {n}",
                 n_tokens=8, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="docling 2.0").to_dict()


def _vec(seed: int) -> tuple[float, ...]:
    v = [math.sin(seed * 0.7 + i * 0.013) + (1.0 if i == seed % DIM else 0.0) for i in range(DIM)]
    norm = math.sqrt(sum(x * x for x in v))
    return tuple(float(x / norm) for x in v)


def _chunk(rec, seed, term) -> E.EmbeddedChunk:
    sv = E.SparseVector.from_pairs([1, term], [0.5, 1.0])
    return E.check_embedded_chunk(E.EmbeddedChunk(point_id=E.point_id(rec), record=rec, dense=_vec(seed), sparse=sv))


def _corpus(doc="doc-a", n=5, part="P1", rev="v1.0", base_seed=10):
    return [_chunk(_record(i, doc=doc, part=part, rev=rev), base_seed + i * 37, 1000 + i) for i in range(n)]


def _payload(rec):
    return {k: v for k, v in rec.items() if k != "embed_text"}


def test_t18_ensure_index_reindex_stale_search(temp):
    """T18 / AC9, AC2-AC5: real server — ensure (config + keyword payload indexes), index, idempotent re-index,
    stale removal, hybrid search with part filter and an empty sparse query."""
    index = _index()
    client, name = _server(temp, index)
    index.ensure_collection(client, collection=name)
    info = index.collection_info(client, collection=name)
    assert info["points"] == 0 and info["dense_size"] == DIM
    assert "cosine" in str(info["dense_distance"]).lower() and "idf" in str(info["sparse_modifier"]).lower()
    schema = client.get_collection(name).payload_schema
    assert set(index.PAYLOAD_INDEXES) <= set(schema)
    assert all("keyword" in str(schema[f].data_type).lower() for f in index.PAYLOAD_INDEXES)

    a, b = _corpus("doc-a", 5), _corpus("doc-b", 3, part="P2", base_seed=500)
    s1 = index.index_chunks(client, a + b, collection=name)
    assert (s1.upserted, s1.deleted_stale, s1.total_points) == (8, 0, 8)
    s2 = index.index_chunks(client, a + b, collection=name)
    assert (s2.upserted, s2.deleted_stale, s2.total_points) == (8, 0, 8)
    s3 = index.index_chunks(client, a[:3], collection=name)
    assert (s3.upserted, s3.deleted_stale, s3.total_points) == (3, 2, 6)
    assert client.count(name, exact=True).count == 6

    q = E.check_query_vectors(E.QueryVectors(dense=a[1].dense, sparse=E.SparseVector.from_pairs([1002], [1.0])))
    hits = index.hybrid_search(client, q, part="P1", top_k=2, collection=name)
    assert {h.point_id for h in hits} == {a[1].point_id, a[2].point_id}
    assert all(h.record["part"] == "P1" and math.isfinite(h.score) for h in hits)
    by_id = {c.point_id: c for c in a}
    assert all(h.record == _payload(by_id[h.point_id].record) for h in hits)
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)

    q_empty = E.check_query_vectors(E.QueryVectors(dense=b[0].dense, sparse=E.SparseVector.from_pairs([], [])))
    hits = index.hybrid_search(client, q_empty, part="P2", top_k=3, collection=name)
    assert len(hits) == 3 and hits[0].point_id == b[0].point_id
    assert index.hybrid_search(client, q_empty, part="P9", collection=name) == []


def test_t18_wrong_config_detected_and_recreated(temp):
    """T18 / AC9, AC2: a real collection with a wrong dense size -> IndexingError; recreate=True fixes it."""
    from qdrant_client import models as qm
    index = _index()
    client, name = _server(temp, index)
    client.create_collection(name, vectors_config={"dense": qm.VectorParams(size=383, distance=qm.Distance.COSINE)},
                             sparse_vectors_config={"sparse": qm.SparseVectorParams(modifier=qm.Modifier.IDF)})
    with pytest.raises(index.IndexingError):
        index.ensure_collection(client, collection=name)
    with pytest.raises(index.IndexingError):
        index.index_chunks(client, _corpus(n=2), collection=name)
    index.ensure_collection(client, recreate=True, collection=name)
    assert index.collection_info(client, collection=name)["dense_size"] == DIM
    assert index.index_chunks(client, _corpus(n=2), collection=name).total_points == 2


def test_t18_missing_collection_search_is_indexing_error(temp):
    """T18 / AC6: searching a collection that does not exist on the server (404) -> IndexingError."""
    index = _index()
    client, name = _server(temp, index)
    q = E.check_query_vectors(E.QueryVectors(dense=_vec(1), sparse=E.SparseVector.from_pairs([], [])))
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, q, part="P1", collection=name)
