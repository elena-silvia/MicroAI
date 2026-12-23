"""Step 6 phase B unit tests for ingest/index.py (plan docs/plans/2026-12-18-qdrant-index, T1-T17 and M-rows).

Contract source: plan §2 AC1-AC8/AC10, §3 lessons L1/L5/L6/L7/L8, §4 interfaces, §8 constraints.
Test double (approved by the user at G1): qdrant-client's in-memory mode `QdrantClient(":memory:")`, wrapped by
`ProxyClient` (a QdrantClient subclass) that records every public client call and can inject faults or rewrite
results. The product never uses embedded Qdrant; real-server behaviour is T18 in tests/test_index_qdrant.py.
Synthetic chunks only (no vendor text). No network: the one connection test (T3) targets 127.0.0.1:9 with proxies off.
`ingest.index` is imported INSIDE tests (Appendix B): on Base every test fails with ImportError.

Readings of the plan that these tests pin are listed in pipeline.md CR-1 (Tester, red).
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import traceback
import uuid
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import yaml
from qdrant_client import QdrantClient
from qdrant_client import models as qm
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from ingest import embed as E
from ingest.chunk import Chunk

ROOT = Path(__file__).resolve().parents[1]
DIM = 384
FAKE_KEY = "sk-FAKE-unit-test-key-7f3a9c2e51"          # synthetic, never a real credential
COLL = "microai_chunks"


def _index():
    from ingest import index  # inside: new module on Base (Appendix B)
    return index


# ================================================================ test double: recording / fault-injecting client

_PUBLIC = frozenset(n for n in dir(QdrantClient)
                    if not n.startswith("_") and inspect.isfunction(getattr(QdrantClient, n))) - {"close"}
WRITE_METHODS = frozenset({"upsert", "upload_points", "upload_collection", "batch_update_points", "delete",
                           "overwrite_payload", "set_payload", "delete_payload", "clear_payload", "update_vectors",
                           "delete_vectors"})


class ProxyClient(QdrantClient):
    """qdrant-client in-memory mode + call recording + fault injection (test double only).

    calls      : [(method name, {argument: value})] for every top-level public call by the code under test
    fail       : {method name: exception} raised instead of calling that method (every call, or `fail_once`)
    fail_all   : exception raised by EVERY public call
    after      : {method name: fn(result, arguments) -> result} applied to the result of that method
    after_write: fn() run after every mutating call (WRITE_METHODS)
    raw(name)  : the unwrapped bound method (no recording, no faults) for test setup / inspection
    """

    def __init__(self):
        super().__init__(":memory:")
        self.calls = []
        self.fail = {}
        self.fail_once = set()
        self.fail_all = None
        self.after = {}
        self.after_write = None
        self._t_depth = 0

    def __getattribute__(self, name):
        attr = object.__getattribute__(self, name)
        if name not in _PUBLIC:
            return attr

        def wrapper(*args, **kwargs):
            depth = object.__getattribute__(self, "_t_depth")
            arguments = {}
            if depth == 0:
                bound = inspect.signature(getattr(QdrantClient, name)).bind(self, *args, **kwargs)
                arguments = dict(bound.arguments)
                arguments.pop("self", None)
                self.calls.append((name, arguments))
                if self.fail_all is not None:
                    raise self.fail_all
                exc = self.fail.get(name)
                if exc is not None:
                    if name in self.fail_once:
                        del self.fail[name]
                    raise exc
            self._t_depth = depth + 1
            try:
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", message="Payload indexes have no effect")
                    result = attr(*args, **kwargs)
            finally:
                self._t_depth = depth
            if depth == 0:
                if name in self.after:
                    result = self.after[name](result, arguments)
                if name in WRITE_METHODS and self.after_write is not None:
                    self.after_write()
            return result

        return wrapper

    def raw(self, name):
        return object.__getattribute__(self, name)

    def names(self):
        return [n for n, _ in self.calls]


def _make_collection(client, name=COLL, *, size=DIM, distance=qm.Distance.COSINE, dense_name="dense",
                     sparse=True, modifier=qm.Modifier.IDF, unnamed=False):
    if unnamed:
        vectors = qm.VectorParams(size=size, distance=distance)
    else:
        vectors = {dense_name: qm.VectorParams(size=size, distance=distance)}
    sparse_cfg = {"sparse": qm.SparseVectorParams(modifier=modifier)} if sparse else None
    client.raw("create_collection")(name, vectors_config=vectors, sparse_vectors_config=sparse_cfg)


def _raw_count(client, name=COLL) -> int:
    return client.raw("count")(name, exact=True).count


def _raw_points(client, name=COLL) -> dict:
    """{str(id): payload} of every point in the collection."""
    out, offset = {}, None
    while True:
        pts, offset = client.raw("scroll")(name, limit=256, offset=offset, with_payload=True, with_vectors=False)
        for p in pts:
            out[str(p.id)] = p.payload
        if offset is None:
            return out


# ================================================================ synthetic chunks

def _record(n: int = 0, *, doc="doc-a", part="P1", rev="v1.0", **over) -> dict:
    base = dict(
        chunk_id=f"{doc}-{n:05d}", doc_id=doc, vendor="acme", part=part, doc_type="reference_manual",
        revision=rev, page_start=400 + n, page_end=401 + n, section_path=("7 UART", f"7.{n} Section {n}"),
        chunk_type="text", text=f"Synthetic body {doc} {n}.", embed_text=f"{part} synthetic body {doc} number {n}",
        n_tokens=12, oversize=False, table_id=None, register_name=None, register_address=None,
        source_sha256="0" * 64, parser_version="docling 2.0",
    )
    base.update(over)
    return Chunk(**base).to_dict()


def _vec(seed: int) -> tuple[float, ...]:
    v = [math.sin(seed * 0.7 + i * 0.013) + (1.0 if i == seed % DIM else 0.0) for i in range(DIM)]
    norm = math.sqrt(sum(x * x for x in v))
    return tuple(float(x / norm) for x in v)


def _sparse(*pairs) -> E.SparseVector:
    return E.SparseVector.from_pairs([i for i, _ in pairs], [float(v) for _, v in pairs])


def _chunk(rec: dict, seed: int | None = None, sparse=None) -> E.EmbeddedChunk:
    seed = seed if seed is not None else (sum(map(ord, rec["chunk_id"])) % 9973)
    sv = sparse if sparse is not None else _sparse((1, 0.5), (1000 + seed % 5000, 1.0))
    return E.check_embedded_chunk(E.EmbeddedChunk(point_id=E.point_id(rec), record=rec, dense=_vec(seed), sparse=sv))


def _chunks(doc="doc-a", n=5, part="P1", rev="v1.0", start=0) -> list:
    return [_chunk(_record(i, doc=doc, part=part, rev=rev)) for i in range(start, start + n)]


def _payload(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if k != "embed_text"}


def _query(dense, sparse=None) -> E.QueryVectors:
    return E.check_query_vectors(E.QueryVectors(dense=tuple(dense), sparse=sparse if sparse is not None else _sparse()))


@pytest.fixture
def client():
    return ProxyClient()


def _no_key(text: str) -> bool:
    return FAKE_KEY not in text and FAKE_KEY[:16] not in text


# ================================================================ T1 / AC1 — target_from_env happy paths

def test_t1_local_defaults():
    """T1 / AC1: local with an empty environment -> default URL, no key."""
    index = _index()
    t = index.target_from_env("local", {})
    assert isinstance(t, index.QdrantTarget)
    assert (t.name, t.url, t.api_key) == ("local", "http://127.0.0.1:6333", None)
    assert index.LOCAL_DEFAULT_URL == "http://127.0.0.1:6333"


@pytest.mark.parametrize("env,url,key", [
    ({"QDRANT_URL": "http://qdrant:6333", "QDRANT_API_KEY": "k-local"}, "http://qdrant:6333", "k-local"),
    ({"QDRANT_URL": "https://secure.local:6333"}, "https://secure.local:6333", None),
    ({"QDRANT_URL": "http://h:6333", "QDRANT_API_KEY": ""}, "http://h:6333", None),
    ({"QDRANT_URL": "http://h:6333", "QDRANT_API_KEY": "   "}, "http://h:6333", None),
    ({"QDRANT_URL": "  http://h:6333 \n", "QDRANT_API_KEY": " k-trim\t"}, "http://h:6333", "k-trim"),
    ({"QDRANT_API_KEY": "k2"}, "http://127.0.0.1:6333", "k2"),
    ({"QDRANT_URL": "http://h:6333", "QDRANT_CLOUD_URL": "https://c", "QDRANT_CLOUD_API_KEY": "ck"}, "http://h:6333", None),
])
def test_t1_local_values(env, url, key):
    """T1 / AC1: local reads QDRANT_URL / QDRANT_API_KEY (trimmed; empty key -> None), never the cloud variables."""
    index = _index()
    t = index.target_from_env("local", env)
    assert (t.name, t.url, t.api_key) == ("local", url, key)


@pytest.mark.parametrize("env,url,key", [
    ({"QDRANT_CLOUD_URL": "https://abc.cloud.qdrant.io:6333", "QDRANT_CLOUD_API_KEY": "ck-1"},
     "https://abc.cloud.qdrant.io:6333", "ck-1"),
    ({"QDRANT_CLOUD_URL": " https://abc.cloud.qdrant.io \t", "QDRANT_CLOUD_API_KEY": "\nck-2 ",
      "QDRANT_URL": "http://ignored:6333", "QDRANT_API_KEY": "ignored"}, "https://abc.cloud.qdrant.io", "ck-2"),
])
def test_t1_cloud_values(env, url, key):
    """T1 / AC1: cloud reads QDRANT_CLOUD_URL + QDRANT_CLOUD_API_KEY (trimmed), never the local variables."""
    index = _index()
    t = index.target_from_env("cloud", env)
    assert (t.name, t.url, t.api_key) == ("cloud", url, key)


def test_t1_environ_none_reads_os_environ(monkeypatch):
    """T1 / AC1: environ=None reads os.environ."""
    index = _index()
    monkeypatch.setenv("QDRANT_URL", "http://from-os-environ:6333")
    monkeypatch.delenv("QDRANT_API_KEY", raising=False)
    t = index.target_from_env("local")
    assert t.url == "http://from-os-environ:6333" and t.api_key is None


def test_t1_target_is_frozen():
    """T1 / AC1 (§4): QdrantTarget is a frozen dataclass."""
    index = _index()
    t = index.QdrantTarget("local", "http://h:6333", None)
    with pytest.raises(Exception) as ei:
        t.url = "http://other"  # type: ignore[misc]
    assert type(ei.value).__name__ == "FrozenInstanceError"


# ================================================================ T2 / AC1, L1, L5 — target_from_env refusals

_LONG = "http://" + "a" * (2049 - len("http://"))           # 2049 chars


@pytest.mark.parametrize("name,env", [
    ("Cloud", {}), ("LOCAL", {}), ("", {}), (" local", {}), ("staging", {}),
    (None, {}), (1, {}), (b"local", {}), (True, {}),
    ("local", ["QDRANT_URL"]), ("local", "QDRANT_URL=http://h"), ("local", 5), ("local", [("QDRANT_URL", "http://h")]),
    ("local", {"QDRANT_URL": 1}), ("local", {"QDRANT_URL": b"http://h:6333"}), ("local", {"QDRANT_API_KEY": 7}),
    ("local", {"QDRANT_URL": ":memory:"}), ("local", {"QDRANT_URL": "/tmp/q"}), ("local", {"QDRANT_URL": "file:///x"}),
    ("local", {"QDRANT_URL": "localhost:6333"}), ("local", {"QDRANT_URL": "ftp://h:6333"}),
    ("local", {"QDRANT_URL": "qdrant"}), ("local", {"QDRANT_URL": _LONG}),
    ("local", {"QDRANT_URL": "http://h:6333", "QDRANT_API_KEY": "k" * 2049}),
    ("cloud", {}), ("cloud", {"QDRANT_CLOUD_URL": "https://c.io"}), ("cloud", {"QDRANT_CLOUD_API_KEY": "ck"}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://c.io", "QDRANT_CLOUD_API_KEY": ""}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://c.io", "QDRANT_CLOUD_API_KEY": "  "}),
    ("cloud", {"QDRANT_CLOUD_URL": "", "QDRANT_CLOUD_API_KEY": "ck"}),
    ("cloud", {"QDRANT_CLOUD_URL": "http://c.io", "QDRANT_CLOUD_API_KEY": "ck"}),
    ("cloud", {"QDRANT_CLOUD_URL": ":memory:", "QDRANT_CLOUD_API_KEY": "ck"}),
    ("cloud", {"QDRANT_URL": "https://c.io", "QDRANT_API_KEY": "ck"}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://" + "c" * 2041, "QDRANT_CLOUD_API_KEY": "ck"}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://c.io", "QDRANT_CLOUD_API_KEY": "k" * 2049}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://c.io", "QDRANT_CLOUD_API_KEY": None}),
])
def test_t2_target_from_env_refuses(name, env):
    """T2 / AC1, L1, L5: bad name / environ / value type, missing cloud value, non-http(s) URL, cloud http://,
    value over 2048 chars -> IndexingError."""
    index = _index()
    with pytest.raises(index.IndexingError):
        index.target_from_env(name, env)


def test_t2_indexing_error_is_runtime_error():
    """T2 / §4: class IndexingError(RuntimeError)."""
    index = _index()
    assert issubclass(index.IndexingError, RuntimeError)


def test_t2_value_at_cap_accepted():
    """T2 / L5 green control: a URL of exactly 2048 chars and a key of exactly 2048 chars are accepted."""
    index = _index()
    url = "http://" + "a" * (2048 - len("http://"))
    t = index.target_from_env("local", {"QDRANT_URL": url, "QDRANT_API_KEY": "k" * 2048})
    assert t.url == url and t.api_key == "k" * 2048


# ================================================================ T3 / AC1, AC6 — the key never leaks

def test_t3_key_not_in_repr_or_str():
    """T3 / AC1: repr and str of a target never show the key; str is '<name> (<url>)'."""
    index = _index()
    t = index.target_from_env("cloud", {"QDRANT_CLOUD_URL": "https://c.example", "QDRANT_CLOUD_API_KEY": FAKE_KEY})
    assert t.api_key == FAKE_KEY
    assert _no_key(repr(t)) and _no_key(str(t)) and _no_key(f"{t!r} {t}")
    assert str(t) == "cloud (https://c.example)"
    assert str(index.QdrantTarget("local", "http://h:6333", FAKE_KEY)) == "local (http://h:6333)"


@pytest.mark.parametrize("name,env", [
    ("cloud", {"QDRANT_CLOUD_URL": "http://c.example", "QDRANT_CLOUD_API_KEY": FAKE_KEY}),
    ("cloud", {"QDRANT_CLOUD_URL": ":memory:", "QDRANT_CLOUD_API_KEY": FAKE_KEY}),
    ("local", {"QDRANT_URL": "/tmp/q", "QDRANT_API_KEY": FAKE_KEY}),
    ("local", {"QDRANT_URL": "http://h", "QDRANT_API_KEY": FAKE_KEY + "x" * 2048}),
    ("cloud", {"QDRANT_CLOUD_URL": "https://c.io", "QDRANT_CLOUD_API_KEY": FAKE_KEY + "\x00" * 2048}),
])
def test_t3_key_not_in_target_errors(name, env, caplog):
    """T3 / AC1: errors raised while reading a target (bad URL next to a key, over-long key) never contain the key."""
    index = _index()
    caplog.set_level(logging.DEBUG)
    with pytest.raises(index.IndexingError) as ei:
        index.target_from_env(name, env)
    assert _no_key(str(ei.value)) and _no_key(repr(ei.value))
    assert _no_key("".join(traceback.format_exception(ei.value)))
    assert all(_no_key(str(r.__dict__)) for r in caplog.records)


def _proxies_off(monkeypatch):
    for k in list(os.environ):
        if "proxy" in k.lower():
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")


@pytest.mark.parametrize("call", ["collection_info", "ensure_collection"])
def test_t3_connection_failure_never_shows_key(call, monkeypatch, caplog, capsys):
    """T3 / AC1, AC6: a refused connection (127.0.0.1:9, no external network) raises IndexingError; the key is not
    in the message, the exception chain, captured logs (root at DEBUG) or stdout/stderr."""
    index = _index()
    _proxies_off(monkeypatch)
    caplog.set_level(logging.DEBUG)
    t = index.target_from_env("local", {"QDRANT_URL": "http://127.0.0.1:9", "QDRANT_API_KEY": FAKE_KEY})
    assert t.api_key == FAKE_KEY
    with pytest.raises(index.IndexingError) as ei:
        c = index.connect(t)
        getattr(index, call)(c)
    assert _no_key(str(ei.value)) and _no_key(repr(ei.value))
    assert _no_key("".join(traceback.format_exception(ei.value)))
    assert all(_no_key(str(r.__dict__)) for r in caplog.records)
    out, err = capsys.readouterr()
    assert _no_key(out + err)


def test_t3_connect_refuses_non_target():
    """T3 / AC1, §8: connect takes a QdrantTarget only (no ':memory:' / path strings)."""
    index = _index()
    for bad in (":memory:", "http://localhost:6333", None, {"url": "http://h"}):
        with pytest.raises(index.IndexingError):
            index.connect(bad)


# ================================================================ T4 / AC2 — ensure_collection creates

def _index_field_schema(arguments) -> str:
    fs = arguments.get("field_schema")
    if isinstance(fs, qm.KeywordIndexParams):
        return str(fs.type.value if hasattr(fs.type, "value") else fs.type).lower()
    if hasattr(fs, "value"):
        return str(fs.value).lower()
    return str(fs).lower()


def test_t4_ensure_creates_collection(client):
    """T4 / AC2: microai_chunks with dense 384/cosine and sparse IDF; 4 keyword payload indexes requested."""
    index = _index()
    assert index.ensure_collection(client) is None
    assert client.raw("collection_exists")(COLL)
    params = client.raw("get_collection")(COLL).config.params
    assert set(params.vectors) == {"dense"}
    assert params.vectors["dense"].size == DIM and params.vectors["dense"].distance == qm.Distance.COSINE
    assert set(params.sparse_vectors) == {"sparse"} and params.sparse_vectors["sparse"].modifier == qm.Modifier.IDF
    idx = [(a.get("collection_name"), a.get("field_name"), _index_field_schema(a))
           for n, a in client.calls if n == "create_payload_index"]
    assert {f for _, f, _ in idx} == {"part", "doc_type", "chunk_type", "doc_id"}
    assert all(c == COLL and s == "keyword" for c, _, s in idx), idx


def test_t4_second_call_is_noop(client):
    """T4 / AC2: a second ensure_collection keeps the collection and its points (no create/delete/recreate)."""
    index = _index()
    index.ensure_collection(client)
    ch = _chunks(n=2)
    client.raw("upsert")(COLL, points=[qm.PointStruct(id=c.point_id, vector={"dense": list(c.dense)},
                                                      payload=_payload(c.record)) for c in ch])
    client.calls.clear()
    index.ensure_collection(client)
    assert not {"create_collection", "delete_collection", "recreate_collection"} & set(client.names())
    assert _raw_count(client) == 2


def test_t4_custom_collection_name(client):
    """T4 / AC2, §4: collection= creates that collection (tests use temporary names), not microai_chunks."""
    index = _index()
    index.ensure_collection(client, collection="microai_test_abc-1")
    assert client.raw("collection_exists")("microai_test_abc-1")
    assert not client.raw("collection_exists")(COLL)


# ================================================================ T5 / AC2 — wrong existing config

_WRONG = {
    "size_383": dict(size=383),
    "size_768": dict(size=768),
    "distance_dot": dict(distance=qm.Distance.DOT),
    "distance_euclid": dict(distance=qm.Distance.EUCLID),
    "no_sparse": dict(sparse=False),
    "sparse_no_idf": dict(modifier=None),
    "sparse_modifier_none_enum": dict(modifier=qm.Modifier.NONE),
    "dense_other_name": dict(dense_name="other"),
    "unnamed_vector": dict(unnamed=True),
}


@pytest.mark.parametrize("kind", sorted(_WRONG))
def test_t5_wrong_config_raises_then_recreate_fixes(kind, client):
    """T5 / AC2: an existing collection with a different vector config -> IndexingError (never reused, never dropped
    silently); recreate=True drops and recreates it with the right config."""
    index = _index()
    _make_collection(client, **_WRONG[kind])
    before = client.raw("get_collection")(COLL).config.params
    with pytest.raises(index.IndexingError):
        index.ensure_collection(client)
    assert client.raw("get_collection")(COLL).config.params == before
    index.ensure_collection(client, recreate=True)
    params = client.raw("get_collection")(COLL).config.params
    assert set(params.vectors) == {"dense"} and params.vectors["dense"].size == DIM
    assert params.vectors["dense"].distance == qm.Distance.COSINE
    assert params.sparse_vectors["sparse"].modifier == qm.Modifier.IDF


def test_t5_recreate_drops_points(client):
    """T5 / AC2: recreate=True on a correct collection drops its points."""
    index = _index()
    index.ensure_collection(client)
    index.upsert_chunks(client, _chunks(n=3))
    assert _raw_count(client) == 3
    index.ensure_collection(client, recreate=True)
    assert _raw_count(client) == 0


def test_t5_index_chunks_refuses_wrong_config(client):
    """T5 / AC2, AC4: index_chunks on a collection with a wrong config raises and writes nothing."""
    index = _index()
    _make_collection(client, size=383)
    with pytest.raises(index.IndexingError):
        index.index_chunks(client, _chunks(n=2))
    assert _raw_count(client) == 0


# ================================================================ T6 / AC3 — upsert

def test_t6_upsert_ids_payload_vectors(client):
    """T6 / AC3: ids = point ids, payload = record minus embed_text, vectors as given; returns the count."""
    index = _index()
    index.ensure_collection(client)
    ch = _chunks(n=5)
    ch[2] = _chunk(_record(2, register_name="UART_CONF0_REG", register_address="0x0020", chunk_type="register"))
    n = index.upsert_chunks(client, ch)
    assert type(n) is int and n == 5
    got = client.raw("retrieve")(COLL, ids=[c.point_id for c in ch], with_payload=True, with_vectors=True)
    by_id = {str(p.id): p for p in got}
    assert set(by_id) == {c.point_id for c in ch}
    for c in ch:
        p = by_id[c.point_id]
        assert p.payload == _payload(c.record)
        assert "embed_text" not in p.payload
        assert len(p.vector["dense"]) == DIM
        assert max(abs(a - b) for a, b in zip(p.vector["dense"], c.dense)) < 1e-5
        sv = p.vector["sparse"]
        assert sorted(zip(sv.indices, sv.values)) == sorted(zip(c.sparse.indices, c.sparse.values))
    assert _raw_count(client) == 5


def test_t6_upsert_twice_same_points(client):
    """T6 / AC3: a second upsert of the same input leaves the same points (count and payloads)."""
    index = _index()
    index.ensure_collection(client)
    ch = _chunks(n=4)
    index.upsert_chunks(client, ch)
    first = _raw_points(client)
    assert index.upsert_chunks(client, ch) == 4
    assert _raw_points(client) == first and len(first) == 4


@pytest.mark.parametrize("bs", [1, 2, 3, 64, 1024])
def test_t6_upsert_batches(bs, client):
    """T6 / AC3, L5: every batch_size in range writes all points."""
    index = _index()
    index.ensure_collection(client)
    ch = _chunks(n=7)
    assert index.upsert_chunks(client, ch, batch_size=bs) == 7
    assert set(_raw_points(client)) == {c.point_id for c in ch}


# ================================================================ T7 / AC3, L6 — invalid input, nothing written

def _bad_items():
    good = _chunks(n=1, doc="doc-z")[0]
    rec_bad = dict(_record(9), page_start="409")
    sub = type("SubChunk", (E.EmbeddedChunk,), {})
    return {
        "bad_record": E.EmbeddedChunk(point_id=E.point_id(rec_bad), record=rec_bad, dense=good.dense, sparse=good.sparse),
        "record_missing_key": E.EmbeddedChunk(point_id=good.point_id, record={k: v for k, v in good.record.items()
                                                                              if k != "part"},
                                              dense=good.dense, sparse=good.sparse),
        "dense_383": E.EmbeddedChunk(point_id=good.point_id, record=good.record, dense=good.dense[:383], sparse=good.sparse),
        "dense_nan": E.EmbeddedChunk(point_id=good.point_id, record=good.record,
                                     dense=(float("nan"),) + good.dense[1:], sparse=good.sparse),
        "dense_list": E.EmbeddedChunk(point_id=good.point_id, record=good.record, dense=list(good.dense), sparse=good.sparse),
        "sparse_pair": E.EmbeddedChunk(point_id=good.point_id, record=good.record, dense=good.dense,
                                       sparse=((1,), (1.0,))),
        "point_id_mismatch": E.EmbeddedChunk(point_id=str(uuid.uuid4()), record=good.record, dense=good.dense,
                                             sparse=good.sparse),
        "duplicate_point_id": "DUP",
        "dict_not_chunk": {"point_id": good.point_id, "record": good.record},
        "none": None,
        "subclass": sub(point_id=good.point_id, record=good.record, dense=good.dense, sparse=good.sparse),
        "control_char_doc_id": "CTRL",
    }


def _bad_list(kind):
    ch = _chunks(n=4)
    item = _bad_items()[kind]
    if item == "DUP":
        item = ch[0]
    elif item == "CTRL":
        rec = dict(_record(3), doc_id="doc\x1fa")
        item = E.EmbeddedChunk(point_id=str(uuid.uuid5(E.NAMESPACE, "x")), record=rec, dense=ch[0].dense,
                               sparse=ch[0].sparse)
    return ch + [item]


@pytest.mark.parametrize("kind", sorted(_bad_items()))
def test_t7_upsert_invalid_chunk_writes_nothing(kind, client):
    """T7 / AC3, L6: one invalid chunk (last in the batch) -> IndexingError/EmbedError and nothing written."""
    index = _index()
    index.ensure_collection(client)
    client.calls.clear()
    with pytest.raises((index.IndexingError, E.EmbedError)):
        index.upsert_chunks(client, _bad_list(kind), batch_size=2)
    assert _raw_count(client) == 0
    assert not WRITE_METHODS & set(client.names()), client.names()


@pytest.mark.parametrize("chunks", [None, "abc", {"a": 1}, 5, b"xx"])
def test_t7_chunks_not_a_sequence(chunks, client):
    """T7 / AC3, L1, L6: chunks that is not a list/tuple of EmbeddedChunk -> IndexingError/EmbedError."""
    index = _index()
    index.ensure_collection(client)
    for fn in (index.upsert_chunks, index.index_chunks):
        with pytest.raises((index.IndexingError, E.EmbedError)):
            fn(client, chunks)
    assert _raw_count(client) == 0


# ================================================================ T8 / AC4 — stale cleanup, stats

def test_t8_reindex_fewer_chunks_removes_stale(client):
    """T8 / AC4: re-index doc A with fewer chunks -> A's stale points removed, doc B untouched, stats correct;
    an identical second run reports deleted_stale == 0."""
    index = _index()
    a5, b3 = _chunks("doc-a", 5), _chunks("doc-b", 3, part="P2")
    s1 = index.index_chunks(client, a5 + b3)
    assert isinstance(s1, index.IndexStats)
    assert (s1.upserted, s1.deleted_stale, s1.total_points) == (8, 0, 8)
    b_before = {k: v for k, v in _raw_points(client).items() if v["doc_id"] == "doc-b"}
    a3 = a5[:3]
    s2 = index.index_chunks(client, a3)
    assert (s2.upserted, s2.deleted_stale, s2.total_points) == (3, 2, 6)
    pts = _raw_points(client)
    assert set(pts) == {c.point_id for c in a3} | set(b_before)
    assert {k: v for k, v in pts.items() if v["doc_id"] == "doc-b"} == b_before
    s3 = index.index_chunks(client, a3)
    assert (s3.upserted, s3.deleted_stale, s3.total_points) == (3, 0, 6)
    assert _raw_points(client) == pts


def test_t8_new_revision_replaces_all_points_of_doc(client):
    """T8 / AC4: re-chunked doc (new revision -> all-new point ids) replaces every old point of that doc."""
    index = _index()
    old = _chunks("doc-a", 4, rev="v1.0")
    other = _chunks("doc-b", 2, part="P2")
    index.index_chunks(client, old + other)
    new = _chunks("doc-a", 2, rev="v2.0")
    s = index.index_chunks(client, new)
    assert (s.upserted, s.deleted_stale, s.total_points) == (2, 4, 4)
    pts = _raw_points(client)
    assert set(pts) == {c.point_id for c in new + other}
    assert all(p["revision"] == "v2.0" for p in pts.values() if p["doc_id"] == "doc-a")


def test_t8_stats_fields():
    """T8 / §4: IndexStats(upserted, deleted_stale, total_points) is a frozen dataclass."""
    index = _index()
    s = index.IndexStats(upserted=1, deleted_stale=2, total_points=3)
    assert (s.upserted, s.deleted_stale, s.total_points) == (1, 2, 3)
    with pytest.raises(Exception):
        s.upserted = 5  # type: ignore[misc]


# ================================================================ T9 / AC4 — count mismatch after write

def test_t9_dropped_point_detected(client):
    """T9 / AC4: a point lost after the write (the client drops one) -> IndexingError, not a silent partial index."""
    index = _index()
    ch = _chunks("doc-a", 4)
    victim = ch[1].point_id

    def drop():
        client.raw("delete")(COLL, points_selector=qm.PointIdsList(points=[victim]))

    client.after_write = drop
    with pytest.raises(index.IndexingError):
        index.index_chunks(client, ch)


# ================================================================ T10 / AC5 — hybrid search

def _search_corpus():
    """P1: 6 chunks of doc-a with distinct dense vectors and a unique sparse term each; P2: doc-b chunks that copy
    the dense vector of a1 and the sparse term of a4 (must never surface for part P1)."""
    a = [_chunk(_record(i, doc="doc-a"), seed=10 + i * 37, sparse=_sparse((1, 0.5), (1000 + i, 1.0))) for i in range(6)]
    b = [_chunk(_record(i, doc="doc-b", part="P2"), seed=10 + 1 * 37, sparse=_sparse((1, 0.5), (1004, 1.0)))
         for i in range(3)]
    return a, b


def _capture_query(client):
    box = {}

    def keep(result, arguments):
        box["result"] = result
        box["args"] = arguments
        return result

    client.after["query_points"] = keep
    return box


def test_t10_dense_and_sparse_surface_part_filtered(client):
    """T10 / AC5: nearest dense vector and exact sparse term both surface; only the requested part; hits are
    SearchHit(point_id str, score float, record = payload) in Qdrant's order; top_k respected."""
    index = _index()
    a, b = _search_corpus()
    index.index_chunks(client, a + b)
    box = _capture_query(client)
    q = _query(a[1].dense, _sparse((1004, 1.0)))
    hits = index.hybrid_search(client, q, part="P1", top_k=2)
    assert len(hits) == 2
    assert {h.point_id for h in hits} == {a[1].point_id, a[4].point_id}
    for h in hits:
        assert isinstance(h, index.SearchHit)
        assert type(h.point_id) is str and type(h.score) is float and math.isfinite(h.score)
        assert type(h.record) is dict and h.record["part"] == "P1" and "embed_text" not in h.record
    by_id = {c.point_id: c for c in a}
    assert all(h.record == _payload(by_id[h.point_id].record) for h in hits)
    assert [h.point_id for h in hits] == [str(p.id) for p in box["result"].points][:2]


