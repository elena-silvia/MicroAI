# Review: embeddings (step 6, phase A)

## Round 1

### Verdict
**APPROVE.** There are no blocker or major findings. There are 2 minor findings and 3 nits (R1-1 to R1-5). They go to G2 as known limits or follow-ups; none needs a fix round. D4 and V3-O1 are known limits accepted under CR-3 and are not raised again.

### Reviewed tree
- Base `b08e02aa5b15f2f68dc06477eee5190d7fe8f1bc` (branch `main`). The change is still uncommitted: `M .env.example`, `M pyproject.toml`, new `ingest/embed.py` (599 lines), `eval/__init__.py`, `eval/recall.py` (295 lines), `eval/golden_retrieval.jsonl`, `tests/test_embed.py`, `tests/test_embed_model.py`, `tests/test_recall.py`, and `docs/plans/_probes/embeddings/` (22 probes).
- Lock: the brief expects `c84d27c062ee`. The anchor found `ANCHOR OK (lock c84d27c062ee, 66 files)`.
- Reviewer: fresh sub-agent, 2026-12-18. I edited no code, tests, probes or plan, and made no commit. My scratch scripts are in `/tmp/rv1/`, outside the repo.

### Pass 1 cold findings
These notes were written before I opened `impl-log.md` or `test-report.md`. My inputs were `plan.md` (including §10 amendment 1), `pipeline.md` (CR-1, CR-2, CR-3), `LESSONS.md`, DEV_PIPELINE §14, the tracked diff and the untracked new files.

1. **Correctness.** `load_chunks`, `point_id`, `embed_chunks`, `QueryEmbedder`, `cache_size_from_env`, `search`/`rrf`/`is_hit`/`evaluate` match plan §2 and §4, including amendment 1:
   - control characters are refused through one `identity_problem`;
   - the raw query length is checked before normalisation, in `normalize_query`;
   - `--k` uses `parse_whole_number` as the argparse type.
   
   Other details:
   - BM25 IDF is `ln(1 + (N − df + 0.5)/(df + 0.5))` over the part-filtered corpus, which is the formula of Qdrant's IDF modifier.
   - RRF uses exact `Fraction` arithmetic.
   - Dense scores are per-row `np.add.reduce(block * q, axis=1)`, which is independent of row position (the D3 fix).
   - The LRU is an `OrderedDict` under a `Lock`. Backends are called outside the lock, a miss is counted before the call, and a failure is never stored.
2. **Silent failures.** None found. Every reject path raises `EmbedError`. `json.loads` errors and `RecursionError` are wrapped, duplicate JSON keys are refused, and over-long lines are refused before decoding (`readline(MAX_LINE_BYTES + 3)`). Non-finite scores raise instead of being sorted.
3. **Constraints:**
   - No query text reaches a log. The log format holds counters only. Error messages never include the query, and the eval CLI prints question ids, not question text.
   - No secrets. `.env.example` gains only `QUERY_CACHE_SIZE=1000`.
   - No new dependency. `fastembed` is already in `requirements-runtime.txt`. `numpy` arrives with it, as plan §8 states, although `eval/recall.py` imports it directly.
   - `fastembed` is imported only inside `load_backends()` (`ingest/embed.py:567`).
4. **Real-FastEmbed adapter vs installed fastembed 0.10.0** (`/usr/local/lib/python3.13/site-packages/fastembed`):
   - Constructors `TextEmbedding(model_name=...)` and `SparseTextEmbedding(model_name=...)` exist. `BAAI/bge-small-en-v1.5` is listed at dim 384 (`text/onnx_embedding.py:81`) and `Qdrant/bm25` is listed (`sparse/bm25.py:61`).
   - `embed(documents, batch_size=256, parallel=None, **kw)` accepts the keyword `batch_size` for both classes.
   - `query_embed(query: str | Iterable[str])` yields one item for a `str`.
   - `SparseEmbedding` has the attributes `.indices` (int64 ndarray) and `.values`.
   - Bm25 `query_embed` yields `values = np.ones_like(int64)`, so its values are int64, not float. `_is_number` accepts NumPy integers through `numbers.Real`, so they become `1.0`.
   - Token ids are `abs(mmh3.hash)` ≤ 2^31, which fits the `0..2^32−1` check. A stopword-only query gives empty arrays, which become an empty `SparseVector`.
   - I checked this by running the two adapter classes against fake models that return real `fastembed.sparse.SparseEmbedding` objects and float32 ndarrays (`/tmp/rv1/adapter_check.py`). `embed_chunks` handled 70 records in 3 batches, and `QueryEmbedder` and hybrid `search` worked end to end. Output types were Python `float`/`int`. The only gap is the query instruction (R1-1).
