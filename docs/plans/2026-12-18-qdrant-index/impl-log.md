# Impl log: qdrant-index

## Build attempt 1 (lock a0dbdf9760b7)
| Step | Files | Verify command | Exit | Result |
|---|---|---|---|---|
| 1 constants, IndexingError, QdrantTarget, target_from_env | ingest/index.py | `python -m pytest -q -p no:cacheprovider tests/test_index.py -k "t1 or t2 or t3"` (run as part of the full file below) | 0 | pass |
| 2 `_call` wrapper, `connect` | ingest/index.py | same file | 0 | pass |
| 3 ensure_collection, collection_info | ingest/index.py | same file | 0 | pass |
| 4 upsert_chunks | ingest/index.py | same file | 0 | pass |
| 5 index_chunks (stale cleanup + count check) | ingest/index.py | same file | 0 | pass |
| 6 hybrid_search | ingest/index.py | same file | 0 | pass |
| 7 CLI (index, --search, --check) | ingest/index.py | same file | 0 | pass |
| 8 docker-compose.yml, .env.example, requirements-runtime.txt, pyproject.toml marker | those 4 files | focused set + probes (below) | 0 | pass |

Steps 1–7 were written as one module and verified together (the locked tests cover all steps); first full run: 280 passed.

## Causes
No fix round. Defects found by my own review before handover: none open. Design notes where the plan left room:
- `.env` value `QDRANT_URL=""` (CR-1 j, untested): treated as unset → default URL (same rule as an empty key → None).
- `hybrid_search` with an empty sparse vector sends a plain dense `query_points` (filter by part) instead of a one-prefetch RRF: certainly valid on the server; CR-1 f allows any structure here.
- Stale cleanup: `count(stale filter)` then `delete(FilterSelector(doc_id == X, must_not has_id new ids))` per doc_id; then `count(doc_id)` must equal the input count, and `count(all)` is `total_points`.
- Stricter than the plan, same intent (key never leaks / app http(s) only): a URL with credentials (`user:pass@`) is refused; an API key with a control character other than tab is refused (header injection); a hit whose id differs from `embed.point_id(payload)` or whose part differs from the requested part raises (L6/L8); `index_chunks([])` raises.
- `embed._record_problem` (private, in embed.py) is used for the "payload must be a chunk record minus embed_text" rule instead of copying the rules; embed.py itself is unchanged.

## Handover checks (real output in evidence/coder/)
| Check | Command | Exit | Result |
|---|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_index.py` | 0 | `280 passed, 2 warnings` (warning = qdrant-client's "Api key is used with an insecure connection" in T3, http://127.0.0.1:9 + fake key) — evidence/coder/locked.txt |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py` | 0 | `1294 passed, 2 warnings` — focused.txt |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (65 passed)` (6 qdrant_index probes pass) — probes.txt |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` — gates.txt |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (70 locked, lock a0dbdf9760b7)` — gates.txt |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | 0 | `2566 added lines, 0 secret hits, 2 review hits` (both in tests/test_index.py: `# type: ignore[misc]`, Tester-owned) — gates.txt |
| full suite (extra) | `python -m pytest -q -p no:cacheprovider` | 0 | `2666 passed, 56 deselected` (= 2386 + 280; 53 + 3 qdrant deselected) — full.txt |
| `-m qdrant` collects | `python -m pytest -q -p no:cacheprovider -m qdrant --collect-only` | 0 | 3 tests collected, deselected by default |
| package/manifest | `requirements-runtime.txt` + `python-dotenv`; marker `qdrant` registered and excluded in addopts | – | done |

Real-server tests (`-m qdrant`, T18) not run here: no server, Docker Hub blocked. To check the REST wire format I ran a throwaway stub HTTP server (outside the repo, not delivered) through `connect` + `ensure_collection` + `hybrid_search`: requests were `PUT /collections/microai_chunks` with `{"vectors":{"dense":{"size":384,"distance":"Cosine"}},"sparse_vectors":{"sparse":{"modifier":"idf"}}}`, four `PUT …/index` with `field_schema: keyword`, and `POST …/points/query` with `prefetch` (dense + sparse) / plain `nearest` for the empty-sparse case; the `api-key` header was sent.

## Deviations
None. No change request.

## Noticed, not changed
- qdrant-client emits `UserWarning: Api key is used with an insecure connection` when a key is set with an `http://` local URL. Harmless, no key in it; left as is.
- `hybrid_search` default `prefetch_k=50` is below `top_k` when `top_k>50`, so callers must pass `prefetch_k` (the CLI does: `max(50, k)`), per the plan's `prefetch_k >= top_k` rule.
- Laptop run order for AC9: `docker compose up -d qdrant`, `python -m pytest -q -p no:cacheprovider -m qdrant`, `python -m ingest.index --target local` (twice), `--target cloud`, `--search`.

## Build 2 / Fix round 1 (lock c098e8ee3ec1) — fixes D1, D2, O1

