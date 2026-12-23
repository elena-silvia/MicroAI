# Test report: qdrant-index (step 6, phase B)

## Baseline
- **Base:** `df541030f2f9aa288c53fe821c7b69a2eac309df` (untouched tree; only the task folder was untracked)
- **Command:** `python -m pytest -q -p no:cacheprovider --basetemp=/tmp/qidx_base --junitxml=docs/plans/2026-12-18-qdrant-index/evidence/tester/baseline.xml`
- **Result:** exit 0 · `2386 passed, 53 deselected in 23.66s` · existing failures: none
- **Evidence:** `evidence/tester/baseline.txt`, `evidence/tester/baseline.xml`
- **Environment notes:** Python 3.13.18; qdrant-client 1.20.1, python-dotenv 1.2.3, PyYAML 6.0.3, httpx installed. No Qdrant server (Docker Hub blocked), so T18 (`-m qdrant`) runs only on the laptop. **Library fact found during Red:** `import qdrant_client` (any submodule) imports `fastembed` and `onnxruntime` when fastembed is installed (`qdrant_client/fastembed_common.py`), which conflicts with the literal AC10 → CR-2.
- **Probes on Base:** `python -I docs/plans/pcheck.py probes` → 59 existing probes pass; the 6 new `qdrant_index` probes fail (ImportError, expected) — `evidence/tester/probes_base.txt`.

## Attack matrix
Entry points: `target_from_env`, `QdrantTarget` (repr/str), `connect`, `ensure_collection`, `upsert_chunks`, `index_chunks`, `hybrid_search`, `collection_info`, `main` (CLI: index, `--search`, `--check`, `--recreate`, `.env` loading), module import (AC10), `docker-compose.yml`. All functions are reached directly with an injected client; the CLI reaches them through `connect` (patched) and the step 6A embedder (`load_backends` patched).

| Class | Attack | Entry points | Tests / probes |
|---|---|---|---|
| entry paths | every public function reached directly; CLI reaches target_from_env → connect → ensure/upsert/stale/verify, QueryEmbedder → hybrid_search, collection_info; `.env` path | all, CLI | T1–T15, M10, M11; `probe_fault_every_call` |
| entry paths (not testable here) | real HTTP server: payload index creation (ignored by in-memory mode), server RRF order, server 404 for missing collection, empty sparse query on the server | ensure, search | T18 (laptop, `-m qdrant`) |
| tampering / forgery | EmbeddedChunk subclass, forged point_id, duplicate point id, dict posing as a chunk; forged QueryVectors (list dense, tuple sparse, subclass, dict); stored payload tampered in the collection (extra key, embed_text kept, wrong types); client returns permuted order / non-finite score | upsert, index, search | T7, M8, T12, M1; `probe_search_invariants` |
| malformed input | wrong types for every arg; `chunks` not a sequence; bad URLs (`:memory:`, path, `file://`, no scheme, `ftp://`); environ not a Mapping, non-str values; wrong collection config (size, distance, missing/renamed/unnamed dense, sparse missing / no IDF) | all | T2, T7, T11, T5; `probe_l1_type_matrix`, `probe_target_grammar` |
| ordering | hits kept in the client's order (never re-sorted), also when the client hands back a permuted list; insert order of chunks shuffled in re-index rounds | search, index | T10, M1; `probe_search_invariants`, `probe_stale_random` |
| type and value edges | `prefetch_k == top_k`, `top_k` 1/100, `prefetch_k` 500, 64-char collection, value of exactly 2048 chars; whitespace-only key → None; trailing newline in collection name (`re.match(...$)` trap) | search, target, collection | M13, M4, T2, T1, T11 |
| budget and caps | `batch_size` 0/1025, `top_k` 0/101, `prefetch_k` < top_k / 501, env value 2049 chars (URL and key), collection 65 chars; count verified per doc after indexing (lost point, surviving stale point) | upsert, index, search, target | T11, T2, T9, M3 |
| leaks | API key in repr/str, in every IndexingError (bad URL next to a key, over-long key, refused connection), in the exception chain, in root logs at DEBUG, in CLI stdout/stderr; `embed_text` in stored payloads and in hits | target, connect, CLI, upsert, search | T3, M11, T6, T10; `probe_target_grammar` |
| failure handling | every client call raising UnexpectedResponse (401/404/500/503), ResponseHandlingException, ConnectionError family, TimeoutError, httpx errors — all-calls and one-method-at-a-time; invalid input writes nothing and deletes nothing; wrong config never reused or silently dropped | all | T13, M9, T7, M2, T5; `probe_fault_every_call` |
| idempotence / stale | same input twice → same points, `deleted_stale 0`; fewer chunks; new revision; other docs untouched; look-alike doc ids; random multi-round model check; CLI `--recreate` | index, CLI | T6, T8, M5, M10, T14; `probe_stale_random` |
| side effects at import | no fastembed (own import), no dotenv, no client constructed | module import | T17; `probe_import_light` |
| deployment | compose image tag, 127.0.0.1-only ports, named volume | `docker-compose.yml` | T16 |
| legacy | existing modules unchanged; full suite must stay 2386 passed (+ new tests) | whole suite | Verify full-suite reconciliation |
| **lesson L1** | bool / float / str / None / bytes / list / NumPy ints / int subclass for `batch_size`, `top_k`, `prefetch_k`; non-bool `recreate`; non-str or empty `part`, `name`, `collection`; non-Mapping `environ`; non-target `connect` arg | all | T2, T11, T3 (`connect`), M13; `probe_l1_type_matrix` |
| **lesson L5** | caps checked where read and one past each limit: `batch_size` 1..1024, `top_k` 1..100, `prefetch_k` top_k..500, env values ≤ 2048 (raw length, before strip), collection ≤ 64; collection size verified after indexing | upsert, index, search, target | T11, T2, T3, T9, M3, M13 |
| **lesson L6** | every EmbeddedChunk validated whole before the first write (bad item last, batch_size 2 → nothing written; index_chunks also deletes nothing); QueryVectors validated before any query; existing collection config validated whole; payloads returned by Qdrant validated before building SearchHit | upsert, index, search, ensure | T7, M2, M8, T5, T12 |
| **lesson L7** | non-finite score (nan/±inf at first and last position) → IndexingError; order is Qdrant's (no re-sort, also for a permuted response) | search | T12, M1, T10; `probe_search_invariants` |
| **lesson L8** | stored ids are exactly `embed.point_id(record)`; control character in `doc_id` refused; stale cleanup matches `doc_id` exactly (no prefix/case/substring collisions: `doc-a` vs `doc-a2`, `DOC-A`, `doc`, `xdoc-a`) | index, upsert | M5, T7 (`control_char_doc_id`), T12 (`doc_id_control_char`); `probe_stale_random` |

