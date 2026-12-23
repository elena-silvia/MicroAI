# Handoff: ADK hello agent + pinned versions (step 7, 2026-12-23)

## State
- Task `docs/plans/2026-12-22-adk-hello`, status DONE, accepted by the user at G2 on 2026-12-23.
- One local commit on `main` after Base `aed48e6` (not pushed; the user pushes from her laptop repo).
- Workspace: full suite 3559 passed, 57 deselected (baseline 3384: 3383 ids unchanged, 1 renamed by the new default URL, 175 new). Probes: 79 passed. Final lock `b8ac7ccc6774`.
- Laptop, real Gemini: `pytest -m gemini` passed and `python -m agent.hello` named both chips with `tools used: supported_chips`, both on `gemini-3.5-flash-lite`; `tests/test_agent_hello.py` passes.

## What it does
- `agent/llm.py`: reads the Gemini settings, builds the model with our key and Google's fixed address, and `ask()` answers one question in a fresh session (at most 5 model calls, 60 s). Every failure becomes one fixed `AgentError` message.
- `agent/hello.py`: a demo agent with one tool, `supported_chips`, and a CLI.
- All direct dependencies are pinned. The local Qdrant default is `http://127.0.0.1:6333`.

## Decisions confirmed by the user
- CR-1 readings; amendment 1 (fixed Google address, timeout checks, three more pins); CR-3 as tested, with `google-genai` to be pinned in step 8; amendment 2: default model `gemini-3.5-flash-lite`.
- The amendment 2 delta (3 lines) had one combined verify + review run. The Tester saw plan §6 by accident in Red; accepted and logged.

## Lessons & probes
- Added L12, L13, L14. 6 new probes in `docs/plans/_probes/adk_hello/`; `probe_target_grammar.py` updated for the new default URL (CR-2).

## Known limits & open findings
| ID | Severity | What | When |
|---|---|---|---|
| L14 | important | free Gemini models are often busy (3.8 Flash: timeout; Flash-Lite: one 503, fine two minutes later) | start of step 8: retry once, then a backup model |
| R1-1 | minor now | an answer cut off at MAX_TOKENS is returned as complete | required before step 10 |
| R1-5 | minor | a crashing tool is reported as "check your network connection" | required before step 10 |
| R1-7 | minor | a synchronous tool blocks the event loop and overruns the timeout | required before step 10 |
| R1-8 | minor | outside the CLI, ADK logs Gemini's error text and a traceback | required before step 10 |
| R1-2 | minor | `build_model(base_url="")` falls back to `GOOGLE_GEMINI_BASE_URL` | start of step 8 |
| R1-3 | minor | `requires-python` says >=3.11 but numpy 2.5.3 needs >=3.12 | start of step 8 |
| R1-4 | minor | `google-genai` is not pinned (checked with 3.12.0) | start of step 8 |
| R1-6, R1-9, R2-1, O5, O7, O8 | nit | see review.md and test-report.md | debt task |
| - | info | the free daily request limit of the lite model is not recorded yet | user checks AI Studio before the demo |

## Next work
1. Step 8, part A: the "start of step 8" items above.
2. Step 8, part B: full manuals, a bigger question set, RRF tie-break, the "I don't know" rule, query-instruction A/B, optional cross-encoder.
3. Steps 9-10: the real agent, with hybrid search as its tool.

## Restore
```
python -m venv .venv ; .venv\Scripts\Activate.ps1 ; pip install -r requirements-dev.txt    # Python 3.12+
python -m pytest -q                       # 3559 passed, 57 deselected
python -I docs/plans/pcheck.py probes     # 79 passed
python -m pytest -q -m gemini             # laptop, needs GEMINI_API_KEY in .env
python -m agent.hello "Which chips do you support?"
```

## Standing rules
`docs/plans/DEV_PIPELINE.md` (§14 MicroAI rules), `docs/plans/LESSONS.md` (L1-L14).
