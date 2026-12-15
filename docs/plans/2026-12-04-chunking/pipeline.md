# Pipeline: chunking

- **Request:** Use dev-pipeline4 to build the chunking step (Phase 1, step 4): turn parsed Docling JSON into section-aware, noise-free, token-budgeted chunks (text, tables, registers) with citation metadata, written as JSONL.
- **Mode:** full · **Decision mode:** ask
- **Base:** `0eb5ebc96af9b7b10c263ba606749908058e140e` on branch `main` · clean at start: yes
- **Status:** AWAITING_ACCEPT
- **Rounds:** build 1/3 · fix 2/2 + 1 extra (user-approved)
- **Lock:** `9d0ea8b030f7` (human copy only; the trusted copy is the one in the Orchestrator's context, §3 rule 14)

## Log
| Date | Role | Event | Result | Evidence |
|---|---|---|---|---|
| 2026-12-04 | Orchestrator | Investigation: real Docling output (user's laptop, 2.154.0) for NXP UM p630–650 and ESP TRM p935–960 | ok | plan.md §3 |
| 2026-12-04 | Orchestrator | plan.md written (L1 applied); G1 requested | awaiting go | plan.md |
| 2026-12-04 | User | G1 go (defaults accepted: target 350 / max 512 tokens; breadcrumb format) | go | chat |
| 2026-12-04 | Tester (red) | Baseline full suite on Base | 90 passed, 10 deselected; probes 8/8 pass | evidence/tester/baseline.xml |
| 2026-12-04 | Tester (red) | Attack matrix + tests (tests/test_chunk.py 152 cases, tests/test_chunk_samples.py 12 samples + 2 integration) + 5 chunking probes; pyproject `samples` marker | written | test-report.md §Attack matrix |
| 2026-12-04 | Tester (red) | Red proof 3x (unit, samples, integration) | identical: 152 / 12 / 2 failed, all ImportError `ingest.chunk`; default suite 90 baseline still pass | evidence/tester/red-*-run{1,2,3}.xml, red-default-suite.xml |
| 2026-12-04 | Tester (red) | Red scope check; constraints | Red scope OK exit 0; 0 secret hits | test-report.md §Red |
| 2026-12-04 | Tester (red) | Snapshot lock (19 files incl. DEV_PIPELINE.md) | lock c9a05b2fa806; verify-snapshot OK | test-snapshot.json |
| 2026-12-04 | Tester (red) | CR-1 raised (plan gaps found in samples, non-blocking for Build) | decision pending (user) | pipeline.md §Change requests |
| 2026-12-04 | Tester (red) | Handoff to Build | ready for Coder | test-report.md |
| 2026-12-04 | User | CR-1 decision: fix all five now | amendment 1 written | plan.md §10 |
| 2026-12-04 | Tester (red) | Red, amendment 1 (CR-1): T15-T19 (37 cases), S8x (2), S3 list extended, random probe 2-page cap lifted, merge-matrix probe +4 own-caption cases; red 3x (189 unit / 14 samples / 2 integration, all ImportError); Red scope OK; re-lock --replace (plan.md, 2 tests, 2 probes) | lock d9d8dcbf7205 (supersedes c9a05b2fa806); verify-snapshot OK | test-report.md §Red, amendment 1; evidence/tester/red-a1-* |
| 2026-12-04 | Orchestrator | ESP boilerplate strings in T16/probe accepted as page furniture, not document content (to confirm at G2); Build started | ok | chat |
| 2026-12-04 | Coder | Build attempt 1: ingest/chunk.py (plan §6 steps 1-6, amendment 1 honoured), .gitignore data/chunks/, README Chunking section; handover checks | locked unit 189 passed, samples 14 passed, focused 279 passed, probes 13 passed, scope/verify-snapshot (lock d9d8dcbf7205)/constraints exit 0 (2 review hits = Tester probe tempfile); integration collects 2; no CR | impl-log.md |
| 2026-12-04 | Tester (verify) | Verify attempt 1: anchor check with the expected lock d9d8dcbf7205, then verify-snapshot | ANCHOR OK (19 files); Snapshot OK | test-report.md §Verify, attempt 1 |
| 2026-12-04 | Tester (verify) | Locked tests 3x (unit and samples), focused set, existing probes, integration collect-only | identical 3x: 189 passed / 14 passed; focused 279 passed; probes 13 passed; integration collects 2 (not run) | evidence/tester-verify/verify-*-run{1,2,3}.*, verify-focused.txt, verify-probes.txt |
| 2026-12-04 | Tester (verify) | Adversarial probes: 3 new probes (page citations, random section paths, counter return contract), mutation-checked (5/5 killed), locked with snapshot --add | Probes OK (16 passed); lock f6a318eff2ed (supersedes d9d8dcbf7205); anchor re-run OK (22 files) | docs/plans/_probes/chunking/probe_{page_citations,section_paths_random,counter_return_contract}.py |
| 2026-12-04 | Tester (verify) | Full suite reconciled by test ID against the baseline | 279 passed, 26 deselected; all 90 baseline IDs unchanged; new IDs = exactly the 189 locked unit IDs | evidence/tester-verify/verify-full.xml |
| 2026-12-04 | Tester (verify) | Defects found: V1-1 major (16 UART_INT_CLR_REG fields attributed to UART_INT_ENA_REG on the real ESP sample), V1-2 major (running-header rule silently drops real repeated body text on 3 or more pages), V1-3 minor (numeric table inside a register dropped as a bit grid); CR-2 raised | FAIL | test-report.md §Verify, attempt 1; evidence/tester-verify/repro_v1.py, repro_v1.txt |
| 2026-12-04 | User | CR-2 decision: fix V1-1, V1-2, V1-3 and serialize tables/registers as lists (go) | amendment 2 written | plan.md §10 |
| 2026-12-04 | Tester (red) | Regressions + red, amendment 2 (CR-2): T20-T25 (36 cases) + S9 (3); approved AC6 format updates to T8, T9/T9b, T11b, T16, S2, S5, S8x and probes table_merge_matrix, page_citations (valid charspans), random_invariants (+V1-2 class); red 3x on the current build: unit 39 failed / 186 passed, samples 6 failed / 11 passed (all assertions), 3 probes fail as intended; re-lock --replace | lock 8bafb3bee8db (supersedes f6a318eff2ed); verify-snapshot OK; CR-3 raised | test-report.md §Regressions + red, amendment 2; evidence/tester/red-a2-* |
| 2026-12-04 | User | CR-3 decision: yes (bbox edge rule, one line per field, real merged cells only) | amendment 3 written | plan.md §10 |
| 2026-12-04 | Tester | Plan lock refreshed for amendment 3 (CR-3 approved); no locked test contradicts it (tests assume strict bbox "above": equal coordinates are not above) | lock d28e5ae4c8c4 (supersedes 8bafb3bee8db); verify-snapshot OK | test-report.md §Plan lock refresh, amendment 3 |
| 2026-12-04 | Coder | Fix round 1: V1-1 (multi-page items split by charspan, fragments placed below their page's register heading by bbox), V1-2 (running header only at page edges by bbox, never in register/list; stats dropped_running_headers), V1-3 (strict bit grid), AC6 list serialization (amendments 2-3); README updated | unit 225 passed, samples 17 passed, focused 315 passed, probes 16 passed, scope/verify-snapshot (lock d28e5ae4c8c4)/constraints exit 0 (4 review hits = Tester probe tempfile); integration collects 2; repro_v1.py exits 1 on its pre-amendment [0,0] charspans (invalid input now, fails loudly); no CR | impl-log.md §Fix round 1 |
| 2026-12-04 | Tester (verify) | Verify attempt 2: anchor check with the expected lock d28e5ae4c8c4, then verify-snapshot | ANCHOR OK (22 files); Snapshot OK | test-report.md §Verify, attempt 2 |
| 2026-12-04 | Tester (verify) | Locked tests 3x (unit and samples), focused set, existing probes, integration collect-only | identical 3x: 225 passed / 17 passed; focused 315 passed; probes 16 passed; integration collects 2 (not run) | evidence/tester-verify2/verify2-*-run{1,2,3}.*, verify2-focused.txt, verify2-probes.txt |
| 2026-12-04 | Tester (verify) | Adversarial probes: 3 new probes (fragment geometry, running-header geometry, AC6 list edges), mutation-checked (10/10 killed), locked with snapshot --add | Probes OK (19 passed); lock eedabc581b86 (supersedes d28e5ae4c8c4); anchor re-run OK (25 files) | docs/plans/_probes/chunking/probe_{fragment_geometry,running_header_geometry,ac6_list_edges}.py |
| 2026-12-04 | Tester (verify) | Full suite reconciled by test ID against the baseline | 315 passed, 29 deselected; all 90 baseline IDs unchanged; new IDs = exactly the 225 locked unit IDs | evidence/tester-verify2/verify2-full.xml |
| 2026-12-04 | Tester (verify) | Real samples chunked and every chunk read: fields in the right registers (20 INT_CLR fields in UART_INT_CLR_REG), no furniture, no lost cells or body words, sensible list lines | ok | test-report.md §Verify, attempt 2 |
| 2026-12-04 | Tester (verify) | Defects found: V2-1 minor (register-table serializer drops reserved-row Value/Reset cells and later distinct resets, against AC6 nothing lost), V2-2 minor (running header with unknown bbox position treated as page edge, silently dropped), V2-3 minor (overlapping or out-of-order charspans duplicate text silently); nit V2-4 (mixed coord origins on one page). repro_v1.py's ChunkError on [0,0] charspans is correct per amendment 2 | FAIL | test-report.md §Verify, attempt 2; evidence/tester-verify2/repro_v2.py, repro_v2.txt |
| 2026-12-04 | User | Decision after Verify attempt 2: fix V2-1, V2-2, V2-3 now (fix round 2 of 2) | amendment 4 written | plan.md §10 |
| 2026-12-04 | Tester | Regressions for V2-1..V2-3 (amendment 4): A1 (38 cases), A2 (12), A3 (19) in tests/test_chunk.py; oracle in /tmp passes all 294 unit + 17 samples, 7/7 mutants killed; red 3x on the current build identical: 49 failed / 245 passed (all 225 earlier IDs pass; 20 green controls), samples 17 passed | lock 2ab7256b5b8a (supersedes eedabc581b86); verify-snapshot and anchor OK; CR-4 raised | test-report.md §Regressions for V2-1..V2-3; evidence/tester-verify2/red-a4-* |
| 2026-12-04 | User | CR-4 approved: fixture-only bbox patch to probe_table_merge_matrix.py | approved | chat |
| 2026-12-04 | Tester | CR-4 approved by the user: fixture-only patch applied to probe_table_merge_matrix.py (tables/pictures get a real BOTTOMLEFT bbox; no assertion change); probe passes on the current build and on the amendment-4 oracle; probes 19 passed; re-lock --replace | lock dd6e7d696e4f (supersedes 2ab7256b5b8a); verify-snapshot and anchor OK | evidence/tester-verify2/cr4_probe_table_merge_matrix.patch |
| 2026-12-04 | Coder | Fix round 2: V2-1 (register tables keep reserved Value/Reset cells, every distinct reset listed), V2-2 (unknown bbox is never a page edge), V2-3 (charspans validated in order: in range, pages once and increasing, no overlap, whitespace-only gaps, else ChunkError) | unit 294 passed, samples 17 passed, focused 384 passed, probes 19 passed, scope/verify-snapshot (lock dd6e7d696e4f)/constraints exit 0 (6 review hits = Tester probe tempfile); integration collects 2; repro_v2.py exit 1 only because its V2-3 inputs now raise ChunkError uncaught (required by A3); its V2-1/V2-2 output fixed; no CR | impl-log.md §Fix round 2 |
| 2026-12-04 | Orchestrator | repro_v2.py exit 1 accepted as expected: its V2-3 inputs must raise ChunkError (locked A3/A3c); the V2-3 class is judged by the locked tests, not by this evidence script | ok | impl-log.md Fix round 2 |
| 2026-12-04 | Tester (verify) | Verify attempt 3: anchor check with the expected lock dd6e7d696e4f, then verify-snapshot | ANCHOR OK (25 files); Snapshot OK | test-report.md §Verify, attempt 3; evidence/tester-verify3/anchor.txt |
| 2026-12-04 | Tester (verify) | Locked tests 3x (unit and samples), focused set, existing probes, integration collect-only | identical 3x: 294 passed / 17 passed; focused 384 passed; probes 19 passed; integration collects 2 (not run) | evidence/tester-verify3/verify3-*-run{1,2,3}.*, verify3-focused.txt, verify3-probes.txt |
| 2026-12-04 | Tester (verify) | Adversarial probe on the fix round 2 classes (register-table odd inputs, unknown positions x fragment relocation, real-Docling charspan shapes), mutation-checked (10/10 killed), locked with snapshot --add | Probes OK (20 passed); lock 16a641f47bcb (supersedes dd6e7d696e4f); anchor re-run OK (26 files) | docs/plans/_probes/chunking/probe_fix2_interactions.py |
| 2026-12-04 | Tester (verify) | Full suite reconciled by test ID against the baseline | 384 passed, 29 deselected; all 90 baseline IDs unchanged; new IDs = exactly the 294 locked unit IDs | evidence/tester-verify3/verify3-full.xml, verify3-reconcile.txt |
| 2026-12-04 | Tester (verify) | Real samples re-chunked: byte-identical to Verify attempt 2 (fields in the right registers, no furniture, nothing lost); deterministic across hash seeds | ok, no regression | test-report.md §Verify, attempt 3 |
| 2026-12-04 | Tester (verify) | Defects found: V3-1 minor (register tables ignore real col_span merges: merged text written as a fake Value option and as a reset value; made worse for reserved rows by the V2-1 fix; not in the samples; known-limit candidate), V3-2 nit (NaN bbox top counts as a known page edge; known-limit candidate). Plan risk O-1: an item with two provs on one page plus the next page raises ChunkError for the whole document (as AC3 amendment 4 and locked A3 require) | FAIL (minor only) | test-report.md §Verify, attempt 3; evidence/tester-verify3/repro_v3.py, repro_v3.txt |
| 2026-12-14 | User | Fix-round limit reached; user chose one extra fix round for V3-1, V3-2 and O-1 | amendment 5 written | plan.md §10 |
| 2026-12-14 | Tester | Regressions for V3-1, V3-2, O-1 (amendment 5): A4 (13 cases), A5 (49), A6 (17) in tests/test_chunk.py, A6s (1, real ESP texts/401 and texts/497 shapes) in tests/test_chunk_samples.py; locked A3 duplicate-page-adjacent moved to the valid cases as approved by amendment 5; no probe encodes the old rule; oracle in /tmp/oracle5 passes 373 unit + 18 samples + 20 probes, 7/8 mutants killed (1 equivalent) | written | test-report.md §Regressions for V3-1, V3-2, O-1 |
| 2026-12-14 | Tester | Red 3x on the current build, identical: unit 70 failed / 303 passed (all 293 earlier IDs pass; 10 new green controls), samples 1 failed / 17 passed; other suites 90 passed; probes 20 passed; re-lock --replace (plan.md, tests/test_chunk.py, tests/test_chunk_samples.py) | lock f0c7f03bc6c2 (supersedes 16a641f47bcb); verify-snapshot and anchor OK; CR-5 raised | evidence/tester-verify3/red-a5-* |
| 2026-12-14 | Orchestrator | CR-5: Coder told to use the Tester's recommended reading (a merge covering the Description column is the description); no locked test depends on it; user to confirm at G2 | provisional | pipeline.md CR-5 |
| 2026-12-14 | Coder | Fix round 3 (extra): V3-1 (register tables read each real col_span merge once; CR-5 provisional reading b: a merge covering Description is the description; no double period), V3-2 (non-finite bbox coordinate = unknown position), O-1 (consecutive same-page prov entries form one fragment, union top; page reappearing/decreasing still ChunkError) | unit 373 passed, samples 18 passed, focused 463 passed, probes 20 passed, scope/verify-snapshot (lock f0c7f03bc6c2)/constraints exit 0 (9 review hits = Tester probe tempfile); integration collects 2; repro_v3 exit 0 showing all three fixed; no CR | impl-log.md §Fix round 3 |
| 2026-12-14 | Tester (verify) | Verify attempt 4: anchor check with the expected lock f0c7f03bc6c2, then verify-snapshot | ANCHOR OK (26 files); Snapshot OK | test-report.md §Verify, attempt 4; evidence/tester-verify4/anchor.txt |
| 2026-12-14 | Tester (verify) | Locked tests 3x (unit and samples), focused set, existing probes, integration collect-only | identical 3x: 373 passed / 18 passed; focused 463 passed; probes 20 passed; integration collects 2 (not run) | evidence/tester-verify4/verify4-*-run{1,2,3}.*, verify4-focused.txt, verify4-probes.txt |
| 2026-12-14 | Tester (verify) | Adversarial probe on the fix round 3 classes (register-table merges incl. Bit/Symbol and CR-5 shapes and continuation parts, non-finite boxes x fragment relocation, same-page union in both origins), mutation-checked (9/10 killed, 1 equivalent), locked with snapshot --add | Probes OK (21 passed); lock 9d0ea8b030f7 (supersedes f0c7f03bc6c2); anchor re-run OK (27 files) | docs/plans/_probes/chunking/probe_fix3_interactions.py; evidence/tester-verify4/verify4-mutants.txt |
| 2026-12-14 | Tester (verify) | Full suite reconciled by test ID against the baseline | 463 passed, 30 deselected; all 90 baseline IDs unchanged; new IDs = exactly the 373 locked unit IDs | evidence/tester-verify4/verify4-full.xml, verify4-reconcile.txt |
| 2026-12-14 | Tester (verify) | Real samples re-chunked: byte-identical to Verify attempt 3; no-loss unchanged; deterministic across hash seeds | ok, no regression | test-report.md §Verify, attempt 4 |
| 2026-12-14 | Tester (verify) | Defects found: V4-1 minor (full-row merged cell in a register table becomes a fake "Bits <note>: Reserved." field and captures the next value rows; not in the samples; known-limit candidate), V4-2 nit (single-page multi-prov item positioned by prov[0] only, so a later higher or NaN box is ignored by the running-header edge test; known-limit candidate). O-2 observation for the CR-5 decision at G2 | FAIL (minor only) | test-report.md §Verify, attempt 4; evidence/tester-verify4/repro_v4.py, repro_v4.txt |
| 2026-12-14 | Orchestrator | Verify attempt 4: minor V4-1 and nit V4-2 only, not in samples; no fix rounds left, so they go to Review and G2 as known-limit candidates (user decides at G2) | review started | test-report.md Verify attempt 4 |
| 2026-12-14 | Reviewer | Review round 1: anchor (expected lock 9d0ea8b030f7) OK with 27 files; scope, verify-snapshot and constraints exit 0 (12 review hits, all tempfile use in probes); probes 21 passed; locked tests identical 3x (373 unit / 18 samples passed); focused 463 passed; full suite 463 passed, 30 deselected; integration collects 2 (not run); real samples read; V4-1 and V4-2 confirmed; new findings R1-1 and R1-2 (minor) and R1-3 to R1-7 (nits) | APPROVE (no blocker or major); real-tokenizer integration test must run on the laptop before G2 | review.md; evidence/reviewer/repro_r1.py, repro_r1.txt |

## Change requests

- **CR-1 (Tester red, 2026-12-04): chunking cases the plan does not cover, found in the samples and a random probe.**
  - **What is needed:** a decision on each item below. Items (a), (c), (d) and (e) need an AC2–AC4 amendment.
    - **(a) Register heading repeated on ≥3 pages gets dropped.** The running-header rule (≥3 distinct pages; only numbered headings exempt) deletes it, and its fields silently attach to the previous register.
      - Repro: a synthetic register `Register 1.2. ACME1X1_REG (0x0004)` continued over p1–p4 → its fields land in `ACME1X0_REG`.
      - Not in the samples (every repeat there spans 2 pages), but likely in the full 1531-page TRM.
    - **(b) ESP noise missing from the AC2 list.**
      - `Cont'd on next page` text items that are children of tables (p938, p939, p940).
      - Footer strings merged into body text: `Submit Documentation Feedback` (2 items, one prefixed to a field description) and `Espressif Systems ESP32-S3 TRM (Version 1.8)` (1 item).
    - **(c) p958 bit grid escapes the rule.** `tables/10` (2×7, under `Register 26.11. UART_FLOW_CONF_REG (0x0034)`) has a picture between it and the heading, and 6 of 7 row-0 cells have `column_header: true`. The plan's rule ("no column header, … directly after a register heading") won't drop it, so it becomes a noise table chunk.
    - **(d) Register headings that are picture captions.** Examples: `Register 26.7. UART_CLKDIV_REG (0x0014)` and `26.8 UART_RX_FILT_REG` (p955), 26.1/26.2 (p947), 26.13/26.14 (p959). The plan doesn't say whether these open a register. If they don't, `UART_CLKDIV`/`UART_GLITCH_FILT` fields attach to `UART_INT_CLR_REG`.
    - **(e) Literal AC4 can merge two distinct tables.** "same header and no heading in between" would also merge a table whose next neighbour has its own new, non-continuation caption (`Table 8. …`).
    - **(f) Information only:** NXP Table 629 continues to p642 (plan §3 says p641). S2 asserts p640–642.
  - **Why:** each case silently misattributes or leaks content into embedded chunks (fail-loudly rule, AC2/AC4 intent).
  - **Evidence:** `test-report.md` §Attack matrix (sample ground truth); reproduction for (a) in `probe_random_invariants.py`, which caps registers at 2 pages pending this CR.
  - **Proposed plan change:**
    - (a) exempt `Register N.M. NAME (ADDR)` headings (and table captions) from the running-header rule;
    - (b) add these strings to the marker/noise regex list and to S3;
    - (c) define a bit grid as "row 0 all bit numbers and row 1 reset values, inside a register block", whatever the header flags or an intervening picture;
    - (d) a register heading opens a register whatever its label (`section_header`, `caption`, picture caption);
    - (e) merge on same header only when the second part has no caption.
    - Then a Tester adds locked tests for the accepted items via `snapshot --replace` and lifts the 2-page cap in the random probe.
  - **Resume at phase:** 2 (Tester adds tests), then 3. Build may start now: no locked test depends on these answers.
  - **Decision:** approved by the user (2026-12-04): apply the fixture-only patch and re-lock.
  - **Plan error?** yes: (a), (c) and (d) are missed cases in plan §3/AC2/AC3.

- **CR-2 (Tester verify, 2026-12-04): two plan gaps behind Verify findings V1-1 and V1-2, plus a tightening for V1-3.**
  - **What is needed:** a user decision on each item.
    - **V1-1 (major).** AC1 builds chunks from body reading order. On the real ESP sample, Docling merged a p953 footer with p954 field text into one item and placed it before the p954 register heading. As a result, 16 `UART_INT_CLR_REG` fields are emitted as `UART_INT_ENA_REG` (0x000C), which breaks AC4.
      - Proposal: amend AC3/AC4 to use `prov[].bbox`. A field fragment on a page that holds a register heading, and that lies below that heading, belongs to that register.
      - Then add a locked class test (synthetic multi-page item before a later register heading) and tighten S8x so that field names match the bit-diagram ground truth.
    - **V1-2 (major, full documents).** AC2/T4 "any label on ≥3 pages" also deletes legitimately repeated body text, for example the split field parts `(R/W)`, `0: Not add` and `1: Add`, or repeated procedure steps. The deletion is silent.
      - Proposal: amend AC2/T4 so that a running-header candidate must be the first or last body element on each of its pages (and/or appear on a large share of the pages), and never sits inside a register block or list.
      - Add a `dropped_running_headers` count to the stats.
      - Add a class test showing that such repeated body text is kept while the NXP `Chapter 34:` / `UM11126` headers are still dropped.
    - **V1-3 (minor).** Tighten the CR-1c bit-grid definition: row 0 must be bit positions 0–63 in descending order, and the last row reset values or `Reset`, so that numeric data tables inside a register block are kept.
  - **Decision:** user chose to fix all three and add list serialization of tables/registers (2026-12-04). Recorded as plan amendment 2.
  - **Why:** wrong register metadata in retrieval results (V1-1), and silent loss of real content against §3 rule 12 and AC2's "running headers" intent (V1-2).
  - **Evidence:**
    - `test-report.md` §Verify, attempt 1
    - repro `evidence/tester-verify/repro_v1.py` (exit 1, output in `repro_v1.txt`)
  - **Resume at phase:** 2 (Tester locks class regressions with `--replace` after the decision), then 3.
  - **Decision:** pending (user).
  - **Plan error?** yes: V1-1 is an AC1/AC4 conflict on real data; V1-2 is an under-specified AC2 heuristic (plan §9 risk 1, mitigation insufficient).

- **CR-3 (Tester red, 2026-12-04): the amendment 2 running-header rule contradicts AC2's own example and locked S4.**
  - **What is needed:** reword AC2 (V1-2) so that the NXP running headers are still dropped.
  - **Why:**
    - As written, a candidate must be "the **first or last body element of that page** (reading order)". In the NXP sample, `Chapter 34: …USARTs` (19 pages) meets that on only 12 pages. On p632, 633, 636, 637, 638, 639 and 643 it comes after the page's numbered section heading (e.g. `34.6 Register description`) or after `UM11126`.
    - A literal implementation therefore keeps it on every page (the rule needs all its pages). That breaks AC2's own example ("e.g. NXP `Chapter 34: …USARTs`, `UM11126`"), locked S4 (no path element or chunk text with `Chapter 34:`), and S9 (`dropped_running_headers == 22`).
  - **Evidence:** `test-report.md` §Regressions + red, amendment 2, "Ground truth" (per-page reading-order positions and bbox tops).
    - By bbox, `Chapter 34:` is the topmost body element on 16 pages.
    - On the other 3 (632, 637, 650) the only element above it is `UM11126`, itself a running-header candidate.
  - **Proposed plan change (AC2):** "on every page where it appears, no body element **other than another running-header candidate** lies above it, or none lies below it, by `prov.bbox`". In other words, page edge by geometry, with stacked headers allowed. Ties at equal coordinates count as not above.
    - My throwaway oracle implements exactly this, and it passes T21, S4 and S9.
    - The locked T21 cases are geometry-consistent, so they hold under this wording.
  - **Resume at phase:** 3 (Build). No locked test changes are needed; only the AC2 wording and the Coder's design note.
  - **Decision:** user approved the rewording and both clarifications (2026-12-04). Recorded as plan amendment 3.
  - **Plan error?** yes: amendment 2 wording.
  - **Also for the user (questions, nothing locked):**
    - (b) Should Docling items that hold several ESP fields (e.g. 16 `*_INT_CLR` fields in one item) be split into one AC6 line per field? This is not required now.
    - (c) AC6's "merged cell written once": does it mean a Docling cell with `col_span` > 1 (the tests use real spans), or any equal adjacent values?

- **CR-4 (Tester, 2026-12-04): locked probe `probe_table_merge_matrix.py` contradicts amendment 4 (V2-2) through its fixture.**
  - **What is needed:** approval to give that probe's synthetic tables and pictures a real bbox. The patch is fixture-only and changes no assertion: two lines change `"bbox": {}` to a BOTTOMLEFT bbox.
  - **Why:**
    - Under amendment 4, an item compared with an unknown position is never at the page edge. In the probe's 6 `running` cases (running header between two table parts, 3 orderings × 2 budgets), the tables on the header's pages have `{}` bboxes.
    - A correct fix therefore keeps the header. The header then sits between the parts and blocks the merge, so the probe reports "2 tables, expected 1".
  - **Evidence:**
    - The amendment-4 oracle (`/tmp/oracle4`) passes all 294 unit + 17 sample tests but fails this probe 6/44.
    - The patched probe passes on the oracle and on the current build.
    - Patch: `evidence/tester-verify2/cr4_probe_table_merge_matrix.patch`.
    - No other locked test or probe conflicts: the oracle passes all the others.
  - **Proposed change:** apply the patch, then `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/_probes/chunking/probe_table_merge_matrix.py --replace` (a Tester runs it and reports the new lock).
  - **Resume at phase:** 3 (Build) once decided. Until then, a correct V2-2 fix fails this probe.
  - **Decision:** approved by the user (2026-12-04); patch applied and re-locked (lock dd6e7d696e4f).
  - **Plan error?** No. The amendment is consistent; the probe fixture predates it.

- **CR-5 (Tester, 2026-12-14): amendment 5 V3-1 is ambiguous for a merged cell that starts in the Value column.**
  - **What is needed:** a decision on one sentence of AC6 (amendment 5).
    - "read once, in its first column" makes a Value+Description merge (common in NXP reserved rows: `31:8 | - | <text over Value+Description> | NA`) a value option: `- Bits 31:8 (reset NA): Reserved. Value Reserved, write zero..`
    - "so merged text never appears as a value or reset" says it must not be one.
  - **Options:**
    - (a) literal: the text is a `Value` option.
    - (b) a merge that covers the Description column is read as the description.
  - **Recommendation:** (b), which matches the stated aim and gives `- Bits 31:8 (reset NA): Reserved, write zero.`. The Coder should also avoid a double period when a value already ends with one.
  - **Why:** the Coder needs one rule. The locked A4 tests assert only what holds under both readings for these cases (text exactly once, never as a reset, never `Value X: X`), so they don't block either choice. The chosen reading can be tightened later with a `--replace`.
  - **Evidence:** `test-report.md` §Regressions for V3-1, V3-2, O-1 (oracle output under the literal rule).
  - **Resume at phase:** 3 (Build). No locked test change is needed for either option.
  - **Decision:** pending (user/Orchestrator).
  - **Plan error?** yes: an ambiguous amendment 5 wording.
