"""Step 6 phase A unit tests for eval/recall.py (plan docs/plans/2026-12-18-embeddings, T13-T16 and M-rows).

Contract source: plan §2 AC7/AC8, §3 L1/L6, §4 (`load_golden`, `search`, `rrf`, `is_hit`, `recall_at_k`).
Corpus = hand-made `EmbeddedChunk`s (384-dim one-hot-ish dense vectors, tiny sparse vectors); query vectors come
from FAKE query backends behind a real `QueryEmbedder`. Expected values are hand-computed in the comments.
BM25 scoring (plan §4): score = Σ idf(term) · doc_weight(term), idf = ln(1 + (N − df + 0.5)/(df + 0.5)) over the
part-filtered corpus. RRF: score = Σ 1/(k + rank), k = 60.
`ingest.embed` / `eval.recall` are imported INSIDE tests (Appendix B): on Base the tests fail with ImportError.
The `samples` tests read the git-ignored data/parsed/ files (run with `python -m pytest -m samples`).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from ingest.chunk import Chunk

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "eval" / "golden_retrieval.jsonl"
DIM = 384
ESP_PART, ESP_DOC = "ESP32-S3", "esp32s3-trm"
NXP_PART, NXP_DOC = "LPC55S69", "lpc55s6x-um"
SAMPLES = {ESP_DOC: ROOT / "data" / "parsed" / "esp32s3-trm__p935-960.json",
           NXP_DOC: ROOT / "data" / "parsed" / "lpc55s6x-um__p630-650.json"}


def _mods():
    from ingest import embed  # inside: new modules on Base (Appendix B)
    from eval import recall
    return embed, recall


# ---------------------------------------------------------------- helpers

def _rec(cid: str, *, part="P", doc="doc-p", page=1, page_end=None, reg=None) -> dict:
    return Chunk(chunk_id=cid, doc_id=doc, vendor="acme", part=part, doc_type="reference_manual", revision="r1",
                 page_start=page, page_end=page if page_end is None else page_end, section_path=("S",),
                 chunk_type="register" if reg else "text", text=f"text {cid}", embed_text=f"S\ntext {cid}",
                 n_tokens=4, oversize=False, table_id=None, register_name=reg,
                 register_address="0x0000" if reg else None, source_sha256="0" * 64,
                 parser_version="t").to_dict()


def _unit(coeffs) -> tuple:
    """384-dim unit vector with the given leading coefficients."""
    v = list(coeffs) + [0.0] * (DIM - len(coeffs))
    n = math.sqrt(sum(x * x for x in v))
    return tuple(float(x / n) for x in v)


def _ec(embed, cid, *, dense, sparse, **kw):
    rec = _rec(cid, **kw)
    sv = embed.SparseVector.from_pairs(list(sparse), [float(v) for v in sparse.values()])
    return embed.EmbeddedChunk(point_id=embed.point_id(rec), record=rec, dense=tuple(dense), sparse=sv)


def _qv(embed, dense, sparse: dict):
    return embed.QueryVectors(dense=tuple(dense),
                              sparse=embed.SparseVector.from_pairs(list(sparse), [float(v) for v in sparse.values()]))


def _ids(results):
    return [r.record["chunk_id"] for r in results]


class MapDense:
    def __init__(self, table):
        self.table = table

    def embed_documents(self, texts):
        raise AssertionError("documents are not embedded during recall")

    def embed_query(self, text):
        return list(self.table[text])


class MapSparse:
    def __init__(self, table):
        self.table = table

    def embed_documents(self, texts):
        raise AssertionError("documents are not embedded during recall")

    def embed_query(self, text):
        idx = list(self.table[text])
        return idx, [1.0] * len(idx)


# ================================================================ T13 / AC7 — rrf

def test_t13_rrf_hand_computed_order():
    """T13 / AC7: RRF k=60.
    [[a,b,c],[b,c,a]]: a = 1/61+1/63, b = 1/62+1/61, c = 1/63+1/62 -> b, a, c.
    [[x,y],[y,z]]: y = 1/62+1/61, x = 1/61, z = 1/62 -> y, x, z (ids in only one list still count)."""
    _, recall = _mods()
    assert recall.rrf([["a", "b", "c"], ["b", "c", "a"]]) == ["b", "a", "c"]
    assert recall.rrf([["x", "y"], ["y", "z"]]) == ["y", "x", "z"]
    assert recall.rrf([["x", "y"], ["y", "z"]], k=60) == ["y", "x", "z"]
    assert recall.rrf([["solo", "two"]]) == ["solo", "two"]
    assert recall.rrf([[], []]) == []


def test_t13_rrf_k_changes_fusion():
    """T13 / AC7: k matters. [[a,b,c,d,e],[e,x,y,z,b]] — b ranks (2,5), a (1,-), e (5,1).
    k=1: b = 1/3+1/6 = .5, a = 1/2 = .5, e = 1/6+1/2 = .667 -> e first.
    k=60: e = 1/65+1/61 = .03178, b = 1/62+1/65 = .03151, a = 1/61 = .01639 -> e, b, ... a after b."""
    _, recall = _mods()
    out60 = recall.rrf([["a", "b", "c", "d", "e"], ["e", "x", "y", "z", "b"]], k=60)
    assert out60[:2] == ["e", "b"]
    assert out60.index("b") < out60.index("a")
    assert sorted(out60) == sorted({"a", "b", "c", "d", "e", "x", "y", "z"})
    out1 = recall.rrf([["a", "b", "c", "d", "e"], ["e", "x", "y", "z", "b"]], k=1)
    assert out1[0] == "e"


def test_t13_rrf_deterministic_ties():
    """T13 / AC7: tied scores give the same order on every call."""
    _, recall = _mods()
    runs = {tuple(recall.rrf([["a", "b"], ["b", "a"]])) for _ in range(20)}
    assert len(runs) == 1 and set(next(iter(runs))) == {"a", "b"}


@pytest.mark.parametrize("k", [True, 60.0, "60", None, 0, -1])
def test_m11_rrf_k_type_matrix(k):
    """M11 / L1: rrf k must be an exact positive int -> otherwise EmbedError."""
    embed, recall = _mods()
    with pytest.raises(embed.EmbedError):
        recall.rrf([["a"]], k=k)


@pytest.mark.parametrize("rankings", [None, "ab", [["a"], "ab"], [["a", 1]], [[None]]])
def test_m11_rrf_bad_rankings(rankings):
    """M11 / L6: rankings must be sequences of str ids (a bare str is not a ranking) -> EmbedError."""
    embed, recall = _mods()
    with pytest.raises(embed.EmbedError):
        recall.rrf(rankings)


# ================================================================ T13 / AC7 — search

def _toy_corpus(embed):
    """d1..d4 in part P (pages 1..4), dense one-hot e1..e4; sparse: every doc has terms 7, 8, 10 with weights
    term 7: d1=4 d2=3 d3=2 d4=1 · term 8: d1=1 d2=2 d3=3 d4=4 · term 10: d1=4 d2=1 d3=3 d4=2.
    o1..o2 in part OTHER: dense equal to the query directions (would win if not filtered)."""
    one_hot = {1: (1, 0, 0, 0), 2: (0, 1, 0, 0), 3: (0, 0, 1, 0), 4: (0, 0, 0, 1)}
    w7 = {1: 4, 2: 3, 3: 2, 4: 1}
    w8 = {1: 1, 2: 2, 3: 3, 4: 4}
    w10 = {1: 4, 2: 1, 3: 3, 4: 2}
    docs = [_ec(embed, f"d{i}", dense=_unit(one_hot[i]), sparse={7: w7[i], 8: w8[i], 10: w10[i]}, page=i)
            for i in (1, 2, 3, 4)]
    others = [_ec(embed, "o1", dense=_unit((4, 3, 2, 1)), sparse={7: 50, 8: 50, 10: 50}, part="OTHER",
                  doc="doc-o", page=1),
              _ec(embed, "o2", dense=_unit((1, 2, 3, 4)), sparse={7: 60, 8: 60, 10: 60}, part="OTHER",
                  doc="doc-o", page=2)]
    return docs + others


def test_t13_search_dense_ranks_nearest_and_filters_part():
    """T13 / AC7: dense ranks by dot product; chunks of other parts never appear."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((3, 4, 2, 1)), {7: 1})
    out = recall.search(q, corpus, part="P", mode="dense", top_k=4)
    assert _ids(out) == ["d2", "d1", "d3", "d4"]
    assert all(isinstance(r, embed.EmbeddedChunk) for r in out)
    out = recall.search(q, corpus, part="OTHER", mode="dense", top_k=10)
    assert sorted(_ids(out)) == ["o1", "o2"]
    assert recall.search(q, corpus, part="NOPE", mode="dense", top_k=3) == []


