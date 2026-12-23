# Test report: adk-hello (step 7)

## Baseline
- **Base:** `aed48e6158628ca85f9902fcb88cd44e590d699c` (only the task folder was untracked)
- **Command:** `python -m pytest -q -p no:cacheprovider --basetemp=/tmp/hello_base --junitxml=docs/plans/2026-12-22-adk-hello/evidence/tester/baseline.xml`
- **Result:** exit 0 · 3384 passed, 56 deselected · existing failures: none
- **Environment:** Python 3.13, google-adk 2.17.1, google-genai 3.12.0, pytest 9.1.1; docling is not installed as `docling` here, so its installed-version check runs only on the laptop; no route to Google.
- **Process deviation:** the Tester's text filter failed and plan §6 was displayed before the tests were written. The tests cite only §2-§5, §7, §8 and ADK behaviour measured here (§6 names no expected value that is asserted), but the "§6 not read" independence rule was not met. The Orchestrator should weigh this.

## Attack matrix
Entry points: `model_settings`, `ModelSettings`, `build_model`, `ask`, `supported_chips`, `build_hello_agent`, `main` (in process and as a real process), module import, requirement files, `.env.example`, `ingest.index` default.

| Class | Attack | Tests / probes |
|---|---|---|
| entry paths | direct API, `main()`, subprocess, `python -m agent.hello`, custom agent as step 10 will use it | T1-T7, M2 |
| tampering / forgery | settings built by hand (path in the model name, header injection in the key), non-agents | T2, M1 |
| malformed input | wrong types, control and non-ASCII characters, `.env` that is not UTF-8, replies that are not Gemini replies | T1, T4, T5, T6; `probe_l1_settings_matrix`, `probe_reply_shapes` |
| ordering | failure or block after a successful tool call; parallel and consecutive questions | T5, T7, M4, M5 |
| type and value edges | 1/2000/2001 characters, key 512/513, model 60/61, trailing newline and `$` | T1, T4 |
| budget and caps | exactly 5 model calls and the 6th; deadline over the whole question, not per call | T5 |
| leaks | key, question and server text in messages, repr, chain, stdout, stderr, INFO logs; model thoughts in the answer | T1, T3, T5, T6 |
| failure handling | cancellation stays a cancellation; one failing question leaves its neighbour alone; answer the console can't encode | M3, M5, T6 |
| legacy | explicit `localhost` / `qdrant` hosts; older markers still excluded; docling not in runtime | T8, T9, `tests/test_index.py` |
| **lesson L1** | bool/int/bytes/list/None/str subclass as question; non-Mapping environ, non-str values; dict or None as settings; None/str/object as agent | T1, T2, T4, M1 |
| **lesson L5** | caps on the raw input: key + 10,000 spaces, question of 2001 mostly blank characters; calls and time capped | T1, T4, T5 |
| **lesson L6** | hand-built settings validated whole; blocked reply carrying partial text, thought-only, empty, malformed replies never become an answer | T2, T5; `probe_reply_shapes` |
| **lesson L9** | every key an HTTP header can't carry and every model name that could change the URL path is refused at entry | T1, T2; `probe_l1_settings_matrix` |
| **lesson L10** | every status, network, JSON, tool and `.env` decoding failure -> AgentError, no `__cause__`/`__context__`, echoed key absent | T5, T6, M1, M2; `probe_reply_shapes` |
| **lesson L11** | ADK facts of plan §3 re-run through the real ADK (path, key header, Vertex switch, silent empty/SAFETY replies, stderr log) | T2, T3, T5, T6 |

**ADK facts found during Red (not in plan §3):**
1. A reply with partial text and `finishReason: SAFETY` gives a final event with text and **no `error_code`**; only `finish_reason` shows the block.
2. For empty candidates ADK logs `WARNING:root:Received empty candidates...` on the **root** logger, so silencing only the `google_adk` logger still leaves a second stderr line.
3. A reply without content (`{"candidates":[{"content":null}]}`) or with malformed candidates can end the run with **no event at all**.

**Not attacked:** `MAX_TOKENS` with partial text, a tool name the model invents, duplicates in `tools_used`, a blank `GEMINI_MODEL` (plan is open); invalid `timeout_s` values (CR-1 k).