@pytest.mark.parametrize("top_k", [1, 3, 6])
def test_t10_top_k_and_order(top_k, client):
    """T10 / AC5, L7: at most top_k hits, all from the part, in the order Qdrant returned them."""
    index = _index()
    a, b = _search_corpus()
    index.index_chunks(client, a + b)
    box = _capture_query(client)
    hits = index.hybrid_search(client, _query(a[0].dense, _sparse((1, 1.0))), part="P1", top_k=top_k, prefetch_k=50)
    assert len(hits) == top_k
    assert [h.point_id for h in hits] == [str(p.id) for p in box["result"].points][:top_k]
    assert [h.score for h in hits] == [float(p.score) for p in box["result"].points][:top_k]
    assert {h.point_id for h in hits} <= {c.point_id for c in a}


def test_t10_empty_sparse_query_returns_dense_hits(client):
    """T10 / AC5: an empty sparse query vector still returns dense results (nearest first)."""
    index = _index()
    a, b = _search_corpus()
    index.index_chunks(client, a + b)
    hits = index.hybrid_search(client, _query(a[3].dense, _sparse()), part="P1", top_k=3)
    assert len(hits) == 3 and hits[0].point_id == a[3].point_id
    assert all(h.record["part"] == "P1" for h in hits)


def test_t10_unknown_part_returns_empty(client):
    """T10 / AC5: a part with no points returns an empty list (not an error, not other parts)."""
    index = _index()
    a, b = _search_corpus()
    index.index_chunks(client, a + b)
    assert index.hybrid_search(client, _query(a[0].dense, _sparse((1, 1.0))), part="P9") == []


