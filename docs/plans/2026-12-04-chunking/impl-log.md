# Implementation log: chunking (Phase 1, step 4)

Coder, 2026-12-04. Base `0eb5ebc96af9b7b10c263ba606749908058e140e`. Expected lock `d9d8dcbf7205`.
Inputs read from disk: DEV_PIPELINE.md §3, §6, §9, §13, §14; LESSONS.md (L1); plan.md in full (incl. §3 Lessons applied, §10 amendment 1 / CR-1 a–f); test-report.md; pipeline.md; tests/test_chunk.py; tests/test_chunk_samples.py; the 5 probes in `docs/plans/_probes/chunking/`.
Sample structure was studied with throwaway dump scripts in `/tmp/cx` (outside the repo, not delivered).
All commands are run from the repo root (`/home/claude/microai`), Python 3.13.18. `tokenizers` is not installed here.

## Build attempt 1

Design (`ingest/chunk.py`, pure JSON, no Docling import; `tokenizers` imported only inside `load_token_counter`):
- **Linearize:** iterative depth-first walk over `body`. Strict `$ref` grammar `#/(texts|tables|pictures|groups)/<n>`. Dangling, negative or forged refs, double references, missing `prov`/`text`/`data` all raise `ChunkError`. Skipped: the furniture layer (whole subtree), `page_header`/`page_footer` labels and picture children. Table captions are resolved from `captions[]` and not emitted again as table children.
- **Denoise:**
  - Noise regexes are removed anywhere in text, captions and cells: the 2 continuation markers plus the 4 ESP strings (CR-1b). The ESP version string matches as `ESP32… TRM (Version …)`.
  - Caption continuation suffixes are stripped and flagged.
  - Running header: the same cleaned text on ≥3 distinct pages, any label, picture captions included. Numbered headings, `Register N.M. NAME (ADDR)` and `Table|Figure|Fig N` captions are exempt (CR-1a).
  - Captionless pictures are dropped.
- **Structure:**
  - The section stack is rebuilt from heading numbers (pop until the top is a proper number prefix). A non-numbered heading is a leaf under the numbered path, replaced by the next heading.
  - A register heading with any label (section_header, caption, text, picture caption; CR-1d) opens a register. A repeat of the open register's name and address is merged. The block ends at the next heading.
  - Inside a register block, a bit grid is dropped (CR-1c): row 0 all bit numbers, last row digits/`Reset`, whatever the header flags.
  - A `Table N.` heading or free caption becomes the caption of the next captionless table.
  - Table merge (CR-1e): a continuation caption (suffix stripped, or the identical caption) with the same table number on the same or next page is merged. Otherwise a captionless table is merged only when it has the same header, comes directly after the previous table (only noise between) and starts on the next page. A table with its own new caption is never merged.
- **Assemble/emit:**
  - Text paragraphs are greedily packed while `count(embed_text) ≤ target`. A paragraph whose own chunk would exceed `max` is split into sentences.
  - Tables are split into row groups ≤ `max`, with the caption and header rows repeated in every piece. Registers are split by field ≤ `max`, with the heading repeated in every piece.
  - A single unit over `max` is emitted alone with `oversize=True`.
  - `n_tokens` is the counter's value on the final `embed_text` (the counter must return an exact non-negative int, else `ValueError`). `chunk_id = f"{doc_id}-{seq:05d}"` from 0.
- **L1:** `max_tokens`/`target_tokens` must be exact `int` ≥ 1 with target ≤ max; `count_tokens` must be callable; `wrapper` must be a `dict`; `heading`/`model_name` must be `str`; `parsed_path`/`out_dir` must be `str`/`Path`. A violation raises `ValueError`, and nothing is coerced. `chunk_file` validates every argument before it reads, creates or writes anything.
- **Atomic write:** the whole chunk list is computed first, then written to `<stem>.jsonl.tmp` + `os.replace`, and the temp file is unlinked in `finally`.