## Red
**Files:** `tests/test_agent_hello.py` (152 cases), `tests/test_agent_gemini.py` (1), `tests/test_index.py` (5 default-URL expectations), `tests/test_index_qdrant.py` (default URL), probes `docs/plans/_probes/adk_hello/` (3), `qdrant_index/probe_target_grammar.py` (1 expectation, CR-2). `probe_v2_target_realworld.py` passes explicit URLs only and is unchanged.

| ID | AC | Result on Base | Expected reason? |
|---|---|---|---|
| T1 settings | AC1 | FAIL ImportError | yes |
| T2 our key, Gemini API, forged settings | AC2 | FAIL ImportError | yes |
| T3 agent, tool flow, answer text | AC3, AC4 | FAIL ImportError | yes |
| T4 question matrix | AC4 | FAIL ImportError | yes |
| T5 failures | AC5 | FAIL ImportError | yes |
| T6 CLI (in process) | AC6 | FAIL ImportError | yes |
| T6 CLI (real process, 11 cases) | AC6 | FAIL assertion: the child process ends with ImportError / "No module named agent.hello" | yes |
| T7 sessions | AC4 | FAIL ImportError | yes |
| T8 pins (3), `gemini` marker | AC7, §5 | FAIL assertion: unpinned / marker missing | yes |
| T8 requirement chain | AC7 | pass | green control |
| T9 default URL, `GEMINI_MODEL` in `.env.example` | AC8 | FAIL assertion: old default / missing | yes |
| T9 explicit hosts (2) | AC8 | pass | green control |
| T10 import side effects (2) | AC10 | FAIL assertion: child ImportError/ModuleNotFoundError | yes |
| T11 real model | AC9 | FAIL ImportError (collects; not deselected on Base because the marker is not excluded yet) | yes |
| M1-M5 | AC4, AC5 | FAIL ImportError | yes |
| `tests/test_index.py` (4 tests) | AC8 | FAIL assertion: old default | yes |

- **3 serial runs, fresh `--basetemp`:** `python -m pytest -q -p no:cacheprovider --basetemp=/tmp/hello_red<N> --junitxml=... tests/test_agent_hello.py tests/test_agent_gemini.py tests/test_index.py` → 154 failed, 997 passed in each run, identical per test id and reason (`red_run1..3`, `red_classified.txt`). The 154: 149 in test_agent_hello, 1 in test_agent_gemini, 4 in test_index. The 997: 3 green controls + 994 unchanged test_index tests.
- **Probes on Base:** 72 pass, 4 fail as expected (3 new: ImportError; `probe_target_grammar`: old default) — `probes_base.txt`.
- **Checked against a throwaway implementation outside the repo (`/tmp/refcheck7`):** 152 passed in about 22 s; test_index + test_smoke 1001 passed; 76 probes pass; 31 of 31 planted bugs caught (`mutants.txt`). T11 passes there against the stub (`t11_against_stub.txt`), never yet against real Gemini.
- **Not run:** `-m qdrant` (no server here; 3 tests collect) and `-m gemini` against Google. Both belong to the laptop.

- **Red scope:** `python -I docs/plans/pcheck.py scope docs/plans/2026-12-22-adk-hello --phase red` → exit 0.
- **Snapshot:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-22-adk-hello docs/plans/DEV_PIPELINE.md` → exit 0, `lock 7197f0cf151c`.

## Amendment 1 tests
- **Before:** `verify-snapshot` against `7197f0cf151c` listed only `plan.md` as changed (the id recomputed from the stored snapshot is also 7197f0cf151c). Plan read by line ranges without §6.
- **Added to `tests/test_agent_hello.py`: 22 cases** (152 → 174); the 152 older ids keep their names and results.

| ID | AC | Asserts | Cases | Result on Base |
|---|---|---|---|---|
| A1 | AC2 | `GOOGLE_GEMINI_BASE_URL` set to an attacker stub: with `base_url=None` the client address is `https://generativelanguage.googleapis.com` (also with Vertex variables); `ask` looks up only Google's host, the lookup is blocked in-process, the attacker receives nothing; an explicit `base_url` wins | 4 | FAIL ImportError |
| A2 | AC4, L1, L5 | bool, str, None, NaN, inf, -inf, 0, 0.0, -1, 600.001, 10**400, float subclass refused with nothing sent and not reported as a timeout; 5, 2.5, 600, 600.0 accepted | 16 | FAIL ImportError |
| A3 | AC7 | AST scan (function level included): every third-party import is pinned, `agent`/`eval`/`web` by the runtime file alone; the three new pins are exact | 2 | FAIL assertion: imports not pinned, pins missing |

