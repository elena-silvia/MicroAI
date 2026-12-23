"""Store embedded chunks in Qdrant (collection `microai_chunks`) and search them (dense + BM25 sparse, fused by RRF).

Two targets, one code path: `local` (Docker container, QDRANT_URL) and `cloud` (Qdrant Cloud, QDRANT_CLOUD_URL +
QDRANT_CLOUD_API_KEY). The app only connects by http(s) URL; embedded Qdrant (":memory:", file paths) is never used here
(the unit tests use it as a test double, handing in their own client).

All functions take a QdrantClient as an argument. Every call into the client goes through `_call`, which turns
qdrant-client / httpx / OS-level failures into IndexingError. The API key never reaches a repr, a message or a log: it
is excluded from QdrantTarget's repr/str and scrubbed (raw, repr, JSON-escaped and URL-encoded forms) from every piece
of client error text we put into a message. The original exception is not kept: the IndexingError is raised after the
`except` block, so neither `__cause__` nor `__context__` holds it.

A target is validated whole at entry (`_check_target`): the key must be header-safe visible ASCII and the URL must be
printable ASCII with an encodable host and a port in 1..65535, so the HTTP client never meets a value it cannot use.
Anything the client or the network still rejects (including ValueError / UnicodeError from URL and header handling) is
converted by `_call`, the single conversion point for connect, every client call and the CLI.

Plan lessons: L1 exact argument types, L5 caps where read + collection size verified after indexing, L6 every
external structure validated whole before use, L7 finite scores and Qdrant's own order, L8 ids are embed.point_id only.

Run: python -m ingest.index --target local|cloud [--chunks DIR] [--recreate]
     python -m ingest.index --target local|cloud --search "TEXT" --part PART [--k N]
     python -m ingest.index --target local|cloud --check
"""
from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import math
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit

import httpx
from qdrant_client import QdrantClient
from qdrant_client import models as qm
from qdrant_client.http.exceptions import ApiException, UnexpectedResponse

from ingest import chunk
from ingest import embed

COLLECTION = "microai_chunks"
DENSE = "dense"
SPARSE = "sparse"
PAYLOAD_INDEXES = ("part", "doc_type", "chunk_type", "doc_id")
DEFAULT_BATCH_SIZE = 64
MAX_BATCH_SIZE = 1024
DEFAULT_TOP_K = 8
MAX_TOP_K = 100
DEFAULT_PREFETCH_K = 50
MAX_PREFETCH_K = 500
MAX_ENV_VALUE_CHARS = 2048
LOCAL_DEFAULT_URL = "http://127.0.0.1:6333"

MAX_COLLECTION_CHARS = 64
REQUEST_TIMEOUT_SECONDS = 30
MAX_REASON_CHARS = 300

_TARGET_NAMES = ("local", "cloud")
_COLLECTION_RE = re.compile(r"[A-Za-z0-9_-]{1,%d}" % MAX_COLLECTION_CHARS, re.ASCII)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# An API key travels in an HTTP header: visible ASCII, spaces and tabs only inside (no leading / trailing blank).
_KEY_RE = re.compile(r"[\x21-\x7e]([\x20\x09\x21-\x7e]*[\x21-\x7e])?", re.ASCII)
_URL_BAD_RE = re.compile(r"[\x00-\x20\x7f\\]")
_HOST_RE = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_])?", re.ASCII)
_PAYLOAD_KEYS = embed._CHUNK_FIELDS - {"embed_text"}

# Failures of the client or the network that become IndexingError. ApiException covers UnexpectedResponse (HTTP
# status errors) and ResponseHandlingException (transport errors wrapped by qdrant-client); OSError covers
# ConnectionError, TimeoutError, socket and TLS errors; ValueError covers UnicodeError (header / IDNA encoding),
# urllib3's LocationParseError and response-parsing errors, which the client does not wrap.
_CLIENT_ERRORS = (ApiException, httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError, ValueError)

