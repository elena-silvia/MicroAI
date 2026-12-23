# Plan: adk-hello (step 7)
**Date:** 2026-12-22 · **Type:** feature + config · **Size:** small/medium

## 1. Summary
- **Goal:** a minimal ADK agent answers one question through Gemini with one tool call; the ADK facts we rely on are written down; direct dependencies are pinned; local Qdrant defaults to `127.0.0.1`.
- **Why:** steps 8-13 build on ADK. Finding surprises now, in 150 lines, is cheaper than in the real agent.

## 2. Done when
- [ ] AC1: `model_settings(environ=None)` returns `ModelSettings(model, api_key)`. Key from `GEMINI_API_KEY` (required, visible ASCII, no inner spaces, 1..512 chars, outer whitespace trimmed); model from `GEMINI_MODEL` (unset/empty -> `gemini-3.5-flash-lite` *(amendment 2)*), matching `gemini-[a-z0-9.-]{1,60}`. Anything else -> `AgentError`. The key is never in `repr`, `str` or messages.
- [ ] AC2: `build_model(settings)` passes OUR key explicitly and forces the Gemini API (not Vertex), whatever `GOOGLE_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI` or `GOOGLE_CLOUD_PROJECT` say. *(amendment 1)* When `base_url` is None the address is always `https://generativelanguage.googleapis.com`; `GOOGLE_GEMINI_BASE_URL` is ignored.
- [ ] AC3: `build_hello_agent(model)` returns an ADK `Agent` named `microai_hello` with one tool, `supported_chips()`, which returns the two chips and their vendors.
- [ ] AC4: `await ask(agent, question)` returns `Answer(text, tools_used)` from one fresh session. Question: exact `str`, raw length 1..2000, not blank. At most 5 model calls and 60 s per question. *(amendment 1)* `timeout_s` is an exact `int` or `float` (not `bool`), finite, greater than 0 and at most 600; anything else -> `AgentError` before any request.
- [ ] AC5: every failure is an `AgentError` with a fixed plain message, no exception chain and no server text: 400/401/403 (key or request refused), 404 (model not found), 429 (free quota used up), 5xx (Gemini unavailable), network error, timeout, call limit, blocked answer (e.g. `SAFETY`), empty answer. An empty or blocked reply is never returned as an answer.
- [ ] AC6: CLI `python -m agent.hello "question"` reads `.env` without overriding set variables and prints the answer, the tools used and the model. Errors: exit 1, exactly one `error:` line, no traceback (ADK's own error log included). Question text and key never appear in our logs.
- [ ] AC7: `requirements-*.txt` pin every direct dependency with `==`: `google-adk==2.17.1`, `qdrant-client==1.20.1`, `fastembed==0.10.0`, `PyYAML==6.0.3`, `python-dotenv==1.2.3`, `pytest==9.1.1`, `docling==2.154.0`. *(amendment 1)* Also `httpx==0.29.0`, `numpy==2.5.3`, `tokenizers==0.23.3` in `requirements-runtime.txt`: every third-party package imported by `ingest/`, `agent/`, `eval/` or `web/` is listed and pinned.
- [ ] AC8 (LAP-1): the local default URL is `http://127.0.0.1:6333` in `ingest/index.py` and `.env.example`. An explicit `http://localhost:6333` or `http://qdrant:6333` still works.
- [ ] AC9 (laptop): `pytest -m gemini` (one real question; the tool is used and both chips are named) and the CLI both work with the free key.
- [ ] AC10: importing `agent.llm` / `agent.hello` reads no `.env`, creates no client and makes no network call.

## 3. Findings
- **Lessons applied:** L1 exact types for `question`, `environ`, settings · L5 raw length cap before any cleanup; caps on calls and time · L6 settings and the whole event stream validated before an answer is returned · L9 key/model checked at entry · L10 one boundary converts all errors, raised outside `except` · L11 the facts below were run in the installed version. L2-L4, L7, L8 not touched.
- **ADK facts, verified on google-adk 2.17.1 / google-genai 3.12.0 (stub HTTP server, no internet):**
  - `Agent(name, model=Gemini(model=..., base_url=..., client_kwargs={...}), instruction, tools=[fn])` + `InMemoryRunner(agent=, app_name=)` + `run_async(user_id=, session_id=, new_message=)` works; the event order is function call, function response, final text.
  - `base_url` lets tests use a local stub server, so unit tests exercise the real ADK with no key.
  - The SDK reads `GOOGLE_API_KEY` before `GEMINI_API_KEY`. With `GOOGLE_GENAI_USE_VERTEXAI=true`, an explicit `api_key` alone still selects Vertex; adding `"enterprise": False` selects the Gemini API with our key.
  - Empty candidates produce a final event with no text and **no error**; `SAFETY` gives `error_code="SAFETY"`. Both would look like a silent empty answer (AC5).
  - 4xx/5xx raise `google.genai.errors.ClientError`/`ServerError` (429: a subclass) whose text contains the server reply; network errors raise `httpx2.ConnectError`. Stub calls were not retried.
  - ADK logs a traceback for failed calls at ERROR, and the full question at DEBUG but not at INFO.
  - `import google.adk` takes about 1.3 s and loads neither fastembed nor dotenv.
- **Model facts (web, pages dated Oct-Nov 2026):** Google recommends `gemini-3.8-flash` or `gemini-3.5-flash-lite` for new projects; both list a free tier whose data is used to improve Google's products. Free quota numbers are shown only in AI Studio and apply per project.
- **Files read:** `ingest/index.py` (`LOCAL_DEFAULT_URL`, `.env` loading), `.env.example`, `requirements-*.txt`, `README.md` (status says step 1), `tests/test_index.py`, `tests/test_index_qdrant.py`, `tests/test_smoke.py`.
- **Pins:** a pip dry run of all AC7 pins, docling 2.154.0 included, resolves without conflicts (165 packages).
- **Commands:** full `python -m pytest -q -p no:cacheprovider` (baseline 3384 passed, 56 deselected) · focused `python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py tests/test_index.py tests/test_smoke.py` · laptop `python -m pytest -q -m gemini` · lint: none.

## 4. Design
- **Approach:** `agent/llm.py` holds settings, model building, `ask` and the error boundary, and is reused by the real agent in step 10. `agent/hello.py` holds only the demo agent and CLI, and can be deleted later.
- **Alternatives:** `adk web` / `adk run` only (rejected: no control over errors, limits or key handling) · calling google-genai without ADK (rejected: the user chose ADK) · `gemini-flash-latest` (rejected: the model would change under our evaluation; a fixed name plus `GEMINI_MODEL` is reproducible) · pinning all 165 packages in a lock file (deferred to the Docker step).
- **Interfaces** (`agent/llm.py`): `DEFAULT_MODEL`, `MAX_QUESTION_CHARS = 2000`, `MAX_LLM_CALLS = 5`, `TIMEOUT_S = 60.0`; `class AgentError(RuntimeError)`; frozen `ModelSettings(model: str, api_key: str)` with `api_key` hidden from repr; `model_settings(environ: Mapping[str, str] | None = None) -> ModelSettings`; `build_model(settings: ModelSettings, *, base_url: str | None = None) -> Gemini` (`base_url` is for tests); frozen `Answer(text: str, tools_used: tuple[str, ...])`; `async ask(agent, question: str, *, timeout_s: float = TIMEOUT_S) -> Answer`.
- **Interfaces** (`agent/hello.py`): `supported_chips() -> dict`; `build_hello_agent(model) -> Agent`; `main(argv: list[str] | None = None) -> int`.
- **complex:** no.

## 5. Scope
| File | Change | Owner | Reason |
|---|---|---|---|
| `agent/llm.py` | add | Coder | settings, model, ask, errors |
| `agent/hello.py` | add | Coder | demo agent + CLI |
| `ingest/index.py` | modify | Coder | AC8: default URL only |
| `.env.example` | modify | Coder | `GEMINI_MODEL`, `127.0.0.1` |
| `requirements-runtime.txt` | modify | Coder | pins |
| `requirements-ingest.txt` | modify | Coder | pins |
| `requirements-dev.txt` | modify | Coder | pins |
| `pyproject.toml` | modify | Coder | `gemini` marker, excluded by default |
| `README.md` | modify | Coder | status; hello agent, Qdrant commands |
| `tests/test_agent_hello.py` | add | Tester | unit tests with the stub server |
| `tests/test_agent_gemini.py` | add | Tester | `gemini`-marked real call |
| `tests/test_index.py` | modify | Tester | expected default URL (AC8) |
| `tests/test_index_qdrant.py` | modify | Tester | default URL (AC8) |
| `docs/plans/_probes/qdrant_index/probe_target_grammar.py` | modify | Tester | default URL (AC8, CR-2) |

**Out of scope:** searching the manuals from the agent (steps 8-10) · web page · other known limits from 6A/6B.

## 6. Implementation steps (Coder — skipped by Tester during Red)
1. `agent/llm.py`: settings and validation; `build_model` with `client_kwargs={"api_key": ..., "enterprise": False}`.
2. `ask`: `InMemoryRunner`, fresh session, `RunConfig(max_llm_calls=5)`, `asyncio.wait_for`; collect tool names and final text; close the runner; one boundary maps exceptions to fixed messages.
3. `agent/hello.py`: tool, agent, CLI; keep ADK's error log off the user's screen.
4. AC8 constant, `.env.example`, pins, marker, README -> focused set + `pcheck.py probes`.

## 7. Test plan (Tester)
| ID | AC | Level | Asserts | Expected red reason |
|---|---|---|---|---|
| T1 | AC1 | unit | defaults, trimming, custom model; bad/missing key and model matrix; key never shown | ImportError |
| T2 | AC2 | unit | with hostile `GOOGLE_*` variables, the stub receives our key on the Gemini API path | ImportError |
| T3 | AC3, AC4 | unit | tool-call flow through the real ADK and stub: answer text, `tools_used`, tool result sent back | ImportError |
| T4 | AC4 | unit | question matrix (type, blank, 2000/2001 raw chars); nothing sent when refused | ImportError |
| T5 | AC5 | unit | each HTTP status, refused connection, slow server, endless tool calls, SAFETY, empty reply, malformed reply -> right message, no chain, no echoed key | ImportError |
| T6 | AC6 | unit | CLI success and every error: exit code, one line, no traceback; `.env` does not override; no question or key in INFO logs | ImportError |
| T7 | AC4 | unit | two questions at once do not mix answers or sessions | ImportError |
| T8 | AC7 | unit | every requirement line is pinned with `==` and matches the installed version where installed | assertion: unpinned |
| T9 | AC8 | unit | new default in code and `.env.example`; explicit `localhost` and `qdrant` hosts accepted | assertion: old default |
| T10 | AC10 | unit | subprocess import: no `.env` read, no client, no socket | ModuleNotFoundError |
| T11 | AC9 | gemini | real model uses the tool and names both chips | ImportError (deselected by default) |
- **Full suite / focused:** see §3.

## 8. Constraints
- [ ] no secrets in code, logs, messages or tests · [ ] no new dependency (pins only) · [ ] unit tests never leave 127.0.0.1 · [ ] only a free AI Studio key, no billing

## 9. Risks & open questions
- **Q1 docling version (answered 2026-12-22):** 2.154.0, the user's laptop version, because parsing results depend on it.
- **Q2 model (answered 2026-12-23, amendment 2):** `gemini-3.5-flash-lite` is the default; `gemini-3.8-flash` stays one `.env` line away.
- Real Gemini cannot be reached from the workspace; AC9 runs on the laptop.
- Free-tier questions are used by Google; the public page must say so (web step).

## 10. Amendments
- **Amendment 1 (2026-12-22, CR-1 item k, user chose "add all three"):** fixed Google address (AC2), `timeout_s` validation (AC4), three undeclared direct dependencies pinned (AC7). Checked in the installed versions: with `base_url=None`, google-genai uses `GOOGLE_GEMINI_BASE_URL`; an explicit `base_url` overrides it. The full pin set resolves in a pip dry run. CR-1 readings a-j accepted by the user.
- **Added ADK facts (from Red):** a `SAFETY` reply with partial text sets only `finish_reason`, not `error_code`; an empty reply logs a warning on the root logger; malformed replies can end the run with no event at all.
- **Amendment 2 (2026-12-23, CR-4, user chose 3.5 Flash-Lite after her laptop runs):** the default model is `gemini-3.5-flash-lite`. On the laptop's free key, `gemini-3.8-flash` timed out after 60 s; a later run got `503 UNAVAILABLE` (model not recorded); `gemini-3.5-flash-lite` then passed `pytest -m gemini`. Several developers report the same overload of 3.8 Flash on the free tier (Google AI forum, Oct-Dec 2026). Changes: `DEFAULT_MODEL`, `.env.example`, README, and the tests that pin the default. A retry and a fallback model go to step 10.
