"""Recall@k of retrieval over embedded chunks on the golden question set (plan docs/plans/2026-12-18-embeddings).

Modes: dense (dot product of unit vectors), sparse (BM25: sum of idf(term) * query weight * document weight, idf over
the part-filtered corpus, the formula of Qdrant's IDF modifier) and hybrid (RRF, k = 60, of the two top lists).
Brute force in memory: an evaluation baseline only; production search is Qdrant (phase B / step 8).
A question counts as found when any top-k chunk has the expected doc_id and page_start <= page <= page_end (and the
expected register_name when given).

Run (laptop, needs the models): python -m eval.recall [--chunks DIR] [--golden FILE] [--k 5]
"""
from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path

import numpy as np

from ingest import chunk, embed
from ingest.embed import (EmbedError, EmbeddedChunk, QueryEmbedder, QueryVectors, check_embedded_chunk, check_int,
                          check_query_vectors, check_str, parse_whole_number)

GOLDEN_PATH: Path = Path(__file__).resolve().parent / "golden_retrieval.jsonl"
MODES = ("dense", "sparse", "hybrid")
RRF_K = 60
HYBRID_CANDIDATES = 50
MIN_TOP_K, MAX_TOP_K, DEFAULT_K = 1, 100, 5
_GOLDEN_KEYS = frozenset({"id", "question", "part", "expect"})
_EXPECT_KEYS = frozenset({"doc_id", "page", "register_name"})


# ---------------------------------------------------------------- golden file

def _expect_problem(expect) -> str | None:
    if type(expect) is not dict:
        return f"expect must be an object, got {type(expect).__name__}"
    unknown = sorted(k for k in expect if k not in _EXPECT_KEYS)
    if unknown:
        return f"unknown expect keys {unknown}"
    for key in ("doc_id", "page"):
        if key not in expect:
            return f"expect has no {key}"
    if type(expect["doc_id"]) is not str or not expect["doc_id"]:
        return "expect.doc_id must be a non-empty str"
    if type(expect["page"]) is not int or expect["page"] < 1:
        return "expect.page must be an int >= 1"
    if "register_name" in expect and (type(expect["register_name"]) is not str or not expect["register_name"]):
        return "expect.register_name must be a non-empty str"
    return None


def _golden_problem(rec) -> str | None:
    if type(rec) is not dict:
        return f"record must be a JSON object, got {type(rec).__name__}"
    if set(rec) != _GOLDEN_KEYS:
        return f"keys must be exactly {sorted(_GOLDEN_KEYS)}, got {sorted(map(str, rec))}"
    for key in ("id", "part"):
        if type(rec[key]) is not str or not rec[key].strip():
            return f"{key} must be a non-blank str"
    if type(rec["question"]) is not str or not rec["question"].strip():
        return "question must be a non-blank str"
    return _expect_problem(rec["expect"])


def load_golden(path: str | Path) -> list[dict]:
    """Read the golden JSONL, validating every record whole (exact keys and types, unique ids, no blank line)."""
    if not isinstance(path, (str, Path)):
        raise EmbedError(f"golden path must be a str or Path, got {type(path).__name__}")
    rows: list[dict] = []
    ids: dict[str, int] = {}
    for lineno, line in embed.read_lines(path):
        if len(rows) >= embed.MAX_RECORDS:
            raise EmbedError(f"{path}:{lineno}: more than {embed.MAX_RECORDS} records")
        rec = embed.parse_json_line(path, lineno, line)
        problem = _golden_problem(rec)
        if problem:
            raise EmbedError(f"{path}:{lineno}: {problem}")
        if rec["id"] in ids:
            raise EmbedError(f"{path}:{lineno}: duplicate id {rec['id']!r} (first at line {ids[rec['id']]})")
        ids[rec["id"]] = lineno
        rows.append(rec)
    if not rows:
        raise EmbedError(f"{path}: no golden records")
    return rows


# ---------------------------------------------------------------- fusion and search

def rrf(rankings: Sequence[Sequence[str]], *, k: int = RRF_K) -> list[str]:
    """Reciprocal rank fusion: score(id) = sum over rankings of 1 / (k + rank), rank from 1. Exact arithmetic;
    ties keep the order of first appearance, so the result is deterministic."""
    check_int("k", k, 1, 2 ** 31)
    if isinstance(rankings, (str, bytes)) or not isinstance(rankings, Sequence):
        raise EmbedError(f"rankings must be a list of lists of str ids, got {type(rankings).__name__}")
    scores: dict[str, Fraction] = {}
    for ranking in rankings:
        if isinstance(ranking, (str, bytes)) or not isinstance(ranking, Sequence):
            raise EmbedError(f"each ranking must be a list of str ids, got {type(ranking).__name__}")
        if any(type(i) is not str for i in ranking):
            raise EmbedError("ranking ids must be str")
        if len(set(ranking)) != len(ranking):
            raise EmbedError("a ranking lists the same id twice")
        for rank, ident in enumerate(ranking, start=1):
            scores[ident] = scores.get(ident, Fraction(0)) + Fraction(1, k + rank)
    order = {ident: n for n, ident in enumerate(scores)}          # dicts keep first-appearance order
    return sorted(scores, key=lambda i: (-scores[i], order[i]))