# Errors the client raises while handling a reply that is not a Qdrant reply: it asserts `result is not None`
# (AssertionError) and indexes / reads attributes of the parsed body (KeyError, TypeError, AttributeError). Converted
# only because `_call` wraps nothing but the client call itself, so our own bugs before / after it still surface.
_MALFORMED_REPLY_ERRORS = (AssertionError, KeyError, TypeError, AttributeError)
_MALFORMED_REPLY_REASON = "unexpected reply from server (not Qdrant?)"

# Every API key this process has seen (target_from_env / connect); scrubbed from all text built from client errors.
_SECRETS: set[str] = set()


class IndexingError(RuntimeError):
    """Bad argument or target, wrong collection configuration, or a failed Qdrant call."""


@dataclass(frozen=True)
class QdrantTarget:
    name: str
    url: str
    api_key: str | None = field(repr=False)

    def __post_init__(self):
        _check_target(self)

    def __str__(self) -> str:
        return f"{self.name} ({self.url})"


@dataclass(frozen=True)
class IndexStats:
    upserted: int
    deleted_stale: int
    total_points: int


@dataclass(frozen=True)
class SearchHit:
    point_id: str
    score: float
    record: dict


# ---------------------------------------------------------------- argument checks (L1, L5)

def _check_int(name: str, value, low: int, high: int) -> int:
    if type(value) is not int:
        raise IndexingError(f"{name} must be a whole number (int), got {type(value).__name__}")
    if not low <= value <= high:
        raise IndexingError(f"{name} must be in {low}..{high}, got {value}")
    return value


def _check_bool(name: str, value) -> bool:
    if type(value) is not bool:
        raise IndexingError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _check_collection(value) -> str:
    if type(value) is not str:
        raise IndexingError(f"collection must be a str, got {type(value).__name__}")
    if not _COLLECTION_RE.fullmatch(value):
        raise IndexingError(f"collection must be 1..{MAX_COLLECTION_CHARS} characters of A-Z a-z 0-9 _ -")
    return value


def _check_client(client) -> None:
    if not isinstance(client, QdrantClient):
        raise IndexingError(f"client must be a QdrantClient, got {type(client).__name__}")


def _check_part(value) -> str:
    if type(value) is not str or not value:
        raise IndexingError(f"part must be a non-empty str, got {type(value).__name__}")
    return value


# ---------------------------------------------------------------- targets

def _host_problem(url: str, host: str, bracketed: bool) -> str | None:
    """Why the HTTP client could not use this host (None when it can). Never echoes the URL."""
    if bracketed:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return "has an invalid IPv6 host"
        return None
    if not _HOST_RE.fullmatch(host):
        return "has a host with characters other than letters, digits, '.', '-' and '_'"
    try:
        httpx.URL(url).host                     # the IDNA step the client runs on every request
    except (ValueError, httpx.InvalidURL):
        return "has a host that cannot be encoded (invalid IDNA label)"
    return None


def _check_url(what: str, url, *, https_only: bool) -> str:
    """An http(s) URL the HTTP client can use: printable ASCII, no whitespace / backslash, an encodable host, a port in
    1..65535, no credentials. The URL is never echoed."""
    if type(url) is not str:
        raise IndexingError(f"{what} must be a str, got {type(url).__name__}")
    if len(url) > MAX_ENV_VALUE_CHARS:
        raise IndexingError(f"{what} is longer than {MAX_ENV_VALUE_CHARS} characters")
    allowed = ("https://",) if https_only else ("http://", "https://")
    if not url.startswith(allowed):
        hint = ("Qdrant Cloud requires https" if https_only
                else "embedded Qdrant is not supported, use an http(s) server URL")
        raise IndexingError(f"{what} must start with {' or '.join(allowed)} ({hint})")
    if not url.isascii() or _URL_BAD_RE.search(url):
        raise IndexingError(f"{what} must be printable ASCII without whitespace or a backslash")
    problem, host, port = None, None, None
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        problem = "is not a valid URL (host or port)"
    if problem is None and not host:
        problem = "has no host"
    if problem is None and port == 0:
        problem = "has port 0"
    if problem is None and (parts.username is not None or parts.password is not None):
        problem = "must not contain credentials (use the API key variable)"
    if problem is None:
        problem = _host_problem(url, host, "[" in parts.netloc)
    if problem is not None:                     # raised outside the except block: no exception context
        raise IndexingError(f"{what} {problem}")
    return url


