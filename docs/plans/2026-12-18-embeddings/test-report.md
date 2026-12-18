# Test report: embeddings (step 6, phase A)

## Baseline
- **Base:** `b08e02aa5b15f2f68dc06477eee5190d7fe8f1bc` (untouched tree; only the task folder was untracked)
- **Command:** `python -m pytest -q -p no:cacheprovider --basetemp=/tmp/emb_base --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester/baseline.xml`
- **Result:** exit 0 · `925 passed, 47 deselected in 9.14s` · existing failures: none
- **Evidence:** `evidence/tester/baseline.txt`, `evidence/tester/baseline.xml`
- **Environment notes:** Python 3.13; `fastembed 0.10.0`, `tokenizers`, `numpy 2.5.3` are installed in this workspace, but Hugging Face downloads are blocked (403), so no real model can load here.

## Attack matrix
Entry points: `load_chunks`, `point_id`, `embed_chunks`, `SparseVector.from_pairs`, `normalize_query`, `cache_size_from_env`, `QueryEmbedder(...)/.embed/.stats/.clear`, `load_backends`, `ingest.embed.main` (CLI), `eval.recall.load_golden/search/rrf/is_hit/recall_at_k/main` (CLI), module import (AC10), the committed golden file.

| Class | Attack | Entry points | Tests / probes |
|---|---|---|---|
| entry paths | every public function reached directly; `QueryEmbedder(cache_size=None)` reaches the env parser; `recall_at_k` reaches `QueryEmbedder.embed` + `search` + `is_hit`; `embed_chunks` is a second record entry point (records not from `load_chunks`) | all | T1–T16, M10, M12; `probe_l1_type_matrix` |
| entry paths (not testable here) | `load_backends()`, `ingest.embed.main`, `eval.recall.main` need real FastEmbed models (HF 403 in the workspace) | CLI, backends | T17 (laptop, `-m model`); CLIs: manual laptop smoke check (plan AC9) |
| tampering / forgery | bare `str`/`bytes` given as `paths` (iterated per character; files named after each character exist); str subclass with a custom `split()` as query; same file listed twice; chunk_id reused across files; a record with extra / missing keys | `load_chunks`, `QueryEmbedder.embed` | M3, M5, T3, T2 |
| malformed input | wrong types per field (bool-for-int, float/str page, NaN page, list/None/int in str fields, `section_path` str or with non-str), blank / whitespace lines, invalid JSON, non-object JSON, non-UTF-8 bytes, directory path, missing file; backend rows with wrong count/dim, NaN/±inf/bool/str/None, non-list output; sparse pairs malformed; golden records with missing/extra/unknown keys, bad page, blank question | `load_chunks`, `embed_chunks`, `from_pairs`, `QueryEmbedder.embed`, `load_golden` | T2, M1, T3, T6, M4, M6, T8, T15; `probe_sparse_invariants` |
| ordering | records across 2 files keep order; batching preserves order; unsorted sparse indices sorted; LRU recency refreshed by a hit (not FIFO); RRF tie order deterministic; search deterministic | `load_chunks`, `embed_chunks`, cache, `rrf`, `search` | T1, T5, T7, T13; `probe_lru_model`, `probe_search_invariants` |
| type and value edges | `page_start > page_end`, page 0; sparse index `2^32-1` ok / `2^32` and `-1` rejected; integral float index `1.0` rejected; env `"007"`, `" 250 "`, `"+5"`, `"٣"`, `"５"`, `"1_000"`, `"1e3"`, `"10.0"`, `"0x10"`, NUL; query case kept, unicode whitespace collapsed; page range inclusive at both ends; register name case-sensitive | all | T2, M4, T9, M6, T14; `probe_env_grammar` |
| budget and caps | `MAX_LINE_BYTES` (+100 bytes rejected; multibyte line over the limit in bytes but under in chars rejected; ~MAX−64 accepted); `MAX_RECORDS` counted across files; `MAX_SPARSE_ENTRIES` exact/+1; `MAX_QUERY_CHARS` exact/+1; `QUERY_CACHE_SIZE` 100000/100001; `batch_size` 1/1024 ok, 0/1025 rejected; `top_k` 1/100 ok, 0/101 rejected; backend call count = ceil(n/batch_size) | `load_chunks`, `from_pairs`, `QueryEmbedder`, `embed_chunks`, `search`, `recall_at_k` | T3, M2, M4, T8, T9, T11, M3, T5, M12; `probe_record_caps` |
| leaks | query text in any log record (message, args, extra attributes) on hit, miss, cache-off and failing queries | `QueryEmbedder.embed` | T10; `probe_query_log_leak` |
| concurrency | 8 threads × 300 lookups at capacity 3: no exception, counters consistent, results identical to single-thread | `QueryEmbedder` | M8 |
| failure handling | failed embed (bad output or backend exception) not cached; a bad second batch raises (no partial list) | `QueryEmbedder.embed`, `embed_chunks` | T7, T6 |
| retrieval semantics | part filter (also for IDF: IDF over the part-filtered corpus); IDF actually applied; doc weight applied; hybrid really fuses (RRF k=60) rather than picking one list; `recall_at_k` per-mode values hand-computed | `search`, `rrf`, `recall_at_k`, `is_hit` | T13, T14 |
| golden data integrity | 20 rows, 10 per chip with registry `doc_id`/`part`, pages in range, ≥ 6 by register name and the name appears in the question; no 8-word run copied from vendor text; every expectation reachable in the chunked samples (page + register_name) | committed `eval/golden_retrieval.jsonl` | T16, M13 (`samples`) |
| legacy | existing modules unchanged; full suite must stay 925 passed (+ new tests) | whole suite | Verify full-suite reconciliation |
| **lesson L1** | bool / float / str / None / bytes / list for every public int (`batch_size`, `cache_size`, `top_k`, `k` of `rrf` and `recall_at_k`) and str (`query`, `part`, `mode`, identity fields) argument; env value never coerced with `int()` | `embed_chunks`, `QueryEmbedder`, `search`, `rrf`, `recall_at_k`, `point_id`, `normalize_query`, `cache_size_from_env` | T11, M3, M11, M12, T4, T8, M5, M6, T9; `probe_l1_type_matrix`, `probe_env_grammar` |
| **lesson L5** | every number that sizes work checked where read: line bytes, total records across files, sparse entries, sparse index range, query chars, cache size, `batch_size`, `top_k` | `load_chunks`, `from_pairs`, `QueryEmbedder`, `embed_chunks`, `search` | T3, M2, M4, T8, T9, T11, M3; `probe_record_caps` |
| **lesson L6** | whole-structure validation before use, always raising `EmbedError`: each chunk record (exact key set and field types, on BOTH `load_chunks` and `embed_chunks`), each backend output (count, row shape, dim, finiteness, sparse pair shape), each golden record (key sets of record and `expect`, types, duplicate ids), `point_id` input (non-dict, missing key) | `load_chunks`, `embed_chunks`, `QueryEmbedder.embed`, `load_golden`, `point_id` | T2, M1, M10, T6, M6, T15, T4 |

Not attacked (by design or out of scope): `\x1f` inside `doc_id`/`revision`/`chunk_id` could make two different triples share a point id — the plan §4 formula fixes this separator, and the chunker never emits `\x1f`; Qdrant (phase B).

## Red

### Files (Tester-owned, plan §5)
- `tests/test_embed.py` — T1–T12, M1–M6, M8, M10 (fake backends)
- `tests/test_recall.py` — T11 (search), T13–T16, M3, M11–M13 (`T16 no-copied-text` and `M13` are marked `samples`)
- `tests/test_embed_model.py` — T17, module-level `pytestmark = pytest.mark.model` (laptop only)
- `eval/golden_retrieval.jsonl` — 20 questions (10 `ESP32-S3` / `esp32s3-trm` pages 935–960, 10 `LPC55S69` / `lpc55s6x-um` pages 630–650), 11 with `register_name` (6 ESP: `UART_MEM_CONF_REG`, `UART_CONF0_REG`, `UART_CONF1_REG`, `UART_SWFC_CONF0_REG`, `UART_IDLE_CONF_REG`, `UART_CLKDIV_REG`; 5 NXP from the `(NAME, offset 0x..)` table captions: `CFG`, `OSR`, `ADDR`, `BRG`, `CTL`). Each expected page was read from `data/parsed/*.json` (`prov[].page_no`) and cross-checked: chunking each sample at three budgets (512/350, 300/200, 150/100, fake word counter) gives a chunk of that doc covering the page, with that `register_name`, whose text holds the answer terms (0 misses). Questions are our own words; no 8-word run is shared with the sample text.
- Probes `docs/plans/_probes/embeddings/`: `probe_import_light`, `probe_lru_model`, `probe_env_grammar`, `probe_sparse_invariants`, `probe_record_caps`, `probe_l1_type_matrix`, `probe_query_log_leak`, `probe_search_invariants` (no model downloads; each < 0.6 s).

