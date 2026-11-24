# Plan: MicroAI — the datasheet agent, planned part by part

**Date:** 2026-11-24 · **Type:** feature (greenfield) · **Size:** large (phased) · **Status:** Draft, awaiting `go`
**Supersedes:** `docs/plans/2026-11-24-datasheet-rag-agent-architecture.md` (v4). Same decisions, now broken down into 13 parts, with context engineering as a first-class part.

## 1. Summary
- **Goal:** MicroAI is a public web agent that answers engineers' questions about the **ESP32-S3** and **NXP LPC55S69** documentation with exact, page-cited answers. It is built with Google ADK + Gemini and Qdrant hybrid search. It ships as one Docker image that runs locally with Docker Compose and publicly on Hugging Face Spaces, all free with no credit card.
- **Why:** MCU facts live in tables spread over datasheets, reference manuals and errata; generic PDF chat tools scramble tables and miss exact identifiers. This is also a CV project, so every part is designed to be measurable and reproducible.

## 2. Done when (Phase 1)
- [ ] AC1 — **Knowledge:** all 6 source PDFs (datasheet, RM, errata × 2 chips) are listed in `data/sources.yaml`, ingested into Qdrant with full metadata, and register tables are in `data/structured/{part}/registers.json`.
- [ ] AC2 — **Retrieval:** hybrid search beats dense-only on the 40-question golden set (Recall@5); results are saved in `eval/results.md`.
- [ ] AC3 — **Context + agent:** the ADK agent answers with page citations, uses the selected chip from session state, refuses when the docs don't say, and the context-engineered version beats a bare-prompt baseline on answer accuracy and citation correctness.
- [ ] AC4 — **Guardrails:** every number in an answer is found in a cited chunk (value check), and the public endpoint rate-limits (HTTP 429).
- [ ] AC5 — **Packaging:** `docker compose up` serves MicroAI at `localhost:7860` with local Qdrant; the same image runs on a public HF Space against Qdrant Cloud.

## 3. Investigation findings
- **Files read:**
  - `rag_cag.py` — demo from this conversation (static block + retrieved context); its RAG + CAG idea is reused in Part 10.
  - `AI_Engineering_Guidebook_2766.pdf` — the guidebook's "RAG vs CAG" section (pp. 141–142) and its "Context Engineering" chapter (pp. 147–154): 6 context types (instructions, examples, knowledge, memory, tools, guardrails) and 4 stages (write, select, compress, isolate). Part 7 follows this framework.
- **Existing code / tests:** none. Greenfield; pytest is set up in step 1.
- **External facts (checked earlier today):**
  - ADK agents run as a FastAPI app.
  - Gemini free tier (AI Studio key, no billing) has rate limits, and free-tier prompts are used by Google.
  - Qdrant Cloud free cluster: 1 GB RAM / 4 GB disk, hybrid dense + sparse, no card.
- **Not yet verified (checked during implementation, see step 7):**
  - Exact ADK API names for session state, instruction templating and model/tool callbacks.
  - The Docling table-export API.
  - FastEmbed model IDs.
- **Constraints:**
  - The free Space has modest CPU and sleeps when idle.
  - Vendor PDFs must not be redistributed.
  - The Gemini free quota must be protected.

## 4. Design — the 13 parts

### Part 1 — Sources
- `data/sources.yaml` lists each document: vendor, part, doc type (datasheet / reference manual / errata), revision, official URL, sha256.
- A downloader fetches the PDFs into a git-ignored `data/raw/` and verifies the checksums.
- **Why:** reproducible ingestion, and no PDFs in git (licensing).

