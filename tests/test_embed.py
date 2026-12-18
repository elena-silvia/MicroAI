"""Step 6 phase A unit tests for ingest/embed.py (plan docs/plans/2026-12-18-embeddings, T1-T12 and M-rows).

Contract source: plan §2 AC1-AC6/AC10, §3 lessons L1/L5/L6, §4 interfaces. No models: dense/sparse backends are
FAKES with the plan §4 protocol:
  dense : embed_documents(texts) -> list[seq[float]],      embed_query(text) -> seq[float]
  sparse: embed_documents(texts) -> list[(indices, values)], embed_query(text) -> (indices, values)
Chunk records are built from the real `ingest.chunk.Chunk(...).to_dict()` (the JSONL record shape).
`ingest.embed` is imported INSIDE tests (Appendix B): on Base every test fails with ImportError.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import uuid
from dataclasses import fields
from pathlib import Path

import pytest

from ingest.chunk import Chunk

ROOT = Path(__file__).resolve().parents[1]
DIM = 384


def _embed():
    from ingest import embed  # inside: new module on Base (Appendix B)
    return embed


# ---------------------------------------------------------------- record helpers

def _record(n: int = 0, **over) -> dict:
    base = dict(
        chunk_id=f"doc-a-{n:05d}", doc_id="doc-a", vendor="acme", part="ACME-1", doc_type="reference_manual",
        revision="v1.0", page_start=10 + n, page_end=10 + n, section_path=("1 Intro", "1.1 Things"),
        chunk_type="text", text=f"Synthetic body number {n}.", embed_text=f"ACME-1 › 1 Intro\nSynthetic body number {n}.",
        n_tokens=12, oversize=False, table_id=None, register_name=None, register_address=None,
        source_sha256="0" * 64, parser_version="docling 2.0",
    )
    base.update(over)
    rec = Chunk(**base).to_dict()
    return rec


def _write(path: Path, records, raw_lines=None) -> Path:
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    if raw_lines:
        for idx, raw in raw_lines:
            lines.insert(idx, raw)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def _names_file_and_line(msg: str, fname: str, line: int) -> bool:
    """The error message names the file and the 1-based line number (e.g. 'x.jsonl:3' or 'x.jsonl line 3')."""
    return re.search(re.escape(fname) + r"\D{0,12}?" + str(line) + r"(?!\d)", msg) is not None


# ---------------------------------------------------------------- fake backends

def _vec(seed: int) -> list[float]:
    """Deterministic 384-dim unit-ish vector (plain Python floats)."""
    v = [math.sin(seed * 0.7 + i * 0.013) for i in range(DIM)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


def _text_seed(text: str) -> int:
    return sum(ord(c) for c in text) % 9973


class FakeDense:
    def __init__(self, doc_out=None, query_out=None):
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[str] = []
        self.doc_out = doc_out          # callable(texts) -> list, or None for the default
        self.query_out = query_out      # callable(text) -> seq, or None for the default

    def embed_documents(self, texts):
        texts = list(texts)
        self.doc_calls.append(texts)
        if self.doc_out is not None:
            return self.doc_out(texts)
        return [_vec(_text_seed(t)) for t in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        if self.query_out is not None:
            return self.query_out(text)
        return _vec(_text_seed(text) + 1)


def _sparse_for(text: str):
    """Deterministic UNSORTED sparse pair (indices descending)."""
    s = _text_seed(text)
    idx = [s + 300, s + 20, s + 1]
    val = [0.5, 1.25, 2.0]
    return idx, val


class FakeSparse:
    def __init__(self, doc_out=None, query_out=None):
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[str] = []
        self.doc_out = doc_out
        self.query_out = query_out

    def embed_documents(self, texts):
        texts = list(texts)
        self.doc_calls.append(texts)
        if self.doc_out is not None:
            return self.doc_out(texts)
        return [_sparse_for(t) for t in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        if self.query_out is not None:
            return self.query_out(text)
        return _sparse_for(text)


# ================================================================ T1 / AC1 — load_chunks happy path

def test_t1_load_chunks_two_files_order_kept(tmp_path):
    """T1 / AC1: valid JSONL records (Chunk(...).to_dict()) load unchanged, order kept, across 2 files."""
    embed = _embed()
    a = [_record(i) for i in range(3)]
    b = [_record(i, chunk_id=f"doc-b-{i:05d}", doc_id="doc-b", register_name="FOO_REG", register_address="0x0010",
                 chunk_type="register", table_id=None) for i in range(2)]
    b.append(_record(9, chunk_id="doc-b-00009", doc_id="doc-b", chunk_type="table", table_id="doc-b-table-0001",
                     text="Ünïcode µA ±5 % — “quoted”", embed_text="crumb\nÜnïcode µA ±5 % — “quoted”"))
    fa = _write(tmp_path / "a.jsonl", a)
    fb = _write(tmp_path / "b.jsonl", b)
    out = embed.load_chunks([fa, str(fb)])            # Path and str both accepted
    assert out == a + b
    assert [r["chunk_id"] for r in out] == [r["chunk_id"] for r in a + b]
    assert all(set(r) == {f.name for f in fields(Chunk)} for r in out)


# ================================================================ T2 / AC1, L6 — bad records

_FIELD_NAMES = [f.name for f in fields(Chunk)]


def _bad_variants():
    good = _record(2)
    out = {}
    missing = dict(good)
    del missing["revision"]
    out["missing_key"] = json.dumps(missing)
    extra = dict(good, surprise=1)
    out["extra_key"] = json.dumps(extra)
    out["bool_page"] = json.dumps(dict(good, page_start=True, page_end=True))
    out["float_page"] = json.dumps(dict(good, page_start=12.0))
    out["str_page"] = json.dumps(dict(good, page_start="12"))
    out["start_gt_end"] = json.dumps(dict(good, page_start=13, page_end=12))
    out["page_zero"] = json.dumps(dict(good, page_start=0, page_end=0))
    out["bad_chunk_type"] = json.dumps(dict(good, chunk_type="image"))
    out["blank_embed_text"] = json.dumps(dict(good, embed_text=" \t\n "))
    out["empty_embed_text"] = json.dumps(dict(good, embed_text=""))
    out["blank_line"] = ""
    out["whitespace_line"] = "   \t"
    out["invalid_json"] = '{"chunk_id": "doc-a-00002", '
    out["non_object_list"] = json.dumps([good])
    out["non_object_str"] = json.dumps("text")
    out["null"] = "null"
    return out


@pytest.mark.parametrize("variant", sorted(_bad_variants()))
def test_t2_bad_record_raises_naming_file_and_line(tmp_path, variant):
    """T2 / AC1, L6: a bad record (missing/extra key, wrong type, bad page range, bad chunk_type, blank embed_text,
    blank line, invalid JSON, non-object JSON) on line 3 raises EmbedError naming the file and line 3."""
    embed = _embed()
    raw = _bad_variants()[variant]
    f = _write(tmp_path / "chunks_x.jsonl", [_record(0), _record(1)], raw_lines=[(2, raw)])
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([f])
    assert _names_file_and_line(str(ei.value), "chunks_x.jsonl", 3), str(ei.value)


def test_t2_embed_error_is_value_error():
    """T2 / AC1: EmbedError is a ValueError subclass (plan §4)."""
    embed = _embed()
    assert issubclass(embed.EmbedError, ValueError)


# ================================================================ M1 / AC1, L6 — whole-record validation (types)

@pytest.mark.parametrize("key,value", [
    ("chunk_id", 5), ("doc_id", None), ("revision", 1.8), ("part", ["ACME-1"]),
    ("section_path", "1 Intro"), ("section_path", ["1 Intro", 2]), ("section_path", None),
    ("text", None), ("embed_text", 7), ("n_tokens", True), ("n_tokens", 12.0), ("n_tokens", "12"),
    ("oversize", 0), ("oversize", "false"), ("table_id", 3), ("register_name", ["X"]),
    ("register_address", 16), ("source_sha256", None), ("parser_version", 2),
    ("page_end", -1), ("page_end", None), ("page_start", float("nan")),
])
def test_m1_wrong_field_type_raises(tmp_path, key, value):
    """M1 / AC1, L6: every field is validated with its exact type (str, int not bool, list of str, bool, str|None)
    before any value is used; a wrong type anywhere raises EmbedError naming file:line."""
    embed = _embed()
    bad = dict(_record(1))
    bad[key] = value
    f = tmp_path / "m1.jsonl"
    f.write_text(json.dumps(_record(0)) + "\n" + json.dumps(bad, allow_nan=True) + "\n", encoding="utf-8")
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([f])
    assert _names_file_and_line(str(ei.value), "m1.jsonl", 2), str(ei.value)


# ================================================================ T3 / AC1, L5 — duplicates, sizes, paths

def test_t3_duplicate_chunk_id_within_file(tmp_path):
    """T3 / AC1: duplicate chunk_id inside one file -> EmbedError."""
    embed = _embed()
    f = _write(tmp_path / "dup.jsonl", [_record(0), _record(1), _record(0, text="other", embed_text="c\nother")])
    with pytest.raises(embed.EmbedError):
        embed.load_chunks([f])


def test_t3_duplicate_chunk_id_across_files(tmp_path):
    """T3 / AC1: duplicate chunk_id across two given files (chunk_id restarts per file) -> EmbedError."""
    embed = _embed()
    fa = _write(tmp_path / "a.jsonl", [_record(0), _record(1)])
    fb = _write(tmp_path / "b.jsonl", [_record(1, page_start=40, page_end=40)])
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([fa, fb])
    assert "b.jsonl" in str(ei.value)


def test_t3_same_file_twice_is_duplicate(tmp_path):
    """T3 / AC1: the same file given twice duplicates every chunk_id -> EmbedError (never silently merged)."""
    embed = _embed()
    fa = _write(tmp_path / "a.jsonl", [_record(0)])
    with pytest.raises(embed.EmbedError):
        embed.load_chunks([fa, fa])


def test_t3_line_over_max_line_bytes(tmp_path):
    """T3 / AC1, L5: a line longer than MAX_LINE_BYTES -> EmbedError (checked where read)."""
    embed = _embed()
    assert embed.MAX_LINE_BYTES == 1_048_576
    big = "x" * (embed.MAX_LINE_BYTES + 100)
    f = _write(tmp_path / "big.jsonl", [_record(0), _record(1, text=big, embed_text="c\n" + big)])
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([f])
    assert "big.jsonl" in str(ei.value)


def test_t3_multibyte_line_over_limit_counts_bytes(tmp_path):
    """T3 / AC1, L5: the limit is in BYTES: a line of < MAX_LINE_BYTES characters but > MAX_LINE_BYTES UTF-8 bytes
    (3-byte characters) -> EmbedError."""
    embed = _embed()
    chars = "€" * (embed.MAX_LINE_BYTES // 3 + 1000)       # ~350k chars, ~1.05 MB
    f = tmp_path / "mb.jsonl"
    f.write_text(json.dumps(_record(0, text=chars, embed_text="c\n" + chars), ensure_ascii=False) + "\n",
                 encoding="utf-8")
    assert len(f.read_text(encoding="utf-8")) < embed.MAX_LINE_BYTES < f.stat().st_size
    with pytest.raises(embed.EmbedError):
        embed.load_chunks([f])


def test_m2_line_just_under_limit_loads(tmp_path):
    """M2 / AC1, L5 (budget; green control after build): a line a little under MAX_LINE_BYTES loads unchanged."""
    embed = _embed()
    overhead = len(json.dumps(_record(0, text="", embed_text="c\n")).encode())
    pad = (embed.MAX_LINE_BYTES - overhead - 64) // 2
    rec = _record(0, text="y" * pad, embed_text="c\n" + "z" * pad)
    f = _write(tmp_path / "ok.jsonl", [rec])
    assert embed.MAX_LINE_BYTES - 200 < f.stat().st_size < embed.MAX_LINE_BYTES
    assert embed.load_chunks([f]) == [rec]


@pytest.mark.parametrize("paths", [[], ()])
def test_t3_empty_paths(paths):
    """T3 / AC1: empty paths -> EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.load_chunks(paths)


