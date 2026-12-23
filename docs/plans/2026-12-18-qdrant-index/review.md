# Review: qdrant-index

## Round 1 (2026-12-22, fresh Reviewer)

### Verdict
**APPROVE** — no blocker, no major. 3 minor findings and 5 nits below, none needing a fix round. D4, O14 and O15 are accepted known limits (CR-5) and are not raised again.

### Reviewed commit/tree
Base `df541030f2f9aa288c53fe821c7b69a2eac309df` plus the uncommitted working tree: modified `.env.example`, `pyproject.toml`, `requirements-runtime.txt`; new `ingest/index.py` (sha256 `660f784551017240…`, 659 lines), `docker-compose.yml` (`d7b2090b9e39c3f5…`), `tests/test_index.py`, `tests/test_index_qdrant.py`, `docs/plans/_probes/qdrant_index/` (14 probes). Python 3.13.18, qdrant-client 1.20.1. Expected lock `a0fd92365694` came from the brief.

### Pass 1 cold findings (written from plan.md, pipeline.md CRs, LESSONS.md and the diff only, before opening impl-log.md or test-report.md)
- **Correctness.** Every API is in plan §4 with the planned signature. `index_chunks` validates all input before `ensure_collection`, so bad input cannot cause a drop. The order is upsert → per-doc stale count+delete (`doc_id == X AND NOT has_id(new ids)`) → per-doc count check → total count. `hybrid_search` makes one `query_points` call: two prefetches, each with its own part filter, fused with RRF, or one plain dense query when the sparse vector is empty. Each hit is validated (id is a str, score is finite, payload equals a chunk record minus `embed_text`, part matches, id equals `embed.point_id(payload)`), and hits keep Qdrant's order. No logic errors found.
- **Silent failures.** `upsert`/`delete` must return `COMPLETED` and `create`/`delete_collection` must return true; counts must be non-negative ints. No bare `except`. `_call` converts only exceptions raised inside the client call. One gap: an existing payload index is accepted by name only, without checking its type (→ R1-2).
- **Security.** `api_key` is `field(repr=False)` and `__str__` shows name and URL only. Keys are registered before validation and scrubbed in raw, repr, JSON and URL-encoded forms. `IndexingError` is raised outside the `except` block, so it has no `__cause__`/`__context__`. The only URLs allowed are `http(s)://` (cloud: `https://` only); `:memory:`, paths and `user:pass@` are refused. `QdrantClient` is built only with `url=` and `prefer_grpc=False`. Embedded Qdrant appears only in tests. `.env.example` holds empty values and `.env` is git-ignored (`.gitignore:2`). Compose binds `127.0.0.1:6333:6333`, uses `qdrant/qdrant:v1.20.3` and the named volume `qdrant_storage:/qdrant/storage`. A URL query string or fragment is accepted and echoed by `str(target)` (→ R1-7).
- **Constraints.** The only new dependency is `python-dotenv`, imported lazily inside `_load_dotenv`. The `qdrant` marker is registered and excluded in `addopts`.
- **qdrant-client 1.20.1 binding (checked against the installed signatures and models).** These calls bind correctly: `collection_exists(name)`, `get_collection(name)`, `delete_collection(name)`, `create_collection(name, vectors_config={dense: VectorParams}, sparse_vectors_config={sparse: SparseVectorParams(modifier=IDF)})`, `create_payload_index(name, field, field_schema=KEYWORD, wait=True)`, `count(name, count_filter=, exact=True)`, `upsert(name, points=, wait=True)`, `delete(name, points_selector=FilterSelector, wait=True)`, `query_points(name, prefetch=[…], query=FusionQuery(RRF), limit=, with_payload=, with_vectors=)`, `query_points(name, query=list, using=, query_filter=, …)`. They are all real keywords, so the client's `Unknown arguments` assert cannot fire.
- **Real server v1.20.3 (cannot run here; serialized the models instead).** The REST bodies are valid v1.20 shapes. Filter: `{"must":[{"key":"doc_id","match":{"value":…}}],"must_not":[{"has_id":[…]}]}`. Query: `{"prefetch":[{"query":{"indices":…,"values":…},"using":"sparse","filter":{…},"limit":50},…],"query":{"fusion":"rrf"},"limit":8,…}`. Create: `{"vectors":{"dense":{"size":384,"distance":"Cosine"}},"sparse_vectors":{"sparse":{"modifier":"idf"}}}`. I parsed a server-shaped `CollectionInfo` JSON with named dense plus sparse `{"modifier":"idf"}`: `params.vectors` is a `dict`, `_vector_problems` returns `[]` and `payload_schema` keys are read. With sparse `{}` (no modifier, as the server reports a sparse vector without IDF), it reports `sparse modifier is None, expected idf`. `point_id` is `str(uuid5)`, the canonical lowercase form the server returns, so the `_hit` id check holds. qdrant-client uses port 6333 when the URL has no port; Qdrant Cloud serves 6333, so `https://…cloud.qdrant.io` works.
- **Design fit with step 8.** `hybrid_search(client, QueryVectors, part=…)` is a pure function with the client injected, returns `SearchHit(point_id, score, record)` with the full cited record, and validates its own inputs. The step-8 retriever and the step-10 `search_docs` tool can reuse it directly with one long-lived `connect()` client and a `QueryEmbedder`. For step 8 to decide: the part filter is mandatory and there is no `doc_type`/`chunk_type` filter (both are indexed already); the default `prefetch_k=50` makes `top_k>50` fail unless the caller passes `prefetch_k` (R1-8); RRF tie order is the server's (R1-1).
- **Dead code left by the patch rounds.** `_CONTROL_RE` and `_PAYLOAD_KEYS` are defined but never used (R1-4). The stale filter rebuilds the `doc_id` condition inline next to `_doc_filter` (R1-5).
- **Readability.** The module is 659 lines. About 200 of them (lines 66–317: URL/host/key grammar, `_key_forms`/`_scrub`, two exception families, the process-global `_SECRETS`) are hardening against D1–D3 and outweigh the Qdrant logic. Each function is small and documented and the module reads top-down, so it is acceptable, but heavy for a student CV project (R1-6).
- **Lessons (cold).** L1, L5, L6, L7, L8 were checked against the diff (table below). L4 is not in plan §3 although the payload is a stored output format, but T6 satisfies it (R1-3).

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| Anchor (fresh copy `/tmp/anchor.9BSn/anchor.py`) | `python -I /tmp/anchor.9BSn/anchor.py docs/plans/2026-12-18-qdrant-index a0fd92365694` | 0 | `ANCHOR OK (lock a0fd92365694, 78 files)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (78 locked, lock a0fd92365694)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `4437 added lines, 0 secret hits, 22 review hits`. All 22 are in tests/probes and all are fine: `except Exception/BaseException` that capture an escaping error so the test can assert on its type, `tempfile` work dirs, `# type: ignore[misc]` on frozen-dataclass assignment tests. None are in `ingest/index.py`. |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (73 passed)` |
| locked ×3 (fresh `--basetemp` each) | `python -m pytest -q -p no:cacheprovider --basetemp=<fresh> tests/test_index.py` | 0/0/0 | `998 passed, 2 warnings` ×3 (identical) |
| focused | `python -m pytest -q -p no:cacheprovider --basetemp=<fresh> tests/test_index.py tests/test_embed.py` | 0 | `2012 passed, 2 warnings` |
| full suite | `python -m pytest -q -p no:cacheprovider --basetemp=/tmp/rv_full.yTz3/bt --junitxml=/tmp/rv_full.yTz3/full.xml` | 0 | `3384 passed, 56 deselected, 2 warnings` |
| Reconciliation vs `evidence/tester/baseline.xml` | by test id | – | baseline 2386 ids: 0 missing, 0 changed status; 998 new ids, all `tests.test_index`, all passed. 2386 + 998 = 3384. Deselected 56 = 53 earlier + 3 `qdrant`. |
| `-m qdrant` collection | `python -m pytest -q -p no:cacheprovider --collect-only -m qdrant tests/test_index_qdrant.py` | 0 | 3 collected (cannot run: no server here) |
| Warnings | – | – | Both come from qdrant-client: `UserWarning: Api key is used with an insecure connection` (T3, fake key on `http://127.0.0.1:9`). The text contains no key. |

