"""Embed chunk records (data/chunks/*.jsonl) into dense + sparse vectors, and embed user queries through an LRU cache.

Models: dense BAAI/bge-small-en-v1.5 (384-dim), sparse Qdrant/bm25, both through FastEmbed. FastEmbed is imported
inside load_backends() only, so importing this module (and the default test suite) loads no model runtime.

Backends are tiny objects (tests inject fakes):
  dense : embed_documents(texts) -> list[seq[float]],        embed_query(text) -> seq[float]
  sparse: embed_documents(texts) -> list[(indices, values)], embed_query(text) -> (indices, values)

Everything a backend or a file hands us is validated whole before use and raises EmbedError (plan lessons L1, L5, L6).
NumPy scalars and arrays are accepted and converted to plain Python ints / floats; bool is never a number here.

Run: python -m ingest.embed [--chunks DIR]   (laptop smoke check: embeds every *.jsonl, prints counts, writes nothing)
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import numbers
import os
import re
import sys
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import Path

from ingest import chunk

DENSE_MODEL = chunk.EMBED_MODEL
DENSE_DIM = 384
SPARSE_MODEL = "Qdrant/bm25"
DEFAULT_QUERY_CACHE_SIZE = 1000
MAX_QUERY_CACHE_SIZE = 100_000
MAX_QUERY_CHARS = 2000
MAX_LINE_BYTES = 1_048_576
MAX_RECORDS = 200_000
MAX_SPARSE_ENTRIES = 100_000
MAX_SPARSE_INDEX = 2 ** 32 - 1
MIN_BATCH_SIZE, MAX_BATCH_SIZE, DEFAULT_BATCH_SIZE = 1, 1024, 32
CACHE_ENV = "QUERY_CACHE_SIZE"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "microai.chunks")

CHUNK_TYPES = frozenset({"text", "table", "register"})
_CHUNK_FIELDS = frozenset(f.name for f in fields(chunk.Chunk))
_STR_FIELDS = ("chunk_id", "doc_id", "vendor", "part", "doc_type", "revision", "text", "embed_text",
               "source_sha256", "parser_version")
_NON_EMPTY_FIELDS = ("chunk_id", "doc_id", "revision")          # identity of a point (see point_id)
_INT_FIELDS = ("page_start", "page_end", "n_tokens")
_OPTIONAL_STR_FIELDS = ("table_id", "register_name", "register_address")
_DIGITS_RE = re.compile(r"\s*([0-9]+)\s*", re.ASCII)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

log = logging.getLogger("microai.embed")


class EmbedError(ValueError):
    """Bad chunk file, record, backend output, query or argument."""


# ---------------------------------------------------------------- small validators (lesson L1)

def check_int(name: str, value, low: int, high: int) -> int:
    """An exact int (not bool, not a subclass) in low..high, else EmbedError."""
    if type(value) is not int:
        raise EmbedError(f"{name} must be a whole number (int), got {type(value).__name__}")
    if not low <= value <= high:
        raise EmbedError(f"{name} must be in {low}..{high}, got {value}")
    return value


def check_str(name: str, value) -> str:
    """An exact str, else EmbedError."""
    if type(value) is not str:
        raise EmbedError(f"{name} must be a str, got {type(value).__name__}")
    return value


def identity_problem(name: str, value) -> str | None:
    """Why `value` is not a usable identity field (doc_id, revision, chunk_id: exact non-empty str without control
    characters U+0000-U+001F, U+007F, so the \\x1f-joined point id cannot collide), or None. The one check used by
    load_chunks, embed_chunks, point_id and the EmbeddedChunk validator."""
    if type(value) is not str:
        return f"{name} must be a str, got {type(value).__name__}"
    if not value:
        return f"{name} must not be empty"
    m = _CONTROL_CHAR_RE.search(value)
    if m:
        return f"{name} contains the control character U+{ord(m.group()):04X}"
    return None


def parse_whole_number(name: str, raw, low: int, high: int) -> int:
    """Text of ASCII digits (ASCII whitespace around allowed) in low..high, else EmbedError. int() only runs on text
    already checked to be ASCII digits of a bounded length. Shared by QUERY_CACHE_SIZE and the eval --k option."""
    if type(raw) is not str:
        raise EmbedError(f"{name} must be a str, got {type(raw).__name__}")
    m = _DIGITS_RE.fullmatch(raw)
    if not m:
        raise EmbedError(f"{name} must be whole digits {low}..{high}, got {raw!r}")
    digits = m.group(1).lstrip("0") or "0"
    if len(digits) > len(str(high)) or not low <= int(digits) <= high:
        raise EmbedError(f"{name} must be in {low}..{high}")
    return int(digits)


def _is_number(x) -> bool:
    """A real number as a Python or NumPy scalar; bool (Python or NumPy) is not a number here."""
    return isinstance(x, numbers.Real) and not isinstance(x, bool) and type(x).__name__ not in ("bool", "bool_")


def _sequence(name: str, value, max_len: int | None = None) -> list:
    """A list/tuple/NumPy array (anything sized and iterable that is not text, bytes or a mapping), as a list;
    longer than max_len is refused before it is copied."""
    if isinstance(value, (str, bytes, bytearray, Mapping, set, frozenset)) or value is None:
        raise EmbedError(f"{name} must be a sequence, got {type(value).__name__}")
    try:
        n = len(value)
        if max_len is not None and n > max_len:
            raise EmbedError(f"{name} has {n} items, limit {max_len}")
        items = list(value)
    except TypeError as exc:
        raise EmbedError(f"{name} must be a sequence, got {type(value).__name__}") from exc
    if len(items) != n:
        raise EmbedError(f"{name} reports length {n} but yields {len(items)} items")
    return items


# ---------------------------------------------------------------- sparse vector

@dataclass(frozen=True)
class SparseVector:
    indices: tuple[int, ...]
    values: tuple[float, ...]

    @classmethod
    def from_pairs(cls, indices, values) -> "SparseVector":
        """Validate whole, return sorted by index: same length, <= MAX_SPARSE_ENTRIES, indices unique ints in
        0..2^32-1 (no bool, no float), values finite real numbers (no bool)."""
        idx = _sequence("sparse indices", indices, MAX_SPARSE_ENTRIES)
        val = _sequence("sparse values", values, MAX_SPARSE_ENTRIES)
        if len(idx) != len(val):
            raise EmbedError(f"sparse indices ({len(idx)}) and values ({len(val)}) differ in length")
        out_idx: list[int] = []
        for i in idx:
            if not isinstance(i, numbers.Integral) or isinstance(i, bool) or type(i).__name__ in ("bool", "bool_"):
                raise EmbedError(f"sparse index must be an integer, got {type(i).__name__} {i!r}")
            n = int(i)
            if not 0 <= n <= MAX_SPARSE_INDEX:
                raise EmbedError(f"sparse index {n} outside 0..{MAX_SPARSE_INDEX}")
            out_idx.append(n)
        if len(set(out_idx)) != len(out_idx):
            raise EmbedError("sparse indices are not unique")
        out_val: list[float] = []
        for v in val:
            if not _is_number(v):
                raise EmbedError(f"sparse value must be a number, got {type(v).__name__} {v!r}")
            try:
                f = float(v)
            except OverflowError as exc:
                raise EmbedError("sparse value too large for a float") from exc
            if not math.isfinite(f):
                raise EmbedError(f"sparse value must be finite, got {f}")
            out_val.append(f)
        pairs = sorted(zip(out_idx, out_val))
        return cls(indices=tuple(i for i, _ in pairs), values=tuple(v for _, v in pairs))


@dataclass(frozen=True)
class EmbeddedChunk:
    point_id: str
    record: dict
    dense: tuple[float, ...]
    sparse: SparseVector


@dataclass(frozen=True)
class QueryVectors:
    dense: tuple[float, ...]
    sparse: SparseVector


def _dense_vector(row, what: str) -> tuple[float, ...]:
    """Whole-vector check of one dense backend row: a sequence of exactly DENSE_DIM finite real numbers."""
    items = _sequence(f"{what}: dense row", row, DENSE_DIM)
    if len(items) != DENSE_DIM:
        raise EmbedError(f"{what}: dense vector has {len(items)} dimensions, expected {DENSE_DIM}")
    out = []
    for n, x in enumerate(items):
        if not _is_number(x):
            raise EmbedError(f"{what}: dense value {n} must be a number, got {type(x).__name__}")
        try:
            f = float(x)
        except OverflowError as exc:
            raise EmbedError(f"{what}: dense value {n} too large for a float") from exc
        if not math.isfinite(f):
            raise EmbedError(f"{what}: dense value {n} is not finite")
        out.append(f)
    return tuple(out)


def _sparse_vector(pair, what: str) -> SparseVector:
    """One sparse backend row: exactly (indices, values)."""
    items = _sequence(f"{what}: sparse row", pair)
    if len(items) != 2:
        raise EmbedError(f"{what}: sparse row must be an (indices, values) pair, got {len(items)} items")
    try:
        return SparseVector.from_pairs(items[0], items[1])
    except EmbedError as exc:
        raise EmbedError(f"{what}: {exc}") from exc


def _rows(out, expected: int, what: str) -> list:
    rows = _sequence(f"{what} output", out)
    if len(rows) != expected:
        raise EmbedError(f"{what}: backend returned {len(rows)} rows for {expected} texts")
    return rows


def _check_backend(name: str, backend) -> None:
    for method in ("embed_documents", "embed_query"):
        if not callable(getattr(backend, method, None)):
            raise EmbedError(f"{name} backend needs a callable {method}")


# ---------------------------------------------------------------- chunk records

def _record_problem(rec) -> str | None:
    """Why `rec` is not a valid chunk record (the exact Chunk key set and field types), or None."""
    if type(rec) is not dict:
        return f"record must be a JSON object, got {type(rec).__name__}"
    keys = set(rec)
    if keys != _CHUNK_FIELDS:
        missing, extra = sorted(_CHUNK_FIELDS - keys), sorted(k for k in keys - _CHUNK_FIELDS if isinstance(k, str))
        return f"keys differ from the Chunk fields (missing {missing}, unexpected {extra})"
    for name in _STR_FIELDS:
        if type(rec[name]) is not str:
            return f"{name} must be a str, got {type(rec[name]).__name__}"
    for name in _NON_EMPTY_FIELDS:
        problem = identity_problem(name, rec[name])
        if problem:
            return problem
    for name in _INT_FIELDS:
        if type(rec[name]) is not int:
            return f"{name} must be an int, got {type(rec[name]).__name__}"
        if rec[name] < 1:
            return f"{name} must be >= 1, got {rec[name]}"
    if rec["page_start"] > rec["page_end"]:
        return f"page_start {rec['page_start']} is after page_end {rec['page_end']}"
    if type(rec["oversize"]) is not bool:
        return f"oversize must be a bool, got {type(rec['oversize']).__name__}"
    section = rec["section_path"]
    if type(section) is not list or any(type(s) is not str for s in section):
        return "section_path must be a list of str"
    if rec["chunk_type"] not in CHUNK_TYPES:
        return f"chunk_type must be one of {sorted(CHUNK_TYPES)}, got {rec['chunk_type']!r}"
    for name in _OPTIONAL_STR_FIELDS:
        if rec[name] is not None and type(rec[name]) is not str:
            return f"{name} must be a str or null, got {type(rec[name]).__name__}"
    if not rec["embed_text"].strip():
        return "embed_text must not be blank"
    return None


def read_lines(path):
    """Yield (1-based line number, line bytes without the line terminator) of a file, never holding more than
    MAX_LINE_BYTES (+ terminator) in memory; a longer line, an unreadable file or a directory -> EmbedError."""
    try:
        f = open(path, "rb")
    except OSError as exc:
        raise EmbedError(f"{path}: cannot open: {exc.strerror or exc}") from exc
    with f:
        lineno = 0
        while True:
            try:
                raw = f.readline(MAX_LINE_BYTES + 3)
            except OSError as exc:
                raise EmbedError(f"{path}: cannot read: {exc.strerror or exc}") from exc
            if not raw:
                return
            lineno += 1
            complete = raw.endswith(b"\n")
            line = raw[:-1] if complete else raw
            if line.endswith(b"\r"):
                line = line[:-1]
            if len(line) > MAX_LINE_BYTES:
                raise EmbedError(f"{path}:{lineno}: line is longer than {MAX_LINE_BYTES} bytes")
            yield lineno, line


def _reject_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def parse_json_line(path, lineno: int, line: bytes):
    """Decode one JSONL line (UTF-8, no blank line, no duplicate keys) -> the JSON value; EmbedError names file:line."""
    where = f"{path}:{lineno}"
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EmbedError(f"{where}: not valid UTF-8: {exc.reason}") from exc
    if not text.strip():
        raise EmbedError(f"{where}: blank line")
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except (ValueError, RecursionError) as exc:
        raise EmbedError(f"{where}: invalid JSON: {exc}") from exc


def load_chunks(paths: Sequence[str | Path]) -> list[dict]:
    """Read chunk JSONL files, validating every record whole; chunk_id must be unique across all files."""
    if isinstance(paths, (str, bytes, bytearray)) or not isinstance(paths, Sequence):
        raise EmbedError(f"paths must be a list or tuple of str|Path, got {type(paths).__name__}")
    if not paths:
        raise EmbedError("no chunk files given")
    for p in paths:
        if not isinstance(p, (str, Path)):
            raise EmbedError(f"each path must be a str or Path, got {type(p).__name__}")
    records: list[dict] = []
    seen: dict[str, str] = {}
    for path in paths:
        for lineno, line in read_lines(path):
            where = f"{path}:{lineno}"
            if len(records) >= MAX_RECORDS:
                raise EmbedError(f"{where}: more than {MAX_RECORDS} records in total")
            rec = parse_json_line(path, lineno, line)
            problem = _record_problem(rec)
            if problem:
                raise EmbedError(f"{where}: {problem}")
            cid = rec["chunk_id"]
            if cid in seen:
                raise EmbedError(f"{where}: duplicate chunk_id {cid!r} (first seen at {seen[cid]})")
            seen[cid] = where
            records.append(rec)
    return records


def point_id(record: dict) -> str:
    """Deterministic UUID5 string from (doc_id, revision, chunk_id)."""
    if type(record) is not dict:
        raise EmbedError(f"record must be a dict, got {type(record).__name__}")
    parts = []
    for name in ("doc_id", "revision", "chunk_id"):
        if name not in record:
            raise EmbedError(f"record has no {name}")
        problem = identity_problem(name, record[name])
        if problem:
            raise EmbedError(problem)
        parts.append(record[name])
    return str(uuid.uuid5(NAMESPACE, "\x1f".join(parts)))


# ---------------------------------------------------------------- whole-item validators (built objects)
# EmbeddedChunk / QueryVectors are plain frozen dataclasses: anything can construct one. Code that consumes them
# (eval.recall) calls these first, so a forged or corrupted item raises EmbedError instead of a stray exception.
# They apply the same rules as load_chunks (_record_problem), embed_chunks (_dense_vector) and
# SparseVector.from_pairs.

def check_dense_tuple(vec, what: str) -> tuple[float, ...]:
    """A tuple of exactly DENSE_DIM finite Python floats (as embed_chunks / QueryEmbedder produce), else EmbedError."""
    if type(vec) is not tuple:
        raise EmbedError(f"{what}: dense vector must be a tuple, got {type(vec).__name__}")
    if len(vec) != DENSE_DIM:
        raise EmbedError(f"{what}: dense vector has {len(vec)} dimensions, expected {DENSE_DIM}")
    for n, x in enumerate(vec):
        if type(x) is not float:
            raise EmbedError(f"{what}: dense value {n} must be a float, got {type(x).__name__}")
        if not math.isfinite(x):
            raise EmbedError(f"{what}: dense value {n} is not finite")
    return vec


def check_sparse_vector(sv, what: str) -> SparseVector:
    """A SparseVector whose fields are tuples of exact int / float that pass SparseVector.from_pairs and are already
    sorted by index (what from_pairs returns), else EmbedError."""
    if type(sv) is not SparseVector:
        raise EmbedError(f"{what}: sparse vector must be a SparseVector, got {type(sv).__name__}")
    if type(sv.indices) is not tuple or type(sv.values) is not tuple:
        raise EmbedError(f"{what}: sparse indices and values must be tuples")
    if any(type(i) is not int for i in sv.indices) or any(type(v) is not float for v in sv.values):
        raise EmbedError(f"{what}: sparse indices must be int and values float")
    try:
        rebuilt = SparseVector.from_pairs(sv.indices, sv.values)
    except EmbedError as exc:
        raise EmbedError(f"{what}: {exc}") from exc
    if rebuilt != sv:
        raise EmbedError(f"{what}: sparse indices are not sorted ascending")
    return sv


def check_embedded_chunk(item, what: str = "chunk") -> EmbeddedChunk:
    """One EmbeddedChunk validated whole: record passes the load_chunks rules, point_id equals point_id(record),
    dense and sparse pass the vector checks; EmbedError naming `what` otherwise."""
    if type(item) is not EmbeddedChunk:
        raise EmbedError(f"{what}: must be an EmbeddedChunk, got {type(item).__name__}")
    problem = _record_problem(item.record)
    if problem:
        raise EmbedError(f"{what}: record: {problem}")
    if type(item.point_id) is not str or not item.point_id:
        raise EmbedError(f"{what}: point_id must be a non-empty str")
    if item.point_id != point_id(item.record):
        raise EmbedError(f"{what}: point_id does not match (doc_id, revision, chunk_id) of its record")
    check_dense_tuple(item.dense, what)
    check_sparse_vector(item.sparse, what)
    return item


def check_query_vectors(q, what: str = "query") -> QueryVectors:
    """QueryVectors validated whole (dense tuple of 384 finite floats, valid SparseVector), else EmbedError."""
    if type(q) is not QueryVectors:
        raise EmbedError(f"{what}: must be QueryVectors, got {type(q).__name__}")
    check_dense_tuple(q.dense, what)
    check_sparse_vector(q.sparse, what)
    return q


def embed_chunks(records: Sequence[dict], *, dense, sparse, batch_size: int = DEFAULT_BATCH_SIZE) -> list[EmbeddedChunk]:
    """One EmbeddedChunk per record, in input order. Records and every backend output are validated whole; nothing
    is returned unless all batches pass (never truncated, padded or dropped)."""
    check_int("batch_size", batch_size, MIN_BATCH_SIZE, MAX_BATCH_SIZE)
    _check_backend("dense", dense)
    _check_backend("sparse", sparse)
    if isinstance(records, (str, bytes, bytearray, Mapping)) or not isinstance(records, Sequence):
        raise EmbedError(f"records must be a list or tuple of dicts, got {type(records).__name__}")
    ids: dict[str, int] = {}
    for n, rec in enumerate(records):
        problem = _record_problem(rec)
        if problem:
            raise EmbedError(f"record {n}: {problem}")
        pid = point_id(rec)
        if pid in ids:
            raise EmbedError(f"record {n}: same point id as record {ids[pid]} (duplicate chunk identity)")
        ids[pid] = n
    out: list[EmbeddedChunk] = []
    for start in range(0, len(records), batch_size):
        batch = records[start:start + batch_size]
        texts = [r["embed_text"] for r in batch]
        what = f"records {start}..{start + len(batch) - 1}"
        dense_rows = _rows(dense.embed_documents(list(texts)), len(batch), f"dense {what}")
        sparse_rows = _rows(sparse.embed_documents(list(texts)), len(batch), f"sparse {what}")
        for n, rec in enumerate(batch):
            out.append(EmbeddedChunk(point_id=point_id(rec), record=rec,
                                     dense=_dense_vector(dense_rows[n], f"record {start + n}"),
                                     sparse=_sparse_vector(sparse_rows[n], f"record {start + n}")))
    return out


# ---------------------------------------------------------------- queries

def normalize_query(query: str) -> str:
    """Whitespace-normalized query. The size limit is checked on the raw text first, so an over-long query is refused
    before it is split or looked up anywhere."""
    check_str("query", query)
    if len(query) > MAX_QUERY_CHARS:
        raise EmbedError(f"query is longer than {MAX_QUERY_CHARS} characters")
    return " ".join(query.split())


def cache_size_from_env(environ: Mapping[str, str] | None = None) -> int:
    """QUERY_CACHE_SIZE: unset -> 1000; ASCII digits only (whitespace around allowed) in 0..100000, else EmbedError."""
    if environ is None:
        environ = os.environ
    elif not isinstance(environ, Mapping):
        raise EmbedError(f"environ must be a mapping, got {type(environ).__name__}")
    if CACHE_ENV not in environ:
        return DEFAULT_QUERY_CACHE_SIZE
    raw = environ[CACHE_ENV]
    return parse_whole_number(CACHE_ENV, raw, 0, MAX_QUERY_CACHE_SIZE)


class QueryEmbedder:
    """Embeds user questions (dense + sparse) through a thread-safe LRU cache keyed by the whitespace-normalized
    query (case kept). Failures are never cached. Logs counters only, never query text."""

    def __init__(self, dense, sparse, *, cache_size: int | None = None):
        _check_backend("dense", dense)
        _check_backend("sparse", sparse)
        if cache_size is None:
            cache_size = cache_size_from_env()
        self._capacity = check_int("cache_size", cache_size, 0, MAX_QUERY_CACHE_SIZE)
        self._dense = dense
        self._sparse = sparse
        self._cache: OrderedDict[str, QueryVectors] = OrderedDict()
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0

    def embed(self, query: str) -> QueryVectors:
        key = normalize_query(query)
        if not key:
            raise EmbedError("query is empty")
        with self._lock:
            cached = self._cache.get(key) if self._capacity else None
            if cached is not None:
                self._cache.move_to_end(key)
                self._hits += 1
            else:
                self._misses += 1
            counts = (self._hits, self._misses, len(self._cache))
        if cached is not None:
            log.info("query cache hit hits=%d misses=%d size=%d", *counts)
            return cached
        log.info("query cache miss hits=%d misses=%d size=%d", *counts)
        vectors = QueryVectors(dense=_dense_vector(self._dense.embed_query(key), "query"),
                               sparse=_sparse_vector(self._sparse.embed_query(key), "query"))
        if self._capacity:
            with self._lock:
                self._cache[key] = vectors
                self._cache.move_to_end(key)
                while len(self._cache) > self._capacity:
                    self._cache.popitem(last=False)
        return vectors

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"hits": self._hits, "misses": self._misses, "size": len(self._cache), "capacity": self._capacity}

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


# ---------------------------------------------------------------- real backends (FastEmbed imported here only)

class _FastEmbedDense:
    def __init__(self, model):
        self._model = model

    def embed_documents(self, texts):
        return list(self._model.embed(list(texts), batch_size=max(1, len(texts))))

    def embed_query(self, text):
        return _first(self._model.query_embed(text), "dense query")


class _FastEmbedSparse:
    def __init__(self, model):
        self._model = model

    def embed_documents(self, texts):
        return [(e.indices, e.values) for e in self._model.embed(list(texts), batch_size=max(1, len(texts)))]

    def embed_query(self, text):
        e = _first(self._model.query_embed(text), "sparse query")
        return e.indices, e.values


def _first(iterable, what: str):
    for item in iterable:
        return item
    raise EmbedError(f"{what}: the model returned no embedding")


def load_backends():
    """Build the real FastEmbed models (downloads them on first use); returns (dense, sparse)."""
    try:
        from fastembed import SparseTextEmbedding, TextEmbedding
    except ImportError as exc:
        raise EmbedError(f"fastembed is not installed (pip install -r requirements-runtime.txt): {exc}") from exc
    return _FastEmbedDense(TextEmbedding(model_name=DENSE_MODEL)), _FastEmbedSparse(SparseTextEmbedding(model_name=SPARSE_MODEL))


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ingest.embed",
                                 description="Embed every chunk file (dense + sparse); prints counts, writes nothing.")
    ap.add_argument("--chunks", type=Path, default=chunk.CHUNKS_DIR, help="directory with *.jsonl chunk files")
    args = ap.parse_args(argv)
    try:
        files = sorted(args.chunks.glob("*.jsonl")) if args.chunks.is_dir() else []
        if not files:
            raise EmbedError(f"no *.jsonl chunk files in {args.chunks} (run python -m ingest.chunk --all)")
        t0 = time.perf_counter()
        records = load_chunks(files)
        dense, sparse = load_backends()
        embedded = embed_chunks(records, dense=dense, sparse=sparse)
        seconds = time.perf_counter() - t0
    except EmbedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    nnz = sum(len(e.sparse.indices) for e in embedded)
    print(f"files: {len(files)}  chunks: {len(embedded)}  dense dim: {DENSE_DIM}  "
          f"sparse entries: {nnz}  seconds: {seconds:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