def test_t3_missing_file_wrapped(tmp_path):
    """T3 / AC1: a missing file -> EmbedError (FileNotFoundError is wrapped), naming the file."""
    embed = _embed()
    fa = _write(tmp_path / "a.jsonl", [_record(0)])
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([fa, tmp_path / "nope.jsonl"])
    assert "nope.jsonl" in str(ei.value)


def test_t3_directory_and_non_utf8_file(tmp_path):
    """T3 / AC1: a directory path or a file that is not UTF-8 -> EmbedError (never a raw OSError/UnicodeError)."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.load_chunks([tmp_path])
    bad = tmp_path / "latin.jsonl"
    bad.write_bytes(b'{"chunk_id": "\xff\xfe"}\n')
    with pytest.raises(embed.EmbedError):
        embed.load_chunks([bad])


@pytest.mark.parametrize("paths", ["chunks", b"chunks", [5], [None], [b"chunks"], None, 3])
def test_m3_paths_type_matrix(tmp_path, paths, monkeypatch):
    """M3 / AC1, L1: paths must be a sequence of str|Path: a bare str/bytes (iterable!), int/None/bytes elements
    -> EmbedError. Files named after each character exist, so iterating the bare string would 'succeed'."""
    embed = _embed()
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "chunks", [_record(0)])
    for n, ch in enumerate("chunks"):
        _write(tmp_path / ch, [_record(n, chunk_id=f"doc-{ch}-{n:05d}")])
    with pytest.raises(embed.EmbedError):
        embed.load_chunks(paths)


# ================================================================ T4 / AC2 — point_id

def test_t4_point_id_deterministic_uuid():
    """T4 / AC2: point_id is a deterministic, valid UUID5 string from (doc_id, revision, chunk_id)."""
    embed = _embed()
    rec = _record(3)
    pid = embed.point_id(rec)
    assert isinstance(pid, str)
    u = uuid.UUID(pid)
    assert str(u) == pid and u.version == 5
    assert embed.point_id(dict(rec)) == pid
    expected = str(uuid.uuid5(embed.NAMESPACE, "doc-a" + "\x1f" + "v1.0" + "\x1f" + "doc-a-00003"))
    assert pid == expected


def test_t4_point_id_same_in_subprocess():
    """T4 / AC2: same input -> same id in a fresh process (no per-process salt such as hash())."""
    embed = _embed()
    rec = _record(4)
    code = ("import json,sys; from ingest import embed; "
            "print(embed.point_id(json.loads(sys.argv[1])))")
    env = dict(os.environ, PYTHONHASHSEED="12345")
    res = subprocess.run([sys.executable, "-c", code, json.dumps(rec)], cwd=ROOT, capture_output=True, text=True,
                         env=env, timeout=60)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == embed.point_id(rec)


@pytest.mark.parametrize("key,value", [("doc_id", "doc-b"), ("revision", "v1.1"), ("chunk_id", "doc-a-00099"),
                                       ("doc_id", "doc-a "), ("revision", "V1.0")])
def test_t4_point_id_changes_with_each_identity_field(key, value):
    """T4 / AC2: any change in doc_id, revision or chunk_id -> different id."""
    embed = _embed()
    rec = _record(3)
    assert embed.point_id(dict(rec, **{key: value})) != embed.point_id(rec)


@pytest.mark.parametrize("key,value", [("text", "changed"), ("page_start", 1), ("part", "OTHER"),
                                       ("embed_text", "x\ny"), ("register_name", "R"), ("vendor", "v")])
def test_t4_point_id_independent_of_other_fields(key, value):
    """T4 / AC2: other fields do not change the id."""
    embed = _embed()
    rec = _record(3)
    assert embed.point_id(dict(rec, **{key: value})) == embed.point_id(rec)


@pytest.mark.parametrize("key,value", [("doc_id", ""), ("revision", ""), ("chunk_id", ""), ("doc_id", None),
                                       ("revision", 1.8), ("chunk_id", 3), ("doc_id", b"doc-a"), ("revision", True)])
def test_t4_point_id_bad_fields_raise(key, value):
    """T4 / AC2, L1: non-str or empty identity fields -> EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.point_id(dict(_record(3), **{key: value}))