Not attacked: upsert batch sizes per client call (qdrant-client's `upload_points` batches internally, so per-call counts are not a contract); points of documents that vanished from `data/chunks` (out of scope, `--recreate`); empty local `QDRANT_URL=""` (either reading is plausible; CR-1 k).

## Red

### Files (Tester-owned, plan §5)
- `tests/test_index.py` — T1–T17, M1–M14 (in-memory `QdrantClient(":memory:")` wrapped by `ProxyClient`, a QdrantClient subclass that records calls and injects faults / rewrites results; fake dense/sparse backends for the CLI)
- `tests/test_index_qdrant.py` — T18 (3 tests), module-level `pytestmark = pytest.mark.qdrant`, real server at `QDRANT_URL` (default `http://localhost:6333`), temp collection `microai_test_<uuid hex>` dropped in teardown, synthetic vectors only. Cannot pass here (no server; Docker Hub blocked) — runs on the laptop: `docker compose up -d qdrant` then `python -m pytest -q -p no:cacheprovider -m qdrant`.
- Probes `docs/plans/_probes/qdrant_index/`: `probe_import_light`, `probe_target_grammar`, `probe_l1_type_matrix`, `probe_stale_random`, `probe_search_invariants`, `probe_fault_every_call` (no network, no models; 0.9–4.1 s each against the reference implementation).

### Per ID (run 1; runs 2 and 3 identical)
| ID | Test(s) | AC / lesson | Count | Result on Base | Expected reason? |
|---|---|---|---|---|---|
| T1 | local defaults, local values (7), cloud values (2), environ=None, frozen | AC1 | 12 | FAIL ImportError | yes |
| T2 | 36 refusals (name, environ, value types, URLs, caps, cloud missing/http), IndexingError ⊂ RuntimeError, 2048-char values accepted | AC1, L1, L5 | 38 | FAIL ImportError | yes |
| T3 | repr/str, 5 target errors with key, refused connection (2 calls) at 127.0.0.1:9 with proxies off, connect refuses non-target | AC1, AC6 | 9 | FAIL ImportError | yes |
| T4 | creation + 4 keyword payload indexes (recording), second call no-op, custom collection | AC2 | 3 | FAIL ImportError | yes |
| T5 | 9 wrong configs → IndexingError then recreate fixes; recreate drops points; index_chunks refuses wrong config | AC2 | 11 | FAIL ImportError | yes |
| T6 | ids/payload/vectors, twice → same, 5 batch sizes | AC3 | 7 | FAIL ImportError | yes |
| T7 | 12 invalid-chunk kinds → nothing written, 5 non-sequence `chunks` | AC3, L6 | 17 | FAIL ImportError | yes |
| T8 | fewer chunks → stale removed + stats + idempotent; new revision; IndexStats frozen | AC4 | 3 | FAIL ImportError | yes |
| T9 | client drops a point after the write → IndexingError | AC4 | 1 | FAIL ImportError | yes |
| T10 | dense + sparse surface, part filter, SearchHit types, Qdrant order; top_k 1/3/6; empty sparse; unknown part → [] | AC5, L7 | 6 | FAIL ImportError | yes |
| T11 | top_k (11), prefetch_k (11), part (6), batch_size (10), recreate (6), collection (13 × 5 functions) | AC5, L1, L5 | 57 | FAIL ImportError | yes |
| T12 | 10 invalid stored payloads; nan/inf/-inf at first/last position | AC5, L6, L7 | 16 | FAIL ImportError | yes |
| T13 | 8 fault kinds × 5 functions (every call fails) | AC6 | 40 | FAIL ImportError | yes |
| T14 | CLI index ×3 (stats, idempotent, stale), `--search`, `--check`, 8 usage errors, missing cloud vars (2), no chunk files | AC7 | 14 | FAIL ImportError | yes |
| T15 | `.env` in cwd loaded, environment wins | AC7 | 1 | FAIL ImportError | yes |
| T16 | compose image, 127.0.0.1 ports, named volume | AC8 | 1 | FAIL `AssertionError: docker-compose.yml missing` | yes (file missing) |
| T17 | import with fastembed blocked; nothing heavy beyond qdrant_client; no client; no dotenv (CR-2 reading) | AC10 | 2 | FAIL (subprocess `ModuleNotFoundError: No module named 'ingest.index'`) | yes |
| T18 | real server: ensure + payload index schema + index + idempotent + stale + search + empty sparse; wrong config + recreate; missing collection → IndexingError | AC9, AC2–AC6 | 3 | FAIL ImportError (collected by default on Base; marker not yet registered → 1 PytestUnknownMarkWarning) | yes |
| M1 | client returns reversed order → kept | L7, AC5 | 1 | FAIL ImportError | yes |
| M2 | index_chunks with an invalid chunk writes and deletes nothing | L6, AC4 | 1 | FAIL ImportError | yes |
| M3 | stale point survives cleanup → count check raises | L5, AC4 | 1 | FAIL ImportError | yes |
| M4 | valid collection names end to end (green control after build) | L1, L5 | 4 | FAIL ImportError | yes |
| M5 | stale cleanup exact doc_id; ids == point_id(record) | L8, AC4 | 1 | FAIL ImportError | yes |
| M6 | caller records not mutated | AC3 | 1 | FAIL ImportError | yes |
| M7 | one query_points: 2 filtered prefetches (dense/sparse, prefetch_k), RRF, limit top_k | AC5 | 1 | FAIL ImportError | yes |
| M8 | 7 forged/corrupt QueryVectors refused before any query | L6 | 7 | FAIL ImportError | yes |
| M9 | each client method used by each function fails alone → IndexingError (3 fault kinds × 5 functions) | AC6 | 15 | FAIL ImportError | yes |
| M10 | CLI `--recreate` drops other docs | AC7 | 1 | FAIL ImportError | yes |
| M11 | CLI Qdrant failure: exit 1, one line with target name + URL, no key in output/logs (index, `--check`, `--search`) | AC6, AC7 | 3 | FAIL ImportError | yes |
| M12 | §4 constants | §4 | 1 | FAIL ImportError | yes |
| M13 | search bounds accepted (green control after build) | L1, L5 | 4 | FAIL ImportError | yes |
| M14 | collection_info keys and values | §4, AC7 | 1 | FAIL ImportError | yes |
| **Total** | | | **283** | **283 failed, 0 passed, 0 errors, 0 skipped** | all expected |

Green controls (labelled; pass only after build): T2 `value_at_cap_accepted`, M4, M13. No test passes on Base, so no change request for an already-passing test.

### 3-run summary
Command (run N = 1, 2, 3, serial, fresh basetemp each):
`python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_index_qdrant.py --basetemp=/tmp/qidx_redN --junitxml=docs/plans/2026-12-18-qdrant-index/evidence/tester/red_runN.xml`
- Run 1: exit 1 · `283 failed, 1 warning` · 280 ImportError (`cannot import name 'index' from 'ingest'`), T16 compose missing, T17 ×2 subprocess `ModuleNotFoundError: ingest.index`
- Run 2: identical · Run 3: identical (same test ids and same failure messages in all three junit files)
- Evidence: `evidence/tester/red_run{1,2,3}.txt|.xml`, `red_run{1,2,3}_classified.txt` (classifier: `classify_junit.py.txt`)

### Sanity check against a throwaway implementation (outside the repo)
- A minimal implementation written to the plan contract at `/tmp/refcheck` (a copy of the tracked tree + `ingest/index.py`, `docker-compose.yml`, `qdrant` marker; not delivered, not in evidence): `280 passed, 3 deselected` (T18 deselected; it fails without a server as expected), all 6 probes exit 0 (fault probe 272 injected faults).
- 30 planted bugs (key in repr, no trim, cloud http accepted, IDF unchecked, embed_text in payload, validate per batch, no stale delete, no count verify, delete ignoring doc_id, re-sorted hits, no finite check, no payload check, narrow exception wrapping, dense-only / sparse-only prefetch, outer-only filter, top_k cap 1000, bool accepted, `re.match(...$)` collection check, dotenv override, CLI error without target, unwrapped get_collection / count, module-level dotenv import, no payload index, silent recreate on wrong config, batch cap off, cap measured after stripping, prefetch lower bound 1, no duplicate check): **30/30 caught** by `tests/test_index.py`; 11 of 12 probe-targeted mutants caught by the probes (the 12th, cap after stripping NULs, is caught by T3). Evidence: `evidence/tester/refcheck.txt`.

### Red scope and lock
- `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index --phase red` → `Red scope OK (2 allowed paths)`, exit 0 (`evidence/tester/scope_red.txt`)
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index docs/plans/DEV_PIPELINE.md` → `Locked 70 file(s) (lock 5d45ebf66001)`, exit 0 (`evidence/tester/snapshot.txt`); anchor check (Appendix C, temp copy) → `ANCHOR OK (lock 5d45ebf66001, 70 files)`; `verify-snapshot` → `Snapshot OK (70 locked, lock 5d45ebf66001)`
- **lock 5d45ebf66001**

### Change requests raised
- **CR-1** (non-blocking): readings the locked tests pin where §2/§4 leave room (CLI seam and output, error shapes, accepted error types, payload key set, stored config and info values).
- **CR-2** (needs a user decision; Red not blocked): AC10 as written conflicts with qdrant-client 1.20.1, which imports fastembed itself; T17 pins the achievable reading.

### Plan amendment 1 re-lock (2026-12-21)
- Anchor (Appendix C, temp copy) vs `5d45ebf66001` → `LOCK MISMATCH: disk a0dbdf9760b7 != expected 5d45ebf66001`, exit 1 (expected: plan.md edited).
- `verify-snapshot` → only `CHANGED OR MISSING: docs/plans/2026-12-18-qdrant-index/plan.md`; no other locked file changed.
- Amended AC10 (§2, §10 Amendment 1) checked against T17: `test_t17_import_without_fastembed_available` (fastembed unimportable → import succeeds, no dotenv, no client) and `test_t17_import_adds_nothing_heavy_beyond_qdrant_client` (nothing heavy added beyond `import qdrant_client`, no dotenv, no client) already pin it; no test change.
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index docs/plans/2026-12-18-qdrant-index/plan.md --replace` → `REPLACED LOCK: …/plan.md`, `Locked 70 file(s) (lock a0dbdf9760b7)`, exit 0; `verify-snapshot` → `Snapshot OK (70 locked, lock a0dbdf9760b7)`; anchor → `ANCHOR OK (lock a0dbdf9760b7, 70 files)`, exit 0.
- **lock a0dbdf9760b7**

## Verify, attempt 1 (2026-12-21, fresh Tester)

**Verdict: FAIL** — 1 major defect (D1), 1 minor defect (D2). Locked tests, focused set and all probes pass; new adversarial probes found D1/D2. Full suite not run (§7.5: only if steps 1–4 pass).

### Receipts (evidence in `evidence/tester-verify/`)
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor | `python -I /tmp/tv_anchor_843/anchor.py docs/plans/2026-12-18-qdrant-index a0dbdf9760b7` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock a0dbdf9760b7, 70 files)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (70 locked, lock a0dbdf9760b7)` |
| Locked ×3 | `python -m pytest -q -p no:cacheprovider tests/test_index.py --basetemp=/tmp/qv_lockedN --junitxml=…/locked_runN.xml` (N=1,2,3, serial) | 0,0,0 | `280 passed, 2 warnings` each; per-test-id outcomes identical across the 3 junit files (warnings = qdrant-client "Api key is used with an insecure connection") — `locked_run{1,2,3}.txt/.xml` |
| Focused | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py --basetemp=/tmp/qv_focused` | 0 | `1294 passed, 2 warnings` — `focused.txt` |
| Probes (before) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (65 passed)` — `probes.txt` |
| Probes (with new) | same | 0 | `Probes OK (69 passed)` — `probes_with_new.txt` |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `2955 added lines, 0 secret hits, 4 review hits` (2 `type: ignore` in tests, 2 `tempfile` in probe_v_cli_dotenv — reviewed, fine) |
| Lock new probes | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index --add` | 0 | `Locked 74 file(s) (lock f83a2d2df252)`; verify-snapshot OK; anchor vs f83a2d2df252 → `ANCHOR OK (lock f83a2d2df252, 74 files)` — `snapshot_add.txt` |
| Real server `-m qdrant` | not run | – | no Qdrant server here (Docker Hub blocked); recorded, not a failure |
| Full suite | not run | – | §7.5: defects found in step 4 |

