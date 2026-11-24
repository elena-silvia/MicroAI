# Pipeline: pdf-parsing

- **Request:** Use dev-pipeline4 to build the PDF parsing step (Phase 1, step 3): Docling-based parser with checksum gate, metadata wrapper, summary, CLI, and a ground-truth test set on real pages of both chips.
- **Mode:** full · **Decision mode:** ask
- **Base:** `8a6787546b0b29809fcf577349b788d3db267165` on branch `main` · clean at start: yes
- **Status:** DONE
- **Rounds:** build 1/3 · fix 1/2
- **Lock:** `18f1f66b41f8` (human copy only; the trusted copy is the one in the Orchestrator's context, §3 rule 14)

## Log
| Date | Role | Event | Result | Evidence |
|---|---|---|---|---|
| 2026-11-24 | Orchestrator | Pipeline set up (DEV_PIPELINE.md, pcheck.py, LESSONS.md) | ok | docs/plans/ |
| 2026-11-24 | Orchestrator | Investigation: Docling API from source, ground-truth pages from all 6 PDFs | ok | plan.md §3 |
| 2026-11-24 | Orchestrator | plan.md written; G1 requested | awaiting go | plan.md |
| 2026-11-24 | User | G1 go (baseline commit approved, 10 ground-truth checks) | go | chat |
| 2026-11-24 | Orchestrator | Baseline commit made; Base recorded | ok | git log |
| 2026-11-24 | Tester | Red: baseline 13 passed; attack matrix; 55 unit cases + G1–G10 + 3 probes; red 3× (54 failed ImportError, 1 green control M9); integration 10 failed ImportError; scope exit 0; locked 9 files, lock 5e11acd01ede | red ok | test-report.md, evidence/tester/ |
| 2026-11-24 | Coder | Build: ingest/parse.py, requirements-dev.txt, README; 55 unit cases green, focused 68 passed, probes 3, scope/verify-snapshot/constraints exit 0, integration collects 10 | build ok | impl-log.md, evidence/coder/ |
| 2026-11-24 | Coder | Fix round 1 (V1-1): strict page tuple (2 real ints, no coercion), registry pages must be int; 77 passed, focused 90 passed, probes 7, scope/verify-snapshot/constraints exit 0 | fix ok | impl-log.md, evidence/coder/fix1-checks.txt |
| 2026-11-24 | Tester (verify) | Verify, attempt 1: anchor OK on 5e11acd01ede; verify-snapshot OK; locked tests 3x 55 passed, identical; focused 68 passed; integration collects 10; probes 3 then 6 passed; 3 new probes locked with --add, new lock 4e275f79235f; full suite 68 passed, 10 deselected, baseline 13 IDs unchanged plus 55 new; defect V1-1 (minor, direct API: malformed pages tuples coerced instead of ValueError) | FAIL | test-report.md (Verify, attempt 1), evidence/tester-verify/ |
| 2026-11-24 | Tester (verify) | Regressions for V1-1 (Orchestrator request, §7.6): plan amendment 1 adds tests/test_parse_regressions.py (A1) to §5; new probe probe_page_tuple_strict.py; red 3x: unit 12 failed (expected reasons) and 10 green controls, probe exit 1 each run; re-locked with --replace (plan.md, test file, probe), new lock caaa6d44f203; ingest/parse.py untouched | red ok | test-report.md (Regressions for V1-1), evidence/tester-verify/regress-* |
| 2026-11-24 | Tester (verify) | Verify, attempt 2: anchor OK on caaa6d44f203 (14 files); verify-snapshot OK; locked tests 3x 77 passed, identical; focused 90 passed; integration collects 10; probes 7 then 8 passed; new probe probe_page_valid_paths_after_strict.py (5/5 mutations killed) locked with --add, new lock 18f1f66b41f8; full suite 90 passed, 10 deselected, 13 baseline IDs unchanged plus 77 new; no defects | PASS | test-report.md (Verify, attempt 2), evidence/tester-verify2/ |
| 2026-11-24 | Reviewer | Review round 1: anchor OK on 18f1f66b41f8 (15 files); scope, verify-snapshot, constraints (12 tempfile hits in probes, reviewed) and probes (8) exit 0; locked tests 3x 77 passed; focused 68 passed; full suite 90 passed, 10 deselected; integration collects 10; G1-G10 pages confirmed against the real PDFs with pdftotext. Findings: 3 minor (R1-1 a real Docling ConversionError is not turned into ParseError and escapes the CLI; R1-2 G1 can pass from an overview row; R1-3 README "installed later" is out of date) and 3 nit | APPROVE | review.md (Round 1) |
| 2026-11-24 | User | Laptop run: default suite 90 passed, 10 deselected; integration G1–G10 10/10 passed (incl. G9 minus sign) | ok | chat |
| 2026-11-24 | User | G2 accept: step accepted with known limits R1-1..R1-3 + nits; CR-1 confirmed; L1 approved | accepted | chat |
| 2026-11-24 | Orchestrator | L1 appended to LESSONS.md; status DONE; local commit | ok | git log |

## Change requests
- CR-1 · plan amendment 1: add `tests/test_parse_regressions.py` (Tester) for the V1-1 class regression · why: Verify attempt 1 defect V1-1 (AC3) · evidence: test-report.md Verify attempt 1 and Regressions for V1-1 · proposed plan change: plan.md §5 row and §10 · resume at phase 3 (Coder fix) · decision: confirmed by the user at G2 (2026-11-24) · plan error? no