def _check_key(what: str, key) -> str | None:
    if key is None:
        return None
    if type(key) is not str:
        raise IndexingError(f"{what} must be a str, got {type(key).__name__}")
    if len(key) > MAX_ENV_VALUE_CHARS:
        raise IndexingError(f"{what} is longer than {MAX_ENV_VALUE_CHARS} characters")
    if key:
        _SECRETS.add(key)                       # scrubbed from messages even if it is refused below
    if key and not _KEY_RE.fullmatch(key):
        raise IndexingError(f"{what} must be visible ASCII characters (spaces and tabs only inside), no accents, "
                            f"smart quotes or control characters")
    return key


def _check_target(target: QdrantTarget) -> None:
    """The one place that decides what a usable target is (used by the constructor and by connect)."""
    if type(target.name) is not str or target.name not in _TARGET_NAMES:
        raise IndexingError(f"target name must be one of {list(_TARGET_NAMES)}")
    cloud = target.name == "cloud"
    _check_url(f"{target.name} URL", target.url, https_only=cloud)
    key = _check_key(f"{target.name} API key", target.api_key)
    if cloud and not key:
        raise IndexingError("cloud target needs an API key")
    if key == "":
        raise IndexingError(f"{target.name} API key must be None or non-empty")


def _env_value(environ: Mapping, var: str) -> str | None:
    """The trimmed value of `var`, or None when it is unset or blank. The length cap applies to the raw value."""
    if var not in environ:
        return None
    raw = environ[var]
    if type(raw) is not str:
        raise IndexingError(f"{var} must be a str, got {type(raw).__name__}")
    if len(raw) > MAX_ENV_VALUE_CHARS:
        raise IndexingError(f"{var} is longer than {MAX_ENV_VALUE_CHARS} characters")
    return raw.strip() or None


def target_from_env(name: str, environ: Mapping[str, str] | None = None) -> QdrantTarget:
    """local: QDRANT_URL (default http://127.0.0.1:6333) + optional QDRANT_API_KEY.
    cloud: QDRANT_CLOUD_URL (https only) + QDRANT_CLOUD_API_KEY, both required."""
    if type(name) is not str or name not in _TARGET_NAMES:
        raise IndexingError(f"target name must be one of {list(_TARGET_NAMES)}")
    if environ is None:
        environ = os.environ
    if not isinstance(environ, Mapping):
        raise IndexingError(f"environ must be a mapping, got {type(environ).__name__}")
    if name == "local":
        url, key = _env_value(environ, "QDRANT_URL") or LOCAL_DEFAULT_URL, _env_value(environ, "QDRANT_API_KEY")
    else:
        url, key = _env_value(environ, "QDRANT_CLOUD_URL"), _env_value(environ, "QDRANT_CLOUD_API_KEY")
        for var, value in (("QDRANT_CLOUD_URL", url), ("QDRANT_CLOUD_API_KEY", key)):
            if value is None:
                raise IndexingError(f"{var} is not set (the cloud target needs it)")
    return QdrantTarget(name=name, url=url, api_key=key)