def _check_corpus(corpus) -> None:
    """Every item validated whole (same rules as load_chunks / embed_chunks / SparseVector.from_pairs), ids unique."""
    if isinstance(corpus, (str, bytes)) or not isinstance(corpus, Sequence):
        raise EmbedError(f"corpus must be a list of EmbeddedChunk, got {type(corpus).__name__}")
    seen: set[str] = set()
    for n, c in enumerate(corpus):
        check_embedded_chunk(c, f"corpus item {n}")
        if c.point_id in seen:
            raise EmbedError(f"corpus holds point id {c.point_id} twice")
        seen.add(c.point_id)


def _finite(score: float, what: str) -> float:
    """Scores must be finite: NaN or inf (overflow of finite inputs) has no ranking, so it is an error, not an order."""
    if not math.isfinite(score):
        raise EmbedError(f"{what} score is not finite (vector values too large); cannot rank")
    return score


_ROW_BLOCK = 2048                                         # rows per block; bounds memory, never changes a score


def _row_scores(rows: list, query: Sequence[float]) -> list[float]:
    """Dot product of every row with `query`, each score depending only on that row's own values (never on its
    position or on the other rows): the products are exact IEEE multiplications done one element at a time, and each
    row is then summed on its own by the same fixed reduction along its length. A BLAS matrix-vector product is not
    used: it rounds identical rows differently by row offset, which would defeat the chunk_id tie-break."""
    q = np.asarray(query, dtype=np.float64)
    out: list[float] = []
    with np.errstate(all="ignore"):                       # overflow is reported by the finite check of the caller
        for start in range(0, len(rows), _ROW_BLOCK):
            block = np.asarray(rows[start:start + _ROW_BLOCK], dtype=np.float64)
            out.extend(float(x) for x in np.add.reduce(block * q, axis=1))
    return out


def _dense_ranking(query: QueryVectors, docs: list[EmbeddedChunk]) -> list[EmbeddedChunk]:
    if any(len(d.dense) != len(query.dense) for d in docs):
        raise EmbedError("dense vectors differ in dimension from the query vector")
    scores = _row_scores([d.dense for d in docs], query.dense)
    keyed = [(-_finite(float(s), "dense"), d.record["chunk_id"], d.point_id, d) for s, d in zip(scores, docs)]
    return [t[3] for t in sorted(keyed, key=lambda t: t[:3])]