@pytest.mark.parametrize("missing", ["doc_id", "revision", "chunk_id"])
def test_t4_point_id_missing_field_raises(missing):
    """T4 / AC2, L6: a record without an identity key -> EmbedError (not KeyError)."""
    embed = _embed()
    rec = dict(_record(3))
    del rec[missing]
    with pytest.raises(embed.EmbedError):
        embed.point_id(rec)


@pytest.mark.parametrize("rec", [None, "doc-a", ["doc-a", "v1.0", "c"], 5])
def test_t4_point_id_non_dict_raises(rec):
    """T4 / AC2, L6: a non-dict record -> EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.point_id(rec)


# ================================================================ T5 / AC3 — embed_chunks happy path

def test_t5_embed_chunks_order_types_and_batching():
    """T5 / AC3: one EmbeddedChunk per record in order; dense = tuple of exactly 384 Python floats; sparse =
    SparseVector sorted ascending; backends called ceil(n/batch_size) times with the records' embed_text in order."""
    embed = _embed()
    recs = [_record(i) for i in range(5)]
    dense, sparse = FakeDense(), FakeSparse()
    out = embed.embed_chunks(recs, dense=dense, sparse=sparse, batch_size=2)
    assert len(out) == 5
    assert len(dense.doc_calls) == 3 and len(sparse.doc_calls) == 3
    assert [t for call in dense.doc_calls for t in call] == [r["embed_text"] for r in recs]
    assert [t for call in sparse.doc_calls for t in call] == [r["embed_text"] for r in recs]
    assert max(len(c) for c in dense.doc_calls) <= 2
    for rec, ec in zip(recs, out):
        assert isinstance(ec, embed.EmbeddedChunk)
        assert ec.record == rec
        assert ec.point_id == embed.point_id(rec)
        assert type(ec.dense) is tuple and len(ec.dense) == DIM
        assert all(type(x) is float for x in ec.dense)
        assert list(ec.dense) == pytest.approx(_vec(_text_seed(rec["embed_text"])))
        assert isinstance(ec.sparse, embed.SparseVector)
        idx, val = _sparse_for(rec["embed_text"])
        pairs = sorted(zip(idx, val))
        assert ec.sparse.indices == tuple(i for i, _ in pairs)
        assert ec.sparse.values == tuple(v for _, v in pairs)
        assert type(ec.sparse.indices) is tuple and type(ec.sparse.values) is tuple
        assert all(type(i) is int for i in ec.sparse.indices)
        assert all(type(v) is float for v in ec.sparse.values)


@pytest.mark.parametrize("n,batch,calls", [(1, 32, 1), (32, 32, 1), (33, 32, 2), (7, 1, 7), (10, 1024, 1)])
def test_t5_batch_count(n, batch, calls):
    """T5 / AC3: backends are called ceil(n/batch_size) times (default 32)."""
    embed = _embed()
    recs = [_record(i) for i in range(n)]
    dense, sparse = FakeDense(), FakeSparse()
    out = embed.embed_chunks(recs, dense=dense, sparse=sparse, batch_size=batch)
    assert len(out) == n
    assert len(dense.doc_calls) == calls and len(sparse.doc_calls) == calls


def test_t5_default_batch_size_is_32():
    """T5 / AC3: default batch_size = 32 (plan §4)."""
    embed = _embed()
    recs = [_record(i) for i in range(40)]
    dense, sparse = FakeDense(), FakeSparse()
    embed.embed_chunks(recs, dense=dense, sparse=sparse)
    assert [len(c) for c in dense.doc_calls] == [32, 8]


def test_t5_tuple_rows_from_backend_become_python_float_tuples():
    """T5 / AC3: backend sequences (tuple rows) are stored as tuples of Python floats."""
    embed = _embed()
    recs = [_record(0)]
    dense = FakeDense(doc_out=lambda texts: [tuple(_vec(1)) for _ in texts])
    out = embed.embed_chunks(recs, dense=dense, sparse=FakeSparse())
    assert type(out[0].dense) is tuple and all(type(x) is float for x in out[0].dense)


# ================================================================ T6 / AC3 — bad backend output

def _dense_bad(kind):
    def f(texts):
        rows = [_vec(i) for i in range(len(texts))]
        if kind == "fewer":
            return rows[:-1]
        if kind == "more":
            return rows + [_vec(99)]
        if kind == "383":
            rows[1] = rows[1][:383]
        elif kind == "385":
            rows[1] = rows[1] + [0.0]
        elif kind == "empty_row":
            rows[1] = []
        elif kind == "nan":
            rows[1][5] = float("nan")
        elif kind == "inf":
            rows[1][5] = float("inf")
        elif kind == "-inf":
            rows[1][5] = float("-inf")
        elif kind == "bool":
            rows[1][5] = True
        elif kind == "str":
            rows[1][5] = "0.1"
        elif kind == "none":
            rows[1][5] = None
        elif kind == "row_none":
            rows[1] = None
        elif kind == "row_str":
            rows[1] = "0.1 " * DIM
        elif kind == "not_list":
            return None
        return rows
    return f


@pytest.mark.parametrize("kind", ["fewer", "more", "383", "385", "empty_row", "nan", "inf", "-inf", "bool", "str",
                                  "none", "row_none", "row_str", "not_list"])
def test_t6_bad_dense_output_raises(kind):
    """T6 / AC3, L6: dense backend output with wrong count / dim / NaN / inf / bool / str -> EmbedError
    (never truncated, padded or dropped)."""
    embed = _embed()
    recs = [_record(i) for i in range(3)]
    with pytest.raises(embed.EmbedError):
        embed.embed_chunks(recs, dense=FakeDense(doc_out=_dense_bad(kind)), sparse=FakeSparse(), batch_size=32)