- **Existing tests changed:** T8's runtime set gains the three new pins. The shared fixture now removes proxy variables: a proxy on 127.0.0.1 passed the "only 127.0.0.1" guard. This was noticed when one planted bug, run in `/tmp/refcheck7`, made 4 connection attempts to Google's host through the sandbox proxy; the proxy refused all 4 (HTTP 403), and the key was fake.
- **Red, 3 serial runs, fresh `--basetemp`:** 171 failed, 3 passed (the same green controls), identical (`amend1_red_run1..3`, `amend1_classified.txt`).
- **Throwaway implementation:** 174 passed; 76 probes pass; 11 of 11 new planted bugs caught (`amend1_mutants.txt`; two were missed at first, so A2 now also compares the message with a real timeout).
- **Re-lock:** `snapshot ... plan.md tests/test_agent_hello.py --replace` exit 0, `lock 357b695b32cd`; anchor with the new id exit 0; scope exit 0.

## Verify, attempt 1
**Verdict: PASS** (2026-12-22, fresh Tester). No defect against AC1-AC8 and AC10. AC9 is not verified here (laptop). Evidence: `evidence/tester-verify/`.

| Step | Command | Result |
|---|---|---|
| Anchor | `python -I <temp>/anchor.py docs/plans/2026-12-22-adk-hello 357b695b32cd` | exit 0, ANCHOR OK, 83 files |
| Snapshot | `pcheck.py verify-snapshot` | exit 0 |
| Locked tests, 3 serial runs, fresh `--basetemp` | `python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py` | 174 passed each time, identical per id |
| Focused | plan §3 command | 1175 passed |
| Probes | `pcheck.py probes` | 76 passed before, 79 after the new ones |
| Scope, constraints | `pcheck.py scope` / `constraints` | exit 0 / exit 0, 0 secret hits, 0 review hits |
| Full suite | `python -m pytest -q -p no:cacheprovider --junitxml=.../full.xml` | 3558 passed, 57 deselected |

- **Reconciliation:** baseline 3384 ids. 3383 are unchanged and pass. One is renamed because the default URL is part of its id: `test_t1_local_values[env5-http://localhost:6333-k2]` is now `[env5-http://127.0.0.1:6333-k2]` (AC8). The other three default-URL tests keep their ids. New: 174 in `test_agent_hello`. 3383 + 1 + 174 = 3558. One more deselected test: the `gemini` one.
- **Not run:** `-m gemini` and `-m qdrant` (no key, no server, laptop only); docling's installed version (not installed here).
- **README:** the options and values in the new Qdrant and hello-agent commands exist in the real CLIs and `docker-compose.yml`. The pins in the files equal the installed versions, docling excepted.

**New probes (3, locked).** 12 of 12 planted bugs caught in a throwaway copy (`probe_mutants.txt`):
- `probe_v_event_stream_shapes`: parallel calls, two candidates, text next to a call followed by an empty reply, cut off before any text, invented tool, unexpected argument.
- `probe_v_ask_leaves_nothing_behind`: 32 questions, 8 per loop (answered, failed, timed out, cancelled); no task left, at most one idle connection per loop. It uses a keep-alive server, which the locked stub (HTTP/1.0) is not. A first version expected zero open connections; that was a probe error, since the library keeps one for reuse.
- `probe_v_cli_dotenv_and_restore`: `.env` with BOM, CRLF, quotes, comment, spaces, empty key, UTF-16, NUL; logging and warning settings restored after success, error and KeyboardInterrupt; clean stderr when a process exits with a kept-alive connection.

**Observations (none blocks; "latent" = not reachable through the hello agent)**