def connect(target: QdrantTarget) -> QdrantClient:
    """The real HTTP client for `target` (no network traffic until the first call)."""
    if type(target) is not QdrantTarget:
        raise IndexingError(f"target must be a QdrantTarget, got {type(target).__name__}")
    _check_target(target)
    return _call(f"connect to {target}", QdrantClient, url=target.url, api_key=target.api_key,
                 timeout=REQUEST_TIMEOUT_SECONDS, prefer_grpc=False, check_compatibility=False)


# ---------------------------------------------------------------- error text without the key

def _key_forms(key: str) -> set[str]:
    """The ways a key can show up in error text: raw, Python repr, JSON-escaped and URL-encoded."""
    forms = {key, repr(key)[1:-1], json.dumps(key)[1:-1], json.dumps(key, ensure_ascii=False)[1:-1],
             quote(key, safe=""), quote(key), quote_plus(key)}
    return {f for f in forms if f}


def _scrub(text: str) -> str:
    """Remove every known API key (in all forms of _key_forms), control characters and excess length."""
    forms = sorted({f for key in _SECRETS for f in _key_forms(key)}, key=len, reverse=True)
    for form in forms:
        text = text.replace(form, "***")
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())
    return text if len(text) <= MAX_REASON_CHARS else text[:MAX_REASON_CHARS - 3] + "..."


def _reason(exc: BaseException) -> str:
    if isinstance(exc, UnexpectedResponse):
        body = exc.content.decode("utf-8", "replace") if isinstance(exc.content, (bytes, bytearray)) else str(exc.content)
        return _scrub(f"HTTP {exc.status_code} {exc.reason_phrase} {body}")
    source = getattr(exc, "source", None)                      # ResponseHandlingException(source)
    inner = f"{type(source).__name__}: {source}" if isinstance(source, BaseException) else str(exc)
    return _scrub(f"{type(exc).__name__}: {inner}")


def _call(what: str, fn, *args, **kwargs):
    """fn(*args, **kwargs); every client / network / encoding failure -> IndexingError(what + scrubbed reason).
    The one conversion point (connect, all client calls). The error is raised after the `except` block, so it has no
    `__cause__` and no `__context__` holding the original (whose text or `.content` can carry the key)."""
    message = None
    try:
        return fn(*args, **kwargs)
    except _CLIENT_ERRORS as exc:
        message = f"{what} failed: {_reason(exc)}"
    except _MALFORMED_REPLY_ERRORS:
        message = f"{what} failed: {_MALFORMED_REPLY_REASON}"
    raise IndexingError(message)


# ---------------------------------------------------------------- collection

def _enum_text(value) -> str:
    return str(getattr(value, "value", value))


def _vector_problems(info) -> list[str]:
    """Differences between an existing collection's vector configuration and ours (whole config compared)."""
    params = info.config.params
    problems: list[str] = []
    vectors = params.vectors
    if not isinstance(vectors, dict):
        problems.append(f"vectors are not named (expected a single named vector '{DENSE}')")
    elif set(vectors) != {DENSE}:
        problems.append(f"named dense vectors are {sorted(vectors)}, expected ['{DENSE}']")
    else:
        v = vectors[DENSE]
        if v.size != embed.DENSE_DIM:
            problems.append(f"dense size is {v.size}, expected {embed.DENSE_DIM}")
        if v.distance != qm.Distance.COSINE:
            problems.append(f"dense distance is {_enum_text(v.distance)}, expected Cosine")
    sparse = params.sparse_vectors
    if not isinstance(sparse, dict) or set(sparse) != {SPARSE}:
        problems.append(f"sparse vectors are {sorted(sparse) if isinstance(sparse, dict) else None}, "
                        f"expected ['{SPARSE}']")
    elif sparse[SPARSE].modifier != qm.Modifier.IDF:
        problems.append(f"sparse modifier is {_enum_text(sparse[SPARSE].modifier)}, expected idf")
    return problems