| Step | Files | Verify command | Exit | Result |
|---|---|---|---|---|
| 1 Constants, ChunkError, Chunk, section_level, L1 | ingest/chunk.py | `python -m pytest tests/test_chunk.py -p no:cacheprovider -q -k "level or chunk_dataclass or validate"` | 0 | `25 passed, 164 deselected in 0.16s` |
| 2 Linearize | ingest/chunk.py | `python -m pytest tests/test_chunk.py -p no:cacheprovider -q -k "linear"` | 5 | `189 deselected in 0.03s`: no locked test name contains "linear" (see Deviations). Linearize is covered by T1c/T3/M2/M4/T13-malformed in the full-file run below |
| 3 Denoise | ingest/chunk.py | `... -k "noise"` | 0 | `5 passed, 184 deselected in 0.07s` |
| 4 Structure | ingest/chunk.py | `... -k "section or register or continued"` | 0 | `51 passed, 138 deselected in 0.12s` |
| 5 Assemble and emit | ingest/chunk.py | `... -k "pack or split or budget or emit"` | 0 | `10 passed, 179 deselected in 0.06s` |
| 6 chunk_file, load_token_counter, main | ingest/chunk.py | `... -k "file or cli or counter"` | 0 | `28 passed, 161 deselected in 0.11s` |
| 1–6 whole locked unit file | ingest/chunk.py | `python -m pytest tests/test_chunk.py -p no:cacheprovider -q` | 0 | `189 passed in 0.23s` |
| 7 .gitignore (`data/chunks/`), README "Chunking" section | .gitignore, README.md | `python -m pytest -m samples -p no:cacheprovider -q` | 0 | `14 passed, 291 deselected in 0.86s` |
| 7 (default suite) | — | `python -m pytest -p no:cacheprovider -q` | 0 | `279 passed, 26 deselected in 2.62s` (90 baseline + 189 new; 26 deselected = samples + integration) |

No fix rounds and no failing intermediate runs: every locked test and probe passed on the first complete build.

## Causes

None (build attempt 1, no fix round).

## Handover checks

| Check | Command | Exit | Output (tail) |
|---|---|---|---|
| locked unit | `python -m pytest tests/test_chunk.py -p no:cacheprovider` (`-q`) | 0 | `189 passed in 0.29s` |
| locked samples | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider` (`-q`) | 0 | `14 passed, 2 deselected in 0.21s` |
| focused regression | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider` (`-q`) | 0 | `279 passed in 2.22s` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | 5 chunking PASS (`import_light`; `l1_type_matrix` 118 cases; `malformed_documents` 39; `random_invariants` 80 docs + large doc 5346 items 0.15s; `table_merge_matrix` 22 permutations x 2 budgets) + 8 parsing PASS → `Probes OK (13 passed)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking` | 0 | `Scope OK (6 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (19 locked, lock d9d8dcbf7205)` (matches the expected lock) |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-04-chunking` | 0 | `3527 added lines, 0 secret hits, 2 review hits` |
| integration collects | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `test_l1_real_tokenizer_budget[nxp]`, `[esp]` → `2/16 tests collected (14 deselected) in 0.01s` (not run: laptop only) |
| package | — | — | none required for this step (delivery zip is the Orchestrator's, §14.6) |

**Constraints review hits (both reviewed, both acceptable):**
- `REVIEW docs/plans/_probes/chunking/probe_l1_type_matrix.py: import tempfile`
- `REVIEW docs/plans/_probes/chunking/probe_l1_type_matrix.py: with tempfile.TemporaryDirectory() as td:`

Both are the Tester's existing probe lines (temp dir for chunk_file/CLI output), already listed in test-report.md. There are no hits in `ingest/chunk.py`: it has no `open(..., "w")`, no `tempfile`, no bare `except` and no `noqa`. The atomic write uses `Path.write_text` + `os.replace`.

`git status --short` at handover:
```
 M .gitignore
 M README.md
 M pyproject.toml          (Tester, Red)
?? docs/plans/2026-12-04-chunking/
?? docs/plans/_probes/chunking/   (Tester)
?? ingest/chunk.py
?? tests/test_chunk.py            (Tester)
?? tests/test_chunk_samples.py    (Tester)
```
No `data/chunks/` was created (the tests write to tmp dirs).

## Sample sanity report

The CLI always uses the real tokenizer, which is not available here, so these stats come from `chunk_document` with `count = len(text)//4 + 1` and the default budgets (max 512 / target 350). Script: `/tmp/cx/stats.py`, outside the repo, run with `python -I`.

```
lpc55s6x-um__p630-650.json: chunks=57 text=31 table=26 register=0 max=512 mean=235.2 oversize=0 tables=17 registers=0 largest=lpc55s6x-um-00031/table
esp32s3-trm__p935-960.json: chunks=46 text=19 table=6 register=21 max=512 mean=213.0 oversize=0 tables=4 registers=17 largest=esp32s3-trm-00036/register
```

Spot checks on the printed chunks:
- NXP Table 628: 2 pieces, p639–640.
- NXP Table 629: 4 pieces, p640–642, CFG/0x000.
- NXP Table 626: p636–637.
- ESP Table 26.5-1: p938–940.
- ESP: all 17 registers present with the right addresses; UART_CONF0_REG is 2 pieces, p956–957.
- ESP: the bit grids on p956/p958 are absent.