# ================================================================ T11 / AC5, L1, L5 — argument matrix

_BAD_INT = [True, False, 8.0, "8", None, b"8", [8]]


def _searchable(client):
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    return index, _query(a[0].dense, _sparse((1, 1.0)))


@pytest.mark.parametrize("top_k", _BAD_INT + [0, -1, 101, 10 ** 6])
def test_t11_top_k_refused(top_k, client):
    """T11 / AC5, L1, L5: top_k must be an exact int in 1..100."""
    index, q = _searchable(client)
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, q, part="P1", top_k=top_k, prefetch_k=200)


@pytest.mark.parametrize("prefetch_k", _BAD_INT + [0, 7, 501, 10 ** 6])
def test_t11_prefetch_k_refused(prefetch_k, client):
    """T11 / AC5, L1, L5: prefetch_k must be an exact int in top_k..500 (top_k=8 here)."""
    index, q = _searchable(client)
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, q, part="P1", top_k=8, prefetch_k=prefetch_k)


@pytest.mark.parametrize("part", ["", None, 1, b"P1", ["P1"], True])
def test_t11_part_refused(part, client):
    """T11 / AC5, L1: part must be a non-empty str."""
    index, q = _searchable(client)
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, q, part=part)


@pytest.mark.parametrize("bs", _BAD_INT + [0, -1, 1025])
def test_t11_batch_size_refused(bs, client):
    """T11 / L1, L5: batch_size must be an exact int in 1..1024 (upsert_chunks and index_chunks); nothing written."""
    index = _index()
    index.ensure_collection(client)
    for fn in (index.upsert_chunks, index.index_chunks):
        with pytest.raises(index.IndexingError):
            fn(client, _chunks(n=2), batch_size=bs)
    assert _raw_count(client) == 0


@pytest.mark.parametrize("recreate", [1, 0, "yes", None, 1.0, "True"])
def test_t11_recreate_refused(recreate, client):
    """T11 / L1: recreate must be an exact bool (ensure_collection and index_chunks)."""
    index = _index()
    with pytest.raises(index.IndexingError):
        index.ensure_collection(client, recreate=recreate)
    with pytest.raises(index.IndexingError):
        index.index_chunks(client, _chunks(n=1), recreate=recreate)
    assert not client.raw("collection_exists")(COLL) or _raw_count(client) == 0


_BAD_COLLECTIONS = ["", "a b", "a/b", "a.b", "x" * 65, None, 1, b"abc", "ü", "abc\n", "abc\x00", "../x", "*"]


@pytest.mark.parametrize("coll", _BAD_COLLECTIONS)
def test_t11_collection_refused(coll, client):
    """T11 / §4, L1, L5: collection must be a non-empty str of [A-Za-z0-9_-], <= 64 chars, on every function."""
    index = _index()
    a, _ = _search_corpus()
    q = _query(a[0].dense)
    calls = [
        lambda: index.ensure_collection(client, collection=coll),
        lambda: index.upsert_chunks(client, a, collection=coll),
        lambda: index.index_chunks(client, a, collection=coll),
        lambda: index.hybrid_search(client, q, part="P1", collection=coll),
        lambda: index.collection_info(client, collection=coll),
    ]
    for call in calls:
        with pytest.raises(index.IndexingError):
            call()
    assert client.raw("get_collections")().collections == []


# ================================================================ T12 / AC5, L6, L7 — returned payloads and scores

def _bad_payloads():
    good = _payload(_record(9, doc="doc-a"))
    out = {
        "missing_page_start": {k: v for k, v in good.items() if k != "page_start"},
        "page_start_str": dict(good, page_start="409"),
        "page_start_zero": dict(good, page_start=0),
        "section_path_str": dict(good, section_path="7 UART"),
        "chunk_type_unknown": dict(good, chunk_type="image"),
        "extra_key": dict(good, extra="x"),
        "has_embed_text": dict(good, embed_text="P1 synthetic"),
        "oversize_int": dict(good, oversize=0),
        "doc_id_control_char": dict(good, doc_id="doc\x1fa"),
        "only_part": {"part": "P1"},
    }
    return out


