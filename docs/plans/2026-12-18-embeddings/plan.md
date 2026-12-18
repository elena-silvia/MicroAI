# Plan: embeddings (step 6, phase A — no Docker)
**Date:** 2026-12-18 · **Type:** feature · **Size:** medium (phase A of a large step; phase B = Qdrant indexing, separate task)

## 1. Summary
- **Goal:** chunk records from `data/chunks/*.jsonl` can be turned into validated dense (384-dim, `BAAI/bge-small-en-v1.5`) + sparse (`Qdrant/bm25`) vectors with stable point ids; user questions are embedded through an LRU cache; and a Recall@5 evaluation measures dense, sparse and hybrid (RRF) retrieval on a hand-written golden set of ~20 questions about the two chips.
- **Why:** step 6 of the master plan. Phase B (Qdrant) will upsert exactly these vectors and ids; step 8 retrieval will use the same query embedder and cache. The Recall@5 number justifies the model choice (`bge-small`, chosen by the user 2026-12-18 over Gemini embeddings: free, local, no rate limits, no data sent out).

## 2. Done when
- [ ] AC1: `load_chunks(paths)` reads chunk JSONL files and validates every record as a whole before use (exact key set = `Chunk` fields, exact types, page range, `chunk_type`, non-empty `embed_text`); any bad record, blank line, oversize line/file or duplicate `chunk_id` **across all given files** raises `EmbedError` naming file and line. *(amendment 1)* `doc_id`, `revision` and `chunk_id` containing a control character (U+0000–U+001F or U+007F) also raise `EmbedError`.
- [ ] AC2: `point_id(record)` returns a deterministic UUID string from `(doc_id, revision, chunk_id)`; same input → same id across runs/processes, any change in one of the three → different id.
- [ ] AC3: `embed_chunks(records, dense=..., sparse=...)` returns one `EmbeddedChunk` per record, in input order, with `dense` a tuple of exactly 384 finite Python floats and `sparse` a validated `SparseVector`; backend output with the wrong count, wrong dimension, NaN/inf, non-numeric values, or invalid sparse vectors raises `EmbedError` (never truncated, padded or silently dropped).
- [ ] AC4: `QueryEmbedder.embed(query)` returns `QueryVectors` (dense tuple of floats + `SparseVector`); identical queries after whitespace normalization (`" ".join(query.split())`, case kept) hit an LRU cache; capacity from `QUERY_CACHE_SIZE` (default 1000; `0` disables caching); least-recently-used entry evicted at capacity; failures are not cached; empty / over-long / non-`str` queries raise. *(amendment 1)* The `MAX_QUERY_CHARS` limit is checked on the raw query, before whitespace normalization.
- [ ] AC5: `QUERY_CACHE_SIZE` parsing is strict: unset → 1000; digits only (surrounding whitespace allowed) in `0..100000`; anything else (`-1`, `1e3`, `10.0`, `abc`, `""`, `100001`) raises `EmbedError`.
- [ ] AC6: cache hits and misses are counted (`stats()` → `hits`, `misses`, `size`, `capacity`) and logged on logger `microai.embed` at INFO with no query text in the log record.
- [ ] AC7: `eval/recall.py` computes Recall@k for modes `dense`, `sparse`, `hybrid` (RRF, k=60) over embedded chunks, filtered by the question's `part`; a question counts as found when any top-k chunk has the expected `doc_id` and `page_start <= page <= page_end` (and the expected `register_name` when given). BM25 scoring applies corpus IDF (the same formula Qdrant's IDF modifier uses). Golden file records are validated whole. *(amendment 1)* The CLI `--k` accepts ASCII digits only (same grammar as `QUERY_CACHE_SIZE`), range 1..100; anything else exits with an error.
- [ ] AC8: `eval/golden_retrieval.jsonl` holds 20 questions (10 ESP32-S3 TRM pages 935–960, 10 LPC55S6x UM pages 630–650), written in our own words (no copied vendor sentences), each with expected `doc_id` + `page`, ≥ 6 of them asking by register name.
- [ ] AC9: with real models (laptop, `pytest -m model`): dense vectors are 384-dim and unit-length, the same text gives identical vectors twice, BM25 gives a non-empty sparse vector for a register name, and the real chunk files load and embed with zero errors. `python -m eval.recall` prints the Recall@5 table on the laptop.
- [ ] AC10: importing `ingest.embed` and `eval.recall` does not import `fastembed` (models load only inside `load_backends()`), so unit tests and the default suite run without models.