def test_t13_search_top_k_limits():
    """T13 / AC7: exactly top_k results when enough candidates; never more."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((4, 3, 2, 1)), {8: 1})
    for mode in ("dense", "hybrid"):
        out = recall.search(q, corpus, part="P", mode=mode, top_k=3)
        assert len(out) == 3 and len(set(_ids(out))) == 3
        assert all(r.record["part"] == "P" for r in out)
    out = recall.search(q, corpus, part="P", mode="sparse", top_k=3)
    assert len(out) <= 3 and len(set(_ids(out))) == len(out)
    assert all(r.record["part"] == "P" for r in out)
    assert len(recall.search(q, corpus, part="P", mode="dense", top_k=1)) == 1


def test_t13_sparse_uses_idf():
    """T13 / AC7: BM25 with IDF: a rare term beats a heavier but common term.
    Part P: A {1: 2.0}, B {2: 1.0}, C {1: 1.0}, D {1: 1.0}; N = 4; query terms {1, 2}.
    idf(1) = ln(1 + 1.5/3.5) = 0.357 -> A = 0.714, C = D = 0.357; idf(2) = ln(1 + 3.5/1.5) = 1.204 -> B = 1.204.
    Without IDF A (2.0) would beat B (1.0)."""
    embed, recall = _mods()
    corpus = [_ec(embed, "A", dense=_unit((1,)), sparse={1: 2.0}),
              _ec(embed, "B", dense=_unit((1,)), sparse={2: 1.0}),
              _ec(embed, "C", dense=_unit((1,)), sparse={1: 1.0}),
              _ec(embed, "D", dense=_unit((1,)), sparse={1: 1.0})]
    q = _qv(embed, _unit((1,)), {1: 1, 2: 1})
    out = recall.search(q, corpus, part="P", mode="sparse", top_k=2)
    assert _ids(out) == ["B", "A"]


def test_t13_sparse_idf_over_part_filtered_corpus():
    """T13 / AC7: IDF is computed over the PART-filtered corpus.
    Same P docs as above plus 20 OTHER-part docs holding term 2. Over P only: B (1.204) > A (0.714).
    Over all 24 docs: idf(1) = ln(1 + 21.5/3.5) = 1.966 -> A = 3.93; idf(2) = ln(1 + 3.5/21.5) = 0.151 -> B = 0.151."""
    embed, recall = _mods()
    corpus = [_ec(embed, "A", dense=_unit((1,)), sparse={1: 2.0}),
              _ec(embed, "B", dense=_unit((1,)), sparse={2: 1.0}),
              _ec(embed, "C", dense=_unit((1,)), sparse={1: 1.0}),
              _ec(embed, "D", dense=_unit((1,)), sparse={1: 1.0})]
    corpus += [_ec(embed, f"x{i}", dense=_unit((1,)), sparse={2: 1.0}, part="OTHER", doc="doc-o", page=i + 1)
               for i in range(20)]
    q = _qv(embed, _unit((1,)), {1: 1, 2: 1})
    assert _ids(recall.search(q, corpus, part="P", mode="sparse", top_k=1)) == ["B"]


def test_t13_sparse_doc_weight_matters():
    """T13 / AC7: with equal IDF (every doc holds term 7) the doc weight orders the result: d1(4) d2(3) d3(2) d4(1)."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((1,)), {7: 1})
    assert _ids(recall.search(q, corpus, part="P", mode="sparse", top_k=4)) == ["d1", "d2", "d3", "d4"]
    q = _qv(embed, _unit((1,)), {10: 1})
    assert _ids(recall.search(q, corpus, part="P", mode="sparse", top_k=4)) == ["d1", "d3", "d4", "d2"]


def test_t13_hybrid_is_rrf_fusion():
    """T13 / AC7: hybrid = RRF of the dense and sparse rankings (k = 60).
    dense (3,4,2,1): d2, d1, d3, d4 · sparse {10}: d1, d3, d4, d2.
    d1 = 1/62 + 1/61 = .032522 · d2 = 1/61 + 1/64 = .032018 · d3 = 1/63 + 1/62 = .032002 · d4 = 1/64 + 1/63 = .031498
    -> d1, d2, d3, d4 (dense alone would put d2 first, sparse alone d1 then d3)."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((3, 4, 2, 1)), {10: 1})
    assert _ids(recall.search(q, corpus, part="P", mode="hybrid", top_k=4)) == ["d1", "d2", "d3", "d4"]


def test_t13_search_deterministic():
    """T13 / AC7: identical calls give identical results (ties included)."""
    embed, recall = _mods()
    corpus = [_ec(embed, f"t{i}", dense=_unit((1,)), sparse={3: 1.0}, page=i + 1) for i in range(6)]
    q = _qv(embed, _unit((1,)), {3: 1})
    for mode in ("dense", "sparse", "hybrid"):
        runs = {tuple(_ids(recall.search(q, corpus, part="P", mode=mode, top_k=3))) for _ in range(5)}
        assert len(runs) == 1


@pytest.mark.parametrize("kw", [dict(mode="bm25"), dict(mode="Dense"), dict(mode=None), dict(top_k=0),
                                dict(top_k=101), dict(top_k=True), dict(top_k=5.0), dict(top_k="5"),
                                dict(top_k=None), dict(part=None), dict(part=5)])
def test_t11_search_argument_matrix(kw):
    """T11 / L1, L5: mode in dense|sparse|hybrid; top_k exact int in 1..100; part a str -> otherwise EmbedError."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((1,)), {7: 1})
    args = dict(part="P", mode="dense", top_k=5)
    args.update(kw)
    with pytest.raises(embed.EmbedError):
        recall.search(q, corpus, **args)


@pytest.mark.parametrize("top_k", [1, 100])
def test_m3_search_top_k_bounds_accepted(top_k):
    """M3 / L5: top_k 1 and 100 are accepted."""
    embed, recall = _mods()
    corpus = _toy_corpus(embed)
    q = _qv(embed, _unit((1,)), {7: 1})
    assert 1 <= len(recall.search(q, corpus, part="P", mode="dense", top_k=top_k)) <= min(top_k, 4)


# ================================================================ T14 / AC7 — is_hit and recall_at_k

def test_t14_is_hit_rules():
    """T14 / AC7: hit when any result has the expected doc_id and page_start <= page <= page_end (inclusive), and
    the expected register_name when given."""
    embed, recall = _mods()
    span = _ec(embed, "s", dense=_unit((1,)), sparse={1: 1.0}, doc="doc-x", page=10, page_end=12)
    reg = _ec(embed, "r", dense=_unit((1,)), sparse={1: 1.0}, doc="doc-x", page=20, reg="FOO_REG")
    assert recall.is_hit({"doc_id": "doc-x", "page": 10}, [span]) is True
    assert recall.is_hit({"doc_id": "doc-x", "page": 12}, [span]) is True
    assert recall.is_hit({"doc_id": "doc-x", "page": 11}, [span]) is True
    assert recall.is_hit({"doc_id": "doc-x", "page": 9}, [span]) is False
    assert recall.is_hit({"doc_id": "doc-x", "page": 13}, [span]) is False
    assert recall.is_hit({"doc_id": "doc-y", "page": 10}, [span]) is False
    assert recall.is_hit({"doc_id": "doc-x", "page": 20, "register_name": "FOO_REG"}, [span, reg]) is True
    assert recall.is_hit({"doc_id": "doc-x", "page": 20, "register_name": "BAR_REG"}, [span, reg]) is False
    assert recall.is_hit({"doc_id": "doc-x", "page": 11, "register_name": "FOO_REG"}, [span, reg]) is False
    assert recall.is_hit({"doc_id": "doc-x", "page": 20, "register_name": "foo_reg"}, [reg]) is False
    assert recall.is_hit({"doc_id": "doc-x", "page": 10}, []) is False


def _toy_golden():
    return [
        {"id": "q1", "question": "Q one", "part": "P", "expect": {"doc_id": "doc-p", "page": 1}},
        {"id": "q2", "question": "Q two", "part": "P", "expect": {"doc_id": "doc-p", "page": 2}},
        {"id": "q2b", "question": "Q two again", "part": "P", "expect": {"doc_id": "doc-p", "page": 2}},
        {"id": "q3", "question": "Q three", "part": "P", "expect": {"doc_id": "doc-p", "page": 4}},
        {"id": "q5", "question": "Q five", "part": "P", "expect": {"doc_id": "doc-p", "page": 2}},
    ]