| ID | Severity | Observation | Reachability |
|---|---|---|---|
| O1 | minor, decide before step 10 | A reply cut off at `MAX_TOKENS` that has some text is returned as a complete `Answer`, with no hint (`"The ESP32-S3 has 45 GPI"`). | Through the CLI, but unlikely: we send no output cap (`generationConfig` is empty), so only the model's own limit applies, within 60 s. More likely in step 10 with long answers or a cap. |
| O2 | minor, latent | The fallback "could not get a readable reply from Gemini; check your network connection" is also shown when a tool of ours raises or our own code has a bug. A tool's `TimeoutError` reads as "timed out waiting for the answer". Same class as O14 of qdrant-index. | `supported_chips` cannot raise. Real from step 8-10, when a tool calls Qdrant. |
| O3 | minor, latent | The time limit cannot interrupt a synchronous tool: with `timeout_s=0.3` and a tool that blocks 1.5 s, `ask` returned after 1.5 s and the event loop was blocked meanwhile. | The hello tool is instant. Real for a synchronous Qdrant search. |
| O4 | minor, latent | Outside the CLI, ADK's own ERROR log for a failed call holds a traceback and the server's text, including the key if the server echoes it. The CLI silences this. | Only for other callers of `ask`, such as the web server. |
| O5 | nit | Ctrl+C prints a 63-line KeyboardInterrupt traceback. No key or question in it. AC6 speaks of errors, and no other CLI in the repo handles Ctrl+C. | Any user who interrupts a slow answer. |
| O6 | nit | Every finish reason except STOP and MAX_TOKENS reads "Gemini blocked the answer; try rephrasing", including `MALFORMED_FUNCTION_CALL` and `UNEXPECTED_TOOL_CALL`, which are not blocks. One such turn also discards a good later answer. | Depends on the real model; not seen here. |
| O7 | nit | `GOOGLE_GENAI_API_VERSION` still changes the request path (`/v9/models/...`). Key and host stay ours. AC2 does not name it. | Only if the user has set it. |
| O8 | nit | With ResourceWarnings switched on (`PYTHONWARNINGS=default` or dev mode), "unclosed socket" lines appear at exit. Default runs are clean. Windows uses another event loop that can't be tested here, so check stderr during the AC9 run. | Opt-in on Linux; Windows unknown. |

**Why O1 is not a defect:** AC5 names empty and blocked replies, not cut-off ones, and Red recorded this case as left open by the plan. The wording "no silent truncation" is a constraint of the chunking plan, not of §14 or this plan. It does go against the spirit of rule §3.12 ("fail loudly"), and the comment on `_NORMAL_FINISH` ("every other reason means the answer was blocked or cut off") wrongly suggests MAX_TOKENS is not a cut-off. The user should choose: an error, or a visible "answer was cut off" flag.

- **Checked, no finding:** repeated `ask` in one loop and across loops, 20 parallel questions, cp1252 and ASCII stdout, surrogates in question and answer, other `GOOGLE_*` variables (O7 aside). A 307/308 redirect is followed with the key, but only Google's own host could send one.
- **Network:** all test and probe traffic used 127.0.0.1; Google was not contacted.
- **Re-lock:** `pcheck.py snapshot docs/plans/2026-12-22-adk-hello --add` → exit 0, `lock f5cb97dc4d3f` (86 files).
- **Constraints after the new probes:** exit 0, 0 secret hits, 3 review hits: the `# noqa: E402` on the late `agent` import in each new probe (the path must be set first). Harmless.

## Amendment 2 tests
- **Before:** `verify-snapshot` listed only `plan.md` as changed; the id recomputed from the stored snapshot is `f5cb97dc4d3f`. Plan read by line ranges without §6.
- **Default is now `gemini-3.5-flash-lite` (AC1):** expectations changed in `test_t1_defaults_and_constants`, 5 cases of `test_t1_accepted`, 3 cases of `test_t2_our_key_on_gemini_api`, `test_t9_env_example_model`. `test_t1_accepted[model_custom]` and `test_t2_custom_model_in_path` now use `gemini-3.8-flash` as the non-default model. Validation cases are unchanged.
- **Added:** `test_t9_documented_default_model`: the default named in the comment above `GEMINI_MODEL=` in `.env.example` and in the README settings table equals `llm.DEFAULT_MODEL` (174 → 175 cases).
- **Probes:** none in `_probes/adk_hello/` pins a default; none changed.
- **Red on the current code, 3 serial runs, fresh `--basetemp`:** 11 failed, 164 passed each time, the same 11 ids: the 10 default expectations above and the new test (`amend2_red_run1..3`).
- **Copy outside the repo (`/tmp/refcheck8`) with the new default in `agent/llm.py`, `.env.example` and README:** 175 passed, 79 probes pass. With `.env.example` and README, or only README, left on the old name, the new test fails.
- **Re-lock:** `snapshot ... plan.md tests/test_agent_hello.py --replace` exit 0, `lock b8ac7ccc6774`; anchor with the new id exit 0.