### Fix design
- **Validate the whole target at entry** (`_check_target`, used by `QdrantTarget(...)`, so by `target_from_env` and `connect`): key = header-safe visible ASCII (`_KEY_RE`: 0x21–0x7e, spaces/tabs only inside, no leading/trailing blank); URL = printable ASCII, no whitespace/backslash, host `[A-Za-z0-9_.-]` (IPv6 in brackets via `ipaddress`) and IDNA-encodable (`httpx.URL(url).host`, the step the client runs on every request), port 1..65535 (`urlsplit` rejects non-numeric/out-of-range, 0 refused explicitly), no credentials. Refusals never echo the value.
- **One conversion point:** `_call` (used by `connect` and every client call; the CLI prints through `_one_line`/`_scrub`). `_CLIENT_ERRORS` gains `ValueError` (covers `UnicodeError`, `IDNAError`, urllib3 `LocationParseError`). The IndexingError is raised after the `except` block, so `__cause__` is None and `__context__` is None (no `from None` trick). Same pattern in `_check_url`, `_k_arg`, `_load_dotenv` (its `UnicodeDecodeError.object` is the `.env` content). `_scrub` removes raw, repr, JSON-escaped (both `ensure_ascii` forms) and URL-encoded (`quote` safe="" / default / `quote_plus`) forms, longest first; keys are registered before validation, so even a refused key is scrubbed.
- **O1 at the index CLI:** `_backends()` calls `embed.load_backends()` at call time and turns its `ValueError` (FastEmbed "Could not load model … from any source") into `EmbedError`, which `main` already reports as one `error:` line, exit 1. `ingest/embed.py` untouched.

### Causes
- Cause (D1): `_check_key`/`_check_url` only rejected control characters and whitespace, so a target was "valid" by our grammar but not by the HTTP client's (ASCII header values, IDNA host, urllib3 URL parser), and `_call` only converted the client's own error families, so `UnicodeError`/`LocationParseError`/`IDNAError` (all `ValueError`s) escaped; the plan listed exception classes to convert instead of requiring the target to be validated against what the client can encode.
- Cause (D2): `_scrub` handled only the raw and repr forms of the key, and `raise ... from None` inside `except` still sets `__context__`, so the original exception (with `.content`/`.object` holding the key) stayed reachable; the plan said "key never in messages" but not "no exception chain".
- Cause (O1): the CLI called `embed.load_backends()` directly and `main` only caught `IndexingError`/`EmbedError`/`OSError`; the model loader's `ValueError` (a third-party exception raised across the embed boundary) was not converted at this task's CLI boundary.

### Handover checks (real output in evidence/coder/)
| Check | Command | Exit | Result |
|---|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_index.py` | 0 | `461 passed, 2 warnings` (280 earlier + 181 regression tests R1–R5; warnings = qdrant-client "Api key is used with an insecure connection") — locked.txt |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py` | 0 | `1475 passed, 2 warnings` — focused.txt |
| probes | `python -I docs/plans/pcheck.py probes` | **1** | `1/69 probe(s) FAILED`: `probe_target_grammar.py` expects `target_from_env` to accept the key `"ключ-ünïcode-🔑"`, which D1 requires refusing → **CR-3** — probes.txt |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-18-qdrant-index` | 0 | `Scope OK (7 allowed paths)` — gates.txt |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-18-qdrant-index` | 0 | `Snapshot OK (74 locked, lock c098e8ee3ec1)` — gates.txt |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-18-qdrant-index` | **1** | `3363 added lines, 7 secret hits, 8 review hits`; all 7 hits are synthetic-key lines in the Tester-owned `tests/test_index.py` (R2 `.env` cases, R3 echo-server body) → **CR-4**; none in `ingest/index.py` or other Coder files — gates.txt |

Files changed this round: `ingest/index.py` only (Coder-owned §5). No test, probe, plan or pcheck edits; `snapshot` not run; not committed.

## Build 3 (lock da8571a88f67) — fixes D3 (+ O9)

### Fix design
- `_call` (the single conversion point) now also catches `_MALFORMED_REPLY_ERRORS = (AssertionError, KeyError, TypeError, AttributeError)` and raises `IndexingError("<step> failed: unexpected reply from server (not Qdrant?)")` after the `except` block (no `__cause__`/`__context__`; message built from a fixed text, nothing from the exception, so no key). pydantic `ValidationError` and `JSONDecodeError` were already converted (`ValueError`). Only exceptions raised inside `fn(*args)` are converted: every `_call` argument is a direct client method (or `QdrantClient`), our own code before/after the call is not wrapped.
- O9: `_check_url` hint for https-only targets (cloud) is now "Qdrant Cloud requires https"; the local hint is unchanged. No locked test or probe pins the old wording.

### Causes
- Cause (D3): `_CLIENT_ERRORS` listed only the exception families the client documents for transport/HTTP/parse failures, but qdrant-client validates replies with `assert result is not None` and plain indexing, so a 200 reply from a non-Qdrant service raised `AssertionError` (and could raise `KeyError`/`TypeError`/`AttributeError`) that the single conversion point did not cover; the plan named exception classes instead of "any failure of the client call".

### Handover checks (real output in evidence/coder/)
| Check | Command | Exit | Result |
|---|---|---|---|
| locked tests | `python -m pytest -q -p no:cacheprovider tests/test_index.py` | 0 | `998 passed, 2 warnings` — locked.txt |
| focused set | `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py` | 0 | `2012 passed, 2 warnings` — focused.txt |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (72 passed)` — probes.txt |
| scope / verify-snapshot / constraints | `python -I docs/plans/pcheck.py scope|verify-snapshot|constraints docs/plans/2026-12-18-qdrant-index` | 0 / 0 / 0 | see gates.txt (constraints: 0 secret hits) |

Files changed: `ingest/index.py` only. No test/probe/plan/pcheck edits; `snapshot` not run; not committed.