### AC table
| AC | Test(s) | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 target_from_env | T1 (defaults, trimming, local/cloud variables kept apart), T2 (refusal matrix incl. `:memory:`, paths, `http://` cloud, 2048 cap), T3 (key not in repr/str/errors/logs), R1/R2 (unusable keys/URLs), probe_target_grammar, probe_v2_target_realworld | yes: exact tuples `(name, url, key)` and `IndexingError` per case | yes |
| AC2 ensure_collection | T4 (config read back via raw client; 4 keyword index requests recorded), T5 (9 wrong configs → error, config unchanged, `recreate` fixes), T18 on the server (payload_schema `keyword`) | yes. In-memory mode ignores payload indexes, so the unit test checks only that they are requested; T18 checks the real schema. | yes (T18: laptop) |
| AC3 upsert_chunks | T6 (ids, payload == record minus `embed_text`, dense within 1e-5, sparse pairs, idempotent, batch sizes), T7 (12 invalid kinds → no write method called, count 0), M6 | yes | yes |
| AC4 index_chunks | T8 (stale removal, doc B untouched byte-for-byte, stats, idempotent run with `deleted_stale 0`), T9/M3 (lost/resurrected point → error), M5 (look-alike doc_ids), M2 | yes | yes |
| AC5 hybrid_search | T10 (dense and sparse both surface, part filter, Qdrant order, empty sparse), T11 (argument matrix), T12 (bad payload, non-finite score), M1 (reversed list kept), M7 (one call, 2 prefetches, filter, RRF, limits), M8, probe_search_invariants | yes | yes |
| AC6 failures → IndexingError, no key | T13 (8 fault kinds × 5 functions), T3, M9 (every call wrapped), M11 (CLI names the target, not the key), R3/R4 (echoed key, no chain), R6–R9 (malformed 200 replies) | yes | yes |
| AC7 CLI | T14 (index twice + stale, `--search` line with rank/page/section/register, `--check`, usage errors, missing cloud vars, no chunk files), T15 (.env without override), R2/R5/R8 (one-line errors) | yes. The seam is per CR-1 a. | yes |
| AC8 docker-compose | T16 (yaml: image tag, every port on 127.0.0.1, 6333 published, named volume at `/qdrant/storage`, declared) | yes; I also read the file | yes |
| AC9 laptop | T18 ×3 in `tests/test_index_qdrant.py`, plus manual CLI runs | see below | not runnable here |
| AC10 (amendment 1) | T17 (subprocess: fastembed unimportable → import OK, no dotenv, no client; after `import qdrant_client` no new heavy module), probe_import_light | yes | yes |

