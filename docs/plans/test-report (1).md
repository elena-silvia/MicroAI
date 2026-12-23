# Review: adk-hello (step 7)

## Round 1
**Verdict: APPROVE** (no blocker, no major). AC9 is still open: it can only be proven on the laptop.
**Reviewed tree:** working tree on Base `aed48e6158628ca85f9902fcb88cd44e590d699c`, lock `f5cb97dc4d3f`, untracked files included.

### Pass 1 cold findings
Drafted before opening `test-report.md` and `impl-log.md`: truncated replies returned as complete (R1-1), `base_url` not validated (R1-2), wrong wording for some failures (R1-5, R1-6), synchronous tools and library logs in a web server (R1-7, R1-8), google-genai not pinned (R1-4). The effect of an empty `base_url` and the numpy/Python mismatch (R1-3) were confirmed during Pass 2.

**What a real Gemini 3.x reply adds to the stub's.** I ran a hand-written reply through the real ADK on 127.0.0.1: a thought part, a `functionCall` with `id` and `thoughtSignature`, thought-token usage fields, and unknown extra fields.
- The second request carries the thought signature on the same function-call part, and the call `id` on the tool result. The encoding becomes base64url; the decoded bytes are the same.
- Thought text never reaches `Answer.text`. A signature on the last text part or on an empty part does no harm.
- Extra usage fields and unknown fields are accepted. An unknown finish reason gives an AgentError.
- This shows how ADK handles that shape, not that Google accepts the request. Only AC9 shows that.
- No locked test or probe covers thought signatures.

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| Anchor (first) | `python -I <temp>/anchor.py docs/plans/2026-12-22-adk-hello f5cb97dc4d3f` | 0 | ANCHOR OK, 86 files |
| Scope | `python -I docs/plans/pcheck.py scope <task>` | 0 | 14 allowed paths |
| Snapshot | `... verify-snapshot <task>` | 0 | 86 locked |
| Constraints | `... constraints <task>` | 0 | 0 secret hits; 3 review hits, all `# noqa: E402` on late imports in probes: harmless |
| Probes | `... probes` | 0 | 79 passed |
| Locked, 3 serial runs, fresh `--basetemp` | `python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py` | 0, 0, 0 | 174 passed each |
| Focused | plan §3 command | 0 | 1175 passed |
| Full suite, once | `python -m pytest -q -p no:cacheprovider` | 0 | 3558 passed, 57 deselected |
| Not run | `-m gemini`, `-m qdrant` | - | laptop only |

**Reconciliation with `evidence/tester/baseline.xml` (3384 ids):** 3383 unchanged and passing; 1 renamed because the default URL is in its id (`test_t1_local_values[env5-...]`); 174 new in `test_agent_hello`. No result changed.

### AC table
| AC | Test | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 | T1 | yes: limits, trimming, raw length, key hidden | yes |
| AC2 + amendment 1 | T2, A1 | yes: path and key header received by the stub; only Google's host is looked up when the variable points elsewhere. `base_url=""` is not covered (R1-2) | yes |
| AC3 | T3 | yes | yes |
| AC4 + amendment 1 | T3, T4, T5 (deadline, 5 calls), T7, A2 | yes; refused input is shown to send nothing | yes |
| AC5 | T5, M1, M2, M4 | yes: each cause, no chain, no server text. A truncated reply is not covered (R1-1) | yes |
| AC6 | T6 | yes, including real processes | yes |
| AC7 + amendment 1 | T8, A3 | yes. docling's installed version is checked only where docling is installed | yes |
| AC8 | T9, `test_index.py` | yes | yes |
| AC9 | T11 | yes for the test half, see below | not run |
| AC10 | T10, `probe_import_light` | yes | yes |

**T11 (`tests/test_agent_gemini.py`)** uses the real key, the fixed Google address and the default or configured model. It requires `supported_chips` in `tools_used` and both chip names in the answer, so it proves the `pytest -m gemini` half of AC9. The CLI half needs a manual run.
- **API calls:** normally 2 (tool request, then answer), at most 5. The CLI run is the same, so AC9 normally costs 4 calls and at most 10. Nothing is retried.
- **Possible false failure:** a non-standard hyphen in `ESP32-S3`. Read the answer before treating it as a defect.