### Part 2 — Parsing (offline, on the laptop)
- Docling converts each PDF into a structured document: headings, paragraphs, tables (cells kept), figures (as image refs + captions), page numbers.
- Large reference manuals are processed by page ranges to bound memory.
- Output: an intermediate JSON per document (cached, so re-chunking doesn't re-parse).
- **Alternative rejected:** pdftotext/pypdf (breaks tables).

### Part 3 — Chunking + metadata
- Rules:
  - One chunk per section paragraph group (~300–500 tokens).
  - **Tables are never split mid-row**; long tables are split by row groups, with the header repeated.
  - One chunk per register description.
- Metadata on every chunk: `vendor, part, doc_type, revision, page_start, page_end, section_path, table_id, chunk_type (text|table|register|figure)`.
- A header line is added to the text that gets embedded (`LPC55S69 › USART › Registers`), which improves both search and the model's understanding.

### Part 4 — Structured extraction
- Register tables are converted to `registers.json`: `name, peripheral, address_offset, reset_value, fields[{bits, name, access, description}], doc, revision, page`.
- Per-vendor extraction rules, because Espressif and NXP table layouts differ.
- Validation: field bit ranges don't overlap and cover the register width; failures are logged for manual review.
- Pins and electrical limits use the same approach in Phase 2.

### Part 5 — Embeddings + indexing
- FastEmbed on CPU: dense `bge-small-en-v1.5` + sparse BM25.
- One Qdrant collection, `microai_chunks`, with named vectors `dense` + `sparse` and payload indexes on `part`, `doc_type`, `chunk_type`.
- Two targets: the local Qdrant container (dev) and the Qdrant Cloud free cluster (public demo).
- Re-ingest is idempotent: the point ID is a hash of `(doc, revision, chunk position)`.

### Part 6 — Retrieval
Pipeline: query normalization → identifier detection → filter → hybrid search → fusion → top-k.
- **Query normalization:** expand aliases ("UART" ↔ "USART", "FlexComm" for the LPC55S69).
- **Identifier detection:** regexes for register names, pins (`PIO0_29`, `GPIO4`) and bit names, which boost lexical matching.
- **Filter** by the chip from session state.
- **Hybrid search:** dense + sparse, combined with reciprocal rank fusion, top-8 chunks.
- An optional reranker is deferred until the eval shows it's needed (measure before adding).

### Part 7 — Context engineering (following the guidebook framework)
This part designs what the model sees on each turn.

**The 6 context types:**
| Type | Design |
|------|--------|
| Instructions | Role; "answer only from the provided docs; cite every fact"; "say you don't know"; handling of two chips; units and number formatting |
| Examples | 4 worked Q→A pairs (register question, pinout question, electrical limit, "not in the docs") showing the exact citation style |
| Knowledge | Retrieved chunks and tool results, in a fixed template (below) |
| Memory | Session state: selected chip, recently discussed peripheral. Long-term user memory comes in Phase 3 |
| Tools | `search_docs`, `lookup_register`, with short precise descriptions and when-to-use guidance |
| Guardrails | Citation rule + value check (Part 9) |

**The 4 stages:**
- **Write:** after each turn, the agent saves `selected_part` and `active_peripheral` to ADK session state, so it doesn't re-ask or guess the chip.
- **Select:** the chip filter comes from state, top-k is capped, and only chunks above a score threshold are kept.
- **Compress:**
  - Tool outputs are formatted as compact Markdown, not raw JSON (a register is shown as a small bit-field table).
  - The conversation keeps the last 6 turns verbatim; older turns are summarized into one line each.
  - Duplicate chunks are removed.
- **Isolate:** not needed in Phase 1 (one agent). Phase 3 can add sub-agents (an errata checker, a code writer) with their own context.

**Chunk template** (every chunk the model sees):
`[LPC55S69 · Reference Manual rev 2.4 · p.312 · USART › CFG] <text or table>`

**Context order and budget** (stable first, so CAG caching works later):
1. Instructions + examples (fixed, ~1.5k tokens)
2. Chip core pack (Phase 2 CAG; empty in Phase 1)
3. Session state summary (~100 tokens)
4. Retrieved chunks / tool results (≤ 4k tokens)
5. Trimmed history (≤ 1.5k tokens)
6. The question

Implemented in one place, `agent/context.py` (prompt builder + formatters), so it can be tested and evaluated on its own.

### Part 8 — Agent (ADK)
- One ADK `LlmAgent` on Gemini Flash with the Part 7 instructions and two tools.
- **Flow:** decide the tool (register name detected → `lookup_register` first; otherwise `search_docs`) → read the results → answer.
- At most 3 tool calls per turn, to protect latency and quota.
- Errors from tools are returned as short messages ("register not found for LPC55S69; similar: USART0_CFG"), never as stack traces.

### Part 9 — Guardrails
- **Citation check:** every sentence carrying a number must have a citation tag pointing to a chunk in the context.
- **Value check:** each number and unit in the answer must appear in the cited chunk; otherwise the answer is rewritten once, or the claim is flagged "unverified".
- **Scope check:** questions about chips that aren't indexed get a polite "only ESP32-S3 and LPC55S69 are covered".
- **Abuse protection** (public app):
  - Per-IP limits of 10/min and 100/day
  - Max question length 1,000 characters; max output tokens
  - A "don't paste confidential designs" notice, because of free-tier data use

### Part 10 — CAG + memory (designed now, built in Phase 2/3)
- **CAG:** a per-chip core pack (pinout summary, absolute max ratings, memory map, peripheral list), placed at slot 2 of the context order and cached with Gemini context caching.
- **Memory:** a per-user project profile (chip, peripherals, VDD), stored outside the context window and retrieved per session.

### Part 11 — Web app
- The ADK FastAPI app plus one static `index.html` chat page:
  - chip selector
  - streaming answer
  - citations rendered as chips that show the doc, revision and page
  - a "copy answer" button
- Port 7860. No sign-in.

### Part 12 — Packaging + deployment
- **Two dependency sets:** `requirements-runtime.txt` (ADK, qdrant-client, fastembed) for the image; `requirements-ingest.txt` (+ Docling) for the laptop only. This keeps the Space image small.
- **`Dockerfile`:** Python slim, non-root user, FastEmbed models pre-downloaded at build time (faster cold start), `EXPOSE 7860`.
- **`docker-compose.yml`:** services `app` + `qdrant` (with a volume); reads `.env`.
- **HF Space:** a Docker Space; the README YAML header sets `sdk: docker` and `app_port: 7860`; Space Secrets hold `GEMINI_API_KEY`, `QDRANT_URL` and `QDRANT_API_KEY`.
- **Ingestion to the cloud:** `python -m ingest.run --target cloud` from the laptop.
- **Release flow:** test locally → `git push` to the Space → it rebuilds automatically.

### Part 13 — Evaluation + observability
- **Golden set:** `eval/golden.jsonl`, 40 questions (20 per chip). Each has an expected answer, the expected page(s) and a category (register / pin / electrical / errata / not-in-docs).
- **Metrics:**
  - Retrieval: Recall@5
  - Answers: exact-value accuracy, citation correctness, refusal correctness
  - Latency
- **Comparisons:**
  - dense vs hybrid (Part 6)
  - bare prompt vs context-engineered (Part 7)
- Results go to `eval/results.md`, which feeds the README and your CV.
- **Logging:** a structured log per request (question hash, tools called, chunk ids, tokens, latency); no personal data.

### Alternatives considered (overall)
- **Google Cloud (Cloud Run + GCS):** rejected by the user (billing account, 90-day trial).
- **LangGraph instead of ADK:** viable, but the user chose ADK.
- **Gemini embeddings:** rate-limited and sends documents out; FastEmbed is free and local.
- **Supabase pgvector:** hybrid fusion would be hand-built and free projects pause.
- **Pure long context / fine-tuning:** documents too large / no citations.
- **Gradio UI:** faster to build, but it bypasses the ADK FastAPI app. Kept as a fallback.

### Diagram
```mermaid
flowchart LR
  subgraph Offline [Laptop: parts 1-5]
    S[sources.yaml] --> P[Docling parse] --> C[Chunk + metadata] --> E[FastEmbed dense+BM25]
    P --> R[registers.json]
  end
  E --> Q[(Qdrant: local / Cloud free)]
  subgraph Image [One Docker image: parts 6-12]
    UI[Chat page :7860] --> A[ADK agent]
    A --> CX[Context builder]
    A -->|search_docs| RT[Hybrid retrieval] --> Q
    A -->|lookup_register| R
    A --> G[Guardrails] --> UI
  end
  Image -.-> L[docker compose: local]
  Image -.-> H[HF Space: public]
```

## 5. Scope (Phase 1) — all new files
| File | Part | Reason |
|------|------|--------|
| `data/sources.yaml` | 1 | Document registry |
| `ingest/download.py` | 1 | Fetch + checksum |
| `ingest/parse.py` | 2 | Docling → intermediate JSON |
| `ingest/chunk.py` | 3 | Chunks + metadata |
| `ingest/registers.py` | 4 | Register JSON + validation |
| `ingest/index.py`, `ingest/run.py` | 5 | Embedding, upsert, CLI |
| `agent/retrieval.py` | 6 | Normalize, filter, hybrid, fusion |
| `agent/context.py`, `agent/prompts/` | 7 | Instructions, examples, templates, budget |
| `agent/agent.py`, `agent/tools.py` | 8 | ADK agent + tools |
| `agent/guardrails.py`, `web/ratelimit.py` | 9 | Citation/value checks, limits |
| `web/main.py`, `web/static/index.html` | 11 | App + chat page |
| `Dockerfile`, `docker-compose.yml`, `requirements-*.txt`, `.env.example`, `.gitignore`, `README.md` | 12 | Packaging + Space |
| `eval/golden.jsonl`, `eval/run_eval.py`, `eval/results.md` | 13 | Evaluation |
| `tests/` | all | Unit tests |

**Out of scope (Phase 1):**
- CAG core pack and user memory (Part 10)
- Pin, electrical and errata tools
- Figure captioning
- Reranker (unless the eval demands it)
- User uploads; sign-in
- Any paid service

## 6. Implementation steps (Phase 1)
1. Repo scaffold, pytest, `.env.example`, `.gitignore` → verify: `pytest tests/test_smoke.py`
2. Part 1: sources + downloader → verify: `pytest tests/test_download.py`
3. Part 2: parse one RM section per chip → verify: `pytest tests/test_parse.py` (10 known tables per chip present, with cells)
4. Part 3: chunker → verify: `pytest tests/test_chunk.py` (no split rows, all metadata present)
5. Part 4: register extraction → verify: `pytest tests/test_registers.py` (5 known registers per chip match the manual)
6. Part 5: local Qdrant via Compose + indexing → verify: `docker compose up -d qdrant && python -m ingest.run --part all --target local && pytest tests/test_index.py`
7. Confirm the ADK, Docling and FastEmbed API names against their docs; note them in the README → verify: `python -c "import google.adk, fastembed, qdrant_client"` plus a tiny ADK hello-agent that runs
8. Part 6 + golden set → verify: `python eval/run_eval.py --retrieval --compare dense,hybrid`
9. Part 7: context builder → verify: `pytest tests/test_context.py` (order, budget caps, chunk template, history trimming)
10. Part 8: agent + tools → verify: `pytest tests/test_tools.py` + `adk web` check of 5 questions
11. Part 9: guardrails + rate limit → verify: `pytest tests/test_guardrails.py tests/test_rate_limit.py`
12. Part 13: answer eval → verify: `python eval/run_eval.py --answers --compare bare,engineered`
13. Parts 11–12: chat page + Docker image → verify: `docker compose up` and ask a question at `localhost:7860`
14. Deploy: ingest to the cloud + push to the HF Space → verify: `python -m ingest.run --target cloud`, then ask a question at the Space URL

## 7. Verification
| Criterion | Method | Command |
|-----------|--------|---------|
| AC1 | Tests on sources, chunks, registers, index | `pytest tests/test_download.py tests/test_chunk.py tests/test_registers.py tests/test_index.py` |
| AC2 | Retrieval eval | `python eval/run_eval.py --retrieval --compare dense,hybrid` |
| AC3 | Context tests + answer eval | `pytest tests/test_context.py tests/test_tools.py && python eval/run_eval.py --answers --compare bare,engineered` |
| AC4 | Guardrail + rate-limit tests | `pytest tests/test_guardrails.py tests/test_rate_limit.py` |
| AC5 | Local + Space smoke test | `docker compose up` + `curl localhost:7860/...`; the same question on the Space URL |

- **Regression check:** full `pytest` + both evals on any change to Parts 2–9.
- **New tests:** all listed. The golden set is hand-checked against the PDFs.

## 8. Constraints check
- [x] GCS-only: **N/A — Google Cloud was dropped by the user (2026-11-24).** Replaced by: no paid or card-required service; PDFs stay local (git-ignored), never redistributed.
- [x] No secrets in code: `.env` locally, Space Secrets online; keys stay server-side.
- [ ] New dependencies (justified):
  - `google-adk`: agent framework
  - `docling`: tables (ingest only)
  - `fastembed`: free local embeddings + BM25
  - `qdrant-client`: hybrid DB
  - `pyyaml`: sources
  - `pytest`: tests
- [ ] The Space image excludes Docling (separate requirements).

## 9. Risks & open questions
- **Risks:**
  - **Docling misses some vendor tables.** Mitigation: per-vendor tests; manual fixes logged.
  - **Gemini free quota.** Mitigation: rate limits, at most 3 tool calls per turn, clear "busy" message.
  - **Space cold start.** Mitigation: models baked into the image; README note.
  - **ADK API differs from the assumed names.** Mitigation: step 7 verifies before building on it.
  - **Golden-set effort.** Mitigation: start with 20, grow to 40.
- **Open questions** (defaults taken; change any):
  1. Chunk size 300–500 tokens, top-k 8, 6 verbatim history turns.
  2. Answers in English only, or also Romanian?
- **Later phases:**
  - **Phase 2:** CAG core pack; pin, electrical and errata tools; figure captions; reranker if needed.
  - **Phase 3:** per-user memory; sub-agents (errata checker, code writer); more chips.
  - **Phase 4:** register-init code generation with checks; UI polish; a larger eval set.

---

## Rules for the implementing agent (after `go`)
- Implement only what this plan approves, one step at a time, and verify each step before moving on.
- If you need to deviate (new file, different approach, scope change), STOP, explain why, and update this plan before continuing.
- If the same fix fails twice, stop and report what you've learned instead of retrying.
- Run section 7's verification plus the regression tests, and paste the real output. Never claim a pass without output.
- Never modify, weaken or delete an existing test to make it pass without flagging it explicitly.
- Final report: what changed (mapped to each AC), any deviations or workarounds with their justification, what you're least confident about, and a proposed commit message. Don't commit or push.