The real-tokenizer numbers (L1, AC5 "no chunk over 512") are for the laptop: `python -m pytest -m integration tests/test_chunk_samples.py`.

## Deviations

| What | Why | CR |
|---|---|---|
| Plan §6 step 2 verify `-k linear` selects 0 tests (pytest exit 5) | No locked test name contains "linear". The step's behaviour is asserted by T1c (reading order), T3 (furniture/picture children), M2, M4 (nested groups) and T13 malformed (refs/prov), all green in the full-file run. Not a test defect, so no CR | none |

Interpretations where the plan leaves room (the tests and probes pass with them; flagged for Review):
1. An **identical** caption on the next page (not new, no suffix) counts as a continuation. NXP Table 624 is on p630–631 with the same caption. Its two parts' header rows differ, so part 2's header row is kept as a data row.
2. **Continuation caption:** the merge needs the same table number and the same or next page. Paragraphs between the two parts are allowed, a heading is not.
3. **Captionless merge:** needs the same header, the next page, and only noise between the two parts (stricter than "no heading between": a paragraph between also blocks it).
4. Bit grids are dropped only inside a register block, as AC2 says. Outside one, a numeric table is kept (M9).
5. **Sections:**
   - A non-numbered, non-register, non-`Table N.` heading becomes a leaf section under the current numbered path.
   - The register heading itself is not added to `section_path`. It is the first line of every register piece instead.
6. A table inside an open register block, other than a bit grid, is its own `table` chunk. The register stays open, and its chunks come first in emission order.
7. `table_id = f"{doc_id}-table-{index:04d}"`, where `index` is the first part's `tables[]` index.
8. `load_token_counter` calls `no_truncation()` and `no_padding()`, so an over-long chunk can't be hidden by a count capped at 512. A missing `tokenizers` raises `ChunkError` with an install hint.

## Noticed, not changed

- **NXP slice residue:** `Chapter 33: … I 2 C-bus Interfaces` (picture caption p630 + free caption p631), `Rev. 1.8 - 24 October 2019` and `User manual` (p632) stay as text. Each appears on fewer than 3 pages inside this 21-page slice, so the ≥3-page rule rightly keeps them. On full documents they repeat per chapter and are dropped. Worth checking in the full-document report before step 6 (plan §9 risk 2).
- **Full-document risk:** the running-header rule (plan AC2, any label) would also drop short generic body items repeated on ≥3 pages, such as a standalone `(R/W)` or `0: Not add` (seen twice on ESP p960). In a full TRM these might hit 3 pages and be lost. A possible later refinement is to limit candidates to heading/caption labels or a length/position test. Out of scope: the plan text and T4 require "any label".
- `README.md` line 7 still says "Status: step 1 of Phase 1". Left alone: only the Chunking section is in scope.

## Fix round 1 (V1-1, V1-2, V1-3; AC6 new scope from amendment 2)

Coder, 2026-12-04.
- **Inputs re-read:** DEV_PIPELINE §6; plan.md in full, including §10 amendments 2 and 3 and new AC6; test-report.md "Verify, attempt 1", "Regressions + red, amendment 2" and "Plan lock refresh, amendment 3"; `evidence/tester-verify/repro_v1.py`; the re-locked tests and probes.
- **Expected lock:** `d28e5ae4c8c4`, matching the Tester's last report.
- **Files changed:** `ingest/chunk.py` and `README.md` (list format, running-header rule, stats key). Nothing else.

| ID | Change in `ingest/chunk.py` | Verify | Exit | Result |
|---|---|---|---|---|
| V1-1 | Split multi-page items into page fragments. Each fragment keeps its page and bbox top. Then `_relocate_fragments` (see below) | `python -m pytest tests/test_chunk.py -p no:cacheprovider -q -k t20` and S9 | 0 | in the full runs below: T20 ×6 and S9 esp pass |
| V1-2 | `_running_headers` (page-edge rule, see below) and the `dropped_running_headers` stats key | T21 ×6, T4, T8/T19 running, T10b, S4, S9 nxp | 0 | in the full runs below |
| V1-3 | `_is_bit_grid` tightened (see below) | T22 ×14, T17 ×5, S8x | 0 | in the full runs below |
| AC6 | Tables and registers written as list lines (see below) | T23/T23b, T24 ×3/T24b/T24c, T25/T25b, changed T8/T9/T9b/T11b/T16, S2/S5/S8x/S9 | 0 | in the full runs below |