def _sparse_bad(kind):
    def f(texts):
        rows = [([1, 5, 9], [0.1, 0.2, 0.3]) for _ in texts]
        bad = {
            "non_integral_index": ([1, 5.5, 9], [0.1, 0.2, 0.3]),
            "float_index": ([1.0, 5, 9], [0.1, 0.2, 0.3]),
            "dup_index": ([1, 5, 5], [0.1, 0.2, 0.3]),
            "neg_index": ([-1, 5, 9], [0.1, 0.2, 0.3]),
            "index_2_32": ([1, 5, 2 ** 32], [0.1, 0.2, 0.3]),
            "bool_index": ([True, 5, 9], [0.1, 0.2, 0.3]),
            "str_index": (["1", 5, 9], [0.1, 0.2, 0.3]),
            "len_mismatch": ([1, 5, 9], [0.1, 0.2]),
            "nan_value": ([1, 5, 9], [0.1, float("nan"), 0.3]),
            "inf_value": ([1, 5, 9], [0.1, float("inf"), 0.3]),
            "bool_value": ([1, 5, 9], [0.1, True, 0.3]),
            "str_value": ([1, 5, 9], [0.1, "0.2", 0.3]),
            "not_pair": [1, 5, 9],
            "triple": ([1], [0.1], [0.2]),
            "none": None,
        }
        if kind == "fewer":
            return rows[:-1]
        if kind == "more":
            return rows + rows[:1]
        rows[1] = bad[kind]
        return rows
    return f


@pytest.mark.parametrize("kind", ["fewer", "more", "non_integral_index", "float_index", "dup_index", "neg_index",
                                  "index_2_32", "bool_index", "str_index", "len_mismatch", "nan_value", "inf_value",
                                  "bool_value", "str_value", "not_pair", "triple", "none"])
def test_t6_bad_sparse_output_raises(kind):
    """T6 / AC3, L5, L6: sparse backend output with wrong count, non-integral / duplicate / negative / >= 2^32 / bool
    index, length mismatch, non-finite or non-numeric values, or a malformed pair -> EmbedError."""
    embed = _embed()
    recs = [_record(i) for i in range(3)]
    with pytest.raises(embed.EmbedError):
        embed.embed_chunks(recs, dense=FakeDense(), sparse=FakeSparse(doc_out=_sparse_bad(kind)))


def test_t6_backend_failure_leaves_no_partial_result():
    """T6 / AC3: a bad second batch raises; nothing is returned for the first batch (no silent partial list)."""
    embed = _embed()
    recs = [_record(i) for i in range(4)]
    calls = {"n": 0}

    def out(texts):
        calls["n"] += 1
        rows = [_vec(i) for i in range(len(texts))]
        if calls["n"] == 2:
            rows[0] = rows[0][:10]
        return rows

    with pytest.raises(embed.EmbedError):
        embed.embed_chunks(recs, dense=FakeDense(doc_out=out), sparse=FakeSparse(), batch_size=2)


@pytest.mark.parametrize("bad", [
    lambda r: {k: v for k, v in r.items() if k != "embed_text"},
    lambda r: dict(r, embed_text="   "),
    lambda r: dict(r, chunk_id=None),
    lambda r: "not a dict",
])
def test_m10_embed_chunks_validates_records(bad):
    """M10 / AC3, L6: embed_chunks is an entry point: a record that is not a valid chunk record -> EmbedError
    before any backend call."""
    embed = _embed()
    recs = [_record(0), bad(_record(1))]
    dense, sparse = FakeDense(), FakeSparse()
    with pytest.raises(embed.EmbedError):
        embed.embed_chunks(recs, dense=dense, sparse=sparse)
    assert dense.doc_calls == [] and sparse.doc_calls == []


# ================================================================ M4 / AC3, L5 — SparseVector.from_pairs

def test_m4_from_pairs_sorts_and_types():
    """M4 / AC3: from_pairs returns indices ascending (values follow), as tuples of int / float."""
    embed = _embed()
    sv = embed.SparseVector.from_pairs([30, 2, 2 ** 32 - 1, 0], [0.3, 0.2, 0.9, 1.0])
    assert sv.indices == (0, 2, 30, 2 ** 32 - 1)
    assert sv.values == (1.0, 0.2, 0.3, 0.9)
    assert all(type(i) is int for i in sv.indices) and all(type(v) is float for v in sv.values)
    with pytest.raises(Exception):
        sv.indices = (1,)                                   # frozen dataclass