@pytest.mark.parametrize("kind", sorted(_bad_payloads()))
def test_t12_invalid_stored_payload_raises(kind, client):
    """T12 / AC5, L6: a stored payload that is not a valid chunk record (minus embed_text) -> IndexingError."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    pid = str(uuid.uuid4())
    client.raw("upsert")(COLL, points=[qm.PointStruct(id=pid, vector={"dense": list(a[2].dense)},
                                                      payload=_bad_payloads()[kind])])
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, _query(a[2].dense), part="P1", top_k=8)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("position", [0, -1])
def test_t12_non_finite_score_raises(bad, position, client):
    """T12 / AC5, L7: a non-finite score from the client -> IndexingError."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)

    def poison(result, arguments):
        result.points[position].score = bad
        return result

    client.after["query_points"] = poison
    with pytest.raises(index.IndexingError):
        index.hybrid_search(client, _query(a[0].dense, _sparse((1, 1.0))), part="P1", top_k=4)


# ================================================================ T13 / AC6 — client failures

def _faults():
    req = httpx.Request("GET", "http://127.0.0.1:6333/collections")
    return {
        "unexpected_500": UnexpectedResponse(500, "Internal Server Error", b'{"status":"error"}', httpx.Headers()),
        "unexpected_401": UnexpectedResponse(401, "Unauthorized", b"", httpx.Headers()),
        "response_handling": ResponseHandlingException(httpx.ConnectError("refused", request=req)),
        "connection_error": ConnectionError("Connection refused"),
        "connection_refused": ConnectionRefusedError(111, "Connection refused"),
        "timeout_error": TimeoutError("timed out"),
        "httpx_connect": httpx.ConnectError("refused", request=req),
        "httpx_read_timeout": httpx.ReadTimeout("read timed out", request=req),
    }


def _calls_for(index, client, a, q):
    return {
        "ensure_collection": lambda: index.ensure_collection(client),
        "upsert_chunks": lambda: index.upsert_chunks(client, a),
        "index_chunks": lambda: index.index_chunks(client, a),
        "hybrid_search": lambda: index.hybrid_search(client, q, part="P1"),
        "collection_info": lambda: index.collection_info(client),
    }


@pytest.mark.parametrize("fault", sorted(_faults()))
@pytest.mark.parametrize("fn", ["ensure_collection", "upsert_chunks", "index_chunks", "hybrid_search",
                                "collection_info"])
def test_t13_client_failure_becomes_indexing_error(fn, fault, client):
    """T13 / AC6: every client call raising UnexpectedResponse / ResponseHandlingException / ConnectionError /
    TimeoutError (and the httpx errors under them) surfaces as IndexingError."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    q = _query(a[0].dense, _sparse((1, 1.0)))
    client.fail_all = _faults()[fault]
    with pytest.raises(index.IndexingError):
        _calls_for(index, client, a, q)[fn]()


# ================================================================ T14 / AC7 — CLI

class FakeDense:
    def embed_documents(self, texts):
        return [list(_vec(sum(map(ord, t)) % 9973)) for t in texts]

    def embed_query(self, text):
        return list(_vec(sum(map(ord, text)) % 9973))


class FakeSparse:
    @staticmethod
    def _pair(text):
        s = sum(map(ord, text)) % 9973
        return [1, 2000 + s], [0.5, 1.0]

    def embed_documents(self, texts):
        return [self._pair(t) for t in texts]

    def embed_query(self, text):
        return self._pair(text)


_QDRANT_VARS = ("QDRANT_URL", "QDRANT_API_KEY", "QDRANT_CLOUD_URL", "QDRANT_CLOUD_API_KEY", "QUERY_CACHE_SIZE")


@pytest.fixture
def cli(monkeypatch, tmp_path):
    """CLI environment: cwd = an empty tmp dir (no .env), QDRANT_* unset, synthetic chunk files; os.environ is
    restored exactly afterwards (load_dotenv writes into it). The seam itself is installed by _arm() (CR-1):
    ingest.index.connect -> one shared ProxyClient (records the target it was given),
    ingest.embed.load_backends -> fake backends."""
    saved = dict(os.environ)
    for k in _QDRANT_VARS:
        monkeypatch.delenv(k, raising=False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    a = [_record(i, doc="doc-a", embed_text=f"P1 synthetic body alpha number {i}") for i in range(4)]
    a[2] = _record(2, doc="doc-a", embed_text="P1 synthetic body alpha number 2", register_name="UART_CONF0_REG",
                   register_address="0x0020", chunk_type="register", page_start=812, page_end=813)
    b = [_record(i, doc="doc-b", part="P2", embed_text=f"P2 synthetic body beta number {i}") for i in range(2)]
    _write(chunks / "doc-a.jsonl", a)
    _write(chunks / "doc-b.jsonl", b)
    state = {"client": ProxyClient(), "targets": [], "chunks": chunks, "a": a, "b": b, "work": work, "mp": monkeypatch}
    yield state
    os.environ.clear()
    os.environ.update(saved)


def _arm(state):
    """Import ingest.index inside the test (Appendix B) and install the CLI seam (CR-1)."""
    index = _index()

    def fake_connect(target):
        state["targets"].append(target)
        return state["client"]

    state["mp"].setattr(index, "connect", fake_connect)
    state["mp"].setattr(E, "load_backends", lambda: (FakeDense(), FakeSparse()))
    return index


def _write(path: Path, records):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")


def _run(index, argv, capsys):
    try:
        code = index.main(argv)
    except SystemExit as exc:            # argparse usage errors
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def _num(label: str, out: str) -> float:
    m = re.search(rf"{label}\W{{0,3}}(\d+(?:\.\d+)?)", out)
    assert m, f"{label} not printed in: {out!r}"
    return float(m.group(1))


def _one_line_error(code, err):
    assert code == 1, (code, err)
    assert "Traceback" not in err
    lines = [ln for ln in err.splitlines() if ln.strip()]
    assert len(lines) == 1, err


def test_t14_cli_index_twice_then_stale(cli, capsys):
    """T14 / AC7: index prints upserted / deleted_stale / total_points / seconds and exits 0; the second run reports
    deleted_stale 0; dropping a chunk from a file reports it as stale."""
    index = _arm(cli)
    argv = ["--target", "local", "--chunks", str(cli["chunks"])]
    code, out, err = _run(index, argv, capsys)
    assert code == 0, err
    assert (_num("upserted", out), _num("deleted_stale", out), _num("total_points", out)) == (6, 0, 6)
    assert _num("seconds", out) >= 0
    assert cli["targets"][-1].name == "local" and cli["targets"][-1].url == "http://127.0.0.1:6333"
    code, out, err = _run(index, argv, capsys)
    assert code == 0, err
    assert (_num("upserted", out), _num("deleted_stale", out), _num("total_points", out)) == (6, 0, 6)
    _write(cli["chunks"] / "doc-a.jsonl", cli["a"][:3])
    code, out, err = _run(index, argv, capsys)
    assert code == 0, err
    assert (_num("upserted", out), _num("deleted_stale", out), _num("total_points", out)) == (5, 1, 5)
    assert _raw_count(cli["client"]) == 5


def test_t14_cli_search_prints_ranked_hits(cli, capsys):
    """T14 / AC7: --search prints the top hits (rank, score, doc_id, pages, section, register), part-filtered."""
    index = _arm(cli)
    assert _run(index, ["--target", "local", "--chunks", str(cli["chunks"])], capsys)[0] == 0
    code, out, err = _run(index, ["--target", "local", "--search", "P1 synthetic body alpha number 2",
                                  "--part", "P1", "--k", "3"], capsys)
    assert code == 0, err
    hit_lines = [ln for ln in out.splitlines() if "doc-a" in ln]
    assert len(hit_lines) == 3, out
    first = hit_lines[0]
    assert re.search(r"(?<!\d)1(?!\d)", first) and "812" in first and "UART_CONF0_REG" in first
    assert "7.2 Section 2" in first
    assert "doc-b" not in out


def test_t14_cli_check_prints_config(cli, capsys):
    """T14 / AC7: --check prints the point count and the vector config."""
    index = _arm(cli)
    assert _run(index, ["--target", "local", "--chunks", str(cli["chunks"])], capsys)[0] == 0
    code, out, err = _run(index, ["--target", "local", "--check"], capsys)
    assert code == 0, err
    assert re.search(r"(?<!\d)6(?!\d)", out) and "384" in out
    assert "cosine" in out.lower() and "idf" in out.lower()


@pytest.mark.parametrize("argv", [
    ["--target", "staging"], ["--target", "Local"], [],
    ["--target", "local", "--search", "x", "--part", "P1", "--k", "0"],
    ["--target", "local", "--search", "x", "--part", "P1", "--k", "101"],
    ["--target", "local", "--search", "x", "--part", "P1", "--k", "abc"],
    ["--target", "local", "--search", "x", "--part", "P1", "--k", "1.5"],
    ["--target", "local", "--search", "x"],
])
def test_t14_cli_usage_errors(argv, cli, capsys):
    """T14 / AC7: bad --target, bad --k, --search without --part -> exit != 0, an error message, no traceback."""
    index = _arm(cli)
    assert _run(index, ["--target", "local", "--chunks", str(cli["chunks"])], capsys)[0] == 0
    code, out, err = _run(index, argv, capsys)
    assert code not in (0, None), (code, out, err)
    assert "Traceback" not in out + err
    assert [ln for ln in err.splitlines() if ln.strip()], "no error message on stderr"


@pytest.mark.parametrize("extra", [["--check"], []])
def test_t14_cli_missing_cloud_vars(extra, cli, capsys):
    """T14 / AC7: --target cloud without QDRANT_CLOUD_URL / _API_KEY -> exit 1, one line, nothing connected."""
    index = _arm(cli)
    code, out, err = _run(index, ["--target", "cloud", "--chunks", str(cli["chunks"])] + extra, capsys)
    _one_line_error(code, err)
    assert cli["targets"] == []


def test_t14_cli_no_chunk_files(cli, capsys, tmp_path):
    """T14 / AC7: a --chunks dir without *.jsonl -> exit 1, one line."""
    index = _arm(cli)
    empty = tmp_path / "empty"
    empty.mkdir()
    code, out, err = _run(index, ["--target", "local", "--chunks", str(empty)], capsys)
    _one_line_error(code, err)


# ================================================================ T15 / AC7 — .env does not override

def test_t15_dotenv_loaded_without_override(cli, capsys):
    """T15 / AC7: .env in the working directory is loaded, but variables already set in the environment win."""
    index = _arm(cli)
    (cli["work"] / ".env").write_text(
        "QDRANT_URL=http://from-dotenv:6333\n"
        "QDRANT_CLOUD_URL=https://cloud-from-dotenv.example:6333\n"
        "QDRANT_CLOUD_API_KEY=dotenv-cloud-key\n", encoding="utf-8")
    os.environ["QDRANT_URL"] = "http://from-env:6333"
    index.ensure_collection(cli["client"])
    code, out, err = _run(index, ["--target", "local", "--check"], capsys)
    assert code == 0, err
    assert cli["targets"][-1].url == "http://from-env:6333"
    code, out, err = _run(index, ["--target", "cloud", "--check"], capsys)
    assert code == 0, err
    t = cli["targets"][-1]
    assert (t.name, t.url, t.api_key) == ("cloud", "https://cloud-from-dotenv.example:6333", "dotenv-cloud-key")
    assert "dotenv-cloud-key" not in out + err
    os.environ["QDRANT_CLOUD_API_KEY"] = "env-cloud-key"
    code, out, err = _run(index, ["--target", "cloud", "--check"], capsys)
    assert code == 0, err
    assert cli["targets"][-1].api_key == "env-cloud-key"


# ================================================================ T16 / AC8 — docker-compose.yml

def _port_ok(p) -> tuple[bool, bool]:
    """(binds 127.0.0.1 only, maps 6333->6333)."""
    if isinstance(p, str):
        s = p[:-4] if p.endswith("/tcp") else p
        parts = s.split(":")
        if len(parts) != 3:
            return False, False
        return parts[0] == "127.0.0.1", parts[1:] == ["6333", "6333"]
    if isinstance(p, dict):
        return (p.get("host_ip") == "127.0.0.1",
                str(p.get("published")) == "6333" and str(p.get("target")) == "6333")
    return False, False


def _volume_ok(v) -> bool:
    if isinstance(v, str):
        return v in ("qdrant_storage:/qdrant/storage", "qdrant_storage:/qdrant/storage:rw")
    if isinstance(v, dict):
        return v.get("type") == "volume" and v.get("source") == "qdrant_storage" and v.get("target") == "/qdrant/storage"
    return False


def test_t16_docker_compose():
    """T16 / AC8: service qdrant runs qdrant/qdrant:v1.20.3, every published port binds 127.0.0.1 only and 6333 is
    published, named volume qdrant_storage mounted at /qdrant/storage and declared at top level."""
    path = ROOT / "docker-compose.yml"
    assert path.is_file(), "docker-compose.yml missing"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    svc = doc["services"]["qdrant"]
    assert svc["image"] == "qdrant/qdrant:v1.20.3"
    ports = svc.get("ports") or []
    checks = [_port_ok(p) for p in ports]
    assert checks and all(local for local, _ in checks), ports
    assert any(m for _, m in checks), ports
    assert svc.get("network_mode") != "host"
    assert any(_volume_ok(v) for v in svc.get("volumes") or []), svc.get("volumes")
    assert "qdrant_storage" in (doc.get("volumes") or {})


# ================================================================ T17 / AC10 — import is light

_T17_PRELUDE = f"""
import sys, json
sys.path.insert(0, {str(ROOT)!r})
"""
_T17_SPY = """
import qdrant_client
from qdrant_client.qdrant_remote import QdrantRemote
from qdrant_client.local.qdrant_local import QdrantLocal
made = []
def spy(cls):
    orig = cls.__init__
    def init(self, *a, **k):
        made.append(cls.__name__)
        orig(self, *a, **k)
    cls.__init__ = init