### Lessons
| Lesson | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 | yes | mostly | exact types for question, timeout, settings, agent; `base_url` missed (R1-2) |
| L5 | yes | yes | raw length caps on key and question; calls and time capped |
| L6 | yes | yes, one gap | settings and the event stream are checked before returning; truncation is accepted (R1-1) |
| L9 | yes | yes | key and model grammar checked at entry; also covers the AC8 change |
| L10 | yes | yes | one boundary, raised outside `except`, fixed texts |
| L11 | yes | yes | plan §3 facts match the installed sources and my runs |

L2-L4, L7 and L8 do not touch this diff. Plan §3 missed no lesson.

### Findings
| ID | Severity | Location | Finding and evidence | Direction |
|---|---|---|---|---|
| R1-1 (= O1) | minor here; must be fixed before step 10 | `agent/llm.py:29,115` | A reply cut off at `MAX_TOKENS` is returned as a complete answer (`Answer(text='half an ans')`). For datasheet facts, a silently cut answer is a wrong answer. Not major now: no AC names it, the demo's answers are short and no output cap is sent. The comment on line 29 also implies that MAX_TOKENS is not a cut-off. | Raise an AgentError ("the answer was cut off"), or add a visible flag to `Answer`; add a locked test. |
| R1-2 | minor | `agent/llm.py:72-80` | `base_url` is a public argument without validation. `base_url=""` makes ADK fall back to `GOOGLE_GEMINI_BASE_URL`, so key and question would go to that address; `base_url=5` raises pydantic's ValidationError instead of AgentError. No caller in the repo does this. | Accept None or a non-empty http(s) `str`, otherwise AgentError (L1); add a test. |
| R1-3 | minor | `requirements-runtime.txt:8`, `pyproject.toml:5` | `numpy==2.5.3` needs Python 3.12 or newer, but the project declares `>=3.11`. On 3.11 the README's install command fails. The README names no Python version. | Set `requires-python = ">=3.12"` and name it in the README, after checking the laptop's version. |
| R1-4 | minor (CR-3a) | `requirements-runtime.txt` | `agent/llm.py` imports `google.genai`, but google-adk allows `>=2.34,<4`. A later install can get another version than the 3.12.0 all behaviour was checked on. | Pin `google-genai==3.12.0` (needs a CR: T8 and A3 change). CR-3b, no `httpx2` import, is fine. |
| R1-5 (= O2) | minor, latent | `agent/llm.py:147` | Any non-API error, a crashing tool included, says "check your network connection". | Separate tool errors when tools do real work. |
| R1-6 (= O6) | nit | `agent/llm.py:115,121` | `MALFORMED_FUNCTION_CALL`, `UNEXPECTED_TOOL_CALL`, `MISSING_THOUGHT_SIGNATURE` and others read as "blocked; try rephrasing", which would mislead when debugging the real model. | Use a separate message for reasons that are not blocks. |
| R1-7 (= O3) | minor, latent | `agent/llm.py:92` | A synchronous tool runs on the event loop: with a 1 s tool and `timeout_s=0.3`, `ask` took 1.02 s and the whole loop stood still for 1 s. A web server would freeze for every user. | Step 10: async tools or `asyncio.to_thread`, with a test. |
| R1-8 (= O4) | minor, latent | `agent/llm.py` | Outside the CLI, ADK logs failed calls with the server's text and a traceback. | Decide log handling in the web step. |
| R1-9 | nit, latent | `agent/llm.py:118` | `runner.close()` closes the toolsets of the shared agent. Plain function tools are unaffected; an ADK toolset (e.g. MCP) shared by parallel questions could be closed while in use. From the source, not reproduced. | Keep to function tools, or keep one runner per app. |

O5, O7 and O8: agreed, nits.

### Earlier findings resolved?
First round, none.