### New adversarial probes (locked, all pass on the current code)
| ID | Probe | Class | Mutation check (copy outside repo) |
|---|---|---|---|
| A1 | `probe_v_rechunk_model.py` | stale/idempotence: 30 rounds, 5 look-alike docs, non-prefix chunk-id subsets, changed content under the same point id, batch sizes 1 / N-1 / N / N+1 / 1024; whole collection (ids, payloads, normalised dense) vs model; identical re-run → deleted_stale 0 | caught no-stale-delete, skipped last batch, wrong deleted count |
| A2 | `probe_v_search_edges.py` | search edges: empty collection, zero-point parts (`P1` vs `P10`, case, spaces), top_k > available, empty / foreign / unknown sparse terms, prefetch_k = top_k = 100, unicode part | caught unfiltered sparse prefetch, unfiltered empty-sparse query |
| A3 | `probe_v_key_echo_server.py` | leaks: local stub server answering 401/403/500/502 with the api-key echoed (JSON and text); keys with regex metachars, quotes, backslashes, tab, 2 chars, URL substring; every public function's message/repr/formatted traceback, DEBUG logs of root/httpx/httpcore/qdrant_client/urllib3, CLI `--check` output (exit 1, one line, no traceback) | caught scrub of raw form only |
| A4 | `probe_v_cli_dotenv.py` | `.env` via CLI: BOM, double/single quotes, `export`, comments + trailing comment, CRLF, spaces around `=`, `#` inside a quoted key, no-override (local and cloud), latin-1 / UTF-16 file → one line, no traceback | caught `override=True` |

**lock f83a2d2df252**

### Defects
**D1 · major · `connect` / client calls let non-IndexingError exceptions out for target values that `target_from_env` accepts; the CLI prints a traceback; for a non-ASCII key the raw exception object holds the full key.**
- Repro (direct API): `target_from_env("cloud", {"QDRANT_CLOUD_URL": "https://h.example", "QDRANT_CLOUD_API_KEY": "café-k3y"})` is accepted; `connect(t)` raises `UnicodeEncodeError` (httpx encodes header values as ASCII) — not IndexingError; `repr(exc)` / `exc.object` contain the whole key. Same for `“k3y”` (smart quotes) and `ab\u00a0cd` (NBSP). URLs accepted by `_check_url` but rejected by the client: `https://h\u3000x`, `http://h%00:1` → raw `urllib3.exceptions.LocationParseError` from `connect`; `http://xn--zz:6333` → `connect` OK, then `collection_info` raises raw `idna.core.IDNAError` (ValueError family is not in `_CLIENT_ERRORS`). Script: `evidence/tester-verify/repro_d1.py.txt`, output `repro_d1.txt`.
- Repro (CLI): `.env` with `QDRANT_CLOUD_URL=https://example.invalid` and `QDRANT_CLOUD_API_KEY=café-k3y`, run `python -m ingest.index --target cloud --check` → exit 1 with a full Python traceback ending `UnicodeEncodeError: 'ascii' codec can't encode character '\xe9'…` (`repro_d1_cli.txt`). Breaks AC1 (bad value → IndexingError), AC7 / CR-1 c (one line, no traceback) and AC1's key rule in spirit (the key travels in an unscrubbed exception object to any error reporter that records args/repr).
- Reachability: public CLI and direct API; realistic — keys pasted from a web page / chat often carry smart quotes, NBSP or zero-width characters.
- Fix direction: `_check_key` accepts only visible ASCII (header-safe) and refuses anything else with IndexingError (no echo); `_check_url` checks the host is IDNA-encodable / has no percent-escapes (or `connect` and `_call` also convert `ValueError`/`UnicodeError` from the client into IndexingError, not chained). Class regression test: every key/URL that `target_from_env` accepts must either `connect` and fail a call with IndexingError, or be refused up front.