def test_t14_recall_at_k_hand_computed():
    """T14 / AC7: recall_at_k on the toy corpus with k=1 (rankings over d1..d4; d_i is on page i):
    q1  dense (4,3,2,1) -> d1 ✓ · sparse {7}  -> d1 ✓ · hybrid d1 ✓
    q2  dense (3,4,2,1) -> d2 ✓ · sparse {8}  -> d4 ✗ · hybrid: d2 1/61+1/63=.032266 > d4 1/64+1/61=.032018 -> d2 ✓
    q2b same vectors as q2                          ✓ / ✗ / ✓
    q3  (expects d4) dense (3,4,2,1) -> d2 ✗ · sparse {8} -> d4 ✓ · hybrid d2 ✗ (same rankings as q2)
    q5  (expects d2) dense (3,4,2,1) -> d2 ✓ · sparse {10} -> d1 ✗ · hybrid d1 .032522 > d2 .032018 ✗
    dense 4/5 = 0.8 · sparse 2/5 = 0.4 · hybrid 3/5 = 0.6. The OTHER-part chunks (o1, o2) must be filtered out."""
    embed, recall = _mods()
    dense = MapDense({"Q one": _unit((4, 3, 2, 1)), "Q two": _unit((3, 4, 2, 1)),
                      "Q two again": _unit((3, 4, 2, 1)), "Q three": _unit((3, 4, 2, 1)),
                      "Q five": _unit((3, 4, 2, 1))})
    sparse = MapSparse({"Q one": [7], "Q two": [8], "Q two again": [8], "Q three": [8], "Q five": [10]})
    qe = embed.QueryEmbedder(dense, sparse, cache_size=0)
    out = recall.recall_at_k(_toy_golden(), _toy_corpus(embed), qe, k=1)
    assert set(out) == {"dense", "sparse", "hybrid"}
    assert out["dense"] == pytest.approx(0.8)
    assert out["sparse"] == pytest.approx(0.4)
    assert out["hybrid"] == pytest.approx(0.6)


def test_t14_recall_at_k_larger_k():
    """T14 / AC7: with k=4 every question finds its page in every mode (all 4 P docs are returned) -> 1.0."""
    embed, recall = _mods()
    dense = MapDense({g["question"]: _unit((4, 3, 2, 1)) for g in _toy_golden()})
    sparse = MapSparse({g["question"]: [7] for g in _toy_golden()})
    qe = embed.QueryEmbedder(dense, sparse, cache_size=0)
    out = recall.recall_at_k(_toy_golden(), _toy_corpus(embed), qe, k=4)
    assert out["dense"] == pytest.approx(1.0) and out["hybrid"] == pytest.approx(1.0)


@pytest.mark.parametrize("k", [0, True, 5.0, "5", None, 101])
def test_m12_recall_at_k_k_matrix(k):
    """M12 / L1, L5: recall_at_k k must be an exact int in 1..100 -> otherwise EmbedError."""
    embed, recall = _mods()
    qe = embed.QueryEmbedder(MapDense({}), MapSparse({}), cache_size=0)
    with pytest.raises(embed.EmbedError):
        recall.recall_at_k(_toy_golden(), _toy_corpus(embed), qe, k=k)


# ================================================================ T15 / AC7, L6 — load_golden validation

def _good_golden_rows():
    return [{"id": "g1", "question": "What does FOO do?", "part": "P", "expect": {"doc_id": "doc-p", "page": 3}},
            {"id": "g2", "question": "FOO_REG reset value?", "part": "P",
             "expect": {"doc_id": "doc-p", "page": 4, "register_name": "FOO_REG"}}]


def _write_rows(path: Path, rows) -> Path:
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows), encoding="utf-8")
    return path


def test_t15_load_golden_valid(tmp_path):
    """T15 / AC7: a valid golden file loads unchanged, in order."""
    _, recall = _mods()
    rows = _good_golden_rows()
    assert recall.load_golden(_write_rows(tmp_path / "g.jsonl", rows)) == rows
    assert recall.load_golden(str(tmp_path / "g.jsonl")) == rows


def _bad_golden():
    g = _good_golden_rows()[0]
    e = g["expect"]
    return {
        "missing_id": {k: v for k, v in g.items() if k != "id"},
        "missing_expect": {k: v for k, v in g.items() if k != "expect"},
        "extra_key": dict(g, answer="x"),
        "page_bool": dict(g, expect=dict(e, page=True)),
        "page_str": dict(g, expect=dict(e, page="3")),
        "page_float": dict(g, expect=dict(e, page=3.0)),
        "page_zero": dict(g, expect=dict(e, page=0)),
        "page_none": dict(g, expect=dict(e, page=None)),
        "unknown_expect_key": dict(g, expect=dict(e, section="x")),
        "missing_doc_id": dict(g, expect={"page": 3}),
        "doc_id_int": dict(g, expect=dict(e, doc_id=5)),
        "register_name_int": dict(g, expect=dict(e, register_name=5)),
        "register_name_empty": dict(g, expect=dict(e, register_name="")),
        "expect_not_dict": dict(g, expect=[e]),
        "question_empty": dict(g, question="  "),
        "question_int": dict(g, question=3),
        "part_none": dict(g, part=None),
        "id_int": dict(g, id=1),
        "not_object": "[1, 2]",
        "invalid_json": '{"id": "g9",',
        "blank_line": "",
    }


@pytest.mark.parametrize("kind", sorted(_bad_golden()))
def test_t15_load_golden_bad_record(tmp_path, kind):
    """T15 / AC7, L6: missing/extra keys, bad page type, unknown expect key, bad types, blank line, invalid JSON
    -> EmbedError."""
    embed, recall = _mods()
    rows = _good_golden_rows() + [_bad_golden()[kind]]
    with pytest.raises(embed.EmbedError):
        recall.load_golden(_write_rows(tmp_path / "g.jsonl", rows))


def test_t15_load_golden_duplicate_id(tmp_path):
    """T15 / AC7: duplicate question id -> EmbedError."""
    embed, recall = _mods()
    rows = _good_golden_rows()
    rows.append(dict(rows[0], question="different words"))
    with pytest.raises(embed.EmbedError):
        recall.load_golden(_write_rows(tmp_path / "g.jsonl", rows))