for cls in (qdrant_client.QdrantClient, QdrantRemote, QdrantLocal):
    spy(cls)
"""
_HEAVY = ("fastembed", "onnxruntime", "dotenv", "tokenizers", "huggingface_hub")


def _t17_run(code):
    res = subprocess.run([sys.executable, "-I", "-c", _T17_PRELUDE + code], cwd=ROOT, capture_output=True, text=True,
                         timeout=60)
    assert res.returncode == 0, res.stderr[-800:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_t17_import_without_fastembed_available():
    """T17 / AC10 (reading CR-2): with fastembed made unimportable, `import ingest.index` still succeeds (it does not
    import fastembed itself), loads no dotenv, and constructs no Qdrant client."""
    got = _t17_run("""
sys.modules["fastembed"] = None          # any `import fastembed` now raises ImportError
""" + _T17_SPY + """
import ingest.index
print(json.dumps({"made": made, "dotenv": "dotenv" in sys.modules}))
""")
    assert got == {"made": [], "dotenv": False}


def test_t17_import_adds_nothing_heavy_beyond_qdrant_client():
    """T17 / AC10 (reading CR-2): importing ingest.index after qdrant_client loads no further fastembed / onnxruntime /
    dotenv / tokenizers / huggingface_hub module, never dotenv at all, and constructs no Qdrant client.
    (qdrant-client 1.20.1 itself imports fastembed when it is installed: qdrant_client/fastembed_common.py.)"""
    got = _t17_run(_T17_SPY + f"""
mid = set(sys.modules)
import ingest.index
new = sorted(m for m in set(sys.modules) - mid if m.split(".")[0] in {_HEAVY!r})
print(json.dumps({{"made": made, "new_heavy": new, "dotenv": "dotenv" in sys.modules}}))
""")
    assert got == {"made": [], "new_heavy": [], "dotenv": False}


# ================================================================ M-rows (attack matrix)

def test_m1_order_is_qdrants_not_resorted(client):
    """M1 / L7, AC5: hits follow the order the client returned, even when scores are not descending (no re-sort)."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)

    box = {}

    def reverse(result, arguments):
        result.points = list(reversed(result.points))
        box["result"] = result
        return result

    client.after["query_points"] = reverse
    hits = index.hybrid_search(client, _query(a[0].dense, _sparse((1, 1.0))), part="P1", top_k=5)
    assert [h.point_id for h in hits] == [str(p.id) for p in box["result"].points][:5]
    assert [h.score for h in hits] == [float(p.score) for p in box["result"].points][:5]


def test_m2_index_chunks_invalid_input_keeps_existing_points(client):
    """M2 / L6, AC3, AC4: index_chunks with one invalid chunk writes nothing and deletes nothing."""
    index = _index()
    index.index_chunks(client, _chunks("doc-a", 5) + _chunks("doc-b", 2, part="P2"))
    before = _raw_points(client)
    client.calls.clear()
    with pytest.raises((index.IndexingError, E.EmbedError)):
        index.index_chunks(client, _bad_list("dense_383")[:2] + [_bad_list("dense_383")[-1]])
    assert _raw_points(client) == before
    assert not WRITE_METHODS & set(client.names()), client.names()


def test_m3_stale_point_that_survives_is_detected(client):
    """M3 / L5, AC4: if a stale point is still there after cleanup (delete had no effect), the count check raises."""
    index = _index()
    a5 = _chunks("doc-a", 5)
    index.index_chunks(client, a5)
    ghost = a5[4]

    def resurrect():
        client.raw("upsert")(COLL, points=[qm.PointStruct(id=ghost.point_id, vector={"dense": list(ghost.dense)},
                                                          payload=_payload(ghost.record))])

    client.after_write = resurrect
    with pytest.raises(index.IndexingError):
        index.index_chunks(client, a5[:3])


@pytest.mark.parametrize("coll", ["x" * 64, "A", "microai_test_" + "0123456789abcdef" * 2, "a-b_C9"])
def test_m4_collection_names_accepted(coll, client):
    """M4 / L1, L5 green control: valid collection names (64 chars, single char, temp-name shape) work end to end."""
    index = _index()
    a, _ = _search_corpus()
    stats = index.index_chunks(client, a, collection=coll)
    assert stats.total_points == 6
    assert index.collection_info(client, collection=coll)["points"] == 6
    assert len(index.hybrid_search(client, _query(a[0].dense), part="P1", collection=coll)) > 0


def test_m5_stale_cleanup_matches_doc_id_exactly(client):
    """M5 / L8, AC4: stale cleanup of doc 'doc-a' never touches look-alike ids ('doc-a2', 'DOC-A', 'doc-a ',
    'doc'); every stored id is embed.point_id of its record."""
    index = _index()
    neighbours = _chunks("doc-a2", 2) + _chunks("DOC-A", 2) + _chunks("doc", 2) + _chunks("xdoc-a", 2)
    index.index_chunks(client, _chunks("doc-a", 4) + neighbours)
    before = {k: v for k, v in _raw_points(client).items() if v["doc_id"] != "doc-a"}
    s = index.index_chunks(client, _chunks("doc-a", 1))
    assert s.deleted_stale == 3 and s.total_points == 1 + len(neighbours)
    pts = _raw_points(client)
    assert {k: v for k, v in pts.items() if v["doc_id"] != "doc-a"} == before
    for pid, payload in pts.items():
        assert pid == E.point_id(dict(payload, embed_text="x"))


def test_m6_input_not_mutated(client):
    """M6 / AC3: upsert/index never mutate the caller's records (embed_text stays in the record)."""
    index = _index()
    ch = _chunks(n=3)
    snapshot = [json.dumps(c.record, sort_keys=True) for c in ch]
    index.index_chunks(client, ch)
    index.upsert_chunks(client, ch)
    assert [json.dumps(c.record, sort_keys=True) for c in ch] == snapshot
    assert all("embed_text" in c.record for c in ch)