**V1-1 details**
- An item whose `prov` spans several distinct pages becomes one element per page, cut by `prov[].charspan` (end exclusive).
- Charspans index Docling's `orig`. In the samples, `text` = `orig` minus a leading list marker (`· `, `- `, `1. `; 126 items), so spans are shifted by that prefix.
- A span that doesn't fit, or non-whitespace text that no span covers, raises `ChunkError`.
- Items whose several provs are all on one page (ESP texts/401) are not split.
- `_relocate_fragments`: a fragment lying strictly below a register heading on its page (by bbox height: BOTTOMLEFT `t`, TOPLEFT `-t`) is moved right after the closest heading above it. It also moves past the following same-page elements that lie above it. Equal or unknown positions never move anything.
- Furniture strings inside a fragment are removed by the existing noise pass.

**V1-2 details**
- A candidate is text on ≥3 distinct pages that is not exempt (CR-1a).
- It is dropped only if two conditions hold:
  - Every occurrence is at the top or bottom edge of its page by bbox: no non-candidate element strictly above it, or none strictly below it. Equal or unknown coordinates are neither above nor below, as the Tester noted. Other candidates don't count, so stacked headers all qualify.
  - No occurrence is inside a register block (`_in_register_mask`) or a list group (tracked in linearize from the group label).
- `chunk_file` stats gain `dropped_running_headers` (an int). This uses the internal `_chunk()`, which returns the chunks plus the drop count; `chunk_document` still returns only the chunk list.

**V1-3 details:** row 0 must be bit positions (each 0–63, at least two numbers) that never increase across the columns, with cells split on spaces. The last row must be reset digits and/or `Reset`.

**AC6 details**
- **Generic table:** `- <Header>: <value>; …`.
  - Header names come from the column's distinct header-row texts.
  - Empty cells are omitted.
  - A grid column that repeats a real merged cell (`col_span` > 1, column right of `start_col_offset_idx`) is skipped.
  - A merged cell spanning the whole row is written alone, as `- <value>`.
- **Register table:** chosen when the header has `Bit`/`Bits` and `Symbol`/`Name` columns (case-insensitive full match).
  - Rows are grouped by bit, and by symbol when both are present; an empty merged symbol continues the field.
  - Line format: `- Bit(s) <b>, <SYM> (reset <r>): <desc>. Value <v>: <text>. …`, with `Bits` when `<b>` contains `:`.
  - Reserved rows (symbol `-`/empty/`Reserved`): `- Bit(s) <b>: Reserved. …`.
  - Extra columns are kept on the field's line as `<Header>: <value>.`.
- **ESP field list:**
  - Each register item is cut at field-name boundaries: a name at the start, or right after an access type `(R/W)`, `(RO)`, `(WO)`, `(WT)`, `(R/W/SS/SC)` and so on.
  - Text that starts no field continues the previous field. This folds p960 `0: Not add` / `1: Add` / `(R/W)` into their field.
  - Line format: `- NAME (ACCESS): description`, taking the access from the last trailing access type, else `- NAME: description`.
- **Pieces:** caption (tables) or heading (registers) on line 1 of every piece. A line is never split.

### Causes

- **V1-1. Cause:** the plan (AC1) and the code took Docling's body reading order as the only source of placement. A Docling item can span pages, because Docling merges a page footer with the next page's text. Its order then reflects only its first page, so the code never consulted the per-page `prov` (charspan/bbox).
  - **Where else this class occurs:** any multi-page text, not only register fields. All multi-page texts are now split, so text-chunk page citations are per fragment too (`probe_page_citations` checks this). Tables and pictures with multi-page prov keep the lo–hi span.
  - **Not covered:** single-page items out of reading order are not relocated, because the plan scopes the rule to multi-page fragments.
- **V1-2. Cause:** the plan's AC2/T4 rule ("same text on ≥3 pages, any label") had no notion of where a running header sits, so any repeated phrase qualified. The code implemented it literally, and silently.
  - **Where else this class occurs:** picture captions and free captions are subject to the same page-edge test. Register-block and list content is never a candidate. The count is now reported, not silent.
- **V1-3. Cause:** the CR-1c definition ("row 0 all bit numbers, last row reset values") accepted any digits, so the predicate matched every all-numeric table. Order and the 0–63 range were not required.
  - **Where else this class occurs:** `_is_bit_grid` is the only table-dropping predicate. Outside register blocks no table is ever dropped (M9).
- **AC6:** new scope from amendment 2 (plus the amendment 3 refinements), not a defect fix.

### Handover checks (fix round 1)