def ensure_collection(client: QdrantClient, *, recreate: bool = False, collection: str = COLLECTION) -> None:
    """Create the collection (dense 384 cosine + sparse IDF + keyword payload indexes) if missing. An existing one
    with a different vector configuration raises IndexingError; recreate=True drops and rebuilds it."""
    _check_client(client)
    _check_bool("recreate", recreate)
    _check_collection(collection)
    exists = _call("check collection", client.collection_exists, collection)
    existing_indexes: set[str] = set()
    if exists and not recreate:
        info = _call("read collection", client.get_collection, collection)
        problems = _vector_problems(info)
        if problems:
            raise IndexingError(f"collection {collection!r} has a different configuration ({'; '.join(problems)}); "
                                f"use --recreate (recreate=True) to drop and rebuild it")
        existing_indexes = set(info.payload_schema or {})
    else:
        if exists:
            if not _call("drop collection", client.delete_collection, collection):
                raise IndexingError(f"collection {collection!r} was not dropped")
        created = _call("create collection", client.create_collection, collection,
                        vectors_config={DENSE: qm.VectorParams(size=embed.DENSE_DIM, distance=qm.Distance.COSINE)},
                        sparse_vectors_config={SPARSE: qm.SparseVectorParams(modifier=qm.Modifier.IDF)})
        if not created:
            raise IndexingError(f"collection {collection!r} was not created")
    for field_name in PAYLOAD_INDEXES:
        if field_name not in existing_indexes:
            _call(f"create payload index {field_name}", client.create_payload_index, collection, field_name,
                  field_schema=qm.PayloadSchemaType.KEYWORD, wait=True)


def collection_info(client: QdrantClient, *, collection: str = COLLECTION) -> dict:
    """{'points', 'dense_size', 'dense_distance', 'sparse_modifier'} of an existing collection."""
    _check_client(client)
    _check_collection(collection)
    if not _call("check collection", client.collection_exists, collection):
        raise IndexingError(f"collection {collection!r} does not exist")
    info = _call("read collection", client.get_collection, collection)
    params = info.config.params
    vectors, sparse = params.vectors, params.sparse_vectors
    if not isinstance(vectors, dict) or DENSE not in vectors:
        raise IndexingError(f"collection {collection!r} has no named vector '{DENSE}'")
    if not isinstance(sparse, dict) or SPARSE not in sparse:
        raise IndexingError(f"collection {collection!r} has no sparse vector '{SPARSE}'")
    points = _count(client, collection)
    return {"points": points, "dense_size": vectors[DENSE].size, "dense_distance": _enum_text(vectors[DENSE].distance),
            "sparse_modifier": _enum_text(sparse[SPARSE].modifier)}


def _count(client, collection: str, doc_filter: qm.Filter | None = None) -> int:
    result = _call("count points", client.count, collection, count_filter=doc_filter, exact=True)
    n = getattr(result, "count", None)
    if type(n) is not int or n < 0:
        raise IndexingError(f"count returned {n!r}")
    return n


# ---------------------------------------------------------------- upsert and stale cleanup

def _validated_chunks(chunks) -> list[embed.EmbeddedChunk]:
    """Every chunk checked whole (embed.check_embedded_chunk) and point ids unique, before anything is written."""
    if type(chunks) not in (list, tuple):
        raise IndexingError(f"chunks must be a list or tuple of EmbeddedChunk, got {type(chunks).__name__}")
    seen: dict[str, int] = {}
    for n, item in enumerate(chunks):
        embed.check_embedded_chunk(item, f"chunk {n}")
        if item.point_id in seen:
            raise IndexingError(f"chunk {n}: same point id as chunk {seen[item.point_id]} (duplicate chunk identity)")
        seen[item.point_id] = n
    return list(chunks)


def _point(item: embed.EmbeddedChunk) -> qm.PointStruct:
    payload = copy.deepcopy({k: v for k, v in item.record.items() if k != "embed_text"})
    return qm.PointStruct(
        id=item.point_id,
        vector={DENSE: list(item.dense),
                SPARSE: qm.SparseVector(indices=list(item.sparse.indices), values=list(item.sparse.values))},
        payload=payload)