def test_m7_one_query_dense_sparse_rrf(client):
    """M7 / AC5: exactly one query_points call: prefetch dense + sparse (both filtered by part, limit prefetch_k),
    fused with RRF, limit top_k."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    client.calls.clear()
    index.hybrid_search(client, _query(a[0].dense, _sparse((1, 1.0))), part="P1", top_k=4, prefetch_k=40)
    qcalls = [args for n, args in client.calls if n.startswith("query") or n.startswith("search")]
    assert len(qcalls) == 1 and client.names().count("query_points") == 1, client.names()
    args = qcalls[0]
    assert args["collection_name"] == COLL
    q = args.get("query")
    assert isinstance(q, qm.FusionQuery) and q.fusion == qm.Fusion.RRF
    assert args.get("limit") == 4
    pre = args.get("prefetch")
    assert isinstance(pre, list) and len(pre) == 2
    assert sorted(p.using for p in pre) == ["dense", "sparse"]
    for p in pre:
        assert p.limit == 40
        assert p.filter is not None and "P1" in repr(p.filter) and "part" in repr(p.filter)


@pytest.mark.parametrize("kind", ["list_dense", "tuple_sparse", "subclass", "dict", "none", "dense_383", "nan"])
def test_m8_forged_query_refused_before_client(kind, client):
    """M8 / L6: forged or corrupted QueryVectors -> EmbedError/IndexingError before any query is sent."""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    d = a[0].dense
    sub = type("SubQ", (E.QueryVectors,), {})
    q = {
        "list_dense": E.QueryVectors(dense=list(d), sparse=_sparse()),
        "tuple_sparse": E.QueryVectors(dense=d, sparse=((1,), (1.0,))),
        "subclass": sub(dense=d, sparse=_sparse()),
        "dict": {"dense": d, "sparse": _sparse()},
        "none": None,
        "dense_383": E.QueryVectors(dense=d[:383], sparse=_sparse()),
        "nan": E.QueryVectors(dense=(float("nan"),) + d[1:], sparse=_sparse()),
    }[kind]
    client.calls.clear()
    with pytest.raises((index.IndexingError, E.EmbedError)):
        index.hybrid_search(client, q, part="P1")
    assert not [n for n in client.names() if n.startswith("query") or n.startswith("search")]


@pytest.mark.parametrize("fault", ["response_handling", "unexpected_500", "timeout_error"])
@pytest.mark.parametrize("fn", ["ensure_collection", "upsert_chunks", "index_chunks", "hybrid_search",
                                "collection_info"])
def test_m9_every_client_call_is_wrapped(fn, fault, client):
    """M9 / AC6, §8 fail loudly: for each function, a fault on ANY ONE of the client methods it calls (one at a time)
    surfaces as IndexingError — no unwrapped call."""
    index = _index()
    a, _ = _search_corpus()
    q = _query(a[0].dense, _sparse((1, 1.0)))
    seed = a
    index.index_chunks(client, seed)
    client.calls.clear()
    _calls_for(index, client, a, q)[fn]()
    used = sorted({n for n, _ in client.calls})
    assert used, "function made no client call"
    for name in used:
        fresh = ProxyClient()
        index.index_chunks(fresh, seed)
        fresh.fail = {name: _faults()[fault]}
        with pytest.raises(index.IndexingError):
            _calls_for(index, fresh, a, q)[fn]()


def test_m10_cli_recreate_drops_other_docs(cli, capsys):
    """M10 / AC7: --recreate drops the collection first, so points of documents not in --chunks disappear."""
    index = _arm(cli)
    index.index_chunks(cli["client"], _chunks("doc-c", 3, part="P3"))
    code, out, err = _run(index, ["--target", "local", "--chunks", str(cli["chunks"])], capsys)
    assert code == 0, err
    assert _num("total_points", out) == 9
    code, out, err = _run(index, ["--target", "local", "--chunks", str(cli["chunks"]), "--recreate"], capsys)
    assert code == 0, err
    assert _num("total_points", out) == 6 and _num("upserted", out) == 6
    assert not any(p["doc_id"] == "doc-c" for p in _raw_points(cli["client"]).values())


@pytest.mark.parametrize("argv_tail", [["--check"], [], ["--search", "P1 synthetic", "--part", "P1"]])
def test_m11_cli_failure_names_target_not_key(argv_tail, cli, capsys, caplog):
    """M11 / AC6, AC7: a Qdrant failure in the CLI -> exit 1, one line naming the target name and URL, never the key,
    no traceback; logs free of the key."""
    index = _arm(cli)
    caplog.set_level(logging.DEBUG)
    os.environ["QDRANT_URL"] = "http://qdrant-box:6333"
    os.environ["QDRANT_API_KEY"] = FAKE_KEY
    cli["client"].fail_all = ResponseHandlingException(ConnectionRefusedError(111, "Connection refused"))
    code, out, err = _run(index, ["--target", "local", "--chunks", str(cli["chunks"])] + argv_tail, capsys)
    _one_line_error(code, err)
    assert "local" in err and "http://qdrant-box:6333" in err
    assert _no_key(out + err)
    assert all(_no_key(str(r.__dict__)) for r in caplog.records)


def test_m12_constants():
    """M12 / §4: public constants have the planned values."""
    index = _index()
    assert (index.COLLECTION, index.DENSE, index.SPARSE) == ("microai_chunks", "dense", "sparse")
    assert index.PAYLOAD_INDEXES == ("part", "doc_type", "chunk_type", "doc_id")
    assert (index.DEFAULT_BATCH_SIZE, index.MAX_BATCH_SIZE) == (64, 1024)
    assert (index.DEFAULT_TOP_K, index.MAX_TOP_K, index.DEFAULT_PREFETCH_K, index.MAX_PREFETCH_K) == (8, 100, 50, 500)
    assert index.MAX_ENV_VALUE_CHARS == 2048
    assert index.LOCAL_DEFAULT_URL == "http://127.0.0.1:6333"


@pytest.mark.parametrize("kw", [dict(top_k=1, prefetch_k=1), dict(top_k=100, prefetch_k=100),
                                dict(top_k=8, prefetch_k=500), dict(top_k=100, prefetch_k=500)])
def test_m13_search_bounds_accepted(kw, client):
    """M13 / L1, L5 green control: top_k 1 and 100, prefetch_k == top_k and 500 are accepted."""
    index, q = _searchable(client)
    hits = index.hybrid_search(client, q, part="P1", **kw)
    assert 1 <= len(hits) <= kw["top_k"]


def test_m14_collection_info(client):
    """M14 / §4, AC7: collection_info returns points, dense_size, dense_distance, sparse_modifier."""
    index = _index()
    index.index_chunks(client, _chunks(n=3))
    info = index.collection_info(client)
    assert set(info) >= {"points", "dense_size", "dense_distance", "sparse_modifier"}
    assert info["points"] == 3 and info["dense_size"] == DIM
    assert "cosine" in str(info["dense_distance"]).lower() and "idf" in str(info["sparse_modifier"]).lower()


# ================================================================ R1-R5 — class regressions for Verify 1 D1, D2, O1
# Added by the Tester (regressions) after Verify attempt 1 (test-report.md "Regressions for D1, D2, O1").
# Every synthetic key holds MARK, so a leak is caught whole, partially or in an encoded form that keeps the letters.
# Real connections only go to 127.0.0.1:9 (discard port, nothing listens), `.invalid` hosts (RFC 2606, never
# resolve) or a local stub server started by the test; proxies are switched off. No external network.

MARK = "SEKRIT"


def _chain(exc):
    """Every exception reachable from exc (context, cause, ResponseHandlingException.source), exc itself excluded."""
    seen, todo, out = {id(exc)}, [exc.__context__, exc.__cause__], []
    while todo:
        e = todo.pop()
        if not isinstance(e, BaseException) or id(e) in seen:
            continue
        seen.add(id(e))
        out.append(e)
        todo += [e.__context__, e.__cause__, getattr(e, "source", None)]
    return out


def _views(e) -> str:
    """repr / str / args / content / object (UnicodeEncodeError keeps the whole string) / source of one exception."""
    parts = [repr(e), str(e), repr(getattr(e, "args", ()))]
    for attr in ("content", "object", "source"):
        v = getattr(e, attr, None)
        if isinstance(v, (bytes, bytearray)):
            parts.append(bytes(v).decode("utf-8", "replace"))
        elif v is not None:
            parts.append(repr(v))
    return " ".join(parts)


def _assert_chain_clean(exc, *needles):
    """D2 rule: the IndexingError is not chained (`__cause__` None) and nothing in its `__context__` chain holds the
    secret (repr, str, args, `.content`, `.object`, `.source`)."""
    assert exc.__cause__ is None, f"IndexingError chained from {type(exc.__cause__).__name__}"
    for c in _chain(exc):
        v = _views(c)
        for n in needles:
            assert n not in v, f"chained {type(c).__name__} still holds the secret"


def _assert_no_key(exc, key):
    """D1/D2 rule: the key (whole, or its MARK) is not in str / repr / formatted traceback, and the chain is clean."""
    needles = [n for n in (key, MARK) if n]
    for text in (str(exc), repr(exc), "".join(traceback.format_exception(exc))):
        for n in needles:
            assert n not in text, "key text in the IndexingError output"
    _assert_chain_clean(exc, *needles)


def _expect_indexing_error(index, fn, key, what):
    try:
        fn()
    except index.IndexingError as exc:
        _assert_no_key(exc, key)
        return
    except Exception as exc:  # noqa: BLE001 - the defect class: a raw library error escapes
        pytest.fail(f"{what}: {type(exc).__module__}.{type(exc).__name__} escaped (must be IndexingError)")
    pytest.fail(f"{what}: no error against an unreachable target")


_R1_KEYS = {
    "e_acute": f"caf\u00e9-{MARK}-1",
    "smart_quotes": f"\u201c{MARK}-2\u201d",
    "nbsp_inside": f"{MARK}\u00a0nb-3",
    "nbsp_end": f"{MARK}-4\u00a0",
    "emoji": f"{MARK}-\U0001F511-5",
    "zero_width_space": f"{MARK}\u200b-6",
    "ideographic_space_inside": f"{MARK}\u3000x-7",
    "latin1_y_umlaut": f"{MARK}-8\u00ff",
    "bom_inside": f"{MARK}\ufeff-9",
    "space_inside": f"{MARK} key 10",
    "spaces_inside": f"a b {MARK} c d",
    "leading_space": f" {MARK}-12",
}
_R1_URLS = {
    "non_ascii_host": "http://h\u00e9.invalid:9",
    "non_ascii_path": "http://127.0.0.1:9/p\u00e9",
    "ideographic_space_host": "https://h\u3000x",
    "ideographic_space_host_port": "http://h\u3000x.invalid:9",
    "ideographic_space_path": "http://127.0.0.1:9/a\u3000b",
    "nbsp_host": "http://h\u00a0x.invalid:9",
    "zero_width_host": "http://h\u200bx.invalid:9",
    "fullwidth_dot_host": "http://h\uff0ex:9",
    "pct00_host": "http://h%00:1",
    "pct00_ip": "http://127.0.0.1%00:9",
    "pct41_host": "http://h%41.invalid:1",
    "invalid_idna": "http://xn--zz:6333",
    "invalid_idna_label": "http://xn--zz.invalid:9",
    "empty_host": "http://:6333",
    "port_0": "http://qdrant.invalid:0",
    "port_65536": "http://127.0.0.1:65536",
    "port_abc": "http://127.0.0.1:abc",
    "port_negative": "http://127.0.0.1:-1",
}
_R1_CASES = ([pytest.param("key", v, id=f"key-{k}") for k, v in _R1_KEYS.items()]
             + [pytest.param("url", v, id=f"url-{k}") for k, v in _R1_URLS.items()])


@pytest.mark.parametrize("kind,value", _R1_CASES)
@pytest.mark.parametrize("entry", ["target_from_env", "QdrantTarget"])
def test_r1_unusable_key_or_url_never_escapes_raw(entry, kind, value, monkeypatch, caplog):
    """R1 / D1 class (AC1, AC6, AC7, L6 validate whole at entry): a key or URL the HTTP client cannot use (non-ASCII,
    smart quotes, NBSP, emoji, zero-width, spaces; non-ASCII / ideographic-space / %00 / invalid-IDNA host, empty
    host, port 0 / 65536 / abc / -1), reached through target_from_env or the QdrantTarget constructor, is either
    refused there with IndexingError, or connect and every public function raise IndexingError — never
    UnicodeEncodeError / LocationParseError / IDNAError / ValueError. The key text is never in the message, the
    formatted traceback, logs, or the exception chain."""
    index = _index()
    _proxies_off(monkeypatch)
    caplog.set_level(logging.DEBUG)
    url, key = ("http://127.0.0.1:9", value) if kind == "key" else (value, f"{MARK}-url-case-key")
    box = {}

    def build():
        if entry == "target_from_env":
            box["t"] = index.target_from_env("local", {"QDRANT_URL": url, "QDRANT_API_KEY": key})
        else:
            box["t"] = index.QdrantTarget("local", url, key)

    def run():
        try:
            build()
        except index.IndexingError as exc:
            _assert_no_key(exc, key)
            return
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f"{entry}: {type(exc).__module__}.{type(exc).__name__} escaped (must be IndexingError)")
        try:
            box["c"] = index.connect(box["t"])
        except index.IndexingError as exc:
            _assert_no_key(exc, key)
            return
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f"connect: {type(exc).__module__}.{type(exc).__name__} escaped (must be IndexingError)")
        a = _chunks(n=2)
        q = _query(a[0].dense, _sparse((1, 1.0)))
        for name, call in _calls_for(index, box["c"], a, q).items():
            _expect_indexing_error(index, call, key, name)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")              # qdrant-client: "Api key is used with an insecure connection"
        run()
    assert all(MARK not in str(r.__dict__) for r in caplog.records)


def _quoted_env(var, value):
    """One `.env` line `VAR='value'` (built here so the synthetic key never sits next to `KEY='` in the source, CR-4)."""
    return f"{var}='{value}'"


_R2_CASES = {
    "key_e_acute": ("cloud", ["QDRANT_CLOUD_URL=https://127.0.0.1:9",
                              _quoted_env("QDRANT_CLOUD_API_KEY", f"caf\u00e9-{MARK}-1")]),
    "key_smart_quotes": ("cloud", ["QDRANT_CLOUD_URL=https://127.0.0.1:9",
                                   _quoted_env("QDRANT_CLOUD_API_KEY", f"\u201c{MARK}-2\u201d")]),
    "key_nbsp": ("local", ["QDRANT_URL=http://127.0.0.1:9", _quoted_env("QDRANT_API_KEY", f"{MARK}\u00a0nb-3")]),
    "key_emoji": ("cloud", ["QDRANT_CLOUD_URL=https://127.0.0.1:9",
                            _quoted_env("QDRANT_CLOUD_API_KEY", f"{MARK}-\U0001F511-5")]),
    "key_zero_width": ("local", ["QDRANT_URL=http://127.0.0.1:9", _quoted_env("QDRANT_API_KEY", f"{MARK}\u200b-6")]),
    "key_space_inside": ("local", ["QDRANT_URL=http://127.0.0.1:9", _quoted_env("QDRANT_API_KEY", f"{MARK} key 10")]),
    "url_ideographic_space": ("local", ["QDRANT_URL='https://h\u3000x'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_pct00": ("local", ["QDRANT_URL='http://h%00:1'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_invalid_idna": ("local", ["QDRANT_URL='http://xn--zz:6333'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_zero_width_host": ("local", ["QDRANT_URL='http://h\u200bx.invalid:9'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_cloud_invalid_idna": ("cloud", ["QDRANT_CLOUD_URL='https://xn--zz.invalid'",
                                         f"QDRANT_CLOUD_API_KEY={MARK}-cli"]),
    "url_empty_host": ("local", ["QDRANT_URL='http://:6333'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_port_65536": ("local", ["QDRANT_URL='http://127.0.0.1:65536'", f"QDRANT_API_KEY={MARK}-cli"]),
    "url_port_abc": ("local", ["QDRANT_URL='http://127.0.0.1:abc'", f"QDRANT_API_KEY={MARK}-cli"]),
}
_R2_MODES = {"check": ["--check"], "index": [], "search": ["--search", "P1 synthetic", "--part", "P1"]}
_DOTENV_WARNING = "python-dotenv could not parse statement"


def _cli_one_error_line(index, argv, capsys):
    """Run main in-process: an exception escaping main is what prints a traceback for `python -m ingest.index`."""
    try:
        code = index.main(argv)
    except SystemExit as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"main let {type(exc).__module__}.{type(exc).__name__} escape (the CLI prints a traceback)")
    out, err = capsys.readouterr()
    assert code == 1, (code, err)
    assert "Traceback" not in err
    lines = [ln for ln in err.splitlines() if ln.strip() and not ln.startswith(_DOTENV_WARNING)]
    assert len(lines) == 1 and lines[0].startswith("error:"), err
    return out, err


@pytest.mark.parametrize("mode", sorted(_R2_MODES))
@pytest.mark.parametrize("case", sorted(_R2_CASES))
def test_r2_cli_unusable_dotenv_value_one_error_line(case, mode, cli, capsys, caplog):
    """R2 / D1 class at the CLI (AC1, AC7, CR-1 c): `.env` holding a key or URL the client cannot use -> exit 1,
    exactly one `error:` line on stderr (python-dotenv's own parse warnings ignored), no traceback, and the key
    text is in neither stdout, stderr nor logs. The real `connect` is used; only the embedding backends are faked."""
    index = _index()
    _proxies_off(cli["mp"])
    cli["mp"].setattr(E, "load_backends", lambda: (FakeDense(), FakeSparse()))
    caplog.set_level(logging.DEBUG)
    target, lines = _R2_CASES[case]
    (cli["work"] / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    argv = ["--target", target, "--chunks", str(cli["chunks"])] + _R2_MODES[mode]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out, err = _cli_one_error_line(index, argv, capsys)
    assert MARK not in out + err
    assert all(MARK not in str(r.__dict__) for r in caplog.records)


_ECHO_PREFIX = "invalid api" + "-key: "   # split so the secret scan does not read the echo body as a credential (CR-4)


class _EchoKeyServer(HTTPServer):
    form = "raw"


class _EchoKeyHandler(BaseHTTPRequestHandler):
    """Answers every request 401 with the received api-key header echoed in the body, in the server's `form`."""

    def log_message(self, *args):
        pass

    def _answer(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        key = self.headers.get("api-key", "")
        form = self.server.form
        if form == "json":
            body = '{"status": {"error": "' + _ECHO_PREFIX + json.dumps(key)[1:-1] + '"}, "time": 0.0}'
        elif form == "url":
            body = f"invalid api-key: {quote(key, safe='')}"
        else:
            body = f"invalid api-key: {key}"
        data = body.encode("utf-8")
        self.send_response(401)
        self.send_header("Content-Type", "application/json" if form == "json" else "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _answer


@pytest.fixture
def echo_server(monkeypatch):
    _proxies_off(monkeypatch)
    srv = _EchoKeyServer(("127.0.0.1", 0), _EchoKeyHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    th.join(5)


_R3_KEYS = {
    "double_quote": f'quo"te-{MARK}-1',
    "backslash": f"back\\slash-{MARK}-2",
    "url_specials": f"sl/a+sh=?{MARK}&3",
    "tab_inside": f"tab\t{MARK}-4",
    "plain": f"plain-{MARK}-5",
}


@pytest.mark.parametrize("call", ["collection_info", "ensure_collection", "hybrid_search"])
@pytest.mark.parametrize("form", ["raw", "json", "url"])
@pytest.mark.parametrize("key_id", sorted(_R3_KEYS))
def test_r3_echoed_key_not_in_error_nor_chain(key_id, form, call, echo_server, caplog):
    """R3 / D2 class (AC1, AC6): a server (or proxy) answering 401 with the api-key echoed raw, JSON-escaped
    (`json.dumps(key)[1:-1]`) or URL-encoded -> IndexingError whose message / repr / formatted traceback hold none of
    these forms, `__cause__` is None and no exception in its `__context__` chain holds the key (repr, str, args,
    `.content`). Base64 or other encodings are not required (unbounded; real Qdrant echoes nothing)."""
    index = _index()
    key = _R3_KEYS[key_id]
    echo_server.form = form
    caplog.set_level(logging.DEBUG)
    t = index.target_from_env("local", {"QDRANT_URL": f"http://127.0.0.1:{echo_server.server_address[1]}",
                                        "QDRANT_API_KEY": key})
    assert t.api_key == key
    a = _chunks(n=2)
    q = _query(a[0].dense, _sparse((1, 1.0)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        client = index.connect(t)
        with pytest.raises(index.IndexingError) as ei:
            _calls_for(index, client, a, q)[call]()
    exc = ei.value
    for form_text in (key, json.dumps(key)[1:-1], quote(key, safe="")):
        assert form_text not in str(exc) and form_text not in repr(exc)
    _assert_no_key(exc, key)
    assert all(MARK not in str(r.__dict__) for r in caplog.records)


def _marked_faults():
    req = httpx.Request("GET", "http://127.0.0.1:6333/collections")
    return {
        "unexpected_401": UnexpectedResponse(401, "Unauthorized", f'{{"error": "bad key {MARK}-c1"}}'.encode(),
                                             httpx.Headers({"x-echo": f"{MARK}-c1"})),
        "response_handling": ResponseHandlingException(httpx.ConnectError(f"refused {MARK}-c2", request=req)),
        "connection_error": ConnectionError(f"refused {MARK}-c3"),
        "timeout_error": TimeoutError(f"timed out {MARK}-c4"),
        "httpx_connect": httpx.ConnectError(f"refused {MARK}-c5", request=req),
        "httpx_read_timeout": httpx.ReadTimeout(f"read timed out {MARK}-c6", request=req),
    }


@pytest.mark.parametrize("fault", sorted(_marked_faults()))
@pytest.mark.parametrize("fn", ["ensure_collection", "upsert_chunks", "index_chunks", "hybrid_search",
                                "collection_info"])
def test_r4_converted_failure_keeps_no_chain(fn, fault, client):
    """R4 / D2 class (AC1, AC6): for every client failure type converted to IndexingError (T13 set) and every public
    function, the original exception (which can carry the key in its text or `.content`) is not kept:
    `__cause__` is None and the `__context__` chain holds nothing of the original's text. (The message itself is not
    checked here: these functions cannot know a key they were never given — R3 covers the message.)"""
    index = _index()
    a, _ = _search_corpus()
    index.index_chunks(client, a)
    q = _query(a[0].dense, _sparse((1, 1.0)))
    client.fail_all = _marked_faults()[fault]
    with pytest.raises(index.IndexingError) as ei:
        _calls_for(index, client, a, q)[fn]()
    _assert_chain_clean(ei.value, MARK)


_R5_ERRORS = {
    "embed_error": lambda: E.EmbedError("embedding backends unavailable"),
    "value_error_model_download": lambda: ValueError("Could not load model BAAI/bge-small-en-v1.5 from any source."),
}


@pytest.mark.parametrize("error", sorted(_R5_ERRORS))
@pytest.mark.parametrize("mode", ["index", "search"])
def test_r5_cli_backend_load_failure_one_error_line(mode, error, cli, capsys):
    """R5 / O1 at this task's boundary (AC7, CR-1 c): `ingest.embed.load_backends` raising EmbedError or ValueError
    (FastEmbed's "Could not load model ... from any source" when offline) in index and --search mode -> exit 1,
    exactly one `error:` line, no traceback. The EmbedError rows are green controls (already handled)."""
    index = _arm(cli)

    def boom():
        raise _R5_ERRORS[error]()

    cli["mp"].setattr(E, "load_backends", boom)
    argv = ["--target", "local", "--chunks", str(cli["chunks"])] + _R2_MODES[mode]
    _cli_one_error_line(index, argv, capsys)


# ================================================================ R6-R9 — class regressions for Verify 2 D3
# Added by the Tester (regressions) after Verify attempt 2 (test-report.md "Regressions for D3").
# D3: a reply with HTTP 200 whose body is not a Qdrant reply (no `result`, `"result": null`, wrong type or shape,
# empty, not JSON, an HTML page) must surface as IndexingError (plan §8 "every Qdrant error -> IndexingError",
# AC6, AC7, CR-1 c), never as a raw AssertionError / KeyError / TypeError / AttributeError / pydantic
# ValidationError. The server is `_FakeQdrant`, a local stub (127.0.0.1, proxies off) that speaks just enough of
# Qdrant's REST API for the calls ingest.index makes, keeps points in memory, and answers malformed-but-200 replies
# for the chosen endpoints. R9 (green controls) proves the stub is a working Qdrant stand-in and pins which
# endpoint each public function reaches, so no R6 case can pass without its malformed reply being served.

_QD_ROUTES = (                     # (endpoint, HTTP method, path after /collections/<name>)
    ("collection_exists", "GET", "/exists"),
    ("get_collection", "GET", ""),
    ("delete_collection", "DELETE", ""),
    ("create_collection", "PUT", ""),
    ("create_payload_index", "PUT", "/index"),
    ("upsert", "PUT", "/points"),
    ("count", "POST", "/points/count"),
    ("delete_points", "POST", "/points/delete"),
    ("query_points", "POST", "/points/query"),
)
_QD_BOOL_ENDPOINTS = frozenset({"delete_collection", "create_collection"})
_QD_INNER_WRONG = {               # a `result` object of the right outer type whose fields are wrong
    "collection_exists": {"exists": "maybe"},
    "get_collection": {"status": "green", "config": None},
    "delete_collection": [None],
    "create_collection": [None],
    "create_payload_index": {"operation_id": 1, "status": None},
    "upsert": {"operation_id": 1, "status": None},
    "count": {"count": None},
    "delete_points": {"operation_id": 1, "status": None},
    "query_points": {"points": None},
}


def _qd_json(obj) -> tuple[str, bytes]:
    return "application/json", json.dumps(obj).encode("utf-8")


_QD_FORMS = {                     # form -> fn(endpoint) -> (content type, body); every one is sent with HTTP 200
    "no_result": lambda ep: _qd_json({"status": "ok", "time": 0.001}),
    "result_null": lambda ep: _qd_json({"result": None, "status": "ok", "time": 0.001}),
    "result_list": lambda ep: _qd_json({"result": [1, 2], "status": "ok", "time": 0.001}),
    "result_str": lambda ep: _qd_json({"result": "garbage", "status": "ok", "time": 0.001}),
    "result_wrong_obj": lambda ep: _qd_json({"result": {"unexpected": 1}, "status": "ok", "time": 0.001}),
    "result_inner_wrong": lambda ep: _qd_json({"result": _QD_INNER_WRONG[ep], "status": "ok", "time": 0.001}),
    "top_null": lambda ep: ("application/json", b"null"),
    "top_list": lambda ep: ("application/json", b"[]"),
    "empty_body": lambda ep: ("application/json", b""),
    "non_json": lambda ep: ("text/plain", b"OK not json {"),
    "html_page": lambda ep: ("text/html; charset=utf-8",
                             b"<!DOCTYPE html><html><head><title>Welcome</title></head><body>It works</body></html>"),
}
_QD_D3_FORMS = ("no_result", "result_null")          # the reported D3 shapes (qdrant-client `assert result is not None`)


def _qd_collection_info() -> dict:
    """A real CollectionInfo of the expected configuration (dense 384 cosine + sparse IDF), as JSON."""
    c = QdrantClient(":memory:")
    c.create_collection(COLL, vectors_config={"dense": qm.VectorParams(size=DIM, distance=qm.Distance.COSINE)},
                        sparse_vectors_config={"sparse": qm.SparseVectorParams(modifier=qm.Modifier.IDF)})
    info = json.loads(c.get_collection(COLL).model_dump_json())
    info["payload_schema"] = {}
    return info


def _qd_match(flt, pid, payload) -> bool:
    if not flt:
        return True
    for cond in flt.get("must") or []:
        if "has_id" in cond and pid not in cond["has_id"]:
            return False
        if "key" in cond and payload.get(cond["key"]) != cond["match"]["value"]:
            return False
    for cond in flt.get("must_not") or []:
        if "has_id" in cond and pid in cond["has_id"]:
            return False
        if "key" in cond and payload.get(cond["key"]) == cond["match"]["value"]:
            return False
    return True


class _FakeQdrant(HTTPServer):
    """Stub Qdrant REST server (one collection, points in memory). `bad` = endpoints answered with `form`
    (a malformed reply with HTTP 200); "*" = every request. `hits` = endpoints requested; `bad_hits` = malformed
    replies served; `unknown` = requests no route matched (must stay empty)."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _FakeQdrantHandler)
        self.exists = True
        self.points: dict[str, dict] = {}
        self.bad: set[str] = set()
        self.form = "no_result"
        self.hits: list[str] = []
        self.bad_hits = 0
        self.unknown: list[str] = []
        self.info = _qd_collection_info()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def seed(self, chunks):
        self.points = {c.point_id: _payload(c.record) for c in chunks}


class _FakeQdrantHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, content_type: str, data: bytes, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer(self):
        srv = self.server
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        path = self.path.split("?", 1)[0]
        prefix = f"/collections/{COLL}"
        endpoint = None
        if path.startswith(prefix):
            for name, method, tail in _QD_ROUTES:
                if self.command == method and path[len(prefix):] == tail:
                    endpoint = name
                    break
        if endpoint is None:
            srv.unknown.append(f"{self.command} {path}")
            self._send(*_qd_json({"status": {"error": "Not found"}, "time": 0.0}), code=404)
            return
        srv.hits.append(endpoint)
        if "*" in srv.bad or endpoint in srv.bad:
            srv.bad_hits += 1
            self._send(*_QD_FORMS[srv.form](endpoint))
            return
        body = json.loads(raw) if raw else {}
        self._send(*_qd_json({"result": self._valid(endpoint, body), "status": "ok", "time": 0.001}))

    def _valid(self, endpoint, body):
        srv = self.server
        done = {"operation_id": 1, "status": "completed"}
        if endpoint == "collection_exists":
            return {"exists": srv.exists}
        if endpoint == "get_collection":
            return dict(srv.info, points_count=len(srv.points))
        if endpoint == "delete_collection":
            srv.exists, srv.points = False, {}
            return True
        if endpoint == "create_collection":
            srv.exists = True
            return True
        if endpoint == "create_payload_index":
            return done
        if endpoint == "upsert":
            for p in body["points"]:
                srv.points[str(p["id"])] = p.get("payload") or {}
            return done
        if endpoint == "count":
            flt = body.get("filter")
            return {"count": sum(1 for pid, pl in srv.points.items() if _qd_match(flt, pid, pl))}
        if endpoint == "delete_points":
            flt = body["filter"]
            srv.points = {pid: pl for pid, pl in srv.points.items() if not _qd_match(flt, pid, pl)}
            return done
        flt = body.get("filter") or (body.get("prefetch") or [{}])[0].get("filter")     # query_points
        found = [(pid, pl) for pid, pl in sorted(srv.points.items()) if _qd_match(flt, pid, pl)][:body["limit"]]
        return {"points": [{"id": pid, "version": 0, "score": 1.0 / (rank + 1), "payload": pl}
                           for rank, (pid, pl) in enumerate(found)]}

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _answer


@pytest.fixture
def fake_qdrant(monkeypatch):
    _proxies_off(monkeypatch)
    srv = _FakeQdrant()
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    th.join(5)


_R6_KEY = f"r6-{MARK}-d3-key"


def _r6_corpus():
    """doc-a chunks 0, 1 (the input) and doc-a chunk 5 (a stale point already stored)."""
    a = _chunks(n=2)
    return a, _chunk(_record(5, doc="doc-a"))


_R6_CALLS = {  # call -> (collection state, fn(index, client, a, q, q_dense), endpoints it reaches with a valid server)
    "collection_info": ("existing", lambda ix, c, a, q, qd: ix.collection_info(c),
                        ("collection_exists", "get_collection", "count")),
    "ensure_collection": ("existing", lambda ix, c, a, q, qd: ix.ensure_collection(c),
                          ("collection_exists", "get_collection", "create_payload_index")),
    "ensure_collection_missing": ("missing", lambda ix, c, a, q, qd: ix.ensure_collection(c),
                                  ("collection_exists", "create_collection", "create_payload_index")),
    "ensure_collection_recreate": ("existing", lambda ix, c, a, q, qd: ix.ensure_collection(c, recreate=True),
                                   ("collection_exists", "delete_collection", "create_collection",
                                    "create_payload_index")),
    "upsert_chunks": ("existing", lambda ix, c, a, q, qd: ix.upsert_chunks(c, a), ("upsert",)),
    "index_chunks": ("existing", lambda ix, c, a, q, qd: ix.index_chunks(c, a),
                     ("collection_exists", "get_collection", "create_payload_index", "upsert", "count",
                      "delete_points")),
    "index_chunks_missing": ("missing", lambda ix, c, a, q, qd: ix.index_chunks(c, a),
                             ("collection_exists", "create_collection", "create_payload_index", "upsert", "count")),
    "index_chunks_recreate": ("existing", lambda ix, c, a, q, qd: ix.index_chunks(c, a, recreate=True),
                              ("collection_exists", "delete_collection", "create_collection", "create_payload_index",
                               "upsert", "count")),
    "hybrid_search": ("existing", lambda ix, c, a, q, qd: ix.hybrid_search(c, q, part="P1"), ("query_points",)),
    "hybrid_search_dense_only": ("existing", lambda ix, c, a, q, qd: ix.hybrid_search(c, qd, part="P1"),
                                 ("query_points",)),
}
_R6_PAIRS = [pytest.param(call, ep, id=f"{call}-{ep}") for call, (_, _, eps) in _R6_CALLS.items() for ep in eps]


def _r6_run(srv, call):
    """Set the stub's state for `call`, run it with the real connect, return its result (or raise)."""
    index = _index()
    state, fn, _ = _R6_CALLS[call]
    a, stale = _r6_corpus()
    srv.exists = state == "existing"
    srv.points = {}
    if srv.exists:
        srv.seed(a + [stale])
    q = _query(a[0].dense, _sparse((1, 1.0)))
    q_dense = _query(a[0].dense)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")              # qdrant-client: "Api key is used with an insecure connection"
        client = index.connect(index.target_from_env("local", {"QDRANT_URL": srv.url, "QDRANT_API_KEY": _R6_KEY}))
        return fn(index, client, a, q, q_dense)


def _r6_expect_indexing_error(srv, call, what):
    """D3 rule: IndexingError (not chained, key nowhere in the chain); any other exception or no error fails."""
    index = _index()
    try:
        _r6_run(srv, call)
    except index.IndexingError as exc:
        _assert_no_key(exc, _R6_KEY)
        assert exc.__context__ is None, f"IndexingError keeps a {type(exc.__context__).__name__} as __context__"
        return exc
    except Exception as exc:  # noqa: BLE001 - the defect class: a raw library error escapes
        pytest.fail(f"{what}: {type(exc).__module__}.{type(exc).__name__} escaped (must be IndexingError): "
                    f"{str(exc)[:200]}")
    pytest.fail(f"{what}: a malformed 200 reply was accepted without an error")


@pytest.mark.parametrize("form", sorted(_QD_FORMS))
@pytest.mark.parametrize("call,endpoint", _R6_PAIRS)
def test_r6_malformed_200_reply_at_each_call_is_indexing_error(call, endpoint, form, fake_qdrant, caplog):
    """R6 / D3 class (AC6, plan §8 "every Qdrant error -> IndexingError", L6): every public function
    (ensure_collection existing / missing / recreate, upsert_chunks, index_chunks existing / missing / recreate,
    hybrid_search hybrid / dense-only, collection_info), through the real connect, against a stub Qdrant whose ONE
    endpoint `endpoint` (every other one answers like Qdrant) replies HTTP 200 with a body that is not a Qdrant
    reply: JSON without `result`, `"result": null`, `result` of the wrong type (list, str) or shape (unexpected
    object, right object with wrong fields), top-level null / list, empty body, non-JSON text, an HTML page.
    -> IndexingError with no `__cause__` / `__context__` and the key nowhere; never AssertionError (D3: qdrant-client's
    `assert result is not None`), KeyError, TypeError, AttributeError or pydantic ValidationError."""
    fake_qdrant.bad = {endpoint}
    fake_qdrant.form = form
    caplog.set_level(logging.DEBUG)
    _r6_expect_indexing_error(fake_qdrant, call, f"{call} with malformed {endpoint} ({form})")
    assert fake_qdrant.bad_hits >= 1, f"{endpoint} was never requested: the case did not test its reply"
    assert fake_qdrant.unknown == [], fake_qdrant.unknown
    assert all(MARK not in str(r.__dict__) for r in caplog.records)


@pytest.mark.parametrize("form", sorted(_QD_FORMS))
@pytest.mark.parametrize("call", sorted(_R6_CALLS))
def test_r7_every_reply_malformed_is_indexing_error(call, form, fake_qdrant):
    """R7 / D3 as reported (AC6, plan §8): a non-Qdrant HTTP service answering EVERY request with HTTP 200 and the
    same malformed body (e.g. `{"status":"ok"}` from a health endpoint on the wrong port) -> every public function
    raises IndexingError (no `__cause__` / `__context__`, key nowhere), never a raw library / Python error."""
    fake_qdrant.bad = {"*"}
    fake_qdrant.form = form
    _r6_expect_indexing_error(fake_qdrant, call, f"{call} against a non-Qdrant server ({form})")
    assert fake_qdrant.bad_hits >= 1
    assert fake_qdrant.unknown == [], fake_qdrant.unknown


_R8_MODES = {  # mode -> (argv tail, endpoints reached with a valid server; the stub starts with an empty collection)
    "check": (["--check"], ("collection_exists", "get_collection", "count")),
    "index": ([], ("collection_exists", "get_collection", "create_payload_index", "upsert", "count")),
    "search": (["--search", "P1 synthetic", "--part", "P1"], ("query_points",)),
}
_R8_TARGETED = [pytest.param(mode, ep, form, id=f"{mode}-{ep}-{form}")
                for mode, (_, eps) in _R8_MODES.items() for ep in eps for form in _QD_D3_FORMS]


def _r8_cli(cli, srv, mode, capsys):
    """`python -m ingest.index --target local …` in-process: real connect to the stub (QDRANT_URL / QDRANT_API_KEY
    from the environment, no .env), only the embedding backends faked."""
    index = _index()
    cli["mp"].setenv("QDRANT_URL", srv.url)
    cli["mp"].setenv("QDRANT_API_KEY", _R6_KEY)
    cli["mp"].setattr(E, "load_backends", lambda: (FakeDense(), FakeSparse()))
    argv = ["--target", "local", "--chunks", str(cli["chunks"])] + _R8_MODES[mode][0]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _cli_one_error_line(index, argv, capsys)


def _r8_check_error(srv, out, err):
    assert MARK not in out + err
    line = err.strip().splitlines()[-1]
    assert f"local ({srv.url})" in line, f"the error line does not name the target: {line!r}"
    assert srv.bad_hits >= 1 and srv.unknown == []


@pytest.mark.parametrize("form", sorted(_QD_FORMS))
@pytest.mark.parametrize("mode", sorted(_R8_MODES))
def test_r8_cli_non_qdrant_server_one_error_line(mode, form, cli, fake_qdrant, capsys):
    """R8 / D3 at the CLI (AC7, CR-1 c): `--check`, index and `--search` (fake embedding backends) against a server
    answering every request with HTTP 200 and a malformed body -> exit 1, exactly one `error:` line naming
    `local (<url>)`, no traceback, nothing escaping main, the key in neither stdout nor stderr."""
    fake_qdrant.bad = {"*"}
    fake_qdrant.form = form
    out, err = _r8_cli(cli, fake_qdrant, mode, capsys)
    _r8_check_error(fake_qdrant, out, err)


@pytest.mark.parametrize("mode,endpoint,form", _R8_TARGETED)
def test_r8_cli_malformed_reply_at_each_call_one_error_line(mode, endpoint, form, cli, fake_qdrant, capsys):
    """R8 / D3 at the CLI (AC7, CR-1 c): each Qdrant call the CLI mode makes answered with the reported D3 bodies
    (`{"status":"ok"}` without `result`, `"result": null`; every other call answered like Qdrant) -> exit 1, one
    `error:` line naming the target, no traceback, key not printed."""
    fake_qdrant.bad = {endpoint}
    fake_qdrant.form = form
    out, err = _r8_cli(cli, fake_qdrant, mode, capsys)
    _r8_check_error(fake_qdrant, out, err)


@pytest.mark.parametrize("call", sorted(_R6_CALLS))
def test_r9_control_stub_is_a_working_qdrant(call, fake_qdrant):
    """R9 / D3 green control: with every endpoint answering like Qdrant, each R6 call succeeds and requests exactly
    the endpoints R6 lists for it (so each R6 case really serves its malformed reply where the code reads it)."""
    result = _r6_run(fake_qdrant, call)
    assert set(fake_qdrant.hits) == set(_R6_CALLS[call][2]), fake_qdrant.hits
    assert fake_qdrant.unknown == [] and fake_qdrant.bad_hits == 0
    if call.startswith("index_chunks"):
        assert result.upserted == 2 and result.total_points == 2
        assert result.deleted_stale == (1 if call == "index_chunks" else 0)
    elif call.startswith("hybrid_search"):
        assert sorted(h.record["chunk_id"] for h in result) == ["doc-a-00000", "doc-a-00001", "doc-a-00005"]
    elif call == "collection_info":
        assert result["points"] == 3 and result["dense_size"] == DIM


@pytest.mark.parametrize("mode", sorted(_R8_MODES))
def test_r9_control_cli_against_working_stub(mode, cli, fake_qdrant, capsys):
    """R9 / D3 green control: the CLI modes against the stub answering like Qdrant exit 0 and request exactly the
    endpoints R8 lists for them."""
    index = _index()
    cli["mp"].setenv("QDRANT_URL", fake_qdrant.url)
    cli["mp"].setenv("QDRANT_API_KEY", _R6_KEY)
    cli["mp"].setattr(E, "load_backends", lambda: (FakeDense(), FakeSparse()))
    argv = ["--target", "local", "--chunks", str(cli["chunks"])] + _R8_MODES[mode][0]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        code, out, err = _run(index, argv, capsys)
    assert code == 0, err
    assert set(fake_qdrant.hits) == set(_R8_MODES[mode][1]), fake_qdrant.hits
    assert fake_qdrant.unknown == [] and MARK not in out + err
    if mode == "index":
        assert _num("upserted", out) == 6 and _num("total_points", out) == 6