| Check | Command | Exit | Output (tail) |
|---|---|---|---|
| locked unit | `python -m pytest tests/test_chunk.py -p no:cacheprovider` (`-q`) | 0 | `225 passed in 0.34s` |
| locked samples | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider` (`-q`) | 0 | `17 passed, 2 deselected in 0.29s` |
| focused regression | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider` (`-q`) | 0 | `315 passed in 2.99s` |
| default suite | `python -m pytest -p no:cacheprovider -q` | 0 | `315 passed, 29 deselected in 2.36s` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | 16 PASS, including `counter_return_contract` (7 bad counters), `page_citations` (60 docs × 2), `random_invariants` (80 docs + large doc of 5632 items, 0.18s), `section_paths_random` (80 × 2) and `table_merge_matrix` (22 × 2) → `Probes OK (16 passed)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking` | 0 | `Scope OK (6 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (22 locked, lock d28e5ae4c8c4)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-04-chunking` | 0 | `4908 added lines, 0 secret hits, 4 review hits`: `import tempfile` / `tempfile.TemporaryDirectory()` in the Tester probes `probe_counter_return_contract.py` and `probe_l1_type_matrix.py`; none in Coder files |
| integration collects | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/19 tests collected (17 deselected) in 0.01s` (`test_l1_real_tokenizer_budget[nxp]`, `[esp]`; laptop only) |
| Tester repro (info) | `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify/repro_v1.py` | 1 | `ChunkError: #/texts/5: multi-page item text not covered by its charspans` |

About the repro exit:
- Its synthetic V1-1 item (written before amendment 2) gives both provs the placeholder charspan `[0, 0]`. Amendment 2 splits by charspan, so that is now invalid input, and the chunker fails loudly instead of guessing.
- The Tester replaced the same placeholders in `probe_page_citations` for this reason (test-report "Regressions + red, amendment 2").
- The V1-1 class is locked by T20 (real charspans and bboxes) and S9 on the real sample. V1-2 is locked by T21 and V1-3 by T22. All pass.

### Sample sanity report (fix round 1)

`chunk_document` internals with `count = len(text)//4 + 1` at the default budgets (512/350). Script `/tmp/cx/stats2.py`, outside the repo, run with `python -I`.
```
lpc55s6x-um__p630-650.json: chunks=57 text=31 table=26 register=0 max=504 mean=241.9 oversize=0 dropped_running_headers=22
esp32s3-trm__p935-960.json: chunks=45 text=19 table=6 register=20 max=512 mean=235.1 oversize=0 dropped_running_headers=0
```

No-loss check (`/tmp/cx/quality.py`):
- **Table cells:** every non-empty table cell value of both samples (except `-` and the 2 ESP bit grids) appears in some chunk. The only exceptions are the NXP register-table header labels `Symbol` / `Reset Value`, which the AC6 field-line format expresses structurally (`Bit …, SYM (reset r)`).
- **ESP field lines:** 145 lines, all `- NAME (ACCESS): …`; none still holds two fields.
- **UART_INT_CLR_REG:** p954–955, 20 fields, the 16 from the p954 fragment first.

### Deviations (fix round 1)

None from the plan.

Interpretations, flagged for Review:
1. Header names for a multi-row header join the column's distinct header-row texts. NXP Table 624 gives `Conditions: AUTONACK bit: 0`.
2. Text in a register block that starts no field is appended to the previous field's line. If no field precedes it, it is a raw line.
3. A field name must contain `_` or a digit. This avoids treating capitalised words as fields.
4. A header-only table (no data rows) emits its header text as one line.

### Noticed, not changed (fix round 1)

- **NXP Table 624:** the p631 part carries different header rows, so after merging (identical caption) its header rows are data lines with awkward names. This is a Docling extraction quirk of that table.
- **Out-of-order single-page items:** relocation covers multi-page fragments only, as the plan scopes it. A single-page item that Docling places before a register heading above it on the same page would still follow reading order.

## Fix round 2 (V2-1, V2-2, V2-3; amendment 4)

Coder, 2026-12-04.
- **Inputs re-read:** DEV_PIPELINE §6; plan.md including §10 amendment 4; test-report.md "Verify, attempt 2" and "Regressions for V2-1..V2-3 (amendment 4)", including the CR-4 note; `evidence/tester-verify2/repro_v2.py` and `repro_v2.txt`; locked tests A1–A3 and the probes (`probe_table_merge_matrix.py` now has real bboxes).
- **Expected lock:** `dd6e7d696e4f`, matching the Tester's last report.
- **Files changed:** `ingest/chunk.py` only.