### Checked, no issues
- Parallel questions do not mix; ADK keeps one client per event loop.
- The key is in neither `repr` nor `model_dump` of the built model, and is sent as a header, not in the URL.
- `.env.example` holds no secret. The AC8 change in `ingest/index.py` is limited to the constant and its docstring.
- README: options, defaults, file names and the compose service exist. The two code files are short and readable.
- An existing laptop `.env` with `QDRANT_URL=http://localhost:6333` keeps that value; the new default does not replace it.
- The Red Tester's accidental look at plan §6 did no visible harm: the tests assert §2 and §4 behaviour.
- All my test traffic stayed on 127.0.0.1.

## Round 2 (also Verify attempt 2; amendment 2, CR-4)
**Verdict: APPROVE.** No blocker, major or minor in this delta.
**Reviewed tree:** working tree on the same Base, lock `b8ac7ccc6774`.

### What changed since round 1
| File | Change | How I know it is all |
|---|---|---|
| `agent/llm.py` | line 19, `DEFAULT_MODEL` | text read against my round 1 listing; with the old name put back, the size is the round 1 size (6567 bytes) |
| `.env.example` | the model name in one comment | with the old name put back, the git blob id is the round 1 id (2703ebe) |
| `README.md` | the `GEMINI_MODEL` row | same check (15ccad3) |
| `tests/test_agent_hello.py` | default-model expectations, custom-model cases, 1 new test | full diff against the round 1 file; see below |
| `agent/hello.py` | none | same size and modification time as in round 1 |
| `ingest/index.py`, `pyproject.toml`, `requirements-*.txt`, `tests/test_index*.py` | none | blob ids equal round 1 |

**The old test file is genuine:** a Tester copy in `/tmp/refcheck7`, together with the plan with amendment 2 undone, rebuilds the round 1 lock `f5cb97dc4d3f` exactly. This also shows that `plan.md` changed only in AC1, Q2 and §10, and that no probe or other locked file changed.

**No test was weakened:** each changed line swaps one model name for the other. The custom-model tests (`test_t1_accepted[model_custom]`, `test_t2_custom_model_in_path`) now use `gemini-3.8-flash`, which is not the default, so they still prove that the setting is used. The new `test_t9_documented_default_model` ties `.env.example` and the README to the code.

### Checks run
| Check | Exit | Result |
|---|---|---|
| Anchor (first, fresh copy) | 0 | ANCHOR OK, 86 files |
| `scope`, `verify-snapshot`, `constraints` | 0, 0, 0 | 0 secret hits; the same 3 harmless `noqa` review hits |
| `probes` | 0 | 79 passed |
| `tests/test_agent_hello.py`, 3 serial runs, fresh `--basetemp` | 0, 0, 0 | 175 passed each, identical per id |
| Focused set | 0 | 1176 passed |
| Full suite, once | 0 | 3559 passed, 57 deselected |

**Reconciliation:** 3383 baseline ids unchanged, 1 renamed (AC8, as in round 1), 175 new in `test_agent_hello`. Against round 1: exactly one new id, none gone. Receipts: `evidence/reviewer/round2_full.*`.

### Leftover mentions of 3.8 as the default
None in code, README, `.env.example`, tests or the current plan text. The old G1 row in `pipeline.md` and round 1 of this file still name it; both are history and correct for their date.

### AC9
`pytest -m gemini` passed on the user's laptop with `gemini-3.5-flash-lite` (pipeline Log, reported by the user, not seen by me). The Log records no laptop run of the CLI, which AC9 also requires.

### Findings
| ID | Severity | Finding | Direction |
|---|---|---|---|
| R2-1 | nit | README: "`gemini-3.8-flash` ... is often overloaded on the free tier" will go out of date, and rests on two laptop runs (the 503 without a recorded model) and forum reports I did not check. | Add a date, e.g. "(as of December 2026)", or leave it. |

### Earlier findings resolved?
R1-1 to R1-9 are unchanged and open; this delta did not aim to fix them. R1-1 (cut-off answer) must still be fixed before step 10. Amendment 2 adds a retry and a fallback model to step 10; both must fit within the 5-call and 60 s limits.