@pytest.mark.parametrize("indices,values", [
    ([1, 2], [0.1]), ([1], [0.1, 0.2]), ([1, 1], [0.1, 0.2]), ([-1], [0.1]), ([2 ** 32], [0.1]),
    ([True], [0.1]), ([1.0], [0.1]), (["1"], [0.1]), ([1], [float("nan")]), ([1], [float("-inf")]),
    ([1], [False]), ([1], ["0.1"]), ([1], [None]), (None, [0.1]), ([1], None), ("12", [0.1, 0.2]),
])
def test_m4_from_pairs_invalid_raises(indices, values):
    """M4 / AC3, L1, L5: invalid sparse pairs -> EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.SparseVector.from_pairs(indices, values)


def test_m4_from_pairs_entry_cap():
    """M4 / AC3, L5: exactly MAX_SPARSE_ENTRIES entries is accepted; one more -> EmbedError."""
    embed = _embed()
    n = embed.MAX_SPARSE_ENTRIES
    assert n == 100_000
    ok = embed.SparseVector.from_pairs(list(range(n)), [1.0] * n)
    assert len(ok.indices) == n
    with pytest.raises(embed.EmbedError):
        embed.SparseVector.from_pairs(list(range(n + 1)), [1.0] * (n + 1))


# ================================================================ T7 / AC4 — query cache

def _qe(cache_size, dense=None, sparse=None):
    embed = _embed()
    dense = dense or FakeDense()
    sparse = sparse or FakeSparse()
    return embed.QueryEmbedder(dense, sparse, cache_size=cache_size), dense, sparse


def test_t7_whitespace_variant_is_hit():
    """T7 / AC4: identical query after whitespace normalization hits the cache and does not call the backends."""
    embed = _embed()
    qe, dense, sparse = _qe(10)
    first = qe.embed("baud rate   divider")
    assert isinstance(first, embed.QueryVectors)
    assert type(first.dense) is tuple and len(first.dense) == DIM and all(type(x) is float for x in first.dense)
    assert isinstance(first.sparse, embed.SparseVector)
    assert dense.query_calls == ["baud rate divider"] and sparse.query_calls == ["baud rate divider"]
    second = qe.embed(" baud\trate\n divider \r\n")
    assert second == first
    assert len(dense.query_calls) == 1 and len(sparse.query_calls) == 1


def test_t7_case_is_kept():
    """T7 / AC4: different case is a different key (miss)."""
    qe, dense, _ = _qe(10)
    qe.embed("uart fifo")
    qe.embed("UART FIFO")
    assert dense.query_calls == ["uart fifo", "UART FIFO"]


def test_t7_lru_eviction_at_capacity_2():
    """T7 / AC4: least-recently-USED entry is evicted at capacity (a hit refreshes recency)."""
    qe, dense, _ = _qe(2)
    qe.embed("a")          # miss  [a]
    qe.embed("b")          # miss  [a, b]
    qe.embed("a")          # hit   [b, a]
    qe.embed("c")          # miss, evicts b -> [a, c]
    assert dense.query_calls == ["a", "b", "c"]
    qe.embed("a")          # hit
    assert dense.query_calls == ["a", "b", "c"]
    qe.embed("b")          # miss (was evicted), evicts c -> [a, b]
    assert dense.query_calls == ["a", "b", "c", "b"]
    qe.embed("c")          # miss
    assert dense.query_calls == ["a", "b", "c", "b", "c"]
    assert qe.stats()["size"] == 2


def test_t7_failure_not_cached():
    """T7 / AC4: a failing embed (bad backend output) is not cached: the next call calls the backends again."""
    embed = _embed()
    state = {"n": 0}

    def q(text):
        state["n"] += 1
        return _vec(1)[:100] if state["n"] == 1 else _vec(1)

    qe, dense, _ = _qe(10, dense=FakeDense(query_out=q))
    with pytest.raises(embed.EmbedError):
        qe.embed("flow control")
    out = qe.embed("flow control")
    assert len(out.dense) == DIM
    assert len(dense.query_calls) == 2
    assert qe.stats()["size"] == 1


def test_t7_backend_exception_not_cached():
    """T7 / AC4: a backend that raises is not cached either (exception propagates or is wrapped in EmbedError)."""
    embed = _embed()
    state = {"n": 0}

    def q(text):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("model hiccup")
        return _sparse_for(text)

    qe, _, sparse = _qe(10, sparse=FakeSparse(query_out=q))
    with pytest.raises((RuntimeError, embed.EmbedError)):
        qe.embed("flow control")
    qe.embed("flow control")
    assert len(sparse.query_calls) == 2


def test_t7_cache_size_zero_never_caches():
    """T7 / AC4: cache_size=0 disables caching."""
    qe, dense, _ = _qe(0)
    for _ in range(3):
        qe.embed("same")
    assert dense.query_calls == ["same"] * 3
    st = qe.stats()
    assert st["size"] == 0 and st["capacity"] == 0


def test_t7_clear_empties_cache():
    """T7 / AC4: clear() empties the cache (next identical query is a miss)."""
    qe, dense, _ = _qe(5)
    qe.embed("x")
    qe.clear()
    qe.embed("x")
    assert dense.query_calls == ["x", "x"]
    assert qe.stats()["size"] == 1


def test_t7_cache_size_none_reads_env(monkeypatch):
    """T7 / AC4, AC5: cache_size=None -> QUERY_CACHE_SIZE from the environment."""
    embed = _embed()
    monkeypatch.setenv("QUERY_CACHE_SIZE", "3")
    qe = embed.QueryEmbedder(FakeDense(), FakeSparse())
    assert qe.stats()["capacity"] == 3
    monkeypatch.delenv("QUERY_CACHE_SIZE")
    qe = embed.QueryEmbedder(FakeDense(), FakeSparse(), cache_size=None)
    assert qe.stats()["capacity"] == 1000


def test_m6_normalize_query():
    """M6 / AC4: normalize_query = ' '.join(query.split()) (case kept, unicode whitespace collapsed)."""
    embed = _embed()
    assert embed.normalize_query("  UART\t CONF0 \n reg ") == "UART CONF0 reg"
    assert embed.normalize_query("a\u00a0\u3000b") == "a b"
    assert embed.normalize_query("Ünï") == "Ünï"


@pytest.mark.parametrize("q", [None, b"q", 5, ["q"]])
def test_m6_normalize_query_rejects_non_str(q):
    """M6 / AC4, L1: normalize_query rejects non-str -> EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.normalize_query(q)


def test_m6_bad_query_backend_output_raises():
    """M6 / AC4, L6: query backends are validated like document backends (dim, finite, sparse pairs)."""
    embed = _embed()
    for d, s in [(FakeDense(query_out=lambda t: _vec(1) + [0.0]), FakeSparse()),
                 (FakeDense(query_out=lambda t: [float("nan")] * DIM), FakeSparse()),
                 (FakeDense(), FakeSparse(query_out=lambda t: ([3, 3], [1.0, 1.0]))),
                 (FakeDense(), FakeSparse(query_out=lambda t: ([1], [1.0, 2.0])))]:
        qe = embed.QueryEmbedder(d, s, cache_size=4)
        with pytest.raises(embed.EmbedError):
            qe.embed("q")
        assert qe.stats()["size"] == 0


def test_m8_concurrent_queries_consistent():
    """M8 / AC4: the cache is thread-safe: 8 threads x 300 queries over 6 keys at capacity 3: no error,
    hits + misses == calls, size <= capacity, every result equals the single-thread result."""
    from concurrent.futures import ThreadPoolExecutor
    embed = _embed()
    qe = embed.QueryEmbedder(FakeDense(), FakeSparse(), cache_size=3)
    ref = embed.QueryEmbedder(FakeDense(), FakeSparse(), cache_size=0)
    keys = [f"query {i}" for i in range(6)]
    expected = {k: ref.embed(k) for k in keys}
    barrier = threading.Barrier(8)

    def worker(seed):
        barrier.wait()
        wrong = 0
        for j in range(300):
            k = keys[(seed * 7 + j * 5) % 6]
            wrong += qe.embed(k) != expected[k]
        return wrong

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, s) for s in range(8)]
        wrong = [f.result(timeout=60) for f in futures]          # re-raises any worker exception
    assert wrong == [0] * 8
    st = qe.stats()
    assert st["hits"] + st["misses"] == 8 * 300
    assert st["size"] <= 3


# ================================================================ T8 / AC4 — bad queries

@pytest.mark.parametrize("q", ["", "   ", "\t\n", None, b"uart", 5, ["uart"], 1.5])
def test_t8_bad_query_raises(q):
    """T8 / AC4, L1: empty / whitespace-only / non-str query -> EmbedError (backends not called)."""
    embed = _embed()
    qe, dense, sparse = _qe(10)
    with pytest.raises(embed.EmbedError):
        qe.embed(q)
    assert dense.query_calls == [] and sparse.query_calls == []


def test_t8_query_length_cap():
    """T8 / AC4, L5: MAX_QUERY_CHARS (2000) is accepted; MAX_QUERY_CHARS + 1 -> EmbedError."""
    embed = _embed()
    assert embed.MAX_QUERY_CHARS == 2000
    qe, dense, _ = _qe(10)
    qe.embed("a" * embed.MAX_QUERY_CHARS)
    with pytest.raises(embed.EmbedError):
        qe.embed("b" * (embed.MAX_QUERY_CHARS + 1))
    assert len(dense.query_calls) == 1


def test_m5_str_subclass_query_rejected():
    """M5 / AC4, L1: query must be an exact str (a str subclass with a custom split/hash is rejected)."""
    embed = _embed()

    class Sneaky(str):
        def split(self, *a, **k):
            return ["x"]

    qe, dense, _ = _qe(10)
    with pytest.raises(embed.EmbedError):
        qe.embed(Sneaky("uart"))
    assert dense.query_calls == []


# ================================================================ T9 / AC5 — QUERY_CACHE_SIZE

@pytest.mark.parametrize("env,expected", [({}, 1000), ({"QUERY_CACHE_SIZE": "0"}, 0),
                                          ({"QUERY_CACHE_SIZE": " 250 "}, 250),
                                          ({"QUERY_CACHE_SIZE": "100000"}, 100000),
                                          ({"QUERY_CACHE_SIZE": "\t7\n"}, 7),
                                          ({"QUERY_CACHE_SIZE": "007"}, 7),
                                          ({"OTHER": "5"}, 1000)])