**D2 · minor · key scrubbing is incomplete for echoed error bodies, and the unscrubbed original stays reachable.**
- Repro: a server (or proxy) answering 401 with a JSON body that echoes the api-key header; key `quo"te-SEKRIT-1` → IndexingError message contains `quo\"te-SEKRIT-1` (JSON-escaped form is not scrubbed; only raw and Python-repr forms are). For any key, `IndexingError.__context__` is the original `UnexpectedResponse` whose `.content` holds the raw key (`raise … from None` only suppresses printing). Script `repro_d2.py.txt`, output `repro_d2.txt`.
- Reachability: direct API / CLI, but only against a server that echoes the key (real Qdrant does not) and, for the message, a key containing `"`, `\` or non-ASCII. Module docstring says "the original exception is not chained", which is not literally true.
- Fix direction: also scrub `json.dumps(key)[1:-1]`; raise the IndexingError outside the `except` block (or clear `__context__`) so the original is not retained.

### Observations (not defects of this task)
- O1 (pre-existing, embed.py): `--search` and indexing when the FastEmbed model cannot be downloaded → `ValueError: Could not load model BAAI/bge-small-en-v1.5 from any source.` with a full traceback (`embed.load_backends` does not convert it; same in `ingest.embed` and `eval.recall` CLIs). Reachable on the laptop when offline on first run. embed.py is out of scope; suggest a follow-up or CR.
- O2: an unparsable `.env` line → python-dotenv's own warning `python-dotenv could not parse statement starting at line N` on stderr (2 stderr lines on error; content not echoed). A malformed `QDRANT_API_KEY="…` line is silently dropped (local then runs without a key).
- O3: environment `QDRANT_URL=` (set but empty) wins over a value in `.env` (no-override) and then means "unset" → default `http://localhost:6333`. Consistent with CR-1 a/j, but silent.
- O4: query string / fragment in the URL (`?x=1`, `#frag`) are accepted and silently dropped by qdrant-client; a URL path is used as prefix (`/prefix/collections/...`). Uppercase scheme (`HTTPS://`) is refused (strict, fine). IPv6 `http://[::1]:6333` builds a correct rest URI (no IPv6 here to connect).
- O5: `ensure_collection` skips a payload index that already exists under the field name without checking its schema (e.g. `part` indexed as `text`/`integer` would be reused silently). AC2 only demands vector-config checks; L6 "existing collection config validated whole" arguably covers it.
- O6: a key that is a substring of the URL (or a very short key) is scrubbed out of the URL/message text too (messages become `http://***.0.1…`) — no leak, just mangled messages; httpx's own INFO log prints the URL (fine, the URL is not secret).
- O7: `pipeline.md` — the Coder's Build row was appended after the Change requests section instead of the Log table.