## 3. Findings
- **Lessons applied:**
  - **L1:** every public argument is type-checked exactly (`top_k`, `batch_size`, `cache_size`: exact `int`, not `bool`; `query`: exact `str`; paths `str|Path`); no `int()` coercion — env values parsed with a digits-only regex.
  - **L5:** numbers that size work are range-checked where read: line length ≤ 1 MiB, ≤ 200,000 records in total, `QUERY_CACHE_SIZE` ≤ 100,000, query ≤ 2,000 characters, sparse vector ≤ 100,000 entries, sparse index in `0..2^32-1`, `top_k` in `1..100`, `batch_size` in `1..1024`.
  - **L6:** each chunk record, each backend output and each golden record is validated whole before any value is read; bad input always raises `EmbedError`.
  - L2–L4 (Docling shapes, content filters, serializers): not touched.
- **Files read:**
  - `ingest/chunk.py`: `Chunk` fields + `to_dict()` (JSONL record shape), `EMBED_MODEL`, `chunk_id = f"{source id}-{n:05d}"` (position-based, restarts at 0 per file → duplicate ids across two files of the same doc are possible, hence the cross-file duplicate check in AC1).
  - `ingest/parse.py`: pattern of importing a heavy library inside a builder function (`build_converter`); reused for `load_backends()`.
  - `docs/plans/2026-11-24-microai-full-agent-plan.md` Part 5/6: collection `microai_chunks`, named vectors `dense` + `sparse`, payload filters `part`/`doc_type`/`chunk_type`, RRF, point id = hash of (doc, revision, chunk position).
  - `requirements-runtime.txt`: `fastembed` already listed (brings `numpy`, `tokenizers`, `onnxruntime`).
  - fastembed 0.10 BM25 source: `embed()` gives document term weights with length normalization (k=1.2, b=0.75, avg_len=256); `query_embed()` gives weight 1 per term; IDF is expected from the search side (Qdrant `Modifier.IDF`).
  - Workspace: `data/parsed/` has the two samples (ESP TRM pp. 935–960 UART; NXP UM pp. 630–650 USART); Hugging Face is blocked here, so real models run only on the laptop.
- **Reuse:** `chunk.EMBED_MODEL`, `Chunk` field list (via `dataclasses.fields(Chunk)`), the `import inside builder` pattern, the `samples`/`integration` marker pattern.
- **Commands:** test `python -m pytest -q -p no:cacheprovider` (from `pyproject.toml`; baseline 925 passed, 47 deselected) · focused regression `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py` · real models (laptop) `python -m pytest -q -m model` · eval (laptop) `python -m eval.recall --chunks data/chunks --golden eval/golden_retrieval.jsonl --k 5` · lint/type: none configured.