def _sparse_ranking(query: QueryVectors, docs: list[EmbeddedChunk]) -> list[EmbeddedChunk]:
    """BM25 with corpus IDF: idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5)) over `docs` (the part-filtered corpus);
    only chunks sharing a term with the query are ranked (as a sparse index returns them)."""
    n = len(docs)
    df: dict[int, int] = defaultdict(int)
    for d in docs:
        for term in d.sparse.indices:
            df[term] += 1
    idf = {t: math.log(1.0 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in query.sparse.indices}
    keyed = []
    for d in docs:
        weights = dict(zip(d.sparse.indices, d.sparse.values))
        hits = [(t, w) for t, w in zip(query.sparse.indices, query.sparse.values) if t in weights]
        if hits:
            score = _finite(sum(idf[t] * w * weights[t] for t, w in hits), "sparse")
            keyed.append((-score, d.record["chunk_id"], d.point_id, d))
    return [t[3] for t in sorted(keyed, key=lambda t: t[:3])]


def search(query: QueryVectors, corpus: Sequence[EmbeddedChunk], *, part: str, mode: str, top_k: int) -> list[EmbeddedChunk]:
    """Top `top_k` chunks of `part` by `mode` (dense | sparse | hybrid); ties broken by chunk_id ascending."""
    check_query_vectors(query)
    _check_corpus(corpus)
    return _search(query, corpus, part=part, mode=mode, top_k=top_k)


def _search(query: QueryVectors, corpus: Sequence[EmbeddedChunk], *, part: str, mode: str, top_k: int) -> list[EmbeddedChunk]:
    """search() on a query and corpus that are already validated (evaluate validates them once, not per question)."""
    check_str("part", part)
    if type(mode) is not str or mode not in MODES:
        raise EmbedError(f"mode must be one of {list(MODES)}, got {mode!r}")
    check_int("top_k", top_k, MIN_TOP_K, MAX_TOP_K)
    docs = [c for c in corpus if c.record["part"] == part]
    if not docs:
        return []
    if mode == "dense":
        return _dense_ranking(query, docs)[:top_k]
    if mode == "sparse":
        return _sparse_ranking(query, docs)[:top_k]
    n = max(HYBRID_CANDIDATES, top_k)
    by_id = {d.point_id: d for d in docs}
    fused = rrf([[d.point_id for d in _dense_ranking(query, docs)[:n]],
                 [d.point_id for d in _sparse_ranking(query, docs)[:n]]], k=RRF_K)
    return [by_id[i] for i in fused[:top_k]]


def is_hit(expect: dict, results: Sequence[EmbeddedChunk]) -> bool:
    problem = _expect_problem(expect)
    if problem:
        raise EmbedError(problem)
    if isinstance(results, (str, bytes)) or not isinstance(results, Sequence):
        raise EmbedError(f"results must be a list of EmbeddedChunk, got {type(results).__name__}")
    for n, r in enumerate(results):
        check_embedded_chunk(r, f"result {n}")
    wanted = expect.get("register_name")
    for r in results:
        rec = r.record
        if (rec["doc_id"] == expect["doc_id"] and rec["page_start"] <= expect["page"] <= rec["page_end"]
                and (wanted is None or rec["register_name"] == wanted)):
            return True
    return False


# ---------------------------------------------------------------- evaluation

def evaluate(golden: Sequence[dict], corpus: Sequence[EmbeddedChunk], embedder: QueryEmbedder, *,
             k: int = DEFAULT_K) -> list[dict]:
    """Per question: {"id", "question", "part", "found": {mode: bool}}. Everything is validated before the first
    query is embedded; a question whose part has no chunk in the corpus raises (it could only score 0)."""
    check_int("k", k, MIN_TOP_K, MAX_TOP_K)
    if isinstance(golden, (str, bytes)) or not isinstance(golden, Sequence) or not golden:
        raise EmbedError("golden must be a non-empty list of records")
    for n, g in enumerate(golden):
        problem = _golden_problem(g)
        if problem:
            raise EmbedError(f"golden record {n}: {problem}")
    if not isinstance(embedder, QueryEmbedder):
        raise EmbedError(f"embedder must be a QueryEmbedder, got {type(embedder).__name__}")
    _check_corpus(corpus)
    parts = {c.record["part"] for c in corpus}
    for g in golden:
        if g["part"] not in parts:
            raise EmbedError(f"question {g['id']!r}: no chunk of part {g['part']!r} in the corpus")
    out = []
    for g in golden:
        qv = check_query_vectors(embedder.embed(g["question"]))
        found = {m: is_hit(g["expect"], _search(qv, corpus, part=g["part"], mode=m, top_k=k)) for m in MODES}
        out.append({"id": g["id"], "question": g["question"], "part": g["part"], "found": found})
    return out


def recall_at_k(golden: Sequence[dict], corpus: Sequence[EmbeddedChunk], embedder: QueryEmbedder, *,
                k: int = DEFAULT_K) -> dict[str, float]:
    """{mode: fraction of golden questions found in the top k}."""
    details = evaluate(golden, corpus, embedder, k=k)
    return {m: sum(d["found"][m] for d in details) / len(details) for m in MODES}


# ---------------------------------------------------------------- CLI

def _k_arg(text: str) -> int:
    """argparse type for --k: same digits grammar as QUERY_CACHE_SIZE, range 1..100; rejected before any work."""
    try:
        return parse_whole_number("--k", text, MIN_TOP_K, MAX_TOP_K)
    except EmbedError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.recall", description="Recall@k table for dense, sparse, hybrid.")
    ap.add_argument("--chunks", type=Path, default=chunk.CHUNKS_DIR, help="directory with *.jsonl chunk files")
    ap.add_argument("--golden", type=Path, default=GOLDEN_PATH, help="golden questions (JSONL)")
    ap.add_argument("--k", type=_k_arg, default=DEFAULT_K, help=f"{MIN_TOP_K}..{MAX_TOP_K}, ASCII digits only")
    args = ap.parse_args(argv)
    try:
        golden = load_golden(args.golden)
        files = sorted(args.chunks.glob("*.jsonl")) if args.chunks.is_dir() else []
        if not files:
            raise EmbedError(f"no *.jsonl chunk files in {args.chunks} (run python -m ingest.chunk --all)")
        records = embed.load_chunks(files)
        dense, sparse = embed.load_backends()
        corpus = embed.embed_chunks(records, dense=dense, sparse=sparse)
        details = evaluate(golden, corpus, QueryEmbedder(dense, sparse), k=args.k)
    except EmbedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    total = len(details)
    print(f"| mode | found | total | recall@{args.k} |\n|---|---|---|---|")
    for m in MODES:
        found = sum(d["found"][m] for d in details)
        print(f"| {m} | {found} | {total} | {found / total:.2f} |")
    for m in MODES:
        missed = [d["id"] for d in details if not d["found"][m]]
        print(f"missed ({m}): {', '.join(missed) if missed else 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