| ID | Change in `ingest/chunk.py` | Verify | Exit | Result |
|---|---|---|---|---|
| V2-1 | `_register_table_lines` (see below) | A1 ×32, A1b ×5, A1c; T24 ×3/T24b/T24c; S2/S9; `probe_ac6_list_edges` | 0 | in the full runs below |
| V2-2 | `_running_headers.at_edge` (see below) | A2 ×12; T21; S4/S9 (22 NXP drops); `probe_running_header_geometry`; `probe_table_merge_matrix` | 0 | in the full runs below |
| V2-3 | `_fragments` rewritten as a single ordered pass (see below) | A3 ×12, A3b ×4, A3c ×3; T20; S9; `probe_fragment_geometry` | 0 | in the full runs below |

**V2-1 (register tables)**
- Every non-empty, non-`-` Value cell is written, including on reserved rows: as `Value <v>: <text>.` when the row has a description, else `Value <v>.`.
- Every distinct Reset cell is collected in source order, duplicates once, as `(reset r1, r2)`.
- Reserved lines use `- Bit(s) <b>[ (reset …)]: Reserved. …`. The `Reserved. ` prefix is added only when the body doesn't already start with "Reserved".
- Only empty and `-` cells are omitted.

**V2-2 (running headers):** an occurrence is not at the page edge if its own position is unknown (`bbox` missing, `{}` or without a usable `t`/origin). The same applies if any compared same-page non-candidate item has an unknown position (text, heading, captioned picture or table). Such text is kept and not counted.

**V2-3 (charspans):** the spans of a multi-page item are checked in prov order. A violation of any of these raises `ChunkError`:
- each span is two ints with 0 ≤ start ≤ end ≤ length of `orig` (the list-marker offset as in fix round 1)
- pages strictly increase, so each page appears once and in page order
- each span starts at or after the previous end (touching is allowed, overlap is not)
- text before the first span, between spans and after the last span is whitespace only (or the list marker)

The old per-page min/max merging, which produced the duplication, is gone. `chunk_file` computes everything before writing, so it leaves no file. `main` maps `ChunkError` to exit 1 with a stderr message (A3c).

### Causes

- **V2-1. Cause:** fix round 1 wrote AC6's reserved template (`- Bit <b>: Reserved. …`) literally, so it had no slot for Value/Reset. The field template's single `(reset <r>)` led the code to keep only the first reset. No check compared the source cells with the output, so the loss was silent.
  - **Where else this class occurs:**
    - Generic table lines omit only empty cells (merged-cell continuations are written once).
    - ESP field lines keep every segment.
    - Extra columns are kept on their line (identical repeats once).
    - The only other place cells are dropped is the bit grid, which AC2 drops on purpose.
- **V2-2. Cause:** fix round 1 treated an unknown position as "no evidence against an edge" (`x.top is None → True`, and unknown neighbours ignored). AC2 requires positive evidence from position (`prov.bbox`), so the absence of evidence was read the wrong way.
  - **Where else this class occurs:** `_relocate_fragments`, the other position-based rule. It already requires known positions for both the fragment and the heading (`top is not None`, strictly above), so an unknown position never moves text.
- **V2-3. Cause:** fix round 1 validated each span on its own and only checked text coverage. Merging spans per page (`min`/`max`) silently absorbed out-of-order and repeated pages, and nothing rejected overlaps, so text could be duplicated or mis-cited.
  - **Where else this class occurs:** charspans are read only in `_fragments`. Items whose several provs are all on one page are not split (the text is used whole), so they can't duplicate text.

### Handover checks (fix round 2)

