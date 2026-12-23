# Implementation log: adk-hello (Coder, build 1)

- Steps 1-2: agent/llm.py. Step 3: agent/hello.py. Step 4: URL constant, .env.example, pins, gemini marker, README.
- First test run: 5 failed (ADK marks an empty STOP reply MODEL_RETURNED_NO_CONTENT, which was read as blocked). Now finish_reason is checked first, then error_code.
- Not run: -m gemini and -m qdrant (laptop only). A CLI smoke run with a fake key ended in one 'error:' line, exit 1; the workspace proxy refused the Google host.
- Line counts: 148 agent/llm.py, 84 agent/hello.py.

```
$ python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py
    if is_enterprise_mode_enabled()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
174 passed, 6 warnings in 22.77s
exit 0

$ python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py tests/test_index.py tests/test_smoke.py
    return fn(*args, **kwargs)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1175 passed, 8 warnings in 70.83s (0:01:10)
exit 0

$ python -I docs/plans/pcheck.py probes
PASS docs/plans/_probes/registers/probe_reset_mask_lookup.py: OK: field reset full/none/partial/undefined correct (partial -> null, register keeps value+mask); 5 cluster lookups on base and derived exact
PASS docs/plans/_probes/registers/probe_v13_error_boundaries.py: OK: lookup KeyError (close matches) vs ValueError (malformed, located); chunk errors name the chunk id
PASS docs/plans/_probes/registers/probe_xml_hostile.py: OK: 6 hostile XML files: no file read, no blow-up, only SvdError
Probes OK (76 passed)
exit 0

$ python -I docs/plans/pcheck.py scope docs/plans/2026-12-22-adk-hello
Scope OK (14 allowed paths)
exit 0

$ python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-22-adk-hello
Snapshot OK (83 locked, lock 357b695b32cd)
exit 0

$ python -I docs/plans/pcheck.py constraints docs/plans/2026-12-22-adk-hello
1495 added lines, 0 secret hits, 0 review hits
exit 0

```

## Build 2 (amendment 2, default model)

- DEFAULT_MODEL, the .env.example comment and the README settings row now name gemini-3.5-flash-lite.
- Cause: the plan chose a model without checking that it was usable on the free tier.

```
$ python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py
    if is_enterprise_mode_enabled()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
175 passed, 6 warnings in 41.90s
exit 0

$ python -m pytest -q -p no:cacheprovider tests/test_agent_hello.py tests/test_index.py tests/test_smoke.py
    return fn(*args, **kwargs)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1176 passed, 8 warnings in 103.17s (0:01:43)
exit 0

$ python -I docs/plans/pcheck.py probes
PASS docs/plans/_probes/registers/probe_reset_mask_lookup.py: OK: field reset full/none/partial/undefined correct (partial -> null, register keeps value+mask); 5 cluster lookups on base and derived exact
PASS docs/plans/_probes/registers/probe_v13_error_boundaries.py: OK: lookup KeyError (close matches) vs ValueError (malformed, located); chunk errors name the chunk id
PASS docs/plans/_probes/registers/probe_xml_hostile.py: OK: 6 hostile XML files: no file read, no blow-up, only SvdError
Probes OK (79 passed)
exit 0

$ python -I docs/plans/pcheck.py scope docs/plans/2026-12-22-adk-hello
Scope OK (14 allowed paths)
exit 0

$ python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-22-adk-hello
Snapshot OK (86 locked, lock b8ac7ccc6774)
exit 0

$ python -I docs/plans/pcheck.py constraints docs/plans/2026-12-22-adk-hello
REVIEW  docs/plans/_probes/adk_hello/probe_v_ask_leaves_nothing_behind.py: from agent import hello, llm  # noqa: E402
REVIEW  docs/plans/_probes/adk_hello/probe_v_cli_dotenv_and_restore.py: from agent import hello, llm  # noqa: E402
REVIEW  docs/plans/_probes/adk_hello/probe_v_event_stream_shapes.py: from agent import hello, llm  # noqa: E402
1828 added lines, 0 secret hits, 3 review hits
exit 0

```
