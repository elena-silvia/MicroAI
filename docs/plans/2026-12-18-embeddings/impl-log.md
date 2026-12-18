# Implementation log: embeddings (Coder, build round 1)

Inputs read: `DEV_PIPELINE.md` §3, §6, §14; `plan.md` (incl. §3 Lessons L1, L5, L6, §6); `test-report.md`; `pipeline.md` (CR-1 readings a-g followed);
locked tests `tests/test_embed.py`, `tests/test_recall.py`, `tests/test_embed_model.py`; the 8 probes in `docs/plans/_probes/embeddings/`.
Files touched (plan §5, owner Coder): `ingest/embed.py`, `eval/__init__.py` (empty), `eval/recall.py`, `pyproject.toml`, `.env.example`. No tests, probes, plan or pcheck edited; `snapshot` not run.

## Design
- `ingest/embed.py` holds everything about vectors; each record, backend row and env value is validated whole and raises `EmbedError`. NumPy scalars/arrays are accepted via `numbers.Integral/Real` (bool and `np.bool_` refused) and converted to Python `int`/`float`; float indices (even `1.0`) are refused.
- `QueryEmbedder`: `OrderedDict` LRU under a `Lock`; backends are called outside the lock; a miss is counted at lookup, a failed embed is never stored; logs carry counters only.
- `eval/recall.py`: brute-force NumPy search; BM25 idf over the part-filtered corpus; hybrid = exact-arithmetic RRF (k=60) of the top-max(50, top_k) dense and sparse lists, keyed by point id.

## Steps (plan §6)
1. constants, `EmbedError`, `SparseVector.from_pairs`, `point_id`: `-k "sparse or point_id or from_pairs"` run together with step 2 below.
2. `load_chunks` (bytes read with `readline(MAX_LINE_BYTES + 3)` so an oversize line is never fully read; limit checked before decoding; `MAX_RECORDS` read from the module at call time, counted across files; duplicate JSON keys refused; duplicate `chunk_id` names both locations).
3. `embed_chunks` (all records validated before the first backend call; all batches validated before anything is returned).
4. `normalize_query`, `cache_size_from_env` (regex `\s*[0-9]+\s*` with `re.ASCII`; `int()` only on checked digits), `QueryEmbedder`.
5. `load_backends` + adapters + CLI `main`. FastEmbed imported inside `load_backends()` only.
   After steps 1-5: `python -m pytest -q -p no:cacheprovider tests/test_embed.py` gave `218 passed, 1 failed` (the one failure, T12, imports `eval.recall`, written in step 6).
6. `eval/recall.py` (`load_golden`, `rrf`, `search`, `is_hit`, `evaluate`, `recall_at_k`, CLI) and empty `eval/__init__.py`: `tests/test_embed.py tests/test_recall.py` -> `288 passed, 2 deselected`.
7. `pyproject.toml`: marker `model`, `addopts = "-m 'not integration and not samples and not model'"`; `.env.example`: `QUERY_CACHE_SIZE=1000` with comment.