**T18 judgment.** On the laptop T18 proves the automated part of AC9 against the real v1.20.3 server:
- collection creation with dense 384/cosine, sparse IDF and **real keyword payload indexes** (the one thing in-memory mode cannot show);
- index, idempotent re-index (8/0/8), stale removal through the real `must_not has_id` filter (3/2/6, doc-b kept);
- RRF over two filtered prefetches (the `{a[1], a[2]}` expectation holds under RRF for any k: a[2] is rank 1 in sparse, a[1] rank 1 in dense);
- the empty-sparse dense path, an unknown part returning `[]`, wrong-config detection with recreate, and a 404 converted to `IndexingError`.

Temporary collections are dropped in teardown. Not covered by T18, by design: a sparse vector without IDF on the real server (unit-tested; server shape checked above by parsing), the default collection name, the CLI, `--target cloud`, and the real-model `--search` checks. Those are the manual AC9 commands listed at the end.

### Lessons
| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 exact types | yes | yes | `_check_int`/`_check_bool` use `type(x) is int/bool`, no `int()` coercion; `--k` goes through `embed.parse_whole_number`; T11 matrix, probe_l1_type_matrix (NumPy ints, int subclasses) |
| L5 caps where read | yes | yes | `batch_size` 1..1024, `top_k` 1..100, `prefetch_k` top_k..500, raw `.env` value ≤ 2048 before strip (`_env_value`, `_check_url`, `_check_key`), collection name ≤ 64, per-doc and total counts verified after indexing |
| L6 validate whole | yes | mostly | `check_embedded_chunk` on every item plus duplicate ids before any write (T7/M2); `check_query_vectors` (M8); stored payload validated whole in `_hit` (T12). Existing collection: vector config compared whole, but payload index types are not checked (R1-2). `CollectionInfo` shape is not type-checked before attribute access (D4, accepted). |
| L7 finite scores / order | yes | partly, by plan decision | Finite score check in `_hit` (T12); Qdrant order kept (M1, probe_search_invariants). The lesson's "break ties by a stable id" is not applied: plan §3 chose Qdrant's order and CR-1 f/M1 pin it (R1-1). |
| L8 identity keys | yes | yes | Point ids only from `embed.point_id` (uuid5 over `\x1f`-joined fields with control characters refused in embed); `_hit` recomputes the id from the payload; T7 `control_char_doc_id`, M5 look-alike doc_ids |
| L2, L3 | no | – | No Docling shapes. The only "drop" is stale deletion, which is exact (filter by doc_id and id set) and counted (`deleted_stale`). |
| L4 nothing-lost serializers | arguably (payload is a stored output format of `ingest/`) | yes, in substance | Plan §3 said "L2–L4: not touched", but T6 compares every payload field with the record minus `embed_text` and both vectors, and T18 repeats this on the server (R1-3) |