### Per ID (run 1; runs 2 and 3 identical)
| ID | Test(s) | AC / lesson | Count | Result on Base | Expected reason? |
|---|---|---|---|---|---|
| T1 | `test_t1_load_chunks_two_files_order_kept` | AC1 | 1 | FAIL ImportError | yes |
| T2 | `test_t2_bad_record_raises_naming_file_and_line[*]`, `test_t2_embed_error_is_value_error` | AC1, L6 | 17 | FAIL ImportError | yes |
| T3 | duplicates within/across files, same file twice, line > MAX_LINE_BYTES (ASCII and multibyte), empty paths, missing file, directory / non-UTF-8 | AC1, L5 | 9 | FAIL ImportError | yes |
| T4 | deterministic UUID5 (+ subprocess), changes per identity field, independent of others, bad/missing fields, non-dict | AC2, L1, L6 | 28 | FAIL ImportError | yes |
| T5 | order/types/batching, batch counts, default 32, tuple rows | AC3 | 8 | FAIL ImportError | yes |
| T6 | bad dense (14 kinds), bad sparse (17 kinds), bad 2nd batch | AC3, L5, L6 | 32 | FAIL ImportError | yes |
| T7 | whitespace hit, case miss, LRU at capacity 2, failure / exception not cached, size 0, clear, env capacity | AC4 | 8 | FAIL ImportError | yes |
| T8 | bad queries, length cap | AC4, L1, L5 | 9 | FAIL ImportError | yes |
| T9 | env table valid/invalid, `None` → `os.environ`, bad env fails `QueryEmbedder` | AC5, L1 | 24 | FAIL ImportError | yes |
| T10 | stats + INFO logs on `microai.embed` without query text | AC6 | 1 | FAIL ImportError | yes |
| T11 | `batch_size`, `cache_size`, `search` argument matrices | L1, L5 | 26 | FAIL ImportError | yes |
| T12 | import without fastembed/onnxruntime (subprocess); constants | AC10 | 2 | FAIL (subprocess `ModuleNotFoundError: ingest.embed`; constants ImportError) | yes |
| T13 | rrf hand-computed, k effect, ties; search dense/part filter/top_k; IDF; IDF over part; doc weight; hybrid fusion; determinism | AC7 | 10 | FAIL ImportError | yes |
| T14 | `is_hit` rules; `recall_at_k` hand-computed (dense 0.8 / sparse 0.4 / hybrid 0.6); k=4 → 1.0 | AC7 | 3 | FAIL ImportError | yes |
| T15 | `load_golden` valid, 21 bad-record kinds, duplicate id, missing/empty file | AC7, L6 | 24 | FAIL ImportError | yes |
| T16 | golden shape, registry match, no copied vendor text (`samples`) | AC8 | 3 | FAIL ImportError (via `load_golden`) | yes |
| T17 | real dense dim/norm/determinism, BM25 non-empty, real `QueryEmbedder`, real chunk files | AC9 | 4 | FAIL ImportError | yes |
| M1 | 22 wrong field types | AC1, L6 | 22 | FAIL ImportError | yes |
| M2 | line just under limit loads (green control after build) | L5 | 1 | FAIL ImportError | yes |
| M3 | `paths` type matrix; bounds accepted for `batch_size`, `cache_size`, `top_k` (green controls after build) | L1, L5 | 14 | FAIL ImportError | yes |
| M4 | `from_pairs` sort/types, 16 invalid kinds, entry cap | AC3, L1, L5 | 18 | FAIL ImportError | yes |
| M5 | str-subclass query rejected | L1 | 1 | FAIL ImportError | yes |
| M6 | `normalize_query`, non-str, bad query backend output | AC4, L1, L6 | 6 | FAIL ImportError | yes |
| M8 | concurrent cache use | AC4 | 1 | FAIL ImportError | yes |
| M10 | `embed_chunks` validates records before backend calls | AC3, L6 | 4 | FAIL ImportError | yes |
| M11 | `rrf` k and rankings validation | L1, L6 | 11 | FAIL ImportError | yes |
| M12 | `recall_at_k` k matrix | L1, L5 | 6 | FAIL ImportError | yes |
| M13 | golden expectations reachable in chunked samples (`samples`) | AC8 | 1 | FAIL ImportError (via `load_golden`) | yes |
| **Total** | | | **294** | **294 failed, 0 passed, 0 errors, 0 skipped** | all expected |

Green controls (labelled; pass only after build): M2, M3 `*_bounds_accepted`. No test passes on Base, so no change request for an already-passing test.