def _upsert(client, items: list[embed.EmbeddedChunk], batch_size: int, collection: str) -> int:
    for start in range(0, len(items), batch_size):
        batch = [_point(item) for item in items[start:start + batch_size]]
        result = _call("upsert points", client.upsert, collection, points=batch, wait=True)
        if getattr(result, "status", None) != qm.UpdateStatus.COMPLETED:
            raise IndexingError(f"upsert of {len(batch)} points was not completed (status {_enum_text(result.status)})")
    return len(items)


def upsert_chunks(client: QdrantClient, chunks: Sequence[embed.EmbeddedChunk], *,
                  batch_size: int = DEFAULT_BATCH_SIZE, collection: str = COLLECTION) -> int:
    """Write the chunks as points (id = point_id, vectors dense + sparse, payload = record minus embed_text).
    All chunks are validated before the first write. Returns the number of points written."""
    _check_client(client)
    _check_int("batch_size", batch_size, 1, MAX_BATCH_SIZE)
    _check_collection(collection)
    items = _validated_chunks(chunks)
    return _upsert(client, items, batch_size, collection)


def _doc_filter(doc_id: str) -> qm.Filter:
    return qm.Filter(must=[qm.FieldCondition(key="doc_id", match=qm.MatchValue(value=doc_id))])


def index_chunks(client: QdrantClient, chunks: Sequence[embed.EmbeddedChunk], *, batch_size: int = DEFAULT_BATCH_SIZE,
                 recreate: bool = False, collection: str = COLLECTION) -> IndexStats:
    """ensure_collection + upsert + removal of stale points (same doc_id, id not in the new set) + verification that
    each indexed doc_id holds exactly as many points as it has input chunks. Documents not in the input are untouched."""
    _check_client(client)
    _check_int("batch_size", batch_size, 1, MAX_BATCH_SIZE)
    _check_bool("recreate", recreate)
    _check_collection(collection)
    items = _validated_chunks(chunks)                  # before ensure_collection: bad input must not drop anything
    if not items:
        raise IndexingError("no chunks to index")
    ensure_collection(client, recreate=recreate, collection=collection)
    upserted = _upsert(client, items, batch_size, collection)
    new_ids: dict[str, list[str]] = {}
    for item in items:
        new_ids.setdefault(item.record["doc_id"], []).append(item.point_id)
    deleted = 0
    for doc_id, ids in new_ids.items():
        stale = qm.Filter(must=[qm.FieldCondition(key="doc_id", match=qm.MatchValue(value=doc_id))],
                          must_not=[qm.HasIdCondition(has_id=ids)])
        n_stale = _count(client, collection, stale)
        if n_stale:
            result = _call("delete stale points", client.delete, collection,
                           points_selector=qm.FilterSelector(filter=stale), wait=True)
            if getattr(result, "status", None) != qm.UpdateStatus.COMPLETED:
                raise IndexingError(f"stale cleanup of {doc_id!r} was not completed")
            deleted += n_stale
    for doc_id, ids in new_ids.items():
        stored = _count(client, collection, _doc_filter(doc_id))
        if stored != len(ids):
            raise IndexingError(f"after indexing, {doc_id!r} has {stored} points but {len(ids)} chunks were indexed")
    return IndexStats(upserted=upserted, deleted_stale=deleted, total_points=_count(client, collection))


# ---------------------------------------------------------------- search