### Findings
| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R1-1 | minor | `ingest/index.py` `hybrid_search` (~536); plan §3 L7 | RRF ties are structural, not float noise: the top dense-only hit and the top sparse-only hit both score exactly 1/(k+1). Their order then depends on the server's internal ordering and may differ between local and Cloud, or after a re-index. L7's "break ties by a stable id" is not applied. This was deliberate (plan §3 L7, CR-1 f, M1 pins the client's order), so it is not a defect here. | L7 text vs plan §3 L7; M1 reverses the list and expects that order | Step 8 plan: decide a tie-break (e.g. a stable sort by `(-score, point_id)` applied only within equal scores) and amend M1 by CR then. Nothing to change in this task. |
| R1-2 | minor | `ensure_collection` (363, 373–376) | An existing payload index is accepted by field name only. `part`/`doc_id` indexed as `text` or `integer` would be reused silently, although plan §3 L6 says "existing collection config validated whole before use". Reachable only if someone hand-creates such an index on the collection. Cloud strict mode or a wrong-type index would then show up at query time, not at ensure time. | `existing_indexes = set(info.payload_schema or {})`; same as test-report O5 | Later: compare `payload_schema[f].data_type == keyword` and raise with a `--recreate` hint. Debt item. |
| R1-3 | minor | plan §3 | L4 is not listed although the Qdrant payload is a stored output format of `ingest/`. It is satisfied in substance (T6 and T18 compare every field and both vectors), so it is not a major finding. Worth noting at G2 as a Phase-1 miss. | plan §3 "L2–L4: not touched"; T6 body | At G2: consider sharpening L4's area to "ingest/ serializers and stores (JSONL, payloads)". |
| R1-4 | nit | `ingest/index.py:68`, `:73` | Dead code from the patch rounds: `_CONTROL_RE` and `_PAYLOAD_KEYS` are defined and never used. | `grep -c` = 1 occurrence each (definition only) | Remove them in the next touch of the file. |
| R1-5 | nit | `index_chunks` 471 vs `_doc_filter` 449 | The `doc_id` condition is built twice: inline in the stale filter and in `_doc_filter`. | diff read | Use `qm.Filter(must=_doc_filter(doc_id).must, must_not=[…])` or let `_doc_filter` take the excluded ids. |
| R1-6 | nit | `ingest/index.py` structure | About 200 of the module's 659 lines are target/URL/key grammar and error scrubbing, larger than the Qdrant logic. `_SECRETS` is process-global and keeps every key ever seen. `_hit` uses `embed._record_problem`/`embed._CHUNK_FIELDS` (private names across modules). Readable, but heavy for a CV project. | diff read; test-report O12 | Debt task: move target/connect/`_call`/scrub into `ingest/qdrant_target.py` and expose a public `embed.payload_problem()`. No behaviour change. |
| R1-7 | nit | `_check_url` | A URL with a query string or fragment is accepted. qdrant-client drops it, and `str(target)` echoes it in every CLI error. A user who pastes `…?api-key=…` would see it printed (not the API key variable, so the AC1 rule holds). | `target_from_env("local", {"QDRANT_URL": "http://localhost:6333?api_key=SECRETX"})` → accepted, `str()` shows it; test-report O4 | Refuse `parts.query`/`parts.fragment`, as credentials already are. |
| R1-8 | nit | `hybrid_search` defaults | `top_k>50` with the default `prefetch_k=50` raises unless the caller passes `prefetch_k`. The CLI works around this with `max(50, k)`. | impl-log "Noticed" | Step 8: default `prefetch_k=None → max(DEFAULT_PREFETCH_K, top_k)`. |

### Earlier findings resolved?
- **D1** (unusable key/URL → raw errors, key in the exception): resolved. `_check_target` validates at entry and `_call` converts the `ValueError` family. R1/R2 and the updated probe_target_grammar pass in my runs.
- **D2** (JSON-escaped key, exception chain): resolved. `_key_forms` covers JSON/URL forms and the error is raised outside `except`. R3/R4 and probe_v2_error_reasons pass.
- **O1** (model-loader `ValueError` at the CLI): resolved by `_backends()`. R5 and probe_v2_backends_cli pass.
- **D3** (raw `AssertionError` on malformed 200 replies): resolved with assertions on (R6–R9, probe_v3_call_boundary pass).
- **D4, O14, O15:** accepted known limits (CR-5), not re-raised. I re-read the code they touch: the catch-all is limited to the client call, and every keyword at all 13 sites is a real qdrant-client 1.20.1 parameter.
- **Cause reconciliation (impl-log).** All three Cause lines match the code, and I agree with them:
  - D1: the plan listed exception classes instead of "validate against what the client can encode".
  - D2: `from None` still sets `__context__`.
  - D3: the client uses asserts for reply validation.
- **Lesson candidates for G2.**
  - D1/D3: "at a third-party client boundary, validate inputs against what the client can encode, and convert every failure of the call itself, not a list of named classes".
  - D2: "a secret-carrying exception is not chained (`__context__`), and scrubbing covers encoded forms".
- Test-report O7 (Coder's row outside the Log table) is fixed in the current pipeline.md.

### Checked, no issues
- `docker-compose.yml`: pinned `qdrant/qdrant:v1.20.3`, `127.0.0.1:6333:6333` only (6334 gRPC not published), named volume persisted. `.env.example`: empty values, sensible comments, no secrets. `.env` is git-ignored.
- `python-dotenv` is the only new runtime dependency. It is imported lazily, `.env` is read from cwd with `override=False, interpolate=False`, and a non-UTF-8 `.env` gives one line without echoing content.
- No key reaches repr/str/messages/chains (T3, R3, R4, probe_v_key_echo_server). The qdrant-client insecure-connection warning contains no key.
- In-memory `QdrantClient(":memory:")` appears only in tests and probes. `connect` refuses non-`QdrantTarget` input and re-validates the target.
- The CLI's mutually exclusive modes, `--part`/`--recreate` misuse and exit codes match CR-1 b/c.
- Full-suite reconciliation is clean: no baseline test changed.

### Laptop commands for AC9 (repo root, venv active, Docker running)
```
docker compose up -d qdrant
python -m pytest -q -p no:cacheprovider -m qdrant
python -m ingest.index --target local
python -m ingest.index --target local          # expect same total_points, deleted_stale: 0
python -m ingest.index --target local --check
python -m ingest.index --target cloud          # needs QDRANT_CLOUD_URL (https) + QDRANT_CLOUD_API_KEY in .env
python -m ingest.index --target cloud --check  # same point count as local
python -m ingest.index --target local --search "UART_CONF0_REG: which fields set word length, stop bits and parity?" --part ESP32-S3
python -m ingest.index --target local --search "How do I choose even or odd parity in the LPC55S69 USART CFG register?" --part LPC55S69
python -m ingest.index --target cloud --search "UART_CONF0_REG: which fields set word length, stop bits and parity?" --part ESP32-S3
python -m ingest.index --target cloud --search "How do I choose even or odd parity in the LPC55S69 USART CFG register?" --part LPC55S69
```
Expected (from `eval/golden_retrieval.jsonl` esp-02 / nxp-01): esp32s3-trm p.956 `UART_CONF0_REG` and lpc55s6x-um p.641 `CFG` in the top hits on both targets.