## Handover checks (real output in `evidence/coder/*.txt`, each ends with `exit N`)
| Check | Command | Result |
|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py` | `288 passed, 2 deselected`, exit 0 |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | `661 passed, 2 deselected`, exit 0 |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py` | `2 passed, 69 deselected`, exit 0 |
| probes | `python -I docs/plans/pcheck.py probes` | `Probes OK (45 passed)`, exit 0 |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-embeddings` | `Scope OK (9 allowed paths)`, exit 0 |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | `Snapshot OK (52 locked, lock d1929949866e)`, exit 0 |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-embeddings` | `2798 added lines, 0 secret hits, 2 review hits`, exit 0 (both REVIEW hits are `tempfile` in the Tester's `probe_record_caps.py`) |
| full suite (extra) | `python -m pytest -q -p no:cacheprovider` | `1213 passed, 53 deselected` (925 baseline + 288), exit 0 |
| model tests | `python -m pytest -q -p no:cacheprovider tests/test_embed_model.py` | `4 deselected`, exit 5 (excluded by default as planned); they cannot run here (Hugging Face 403) |

AC10 (`import ingest.embed, eval.recall` loads no `fastembed`/`onnxruntime`): T12 and `probe_import_light` pass.

## Real-model readiness (not runnable here)
`evidence/coder/numpy-sim.txt`: the adapters fed with NumPy `float32` dense rows and FastEmbed `SparseEmbedding` (`int64` indices, `float32`/`int64` values; real BM25 `query_embed` yields `np.ones_like(int64)`) give tuples of Python `float`, `int`; `np.bool_` and float index arrays are refused. T17 (laptop, `python -m pytest -q -m model`) and the CLIs `python -m ingest.embed`, `python -m eval.recall` are not run here.

## Findings for the Orchestrator (no change request needed)
- Plan §4 says the bge query instruction is added by FastEmbed `query_embed`. In the installed fastembed 0.10 `OnnxTextEmbedding.query_embed` just calls `embed` (no instruction prefix). The adapter follows the plan (calls `query_embed`) and adds no prefix; if Recall@5 on the laptop is low for dense, a prefix is a one-line follow-up (needs a plan amendment).
- Beyond the plan, from fail-loudly: `embed_chunks` also refuses duplicate point ids in its input, `evaluate` refuses a golden question whose part has no chunk in the corpus (it could only score 0), `load_*` refuse duplicate JSON keys.
- `eval.recall` and `ingest.embed` share `read_lines` / `parse_json_line` (public helpers in `ingest/embed.py`).

## Fix lines
None (first build round, no listed IDs). Change requests raised: none. CR-1 readings a-g all hold in the locked tests as built.


## Fix round 1 (D1, D2, O1, O2, O3)
Inputs re-read: DEV_PIPELINE §3, §6, §14; plan.md (§3 Lessons, §10 Amendment 1); pipeline.md (CR-1, CR-2 accepted); test-report.md (Verify attempt 1, Regressions for D1 D2, Amendment 1 tests); locked tests. Files touched: `ingest/embed.py`, `eval/recall.py` only (no test, probe, plan or pcheck edit; `snapshot` not run). Evidence: `evidence/coder-fix1/*.txt` (each ends with `exit N`).

### Design
- One set of whole-item validators in `ingest/embed.py` (`check_dense_tuple`, `check_sparse_vector`, `check_embedded_chunk`, `check_query_vectors`) built on the same rules as `load_chunks` (`_record_problem`), `_dense_vector` and `SparseVector.from_pairs`; `eval/recall.py` calls them in `search`, `is_hit`, `evaluate` (corpus once, before any question is embedded; each query vector the embedder returns), `recall_at_k` (via `evaluate`).
- One identity-field check `identity_problem` (exact non-empty str, no U+0000-U+001F / U+007F) used by `_record_problem` (so `load_chunks` and `embed_chunks`), `point_id` and the EmbeddedChunk validator. One digits grammar `parse_whole_number` used by `QUERY_CACHE_SIZE` and `--k` (argparse type, so it fails before any model load).
- Scores are checked finite (`_finite`) in the dense (NumPy, overflow warnings silenced and reported as error) and BM25 rankings, so hybrid and every entry point inherit it. `normalize_query` checks the raw length first; `QueryEmbedder.embed` goes through it before the cache lookup.

### Causes
- Cause (D1): the build validated that each stored vector value was finite but treated the scores computed from them as always finite; finite floats overflow in a dot product or BM25 sum (inf, NaN), and sorting NaN keys gave an order that depends on corpus order. The ranking functions now refuse a non-finite score at the one place scores are made.
- Cause (D2): `EmbeddedChunk` / `QueryVectors` are plain dataclasses that anything can build, and `_check_corpus` checked only the class and duplicate ids, not the record, vectors or sparse part (L6 was applied to file and backend input but not to built objects); `search` did not check `query` beyond its class, and `is_hit` read results unchecked. Whole-item validators now live next to the loaders and every public function taking such items calls them, corpus before any embedding.
- Cause (O1): plan §4 specified `point_id` as a `\x1f` join of three fields but the field check only required "non-empty str", so the separator character could appear inside a field and make two identities hash alike; the same check was written separately in `_record_problem` and `point_id`. One `identity_problem` now rejects control characters for all paths.
- Cause (O2): the length limit (L5) was applied to the normalized query, after `" ".join(query.split())` had already processed the whole raw string, and after the cache key was built. The check now runs on the raw text first, in `normalize_query`.
- Cause (O3): `--k` used argparse `type=int`, Python's int grammar (non-ASCII digits, `_`, `+`) instead of the grammar already chosen for `QUERY_CACHE_SIZE` (L1: no coercion of unvalidated text); the shared `parse_whole_number` now serves both and runs as the argparse type.
- Where else the classes occur (checked): finite-score check covers dense, sparse and hybrid and thus `evaluate` / `recall_at_k`; item validation covers `search`, `is_hit`, `evaluate`, `recall_at_k` (`rrf` and `load_golden` already validate their inputs whole); identity check covers `load_chunks`, `embed_chunks`, `point_id`, `EmbeddedChunk` validation; the digits grammar covers the env var and the CLI (`ingest.embed` CLI has no numeric option).
- Not a plan error beyond CR-2 (O1, O2 already accepted as plan-level).

### Handover checks (real output in `evidence/coder-fix1/*.txt`)
| Check | Command | Result |
|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py` | `1380 passed, 2 deselected`, exit 0 |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | `1753 passed, 2 deselected`, exit 0 |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py` | `2 passed, 391 deselected`, exit 0 |
| probes | `python -I docs/plans/pcheck.py probes` | `Probes OK (49 passed)`, exit 0 |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-embeddings` | `Scope OK (9 allowed paths)`, exit 0 |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | `Snapshot OK (56 locked, lock a1f704f51094)`, exit 0 |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-embeddings` | `4063 added lines, 0 secret hits, 5 review hits`, exit 0 (review hits are in Tester files: tempfile in a probe, `except Exception` in tests/test_recall.py; none in Coder files) |
| full suite (extra) | `python -m pytest -q -p no:cacheprovider` | `2305 passed, 53 deselected`, exit 0 |

Change requests raised: none. Model tests and the CLIs against real models remain laptop-only (Hugging Face 403 here).


## Build 3 (D3, V2-O2)
Inputs re-read: DEV_PIPELINE §3, §6, §14; plan.md (§3 Lessons, §6, §10); pipeline.md; test-report.md (Verify attempt 2, Regressions for D3, V2-O2); `evidence/coder/saved/PROGRESS.md`; locked tests. Files touched: `eval/recall.py`, `ingest/embed.py` only (no test, probe, plan or pcheck edit; `snapshot` not run). Evidence: `evidence/coder-fix2/*.txt` (each check ends with `exit N`).

### Design
- Dense scores come from `_row_scores`: exact element-wise IEEE products `row * query`, then each row summed on its own by `np.add.reduce(..., axis=1)` (a fixed reduction along the row, in blocks of 2048 rows only to bound memory). A row's score depends only on its own values, not on its position, the block, or the other rows. No BLAS matrix product is used any more.
- `evidence/coder-fix2/position_check.py` (output `position_check.txt`): 300 random 384-dim rows, each scored alone and at two positions in corpora of 2..5000 rows (block edges 2047-2049 included): 0 mismatches.
- `cache_size_from_env`: `environ` must be a `collections.abc.Mapping` (None -> `os.environ`), else `EmbedError`; a present `QUERY_CACHE_SIZE` goes to `parse_whole_number` as is, which refuses anything but an exact `str` (so a present None is an error, not "unset").

### Causes
- Cause (D3): the plan said "ties broken by chunk_id ascending" but the build scored all rows with one BLAS matrix-vector product, whose rounding depends on a row's offset and the kernel's blocking, so bit-identical vectors got different scores and the tie-break never ran; the existing tie tests used exactly representable vectors and could not show it. Scores are now made per row from the row's own values only.
- Cause (V2-O2): `cache_size_from_env` used `environ.get(...)` on whatever it was given (L1: input type not checked, AttributeError escaped) and treated a present `None` value as "unset" through `.get(...) is None`. It now checks the Mapping type and tests key presence, then validates the value as an exact `str`.
- Where else the class occurs (checked): sparse BM25 sums a per-document Python `sum` in query-term order over exact dict lookups, and idf depends only on integer document frequencies, so position-independent (R9-R12 sparse controls pass); RRF uses exact `Fraction` arithmetic with a first-appearance tie order that comes from already chunk_id-ordered rankings; sorting keys are `(-score, chunk_id, point_id)`. Other env/Mapping inputs: `cache_size_from_env` is the only function reading an environment mapping (`QueryEmbedder` calls it with None).

### Handover checks (real output in `evidence/coder-fix2/*.txt`)
| Check | Command | Result |
|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py` | `1461 passed, 2 deselected`, exit 0 |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | `1834 passed, 2 deselected`, exit 0 |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py` | `2 passed, 447 deselected`, exit 0 |
| probes | `python -I docs/plans/pcheck.py probes` | `Probes OK (54 passed)`, exit 0 |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-embeddings` | `Scope OK (9 allowed paths)`, exit 0 |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | `Snapshot OK (61 locked, lock 9537ca491b7b)`, exit 0 |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-embeddings` | `4900 added lines, 0 secret hits, 5 review hits`, exit 0 (all in Tester files) |
| timing | `python docs/plans/2026-12-18-embeddings/evidence/coder-fix2/perf_search.py` (20,000 chunks, 2 parts, 40 sparse terms each; one `search`, top_k 5, part of 10,000) | dense 1.52 s, sparse 1.37 s, hybrid 1.98 s (validation alone 1.75 s); under the 5 s limit |

Change requests raised: none. Model tests and the CLIs against real models remain laptop-only (Hugging Face 403).