def _hit(point, part: str) -> SearchHit:
    pid, score, payload = getattr(point, "id", None), getattr(point, "score", None), getattr(point, "payload", None)
    if type(pid) is not str:
        raise IndexingError(f"hit id must be a str, got {type(pid).__name__}")
    if type(score) not in (float, int) or not math.isfinite(score):
        raise IndexingError(f"hit {pid}: score is not a finite number ({score!r})")
    if type(payload) is not dict:
        raise IndexingError(f"hit {pid}: payload must be an object, got {type(payload).__name__}")
    if "embed_text" in payload:
        raise IndexingError(f"hit {pid}: payload still contains embed_text")
    problem = embed._record_problem(dict(payload, embed_text="-"))
    if problem:
        raise IndexingError(f"hit {pid}: stored payload is not a chunk record: {problem}")
    if payload["part"] != part:
        raise IndexingError(f"hit {pid}: part {payload['part']!r} is outside the requested part")
    if pid != embed.point_id(payload):
        raise IndexingError(f"hit {pid}: id does not match (doc_id, revision, chunk_id) of its payload")
    return SearchHit(point_id=pid, score=float(score), record=copy.deepcopy(payload))


def hybrid_search(client: QdrantClient, query: embed.QueryVectors, *, part: str, top_k: int = DEFAULT_TOP_K,
                  prefetch_k: int = DEFAULT_PREFETCH_K, collection: str = COLLECTION) -> list[SearchHit]:
    """One Qdrant query: dense and sparse prefetch (each filtered by `part`, prefetch_k candidates) fused with RRF;
    up to top_k hits in Qdrant's order. An empty sparse vector (no query terms) searches the dense vector only."""
    _check_client(client)
    _check_part(part)
    _check_int("top_k", top_k, 1, MAX_TOP_K)
    _check_int("prefetch_k", prefetch_k, top_k, MAX_PREFETCH_K)
    _check_collection(collection)
    embed.check_query_vectors(query)
    by_part = qm.Filter(must=[qm.FieldCondition(key="part", match=qm.MatchValue(value=part))])
    dense = list(query.dense)
    if query.sparse.indices:
        sparse = qm.SparseVector(indices=list(query.sparse.indices), values=list(query.sparse.values))
        response = _call("search", client.query_points, collection,
                         prefetch=[qm.Prefetch(query=dense, using=DENSE, limit=prefetch_k, filter=by_part),
                                   qm.Prefetch(query=sparse, using=SPARSE, limit=prefetch_k, filter=by_part)],
                         query=qm.FusionQuery(fusion=qm.Fusion.RRF), limit=top_k, with_payload=True,
                         with_vectors=False)
    else:
        response = _call("search", client.query_points, collection, query=dense, using=DENSE, query_filter=by_part,
                         limit=top_k, with_payload=True, with_vectors=False)
    points = getattr(response, "points", None)
    if type(points) is not list:
        raise IndexingError(f"search returned no point list ({type(points).__name__})")
    if len(points) > top_k:
        raise IndexingError(f"search returned {len(points)} points for top_k {top_k}")
    hits = [_hit(p, part) for p in points]
    if len({h.point_id for h in hits}) != len(hits):
        raise IndexingError("search returned the same point twice")
    return hits


# ---------------------------------------------------------------- CLI

def _k_arg(raw: str) -> int:
    message = None
    try:
        return embed.parse_whole_number("--k", raw, 1, MAX_TOP_K)
    except embed.EmbedError as exc:
        message = str(exc)
    raise argparse.ArgumentTypeError(message)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m ingest.index",
        description="Index the embedded chunks into Qdrant, search them, or check the collection.")
    ap.add_argument("--target", required=True, choices=_TARGET_NAMES,
                    help="local = QDRANT_URL (Docker), cloud = QDRANT_CLOUD_URL + QDRANT_CLOUD_API_KEY")
    ap.add_argument("--chunks", type=Path, default=chunk.CHUNKS_DIR, help="directory with *.jsonl chunk files")
    ap.add_argument("--recreate", action="store_true", help="drop and rebuild the collection first")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--search", metavar="TEXT", help="print the top hits for TEXT instead of indexing")
    mode.add_argument("--check", action="store_true", help="print the point count and vector config")
    ap.add_argument("--part", help="part to search (with --search)")
    ap.add_argument("--k", type=_k_arg, default=DEFAULT_TOP_K, help=f"hits to print (1..{MAX_TOP_K}, default %(default)s)")
    return ap