### Server-only risks (inspection of `ingest/index.py` and `tests/test_index_qdrant.py`; cannot run here)
- Payload indexes: in-memory ignores them (UserWarning each `ensure_collection`); on the server `payload_schema` is read and existing indexes skipped — T18 asserts keyword schemas. Low risk.
- `count(count_filter=doc_id ∧ ¬has_id)`, `delete(FilterSelector(... must_not HasIdCondition))`, `query_points` with two filtered prefetches + RRF, and the plain dense query with `query_filter` are all server-supported REST shapes (Coder's stub capture matches). Low risk. If Qdrant Cloud strict mode is on, unindexed filters are refused — all filters here use indexed fields (`part`, `doc_id`) plus ids, so OK.
- `_hit` requires `id == embed.point_id(payload)`: the server returns UUIDs canonical lower-case hyphenated, and `point_id` is `str(uuid5)` — same form. `section_path` is a list in records (`Chunk.to_dict`), so JSON round-trip keeps equality. Low risk.
- `upsert` / `delete` status must be `COMPLETED`: with `wait=True` the server returns `completed`. Low risk. `batch_size` 1024 × 384 floats ≈ 8 MB JSON, under the 32 MB default request limit.
- `HasIdCondition(has_id=<all ids of a doc>)`: request size grows with the doc's chunk count (thousands for full manuals) — fine for REST, worth watching.
- qdrant-client defaults the port to 6333 when the URL has none (also for `https://…cloud.qdrant.io`); Qdrant Cloud serves 6333, so fine, but a URL without port behind a 443-only proxy would fail (IndexingError, not silent).
- T18 search expectation (`{a[1], a[2]}` for top_k 2) holds under RRF by construction (a[2] is first in sparse, a[1] first in dense). No test change suspected.

## Regressions for D1, D2, O1 (2026-12-21, Tester — regressions)

Class regression tests appended to `tests/test_index.py` (section "R1-R5"; existing tests untouched: the diff against the f83a2d2df252 version only adds 3 stdlib imports — `threading`, `http.server`, `urllib.parse.quote` — and the appended block, 0 removed lines). Every synthetic key holds the marker `SEKRIT`, so a leak is caught whole, partly, or in any encoding that keeps the letters. No external network: connections go only to 127.0.0.1:9, `.invalid` hosts (RFC 2606) or a stub server started by the test, with proxies off.

### Cases
| ID | Defect / AC | Entry paths | Cases | Asserts |
|---|---|---|---|---|
| R1 | D1 · AC1, AC6, AC7, L6 | `target_from_env("local", …)` and the `QdrantTarget(...)` constructor → `connect` → all 5 public functions | 12 keys (é, smart quotes, NBSP inside / at end, emoji, zero-width space, ideographic space, ÿ, BOM, 1 space inside, several spaces, leading space) + 18 URLs (non-ASCII host / path, ideographic space in host / host+port / path, NBSP host, zero-width host, full-width dot, `%00` host / IP, `%41` host, `xn--zz`, `xn--zz.invalid`, empty host, port 0 / 65536 / abc / -1); × 2 entry paths = 60 tests | refused at entry with IndexingError, or `connect` and every public function raise IndexingError — never `UnicodeEncodeError` / `LocationParseError` / `IDNAError` / `ValueError`; key (and marker) absent from message, repr, formatted traceback, DEBUG logs; `__cause__` is None and nothing in the `__context__` chain (repr, str, args, `.content`, `.object`, `.source`) holds the key |
| R2 | D1 at the CLI · AC1, AC7, CR-1 c | `python -m ingest.index` via `main()` with the real `connect` (only embedding backends faked), values from `.env` | 14 `.env` cases (6 keys incl. cloud; 8 URLs incl. cloud `xn--zz.invalid`, `%00`, ideographic space, zero-width host, empty host, port 65536 / abc) × modes `--check`, index, `--search` = 42 tests | exit 1, exactly one stderr line starting `error:` (python-dotenv's own `could not parse statement` warnings ignored), no `Traceback`, no exception escaping `main`; marker absent from stdout, stderr, logs |
| R3 | D2 · AC1, AC6 | real `connect` to a local stub server that answers 401 echoing the `api-key` header; `collection_info`, `ensure_collection`, `hybrid_search` | 5 keys (`"`, `\`, `/ + = ? &`, tab, plain) × body forms raw / JSON-escaped (`json.dumps(key)[1:-1]`) / URL-encoded (`quote(key, safe="")`) × 3 calls = 45 tests | IndexingError message / repr hold none of the three forms nor the marker; `__cause__` None; `__context__` chain free of the key (incl. `UnexpectedResponse.content`). Base64 / other encodings deliberately not required (unbounded set; real Qdrant echoes nothing) |
| R4 | D2 chain rule · AC1, AC6 | in-memory `ProxyClient` with `fail_all`; all 5 public functions | 6 marked fault types (UnexpectedResponse 401 with marked `.content`, ResponseHandlingException(ConnectError), ConnectionError, TimeoutError, httpx.ConnectError, httpx.ReadTimeout) × 5 functions = 30 tests | `__cause__` None and no exception in the `__context__` chain holds the original's text (message not checked: these functions never saw a key) |
| R5 | O1 at this task's boundary · AC7, CR-1 c | `main()` index and `--search` modes, `ingest.embed.load_backends` raising | EmbedError, `ValueError("Could not load model BAAI/bge-small-en-v1.5 from any source.")` × 2 modes = 4 tests | exit 1, one `error:` line, no traceback / no exception escaping `main` |

### Red proof (current code, 3 serial runs, fresh `--basetemp`; evidence in `evidence/tester-regress/`)
| Run | Command | Exit | Result |
|---|---|---|---|
| 1–3 | `python -m pytest -q -p no:cacheprovider tests/test_index.py --basetemp=/tmp/rreg_runN --junitxml=docs/plans/2026-12-18-qdrant-index/evidence/tester-regress/red_runN.xml` (N=1,2,3) | 1,1,1 | `142 failed, 319 passed, 2 warnings` each; per-test outcomes identical across the 3 junit files |

- **Previously locked tests:** 280 of 280 pass in all 3 runs.
- **New tests:** 181 = **142 red**, 39 green.
- **Red reasons (expected):** R1 35 — raw `UnicodeEncodeError` (17), `LocationParseError` (14), `IDNAError` (4) escaping; R2 30 — `main` lets `UnicodeEncodeError` (15), `IDNAError` (6), `LocationParseError` (9) escape (CLI traceback); R3 45 — 12 message still holds the JSON-escaped or URL-encoded key, 33 `__context__` is the `UnexpectedResponse` whose `.content` holds the key; R4 30 — chained original kept (6 types × 5 functions); R5 2 — raw `ValueError` escapes `main`.
- **Green controls (labelled, pass now and must keep passing):** R1 25 — keys with inner/leading spaces (already usable → IndexingError on refused connection), NBSP at the end via `target_from_env` (trimmed), and URLs already refused or already converted (non-ASCII host/path, ideographic space in path, `%41` host, empty host, ports 0 / 65536 / abc / -1); R2 12 — key with inner space, empty host, port 65536 / abc (× 3 modes); R5 2 — EmbedError rows.
- **Achievability check (outside the repo):** a throwaway copy of `ingest/index.py` in `/tmp/rscratch/fix` with an ASCII-visible key check, ASCII/no-`%`/IDNA host check, `ValueError` added to converted errors, the IndexingError raised after the `except` block, JSON/URL-encoded scrub forms and `ValueError` caught in `main` → `tests/test_index.py` 461 passed. Not a recipe for the Coder; it only shows the tests can all pass together.
- **Probes:** `python -I docs/plans/pcheck.py probes` → `Probes OK (69 passed)` (unchanged).

### Re-lock
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor (before) | `python -I /tmp/anc_1551/anchor.py docs/plans/2026-12-18-qdrant-index f83a2d2df252` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock f83a2d2df252, 74 files)` |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` |
| Re-lock | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index tests/test_index.py --replace` | 0 | `REPLACED LOCK: tests/test_index.py` · `Locked 74 file(s) (lock c098e8ee3ec1)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (74 locked, lock c098e8ee3ec1)` |
| Anchor (after) | `python -I /tmp/anc_1551/anchor.py docs/plans/2026-12-18-qdrant-index c098e8ee3ec1` | 0 | `ANCHOR OK (lock c098e8ee3ec1, 74 files)` |

**lock c098e8ee3ec1**

Note: R5 makes the index CLI convert a `ValueError` from `ingest.embed.load_backends`; `ingest.embed` and `eval.recall` CLIs keep O1 (out of scope).

## CR-3/CR-4 test updates (Tester, 2026-12-21)

Both CRs accepted by the user (pipeline.md). Production code not touched; nothing committed. Evidence: `evidence/tester-cr34/`.

### What changed
- **CR-3 — `docs/plans/_probes/qdrant_index/probe_target_grammar.py`.** `KEYS` split into `KEYS_OK` (`"k"`, `"sk-probe-…"`, `"key with spaces inside"`, `"k"*2048`, `"x\ty"`: accepted and kept, absent from repr/str — unchanged check) and `KEYS_BAD` (`"ключ-ünïcode-🔑"`, plus the same D1 class as R1/R2: `é`, NBSP, zero-width space, smart quotes). Each `KEYS_BAD` key, via both `cloud` (valid `https://h`) and `local`, must raise `IndexingError` (accepted → defect; any other exception → defect) and the key text must not appear in `str(exc)`/`repr(exc)`. `KEYS = KEYS_OK + KEYS_BAD` still drives the bad-URL loop (key never in error). All other assertions (ok_cases, bad URLs, over-long key, bad target names) unchanged.
- **CR-4 — `tests/test_index.py`, the 7 secret-scan lines only.** R2 `.env` key cases now built with a helper `_quoted_env(var, value)` → `f"{var}='{value}'"`; the R3 JSON echo body uses `_ECHO_PREFIX = "invalid api" + "-key: "`. Equivalence checked: the 14 `_R2_CASES` (names, order, values) evaluate identical to the old file, the JSON body is byte-identical for sample keys; collected node ids identical (461 = 461, `diff` empty).

### Results
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor (before) | `python -I /tmp/tester_cr34/anchor.py docs/plans/2026-12-18-qdrant-index c098e8ee3ec1` | 0 | `ANCHOR OK (lock c098e8ee3ec1, 74 files)` |
| Locked tests ×3 (current code) | `python -m pytest tests/test_index.py -q -p no:cacheprovider --basetemp=/tmp/tester_cr34/btN` (N=1,2,3) | 0,0,0 | `461 passed, 2 warnings` each |
| Probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (69 passed)` |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `3389 added lines, 0 secret hits, 8 review hits` (review hits: `except Exception … # noqa: BLE001`, unchanged) |
| Probe catches old behaviour | probe run on a copy in `/tmp/tester_cr34/mutant` with `if key and not _KEY_RE.fullmatch(key):` → `if False:` | 1 | `DEFECT: 10 target problems, first: cloud: non-visible-ASCII key 'ключ-ünïco' accepted` |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` |
| verify-snapshot (before re-lock) | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 1 | only `probe_target_grammar.py` and `tests/test_index.py` changed |
| Re-lock | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index tests/test_index.py docs/plans/_probes/qdrant_index/probe_target_grammar.py --replace` | 0 | 2 × `REPLACED LOCK` · `Locked 74 file(s) (lock 113ad7dbcbbf)` |
| verify-snapshot | same as above | 0 | `Snapshot OK (74 locked, lock 113ad7dbcbbf)` |
| Anchor (after) | `python -I /tmp/tester_cr34/anchor.py docs/plans/2026-12-18-qdrant-index 113ad7dbcbbf` | 0 | `ANCHOR OK (lock 113ad7dbcbbf, 74 files)` |

**lock 113ad7dbcbbf**

## Verify, attempt 2 (2026-12-21, fresh Tester; after build 2 fixing D1, D2, O1 and the CR-3/CR-4 test updates)

**Verdict: FAIL** — 1 minor defect (D3, pre-existing since build 1, not introduced by build 2). D1, D2 and O1 are fixed: locked tests (incl. R1–R5), focused set and all 72 probes pass; build 2's stricter target validation accepts every real-world value tried; messages stay diagnosable without the exception chain. Full suite not run (§7.5: a defect was found in step 4).

### Receipts (evidence in `evidence/tester-verify2/`)
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor | `python -I /tmp/anchorKb8e/anchor.py docs/plans/2026-12-18-qdrant-index 113ad7dbcbbf` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock 113ad7dbcbbf, 74 files)` — anchor.txt |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (74 locked, lock 113ad7dbcbbf)` — verify_snapshot.txt |
| Locked ×3 | `python -m pytest -q -p no:cacheprovider tests/test_index.py --basetemp=/tmp/tv2_lockedN --junitxml=…/locked_runN.xml` (N=1,2,3, serial) | 0,0,0 | `461 passed, 2 warnings` each; per-test-id outcomes identical across the 3 junit files (461 ids, all passed) |
| Focused | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py --basetemp=/tmp/tv2_focused` | 0 | `1475 passed, 2 warnings` — focused.txt |
| Probes (before) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (69 passed)` — probes.txt |
| Probes (with new) | same | 0 | `Probes OK (72 passed)` — probes_with_new.txt |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `3862 added lines, 0 secret hits, 18 review hits` (reviewed: `tempfile` and deliberate broad `except … # noqa: BLE001` in probes/tests that turn any raw exception into a reported defect; `type: ignore` in tests) — constraints.txt |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` — scope.txt |
| Lock new probes | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index --add` | 0 | `Locked 77 file(s) (lock 61eda1ed5c81)`; verify-snapshot `Snapshot OK (77 locked, lock 61eda1ed5c81)`; anchor vs 61eda1ed5c81 → `ANCHOR OK (lock 61eda1ed5c81, 77 files)` — snapshot_add.txt |
| Real server `-m qdrant` | not run | – | no Qdrant server here (Docker Hub blocked); laptop only (AC9); recorded, not a failure |
| Full suite + baseline reconciliation | not run | – | §7.5: defect D3 found in step 4 |

### New adversarial probes (locked, all pass on the current code; each checked to fail on mutated copies outside the repo, `/tmp/tv2mut`)
| ID | Probe | Class | Mutants caught |
|---|---|---|---|
| A5 | `probe_v2_target_realworld.py` | build 2's stricter validation vs real values: Qdrant Cloud host `abc-123.eu-central-1-0.aws.cloud.qdrant.io` with `:6333`, without port, with `/`; `localhost`, `127.0.0.1`, compose `qdrant`, `host.docker.internal`, `10.0.0.5` (no port), `[::1]:6333`, `[2001:db8::1]`, punycode host, path prefix, upper-case host; keys UUID (with/without dashes), JWT-like (dots, dashes, underscores), base64url 32/43/64/86/128, standard base64 (`+/=`), hex-64, `sk-…`, punctuation-only base64 edges; surrounding whitespace trimmed. Accepted (local + cloud for https, `target_from_env` and `QdrantTarget`), kept exactly, not in repr/str, `connect` REST URI right (6333 default). End to end on a stub (127.0.0.1 and `localhost`): the server receives exactly the key in `api-key`; call ends in IndexingError "does not exist" | key regex without `.` (JWT refused), max key length 64, IPv6 bracket handling removed |
| A6 | `probe_v2_error_reasons.py` | after D2's `__context__` change: real client against closed port, 404 with Qdrant's JSON error, 503 text, 200 HTML, 200 wrong-shape JSON, TLS against plain HTTP, read timeout (1 s client) × collection_info / ensure_collection / upsert_chunks / index_chunks / hybrid_search (32 cases): IndexingError, `__cause__` and `__context__` None, message names the step + `failed:` + a short reason (`Connection refused`, `HTTP 404` + `Not found: Collection`, `HTTP 503` + body, `JSONDecodeError`, `ValidationError`, `SSL`, `ReadTimeout`), ≤ 400 chars, one line, no key; CLI `--check` (refused, 404): exit 1, one `error:` line naming `local (<url>)` and the reason | reason dropped from `_call`, `raise … from exc`, over-scrubbing `_scrub` |
| A7 | `probe_v2_backends_cli.py` | `_backends()` conversion via `main` (index and `--search`): `load_backends` patched after import raising FastEmbed's offline ValueError, UnicodeDecodeError, a ValueError subclass, a ValueError whose text holds the QDRANT key, EmbedError → exit 1, one `error:` line keeping the loader's reason, key never printed; a working loader is called once and its backends used (index prints `upserted: 3`, search prints hits) | `except ValueError` narrowed, reason dropped, `_one_line` without `_scrub` |

Scratch checks not kept as probes (outside the repo, `/tmp/tv2s`): `_scrub` leaves typical messages untouched with UUID / JWT / base64 / 32×`x` keys registered and removes raw, `repr`, `repr()[1:-1]`, JSON, URL-encoded, bytes-repr, dict/list-repr forms of keys with `'`, `"`, `\`, space, tab.

### Defects
**D3 · minor · a 200 response whose JSON has no `result` (or `"result": null`) escapes every public function as a raw `AssertionError`; the CLI prints a traceback.**
- Cause: qdrant-client 1.20.1 checks responses with `assert result is not None, "… returned None"` (51 sites in `qdrant_remote.py`); `AssertionError` is not in `_CLIENT_ERRORS`, and nothing else converts it.
- Repro (direct API): stub HTTP server answering every request `200 {"status":"ok"}`; `collection_info(connect(target_from_env("local", {"QDRANT_URL": url})))` → `AssertionError: Collection exists returned None`; same for `ensure_collection`, `index_chunks` ("Collection exists returned None"), `upsert_chunks` ("Upsert returned None result"), `hybrid_search` ("Search returned None"). Body `{"result":null}` gives the same. Script `evidence/tester-verify2/repro_d3.py.txt`, output `repro_d3.txt`; response fuzz (15 shapes, only these 2 escape) `fuzz_responses.py.txt` / `.txt`.
- Repro (CLI): same server, `QDRANT_URL=<stub>` `python -m ingest.index --target local --check` → exit 1 with a full traceback ending `AssertionError: Collection exists returned None` (breaks AC7 / CR-1 c "one line, no traceback" and plan §8 "every Qdrant error → IndexingError").
- Reachability: public CLI and direct API; needs `QDRANT_URL`/`QDRANT_CLOUD_URL` pointing at a non-Qdrant HTTP service or a misbehaving proxy that answers 200 JSON without `result` (e.g. a health endpoint on the wrong port). Not reachable against a healthy Qdrant. No key leak (the assertion text holds no key). Under `python -O` the asserts vanish and the existing None checks raise IndexingError.
- Fix direction: add `AssertionError` to the converted client errors (only around client calls in `_call`), or treat a `None` client result as IndexingError there. Class regression: every public function and the CLI against a stub answering 200 `{"status":"ok"}` / `{"result":null}` → IndexingError / one line.

### Observations (not defects)
- O8 (nit): a fully-qualified host with a trailing dot (`http://example.com.:6333`, valid DNS) is refused by `_HOST_RE`. Rare.
- O9 (nit): `cloud` with an `http://` URL says `cloud URL must start with https:// (embedded Qdrant is not supported)` — the parenthesis is misleading for this case.
- O10 (pre-existing class, embed boundary): `_backends()` converts only `ValueError`; onnxruntime errors from a corrupt model cache (`InvalidProtobuf`, `NoSuchFile`, `Fail` — plain `Exception` subclasses) would still escape the index CLI with a traceback. Outside O1's scope.
- O11 (nit): the CLI's `_one_line` truncates the whole `target: message` line to 300 chars, so a long URL plus a long server body can cut the reason; each message alone is already capped.
- O12 (extends O6): `_SECRETS` is process-global and keeps every key ever constructed, including refused ones; a short or common dev key (e.g. `qdrant`) mangles messages including the URL (`local (http://***:6333)`). No leak.
- O13: no IPv6 in this workspace (`AF_INET6` unsupported), so `[::1]` is checked only up to the client's REST URI, not end to end.

**lock 61eda1ed5c81**

## Regressions for D3 (2026-12-21, Tester — regressions)

Class regression tests appended to `tests/test_index.py` (section "R6-R9"; the first 1738 lines are byte-identical to the 61eda1ed5c81 version: 0 removed lines, 374 added, no new imports). Production code not touched (`sha256sum -c` of `ingest/index.py`, `docker-compose.yml`, `.env.example`, `pyproject.toml`, `requirements-runtime.txt`, `tests/test_index_qdrant.py` → all OK, `evidence/tester-regress2/production_unchanged.txt`); nothing committed.

**Stub:** `_FakeQdrant`, a local `HTTPServer` on 127.0.0.1 (proxies off, no external network) that speaks the 9 Qdrant REST endpoints `ingest.index` uses (`collection_exists`, `get_collection`, `delete_collection`, `create_collection`, `create_payload_index`, `upsert`, `count`, `delete_points`, `query_points`), keeps points in memory (filters `doc_id` / `part` / `has_id` evaluated), and answers the chosen endpoints (or `*` = all) with a malformed body and HTTP 200. Real `connect` + `target_from_env` with a key holding `SEKRIT`. Unknown routes are recorded and must stay empty; every malformed case asserts its malformed reply was actually served (`bad_hits ≥ 1`).

**Malformed 200 bodies (11 forms):** `no_result` (`{"status":"ok","time":…}`), `result_null`, `result_list` (`[1,2]`), `result_str` (`"garbage"`), `result_wrong_obj` (`{"unexpected":1}`), `result_inner_wrong` (right outer type, wrong fields: `{"exists":"maybe"}`, `config: null`, `status: null`, `count: null`, `points: null`, `[null]` for bool replies), `top_null` (`null`), `top_list` (`[]`), `empty_body`, `non_json` (text), `html_page` (`text/html`).

### Cases
| ID | Defect / AC | Entry paths | Cases | Asserts |
|---|---|---|---|---|
| R6 | D3 · AC6, §8, L6 | `collection_info`; `ensure_collection` (existing / missing / `recreate=True`); `upsert_chunks`; `index_chunks` (existing with a stale point / missing / `recreate=True`); `hybrid_search` (hybrid / dense-only) — 10 calls × each endpoint the call reaches (33 pairs; the other endpoints answer like Qdrant) × 11 forms = 363 tests | malformed reply at exactly one Qdrant call | IndexingError; `__cause__` and `__context__` None; key and marker absent from message, repr, formatted traceback, chain and DEBUG logs; never AssertionError / KeyError / TypeError / AttributeError / ValidationError (any other exception or no error → fail) |
| R7 | D3 as reported · AC6, §8 | same 10 calls, server answers EVERY request malformed (non-Qdrant service on the port) × 11 forms = 110 tests | | same as R6 |
| R8 | D3 at the CLI · AC7, CR-1 c | `main()` `--check`, index, `--search` (real `connect`, `QDRANT_URL`/`QDRANT_API_KEY` from the environment, fake embedding backends): all endpoints malformed × 11 forms (33) + each endpoint the mode reaches × the D3 forms `no_result` / `result_null` (9 × 2 = 18) = 51 tests | | exit 1, exactly one stderr line starting `error:` that names `local (<url>)`, no `Traceback`, nothing escapes `main`, marker absent from stdout/stderr |
| R9 | green controls for the stub | 10 calls + 3 CLI modes against the stub answering like Qdrant = 13 tests | | each call succeeds with the expected result (index stats 2/1/2 and 2/0/2, 3 search hits, `points 3`; CLI exit 0, `upserted 6`) and requests exactly the endpoints R6/R8 list for it |

### Red proof (current code, 3 serial runs, fresh `--basetemp`; evidence in `evidence/tester-regress2/`)
| Run | Command | Exit | Result |
|---|---|---|---|
| 1–3 | `python -m pytest -q -p no:cacheprovider tests/test_index.py --basetemp=/tmp/rreg2_runN --tb=line -rf --junitxml=docs/plans/2026-12-18-qdrant-index/evidence/tester-regress2/red_runN.xml` (N=1,2,3) | 1,1,1 | `110 failed, 888 passed, 2 warnings` each; per-test outcomes identical across the 3 junit files (998 ids) — red_compare.txt |

- **Previously locked tests:** 461 of 461 pass in all 3 runs.
- **New tests:** 537 = **110 red**, 427 green.
- **Red reasons (expected, all D3):** every red case is a raw `builtins.AssertionError` from qdrant-client's `assert result is not None` escaping (red_reasons.txt; each failure is listed twice there, by `--tb=line` and `-rf`): R6 66 + R7 20 = 86 function-level — `Collection exists returned None` 28, `Create field index returned None` 12, `Upsert returned None result` 10, `Count points returned None result` 8, `Create collection returned None` 8, `Search returned None` 8, `Get collection returned None` 6, `Delete collection returned None` 4, `Delete points returned None` 2 (all 9 endpoints); R8 24 — `main` lets `AssertionError` escape (the CLI prints a traceback). Only the forms `no_result` (55) and `result_null` (55) are red.
- **Green controls (labelled, pass now and must keep passing):** R6 297 + R7 90 + R8 27 = 414 cases with the 9 other forms (`result_list`, `result_str`, `result_wrong_obj`, `result_inner_wrong`, `top_null`, `top_list`, `empty_body`, `non_json`, `html_page`: 46 each), already converted (pydantic `ValidationError` / `JSONDecodeError` are `ValueError`s in `_CLIENT_ERRORS`); R9 13 stub controls.
- **Achievability check (outside the repo):** a copy in `/tmp/anc/fix` with only `AssertionError` added to `_CLIENT_ERRORS` → `tests/test_index.py` 997 passed (the 1 failure is T16, because `docker-compose.yml` was not copied). Not a recipe for the Coder; it only shows the tests can all pass together.
- **Probes:** `python -I docs/plans/pcheck.py probes` → `Probes OK (72 passed)` (unchanged). **Scope:** exit 0 (`Scope OK (7 allowed paths)`). **Constraints:** exit 0, `4236 added lines, 0 secret hits, 19 review hits` (the new hit is the deliberate `except Exception … # noqa: BLE001` in `_r6_expect_indexing_error`).
- Runtime: the stub polls shutdown every 10 ms; the whole file runs in ~46 s.

### Re-lock
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor (before) | `python -I /tmp/anc/anchor.py docs/plans/2026-12-18-qdrant-index 61eda1ed5c81` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock 61eda1ed5c81, 77 files)` |
| verify-snapshot (before re-lock) | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 1 | only `tests/test_index.py` changed |
| Re-lock | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index tests/test_index.py --replace` | 0 | `REPLACED LOCK: tests/test_index.py` · `Locked 77 file(s) (lock da8571a88f67)` |
| verify-snapshot | same as above | 0 | `Snapshot OK (77 locked, lock da8571a88f67)` |
| Anchor (after) | `python -I /tmp/anc/anchor.py docs/plans/2026-12-18-qdrant-index da8571a88f67` | 0 | `ANCHOR OK (lock da8571a88f67, 77 files)` |

**lock da8571a88f67**

## Verify, attempt 3 (2026-12-21, fresh Tester; after build 3 fixing D3 + O9; build limit 3/3)

**Verdict: FAIL** — 1 minor defect (D4, narrow reachability: only with `python -O` / `PYTHONOPTIMIZE`). D3 is fixed as reported: with assertions on, all 363 R6 + 110 R7 + 51 R8 cases convert, every one of the 13 `_call` sites binds correctly to qdrant-client 1.20.1 and runs on the in-memory client and on the stub server, and the broadened catch is limited to client calls. But D3's fix relies on qdrant-client's `assert result is not None`; with assertions stripped, a 200 reply without `result` reaches our own code, which raises a raw `AttributeError` (or accepts it silently). Full suite not run (§7.5: defect found in step 4).

### Receipts (evidence in `evidence/tester-verify3/`)
| Step | Command | Exit | Result |
|---|---|---|---|
| Anchor | `python -I /tmp/v3anchor/anchor.py docs/plans/2026-12-18-qdrant-index da8571a88f67` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock da8571a88f67, 77 files)` — anchor.txt |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (77 locked, lock da8571a88f67)` — verify_snapshot.txt |
| Locked ×3 | `python -m pytest -q -p no:cacheprovider tests/test_index.py --basetemp=/tmp/tv3_lockedN --junitxml=…/locked_runN.xml` (N=1,2,3, serial) | 0,0,0 | `998 passed, 2 warnings` each; 998 ids, per-id outcomes identical, all passed — locked_compare.txt |
| Focused | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py --basetemp=/tmp/tv3_focused` | 0 | `2012 passed, 2 warnings` — focused.txt |
| Probes (before) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (72 passed)` — probes.txt |
| Probes (with new) | same | 0 | `Probes OK (73 passed)` — probes_with_new.txt |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` — scope.txt |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `4437 added lines, 0 secret hits, 22 review hits` (all in tests/probes: `tempfile`, deliberate `except … # noqa: BLE001` that turn a raw exception into a reported defect, `type: ignore`; none in `ingest/index.py`) — constraints.txt |
| Lock new probe | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-18-qdrant-index --add` | 0 | `Locked 78 file(s) (lock a0fd92365694)`; verify-snapshot `Snapshot OK (78 locked, lock a0fd92365694)` — snapshot_add.txt |
| Anchor (after) | `python -I /tmp/v3anchor2/anchor.py docs/plans/2026-12-18-qdrant-index a0fd92365694` | 0 | `ANCHOR OK (lock a0fd92365694, 78 files)` — anchor_after.txt |
| Real server `-m qdrant` | `python -m pytest -q -p no:cacheprovider -m qdrant --collect-only tests/test_index_qdrant.py` | 0 | 3 tests collected; not run: no Qdrant server here (Docker Hub blocked), laptop only (AC9). Recorded, not a failure |
| Full suite + baseline reconciliation | not run | – | §7.5: defect D4 found in step 4 |

### What build 3 changed, checked
- **Conversion limited to client calls:** AST of `ingest/index.py` → 13 `_call` sites (lines 273, 355, 358, 366, 368, 375, 383, 385, 398, 432, 475, 523, 529); `fn` is `client.<method>` at 12 and `QdrantClient` at 1 (`connect`). Arguments are evaluated before `_call`, so building `Filter` / `Prefetch` / `PointStruct` and every check after the call (`_vector_problems`, `_hit`, `embed._record_problem`, `_count`) stay outside the catch. Probe A8 shows TypeError / KeyError / AttributeError / AssertionError raised by those four functions escape raw, not as IndexingError.
- **Every `_call` site's arguments are right for qdrant-client 1.20.1:** each `QdrantClient` method (and `__init__`) wrapped with `inspect.signature(...).bind` and a check that nothing lands in `**kwargs`, then all 10 R6 scenarios run for real on the stub REST server (`tests/test_index.py::_FakeQdrant` via the real `connect`) and on the in-memory client: 13 of 13 sites reached, 0 binding problems, 0 failures (`scratch_bindcheck.txt`, script `bindcheck.py.txt`). Probe A8 repeats the in-memory part.
- **Masking risk (yes, latent):** qdrant-client answers an unknown keyword with `assert len(kwargs) == 0, "Unknown arguments: [...]"` and a missing argument with `TypeError`. Through `_call` both now read `<step> failed: unexpected reply from server (not Qdrant?)`, even on the in-memory client where no server is involved, and `connect` with a bad constructor keyword reads `connect to local (…) failed: unexpected reply from server (not Qdrant?)` (`scratch_mask_repro.txt`). No current site triggers this (above), so it is not reachable today: O14.
- **Messages still diagnosable:** with assertions on, every R7 non-Qdrant form gives `IndexingError`, one line, naming the step (`check collection failed: unexpected reply from server (not Qdrant?)`, `upsert points failed: …`, `search failed: …`); CLI prints `error: local (http://127.0.0.1:<port>): upsert points failed: unexpected reply from server (not Qdrant?)`, exit 1 (`scratch_d3_messages.txt`, `repro_d4_cli.txt` first case). Fuzz of 4000 random http(s) targets through `QdrantTarget` + `connect`: 2824 connected, 1176 refused at entry with IndexingError, 0 "unexpected reply" messages from `connect`, 0 raw errors (`scratch_connect_fuzz.txt`).

### New adversarial probe (locked, passes on the current code; mutants outside the repo, `/tmp/tv3mut`, `probe_a8_mutants.txt`)
| ID | Probe | Class | Mutants caught (exit 1) |
|---|---|---|---|
| A8 | `probe_v3_call_boundary.py` | build 3's broadened catch: (1) AST — `_call` wraps only `client.<method>` / `QdrantClient`; (2) every site binds to qdrant-client's signature with empty `**kwargs`, every branch run on the in-memory client, all sites reached; (3) our own code raising the four types is not converted; (4) a client method raising them → IndexingError `"<step> failed: unexpected reply…"`, no `__cause__` / `__context__`, no key | misspelled keyword `exakt=True` in `_count`; `_vector_problems` wrapped in `_call`; broad `except` around `_hit`; `AssertionError` dropped from `_MALFORMED_REPLY_ERRORS`; `raise … from exc` |

### Defects
**D4 · minor · with assertions stripped (`python -O` or `PYTHONOPTIMIZE=1`), a 200 reply without `result` (or with `"result": null`) gives a raw `AttributeError` from `ingest/index.py`, or is accepted silently.**
- Cause: qdrant-client 1.20.1 checks replies with `assert result is not None`. Under `-O` that check is gone and the client returns `None`. Our code then reads attributes of `None`: `_vector_problems` `info.config` (line 327, via `ensure_collection` / `index_chunks`), `collection_info` `info.config` (line 386), and `_upsert`'s error message `result.status` (line 434, inside the f-string of the "not completed" IndexingError). The `create_payload_index` result is never checked, so a `None` there is accepted silently. Not introduced by build 3 (all of these lines are outside `_call`). Verify 2 said "under `python -O` … the existing None checks raise IndexingError". That is true only for `collection_exists`, `create_collection`, `count` and `query_points`.
- Repro (direct API): `python -I -O docs/plans/2026-12-18-qdrant-index/evidence/tester-verify3/opt_pairs.py.txt` (copy to `.py`; runs the R6 matrix: one endpoint malformed on the locked stub) → `IndexingError 337, AttributeError 14, no error 12`. The raw cases are `get_collection` × {collection_info, ensure_collection, index_chunks} and `upsert` × {upsert_chunks, index_chunks, _missing, _recreate}, each with `no_result` / `result_null`. The silent cases are `create_payload_index` × 6 calls × 2 forms. The same script without `-O` gives `IndexingError 363` (`scratch_pairs.txt`, `scratch_pairs_O.txt`). With every endpoint malformed under `-O`, only `upsert_chunks` escapes raw (`scratch_d3_messages_O.txt`).
- Repro (CLI): `python -I -O d4_cli.py upsert` (`d4_cli.py.txt`: real `connect` to the stub with only `upsert` answering `{"status":"ok"}`, fake embedding backends, index mode) → `ESCAPED main: AttributeError: 'NoneType' object has no attribute 'status'` (a traceback for the user). Without `-O` it gives `error: local (…): upsert points failed: unexpected reply from server (not Qdrant?)`, exit 1 (`repro_d4_cli.txt`).
- Reachability: public CLI and direct API, but only when **both** hold: Python runs with `-O` / `PYTHONOPTIMIZE`, which no plan command uses; **and** a misbehaving or non-Qdrant server answers 200 without `result` (direct API `upsert_chunks`: any such server; CLI: only when the server answers `exists` / `create` properly but mangles `upsert` / `get_collection`). Not reachable against a healthy Qdrant. No key leak.
- Fix direction (small): do not depend on the client's asserts. Treat a `None` / wrong-type result from any `_call` as "unexpected reply" in our own code, for example with an `expect=` type check in `_call` after `fn(...)` returns: `bool` for exists/delete/create, `CollectionInfo`, `UpdateResult` (also for `create_payload_index`), `CountResult`, `QueryResponse`. Then the line-434 f-string cannot touch `None.status`. Class regression: R6/R7/R8 run in a subprocess with `-O` (or the `-O` check done with a client double that returns `None` for each method).

### Observations (not defects)
- O14 (latent, build 3): converting `TypeError` / `AssertionError` raised inside the client call also catches a wrong or misspelled keyword or a missing argument in *our* call (qdrant-client asserts `Unknown arguments`). This includes the `QdrantClient(...)` constructor in `connect`. It would be reported as `unexpected reply from server (not Qdrant?)` even when no request was sent. Today all 13 sites bind correctly (A8 pins this, and the locked tests would also fail on such a change, but with a misleading message). Possible hardening: run `inspect.signature(fn).bind(*args, **kwargs)` and check that `**kwargs` is empty before the `try`, or don't convert in `connect`, which makes no request.
- O15 (nit): the "unexpected reply" text drops the client's own detail (e.g. `Upsert returned None result`). The step name is enough to diagnose, and leaving the detail out keeps the message free of reply text.

**lock a0fd92365694**