def test_t9_cache_size_from_env_valid(env, expected):
    """T9 / AC5: unset -> 1000; digits only with surrounding whitespace, 0..100000."""
    embed = _embed()
    val = embed.cache_size_from_env(env)
    assert val == expected and type(val) is int
    assert embed.DEFAULT_QUERY_CACHE_SIZE == 1000 and embed.MAX_QUERY_CACHE_SIZE == 100_000


@pytest.mark.parametrize("raw", ["-1", "1e3", "10.0", "abc", "", "   ", "100001", "+5", "٣", "５", "1_000", "1 0",
                                 "0x10", "99999999999999999999", "10\x00"])
def test_t9_cache_size_from_env_invalid(raw):
    """T9 / AC5, L1, L5: anything but ASCII digits (whitespace around) in 0..100000 -> EmbedError (no int())."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.cache_size_from_env({"QUERY_CACHE_SIZE": raw})


def test_t9_cache_size_from_env_none_reads_os_environ(monkeypatch):
    """T9 / AC5: environ=None -> os.environ."""
    embed = _embed()
    monkeypatch.setenv("QUERY_CACHE_SIZE", "42")
    assert embed.cache_size_from_env() == 42
    assert embed.cache_size_from_env(None) == 42
    monkeypatch.setenv("QUERY_CACHE_SIZE", "4 2")
    with pytest.raises(embed.EmbedError):
        embed.cache_size_from_env()


def test_t9_bad_env_fails_query_embedder(monkeypatch):
    """T9 / AC5: QueryEmbedder(cache_size=None) with a bad QUERY_CACHE_SIZE raises (no silent default)."""
    embed = _embed()
    monkeypatch.setenv("QUERY_CACHE_SIZE", "lots")
    with pytest.raises(embed.EmbedError):
        embed.QueryEmbedder(FakeDense(), FakeSparse())


# ================================================================ T10 / AC6 — stats and logs

def test_t10_stats_and_logs_without_query_text(caplog):
    """T10 / AC6: stats() counts hits/misses/size/capacity; hit and miss are logged at INFO on 'microai.embed'
    and no log record carries any part of the query text."""
    embed = _embed()
    qe, _, _ = _qe(4)
    assert qe.stats() == {"hits": 0, "misses": 0, "size": 0, "capacity": 4}
    secret_words = ["zebracorn", "quokkafrob", "xylospindle"]
    query = " ".join(secret_words)
    with caplog.at_level(logging.DEBUG):
        qe.embed(query)
        n_after_miss = len([r for r in caplog.records if r.name == "microai.embed" and r.levelno == logging.INFO])
        qe.embed("  " + query + "  ")
        qe.embed("another zebracorn")
    st = qe.stats()
    assert st == {"hits": 1, "misses": 2, "size": 2, "capacity": 4}
    info = [r for r in caplog.records if r.name == "microai.embed" and r.levelno == logging.INFO]
    assert n_after_miss >= 1
    assert len(info) >= 3                         # one per lookup at least (miss, hit, miss)
    for r in caplog.records:
        blob = r.getMessage() + " " + repr(r.args) + " " + repr({k: v for k, v in vars(r).items()
                                                                if k not in ("msg", "args")})
        for w in secret_words:
            assert w not in blob, f"query text leaked into log record: {r.name}: {r.getMessage()}"


# ================================================================ T11 / AC1, L1 — int argument matrix

@pytest.mark.parametrize("bs", [True, False, 2.0, "2", None, 0, -1, 1025])
def test_t11_batch_size_type_matrix(bs):
    """T11 / L1, L5: batch_size must be an exact int in 1..1024 -> otherwise EmbedError, backends not called."""
    embed = _embed()
    dense, sparse = FakeDense(), FakeSparse()
    with pytest.raises(embed.EmbedError):
        embed.embed_chunks([_record(0)], dense=dense, sparse=sparse, batch_size=bs)
    assert dense.doc_calls == []


@pytest.mark.parametrize("bs", [1, 1024])
def test_m3_batch_size_bounds_accepted(bs):
    """M3 / L5 (green control after build): batch_size 1 and 1024 are accepted."""
    embed = _embed()
    assert len(embed.embed_chunks([_record(0)], dense=FakeDense(), sparse=FakeSparse(), batch_size=bs)) == 1


@pytest.mark.parametrize("cs", [True, False, 2.0, "2", -1, 100_001, 10 ** 9])
def test_t11_cache_size_type_matrix(cs):
    """T11 / L1, L5: cache_size must be None or an exact int in 0..100000 -> otherwise EmbedError."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.QueryEmbedder(FakeDense(), FakeSparse(), cache_size=cs)


@pytest.mark.parametrize("cs", [0, 1, 100_000])
def test_m3_cache_size_bounds_accepted(cs):
    """M3 / L5: cache_size 0, 1 and 100000 are accepted and reported as capacity."""
    embed = _embed()
    assert embed.QueryEmbedder(FakeDense(), FakeSparse(), cache_size=cs).stats()["capacity"] == cs


# ================================================================ T12 / AC10 — import is light

def test_t12_import_does_not_load_fastembed():
    """T12 / AC10: importing ingest.embed and eval.recall does not import fastembed (models only in load_backends)."""
    code = ("import sys; import ingest.embed, eval.recall; "
            "bad = [m for m in ('fastembed', 'onnxruntime') if m in sys.modules]; "
            "assert not bad, bad; print('ok')")
    res = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr[-2000:]
    assert res.stdout.strip() == "ok"


def test_t12_constants():
    """T12 / §4: model constants match the plan."""
    embed = _embed()
    from ingest import chunk
    assert embed.DENSE_MODEL == chunk.EMBED_MODEL == "BAAI/bge-small-en-v1.5"
    assert embed.DENSE_DIM == 384
    assert embed.SPARSE_MODEL == "Qdrant/bm25"
    assert embed.MAX_RECORDS == 200_000
    assert isinstance(embed.NAMESPACE, uuid.UUID)


# ================================================================ Amendment 1 (CR-2) — O1, O2
# Plan §2 AC1/AC4 (amendment 1), §4 point_id, §10 Amendment 1. IDs A1-A8.

_A1_CONTROLS = [chr(c) for c in range(0x00, 0x20)] + ["\x7f"]
_A1_IDS = ("doc_id", "revision", "chunk_id")
_A1_POS = ("start", "middle", "end")
_A1_BASE = {"doc_id": "doc-a", "revision": "v1.0", "chunk_id": "doc-a-00007"}


def _a1_value(field: str, ch: str, pos: str) -> str:
    base = _A1_BASE[field]
    if pos == "start":
        return ch + base
    if pos == "end":
        return base + ch
    return base[:3] + ch + base[3:]


def _a1_record(**over) -> dict:
    rec = _record(7)
    rec.update({k: v for k, v in _A1_BASE.items()})
    rec.update(over)
    return rec