### 3-run summary
Command (run N = 1, 2, 3, serial, fresh basetemp each):
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_embed_model.py -m "samples or not samples" --basetemp=/tmp/emb_redN --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester/red_runN.xml`

| Run | Exit | Summary | Classification (from junit XML) |
|---|---|---|---|
| 1 | 1 | `294 failed, 1 warning in 6.25s` | 293 ImportError (`cannot import name 'embed' from 'ingest'`), 1 T12 subprocess `ModuleNotFoundError` |
| 2 | 1 | `294 failed, 1 warning in 6.02s` | same |
| 3 | 1 | `294 failed, 1 warning in 5.57s` | same |

The one warning is `PytestUnknownMarkWarning: Unknown pytest.mark.model` (the Coder registers the marker in `pyproject.toml`). Evidence: `evidence/tester/red_run{1,2,3}.txt|.xml`.
With the default selection (`addopts` excludes `samples`) 292 of the 294 run; the two `samples` tests run with `python -m pytest -m samples tests/test_recall.py`. Once the Coder excludes `model` in `addopts`, T17 (4 tests) is deselected by default.

Probes on Base: all 8 exit 1 (`DEFECT: cannot import ingest.embed ...`), as expected before Build.

**Self-check of the tests (outside the repo):** a throwaway reference implementation written by the Tester from plan §4 in a scratch copy (`/tmp/refcheck`, never in the repo) passes all 290 non-model tests and all 8 probes; 9 deliberate mutants (FIFO instead of LRU, IDF over the full corpus, no IDF, exclusive page end, query text logged, strip-only normalization, RRF max instead of sum, truncating 385-dim vectors, no duplicate check) are each killed by at least one test.

### T17 (AC9) — laptop only
T17 can never pass in this workspace: FastEmbed is installed but Hugging Face returns 403, so `load_backends()` cannot download `BAAI/bge-small-en-v1.5` / `Qdrant/bm25`. On Base it fails with ImportError (as required). After Build it must be run on the user's laptop with `python -m pytest -q -m model` (it also needs `data/chunks/*.jsonl`; a missing chunk directory FAILS, it does not skip). Note for Build/laptop: real FastEmbed returns NumPy arrays (`float32` dense rows, `int`/`float` NumPy sparse arrays); the backend wrapper or the validator must turn them into Python `int`/`float` without accepting `bool`, or T17 fails on the laptop.

### Observation (not a defect of this task)
The ESP register chunks carry field descriptions but no reset values (bit-grid values are not in the chunk text), so the golden questions avoid asking for ESP reset values. Candidate for the chunk debt list.

### Red scope and lock
- `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-embeddings --phase red` → exit 0, `Red scope OK (4 allowed paths)`
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings docs/plans/DEV_PIPELINE.md` → exit 0, `Locked 52 file(s) (lock d1929949866e)` (locks the 3 test files, `eval/golden_retrieval.jsonl`, all `_probes/` incl. the 8 new embeddings probes, `plan.md`, `pcheck.py`, `DEV_PIPELINE.md`); `verify-snapshot` → `Snapshot OK (52 locked, lock d1929949866e)`. Evidence: `evidence/tester/snapshot.txt`.
- **lock d1929949866e**

## Verify, attempt 1
Fresh Tester, 2026-12-18. Expected lock from the brief: `d1929949866e`. Evidence: `evidence/tester-verify/`.

### Anchor and snapshot
| Check | Command | Exit | Result |
|---|---|---|---|
| anchor (fresh temp copy `/tmp/anchoraiWH/anchor.py`) | `python -I /tmp/anchoraiWH/anchor.py docs/plans/2026-12-18-embeddings d1929949866e` | 0 | `ANCHOR OK (lock d1929949866e, 52 files)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | 0 | `Snapshot OK (52 locked, lock d1929949866e)` |

### Locked tests 3× (serial, fresh `--basetemp=/tmp/emb_v1_lockedN`)
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py --basetemp=/tmp/emb_v1_lockedN --junitxml=.../locked_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 0 | `288 passed, 2 deselected in 1.69s` |
| 2 | 0 | `288 passed, 2 deselected in 1.25s` |
| 3 | 0 | `288 passed, 2 deselected in 1.32s` |
Per-test outcomes identical in all three junit files (288 ids, digest `68cff210a207`). Not flaky.

### Focused, samples, model
| Check | Command | Exit | Result |
|---|---|---|---|
| focused | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | 0 | `661 passed, 2 deselected` |
| samples | `python -m pytest -q -p no:cacheprovider -m samples` | 0 | `37 passed, 1229 deselected` |
| model (T17) | `python -m pytest -q -p no:cacheprovider -m model tests/test_embed_model.py` | 1 | `4 failed`: Hugging Face 403 through the proxy (13 rejected connections). **Not runnable here; not counted as a failure.** Must run on the laptop. |
| lint/type | none configured | — | — |

### Probes
- Existing: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (45 passed)`.
- New (Verify attempt 1), all in `docs/plans/_probes/embeddings/`, each passes, mutation-checked in a scratch copy (`/tmp/emb_mut`, outside the repo):
  | Probe | Class | Mutants killed |
  |---|---|---|
  | `probe_concurrent_cache.py` | concurrency: 8 threads × 300 lookups at capacity 0/1/3/50; hits+misses == calls, backend calls == misses, size never > capacity (watcher thread), no duplicate keys, right vector per query | eviction off-by-one, double-counted miss |
  | `probe_numpy_dtype_matrix.py` | every int/uint/float NumPy dtype for sparse/dense/query; `np.bool_`, complex, float indices, negative int8, uint64 max, float16 overflow, 0-d, nested, 2-D, object arrays, 10^7 entries → `EmbedError` | Real instead of Integral for indices (the bool-name check is redundant, equivalent mutant) |
  | `probe_json_line_edges.py` | `load_chunks` + `load_golden`: CRLF, no final newline, U+2028/NUL ok; BOM, duplicate keys (top/nested), NaN/Infinity/-Infinity/1e0/1.0/true/-0/5000-digit int, 100000-deep nesting, CR-only, Latin-1, trailing blank line → `EmbedError` naming file:line | duplicate keys accepted (CR strip is an equivalent mutant for JSON) |
  | `probe_search_ties_bm25.py` | all-tied corpora shuffled 30× (chunk_id order in every mode), one-chunk parts, BM25 df = N, rare vs common term, rrf ties/empties, unknown part | tie-break by point id, idf without `1 +` |
- With the new probes: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (49 passed)`.
- Locked: `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings --add` → `Locked 56 file(s) (lock 785e0d6a6c1e)`; `verify-snapshot` → `Snapshot OK (56 locked, lock 785e0d6a6c1e)`; fresh anchor copy with `785e0d6a6c1e` → `ANCHOR OK (lock 785e0d6a6c1e, 56 files)`.
- Also checked, no defect (exploration scripts outside the repo): log records on the root logger at DEBUG (incl. backend exception, over-long and empty queries) carry no query text and no `exc_info`; `QUERY_CACHE_SIZE` with Unicode whitespace (NBSP, EM SPACE, U+3000, U+0085, U+001C), Arabic-Indic/fullwidth/superscript digits, NUL → `EmbedError`, ASCII `\t\n\v\f` around digits accepted, 100000 leading zeros → 0; both CLIs run end to end with fake backends on chunks made from the two samples (`eval.recall` prints the table, `ingest.embed` prints counts).

### Full suite
Not run: plan §7 step 5 runs the full suite only when steps 1–4 pass, and step 4 found defects D1, D2.

### Defects
| ID | Severity | Reachability | Finding | Reproduction |
|---|---|---|---|---|
| D1 | minor | direct API: `eval.recall.search` / `evaluate` / `recall_at_k` on a corpus built by `embed_chunks` from any backend with large finite values. Not reachable with the real bge model (unit vectors) | Dense/hybrid ranking sorts on NaN scores without failing: vectors that pass validation (finite) overflow in the dot product (inf − inf = NaN), and `sorted` with NaN keys gives an order that depends on corpus order — 20 different dense top-3 lists and 15 hybrid ones over 30 shuffles of the same 6 chunks. Breaks the plan §6 determinism rule and §3 rule 12 (silent garbage instead of an error). Sparse scores at `inf` tie silently too. | `python -I docs/plans/2026-12-18-embeddings/evidence/tester-verify/repro_d1_nan_scores.py` → exit 1 (output in `repro_d1_nan_scores.txt`). Fix direction: check the scores are finite (dense and BM25) and raise `EmbedError`, or reject non-unit dense vectors. |
| D2 | minor | direct API only: `search`, `is_hit`, `evaluate`, `recall_at_k` with a hand-built `EmbeddedChunk` (public dataclass, no validation on construction); the CLI path always builds chunks through `embed_chunks` | `_check_corpus` checks only the class and duplicate point ids, then reads `record["part"]`, `dense`, `sparse.indices`: a bad item raises `KeyError` / `ValueError` / `AttributeError` instead of `EmbedError` (plan §4: errors in `eval/recall.py` raise `EmbedError`; L6: validate whole before use). | `python -I docs/plans/2026-12-18-embeddings/evidence/tester-verify/repro_d2_forged_chunk.py` → exit 1 (4 cases). Fix direction: validate each corpus item whole in `_check_corpus` / `is_hit` (record via `_record_problem`, dense tuple of floats, `SparseVector`). |

### Observations (not defects of the build; for the Orchestrator)
- **O1 (plan-level, minor):** `point_id` joins with `\x1f` (as plan §4 specifies) and `load_chunks` accepts `\x1f` in identity fields, so `("a","b","c\x1fd")` and `("a","b\x1fc","d")` give the same UUID. Inside one `embed_chunks` call this is caught (`same point id as record 0`); across separate calls it would silently overwrite in phase B. AC2 ("a change in one of the three") still holds. Suggest a plan amendment: refuse control characters in `doc_id`/`revision`/`chunk_id`, or length-prefix the parts. Repro: `repro_o1_x1f_collision.py`.
- **O2 (minor, L5):** `MAX_QUERY_CHARS` is checked after `normalize_query`, so the full raw string is split first (20 MB query: ~0.25 s, ~120 MiB peak before the `EmbedError`) and a 50,005-char whitespace-padded query is accepted. Relevant when step 8 exposes queries to the web app. Repro: `repro_o2_query_size.py`.
- **O3 (nit, L1):** `python -m eval.recall --k` uses argparse `type=int`, so `--k ٥`, `--k 1_0`, `--k +3` are accepted (range is still checked).
- **O4 (nit):** `embed_text` made only of zero-width space (U+200B) passes the `.strip()` blank check.

### Verdict
**FAIL** — 2 minor defects (D1, D2), both direct-API only. Anchor OK; locked 288 passed ×3; focused 661 passed; samples 37 passed; probes 49 passed; model tests not runnable (HF 403). Current lock: **lock 785e0d6a6c1e**.

## Regressions for D1, D2
Tester (regressions), 2026-12-18. Expected lock from the brief: `785e0d6a6c1e`. Evidence: `evidence/tester-regress/`. Production code not touched; the 504 original lines of `tests/test_recall.py` are byte-identical (new tests appended only).

### Anchor
`python -I /tmp/anc/anchor.py docs/plans/2026-12-18-embeddings 785e0d6a6c1e` (fresh temp copy outside the repo) → exit 0, `ANCHOR OK (lock 785e0d6a6c1e, 56 files)`; `verify-snapshot` → `Snapshot OK (56 locked, lock 785e0d6a6c1e)`.

### Class cases (appended to `tests/test_recall.py`)
| ID | Test | Defect / rule | Class cases | Count |
|---|---|---|---|---|
| R1 | `test_r1_dense_overflow_raises` | D1, §3 rule 12 | finite dense vectors whose dot product is NaN (inf − inf), +inf, −inf, or +inf from a unit query and a huge doc; modes dense, hybrid; overflowing chunk alone, first, last → `EmbedError` | 24 |
| R2 | `test_r2_sparse_overflow_raises` | D1 | finite BM25 weights whose score is +inf (one product), +inf (sum), NaN (inf + −inf), −inf; modes sparse, hybrid; alone / first / last → `EmbedError` | 24 |
| R3 | `test_r3_overflow_raises_through_evaluate_and_recall` | D1 | dense and sparse overflow reached through `evaluate` and `recall_at_k`, query vectors from a real `QueryEmbedder` over fake backends with finite values → `EmbedError` | 4 |
| R4 | `test_r4_search_independent_of_corpus_order`, `test_r4_evaluate_independent_of_corpus_order` | D1 determinism (**green control**) | finite inputs with exact ties, same `chunk_id` in two docs, chunks with no query term, 1-ulp differences, other-part chunks: `search` results (point ids, in order) identical for the reversed corpus and 10 seeded shuffles, every mode, `top_k` 1/3/5/100; `evaluate` + `recall_at_k` identical over 5 shuffles | 4 |
| R5 | `test_r5_search_validates_corpus_items_whole` | D2, plan §4, L6 | 52 bad-item kinds (below); every mode; bad item first and last; query part `P` and a part with no chunk → `EmbedError` | 52 |
| R6 | `test_r6_is_hit_validates_results_whole`, `test_r6_is_hit_results_not_a_list` | D2, L1, L6 | same 52 kinds as results: bad only, hit then bad, bad then hit, no match; results `None` / str / bytes / int / dict / object → `EmbedError` | 58 |
| R7 | `test_r7_evaluate_and_recall_validate_corpus_items_whole` | D2, L6 | same 52 kinds in the corpus of `evaluate` and `recall_at_k` (first, last) → `EmbedError`, and no question embedded before the corpus is validated | 104 |
| R8 | `test_r8_search_validates_query_vectors_whole` | D2, L1, L6 | `QueryVectors` with each bad dense (12 kinds) or bad sparse (12 kinds), a lookalike object, `None`; every mode; part `P` and a part with no chunk → `EmbedError` | 26 |
| **Total** | | | | **296** |

Bad-item kinds (52): item `None` / str / dict / lookalike object with the same attributes; record `None` / list / str / `{}` / missing `part`, `doc_id`, `chunk_id`, `page_start`, `page_end`, `register_name`, `vendor` / extra key / `part` int / `doc_id` None / `chunk_id` int / `page_start` str / `page_end` float / `page_start` bool / pages reversed / `register_name` int; dense `None` / str / list / `np.ndarray` / str values / bool values / `None` value / 383 / 385 / empty / NaN / inf; sparse `None` / `(indices, values)` tuple / dict / lookalike / `SparseVector` built directly with length mismatch, NaN, inf, str index, negative index, duplicate index, bool value, str value; point_id `None` / `""` / int / bytes. "Whole" means the record passes the same chunk-record rules as `load_chunks` (exact key set and types), dense is a tuple of exactly 384 finite floats, sparse passes the `SparseVector.from_pairs` rules.

### Red proof (3 runs, serial, fresh basetemp)
`python -m pytest -q -p no:cacheprovider tests/test_recall.py -k "test_r1_ or test_r2_ or test_r3_ or test_r4_ or test_r5_ or test_r6_ or test_r7_ or test_r8_" --basetemp=/tmp/emb_regrN --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester-regress/regress_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 1 | `278 failed, 18 passed, 71 deselected` |
| 2 | 1 | `278 failed, 18 passed, 71 deselected` |
| 3 | 1 | `278 failed, 18 passed, 71 deselected` |
Per-test outcomes identical in all three junit files (296 ids, digest `9de1d0516c81`), 0 errors.

Red reasons (all expected: the missing behaviour, no collection/fixture error):
- R1, R2, R3 (52): `DID NOT RAISE EmbedError` (NaN/inf scores ranked silently).
- R5, R6, R7, R8: the collected list shows, per path, `KeyError` / `TypeError` / `AttributeError` / `ValueError` escaping or `accepted (no EmbedError)`; `is_hit` accepts a bad item after a hit; 12 R7 cases (dense 383/385/empty, point_id `None`/int/bytes) raise `EmbedError` only after questions were embedded.
- Green controls (18, labelled): R4 (4, determinism already holds for finite inputs); R5 `item_*` (4) and R7 `item_*` (8) — non-`EmbeddedChunk` items are already rejected by `search`/`evaluate` (the same kinds are red through `is_hit` in R6); R8 `query_lookalike`, `query_none` (2) — already rejected.

### Previously locked tests still pass
| Check | Command | Exit | Result |
|---|---|---|---|
| locked (excluding R), 3× | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py -k "not (test_r1_ or … or test_r8_)" --basetemp=/tmp/emb_lockedrN` | 0 ×3 | `288 passed, 298 deselected` (298 = 296 R + 2 `samples`) |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py` | 0 | `2 passed` |
| chunk | `python -m pytest -q -p no:cacheprovider tests/test_chunk.py` | 0 | `373 passed` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (49 passed)` |

### Re-lock
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings tests/test_recall.py --replace` → `REPLACED LOCK: tests/test_recall.py`, `Locked 56 file(s) (lock 34671078710a)`
- `verify-snapshot` → `Snapshot OK (56 locked, lock 34671078710a)`; fresh anchor copy with `34671078710a` → `ANCHOR OK (lock 34671078710a, 56 files)`. Evidence: `evidence/tester-regress/snapshot_replace.txt`.
- **lock 34671078710a**

## Amendment 1 tests
Tester (amendment tests), 2026-12-18. Plan amendment 1 (CR-2, accepted by the user): O1, O2, O3. Expected lock from the brief: `34671078710a`. Evidence: `evidence/tester-amend1/`. Production code not touched; the original bytes of `tests/test_embed.py` (40,154) and `tests/test_recall.py` (43,899) are unchanged (new tests appended only, checked with `cmp` against copies taken before editing).

### Anchor
Fresh copy of the anchor script outside the repo: `python -I /tmp/tmp.VjIPfrXL62/anchor.py docs/plans/2026-12-18-embeddings 34671078710a` → exit 1, `LOCK MISMATCH: disk 03c93dc34c63 != expected 34671078710a` (expected: the Orchestrator edited `plan.md` for amendment 1). `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` → exit 1, only `CHANGED OR MISSING: docs/plans/2026-12-18-embeddings/plan.md`. No other locked file changed, so no tampering.

### Class cases
| ID | Test | Rule | Class cases | Count |
|---|---|---|---|---|
| A1 | `test_a1_load_chunks_rejects_control_chars_in_identity` (`tests/test_embed.py`) | O1, AC1 | each of U+0000–U+001F and U+007F (33) × `doc_id` / `revision` / `chunk_id` × start / middle / end, written JSON-escaped (`ensure_ascii=True`) on line 2 after a good record → `EmbedError` naming `chunks.jsonl` and line 2 | 297 |
| A2 | `test_a2_point_id_rejects_control_chars_in_identity` | O1, AC2, §4 `point_id` | same 297 cases → `point_id` raises `EmbedError` | 297 |
| A3 | `test_a3_embed_chunks_rejects_control_chars_before_backends` | O1, AC1, CR-1 b (entry path) | 33 chars × 3 fields (3 positions each) in `embed_chunks` records → `EmbedError` before any backend call | 99 |
| A4 | `test_a4_x1f_collision_pair_rejected_not_hashed` | O1 | `("a\x1fb","c","x")` and `("a","b\x1fc","x")`: `point_id` raises for both; `load_chunks` raises for each in its own file (naming file:1) and for both files together | 1 |
| A5 | `test_a5_other_unicode_in_identity_accepted` | O1 (**green control**) | `é`, `–`, U+0085, U+00A0, U+0080, U+009F, U+2028, U+200B, `雪`, space × 3 fields × 3 positions: `point_id` gives a valid, repeatable UUID different from the plain id; `load_chunks` accepts escaped lines and (except U+0085/U+2028, a line-format question) raw UTF-8 lines | 30 |
| A6 | `test_a6_raw_query_over_cap_raises_even_if_normalized_is_short`, `test_a6_over_cap_raw_query_not_served_from_cache` | O2, AC4 | raw query of `MAX_QUERY_CHARS + 1` chars, mostly whitespace (space, tab, LF, CRLF, mixed, U+3000, U+00A0) trailing / leading / inside / around, normalized length < 20 → `EmbedError`, backends not called, nothing cached; the padded form of an already cached query also raises (not served from the cache, hits unchanged) | 29 |
| A7 | `test_a7_raw_query_exactly_at_cap_accepted` | O2 (**green control**) | raw query of exactly `MAX_QUERY_CHARS` (3 pads × 4 shapes) is embedded once with its normalized text; `"a" * MAX_QUERY_CHARS` accepted | 12 |
| A8 | `test_a8_huge_query_raises_without_backends` | O2, L5 | ~5 MB queries: letters, spaces only, spaces then a word, newlines then a char, many short words → `EmbedError`, backends never called, nothing cached | 5 |
| A9 | `test_a9_recall_cli_rejects_bad_k_without_embedding` (`tests/test_recall.py`) | O3, AC7, L1, L5 | `eval.recall.main([... "--k", X])` with X in `٥`, `1_0`, `+5`, `-1`, `0`, `101`, `5.0`, `" "`, `""`, `５`, `0x5`, `1e1`, `5 5`, NBSP+`5`, `5`+NBSP, `۵`, `5\x00`, 10^21, `true`, `five` → non-zero exit (return code or `SystemExit`), no table printed, `load_backends` (patched with fakes on `ingest.embed`) never called, no embedding | 20 |
| A10 | `test_a10_recall_cli_accepts_ascii_digit_k` | O3 (**green control**) | `5`, `" 7 "`, `1`, `100`, `05`, `"\t3\n"` (ASCII digits, surrounding ASCII whitespace allowed, same as `QUERY_CACHE_SIZE`; NBSP is rejected there too) → exit 0, `recall@<k>` printed, fakes used | 6 |
| **Total** | | | | **796** |

### Red proof (3 runs, serial, fresh basetemp)
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py -k "test_a1_ or test_a2_ or test_a3_ or test_a4_ or test_a5_ or test_a6_ or test_a7_ or test_a8_ or test_a9_ or test_a10_" --basetemp=/tmp/emb_a1rN --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester-amend1/amend1_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 1 | `736 failed, 60 passed, 586 deselected` |
| 2 | 1 | `736 failed, 60 passed, 586 deselected` |
| 3 | 1 | `736 failed, 60 passed, 586 deselected` |
Per-test outcomes identical in all three junit files (796 ids, digest `55992594d0ee`), 0 errors.

Red reasons (all expected: the missing behaviour, no collection/fixture error):
- A1, A2 (594), A4 (1), A6 (29), A8 `spaces_then_word` / `newlines` (2): `DID NOT RAISE EmbedError`.
- A3 (99): `['start: accepted', 'middle: accepted', 'end: accepted']`.
- A9 (11): `٥`, `۵`, `５`, `1_0`, `+5`, NBSP+`5`, `5`+NBSP → `accepted (exit 0)`; `-1`, `0`, `101`, 10^21 → rejected only after the models were loaded and documents embedded (`(1, 2, 0) == (0, 0, 0)`).
- Green controls (60, labelled): A5 (30), A7 (12), A10 (6); A8 `letters` / `spaces` / `words` (3) and A9 `5.0`, `" "`, `""`, `0x5`, `1e1`, `5 5`, `5\x00`, `true`, `five` (9) already raise on the current build (argparse `int` error or empty/length check) and guard against regressions.

### Previously locked tests
| Check | Command | Exit | Result |
|---|---|---|---|
| locked (excluding A), 3× | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py -k "not (test_a1_ or … or test_a10_)" --basetemp=/tmp/emb_a1lN` | 1 ×3 | `278 failed, 306 passed, 798 deselected`, identical outcomes (digest `25b8a6d9bcb2`): 288 original passed + 18 R green controls; the 278 failures are exactly the R1–R8 regressions still waiting for the fix round (same as in "Regressions for D1, D2") |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py` | 0 | `2 passed` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (49 passed)` |

### Re-lock
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings docs/plans/2026-12-18-embeddings/plan.md tests/test_embed.py tests/test_recall.py --replace` → `REPLACED LOCK` for the three files, `Locked 56 file(s) (lock a1f704f51094)`
- `verify-snapshot` → `Snapshot OK (56 locked, lock a1f704f51094)`; fresh anchor copy with `a1f704f51094` → exit 0, `ANCHOR OK (lock a1f704f51094, 56 files)`. Evidence: `evidence/tester-amend1/snapshot_replace.txt`.
- **lock a1f704f51094**

## Verify, attempt 2
Fresh Tester, 2026-12-18, after fix round 1 (D1, D2, O1, O2, O3; plan §10 Amendment 1; CR-1 and CR-2 accepted). Expected lock from the brief: `a1f704f51094`. Evidence: `evidence/tester-verify2/`.

### Anchor and snapshot
| Check | Command | Exit | Result |
|---|---|---|---|
| anchor (fresh temp copy `/tmp/anchorHJ7s/anchor.py`) | `python -I /tmp/anchorHJ7s/anchor.py docs/plans/2026-12-18-embeddings a1f704f51094` | 0 | `ANCHOR OK (lock a1f704f51094, 56 files)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | 0 | `Snapshot OK (56 locked, lock a1f704f51094)` |

### Locked tests 3× (serial, fresh `--basetemp=/tmp/emb_v2_lockedN`)
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py --basetemp=/tmp/emb_v2_lockedN --junitxml=evidence/tester-verify2/locked_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 0 | `1380 passed, 2 deselected in 2.55s` |
| 2 | 0 | `1380 passed, 2 deselected in 3.21s` |
| 3 | 0 | `1380 passed, 2 deselected in 2.81s` |
All three junit files give the same outcome for every test (1380 ids, digest `5af49526f4d4`). Not flaky. The R1-R8 regressions and the A1-A10 amendment tests now pass.

### Focused, samples, model
| Check | Command | Exit | Result |
|---|---|---|---|
| focused | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | 0 | `1753 passed, 2 deselected` |
| samples | `python -m pytest -q -p no:cacheprovider -m samples` | 0 | `37 passed, 2321 deselected` |
| model (T17) | `python -m pytest -q -p no:cacheprovider -m model tests/test_embed_model.py` | 1 | `4 failed`: Hugging Face 403 through the proxy (13 rejected connections). **Not runnable here; not counted as a failure.** Must run on the laptop. |
| lint/type | none configured | — | — |

### Probes
- Existing: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (49 passed)`.
- New probes for Verify attempt 2, all in `docs/plans/_probes/embeddings/`. Each one passes and was mutation-checked in a scratch copy (`/tmp/emb_mut2`, outside the repo). All 9 mutants were killed:
  | Probe | Class (what the fix round touched) | Mutants killed |
  |---|---|---|
  | `probe_validator_consistency.py` | shared validators. `search` (all 3 modes) and `is_hit` both refuse subclasses of EmbeddedChunk, QueryVectors, SparseVector, dict, tuple, float and int; they also refuse NumPy float32/float64 scalars in a hand-built tuple and an unsorted hand-built SparseVector. A record mutated after embedding is caught at the next call (identity change, page_start 0, deleted key, dense swapped for a list). | isinstance instead of exact type; no sorted check |
  | `probe_score_finite_float32.py` | score finiteness. NumPy float32 at ±max, the smallest subnormal and 0 go through `embed_chunks` and `QueryEmbedder` and rank in every mode. Float64 overflow raises `EmbedError` in the affected modes only: a dense dot product, a 10-term BM25 sum, and BM25 inf − inf. | dense finite check removed; sparse finite check removed |
  | `probe_whole_number_shared.py` | `parse_whole_number`. `cache_size_from_env` and `--k` agree on 28 texts (ASCII whitespace and leading zeros accepted; NBSP, U+001C, U+2028, U+0085, NUL, sign, underscore, non-ASCII digits and 100000 nines refused). Non-str input is refused. A bad `--k` exits 2 before the golden file or the models are loaded. | regex without `re.ASCII`; `--k type=int` |
  | `probe_query_raw_length_cache.py` | raw length vs cache. A raw query of exactly the limit that normalizes to a cached key is a hit. Limit + 1 is refused even though its normalized form is cached. Refused queries change no counter, cache entry or backend call. | length checked after normalization |
  | `probe_evaluate_validates_once.py` | `evaluate` cost. `check_embedded_chunk` runs once per corpus item plus once per result: 480 checks for 300 chunks × 12 questions × 3 modes. `check_query_vectors` runs once per question. A bad item is refused before the first query is embedded. | `search` instead of `_search` per question; corpus check moved after embedding |
- With the new probes: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (54 passed)`.
- Locked: `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings --add` → `Locked 61 file(s) (lock 837c3236110b)`; `verify-snapshot` → `Snapshot OK (61 locked, lock 837c3236110b)`; fresh anchor copy with `837c3236110b` → `ANCHOR OK (lock 837c3236110b, 61 files)`.
- **Performance** (`evidence/tester-verify2/explore/perf.py`, output in `perf.txt`). Synthetic corpus of 20,000 chunks (2 parts × 10,000; 40 sparse terms each):
  - one `search` call: dense 1.31 s, sparse 1.43 s, hybrid 1.52 s, all under the 5 s limit. Validating the corpus alone takes 1.19 s, so validation is most of the per-call cost.
  - `evaluate` with 20 questions: 14.0 s. It validated the corpus once: 20,290 item checks = 20,000 corpus items + 290 results.
  - No defect. Step 8 should not call the validating `search` per request on a large corpus.

### Full suite
Not run: plan §7 step 5 runs the full suite only when steps 1–4 pass, and step 4 found defect D3.

### Defects
| ID | Severity | Reachability | Finding | Reproduction |
|---|---|---|---|---|
| D3 | minor | **Direct API:** `eval.recall.search`, `evaluate` and `recall_at_k` in dense and hybrid mode, with any corpus where two chunks of the same part have identical dense vectors. **CLI** (`python -m eval.recall`): only if two chunks of one part embed to identical vectors (identical `embed_text`). The two parsed samples have none (`explore/dupcheck.txt`), and full manuals were not checked. | Exact dense ties are not broken by chunk_id. `_dense_ranking` scores all rows with one NumPy/BLAS matrix-vector product, and OpenBLAS rounds an identical row differently depending on its position (scores `…871` vs `…877`). The tie-break never applies, so order and top-1 follow corpus order. Over the 6 permutations of 3 identical chunks there are 3 dense orders and 3 hybrid orders, and the top-1 can be a, b or c. Sparse is not affected (Python sum per document). This breaks plan §6 ("ties broken by chunk_id ascending for determinism"); the D1 class "determinism under corpus shuffles" has a new cause. The existing tie tests use exactly representable vectors, so they miss it. | `python -I docs/plans/2026-12-18-embeddings/evidence/tester-verify2/repro_d3_dense_tie_order.py` → exit 1 (output in `repro_d3_dense_tie_order.txt`). Fix direction: compute each dense score in a way that does not depend on the row's position, so identical rows give bit-identical scores (e.g. `np.dot` per row, or `(M * q).sum(axis=1)`, checked against permutations). A class regression should use identical non-representable unit vectors under every permutation, in dense and hybrid. |

### Observations (not defects of the build; for the Orchestrator)
- **V2-O1 (minor, plan-level):** `EmbeddedChunk.record` is the caller's own dict. `embed_chunks` stores `record=rec` without copying, and the dataclass is frozen but the dict is not. A mutation that leaves a valid record passes every validator. For example, changing `part` from P to Q moves the chunk to Q, and its vectors no longer match its record. A mutation made during `evaluate` (corpus validated once; e.g. a backend deleting `record["part"]` while embedding a query) gives a raw `KeyError` from `_search` instead of `EmbedError`. Reachable only by in-process code mutating shared dicts. Possible hardening: copy the record in `embed_chunks` and store it as read-only (`MappingProxyType`, which needs a plan §4 change, since the validators require an exact `dict`).
- **V2-O2 (nit, L1):** `cache_size_from_env(environ)` with a non-Mapping (a list or str) raises `AttributeError`, not `EmbedError`. Direct API only. `None` and real mappings work, and a non-str value raises `EmbedError`.
- **V2-O3 (nit):** a record whose key is a `str` subclass equal to a Chunk field name passes `_record_problem` (`set(rec) == fields`). JSON never produces this, and it is harmless.
- Exploration scripts and outputs: `evidence/tester-verify2/explore/` (`edges*.py`, `perf.py`, `dupcheck.py`).

### Verdict
**FAIL**: 1 minor defect (D3: dense tie order depends on corpus order through BLAS rounding; direct API, and the CLI only with identical vectors). Results: anchor OK (lock a1f704f51094); locked tests 1380 passed in each of 3 runs; focused 1753 passed; samples 37 passed; probes 49 passed before the new probes and 54 after. The fix round 1 items D1, D2, O1, O2 and O3 hold: their locked tests pass and the 5 new probes pass. Model tests could not run here (Hugging Face 403). Current lock: **lock 837c3236110b**.

## Regressions for D3, V2-O2
Tester (regressions), 2026-12-18. Expected lock from the brief: `837c3236110b`. Evidence: `evidence/tester-regress2/`. No production code was touched. Tests were only appended: the original bytes of `tests/test_recall.py` (47,970) and `tests/test_embed.py` (49,668) are unchanged. This was checked with `cmp` against copies taken before editing (`prefix_cmp.txt`).

### Anchor
`python -I /tmp/anc/anchor.py docs/plans/2026-12-18-embeddings 837c3236110b` (fresh temp copy outside the repo) → exit 0, `ANCHOR OK (lock 837c3236110b, 61 files)`.

### Class cases
D3 contract: plan §6 says "ties broken by chunk_id ascending for determinism", and the `search` docstring says the same. Tie groups below have bit-identical dense vectors and identical sparse vectors.
| ID | Test | Defect / rule | Class cases | Count |
|---|---|---|---|---|
| R9 | `test_r9_identical_dense_vectors_ordered_by_chunk_id_all_permutations` (`tests/test_recall.py`) | D3, plan §6, AC7 | Groups of 3 or 4 identical chunks. Their ids sort differently from creation and page order. **All** permutations (6 or 24) × 0..3 lower-scoring part-P filler chunks in front, so tied rows land at different row offsets. Vector kinds: `sqrt2`, `thirds` (irrational coordinates), `uniform` (1/√384), `f32` (float32-derived document vectors, float64 query), `f32q32` (both float32-derived), `rand384` (384-dim random unit). Modes dense, hybrid and sparse (control). `top_k` 1..size (cuts through the group) and 100. Result = chunk_ids ascending, fillers after the group (absent in sparse), the same list for every permutation. OTHER-part copies are filtered out. | 36 |
| R10 | `test_r10_mixed_tie_groups_independent_of_corpus_order` | D3 | Mixed tie groups. "small": sizes 1,2,3,5,7 (18 chunks). "large": 10 groups, 70 chunks, so hybrid's 50-candidate cut lands inside the ranking. Vector kinds are cycled, and no two groups share a vector. Orders: sorted, reversed and 25 seeded shuffles. `top_k` 1,2,3,5,8,13,30,60,100. Results are identical to the sorted corpus. Each group comes out in chunk_id ascending order, lowest ids first when cut, and contiguous in dense and sparse. Every mode is tested. | 6 |
| R11 | `test_r11_tie_order_through_evaluate_and_recall_all_permutations` | D3, AC7 | 4 identical chunks on pages 3,1,4,2 (chunk_id order a,b,c,d). All 24 permutations × 0..3 fillers. One OTHER-part copy with the lowest id is present. k=1/2/3. `evaluate` gives exactly the k lowest-id pages found in every mode (k=1 → page 3 only). `recall_at_k` over the page 3 and page 1 questions = 0.5 at k=1, 1.0 at k=2,3. Six vector kinds. | 12 |
| R12 | `test_r12_evaluate_mixed_ties_independent_of_corpus_order` | D3, AC7 | R10 corpora with 12 questions, each with its own query vector (float64 random or float32-derived). `evaluate` and `recall_at_k` give identical results for the sorted corpus, the reversed corpus and 10 shuffles, at k 1, 3 and 5. | 2 |
| R13 | `test_r13_cache_size_from_env_rejects_non_mapping` (`tests/test_embed.py`) | V2-O2, L1, AC5, plan §4 | `environ` = `[]`, list of pairs, tuple of pairs, str, `""`, bytes, int, `0`, `False`, float, `object()`, set, or an object that has only `.get`. Each is passed positionally and as `environ=` and must raise `EmbedError`. Falsy values must not fall back to `os.environ`. | 13 |
| R14 | `test_r14_cache_size_from_env_rejects_non_str_value` | V2-O2, L1, AC5 | `QUERY_CACHE_SIZE` value = int, `0`, bytes, `b""`, **None**, float, bool, list or bytearray, in a dict and in a `MappingProxyType` → `EmbedError`. A present `None` is not "unset". | 9 |
| R15 | `test_r15_cache_size_from_env_accepts_real_mappings` | V2-O2 (**green control**) | dict, `MappingProxyType` and a `collections.abc.Mapping` subclass: "42" → 42, " 7 " → 7, key absent → 1000, empty → 1000, "4 2" → `EmbedError`. `None` (positional, keyword or default) still reads `os.environ`. | 3 |
| **Total** | | | | **81** |

### Red proof (3 runs, serial, fresh basetemp)
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py -k "test_r9_ or test_r10_ or test_r11_ or test_r12_ or test_r13_ or test_r14_ or test_r15_" --basetemp=/tmp/emb_r2redN --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester-regress2/regress2_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 1 | `35 failed, 46 passed, 1382 deselected` |
| 2 | 1 | `35 failed, 46 passed, 1382 deselected` |
| 3 | 1 | `35 failed, 46 passed, 1382 deselected` |
The three junit files give the same outcome for every test (81 ids, digest `6f89127cb438`, `junit_digest.txt`). There were 0 errors.

Red reasons. All are expected: each shows the missing behaviour, and none is a collection or fixture error.
- R9 (10): `f32` and `rand384` dense/hybrid at sizes 3 and 4, and `uniform` dense/hybrid at size 4. The assertion lists wrong orders, e.g. permutation (m,b,a,x) with 3 fillers in front, top_k=1 → `['x-0000']` instead of `['a-0005']`.
- R10 (4): dense and hybrid, small and large. A group is cut at the wrong member, e.g. `['c-00107']` instead of `['c-00010']`.
- R11 (6): `f32`, `rand384` and `uniform` through `evaluate` and `recall_at_k`. The wrong page is found at k=1, e.g. `{'dense': 0.0, 'sparse': 0.5, 'hybrid': 0.5}`.
- R12 (1): "small". Results differ from the sorted corpus for `evaluate` and `recall_at_k` at k=1 and k=5.
- R13 (13): `AttributeError: '<type>' object has no attribute 'get'` (12), and `DID NOT RAISE EmbedError` for the `.get` lookalike.
- R14 (1): `none`: `DID NOT RAISE EmbedError` (a present `None` silently gives 1000).

Green controls (46, labelled):
- Sparse mode, as the brief's control: R9 sparse (12) and R10 sparse (2).
- Vector shapes whose BLAS rounding does not vary by row on this machine's NumPy/OpenBLAS: R9 `sqrt2`/`thirds`/`f32q32` dense and hybrid (12) and `uniform` size 3 (2), R11 `sqrt2`/`thirds`/`f32q32` (6), and R12 "large" (1). They assert the same contract and guard against other BLAS builds and kernels.
- Non-str values that already raise: R14 int, `0`, bytes, `b""`, float, bool, list, bytearray (8).
- R15 (3).

Fix check (scratch copy `/tmp/emb_fixcheck`, outside the repo; not a fix proposal): with per-row `np.dot` dense scores, plus a Mapping check and a str-value check in `cache_size_from_env`, all 81 new tests pass (`scratch_fix_check.txt`). The tests are satisfiable.

### Previously locked tests
| Check | Command | Exit | Result |
|---|---|---|---|
| locked (excluding R9–R15), 3× | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py -k "not (test_r9_ or … or test_r15_)" --basetemp=/tmp/emb_r2lockN` | 0 ×3 | `1380 passed, 83 deselected` (83 = 81 new + 2 `samples`) |
| samples | `python -m pytest -q -p no:cacheprovider -m samples tests/test_recall.py tests/test_embed.py` | 0 | `2 passed` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (54 passed)` |

### Re-lock
- Before: `verify-snapshot` → only `tests/test_embed.py` and `tests/test_recall.py` changed (the files edited here).
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings tests/test_recall.py tests/test_embed.py --replace` → `REPLACED LOCK` for both files, `Locked 61 file(s) (lock 9537ca491b7b)`.
- `verify-snapshot` → `Snapshot OK (61 locked, lock 9537ca491b7b)`. A fresh anchor copy (`/tmp/tmp.qcjfT2EWcC/anchor.py`) with `9537ca491b7b` → exit 0, `ANCHOR OK (lock 9537ca491b7b, 61 files)`. Evidence: `evidence/tester-regress2/snapshot_replace.txt`.
- **lock 9537ca491b7b**

## Verify, attempt 3
Fresh Tester, 2026-12-18. This verify follows build 3 (D3: dense tie order; V2-O2: `cache_size_from_env` input type). Expected lock from the brief: `9537ca491b7b`. Evidence: `evidence/tester-verify3/`.

### Anchor and snapshot
| Check | Command | Exit | Result |
|---|---|---|---|
| anchor (fresh temp copy `/tmp/anchor.4Krm1k/anchor.py`) | `python -I /tmp/anchor.4Krm1k/anchor.py docs/plans/2026-12-18-embeddings 9537ca491b7b` | 0 | `ANCHOR OK (lock 9537ca491b7b, 61 files)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-embeddings` | 0 | `Snapshot OK (61 locked, lock 9537ca491b7b)` |

### Locked tests 3× (serial, fresh `--basetemp=/tmp/emb_v3_lockedN`)
`python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py --basetemp=/tmp/emb_v3_lockedN --junitxml=docs/plans/2026-12-18-embeddings/evidence/tester-verify3/locked_runN.xml`
| Run | Exit | Summary |
|---|---|---|
| 1 | 0 | `1461 passed, 2 deselected in 17.70s` |
| 2 | 0 | `1461 passed, 2 deselected in 18.02s` |
| 3 | 0 | `1461 passed, 2 deselected in 18.59s` |
All three junit files give the same outcome for every test: 1461 ids, digest `5c88fc1c47c5` (`locked_junit_digest.txt`). The tests are not flaky. The D3 regressions R9–R12 and the V2-O2 regressions R13–R15 now pass.

### Focused, samples, model
| Check | Command | Exit | Result |
|---|---|---|---|
| focused | `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` | 0 | `1834 passed, 2 deselected` |
| samples | `python -m pytest -q -p no:cacheprovider -m samples` | 0 | `37 passed, 2402 deselected` |
| model (T17) | `python -m pytest -q -p no:cacheprovider -m model tests/test_embed_model.py` | 1 | `4 failed`. Hugging Face returns 403 through the proxy (13 rejected connections). **Not runnable here, so not counted as a failure.** Must run on the laptop. |
| lint/type | none configured | — | — |

### Probes
- Existing probes: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (54 passed)`.
- Exploration first (scripts in `evidence/tester-verify3/explore/`). `_row_scores` was checked 925 times: each row was scored alone, then at rows 0, 1, 2046–2049, 4095, 4096 of corpora of 1–4097 rows. Vector kinds were float64 unit, float32-derived, ×1e150, ×1e-160 and mixed magnitudes. The scores were bit-identical in every case (0 mismatches). The largest difference from `math.fsum` on unit vectors was 2.8e-17.
- New probes for Verify attempt 3, all in `docs/plans/_probes/embeddings/`. Each one passes. Each was mutation-checked in scratch copies (`/tmp/emb_mut3`, outside the repo; output in `mutants.txt`): 12 of 14 mutants were killed, and the 2 survivors are equivalent for the contract (see the note below the table).
  | Probe | Class (what build 3 changed) | Mutants killed |
  |---|---|---|
  | `probe_row_scores_block_boundaries.py` | Position and block independence. Bit-identical vectors were placed at rows 2047/0, 2047/1, 2048/2047, 0/2048, 4095/2048/2047/0 and 4096/4095/2048/1 of corpora of exactly 2048, 2049, 4096 and 4097 rows. Their chunk_ids sort in the reverse of row order. `search` (dense and hybrid) returns them in chunk_id order, ahead of the fillers. Also checked: one row scored alone gives the same bits as at rows 0, 1, 2047, 2048, 2049, 4095 and 4096 (f64, f32-derived, big, tiny). | BLAS `block @ q` per block; whole-matrix BLAS product; last block dropped |
  | `probe_dense_overflow_every_block.py` | Overflow and NaN in every block. An inf row (1e200·1e200·384) or a NaN row (inf − inf) at row 0, 2047, 2048, 4095 or 4096 of a 4097-row corpus raises `EmbedError` in dense and hybrid mode. Sparse mode still ranks. The error is still `EmbedError` under `np.seterr(all="raise")`, underflow alone still ranks, and the caller's NumPy error state is unchanged. | dense finite check removed; finite check only in the first block; `errstate` removed; last block dropped |
  | `probe_dense_reference_order.py` | Correctness against a float64 reference. There are 4 trials of 2100 rows each (they cross the block), float64 and float32-derived, with exact duplicates and near-duplicates (1e-9 noise). The dense top 100 equals the order by `(-math.fsum(d·q), chunk_id)`. Differences are allowed only between items within 1e-12 of each other, and none occurred. Exact duplicates come out contiguous and in chunk_id order. | float32 score arithmetic |
  | `probe_hybrid_rrf_ties.py` | Hybrid RRF ties. Cross ties (X is dense 1st and sparse 2nd, Y is dense 2nd and sparse 1st), single-list ties, and random corpora with many fused ties (70 chunks, top_k 1–100, 40 shuffles) all give one order for every corpus permutation, with no duplicates. The result equals `rrf()` of the dense and sparse lists cut at max(50, top_k). | dense/sparse lists swapped; candidate cut fixed at 50 |
  | `probe_cache_env_mappings.py` | `cache_size_from_env` with Mapping kinds. dict, a copy of the environ, MappingProxyType, ChainMap, UserDict, OrderedDict, a `collections.abc.Mapping` subclass, a dict with `__missing__`, defaultdict(str), Counter and `os.environ` all work. An absent key gives 1000 and is never inserted; "  42 " gives 42. A present str-subclass, None or bytes value raises `EmbedError`. `QueryEmbedder()` reads `os.environ` ("12" gives capacity 12; "1e3" raises `EmbedError`). | `None` value treated as unset; `isinstance(raw, str)`; lookup without a presence check; `isinstance(environ, dict)` |
  The two surviving mutants: `blas_matvec` passes `probe_dense_reference_order` because its error stays inside the 1e-12 tolerance, but it is killed by `probe_row_scores_block_boundaries`. `rrf_tie_by_id` (fused ties broken by point id) is still deterministic, so it passes; the locked contract (T13) only requires determinism.
- With the new probes: `python -I docs/plans/pcheck.py probes` → exit 0, `Probes OK (59 passed)`.
- Locked with `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-embeddings --add`, which printed `Locked 66 file(s) (lock c84d27c062ee)`. `verify-snapshot` then gave `Snapshot OK (66 locked, lock c84d27c062ee)`. A fresh anchor copy (`/tmp/anchor2.c6pV2f/anchor.py`) with `c84d27c062ee` gave exit 0, `ANCHOR OK (lock c84d27c062ee, 66 files)`. Output is in `snapshot_add.txt`.
- **Performance** (`explore/perf3.py`, output in `perf.txt`). On 20,000 chunks (2 parts), one `search` call took 1.45 s dense, 1.36 s sparse and 1.63 s hybrid. `_row_scores` on 10,000 rows took 0.107 s, so validation is still most of the cost. All times are under the 5 s limit.

### Full suite
Not run. §7 step 5 runs the full suite only when steps 1–4 pass, and step 4 found defect D4.

### Defects
| ID | Severity | Reachability | Finding | Reproduction |
|---|---|---|---|---|
| D4 | nit | **Direct API only:** `ingest.embed.cache_size_from_env(environ)` with a Mapping whose lookups raise. `QueryEmbedder` and the CLIs always pass `None`, which means `os.environ`, so they cannot reach it. | This is what is left of the V2-O2 class (L1, rule 12: bad input must raise `EmbedError`). Build 3 checks `isinstance(environ, Mapping)`, then runs `CACHE_ENV in environ` and `environ[CACHE_ENV]` unguarded. A Mapping whose lookup raises lets that exception through. The stdlib `os.environb` (a `Mapping[bytes, bytes]`, the wrong type for a `Mapping[str, str]` parameter) raises `TypeError: bytes expected, not str`. A Mapping whose `__contains__` says yes but whose `__getitem__` raises gives a bare `KeyError`. R13 covered only non-Mappings, so this case was missed. | `python -I docs/plans/2026-12-18-embeddings/evidence/tester-verify3/repro_d4_env_mapping_errors.py` → exit 1 (output in `repro_d4_env_mapping_errors.txt`: `os.environb: TypeError`, `BadKeyMapping: TypeError`, `LyingMapping: KeyError`). Fix direction: turn a failing presence check or lookup into `EmbedError` (`raise EmbedError(...) from exc`), or reject a Mapping whose keys are not `str`. A class regression should cover `os.environb`, a Mapping that raises `TypeError` on lookup, and one that raises `KeyError` after `__contains__` returns True. |

### Observations (not defects of the build; for the Orchestrator)
- **V3-O1 (nit, docs/plan wording):** the `search` docstring says "ties broken by chunk_id ascending". In hybrid mode, a tie in the fused RRF score between chunks that are not tied in either list follows `rrf`'s own documented rule instead: first appearance, which puts the dense list first. For example, chunk `m-x` (dense 1st, sparse 2nd) comes before `a-y` (dense 2nd, sparse 1st). The result is deterministic and does not depend on corpus order (`probe_hybrid_rrf_ties.py`), which is what T13 requires. Either reword the docstring or decide at G2 which rule hybrid should use.
- The build 3 dense fix holds: no position dependence was found in any block layout, float32-derived input, extreme magnitude or overflow position. Exploration scripts: `evidence/tester-verify3/explore/`.
- V2-O1 and V2-O3 (known limits from Verify 2) were not re-tested.

### Verdict
**FAIL**: 1 nit defect. D4: `cache_size_from_env` lets a `TypeError`/`KeyError` from a Mapping's lookups escape instead of `EmbedError`. It is reachable through the direct API only. The D3 fix passes all new probes (block boundaries, overflow in every block, float64 reference, hybrid ties). Results:
- Anchor OK (lock 9537ca491b7b).
- Locked tests: 1461 passed in each of 3 runs.
- Focused: 1834 passed. Samples: 37 passed.
- Probes: 54 passed before the new probes, 59 after.
- Model tests could not run here (Hugging Face 403).
- Full suite not run (§7 step 5).

Current lock: **lock c84d27c062ee**.