def _one_line(text: str) -> str:
    return _scrub(" ".join(str(text).split()))


def _load_dotenv() -> None:
    """Read .env from the current directory; variables that are already set keep their value."""
    from dotenv import load_dotenv        # imported here only: importing this module must not load dotenv
    bad_text = False
    try:
        load_dotenv(dotenv_path=Path.cwd() / ".env", override=False, interpolate=False)
    except UnicodeDecodeError:            # its `.object` is the file content (the key): not kept
        bad_text = True
    if bad_text:
        raise IndexingError(".env is not valid UTF-8 text")


def _backends():
    """embed.load_backends(), with the model loader's ValueError (FastEmbed: "Could not load model ... from any
    source", e.g. offline on first run) reported as an EmbedError like the other backend failures."""
    message = None
    try:
        return embed.load_backends()
    except ValueError as exc:
        message = f"embedding models could not be loaded: {_one_line(exc)}"
    raise embed.EmbedError(message)


def _run_index(args, target: QdrantTarget) -> str:
    files = sorted(args.chunks.glob("*.jsonl")) if args.chunks.is_dir() else []
    if not files:
        raise embed.EmbedError(f"no *.jsonl chunk files in {args.chunks} (run python -m ingest.chunk --all)")
    started = time.perf_counter()
    records = embed.load_chunks(files)
    dense, sparse = _backends()
    embedded = embed.embed_chunks(records, dense=dense, sparse=sparse)
    client = connect(target)
    stats = index_chunks(client, embedded, recreate=args.recreate)
    seconds = time.perf_counter() - started
    return (f"upserted: {stats.upserted}  deleted_stale: {stats.deleted_stale}  "
            f"total_points: {stats.total_points}  seconds: {seconds:.1f}")


def _run_search(args, target: QdrantTarget) -> str:
    dense, sparse = _backends()
    query = embed.QueryEmbedder(dense, sparse).embed(args.search)
    client = connect(target)
    hits = hybrid_search(client, query, part=args.part, top_k=args.k, prefetch_k=max(DEFAULT_PREFETCH_K, args.k))
    if not hits:
        return f"no hits for part {args.part!r}"
    lines = ["rank  score    doc_id  pages  section  register"]
    for rank, h in enumerate(hits, 1):
        r = h.record
        pages = f"p.{r['page_start']}" if r["page_start"] == r["page_end"] else f"p.{r['page_start']}-{r['page_end']}"
        register = r["register_name"] or "-"
        lines.append(f"{rank:>4}  {h.score:.4f}  {r['doc_id']}  {pages}  {' > '.join(r['section_path']) or '-'}  {register}")
    return "\n".join(lines)


def _run_check(args, target: QdrantTarget) -> str:
    info = collection_info(connect(target))
    return (f"collection: {COLLECTION}  points: {info['points']}  dense: {info['dense_size']} "
            f"{info['dense_distance']}  sparse: {info['sparse_modifier']}")


def main(argv: list[str] | None = None) -> int:
    ap = _parser()
    args = ap.parse_args(argv)
    if args.search is not None and not args.part:
        ap.error("--search needs --part")
    if args.search is None and args.part:
        ap.error("--part only applies to --search")
    if args.recreate and (args.search is not None or args.check):
        ap.error("--recreate only applies to indexing")
    target = None
    try:
        _load_dotenv()
        target = target_from_env(args.target)
        run = _run_search if args.search is not None else _run_check if args.check else _run_index
        output = run(args, target)
    except IndexingError as exc:
        print(f"error: {_one_line(f'{target}: {exc}' if target else exc)}", file=sys.stderr)
        return 1
    except (embed.EmbedError, OSError) as exc:
        print(f"error: {_one_line(exc)}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