def _a1_write_escaped(path: Path, records) -> Path:
    """JSON-escaped lines (ensure_ascii=True): every control character is written as \\u00XX, never raw."""
    path.write_text("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in records), encoding="ascii")
    return path


def _a1_id(c: str) -> str:
    return f"U+{ord(c):04X}"


@pytest.mark.parametrize("pos", _A1_POS)
@pytest.mark.parametrize("ch", _A1_CONTROLS, ids=_a1_id)
@pytest.mark.parametrize("field", _A1_IDS)
def test_a1_load_chunks_rejects_control_chars_in_identity(tmp_path, field, ch, pos):
    """A1 / O1, AC1 (amendment 1): a control character (U+0000-U+001F, U+007F) at the start, middle or end of
    doc_id, revision or chunk_id in a JSON-escaped chunk line -> EmbedError naming file and line."""
    embed = _embed()
    good = _record(0)
    bad = _a1_record(**{field: _a1_value(field, ch, pos)})
    f = _a1_write_escaped(tmp_path / "chunks.jsonl", [good, bad])
    with pytest.raises(embed.EmbedError) as ei:
        embed.load_chunks([f])
    assert _names_file_and_line(str(ei.value), "chunks.jsonl", 2), str(ei.value)


@pytest.mark.parametrize("pos", _A1_POS)
@pytest.mark.parametrize("ch", _A1_CONTROLS, ids=_a1_id)
@pytest.mark.parametrize("field", _A1_IDS)
def test_a2_point_id_rejects_control_chars_in_identity(field, ch, pos):
    """A2 / O1, AC2 + §4 point_id (amendment 1): a control character (U+0000-U+001F, U+007F) at the start,
    middle or end of doc_id, revision or chunk_id -> EmbedError (never hashed)."""
    embed = _embed()
    rec = _a1_record(**{field: _a1_value(field, ch, pos)})
    with pytest.raises(embed.EmbedError):
        embed.point_id(rec)


@pytest.mark.parametrize("ch", _A1_CONTROLS, ids=_a1_id)
@pytest.mark.parametrize("field", _A1_IDS)
def test_a3_embed_chunks_rejects_control_chars_before_backends(field, ch):
    """A3 / O1, AC1 (amendment 1) + CR-1 b: embed_chunks is a second record entry point; a record whose
    doc_id/revision/chunk_id holds a control character (start, middle, end) -> EmbedError before any backend call."""
    embed = _embed()
    problems = []
    for pos in _A1_POS:
        dense, sparse = FakeDense(), FakeSparse()
        recs = [_record(0), _a1_record(**{field: _a1_value(field, ch, pos)})]
        try:
            embed.embed_chunks(recs, dense=dense, sparse=sparse)
            problems.append(f"{pos}: accepted")
        except embed.EmbedError:
            if dense.doc_calls or sparse.doc_calls:
                problems.append(f"{pos}: backends called before the error")
    assert not problems, problems


_A4_PAIR = ({"doc_id": "a\x1fb", "revision": "c", "chunk_id": "x"},
            {"doc_id": "a", "revision": "b\x1fc", "chunk_id": "x"})


def test_a4_x1f_collision_pair_rejected_not_hashed(tmp_path):
    """A4 / O1: the concrete \\x1f collision pair ("a\\x1fb","c","x") vs ("a","b\\x1fc","x") is rejected by
    point_id (both members) and by load_chunks (each member in its own file), never hashed to a shared id."""
    embed = _embed()
    for i, ident in enumerate(_A4_PAIR):
        rec = _a1_record(**ident)
        with pytest.raises(embed.EmbedError):
            embed.point_id(rec)
        f = _a1_write_escaped(tmp_path / f"pair{i}.jsonl", [rec])
        with pytest.raises(embed.EmbedError) as ei:
            embed.load_chunks([f])
        assert _names_file_and_line(str(ei.value), f"pair{i}.jsonl", 1), str(ei.value)
    both = [_a1_write_escaped(tmp_path / "both0.jsonl", [_a1_record(**_A4_PAIR[0])]),
            _a1_write_escaped(tmp_path / "both1.jsonl", [_a1_record(**_A4_PAIR[1])])]
    with pytest.raises(embed.EmbedError):
        embed.load_chunks(both)


# Green controls: other unicode is NOT in the amended rule (U+0080-U+009F included) and must stay accepted.
_A5_ACCEPTED = ["é", "–", "\u0085", "\u00a0", "\u0080", "\u009f", "\u2028", "\u200b", "雪", " "]


@pytest.mark.parametrize("ch", _A5_ACCEPTED, ids=_a1_id)
@pytest.mark.parametrize("field", _A1_IDS)
def test_a5_other_unicode_in_identity_accepted(tmp_path, field, ch):
    """A5 / O1 (GREEN CONTROL): characters outside U+0000-U+001F/U+007F (e.g. é, –, U+0085, U+00A0, U+0080,
    U+009F, U+2028, U+200B, space) in doc_id/revision/chunk_id are accepted by load_chunks (JSON-escaped and raw
    UTF-8 lines) and point_id (valid, deterministic UUID that differs from the id without the character)."""
    embed = _embed()
    plain_id = embed.point_id(_a1_record())
    for pos in _A1_POS:
        rec = _a1_record(**{field: _a1_value(field, ch, pos)})
        pid = embed.point_id(rec)
        assert str(uuid.UUID(pid)) == pid
        assert pid == embed.point_id(dict(rec)) and pid != plain_id
        esc = _a1_write_escaped(tmp_path / f"esc-{pos}.jsonl", [rec])
        assert embed.load_chunks([esc]) == [rec]
    if ch not in ("\u0085", "\u2028"):  # raw line-separator characters are a line-format question, not O1
        raw = tmp_path / "raw.jsonl"
        raw.write_text(json.dumps(_a1_record(**{field: _a1_value(field, ch, "middle")}), ensure_ascii=False) + "\n",
                       encoding="utf-8")
        assert embed.load_chunks([raw])[0][field] == _a1_value(field, ch, "middle")


# ---------------------------------------------------------------- O2: raw query length

_A6_PAD = [" ", "\t", "\n", "\r\n", " \t\n", "\u3000", "\u00a0"]
_A6_SHAPES = ("trailing", "leading", "inside", "around")


def _a6_query(n_total: int, pad: str, shape: str) -> str:
    core = "uart baud"
    fill = (pad * (n_total // len(pad) + 1))
    if shape == "trailing":
        q = core + fill[: n_total - len(core)]
    elif shape == "leading":
        q = fill[: n_total - len(core)] + core
    elif shape == "inside":
        q = "uart" + fill[: n_total - len(core) + 1] + "baud"
    else:
        half = (n_total - len(core)) // 2
        q = fill[:half] + core + fill[: n_total - len(core) - half]
    assert len(q) == n_total
    return q


@pytest.mark.parametrize("shape", _A6_SHAPES)
@pytest.mark.parametrize("pad", _A6_PAD, ids=lambda p: "+".join(_a1_id(c) for c in p))
def test_a6_raw_query_over_cap_raises_even_if_normalized_is_short(pad, shape):
    """A6 / O2, AC4 (amendment 1): a raw query of MAX_QUERY_CHARS + 1 characters that is mostly whitespace
    (normalized length < 20) -> EmbedError, backends not called, nothing cached."""
    embed = _embed()
    q = _a6_query(embed.MAX_QUERY_CHARS + 1, pad, shape)
    assert len(" ".join(q.split())) < 20
    qe, dense, sparse = _qe(10)
    with pytest.raises(embed.EmbedError):
        qe.embed(q)
    assert dense.query_calls == [] and sparse.query_calls == []
    assert qe.stats()["size"] == 0


def test_a6_over_cap_raw_query_not_served_from_cache():
    """A6 / O2, AC4 (amendment 1): after "uart baud" is cached, the same words padded to MAX_QUERY_CHARS + 1
    raw characters -> EmbedError (the length check comes before normalization and the cache lookup); hit
    counter unchanged."""
    embed = _embed()
    qe, dense, sparse = _qe(10)
    qe.embed("uart baud")
    before = qe.stats()
    with pytest.raises(embed.EmbedError):
        qe.embed(_a6_query(embed.MAX_QUERY_CHARS + 1, " ", "trailing"))
    assert qe.stats()["hits"] == before["hits"]
    assert len(dense.query_calls) == 1 and len(sparse.query_calls) == 1


@pytest.mark.parametrize("shape", _A6_SHAPES)
@pytest.mark.parametrize("pad", [" ", "\t\n", "\u3000"], ids=lambda p: "+".join(_a1_id(c) for c in p))
def test_a7_raw_query_exactly_at_cap_accepted(pad, shape):
    """A7 / O2, AC4 (GREEN CONTROL): a raw query of exactly MAX_QUERY_CHARS characters (mostly whitespace) is
    accepted and embedded once with its normalized text; plain "a" * MAX_QUERY_CHARS is accepted too."""
    embed = _embed()
    qe, dense, sparse = _qe(10)
    out = qe.embed(_a6_query(embed.MAX_QUERY_CHARS, pad, shape))
    assert isinstance(out, embed.QueryVectors)
    assert dense.query_calls == ["uart baud"] and sparse.query_calls == ["uart baud"]
    qe.embed("a" * embed.MAX_QUERY_CHARS)
    assert len(dense.query_calls) == 2


@pytest.mark.parametrize("kind", ["letters", "spaces", "spaces_then_word", "newlines", "words"])
def test_a8_huge_query_raises_without_backends(kind):
    """A8 / O2, AC4, L5 (amendment 1): a ~5 MB query (letters, whitespace only, whitespace then one word,
    newlines, many short words) -> EmbedError; backends never called; nothing cached."""
    embed = _embed()
    n = 5_000_000
    q = {"letters": "a" * n, "spaces": " " * n, "spaces_then_word": " " * n + "uart",
         "newlines": "\n" * n + "x", "words": "ab " * (n // 3)}[kind]
    qe, dense, sparse = _qe(10)
    with pytest.raises(embed.EmbedError):
        qe.embed(q)
    assert dense.query_calls == [] and sparse.query_calls == []
    assert qe.stats()["size"] == 0


# ================================================================ Regressions for Verify 2 observation V2-O2 (L1)
# V2-O2: `cache_size_from_env(environ)` with a non-Mapping raised AttributeError instead of EmbedError. Class rule
# (DEV_PIPELINE §5.1) + L1 (exact types on every public argument): plan §4 `environ: Mapping[str, str] | None`
# (`None` -> os.environ); anything that is not a Mapping, and a Mapping whose QUERY_CACHE_SIZE value is present but
# not a str, -> EmbedError (never AttributeError / TypeError, never a silent default).

import types as _r_types
from collections.abc import Mapping as _RMapping


class _R13GetOnly:
    """Not a Mapping, but has .get (duck-typed lookalike)."""

    def get(self, key, default=None):
        return "5"


_R13_NOT_MAPPING = {
    "list_empty": [],
    "list_pairs": [("QUERY_CACHE_SIZE", "5")],
    "tuple_pairs": (("QUERY_CACHE_SIZE", "5"),),
    "str": "QUERY_CACHE_SIZE=5",
    "str_empty": "",
    "bytes": b"QUERY_CACHE_SIZE=5",
    "int": 5,
    "int_zero": 0,
    "bool": False,
    "float": 5.0,
    "object": object(),
    "set": {"QUERY_CACHE_SIZE"},
    "get_lookalike": _R13GetOnly(),
}


@pytest.mark.parametrize("kind", sorted(_R13_NOT_MAPPING))
def test_r13_cache_size_from_env_rejects_non_mapping(kind):
    """R13 / V2-O2, L1, AC5, plan §4: `cache_size_from_env(environ=X)` with X not a Mapping (list, tuple of pairs,
    str, bytes, int, bool, float, object(), set, an object with only a .get method) -> EmbedError (was
    AttributeError for list/str/int/object). Falsy non-mappings (`[]`, `""`, `0`, `False`) must not fall back to
    os.environ either."""
    embed = _embed()
    with pytest.raises(embed.EmbedError):
        embed.cache_size_from_env(_R13_NOT_MAPPING[kind])
    with pytest.raises(embed.EmbedError):
        embed.cache_size_from_env(environ=_R13_NOT_MAPPING[kind])


@pytest.mark.parametrize("value", [5, 0, b"5", b"", None, 5.0, True, ["5"], bytearray(b"5")],
                         ids=["int", "int_zero", "bytes", "bytes_empty", "none", "float", "bool", "list",
                              "bytearray"])
def test_r14_cache_size_from_env_rejects_non_str_value(value):
    """R14 / V2-O2, L1, AC5: a Mapping whose QUERY_CACHE_SIZE value is present but not a str (int, bytes, None,
    float, bool, list, bytearray) -> EmbedError. A present None is not "unset" (no silent default 1000)."""
    embed = _embed()
    for env in ({"QUERY_CACHE_SIZE": value}, _r_types.MappingProxyType({"QUERY_CACHE_SIZE": value})):
        with pytest.raises(embed.EmbedError):
            embed.cache_size_from_env(env)


class _R15Mapping(_RMapping):
    """A real (non-dict) Mapping."""

    def __init__(self, data):
        self._d = dict(data)

    def __getitem__(self, key):
        return self._d[key]

    def __iter__(self):
        return iter(self._d)

    def __len__(self):
        return len(self._d)


@pytest.mark.parametrize("wrap", ["dict", "mappingproxy", "abc_mapping"])
def test_r15_cache_size_from_env_accepts_real_mappings(wrap, monkeypatch):
    """R15 / V2-O2 (GREEN CONTROL): real Mappings keep working (dict, MappingProxyType, a collections.abc.Mapping
    subclass): "42" -> 42, " 7 " -> 7, key absent -> 1000, empty mapping -> 1000; bad text still raises; and
    `environ=None` (also the default) still reads os.environ."""
    embed = _embed()
    make = {"dict": dict, "mappingproxy": lambda d: _r_types.MappingProxyType(dict(d)), "abc_mapping": _R15Mapping}[wrap]
    assert embed.cache_size_from_env(make({"QUERY_CACHE_SIZE": "42"})) == 42
    assert embed.cache_size_from_env(make({"QUERY_CACHE_SIZE": " 7 "})) == 7
    assert embed.cache_size_from_env(make({"OTHER": "5"})) == 1000
    assert embed.cache_size_from_env(make({})) == 1000
    with pytest.raises(embed.EmbedError):
        embed.cache_size_from_env(make({"QUERY_CACHE_SIZE": "4 2"}))
    monkeypatch.setenv("QUERY_CACHE_SIZE", "17")
    assert embed.cache_size_from_env(None) == 17
    assert embed.cache_size_from_env(environ=None) == 17
    assert embed.cache_size_from_env() == 17
    monkeypatch.delenv("QUERY_CACHE_SIZE")
    assert embed.cache_size_from_env(None) == 1000