| Check | Command | Exit | Output (tail) |
|---|---|---|---|
| locked unit | `python -m pytest tests/test_chunk.py -p no:cacheprovider` (`-q`) | 0 | `294 passed in 0.49s` |
| locked samples | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider` (`-q`) | 0 | `17 passed, 2 deselected in 0.29s` |
| focused regression | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider` (`-q`) | 0 | `384 passed in 2.62s` |
| default suite | `python -m pytest -p no:cacheprovider -q` | 0 | `384 passed, 29 deselected in 2.37s` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | 19 PASS, including `probe_ac6_list_edges`, `probe_fragment_geometry`, `probe_running_header_geometry` and `probe_table_merge_matrix` (CR-4 bboxes) → `Probes OK (19 passed)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking` | 0 | `Scope OK (6 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (25 locked, lock dd6e7d696e4f)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-04-chunking` | 0 | `5785 added lines, 0 secret hits, 6 review hits`: `import tempfile` / `tempfile.TemporaryDirectory()` in the Tester probes `probe_counter_return_contract.py`, `probe_l1_type_matrix.py` and `probe_running_header_geometry.py`; none in Coder files |
| integration collects | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/19 tests collected (17 deselected) in 0.01s` (laptop only) |
| repro_v2 | `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify2/repro_v2.py` | **1** | V2-1 and V2-2 sections print the fixed results (`V2-1 lost source cells: []`; `kept 3/3, dropped_running_headers=0` twice). It then stops with `ChunkError: #/texts/0: charspan [8, 28] on page 2 overlaps or precedes the previous span (ending at 18)` (see Deviations) |
| V2-3 inputs of repro_v2 | `python -I /tmp/cx/v23_check.py` (outside the repo; runs the repro's two V2-3 inputs, built with its own helpers, and expects `ChunkError`) | 0 | `V2-3 overlap: ChunkError … overlaps or precedes the previous span (ending at 18)`; `V2-3b p1,p2,p1: ChunkError … lists page 1 after page 2 (each page once, in page order)` |

### Sample sanity report (fix round 2)

Same method as fix round 1 (`/tmp/cx/stats2.py`, `len(text)//4 + 1`, 512/350). Unchanged: the samples contain none of the V2 shapes.
```
lpc55s6x-um__p630-650.json: chunks=57 text=31 table=26 register=0 max=504 mean=241.9 oversize=0 dropped_running_headers=22
esp32s3-trm__p935-960.json: chunks=45 text=19 table=6 register=20 max=512 mean=235.1 oversize=0 dropped_running_headers=0
```

### Deviations (fix round 2)

| What | Why | CR |
|---|---|---|
| `repro_v2.py` exits 1, not 0 as the Orchestrator's brief asked | The repro calls `chunk_document` on its V2-3 inputs (overlapping spans; pages p1,p2,p1) without catching `ChunkError`. The script was written to show that the old build accepted them. Amendment 4 and locked A3/A3c require `ChunkError` for exactly these inputs, so a conforming build makes the script raise at that line. The required exit 0 contradicts locked tests and can't be met without editing Tester evidence, which is out of my scope. Instead, its V2-1/V2-2 output shows the fix, and `/tmp/cx/v23_check.py` shows both V2-3 inputs raise (exit 0) | none (instruction conflict reported to the Orchestrator, not a test defect) |

### Noticed, not changed (fix round 2)

- **V2-4 (mixed coord origins on one page):** a known limit per amendment 4. `_height` still assumes one origin per page.

## Fix round 3 (extra, user-approved; V3-1, V3-2, O-1; amendment 5)

Coder, 2026-12-14.
- **Inputs re-read:** DEV_PIPELINE §6; plan.md including §10 amendment 5; test-report.md "Verify, attempt 3" and "Regressions for V3-1, V3-2, O-1 (amendment 5)"; `evidence/tester-verify3/repro_v3.py`; pipeline.md CR-5 and its Orchestrator decision (provisional reading (b)); the re-locked tests (A3b, A4, A5, A6, A6c, A6s).
- **Expected lock:** `f0c7f03bc6c2`, matching the Tester's last report.
- **Files changed:** `ingest/chunk.py` only.

| ID | Change in `ingest/chunk.py` | Verify | Exit | Result |
|---|---|---|---|---|
| V3-1 | new `_resolve_merges`, used by `_register_table_lines` (see below) | A4 ×11, A4b, A4c; A1/A1b/A1c, T24*, S2/S9, `probe_ac6_list_edges`, `probe_fix2_interactions` | 0 | in the full runs below |
| V3-2 | `_height` (see below) | A5 ×48, A5b; A2, T21, `probe_running_header_geometry`, `probe_fix2_interactions` | 0 | in the full runs below |
| O-1 | `_fragments` (see below) | A6 ×10, A6b ×6, A6c, A3b `same-page-adjacent`, A3/A3c, A6s (samples), `probe_fragment_geometry` | 0 | in the full runs below |

**V3-1 (`_resolve_merges`)**
- Each row's cells are resolved before a register table is read. Grid columns that repeat a real merged cell (`col_span` > 1, right of `start_col_offset_idx`) are blanked, so a merge is read once, in its start column.
- CR-5 reading (b), provisional until the user confirms at G2: a merge that starts after the Bit column and covers the Description column is moved to the Description column. Its text is then the description, never a symbol, a `Value` option or a reset.
- A `Value v` without its own text no longer gets a double period: `Value {_dot(v)}`.

**V3-2 (`_height`):** any `l`/`t`/`r`/`b` that is a non-finite float (NaN, ±inf, including JSON `NaN`/`Infinity`) makes the position unknown. Both position-based rules use `_height`, so both inherit this: running headers (never an edge) and fragment relocation (never moved).

**O-1 (`_fragments`)**
- Consecutive prov entries on the same page now extend that page's fragment, provided they are in text order, don't overlap and have whitespace-only gaps (checked as before). The fragment's top is the union of the entry tops (the highest), or unknown if any entry is unknown.
- A page lower than the previous one, or a page reappearing after a different page, raises `ChunkError`.

### Causes

- **V3-1. Cause:** `_register_table_lines` read raw grid cells, but Docling repeats a merged cell's text in every grid column it covers. The merged-continuation flags computed in linearize (fix round 1, AC6) were applied only to generic tables, so in register tables merged text was read once per covered column, as a value option and as a reset. Fix round 2 made reserved rows worse, because it started writing their Value/Reset cells.
  - **Where else this class occurs:**
    - `_generic_lines` already honoured merges.
    - Extra columns of register tables now also read the resolved cells.
    - Header names repeat over a merged header's columns by design: one name per column, never emitted as data.
    - `_is_bit_grid` reads raw cells, but only checks number and reset patterns, so a repeated merged cell can't change its verdict.
- **V3-2. Cause:** `_height` checked only the type of `t` (int/float, not bool) and never its value. NaN compares false with everything, so a NaN position looked like "nothing above it". Fix round 2 (V2-2) closed the missing/`{}` cases but not non-finite values: same class, different shape.
  - **Where else this class occurs:** `_height` is the only place positions are read. Running headers and fragment relocation both go through it.
- **O-1. Cause:** amendment 4's "each page at most once" was implemented literally (pages strictly increasing). Real Docling, however, writes several consecutive prov entries for one page (ESP texts/401), so a valid shape aborted the whole document.
  - **Where else this class occurs:** charspans are read only in `_fragments`. Single-page multi-prov items are not split at all, and still aren't.

### Handover checks (fix round 3)

| Check | Command | Exit | Output (tail) |
|---|---|---|---|
| locked unit | `python -m pytest tests/test_chunk.py -p no:cacheprovider` (`-q`) | 0 | `373 passed in 0.66s` |
| locked samples | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider` (`-q`) | 0 | `18 passed, 2 deselected in 0.38s` (incl. A6s) |
| focused regression | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider` (`-q`) | 0 | `463 passed in 2.80s` |
| default suite | `python -m pytest -p no:cacheprovider -q` | 0 | `463 passed, 30 deselected in 2.47s` |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | 20 PASS, incl. `probe_fix2_interactions` → `Probes OK (20 passed)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking` | 0 | `Scope OK (6 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (26 locked, lock f0c7f03bc6c2)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-04-chunking` | 0 | `6489 added lines, 0 secret hits, 9 review hits`: all 9 are `tempfile` lines in Tester probes under `docs/plans/_probes/chunking/`; none in Coder files |
| integration collects | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/20 tests collected (18 deselected) in 0.01s` (laptop only) |
| repro_v3 (info) | `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify3/repro_v3.py` | 0 | see below |

`repro_v3` output:
- **V3-1:**
  - `- Bit 0, EN (reset 0): Enable the block.`
  - `- Bits 7:1: Reserved, read undefined.`
  - `- Bits 31:8: Reserved.`
- **V3-2:** `kept 6/3; dropped_running_headers=0`. The repro counts the raw JSONL, where each chunk holds the line in both `text` and `embed_text`, so 6 means 3 kept × 2. `dropped_running_headers=0` confirms nothing was dropped.
- **O-1:** `accepted`.

### Sample sanity report (fix round 3)

Same method as before (`/tmp/cx/stats2.py`, `len(text)//4 + 1`, 512/350). Unchanged: the samples have no register-table `col_span` merge, no non-finite bbox, and no same-page + next-page prov item (A6s checks the derived shape).
```
lpc55s6x-um__p630-650.json: chunks=57 text=31 table=26 register=0 max=504 mean=241.9 oversize=0 dropped_running_headers=22
esp32s3-trm__p935-960.json: chunks=45 text=19 table=6 register=20 max=512 mean=235.1 oversize=0 dropped_running_headers=0
```

No-loss re-check (`/tmp/cx/quality.py`):
- Only NXP register-table header labels (`Symbol`/`Reset Value`) are absent, as before.
- ESP: 145 field lines, all with an access type, none holding two fields.

### Deviations (fix round 3)

None. CR-5 is implemented with the Orchestrator's provisional reading (b); the user confirms at G2.

### Noticed, not changed (fix round 3)

- V2-4 (mixed coordinate origins on one page) is still a known limit per amendment 4.