## 4. Design
- **Approach:**
  - `ingest/embed.py` holds everything about vectors: record loading/validation, point ids, backend protocol, document embedding, query embedding + cache, env parsing, and `load_backends()` which builds the real FastEmbed models (imported only there).
  - Backends are tiny objects with two methods each, so tests inject fakes and the real ones wrap FastEmbed: dense `embed_documents(texts) -> list[seq[float]]`, `embed_query(text) -> seq[float]` (FastEmbed `embed` / `query_embed`; the bge query instruction is added by `query_embed`); sparse `embed_documents(texts) -> list[(indices, values)]`, `embed_query(text) -> (indices, values)`.
  - Vectors are stored as tuples of Python floats (user's choice), sparse as a frozen `SparseVector` with indices sorted ascending.
  - Query cache: `OrderedDict` LRU guarded by a `threading.Lock` (the web app serves concurrent requests); key = whitespace-normalized query; value = `QueryVectors`; logs `query cache hit` / `query cache miss` with counters only.
  - `eval/recall.py`: brute-force in-memory search with NumPy (dense dot product on unit vectors; BM25 = Σ idf(term) · doc_weight(term) with idf = ln(1 + (N − df + 0.5)/(df + 0.5)) over the part-filtered corpus; hybrid = RRF of the two top-N lists, k = 60, N = 50). This is an evaluation baseline only; production search is Qdrant (phase B / step 8).
  - CLI `python -m ingest.embed --chunks data/chunks` embeds all files and prints counts, dims and seconds (laptop smoke check; writes nothing).
- **Alternatives:** Gemini embeddings (rejected by the user: rate limits, network per query, free-tier data use) · `bge-base` comparison (dropped: user chose bge-small; the eval still reports the number) · writing vectors to disk for reuse (deferred to phase B if re-embedding for two Qdrant targets proves slow) · evaluating through Qdrant (needs Docker; phase B).
- **Interfaces/data changes** (`ingest/embed.py`):
  - constants `DENSE_MODEL = chunk.EMBED_MODEL`, `DENSE_DIM = 384`, `SPARSE_MODEL = "Qdrant/bm25"`, `DEFAULT_QUERY_CACHE_SIZE = 1000`, `MAX_QUERY_CACHE_SIZE = 100_000`, `MAX_QUERY_CHARS = 2000`, `MAX_LINE_BYTES = 1_048_576`, `MAX_RECORDS = 200_000`, `MAX_SPARSE_ENTRIES = 100_000`.
  - `class EmbedError(ValueError)`.
  - `@dataclass(frozen=True) class SparseVector: indices: tuple[int, ...]; values: tuple[float, ...]` + `@classmethod from_pairs(indices, values) -> SparseVector` (validates: same length, ≤ MAX_SPARSE_ENTRIES, ints in 0..2^32−1 not bool, unique, finite floats; returns sorted by index; raises `EmbedError`).
  - `@dataclass(frozen=True) class EmbeddedChunk: point_id: str; record: dict; dense: tuple[float, ...]; sparse: SparseVector`.
  - `@dataclass(frozen=True) class QueryVectors: dense: tuple[float, ...]; sparse: SparseVector`.
  - `load_chunks(paths: Sequence[str | Path]) -> list[dict]` — raises `EmbedError` (bad record/line/size/duplicate), `FileNotFoundError` is wrapped into `EmbedError`; empty `paths` → `EmbedError`.
  - `point_id(record: dict) -> str` — `str(uuid.uuid5(NAMESPACE, doc_id + "\x1f" + revision + "\x1f" + chunk_id))` with a fixed module `NAMESPACE` UUID; validates the three fields are non-empty `str` without control characters (U+0000–U+001F, U+007F) *(amendment 1)*.
  - `embed_chunks(records: Sequence[dict], *, dense, sparse, batch_size: int = 32) -> list[EmbeddedChunk]`.
  - `normalize_query(query: str) -> str`.
  - `cache_size_from_env(environ: Mapping[str, str] | None = None) -> int` (reads `QUERY_CACHE_SIZE`; `None` → `os.environ`).
  - `class QueryEmbedder(dense, sparse, *, cache_size: int | None = None)` (`None` → `cache_size_from_env()`); methods `embed(query: str) -> QueryVectors`, `stats() -> dict[str, int]`, `clear() -> None`.
  - `load_backends() -> tuple[dense_backend, sparse_backend]` (imports FastEmbed; missing package → `EmbedError`).
  - `main(argv: list[str] | None = None) -> int`.
  - `eval/recall.py`: `load_golden(path) -> list[dict]` (record keys exactly `id`, `question`, `part`, `expect`; `expect` keys `doc_id`, `page`, optional `register_name`; ids unique), `search(query: QueryVectors, corpus: Sequence[EmbeddedChunk], *, part: str, mode: str, top_k: int) -> list[EmbeddedChunk]` (`mode` in `dense|sparse|hybrid`), `rrf(rankings: Sequence[Sequence[str]], *, k: int = 60) -> list[str]`, `is_hit(expect: dict, results) -> bool`, `recall_at_k(golden, corpus, embedder: QueryEmbedder, *, k: int = 5) -> dict[str, float]` (keys `dense`, `sparse`, `hybrid`; also per-question details via `evaluate(...) -> list[dict]`), `main(argv) -> int`. Errors raise `EmbedError` (imported from `ingest.embed`).
  - `eval/__init__.py` (new, empty) so `python -m eval.recall` works.
  - `pyproject.toml`: new marker `model` ("needs FastEmbed models downloaded from Hugging Face (laptop only); run with -m model"), excluded in `addopts`.
  - `.env.example`: add `QUERY_CACHE_SIZE=1000` with a comment (0 = off).
- **complex:** no (one new module + one eval script; no new mechanism beyond an LRU).

## 5. Scope
| File | Change | Owner | Reason |
|---|---|---|---|
| `ingest/embed.py` | add | Coder | vectors, ids, query cache, backends, CLI |
| `eval/__init__.py` | add | Coder | package for `python -m eval.recall` |
| `eval/recall.py` | add | Coder | Recall@k evaluation |
| `pyproject.toml` | modify | Coder | `model` marker, excluded by default |
| `.env.example` | modify | Coder | `QUERY_CACHE_SIZE` |
| `tests/test_embed.py` | add | Tester | unit tests with fake backends |
| `tests/test_recall.py` | add | Tester | unit tests for search / RRF / hits / golden validation |
| `tests/test_embed_model.py` | add | Tester | `model`-marked real FastEmbed checks (laptop) |
| `eval/golden_retrieval.jsonl` | add | Tester | 20 hand-written questions with expected doc/page |

**Out of scope:** Qdrant collection, upserts, Docker Compose, Qdrant Cloud (phase B) · query alias expansion and identifier detection (step 8) · reranker · writing vectors to disk · changes to `chunk.py` (chapter-title section paths stay in the debt list).

## 6. Implementation steps (Coder — skipped by Tester during Red)
1. `ingest/embed.py` constants, `EmbedError`, `SparseVector.from_pairs`, `point_id` → verify `python -m pytest -q -p no:cacheprovider tests/test_embed.py -k "sparse or point_id"`.
2. `load_chunks`: read each file as bytes line by line; enforce `MAX_LINE_BYTES` before decoding, `MAX_RECORDS` across files; reject blank lines; `json.loads` each line (errors → `EmbedError` with file:line); validate the record whole (key set == `{f.name for f in fields(Chunk)}`, exact types: str fields `str`, `page_start/page_end/n_tokens` exact `int` ≥ 1 with `page_start <= page_end`, `oversize` exact `bool`, `section_path` list of str, `chunk_type` in {text, table, register}, optional fields `str|None`, `embed_text.strip()` non-empty); duplicate `chunk_id` across all files → error naming both locations → verify `-k load_chunks`.
3. `embed_chunks`: validate `batch_size`; batch texts = `record["embed_text"]`; call both backends per batch; check counts; convert dense with a whole-vector check (sequence of real numbers, not bool/str, length `DENSE_DIM`, finite) into `tuple(float(x) ...)`; sparse via `SparseVector.from_pairs` (accept NumPy arrays by iterating; reject bool and non-integral floats for indices) → verify `-k embed_chunks`.
4. `normalize_query`, `cache_size_from_env` (regex `\s*[0-9]+\s*`, no `int()` on unvalidated text), `QueryEmbedder` with `OrderedDict` + `threading.Lock`; on miss compute both vectors outside the lock's critical update but never cache a failed call; INFO logs `query cache hit` / `query cache miss` with `hits`, `misses`, `size` in the message, no query text; `cache_size=0` → never stores, every call is a miss → verify `-k "query or cache"`.
5. `load_backends()`: import `fastembed.TextEmbedding`, `SparseTextEmbedding` inside; wrap in small adapter classes (`embed_documents` → `list(model.embed(texts, batch_size=...))`, `embed_query` → `next(iter(model.query_embed(text)))`; sparse returns `(emb.indices, emb.values)`); `ImportError` → `EmbedError`. CLI `main` (`--chunks DIR`, default `data/chunks`; embeds all `*.jsonl`, prints counts/dims/seconds; exit 1 with message on `EmbedError`) → verify `tests/test_embed.py` all.
6. `eval/recall.py`: `load_golden` whole-record validation; `search` (part filter first; dense = NumPy dot of query with stacked doc vectors; sparse = BM25 with IDF from the filtered corpus; ties broken by `chunk_id` ascending for determinism; hybrid = `rrf` of the dense and sparse top-50 id lists; returns top_k chunks); `is_hit`; `evaluate` + `recall_at_k`; CLI prints a Markdown table (mode, found, total, recall@k) and lists missed question ids. `eval/__init__.py` empty → verify `tests/test_recall.py`.
7. `pyproject.toml` marker + addopts `-m 'not integration and not samples and not model'`; `.env.example` line → verify full focused set + `python -I docs/plans/pcheck.py probes`.

## 7. Test plan (Tester)
| ID | AC | Level | Asserts | Expected red reason |
|---|---|---|---|---|
| T1 | AC1 | unit | valid JSONL (records built from `Chunk(...).to_dict()`) loads unchanged, order kept, across 2 files | ImportError (`ingest.embed` missing) |
| T2 | AC1 | unit | each of: missing key, extra key, wrong type (bool for int, float page, str page), page_start > page_end, page 0, bad chunk_type, blank embed_text, blank line, invalid JSON, non-object JSON → `EmbedError` naming file:line | ImportError |
| T3 | AC1 | unit | duplicate `chunk_id` within a file and across two files → `EmbedError`; line over `MAX_LINE_BYTES` → `EmbedError`; empty `paths` / missing file → `EmbedError` | ImportError |
| T4 | AC2 | unit | `point_id` deterministic (also in a subprocess), valid UUID string, changes when any of doc_id/revision/chunk_id changes, independent of other fields; non-str/empty fields raise | ImportError |
| T5 | AC3 | unit | fake backends: order, count, 384 floats as `tuple` of `float`, sparse sorted; batching calls backends ceil(n/batch_size) times | ImportError |
| T6 | AC3 | unit | backend returns wrong count / 383 or 385 dims / NaN / inf / bool / str / non-integral index / duplicate index / negative index / length mismatch → `EmbedError` | ImportError |
| T7 | AC4 | unit | second identical query (with extra spaces/tabs/newlines) is a hit and does not call the backends; different case is a miss; LRU eviction order at capacity 2; failure not cached; `cache_size=0` never caches | ImportError |
| T8 | AC4 | unit | query `""`, `"   "`, non-str (bytes, None, 5), `MAX_QUERY_CHARS + 1` → `EmbedError` | ImportError |
| T9 | AC5 | unit | env table: unset→1000, `"0"`→0, `" 250 "`→250, `"100000"`→100000; `"-1"`, `"1e3"`, `"10.0"`, `"abc"`, `""`, `"100001"`, `"+5"`, `"٣"` (non-ASCII digit) → `EmbedError` | ImportError |
| T10 | AC6 | unit | `stats()` counts; `caplog` on `microai.embed` shows hit/miss INFO records containing no part of the query text | ImportError |
| T11 | AC1, L1 | unit | type matrix for `batch_size`, `cache_size`, `top_k` (bool, float, str, None, 0, over cap) → `EmbedError` | ImportError |
| T12 | AC10 | unit | subprocess `python -c "import ingest.embed, eval.recall, sys; assert 'fastembed' not in sys.modules"` | ImportError |
| T13 | AC7 | unit | `rrf` on hand-made rankings matches hand-computed order; `search` part filter excludes other chips; dense ranks the planted nearest vector first; sparse uses IDF (a term present in every doc scores lower than a rare term); hybrid returns ≤ top_k unique chunks; deterministic tie order | ImportError |
| T14 | AC7 | unit | `is_hit` page range inclusive bounds, wrong doc, register_name mismatch; `recall_at_k` with fake embedder on a toy corpus equals hand-computed values per mode | ImportError |
| T15 | AC7, L6 | unit | `load_golden`: missing/extra keys, bad page type, duplicate id, unknown expect key → `EmbedError` | ImportError |
| T16 | AC8 | unit | the committed golden file loads via `load_golden`, has 20 records, 10 per part, pages inside 935–960 / 630–650, ≥ 6 with `register_name`, and no question is a ≥ 8-word substring of the parsed sample text (when the samples exist; that sub-check marked `samples`) | ImportError / file missing |
| T17 | AC9 | model | real backends: dim 384, unit norm (±1e-3), deterministic, BM25 non-empty for `"UART_CONF0_REG"`; `load_chunks` + `embed_chunks` on `data/chunks/*.jsonl` with 0 errors | ImportError (deselected by default; run on laptop) |
- **Full suite:** `python -m pytest -q -p no:cacheprovider` · **Focused regression set:** `python -m pytest -q -p no:cacheprovider tests/test_embed.py tests/test_recall.py tests/test_chunk.py`

## 8. Constraints
- [ ] no secrets (keys only in `.env`, which this task does not read)
- [ ] no new dependency: `fastembed` is already in `requirements-runtime.txt`; `numpy` comes with it
- [ ] tests never download models; real-model tests are `model`-marked and run only on the laptop
- [ ] no vendor text in committed files (golden questions in our own words; tests use synthetic data)
- [ ] user query text is never written to logs
- [ ] fail loudly (`EmbedError`), no silent truncation/padding of vectors

## 9. Risks & open questions
- The golden set covers only the two parsed sample ranges (UART / USART), because the full manuals are not parsed yet. Recall@5 on 20 questions is a first signal, not a benchmark; it grows in step 8.
- `chunk_id` restarts per file, so two files of the same doc (e.g. two page ranges) would collide; AC1 makes that a loud error instead of silently overwriting points. A proper fix (stem/page range in the id) belongs to the chunk debt task.
- The FIFO registers shared by NXP USART/SPI/I2S may lower NXP recall until chapter titles enter `section_path` (debt list).
- The user should spot-check the 20 golden answers against the PDFs at G2.

## 10. Amendments
- **Amendment 1 (2026-12-18, CR-2 accepted by the user):** (O1) control characters are rejected in `doc_id`, `revision`, `chunk_id` by `load_chunks` and `point_id`, so `\x1f`-joined identities cannot collide; (O2) `MAX_QUERY_CHARS` is checked on the raw query before normalization; (O3) `eval.recall --k` uses an ASCII-digits-only grammar, range 1..100; (O4) zero-width-only `embed_text` stays a known limit. CR-1 readings a–g confirmed by the user as the contract.
