# Plan: qdrant-index (step 6, phase B — Docker + Qdrant)
**Date:** 2026-12-18 · **Type:** feature · **Size:** medium

## 1. Summary
- **Goal:** the embedded chunks from step 6A are stored in a Qdrant collection `microai_chunks` on either target (local Docker container or Qdrant Cloud), re-indexing is idempotent and removes stale points, and a hybrid search (dense + BM25 with Qdrant's IDF, fused by RRF, filtered by chip) returns cited chunks.
- **Why:** master plan Part 5 / step 6. Step 8 retrieval and the agent's `search_docs` tool will call `hybrid_search`; the public demo reads from Qdrant Cloud.

## 2. Done when
- [ ] AC1: `target_from_env(name, environ=None)` returns a `QdrantTarget(name, url, api_key)`. `local`: `QDRANT_URL` (default `http://localhost:6333`), `QDRANT_API_KEY` optional (empty → `None`). `cloud`: `QDRANT_CLOUD_URL` and `QDRANT_CLOUD_API_KEY` both required, URL must be `https://`. Any URL must start with `http://` or `https://` (no `:memory:`, no file paths — the app never uses embedded Qdrant). Bad name/type/missing value → `IndexingError`. The API key never appears in `repr`, `str`, error messages or logs.
- [ ] AC2: `ensure_collection(client, *, recreate=False)` creates `microai_chunks` with named vectors `dense` (size 384, cosine) and `sparse` (modifier IDF) and keyword payload indexes on `part`, `doc_type`, `chunk_type`, `doc_id`. If the collection already exists with a different vector config (size, distance, missing vector, sparse modifier not IDF), it raises `IndexingError` (never silently reuses it); `recreate=True` drops and recreates it.
- [ ] AC3: `upsert_chunks(client, chunks, *, batch_size=64)` validates every `EmbeddedChunk` whole before the first write, then writes points with id = `chunk.point_id`, vectors `{"dense": ..., "sparse": SparseVector}` and payload = the chunk record **without** `embed_text`. Running it twice on the same input leaves the same points (same count, same payloads).
- [ ] AC4: `index_chunks(client, chunks, *, batch_size=64)` = `ensure_collection` + upsert + for every `doc_id` in the input, delete points of that `doc_id` whose id is not in the new set (stale chunks after re-chunking); afterwards it verifies that the number of points per indexed `doc_id` equals the number of input chunks for it, else `IndexingError`. Returns `IndexStats(upserted, deleted_stale, total_points)`. Documents not in the input are untouched.
- [ ] AC5: `hybrid_search(client, query, *, part, top_k=8, prefetch_k=50)` runs one Qdrant query: dense prefetch + sparse prefetch (both filtered by `part`), fused with RRF, returns up to `top_k` `SearchHit(point_id, score, record)` in Qdrant's order; validates `query` whole (`check_query_vectors`), `part` non-empty str, `top_k` 1..100, `prefetch_k` top_k..500; scores must be finite (L7). A query with an empty sparse vector still returns dense results.
- [ ] AC6: Qdrant/network failures (connection refused, HTTP errors, timeouts) surface as `IndexingError` with the target name and URL but never the API key.
- [ ] AC7: CLI `python -m ingest.index --target local|cloud [--chunks DIR] [--recreate]` loads `.env` (without overriding already-set variables), embeds `data/chunks/*.jsonl` with the step 6A embedder, indexes, and prints `upserted / deleted_stale / total_points / seconds`; `--search "TEXT" --part PART [--k N]` prints the top hits (rank, score, doc_id, pages, section, register) instead of indexing; `--check` prints the collection's point count and vector config. Errors exit 1 with a one-line message.
- [ ] AC8: `docker-compose.yml` runs `qdrant/qdrant:v1.20.3` with port 6333 bound to `127.0.0.1` only (the local server has no API key) and a named volume `qdrant_storage` for persistence.
- [ ] AC9 (laptop): with Docker running, `pytest -m qdrant` passes against the real server (temporary collection, deleted afterwards), and `python -m ingest.index --target local` run twice reports the same `total_points` with `deleted_stale 0` the second time; `--target cloud` indexes the same count; `--search` on both targets returns the expected UART/USART pages for two sample questions.
- [ ] AC10 *(amendment 1)*: importing `ingest.index` adds no heavy module beyond what `import qdrant_client` itself loads (qdrant-client 1.20.1 imports `fastembed` on its own when installed), imports `ingest.index` even when `fastembed` is unimportable, does not import `dotenv`, and never constructs a Qdrant client at import.

## 3. Findings
- **Lessons applied:**
  - **L1:** exact types for `name`, `recreate` (bool), `batch_size`, `top_k`, `prefetch_k`, `part`, `environ` (Mapping of str → str).
  - **L5:** caps where read: `batch_size` 1..1024, `top_k` 1..100, `prefetch_k` ≤ 500, `.env` values ≤ 2048 chars; collection size verified after indexing.
  - **L6:** every `EmbeddedChunk` validated whole with `embed.check_embedded_chunk` before any write; every `QueryVectors` with `embed.check_query_vectors`; existing collection config validated whole before use; payloads returned by Qdrant validated before building `SearchHit` (record must pass the chunk-record rules minus `embed_text`).
  - **L7:** search scores must be finite; results kept in Qdrant's RRF order (no re-sorting by float noise).
  - **L8:** point ids are `embed.point_id` UUIDs only (already reject control characters).
  - L2–L4: not touched.
- **Files read:** `ingest/embed.py` (`EmbeddedChunk`, `QueryVectors`, `SparseVector`, `check_embedded_chunk`, `check_query_vectors`, `load_chunks`, `embed_chunks`, `QueryEmbedder`, `load_backends`, `point_id`, `EmbedError`) · `.env.example` (`QDRANT_URL`, `QDRANT_API_KEY`) · `requirements-runtime.txt` · `pyproject.toml` markers · master plan Part 5/6.
- **Library facts (checked in the workspace):** qdrant-client 1.20.1 installed; `create_collection(vectors_config={"dense": VectorParams(...)}, sparse_vectors_config={"sparse": SparseVectorParams(modifier=Modifier.IDF)})` and `query_points(prefetch=[Prefetch(query=..., using=..., limit=..., filter=...)], query=FusionQuery(fusion=Fusion.RRF), limit=...)` work (verified in the client's in-memory mode). Latest server release v1.20.3 (security patch). `python-dotenv` 1.2.3 present (pulled in by other packages) but not declared.
- **Workspace limits:** Docker Hub and Hugging Face are blocked (403), so no real Qdrant server or real models here. Real-server tests run on the laptop (`-m qdrant`).
- **Commands:** test `python -m pytest -q -p no:cacheprovider` (baseline 2386 passed, 53 deselected) · focused `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py` · laptop `docker compose up -d qdrant`, `python -m pytest -q -m qdrant`, `python -m ingest.index --target local` · lint: none.

## 4. Design
- **Approach:** one module `ingest/index.py` with pure functions that take a `QdrantClient` as an argument (so tests inject a client), plus `connect(target) -> QdrantClient` that builds the real HTTP client (`QdrantClient(url=..., api_key=..., timeout=30)`), and a CLI. All client calls go through one small wrapper that converts qdrant-client / httpx exceptions into `IndexingError` without the key.
- **Unit tests use qdrant-client's in-memory mode (`QdrantClient(":memory:")`) as a test double only.** It is the same library and API, needs no server, and lets the tests run everywhere. The app itself can only connect by `http(s)` URL (AC1), so embedded Qdrant is never used in the product — this keeps the user's decision (server-only Qdrant). In-memory mode ignores payload indexes, so index creation is asserted with a recording wrapper; the real-server behaviour is covered by `-m qdrant` tests on the laptop.
- **Alternatives:** a hand-written fake client (rejected: would re-implement RRF/IDF and drift from Qdrant) · server-side BM25 inference / Qdrant Cloud inference (rejected: one code path for both targets, local server has no inference) · deleting stale points with a filter `doc_id == X AND NOT has_id(new ids)` (chosen if supported by both modes; otherwise scroll ids + delete by ids — Coder decides, tests only observe the result).
- **Interfaces/data changes** (`ingest/index.py`):
  - constants `COLLECTION = "microai_chunks"`, `DENSE = "dense"`, `SPARSE = "sparse"`, `PAYLOAD_INDEXES = ("part", "doc_type", "chunk_type", "doc_id")`, `DEFAULT_BATCH_SIZE = 64`, `MAX_BATCH_SIZE = 1024`, `DEFAULT_TOP_K = 8`, `MAX_TOP_K = 100`, `DEFAULT_PREFETCH_K = 50`, `MAX_PREFETCH_K = 500`, `MAX_ENV_VALUE_CHARS = 2048`, `LOCAL_DEFAULT_URL = "http://localhost:6333"`.
  - `class IndexingError(RuntimeError)`.
  - `@dataclass(frozen=True) class QdrantTarget: name: str; url: str; api_key: str | None` with `api_key` excluded from `repr` (`field(repr=False)`) and a `__str__` of `"<name> (<url>)"`.
  - `target_from_env(name: str, environ: Mapping[str, str] | None = None) -> QdrantTarget`.
  - `connect(target: QdrantTarget) -> QdrantClient`.
  - `ensure_collection(client, *, recreate: bool = False, collection: str = COLLECTION) -> None`.
  - `upsert_chunks(client, chunks: Sequence[EmbeddedChunk], *, batch_size: int = DEFAULT_BATCH_SIZE, collection: str = COLLECTION) -> int` (points written).
  - `@dataclass(frozen=True) class IndexStats: upserted: int; deleted_stale: int; total_points: int`.
  - `index_chunks(client, chunks, *, batch_size=DEFAULT_BATCH_SIZE, recreate: bool = False, collection: str = COLLECTION) -> IndexStats`.
  - `@dataclass(frozen=True) class SearchHit: point_id: str; score: float; record: dict`.
  - `hybrid_search(client, query: QueryVectors, *, part: str, top_k: int = DEFAULT_TOP_K, prefetch_k: int = DEFAULT_PREFETCH_K, collection: str = COLLECTION) -> list[SearchHit]`.
  - `collection_info(client, *, collection: str = COLLECTION) -> dict` (`points`, `dense_size`, `dense_distance`, `sparse_modifier`).
  - `main(argv: list[str] | None = None) -> int`.
  - `collection` must be a non-empty str of `[A-Za-z0-9_-]`, ≤ 64 chars (tests use temporary names).
- **Other files:** `docker-compose.yml` (new, AC8); `.env.example` gains `QDRANT_CLOUD_URL=` and `QDRANT_CLOUD_API_KEY=` with comments; `requirements-runtime.txt` gains `python-dotenv` (declared because the CLI imports it); `pyproject.toml` gains marker `qdrant` ("needs a running Qdrant server at QDRANT_URL (laptop, docker compose up -d qdrant); run with -m qdrant"), excluded in `addopts`.
- **complex:** no (one module, standard client calls; no new mechanism).

## 5. Scope
| File | Change | Owner | Reason |
|---|---|---|---|
| `ingest/index.py` | add | Coder | collection, upsert, stale cleanup, hybrid search, CLI |
| `docker-compose.yml` | add | Coder | local Qdrant server |
| `.env.example` | modify | Coder | cloud variables |
| `requirements-runtime.txt` | modify | Coder | `python-dotenv` |
| `pyproject.toml` | modify | Coder | `qdrant` marker |
| `tests/test_index.py` | add | Tester | unit tests (in-memory client as test double) |
| `tests/test_index_qdrant.py` | add | Tester | `qdrant`-marked real-server tests (laptop) |

**Out of scope:** query alias expansion / identifier boosting / score threshold (step 8) · the agent tool wrapper (step 10) · the app service in Compose and the Dockerfile (step 13) · deleting points of documents that disappeared entirely from `data/chunks` (use `--recreate`) · Recall@k through Qdrant (step 8).

## 6. Implementation steps (Coder — skipped by Tester during Red)
1. Constants, `IndexingError`, `QdrantTarget`, `target_from_env` (Mapping/str checks, length cap, URL scheme rules, cloud requires https + key) → verify `pytest tests/test_index.py -k target`.
2. `_call(target_or_label, fn, *args, **kw)` wrapper mapping `qdrant_client.http.exceptions.UnexpectedResponse`, `ResponseHandlingException`, `httpx.HTTPError`, `ConnectionError`, `TimeoutError`, `grpc`-free → `IndexingError(f"{label}: {short reason}")`; make sure the key is not in the message (scrub `target.api_key` from any text). `connect` validates the target and builds `QdrantClient(url=..., api_key=..., timeout=30, prefer_grpc=False)`.
3. `ensure_collection`: if exists and not recreate → read config, compare whole (dense name/size/distance, sparse name/modifier), mismatch → `IndexingError` naming the difference and suggesting `--recreate`; if missing or recreate → (delete) + create; then create the four keyword payload indexes (idempotent).
4. `upsert_chunks`: validate all chunks first (`check_embedded_chunk`, unique point ids), build `PointStruct`s (payload = `dict(record)` minus `embed_text`, sparse as `models.SparseVector(indices=list, values=list)`), upsert in batches with `wait=True`.
5. `index_chunks`: ensure → upsert → per doc_id stale delete (filter by `doc_id`, exclude new ids) → count per doc_id with `client.count(exact=True)` and compare → `IndexStats`.
6. `hybrid_search`: validate; build `Filter(must=[FieldCondition(key="part", match=MatchValue(value=part))])`; two `Prefetch`es (dense list, sparse `SparseVector`, `limit=prefetch_k`, `filter=...`); `query=FusionQuery(fusion=Fusion.RRF)`, `limit=top_k`, `with_payload=True`; skip the sparse prefetch when the query's sparse vector is empty; validate each returned score (finite float) and payload (record rules without `embed_text`) → `SearchHit`.
7. `collection_info`, CLI (`argparse`; `--target` required for all modes; `load_dotenv(override=False)` imported inside `main`; `--k` reuses `embed.parse_whole_number`; indexing uses `load_chunks` + `load_backends` + `embed_chunks`; `--search` uses `QueryEmbedder`), exit codes.
8. `docker-compose.yml`, `.env.example`, `requirements-runtime.txt`, `pyproject.toml` marker → verify focused set + `pcheck.py probes`.

## 7. Test plan (Tester)
| ID | AC | Level | Asserts | Expected red reason |
|---|---|---|---|---|
| T1 | AC1 | unit | local defaults; local with key; cloud with https URL + key; values with surrounding whitespace trimmed | ImportError |
| T2 | AC1 | unit | bad name (`"Cloud"`, `""`, None, 1), environ not a Mapping, non-str values, cloud missing URL or key, cloud `http://`, URLs `:memory:`, `/tmp/q`, `file:///x`, `localhost:6333`, value over 2048 chars → `IndexingError` | ImportError |
| T3 | AC1, AC6 | unit | the key string never appears in `repr(target)`, `str(target)`, any `IndexingError` message (forced connection failure to an unroutable URL with a fake key), or captured logs | ImportError |
| T4 | AC2 | unit | in-memory client: collection created with dense 384/cosine and sparse IDF; second call is a no-op; four payload indexes requested (recording wrapper) | ImportError |
| T5 | AC2 | unit | pre-existing collection with wrong size / distance / missing sparse / sparse without IDF → `IndexingError`; `recreate=True` fixes it | ImportError |
| T6 | AC3 | unit | upsert writes ids = point ids, payload equals record minus `embed_text`, vectors match; second upsert → same count and payloads | ImportError |
| T7 | AC3, L6 | unit | invalid chunk anywhere in the batch (bad record, wrong dense length, duplicate point id, not an EmbeddedChunk) → `IndexingError`/`EmbedError` and **nothing written** | ImportError |
| T8 | AC4 | unit | re-index doc A with fewer chunks → stale points of A removed, doc B untouched, stats correct; idempotent second run → `deleted_stale == 0` | ImportError |
| T9 | AC4 | unit | count mismatch after write (wrapper that drops one point) → `IndexingError` | ImportError |
| T10 | AC5 | unit | hybrid search returns only the requested part; nearest dense vector and exact sparse term both surface; order equals Qdrant's RRF order; `top_k` respected; empty sparse query still returns dense hits | ImportError |
| T11 | AC5, L1, L5 | unit | argument matrix for `top_k`, `prefetch_k`, `part`, `batch_size`, `recreate`, `collection` (bool/float/str/None/0/over cap/bad characters) → `IndexingError` | ImportError |
| T12 | AC5, L6, L7 | unit | a stored payload that is invalid, or a non-finite score from the client (recording wrapper) → `IndexingError` | ImportError |
| T13 | AC6 | unit | client calls that raise `UnexpectedResponse`, `ResponseHandlingException`, `ConnectionError`, `TimeoutError` → `IndexingError` with target name | ImportError |
| T14 | AC7 | unit | CLI with injected in-memory client + fake backends: index prints the four numbers and exits 0; second run reports `deleted_stale 0`; `--search` prints ranked hits with pages; `--check` prints config; bad `--target`, bad `--k`, missing cloud vars → exit ≠ 0 with one-line message and no traceback | ImportError |
| T15 | AC7 | unit | `.env` loading does not override variables already set in the environment | ImportError |
| T16 | AC8 | unit | `docker-compose.yml` parsed with `yaml.safe_load`: image `qdrant/qdrant:v1.20.3`, port `127.0.0.1:6333:6333`, named volume mounted at `/qdrant/storage` | file missing |
| T17 | AC10 | unit | subprocess import of `ingest.index` leaves `fastembed`, `dotenv` out of `sys.modules` and creates no client | ImportError |
| T18 | AC9 | qdrant | real server at `QDRANT_URL`: temp collection → ensure, index, re-index idempotent, stale removal, hybrid search with part filter, wrong-config detection; collection dropped in teardown | ImportError (deselected by default) |
- **Full suite:** `python -m pytest -q -p no:cacheprovider` · **Focused regression set:** `python -m pytest -q -p no:cacheprovider tests/test_index.py tests/test_embed.py`

## 8. Constraints
- [ ] no secrets: keys only from `.env`/environment; never printed, logged, or put in exceptions; `.env` stays git-ignored
- [ ] new dependency: `python-dotenv` only (already installed transitively; now declared)
- [ ] embedded Qdrant is never used by the app: `connect` accepts only `http(s)` URLs; in-memory mode appears only in tests
- [ ] the local Qdrant port binds to 127.0.0.1 only
- [ ] no vendor text in committed tests (synthetic chunks only)
- [ ] fail loudly: every Qdrant error → `IndexingError`; no silent partial index

## 9. Risks & open questions
- **Decision for the user (G1):** unit tests use qdrant-client's in-memory mode as a test double. The product never uses embedded Qdrant; real-server behaviour is tested with `-m qdrant` on the laptop. OK?
- Qdrant Cloud free clusters are suspended after a week without use and deleted after four weeks of inactivity; re-run `--target cloud` before demos (README, step 13).
- The current `data/chunks` covers only the two sample page ranges (111 chunks); the full manuals arrive later. `chunk_id` restarts per file (known limit from 6A), so indexing two page ranges of one doc is refused by `load_chunks`.
- The in-memory mode may differ from the server in RRF tie order; unit tests assert only properties both share, T18 checks the server.

## 10. Amendments
- **Amendment 1 (2026-12-21, CR-2 option 1 chosen by the user):** AC10 reworded to what is achievable: qdrant-client loads fastembed itself, so the rule is that `ingest.index` adds nothing heavy beyond `import qdrant_client`, loads no `.env` and creates no client at import (as pinned by T17). CR-1 readings a–k accepted by the user.