def test_t15_load_golden_missing_or_empty(tmp_path):
    """T15 / AC7: a missing file or an empty file -> EmbedError."""
    embed, recall = _mods()
    with pytest.raises(embed.EmbedError):
        recall.load_golden(tmp_path / "missing.jsonl")
    (tmp_path / "empty.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(embed.EmbedError):
        recall.load_golden(tmp_path / "empty.jsonl")


# ================================================================ T16 / AC8 — the committed golden file

def _golden():
    _, recall = _mods()
    return recall.load_golden(GOLDEN)


def test_t16_golden_file_shape():
    """T16 / AC8: 20 records, 10 per chip with the registry doc_id/part, pages inside 935-960 / 630-650,
    >= 6 asking by register name (register_name set), unique ids, questions reasonably short."""
    rows = _golden()
    assert len(rows) == 20
    esp = [r for r in rows if r["part"] == ESP_PART]
    nxp = [r for r in rows if r["part"] == NXP_PART]
    assert len(esp) == 10 and len(nxp) == 10
    assert all(r["expect"]["doc_id"] == ESP_DOC and 935 <= r["expect"]["page"] <= 960 for r in esp)
    assert all(r["expect"]["doc_id"] == NXP_DOC and 630 <= r["expect"]["page"] <= 650 for r in nxp)
    with_reg = [r for r in rows if r["expect"].get("register_name")]
    assert len(with_reg) >= 6
    for r in with_reg:                                         # asks BY register name
        assert r["expect"]["register_name"] in r["question"], r["id"]
    assert len({r["id"] for r in rows}) == 20
    assert len({r["question"] for r in rows}) == 20
    assert all(5 <= len(r["question"].split()) <= 40 for r in rows)


def test_t16_golden_matches_registry():
    """T16 / AC8: doc_id and part values are the ones in data/sources.yaml."""
    import yaml
    _golden()                                                   # Base: ImportError (eval.recall missing)
    docs = {d["id"]: d for d in yaml.safe_load((ROOT / "data" / "sources.yaml").read_text(encoding="utf-8"))["documents"]}
    assert docs[ESP_DOC]["part"] == ESP_PART and docs[NXP_DOC]["part"] == NXP_PART


def _sample(doc_id: str) -> dict:
    path = SAMPLES[doc_id]
    if not path.is_file():
        pytest.fail(f"sample file missing: {path} (create it with python -m ingest.parse, step 3)")
    return json.loads(path.read_text(encoding="utf-8"))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+", text.lower())


@pytest.mark.samples
def test_t16_no_copied_vendor_sentences():
    """T16 / AC8 (samples): no question shares an 8-word run with the parsed sample text (texts + table cells)."""
    rows = _golden()
    grams: set = set()
    for doc_id in SAMPLES:
        doc = _sample(doc_id)["document"]
        chunks = [t.get("text", "") for t in doc["texts"]]
        chunks += [c.get("text", "") for t in doc["tables"] for c in t.get("data", {}).get("table_cells", [])]
        words = _words(" ".join(chunks))
        grams |= {tuple(words[i:i + 8]) for i in range(len(words) - 7)}
    for r in rows:
        w = _words(r["question"])
        copied = [" ".join(w[i:i + 8]) for i in range(len(w) - 7) if tuple(w[i:i + 8]) in grams]
        assert not copied, f"{r['id']} copies vendor text: {copied}"


@pytest.mark.samples
def test_m13_golden_targets_exist_in_samples():
    """M13 / AC8 (samples): each expectation is reachable: the sample's source block has the expected doc_id/part,
    and chunking the sample (fake word counter, default budget) yields a chunk of that doc covering the page — with
    that register_name when one is given."""
    from ingest import chunk
    rows = _golden()
    by_doc = {}
    for doc_id in SAMPLES:
        wrapper = _sample(doc_id)
        assert wrapper["source"]["id"] == doc_id
        by_doc[doc_id] = (wrapper["source"]["part"], chunk.chunk_document(wrapper, lambda t: len(t.split())))
    for r in rows:
        e = r["expect"]
        part, chunks = by_doc[e["doc_id"]]
        assert r["part"] == part, r["id"]
        ok = [c for c in chunks if c.page_start <= e["page"] <= c.page_end
              and (e.get("register_name") is None or c.register_name == e["register_name"])]
        assert ok, f"{r['id']}: no chunk of {e} in the sample"


# ================================================================ Regressions for Verify 1 defects D1, D2
# Class rule (DEV_PIPELINE §5.1): every entry path that takes corpus items or query vectors (`search` in every mode,
# `is_hit`, `evaluate`, `recall_at_k`), every variant of the defect class, bad item at every position.

import dataclasses
import random
import types

import numpy as np

_MODES = ("dense", "sparse", "hybrid")
_BIG = 1e200


def _raw_dense(*lead, fill=0.0) -> tuple:
    """384 raw floats (not normalised): the given leading values, then `fill`."""
    return tuple(float(x) for x in lead) + (float(fill),) * (DIM - len(lead))


def _raw_ec(embed, cid, *, dense, sparse, **kw):
    rec = _rec(cid, **kw)
    return embed.EmbeddedChunk(point_id=embed.point_id(rec), record=rec, dense=dense,
                               sparse=embed.SparseVector.from_pairs(list(sparse), list(sparse.values())))


def _raw_qv(embed, dense, sparse: dict):
    return embed.QueryVectors(dense=dense,
                              sparse=embed.SparseVector.from_pairs(list(sparse), list(sparse.values())))


# ---------------------------------------------------------------- D1: non-finite scores

# Every vector below holds only FINITE floats (it would pass embed_chunks / QueryEmbedder validation);
# the dot product or the BM25 sum overflows. Hand-computed scores in the comments.
_DENSE_OVERFLOW = {
    # q (1e200, 1e200) · d (1e200, -1e200) = inf + (-inf) = NaN
    "nan": (_raw_dense(_BIG, _BIG), _raw_dense(_BIG, -_BIG)),
    # q (1e200, 1e200) · d (1e200, 1e200) = +inf
    "pos_inf": (_raw_dense(_BIG, _BIG), _raw_dense(_BIG, _BIG)),
    # q (1e200, 1e200) · d (-1e200, -1e200) = -inf
    "neg_inf": (_raw_dense(_BIG, _BIG), _raw_dense(-_BIG, -_BIG)),
    # unit query (1/sqrt(384) each) · d (1e308 x 384) = 384 * 1e308 / 19.6 = 1.96e309 -> +inf (only the doc is big)
    "unit_query_sum": (_unit((1.0,) * DIM), _raw_dense(fill=1e308)),
}

# Sparse: corpus part P = the overflowing chunk "z" + d1..d4 of _toy_corpus (terms 7, 8, 10 only), N = 5,
# terms 20/21 only in "z": df = 1, idf = ln(1 + 4.5/1.5) = ln 4 = 1.386 (finite, > 0).
_SPARSE_OVERFLOW = {
    # 1.386 * 1e300 * 1e300 = +inf
    "product_inf": ({20: 1e300}, {20: 1e300}),
    # each term 1.386 * 1.0 * 1.7e308 = 2.36e308 -> +inf; also the sum
    "sum_inf": ({20: 1.0, 21: 1.0}, {20: 1.7e308, 21: 1.7e308}),
    # 1.386 * 1e300 * 1e300 + 1.386 * 1e300 * (-1e300) = inf + (-inf) = NaN
    "nan": ({20: 1e300, 21: 1e300}, {20: 1e300, 21: -1e300}),
    # 1.386 * 1e300 * (-1e300) = -inf
    "neg_inf": ({20: 1e300}, {20: -1e300}),
}


def _overflow_corpus(embed, bad, *, single: bool, bad_first: bool):
    if single:
        return [bad]
    others = [c for c in _toy_corpus(embed)]
    return [bad] + others if bad_first else others + [bad]


@pytest.mark.parametrize("layout", ["single", "bad_first", "bad_last"])
@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("kind", sorted(_DENSE_OVERFLOW))
def test_r1_dense_overflow_raises(kind, mode, layout):
    """R1 / D1, AC7, §3 rule 12: a dense score that is not finite (NaN, +inf, -inf from finite vectors whose dot
    product overflows) makes `search` raise EmbedError in dense and hybrid mode; it never returns an order."""
    embed, recall = _mods()
    q_dense, d_dense = _DENSE_OVERFLOW[kind]
    bad = _raw_ec(embed, "z", dense=d_dense, sparse={7: 1.0}, page=9)
    corpus = _overflow_corpus(embed, bad, single=layout == "single", bad_first=layout == "bad_first")
    q = _raw_qv(embed, q_dense, {7: 1.0})
    with pytest.raises(embed.EmbedError):
        recall.search(q, corpus, part="P", mode=mode, top_k=3)


@pytest.mark.parametrize("layout", ["single", "bad_first", "bad_last"])
@pytest.mark.parametrize("mode", ["sparse", "hybrid"])
@pytest.mark.parametrize("kind", sorted(_SPARSE_OVERFLOW))
def test_r2_sparse_overflow_raises(kind, mode, layout):
    """R2 / D1, AC7, §3 rule 12: a BM25 score that is not finite (NaN, +inf, -inf from finite sparse weights whose
    product or sum overflows) makes `search` raise EmbedError in sparse and hybrid mode; it never returns an order.
    Dense vectors are ordinary unit vectors here, so only the sparse score is bad."""
    embed, recall = _mods()
    q_sparse, d_sparse = _SPARSE_OVERFLOW[kind]
    if layout == "single":
        # N = 2 (z + one chunk without terms 20/21): df = 1, idf = ln(1 + 1.5/1.5) = ln 2 > 0
        corpus = [_raw_ec(embed, "z", dense=_unit((1,)), sparse=d_sparse, page=9),
                  _raw_ec(embed, "y", dense=_unit((0, 1)), sparse={7: 1.0}, page=8)]
    else:
        bad = _raw_ec(embed, "z", dense=_unit((1,)), sparse=d_sparse, page=9)
        corpus = _overflow_corpus(embed, bad, single=False, bad_first=layout == "bad_first")
    q = _raw_qv(embed, _unit((1,)), q_sparse)
    with pytest.raises(embed.EmbedError):
        recall.search(q, corpus, part="P", mode=mode, top_k=3)


class _ScaledDense:
    """Fake dense backend: every query maps to the same finite (possibly huge) vector."""

    def __init__(self, vec):
        self.vec = list(vec)

    def embed_documents(self, texts):
        raise AssertionError("documents are not embedded during recall")

    def embed_query(self, text):
        return list(self.vec)


class _FixedSparse:
    def __init__(self, pairs: dict):
        self.pairs = pairs

    def embed_documents(self, texts):
        raise AssertionError("documents are not embedded during recall")

    def embed_query(self, text):
        return list(self.pairs), list(self.pairs.values())


def _overflow_eval_case(embed, which):
    """(corpus, embedder) where one chunk of part P makes the `which` score overflow for every golden question."""
    if which == "dense":
        q_dense, d_dense = _DENSE_OVERFLOW["nan"]
        bad = _raw_ec(embed, "z", dense=d_dense, sparse={7: 1.0}, page=9)
        qe = embed.QueryEmbedder(_ScaledDense(q_dense), _FixedSparse({7: 1.0}), cache_size=0)
    else:
        q_sparse, d_sparse = _SPARSE_OVERFLOW["product_inf"]
        bad = _raw_ec(embed, "z", dense=_unit((1,)), sparse=d_sparse, page=9)
        qe = embed.QueryEmbedder(_ScaledDense(_unit((1,))), _FixedSparse(q_sparse), cache_size=0)
    return _toy_corpus(embed) + [bad], qe


@pytest.mark.parametrize("entry", ["evaluate", "recall_at_k"])
@pytest.mark.parametrize("which", ["dense", "sparse"])
def test_r3_overflow_raises_through_evaluate_and_recall(which, entry):
    """R3 / D1, AC7: the same non-finite scores reached through `evaluate` and `recall_at_k` (query vectors from a
    real QueryEmbedder over fake backends that return finite values) raise EmbedError, never a recall number."""
    embed, recall = _mods()
    corpus, qe = _overflow_eval_case(embed, which)
    with pytest.raises(embed.EmbedError):
        getattr(recall, entry)(_toy_golden(), corpus, qe, k=3)


def _tie_corpus(embed):
    """Finite inputs with many exact ties in every mode (GREEN CONTROL for D1's determinism half).
    Part P: a1..a3 identical (dense e1, sparse {7: 2}), b1..b2 identical (dense e1+e2 normalised, sparse {7: 2, 8: 1}),
    two chunks both named "dup" in different docs (different point ids, identical vectors), n1/n2 with no query term
    (absent from the sparse ranking), c1 with a 1-ulp smaller dense score than a1. Part OTHER: 3 chunks that would
    tie with everything."""
    e1 = _unit((1,))
    near = tuple([math.nextafter(e1[0], 0.0)] + list(e1[1:]))
    out = [_ec(embed, f"a{i}", dense=e1, sparse={7: 2.0}, page=i) for i in (1, 2, 3)]
    out += [_ec(embed, f"b{i}", dense=_unit((1, 1)), sparse={7: 2.0, 8: 1.0}, page=3 + i) for i in (1, 2)]
    out += [_ec(embed, "dup", dense=e1, sparse={7: 2.0}, doc="doc-p", page=6),
            _ec(embed, "dup", dense=e1, sparse={7: 2.0}, doc="doc-q", page=6)]
    out += [_ec(embed, f"n{i}", dense=_unit((0, 0, 1)), sparse={99: 1.0}, page=6 + i) for i in (1, 2)]
    out += [_ec(embed, "c1", dense=near, sparse={7: 2.0}, page=9)]
    out += [_ec(embed, f"o{i}", dense=e1, sparse={7: 2.0}, part="OTHER", doc="doc-o", page=i) for i in (1, 2, 3)]
    return out


@pytest.mark.parametrize("mode", _MODES)
def test_r4_search_independent_of_corpus_order(mode):
    """R4 / D1 (GREEN CONTROL): for finite inputs, `search` returns exactly the same chunks in the same order for
    every permutation of the corpus (10 seeded shuffles plus the reversed list), in every mode and for several
    top_k, including exact ties, duplicate chunk_ids in different docs and 1-ulp differences."""
    embed, recall = _mods()
    corpus = _tie_corpus(embed)
    q = _qv(embed, _unit((1, 0.5)), {7: 1, 8: 1})
    for top_k in (1, 3, 5, 100):
        ref = [r.point_id for r in recall.search(q, corpus, part="P", mode=mode, top_k=top_k)]
        assert ref, (mode, top_k)
        orders = [list(reversed(corpus))]
        for seed in range(10):
            c = corpus[:]
            random.Random(seed).shuffle(c)
            orders.append(c)
        for c in orders:
            got = [r.point_id for r in recall.search(q, c, part="P", mode=mode, top_k=top_k)]
            assert got == ref, (mode, top_k)


def test_r4_evaluate_independent_of_corpus_order():
    """R4 / D1 (GREEN CONTROL): `evaluate` and `recall_at_k` give identical results for shuffled corpora."""
    embed, recall = _mods()
    corpus = _tie_corpus(embed)
    golden = [{"id": f"g{p}", "question": f"Q{p}", "part": "P", "expect": {"doc_id": "doc-p", "page": p}}
              for p in range(1, 10)]
    qe = embed.QueryEmbedder(_ScaledDense(_unit((1, 0.5))), _FixedSparse({7: 1.0, 8: 1.0}), cache_size=0)
    ref_eval = recall.evaluate(golden, corpus, qe, k=3)
    ref_rec = recall.recall_at_k(golden, corpus, qe, k=3)
    for seed in range(5):
        c = corpus[:]
        random.Random(seed).shuffle(c)
        assert recall.evaluate(golden, c, qe, k=3) == ref_eval
        assert recall.recall_at_k(golden, c, qe, k=3) == ref_rec


# ---------------------------------------------------------------- D2: corpus items validated whole

def _good_item(embed):
    return _ec(embed, "bad", dense=_unit((1,)), sparse={7: 1.0}, page=2)


def _rec_without(key):
    def f(rec):
        rec = dict(rec)
        del rec[key]
        return rec
    return f


def _rec_with(**kv):
    def f(rec):
        rec = dict(rec)
        rec.update(kv)
        return rec
    return f


_RECORD_KINDS = {
    "record_none": lambda rec: None,
    "record_list": lambda rec: list(rec.items()),
    "record_str": lambda rec: "record",
    "record_empty": lambda rec: {},
    "record_missing_part": _rec_without("part"),
    "record_missing_doc_id": _rec_without("doc_id"),
    "record_missing_chunk_id": _rec_without("chunk_id"),
    "record_missing_page_start": _rec_without("page_start"),
    "record_missing_page_end": _rec_without("page_end"),
    "record_missing_register_name": _rec_without("register_name"),
    "record_missing_vendor": _rec_without("vendor"),
    "record_extra_key": _rec_with(extra="x"),
    "record_part_int": _rec_with(part=5),
    "record_doc_id_none": _rec_with(doc_id=None),
    "record_chunk_id_int": _rec_with(chunk_id=7),
    "record_page_start_str": _rec_with(page_start="2"),
    "record_page_end_float": _rec_with(page_end=2.0),
    "record_page_start_bool": _rec_with(page_start=True),
    "record_pages_reversed": _rec_with(page_start=3, page_end=2),
    "record_register_name_int": _rec_with(register_name=5),
}

_DENSE_KINDS = {
    "dense_none": None,
    "dense_str": "a" * DIM,
    "dense_list": list(_unit((1,))),
    "dense_ndarray": np.asarray(_unit((1,))),
    "dense_str_values": ("a",) * DIM,
    "dense_bool_values": (True,) + (False,) * (DIM - 1),
    "dense_none_value": (None,) + (0.0,) * (DIM - 1),
    "dense_383": _unit((1,))[:DIM - 1],
    "dense_385": _unit((1,)) + (0.0,),
    "dense_empty": (),
    "dense_nan": (float("nan"),) + (0.0,) * (DIM - 1),
    "dense_inf": (float("inf"),) + (0.0,) * (DIM - 1),
}


def _sparse_kinds(embed):
    sv = embed.SparseVector
    return {
        "sparse_none": None,
        "sparse_tuple_pair": ((7,), (1.0,)),
        "sparse_dict": {7: 1.0},
        "sparse_lookalike": types.SimpleNamespace(indices=(7,), values=(1.0,)),
        "sparse_length_mismatch": sv(indices=(7, 8), values=(1.0,)),
        "sparse_nan_value": sv(indices=(7,), values=(float("nan"),)),
        "sparse_inf_value": sv(indices=(7,), values=(float("inf"),)),
        "sparse_str_index": sv(indices=("7",), values=(1.0,)),
        "sparse_negative_index": sv(indices=(-1,), values=(1.0,)),
        "sparse_duplicate_index": sv(indices=(7, 7), values=(1.0, 2.0)),
        "sparse_bool_value": sv(indices=(7,), values=(True,)),
        "sparse_str_value": sv(indices=(7,), values=("1.0",)),
    }


_ITEM_KIND_NAMES = (["item_none", "item_str", "item_dict", "item_lookalike"] + sorted(_RECORD_KINDS)
                    + sorted(_DENSE_KINDS)
                    + ["sparse_none", "sparse_tuple_pair", "sparse_dict", "sparse_lookalike",
                       "sparse_length_mismatch", "sparse_nan_value", "sparse_inf_value", "sparse_str_index",
                       "sparse_negative_index", "sparse_duplicate_index", "sparse_bool_value", "sparse_str_value"]
                    + ["point_id_none", "point_id_empty", "point_id_int", "point_id_bytes"])


def _bad_item(embed, kind):
    good = _good_item(embed)
    if kind == "item_none":
        return None
    if kind == "item_str":
        return "chunk"
    if kind == "item_dict":
        return dataclasses.asdict(good)
    if kind == "item_lookalike":
        return types.SimpleNamespace(point_id=good.point_id, record=good.record, dense=good.dense,
                                     sparse=good.sparse)
    if kind in _RECORD_KINDS:
        return dataclasses.replace(good, record=_RECORD_KINDS[kind](good.record))
    if kind in _DENSE_KINDS:
        return dataclasses.replace(good, dense=_DENSE_KINDS[kind])
    if kind.startswith("sparse_"):
        return dataclasses.replace(good, sparse=_sparse_kinds(embed)[kind])
    point_ids = {"point_id_none": None, "point_id_empty": "", "point_id_int": 5, "point_id_bytes": b"x"}
    return dataclasses.replace(good, point_id=point_ids[kind])


def _expect_embed_error(embed, fn, label):
    try:
        fn()
    except embed.EmbedError:
        return None
    except Exception as exc:  # noqa: BLE001 - the defect class is exactly "some other exception escapes"
        return f"{label}: {type(exc).__name__}: {exc}"[:200]
    return f"{label}: accepted (no EmbedError)"


@pytest.mark.parametrize("kind", _ITEM_KIND_NAMES)
def test_r5_search_validates_corpus_items_whole(kind):
    """R5 / D2, plan §4 (eval/recall errors raise EmbedError), L6: `search` validates EVERY corpus item whole before
    use, in every mode, wherever the bad item sits (first / last), and even when the query part matches no chunk
    or the bad item would never be scored: non-EmbeddedChunk item, record not a valid chunk record (not a dict,
    missing/extra keys, wrong field types), dense not a tuple of 384 finite floats, sparse not a valid
    SparseVector, point_id not a non-empty str -> EmbedError (never KeyError / ValueError / AttributeError /
    TypeError, never a silent result)."""
    embed, recall = _mods()
    bad = _bad_item(embed, kind)
    toy = _toy_corpus(embed)
    q = _qv(embed, _unit((1,)), {7: 1})
    problems = []
    for mode in _MODES:
        for pos, corpus in (("first", [bad] + toy), ("last", toy + [bad])):
            for part in ("P", "NOPE"):
                problems.append(_expect_embed_error(
                    embed, lambda: recall.search(q, corpus, part=part, mode=mode, top_k=3),
                    f"{mode}/{pos}/{part}"))
    problems = [p for p in problems if p]
    assert not problems, problems


@pytest.mark.parametrize("kind", _ITEM_KIND_NAMES)
def test_r6_is_hit_validates_results_whole(kind):
    """R6 / D2, L6: `is_hit` validates every result item whole before reading it, also when an earlier item is
    already a hit or no item matches -> EmbedError for each bad kind (same matrix as R5)."""
    embed, recall = _mods()
    bad = _bad_item(embed, kind)
    hit = _ec(embed, "h", dense=_unit((1,)), sparse={7: 1.0}, doc="doc-p", page=1)
    problems = []
    for label, results, expect in (("bad_only", [bad], {"doc_id": "doc-p", "page": 1}),
                                   ("hit_then_bad", [hit, bad], {"doc_id": "doc-p", "page": 1}),
                                   ("bad_then_hit", [bad, hit], {"doc_id": "doc-p", "page": 1}),
                                   ("no_match", [hit, bad], {"doc_id": "doc-zz", "page": 1, "register_name": "R"})):
        problems.append(_expect_embed_error(embed, lambda: recall.is_hit(expect, results), label))
    problems = [p for p in problems if p]
    assert not problems, problems


@pytest.mark.parametrize("results", [None, "abc", b"abc", 5, {"a": 1}, object()])
def test_r6_is_hit_results_not_a_list(results):
    """R6 / D2, L1: `is_hit` results must be a sequence of EmbeddedChunk -> otherwise EmbedError."""
    embed, recall = _mods()
    with pytest.raises(embed.EmbedError):
        recall.is_hit({"doc_id": "doc-p", "page": 1}, results)


@pytest.mark.parametrize("entry", ["evaluate", "recall_at_k"])
@pytest.mark.parametrize("kind", _ITEM_KIND_NAMES)
def test_r7_evaluate_and_recall_validate_corpus_items_whole(kind, entry):
    """R7 / D2, L6: `evaluate` and `recall_at_k` reject a corpus holding any bad item (same matrix as R5), first or
    last, with EmbedError before any question is embedded."""
    embed, recall = _mods()
    bad = _bad_item(embed, kind)
    toy = _toy_corpus(embed)
    qe = embed.QueryEmbedder(_ScaledDense(_unit((1,))), _FixedSparse({7: 1.0}), cache_size=0)
    problems = [_expect_embed_error(embed, lambda: getattr(recall, entry)(_toy_golden(), corpus, qe, k=3), pos)
                for pos, corpus in (("first", [bad] + toy), ("last", toy + [bad]))]
    problems = [p for p in problems if p]
    assert not problems, problems
    assert qe.stats()["misses"] == 0, "a question was embedded before the corpus was validated"


def _query_kinds(embed):
    good_sparse = embed.SparseVector.from_pairs([7], [1.0])
    out = {f"query_{k}": embed.QueryVectors(dense=v, sparse=good_sparse) for k, v in _DENSE_KINDS.items()}
    out.update({f"query_{k}": embed.QueryVectors(dense=_unit((1,)), sparse=v)
                for k, v in _sparse_kinds(embed).items()})
    out["query_lookalike"] = types.SimpleNamespace(dense=_unit((1,)), sparse=good_sparse)
    out["query_none"] = None
    return out


_QUERY_KIND_NAMES = (["query_" + k for k in sorted(_DENSE_KINDS)]
                     + ["query_sparse_none", "query_sparse_tuple_pair", "query_sparse_dict", "query_sparse_lookalike",
                        "query_sparse_length_mismatch", "query_sparse_nan_value", "query_sparse_inf_value",
                        "query_sparse_str_index", "query_sparse_negative_index", "query_sparse_duplicate_index",
                        "query_sparse_bool_value", "query_sparse_str_value", "query_lookalike", "query_none"])


@pytest.mark.parametrize("kind", _QUERY_KIND_NAMES)
def test_r8_search_validates_query_vectors_whole(kind):
    """R8 / D2, L1, L6: the `query` argument of `search` is validated whole (dense a tuple of 384 finite floats,
    sparse a valid SparseVector) in every mode, also when the part has no chunk -> EmbedError (never another
    exception, never a silent result from the half of the query the mode does not use)."""
    embed, recall = _mods()
    q = _query_kinds(embed)[kind]
    corpus = _toy_corpus(embed)
    problems = []
    for mode in _MODES:
        for part in ("P", "NOPE"):
            problems.append(_expect_embed_error(
                embed, lambda: recall.search(q, corpus, part=part, mode=mode, top_k=3), f"{mode}/{part}"))
    problems = [p for p in problems if p]
    assert not problems, problems


# ================================================================ Amendment 1 (CR-2) — O3: eval.recall --k grammar
# Plan §2 AC7 (amendment 1), §3 L1/L5, §10 Amendment 1. `--k`: ASCII digits only (same grammar as
# QUERY_CACHE_SIZE: surrounding ASCII whitespace allowed), range 1..100; anything else exits with an error.
# The real models are replaced by fakes through `ingest.embed.load_backends` (main looks it up at call time).

class _A9Backends:
    def __init__(self):
        self.load_calls = 0
        self.doc_calls = 0
        self.query_calls = 0
        outer = self

        class Dense:
            def embed_documents(self, texts):
                texts = list(texts)
                outer.doc_calls += 1
                return [list(_unit([1.0, 0.5])) for _ in texts]

            def embed_query(self, text):
                outer.query_calls += 1
                return list(_unit([1.0, 0.5]))

        class Sparse:
            def embed_documents(self, texts):
                texts = list(texts)
                outer.doc_calls += 1
                return [([3], [1.0]) for _ in texts]

            def embed_query(self, text):
                outer.query_calls += 1
                return [3], [1.0]

        self.dense, self.sparse = Dense(), Sparse()

    def load(self):
        self.load_calls += 1
        return self.dense, self.sparse


def _a9_setup(tmp_path, monkeypatch):
    from ingest import embed
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    recs = [_rec("doc-p-00000", page=3), _rec("doc-p-00001", page=4, reg="FOO_REG")]
    (chunks / "doc-p.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    golden = _write_rows(tmp_path / "golden.jsonl", _good_golden_rows())
    fake = _A9Backends()
    monkeypatch.setattr(embed, "load_backends", fake.load)
    return chunks, golden, fake


def _a9_run(recall, argv):
    try:
        return recall.main(argv)
    except SystemExit as exc:
        return exc.code


_A9_BAD_K = ["\u0665", "1_0", "+5", "-1", "0", "101", "5.0", " ", "", "\uff15", "0x5", "1e1", "5 5", "\u00a05",
             "5\u00a0", "\u06f5", "5\x00", "1000000000000000000000", "true", "five"]


@pytest.mark.parametrize("k", _A9_BAD_K, ids=lambda s: "k_" + ("-".join(f"U+{ord(c):04X}" for c in s) or "empty"))
def test_a9_recall_cli_rejects_bad_k_without_embedding(tmp_path, monkeypatch, capsys, k):
    """A9 / O3, AC7 (amendment 1), L1, L5: `python -m eval.recall --k X` with X a non-ASCII digit (٥, ５, ۵),
    `1_0`, `+5`, `-1`, `0`, `101`, `5.0`, blank, empty, hex, exponent, inner space, NBSP, NUL, huge, word ->
    non-zero exit (return code or SystemExit), no Recall table printed, and no model loaded or embedding run
    (the bad value is rejected where it is read, before any work)."""
    _, recall = _mods()
    chunks, golden, fake = _a9_setup(tmp_path, monkeypatch)
    rc = _a9_run(recall, ["--chunks", str(chunks), "--golden", str(golden), "--k", k])
    out = capsys.readouterr().out
    assert rc not in (0, None), f"--k {k!r} accepted (exit {rc!r})"
    assert "recall@" not in out
    assert (fake.load_calls, fake.doc_calls, fake.query_calls) == (0, 0, 0), \
        f"--k {k!r}: work done before the error (loads/doc/query calls)"


@pytest.mark.parametrize("k, shown", [("5", 5), (" 7 ", 7), ("1", 1), ("100", 100), ("05", 5), ("\t3\n", 3)])
def test_a10_recall_cli_accepts_ascii_digit_k(tmp_path, monkeypatch, capsys, k, shown):
    """A10 / O3, AC7 (GREEN CONTROL): `--k` of ASCII digits in 1..100, with optional surrounding ASCII whitespace
    (same grammar as QUERY_CACHE_SIZE), runs the evaluation with fake backends, exits 0 and prints recall@<k>."""
    _, recall = _mods()
    chunks, golden, fake = _a9_setup(tmp_path, monkeypatch)
    rc = _a9_run(recall, ["--chunks", str(chunks), "--golden", str(golden), "--k", k])
    out = capsys.readouterr().out
    assert rc == 0, (rc, out)
    assert f"recall@{shown} " in out or f"recall@{shown}|" in out
    assert fake.load_calls == 1 and fake.doc_calls >= 1 and fake.query_calls >= 1


# ================================================================ Regressions for Verify 2 defect D3
# D3: chunks with bit-identical dense vectors must be ordered by chunk_id ascending (plan §6: "ties broken by chunk_id
# ascending for determinism"; `search` docstring), whatever their position in the corpus. Verify 2 found that one
# BLAS matrix-vector product rounds identical rows differently at different row positions, so the order followed the
# corpus order. Class rule (DEV_PIPELINE §5.1): vectors that are not exactly representable (irrational unit
# coordinates, float32-derived values, 384-dim random unit vectors), every permutation of small groups, seeded
# shuffles of larger corpora with mixed tie groups, modes dense and hybrid (sparse with identical sparse vectors as a
# GREEN CONTROL), top_k cutting through a tie group, and the same through `evaluate` / `recall_at_k`.

import itertools


def _d3_rand_unit(seed: int) -> tuple:
    """384-dim random unit vector in float64 (coordinates not exactly representable)."""
    rng = random.Random(seed)
    v = [rng.gauss(0.0, 1.0) for _ in range(DIM)]
    n = math.sqrt(sum(x * x for x in v))
    return tuple(float(x / n) for x in v)


def _d3_f32_unit(seed: int) -> tuple:
    """384-dim unit vector computed in float32 (as an ONNX model returns it), handed over as Python floats."""
    a = np.random.default_rng(seed).standard_normal(DIM).astype(np.float32)
    a = a / np.linalg.norm(a).astype(np.float32)
    return tuple(float(x) for x in a.astype(np.float32))


def _d3_vec(kind: str, seed: int = 0) -> tuple:
    if kind == "sqrt2":             # (1/sqrt2, 1/sqrt2, 0, ...)
        return _unit((1, 1))
    if kind == "thirds":            # (1, 2, 3)/sqrt14
        return _unit((1, 2, 3))
    if kind == "uniform":           # every coordinate 1/sqrt(384)
        return _unit([1.0] * DIM)
    if kind in ("f32", "f32q32"):
        return _d3_f32_unit(100 + seed)
    if kind == "rand384":
        return _d3_rand_unit(200 + seed)
    raise AssertionError(kind)


_D3_KINDS = ("sqrt2", "thirds", "uniform", "f32", "f32q32", "rand384")


def _d3_query(kind: str) -> tuple:
    """A query that is itself not exactly representable and not orthogonal to the tied vector: float64 random for
    "f32" (float32-derived documents, float64 query), float32-derived for "f32q32" (both float32-derived)."""
    if kind in ("sqrt2", "thirds"):
        return _unit((3, 1, 2, 0.5) + (0.01,) * (DIM - 4))
    return _d3_f32_unit(999) if kind == "f32q32" else _d3_rand_unit(999)


def _d3_ec(embed, cid, dense, sparse, **kw):
    return _ec(embed, cid, dense=dense, sparse=sparse, **kw)


def _d3_fillers(embed, query_dense, n=3):
    """n part-P chunks that rank strictly after any tie group: dense = scaled-down, negated query directions mixed
    with a distinct axis (score < 0 < group score), sparse term 9 only (absent from the queries' sparse terms, so
    they never enter the sparse ranking). Their own dense scores are distinct, so their order is fixed:
    z-filler-0, z-filler-1, ... (also the chunk_id order)."""
    out = []
    for i in range(n):
        v = [-x for x in query_dense]
        v[DIM - 1 - i] += 0.05 * (i + 1)
        out.append(_d3_ec(embed, f"z-filler-{i}", _unit(v), {9: 1.0}, page=40 + i))
    return out


# chunk ids whose ascending order differs from creation order and from page order
_D3_IDS = {3: ["m-0002", "b-0009", "x-0000"], 4: ["m-0002", "b-0009", "x-0000", "a-0005"]}


@pytest.mark.parametrize("size", [3, 4])
@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("kind", _D3_KINDS)
def test_r9_identical_dense_vectors_ordered_by_chunk_id_all_permutations(kind, mode, size):
    """R9 / D3, plan §6 tie rule, AC7: 3 or 4 chunks of part P with bit-identical dense vectors (and identical sparse
    vectors) are returned in chunk_id ascending order for EVERY permutation of the corpus, at every top_k from 1
    (cutting through the tie group) to the group size and 100. The group sits after 0..3 lower-scoring filler chunks
    of part P (so the tied rows fall at different row offsets of the score computation; in dense and hybrid the
    fillers rank after the group, in sparse they share no query term and are absent), and the full result is the
    same list for every permutation and offset. Two OTHER-part chunks with the same vectors are filtered out. Mode sparse is the
    GREEN CONTROL (identical sparse vectors were already tie-broken)."""
    embed, recall = _mods()
    vec = _d3_vec(kind)
    ids = _D3_IDS[size]
    group = [_d3_ec(embed, cid, vec, {7: 1.5, 8: 0.25}, page=n + 1) for n, cid in enumerate(ids)]
    others = [_d3_ec(embed, f"o{i}", vec, {7: 1.5, 8: 0.25}, part="OTHER", doc="doc-o", page=i) for i in (1, 2)]
    q = _qv(embed, _d3_query(kind), {7: 1, 8: 1})
    fillers = _d3_fillers(embed, _d3_query(kind))
    filler_ids = set() if mode == "sparse" else {f.record["chunk_id"] for f in fillers}
    expected = sorted(ids)
    bad, seen = [], {}
    for perm in itertools.permutations(group):
        for front in range(len(fillers) + 1):
            corpus = fillers[:front] + list(perm) + fillers[front:] + others
            for top_k in list(range(1, size + 1)) + [100]:
                got = _ids(recall.search(q, corpus, part="P", mode=mode, top_k=top_k))
                seen.setdefault(top_k, set()).add(tuple(got))
                if got[:size] != expected[:top_k] or set(got[size:]) != (filler_ids if top_k > size else set()):
                    bad.append((tuple(_ids(perm)), front, top_k, got))
    assert not bad, f"{len(bad)} wrong orders, e.g. {bad[:3]}"
    assert all(len(v) == 1 for v in seen.values()), {k: sorted(v) for k, v in seen.items() if len(v) > 1}


def _d3_mixed_corpus(embed, sizes, *, kinds=("rand384", "f32", "uniform", "thirds", "sqrt2"), name_seed=0):
    """Part P: tie groups of the given sizes; group g has one dense vector (kinds cycled, distinct seeds) and one
    sparse vector shared by its members (term 7 with a group weight, plus a group-own term), so every group ties
    exactly in dense AND sparse. chunk ids are shuffled names so id order != creation order != page order.
    Groups never share a dense vector. Part OTHER: a copy of each group's vectors (must never appear).
    Returns (corpus, {chunk_id: group index})."""
    total = sum(sizes)
    names = [f"c-{n:05d}" for n in random.Random(name_seed).sample(range(10 * total), total)]
    corpus, group_of, n = [], {}, 0
    for g, size in enumerate(sizes):
        kind = kinds[g % len(kinds)]
        vec = _d3_vec(kind, seed=g) if kind in ("f32", "rand384") else _unit(
            {"uniform": [1.0] * (DIM - 1) + [1.0 + g], "thirds": (1, 2, 3 + g),
             "sqrt2": (1, 1) + (0,) * g + (1,)}[kind])
        sparse = {7: 0.5 + 0.37 * g, 100 + g: 1.0}
        for _ in range(size):
            cid = names[n]
            corpus.append(_d3_ec(embed, cid, vec, sparse, page=1 + n % 50))
            group_of[cid] = g
            n += 1
        corpus.append(_d3_ec(embed, f"other-{g}", vec, sparse, part="OTHER", doc="doc-o", page=1))
    return corpus, group_of


def _d3_check_group_order(results, group_of, sizes, *, contiguous: bool):
    """Each tie group appears in chunk_id ascending order, as the lowest chunk_ids of the group (a cut through a
    group keeps its first ids), and (dense, sparse) contiguously."""
    ids = _ids(results)
    assert all(not i.startswith("other-") for i in ids), ids
    members = {}
    for cid, g in group_of.items():
        members.setdefault(g, []).append(cid)
    for g, mem in members.items():
        got = [i for i in ids if group_of[i] == g]
        assert got == sorted(mem)[:len(got)], (g, got, sorted(mem))
        if contiguous and got:
            start = ids.index(got[0])
            assert ids[start:start + len(got)] == got, (g, ids)


_D3_LAYOUTS = {"small": (1, 2, 3, 5, 7), "large": (4, 9, 1, 12, 6, 15, 2, 10, 8, 3)}


@pytest.mark.parametrize("layout", sorted(_D3_LAYOUTS))
@pytest.mark.parametrize("mode", _MODES)
def test_r10_mixed_tie_groups_independent_of_corpus_order(mode, layout):
    """R10 / D3, plan §6 tie rule: a corpus with several exact-tie groups (sizes 1..15, dense vectors 384-dim random,
    float32-derived, uniform 1/sqrt(384), irrational-coordinate; identical sparse vectors within a group) gives the
    same `search` result for the chunk_id-sorted corpus, the reversed corpus and 25 seeded shuffles, at top_k
    1, 2, 3, 5, 8, 13, 30, 60 and 100 (cutting through groups; "large" has 70 chunks so hybrid's candidate cut
    falls inside the ranking); every group comes out in chunk_id ascending order, lowest ids first. Mode sparse is
    the GREEN CONTROL."""
    embed, recall = _mods()
    sizes = _D3_LAYOUTS[layout]
    corpus, group_of = _d3_mixed_corpus(embed, sizes)
    q = _qv(embed, _d3_rand_unit(4242), {7: 1, **{100 + g: 0.5 for g in range(len(sizes))}})
    base = sorted(corpus, key=lambda c: (c.record["chunk_id"], c.point_id))
    orders = [list(reversed(base))]
    for seed in range(25):
        c = base[:]
        random.Random(seed).shuffle(c)
        orders.append(c)
    bad = []
    for top_k in (1, 2, 3, 5, 8, 13, 30, 60, 100):
        ref = recall.search(q, base, part="P", mode=mode, top_k=top_k)
        _d3_check_group_order(ref, group_of, sizes, contiguous=mode != "hybrid")
        ref_ids = [r.point_id for r in ref]
        for n, c in enumerate(orders):
            got = recall.search(q, c, part="P", mode=mode, top_k=top_k)
            if [r.point_id for r in got] != ref_ids:
                bad.append((top_k, n))
            _d3_check_group_order(got, group_of, sizes, contiguous=mode != "hybrid")
    assert not bad, f"{len(bad)} (top_k, order) pairs differ from the sorted corpus, e.g. {bad[:5]}"


# chunk_id -> page for R11: id order a, b, c, d maps to pages 3, 1, 4, 2 (neither creation nor page order)
_D3_PAGE_OF = {"a-0001": 3, "b-0001": 1, "c-0001": 4, "d-0001": 2}


@pytest.mark.parametrize("entry", ["evaluate", "recall_at_k"])
@pytest.mark.parametrize("kind", _D3_KINDS)
def test_r11_tie_order_through_evaluate_and_recall_all_permutations(kind, entry):
    """R11 / D3, AC7: 4 chunks with identical dense and sparse vectors on pages 3, 1, 4, 2 (chunk_id order a, b, c, d);
    4 questions (one per page) all embed to the same query. With k cutting the tie group, only the k lowest chunk_ids
    are in the top k, in every mode, so for every one of the 24 corpus permutations:
    k=1 -> only the page-3 question is found; k=2 -> pages 3, 1; k=3 -> pages 3, 1, 4.
    The group sits after 0..3 lower-scoring filler chunks (pages 40-42), one OTHER-part chunk with the same vectors
    and the lowest chunk_id is filtered out.
    recall_at_k over the page-3 and page-1 questions = 0.5 at k=1 and 1.0 at k=2, 3, in every mode.
    (Sparse alone was already right; dense and hybrid followed corpus order.)"""
    embed, recall = _mods()
    vec = _d3_vec(kind)
    group = [_d3_ec(embed, cid, vec, {7: 2.0}, page=p) for cid, p in _D3_PAGE_OF.items()]
    other = _d3_ec(embed, "a-0000", vec, {7: 2.0}, part="OTHER", doc="doc-o", page=3)
    golden = [{"id": f"g{p}", "question": f"where is page {p}", "part": "P", "expect": {"doc_id": "doc-p", "page": p}}
              for p in (1, 2, 3, 4)]
    golden_31 = [g for g in golden if g["expect"]["page"] in (3, 1)]  # the pages of the two lowest chunk_ids
    qe = embed.QueryEmbedder(_ScaledDense(_d3_query(kind)), _FixedSparse({7: 1.0}), cache_size=0)
    fillers = _d3_fillers(embed, _d3_query(kind))
    by_page = sorted(_D3_PAGE_OF, key=lambda c: c)  # chunk ids ascending
    bad = []
    for k in (1, 2, 3):
        found_pages = {_D3_PAGE_OF[c] for c in by_page[:k]}
        exp_eval = [{"id": g["id"], "question": g["question"], "part": "P",
                     "found": {m: g["expect"]["page"] in found_pages for m in _MODES}} for g in golden]
        exp_rec = {m: sum(p in found_pages for p in (3, 1)) / 2 for m in _MODES}  # k=1: 0.5, k>=2: 1.0
        for perm in itertools.permutations(group):
            for front in range(len(fillers) + 1):
                corpus = [other] + fillers[:front] + list(perm) + fillers[front:]
                if entry == "evaluate":
                    got = recall.evaluate(golden, corpus, qe, k=k)
                    if got != exp_eval:
                        bad.append((k, tuple(_ids(perm)), front, {d["id"]: d["found"] for d in got}))
                else:
                    got = recall.recall_at_k(golden_31, corpus, qe, k=k)
                    if got != pytest.approx(exp_rec):
                        bad.append((k, tuple(_ids(perm)), front, got))
    assert not bad, f"{len(bad)} wrong results, e.g. {bad[:3]}"


@pytest.mark.parametrize("layout", sorted(_D3_LAYOUTS))
def test_r12_evaluate_mixed_ties_independent_of_corpus_order(layout):
    """R12 / D3, AC7: `evaluate` and `recall_at_k` over the R10 mixed tie-group corpus, with 12 questions (each its
    own non-representable query vector; expected pages spread over the corpus) give identical results for the
    chunk_id-sorted corpus, the reversed corpus and 10 seeded shuffles, at k 1, 3 and 5."""
    embed, recall = _mods()
    sizes = _D3_LAYOUTS[layout]
    corpus, _ = _d3_mixed_corpus(embed, sizes)
    golden = [{"id": f"g{i}", "question": f"question {i}", "part": "P",
               "expect": {"doc_id": "doc-p", "page": 1 + (7 * i) % min(50, sum(sizes))}} for i in range(12)]
    dense = MapDense({g["question"]: _d3_rand_unit(5000 + i) if i % 2 else _d3_f32_unit(5000 + i)
                      for i, g in enumerate(golden)})
    sparse = MapSparse({g["question"]: [7, 100 + i % len(sizes)] for i, g in enumerate(golden)})
    qe = embed.QueryEmbedder(dense, sparse, cache_size=0)
    base = sorted(corpus, key=lambda c: (c.record["chunk_id"], c.point_id))
    orders = [list(reversed(base))]
    for seed in range(10):
        c = base[:]
        random.Random(seed).shuffle(c)
        orders.append(c)
    bad = []
    for k in (1, 3, 5):
        ref_eval = recall.evaluate(golden, base, qe, k=k)
        ref_rec = recall.recall_at_k(golden, base, qe, k=k)
        for n, c in enumerate(orders):
            if recall.evaluate(golden, c, qe, k=k) != ref_eval:
                bad.append(("evaluate", k, n))
            if recall.recall_at_k(golden, c, qe, k=k) != ref_rec:
                bad.append(("recall_at_k", k, n))
    assert not bad, f"{len(bad)} results differ from the sorted corpus, e.g. {bad[:5]}"