5. **Design fit and readability.** The work is split clearly: everything about vectors is in `ingest/embed.py` and the evaluation is in `eval/recall.py`. Sections are labelled, and the docstrings state the contract. 599 and 295 lines is a reasonable size for a CV project. The density comes from validation that the plan requires (L1/L5/L6), not from abstraction. Some redundancy was left behind by three patch rounds (R1-3).
6. **Dead or redundant code.** See R1-3. Nothing is unreachable in a harmful way.
7. **Lessons.** L1, L5 and L6 are followed (table below). L5 has one small gap at a trusted boundary (R1-4). L2, L3 and L4 do not apply: see the table for why the sparse "rank only chunks sharing a term" rule and the part filter are not L3 content filters. Plan §3 missed no lesson.

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| anchor | `python -I /tmp/rv1anchor/anchor.py docs/plans/2026-12-18-embeddings c84d27c062ee` (fresh copy of the brief's script) | 0 | `ANCHOR OK (lock c84d27c062ee, 66 files)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-embeddings` | 0 | `Scope OK (9 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | 0 | `Snapshot OK (66 locked, lock c84d27c062ee)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-embeddings` | 0 | `5388 added lines, 0 secret hits, 5 review hits`. Every hit is in a Tester file (reviewed below). |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (59 passed)` |
| locked ×3 | `python -m pytest -q -p no:cacheprovider --basetemp=<fresh> tests/test_embed.py tests/test_recall.py` | 0, 0, 0 | `1461 passed, 2 deselected` in each run |
| focused | `… tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | 0 | `1834 passed, 2 deselected` |
| samples | `python -m pytest -q -p no:cacheprovider --basetemp=<fresh> -m samples` | 0 | `37 passed, 2402 deselected` |
| full suite | `python -m pytest -q -p no:cacheprovider --basetemp=<fresh> --junitxml=/tmp/rv1/full.xml` | 0 | `2386 passed, 53 deselected` |
| reconciliation | junit ids vs `evidence/tester/baseline.xml` | n/a | Baseline has 925 ids: 0 missing, 0 changed status, and 1461 new ids (1014 `test_embed`, 447 `test_recall`). 925 + 1461 = 2386. Deselected 53 = 47 at baseline + 2 samples + 4 model. |
| model | `python -m pytest -q -p no:cacheprovider -m model -x` | 1 | **Cannot run here.** `test_t17_dense_dim_unit_norm_deterministic` fails because huggingface.co returns 403 to the agent proxy. It is expected to run on the laptop. |
| adapter check (extra) | `python -I /tmp/rv1/adapter_check.py` | 0 | Real `SparseEmbedding` and float32 shapes pass through the adapters, `embed_chunks`, `QueryEmbedder` and `search` |
| golden pages (extra) | `python -I /tmp/rv1/golden_pages.py /home/claude/microai` | 0 | Each of the 20 expected pages holds the key terms of its question in `data/parsed/*.json`. For example nxp-10 p.639 has Table 627 with USART 3 at `0x4008 9000h`, nxp-09 p.632 has "16 entries each", and esp-01 p.947 has `UART_MEM_CONF_REG` and `RX_SIZE`. The expected `register_name` appears on its page for all 11 questions that have one. |
| vendor overlap (extra) | 6-word overlap of each question against all parsed sample text and table cells (stricter than T16's 8 words) | 0 | No overlaps |

Constraint review hits:
- `tempfile` in `probe_json_line_edges.py` and `probe_record_caps.py`: pcheck runs each probe with `TMPDIR` set to its own temp directory (`pcheck.py:196`). Harmless.
- `except Exception` in `tests/test_recall.py:825`: this is the D2-class checker, which reports any non-`EmbedError` exception as a defect. Justified.

### AC table
| AC | Tests | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 (+ amend. 1) | T1, T2 (parametrised bad variants, file:line regex), M1, T3 (duplicates within and across files, same file twice, over-cap line in bytes, multibyte), M2, M3 (paths types), A1/A4/A5 (control chars at start/middle/end of each identity field; `\x1f` collision pair; other Unicode accepted), `probe_record_caps`, `probe_json_line_edges` | Yes. Records come from the real `Chunk(...).to_dict()`, and each test asserts the exact error class and location. | Yes |
| AC2 (+ amend. 1) | T4 (deterministic, same in a subprocess, valid UUID, changes per identity field, independent of other fields, bad, missing and non-dict input raise), A2 | Yes | Yes |
| AC3 | T5 (order, `type(...) is tuple`, all `float`/`int`, sorted sparse, `ceil(n/bs)` calls), T6 (wrong count, 383/385 dims, NaN/inf, bool, str, bad index cases, length mismatch), T6 "no partial result", M4, M10, A3 | Yes | Yes |
| AC4 (+ amend. 1) | T7 (whitespace variant is a hit with no backend call, case kept, exact LRU sequence at capacity 2, failure and exception not cached, size 0, `clear`), T8, M5, M6, M8 (concurrency), A6 to A8 (raw length before normalisation, at the cap and one over, not served from cache, no backend call) | Yes | Yes |
| AC5 | T9 (valid and invalid table, including `+5`, `٣`, `５`, `1_000`), R13 to R15 (Mapping types) | Yes. D4 (`os.environb` or a lying Mapping) is a CR-3 known limit. | Yes |
| AC6 | T10: exact `stats()` dicts, INFO records on `microai.embed`, and no secret word in message, args or any record attribute | Yes | Yes |
| AC7 (+ amend. 1) | T13 (hand-computed RRF, part filter, IDF and doc weight, IDF over the part-filtered corpus, hybrid = RRF), T14 (inclusive page bounds, register match, hand-computed recall per mode), T15, M11, M12, R1 to R12 (non-finite scores, forged items, tie order under permutations), A9/A10 (`--k` grammar, rejected before backends load) | Yes | Yes |
| AC8 | T16 shape (20 questions, 10 per chip, page ranges, ≥ 6 by register name and the name appears in the question), T16 registry, T16 no 8-word copy (samples), M13 targets exist in chunked samples | Yes. I confirmed the golden pages independently (Checks). | Yes (samples) |
| AC9 | T17 (`tests/test_embed_model.py`, `model`): dim 384, unit norm, deterministic, BM25 not empty for a register name, real chunk files embed | The assertions match AC9. | **Not runnable here** (HF 403). Laptop only. The `python -m eval.recall` table is also laptop only. |
| AC10 | T12 subprocess test (no `fastembed` or `onnxruntime` in `sys.modules`), `probe_import_light` | Yes | Yes |

### Lessons
| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 | yes | yes | `check_int` is an exact `type(...) is int` check for `batch_size`, `cache_size`, `top_k`, `k`, `rrf(k)`. Queries must be exact `str`, and a `str` subclass is refused. Env and `--k` values use the ASCII-digit regex, and `int()` only runs on checked digits. Tests: T11, M3, M11, M12, T9, A9. |
| L5 | yes | yes (one nit, R1-4) | Each cap is checked where the value is read: line ≤ 1 MiB before decoding; ≤ 200,000 records across files (read at call time); ≤ 100,000 sparse entries before copying; index range; cache size; raw query ≤ 2000 characters before `split()`; `top_k` 1..100; `batch_size` 1..1024. |
| L6 | yes | yes | Records go through `_record_problem` whole before any value is read, in both `load_chunks` and `embed_chunks` before the first backend call. Backend rows are checked whole. Golden records go through `_golden_problem`. Built `EmbeddedChunk` and `QueryVectors` objects are checked again in `search`, `is_hit` and `evaluate` (the D2 fix). |
| L2 | no | n/a | Code does not read Docling output, only chunk JSONL |
| L3 | no | n/a | Nothing is dropped from content. The part filter and the "sparse ranks only chunks that share a term" rule are retrieval semantics (as in a sparse index), not heuristics, and an unknown part raises in `evaluate`. |
| L4 | no (borderline) | n/a | No new output serialiser. `EmbeddedChunk.record` is the input dict unchanged, and T5 asserts `ec.record == rec`. |

Plan §3 missed no lesson.

### Findings
| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R1-1 | minor | plan §3 "Files read" and §4 Approach; `ingest/embed.py:542-543` | The plan says "the bge query instruction is added by `query_embed`". In fastembed 0.10 this is false. `TextEmbedding.query_embed` delegates to `TextEmbeddingBase.query_embed`, which runs `self.embed([query])` with no prefix. The model description says only "Prefixes for queries/documents: not so necessary". As a result, laptop Recall@5 for dense and hybrid measures bge-small without its retrieval instruction ("Represent this sentence for searching relevant passages: "). The code follows the plan. The Coder raised this in `impl-log.md` ("Findings for the Orchestrator"), but `pipeline.md` does not record it as a decision or known limit. | `fastembed/text/text_embedding_base.py:47-62`, `text/onnx_embedding.py:81-86` | Record it at G2 as a known limit or decision. If laptop dense recall is weak, plan a follow-up (step 8) that measures with and without the instruction. Instruction text never goes on documents. Not a lesson candidate (nothing fixed), but it is a plan-accuracy note: library behaviour that the plan claims should be read from the installed source. |
| R1-2 | minor | `ingest/embed.py:535-570` (`_FastEmbedDense`, `_FastEmbedSparse`, `_first`, `load_backends`), `ingest/embed.py:575-595` (`main`) | No test in the default suite covers the real adapter classes, the `ImportError → EmbedError` path of `load_backends`, or the `ingest.embed` CLI. They run only in `-m model` on the laptop, and the CLI is not run at all. The eval CLI is covered with patched `load_backends` (A9/A10). The adapters are correct against 0.10.0: I exercised them with real `SparseEmbedding` objects in `/tmp/rv1/adapter_check.py`, and the Coder's `numpy-sim.txt` found the same. But a fastembed upgrade that renamed an attribute or changed the `query_embed` shape would show up only on the laptop. | grep: no test references `_FastEmbed*` or `ingest.embed.main`. The test-report attack matrix row "entry paths (not testable here)" agrees. | Make running `python -m pytest -q -m model`, `python -m ingest.embed` and `python -m eval.recall` on the laptop a condition of G2 acceptance, and paste the output into the handoff. Later, a test CR could add a unit test that injects a fake `fastembed` module (`monkeypatch.setitem(sys.modules, "fastembed", ...)`) returning real `SparseEmbedding` and float32 arrays, plus a missing-module case. |
| R1-3 | nit | `eval/recall.py:150-151, 153`; `ingest/embed.py:114, 151, 409, 440 + 452` | Redundant code left from three patch rounds:<br>• `_dense_ranking`'s dimension check can never fire, because the query and every item were already checked at exactly 384.<br>• `_finite(float(s), …)`: `s` is already a `float`.<br>• `_is_number` and the `from_pairs` index check test the type name for `"bool"`/`"bool_"`, but `np.bool_` is neither `numbers.Real` nor `numbers.Integral` (checked), so the `isinstance(x, bool)` part alone is enough.<br>• `check_embedded_chunk` checks for a non-empty `point_id`, which the equality check on the next line already covers.<br>• `embed_chunks` computes `point_id(rec)` twice per record. | Code read; `python -c "isinstance(np.bool_(True), numbers.Real)"` → False | Optional tidy in a later debt task. It does not change behaviour, and the locked tests and probes guard every path. |
| R1-4 | nit | `ingest/embed.py:218-222` (`_rows`) | `_rows` calls `_sequence(..., out)` with no `max_len`, so it copies all of a backend's output before comparing the count. L5 says to check sizes where they are read. The backend is code inside the process (FastEmbed), and the count equals the batch size (≤ 1024), so the real risk is negligible. | Code read | Pass `expected` as `max_len` (one argument) in a later tidy. |
| R1-5 | nit | `ingest/embed.py:570` (`load_backends`) | No `cache_dir` is passed, so FastEmbed stores the models under `tempfile.gettempdir()/fastembed_cache` unless `FASTEMBED_CACHE_PATH` is set (`fastembed/common/utils.py define_cache_dir`). On the laptop, the models are downloaded again whenever the OS clears its temp folder. This is not a defect of the plan's contract. | Installed fastembed source | Mention `FASTEMBED_CACHE_PATH` in the handoff's laptop restore steps. A code change can wait for phase B or step 8. |

### Earlier findings resolved?
This is Round 1, so there are no earlier review findings. From reading `impl-log.md` and `test-report.md`, the earlier Verify items are resolved:

| Item | Cause line | Fix in tree | Locked regressions / probes |
|---|---|---|---|
| D1 (non-finite scores) | Present; matches the code | `_finite` in the dense and sparse rankings | R1 to R4 |
| D2 (forged items) | Present; matches the code | `check_embedded_chunk`, `check_query_vectors`, `_check_corpus`, `is_hit` | R5 to R8 |
| O1 to O3 (amendment 1) | Present; matches the code | `identity_problem`, raw-length check in `normalize_query`, `_k_arg` | A1 to A10 |
| D3 (BLAS tie order) | Present; matches the code | `_row_scores` | R9 to R12, 3 probes |
| V2-O2 | Present; matches the code | Mapping check in `cache_size_from_env` | R13 to R15 |

Each cause names the real gap: score finiteness, validation of built objects, a separator inside identity fields, the order of the length check, the int grammar, and BLAS rounding by row position. D4 and V3-O1 remain the CR-3 known limits.

Lesson candidates for G2 (the Orchestrator decides):
- D2 extends L6 to built dataclass objects.
- D3 could become an `eval/` rule: tie-break determinism must not rely on BLAS scores.

### Checked, no issues
- No query text in logs: format strings and all `EmbedError` messages reached from a query (`normalize_query`, `_dense_vector(..., "query")`, `_sparse_vector`) carry no query text. The eval CLI prints ids only.
- No secrets. No `.env` read. `.env.example` has no value besides the documented default.
- `pyproject.toml`: the `model` marker is registered and excluded by default, following the existing `integration`/`samples` pattern. A `-m model` on the command line overrides `addopts`.
- fastembed is not imported at module level (T12, `probe_import_light`). `numpy` is imported at the top of `eval/recall.py`, which plan §8 allows.
- JSON safety: `RecursionError` is wrapped, duplicate keys are refused, decoding is UTF-8 only, and a directory or missing file raises `EmbedError`.
- Thread safety of the LRU: counters and the dict are changed only under the lock, and two concurrent misses on the same key at worst embed twice (M8, `probe_concurrent_cache`).
- RRF: exact arithmetic, and the tie rule is first appearance (V3-O1 wording is a known limit).
- Golden file: 20 questions, 10 per part, 11 by register name, every page inside the sample ranges, written in our own words (no 6-word overlap), and each page holds its subject.
- Evidence folders and `eval/__pycache__/` are ignored (`.git/info/exclude`, `.gitignore`). `data/parsed/` stays git-ignored (§14 rule 1).
- Scope: only the 9 plan §5 paths plus Tester probes changed.
