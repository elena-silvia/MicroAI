# Review: chunking (Phase 1, step 4)

## Round 1

Reviewer, 2026-12-14. Fresh agent. I re-ran every check myself and only trust receipts I produced.
- **Inputs:** Base `0eb5ebc96af9b7b10c263ba606749908058e140e`; expected lock from the brief `9d0ea8b030f7`.
- **Evidence:** `evidence/reviewer/` (`repro_r1.py`, synthetic only; output in `repro_r1.txt`). Sample dumps contain vendor text, so they stay outside the repo (`/tmp/rev-work`).

### Verdict

**APPROVE.** No blocker or major findings.
- Every check passes: the anchor, scope, snapshot, constraints, probes, locked tests 3×, the focused set and the full suite.
- Every AC (AC1–AC6 and amendments 1–5) has a test that really asserts it. The one exception is AC5's last bullet: the real tokenizer on the laptop is collected here but can't run.
- Open items: 2 new minor findings, 5 nits, plus the confirmed V4-1 (minor) and V4-2 (nit). I recommend listing all of them as known limits at G2.
- **G2 prerequisite:** run `python -m pytest -m integration tests/test_chunk_samples.py` on the laptop (AC5 real-tokenizer bullet).

### Reviewed commit/tree

Working tree on top of Base, nothing committed yet.
- **Modified:** `.gitignore`, `README.md`, `pyproject.toml`.
- **Untracked:** `ingest/chunk.py` (1051 lines), `tests/test_chunk.py`, `tests/test_chunk_samples.py`, `docs/plans/_probes/chunking/` (13 probes) and the task folder.
- `evidence/` is git-ignored through `.git/info/exclude` (`docs/plans/*/evidence/`).

### Pass 1 cold findings

Written from `plan.md` (§10 amendments 1–5), `pipeline.md` (CR-1..CR-5), `LESSONS.md`, DEV_PIPELINE §14 and the diff/new files, before I opened `impl-log.md` or `test-report.md`.

**Correctness against the ACs and amendments.** The five passes match plan §4.
- **Linearize:** `$ref` walk; furniture and picture children skipped; per-page fragments by charspan, validated per amendments 4 and 5.
- **Denoise:** noise regexes; suffix strip; fragment relocation by bbox; bbox edge rule for running headers, with stacked candidates allowed. Unknown or non-finite positions are never an edge, and register/list blocks are excluded.
- **Structure:** numbered section stack; register headings under any label, with repeats of the open register merged; `Table N.` headings become captions; the continuation merge follows CR-1e; strict bit grid only inside a register block.
- **Assemble:** greedy packing to target or max; a single over-max unit is emitted alone with `oversize`.
- **AC6 serializers:**
  - generic tables, with merges read once
  - register tables, with V2-1 Value/Reset kept, V3-1 merges read once and CR-5 reading (b)
  - ESP field split at access/field boundaries
- **Code-level suspicions written down cold, confirmed later in Pass 2:**
  - non-field text in a register block is glued to the last field (R1-1)
  - footer text mislabelled as body on a single page survives (R1-2)
  - `_clean` strips continuation suffixes from all body text, not only captions (R1-3)
  - caption de-duplication depends on tree order; picture captions are never marked consumed (R1-4)
  - unused `_piece` parameters (R1-5)
  - tokenizer loaded per file under `--all`, and tokenizer hub errors are not mapped to exit 1 (R1-6)
  - module size (R1-7)
  - `section_level` treats `5 V …` / `32 kHz …` headings as numbered (plan-conformant, a known limit)
  - `#/key_value_items/…` or `#/form_items/…` refs raise `ChunkError` for the whole document (loud, a known limit)

**Fail loudly.** No bare `except`, no `except: pass`.
- `chunk_file` maps read/decode errors to `ChunkError`, writes only after a successful chunk, and writes atomically (temp file plus `os.replace`, temp removed in `finally`).
- The counter's return value is type-checked.
- Silent paths I found: the body suffix strip (R1-3, nit) and glued note text (R1-1, minor: misattributed, not lost). The other "drops" are specified by AC2 and counted where the plan asks.

**L1.** Exact `int` checks (`type(v) is int`), no coercion; callable counter, dict wrapper, `str`/`Path` paths, `str` heading and model name. This holds on all four public functions and on `chunk_file`'s re-entry path. The CLI uses argparse `type=int`, which is right for a CLI.

**Dead code from three fix rounds.** Only the unused `head`/`join` parameters of `_Assembler._piece` (R1-5). No leftover branches. Rules were changed in place: for example, the old "pages strictly increasing" rule became the O-1 union, and the old raw cell reads became `_resolve_merges`.

**Complexity and readability.** The passes are clearly bannered, and docstrings cite the amendment behind each rule. The module is large and some parts are dense (R1-7). I judge it maintainable for now.

**Determinism.**
- The only set iteration that reaches the output is `sorted(cands)`.
- `id()` is used for membership only.
- Chunk ids come from emission order.
- I confirmed it on the real samples: identical hashes under `PYTHONHASHSEED` 1, 2 and 3.

**README (Windows/PowerShell).** The commands are PowerShell-safe: forward-slash paths, `#` comments, no line continuations. The content is accurate: output fields, list formats, noise and running-header rule, `oversize`, and the `samples`/`integration` commands. The fences are marked `bash`, like the existing sections (cosmetic).

**`.gitignore` and `pyproject.toml`.**
- `.gitignore` ignores `data/chunks/`; the atomic `*.jsonl.tmp` file also lands there.
- `pyproject.toml` registers the `samples` marker, and `addopts` excludes `integration` and `samples`. An explicit `-m samples` or `-m integration` overrides it, as the README says.

**Vendor text.**
- `tests/test_chunk.py` and all 13 chunking probes are synthetic (`ACME`/`FOO_*`/`BAR_*`). The four ESP boilerplate strings in T16 and the random probe are the accepted decision pending G2.
- `tests/test_chunk_samples.py` reads the git-ignored `data/parsed/`. Its expected values quote vendor identifiers, captions and about 10 short description lines, as plan §7 S1–S9 require. These are not fixtures, but list them in the G2 confirmation together with the boilerplate strings.
- `evidence/` (which holds vendor fragments in sample test output) is excluded from git.

### Checks run

| Check | Command | Exit | Result |
|---|---|---|---|
| anchor (first) | `python -I /tmp/rev-anchor-c2cF/anchor.py docs/plans/2026-12-04-chunking 9d0ea8b030f7` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock 9d0ea8b030f7, 27 files)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking` | 0 | `Scope OK (6 allowed paths)` |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (27 locked, lock 9d0ea8b030f7)` |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-04-chunking` | 0 | `6817 added lines, 0 secret hits, 12 review hits`. All 12 hits are `import tempfile` / `tempfile.TemporaryDirectory()` in 5 Tester probes: test isolation, not a data-rule issue. None are in Coder files. |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (21 passed)` (13 chunking + 8 parsing) |
| locked unit ×3 | `python -m pytest -p no:cacheprovider -q tests/test_chunk.py` | 0,0,0 | `373 passed` each |
| locked samples ×3 | `python -m pytest -p no:cacheprovider -q -m samples tests/test_chunk_samples.py` | 0,0,0 | `18 passed, 2 deselected` each |
| focused set | `python -m pytest -p no:cacheprovider -q tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py` | 0 | `463 passed` |
| full suite | `python -m pytest -p no:cacheprovider -q` | 0 | `463 passed, 30 deselected` (90 baseline + 373 new) |
| integration collect | `python -m pytest -p no:cacheprovider -q -m integration --collect-only` | 0 | `12/493 tests collected`, including `test_l1_real_tokenizer_budget[nxp\|esp]`. Not run: no `tokenizers` and no hub access here. |
| CLI without tokenizer | `python -m ingest.chunk --parsed data/parsed/esp32s3-trm__p935-960.json` | 1 | `error: tokenizers is not installed (pip install -r requirements-runtime.txt)`; no `data/chunks/` created |
| real samples | `chunk_document` on both samples (word counter, 512/350), every chunk dumped and read (`/tmp/rev-work`) | 0 | NXP 51 chunks (28 text / 23 table), 22 running headers dropped. ESP 37 chunks (16 text / 4 table / 17 register). 0 oversize. |
| determinism | the same run under `PYTHONHASHSEED` 1/2/3 | 0 | identical hash `559147dc6b8c3a1b` |
| package build | none in this project | n/a | n/a |
| repro (mine) | `python -I evidence/reviewer/repro_r1.py /home/claude/microai` | 0 | R1-1 to R1-4 and the `section_level` limit reproduced (`repro_r1.txt`) |
| repro V4 (Tester's) | `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify4/repro_v4.py` | 0 | V4-1, V4-2 and O-2 reproduced exactly as reported |

### Real-sample chunk reading (quality)

- **NXP Table 629 CFG** (`-00023..25`, p640–642, `CFG/0x000` on every piece):
  - The caption line is on top of every piece.
  - One line per field, e.g. `- Bit 0, ENABLE (reset 0): USART Enable. Value 0: Disabled. … Value 1: Enabled. …` and `- Bits 3:2, DATALEN (reset 0): … Value 0x0: 7 bit Data length. …`.
  - Reserved lines read `- Bit 1: Reserved. Read value is undefined, only zero should be written.`
  - Docling's `Value 0 1:` (bit 15) is carried through verbatim.
- **ESP `UART_CONF0_REG`** (`-00028`, p956–957, `0x0020`): one chunk with 27 field lines, each with its access type. The p957 repeated heading is merged. No bit grid, no diagram text.
- **ESP `UART_INT_CLR_REG`** (`-00025`, p954–955, `0x0010`): all 20 `*_INT_CLR (WT)` lines, including the 16 from the p953/954 item that Docling ordered before the heading. None are in `UART_INT_ENA_REG`.
- **Generic tables:**
  - Table 628 (merged p639–640, header names inline, section rows written once).
  - Table 625/626 (pin tables, merged across the `UM11126` header).
  - ESP 26.5-1 (p938–940, `cont'd` captions removed).
  - ESP 26.6.1 summary (no caption in the source, so pieces have no caption line).
  - These read well as self-contained lines.
- **Text chunks:** paragraphs are packed in source order, section paths are correct (`34.6 Register description › 34.6.1 …`, `26.5 … › 26.5.1 … › 26.5.1.1 …`), and lists stay in order.
- **Quality issues:**
  - `-00005` holds only `Chapter 33: … / Rev. 1.8 - 24 October 2019 / User manual` (R1-2).
  - Table 624's continuation part keeps Docling's garbled repeated header as data lines (`- Conditions: AUTONACK bit: Conditions:; …`), the Coder's interpretation 1, a known limit.
  - No oversize chunks, no empty chunks, no `|` grid rows, no furniture strings.

### AC table

| AC | Tests | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 fields, order, ids, determinism | T1, T1b, T1c, T2, T14*, M1, M5, S7 (`check_invariants` asserts every field and type, ids `doc-NNNNN` consecutive, byte-identical JSONL, JSONL = `to_dict()`) | yes | yes |
| AC2 noise (furniture, running headers with amendments 2–5, markers, pictures, bit grid, ESP strings, exemption) | T3, T4, T5, M3, T15, T15b, T16, T17, T21 (bbox edge, register/list kept, exact `dropped_running_headers`), T22, A2, A5, A5b, S3, S4, S8x, S9 (`== 22`) | yes | yes |
| AC3 sections, register headings, fragments by bbox, charspans (amendments 4 and 5) | T6, T6b, T7, T11, T18, T20, A3, A3b, A3c, A6, A6b, A6c, A6s, S4, S9 | yes | yes |
| AC4 tables (merge rule CR-1e, split, NXP register name/address, ESP registers) | T8, T8b, T9, T9b, T9c, T10, T10b, T11, T11b, T11c, T19, M9, S1, S1b, S2, S5, S5b, S6, S8, S8x | yes | yes |
| AC5 budget, packing, sentence split, oversize, L1 | T9b, T11c, T12–T12f (exactly at max and one over), T13 (type classes per argument), S7; L1 integration (real tokenizer) | yes. The real-tokenizer bullet is asserted by `test_l1_real_tokenizer_budget` (independent count, `<= 512`, no oversize). | yes, except L1 integration (laptop only, not run) |
| AC6 list serialization (generic, register table, ESP fields, amendments 3–5) | T23, T23b, T24, T24b, T24c, T25, T25b, A1, A1b, A1c, A4, A4b, A4c, S9 ×3 | yes. Exact lines, source order, nothing lost, merges read once. | yes |

### Lessons

| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 (ingest/ public functions: exact int, no coercion, type-class test per argument) | yes (plan §3 lists it) | yes | `_check_budget` uses `type(v) is not int` (rejects bool, float, str and int subclasses) and checks `>= 1` and `target <= max`. Counter, wrapper, path and heading checks are present. Tested by T13 (`BAD_INTS` incl. `IntSub`, per argument, on `chunk_document` and `chunk_file`) and `probe_l1_type_matrix` (118 cases). |

`LESSONS.md` has no other lesson, so none was missed by plan §3.

**Lesson candidates (input for the Orchestrator, §8.1):**
1. Content-dropping heuristics default to keep on unknown, missing or non-finite input. This is the V1-2 / V2-2 / V3-2 class, which needed three rounds.
2. Input-shape validation rules for third-party output (Docling prov/charspan) are derived from shapes seen in real samples, not assumed. This is O-1, a plan error that aborted valid documents.

### Findings

| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R1-1 | minor | `ingest/chunk.py` `_structure` (register units, l. 611–612), `_field_lines` (l. 789–792) | Inside a register block, any text after the field list and before the next heading is appended to the **last field's** line. That includes a note paragraph, a figure caption (`picture` kind) or a body-layer running header. Example: `- FOO_GO (WT): Set this bit to start foo. Note: writes are ignored while the block is in reset. Figure 3-2. Foo timing`. The text is not lost, but it is misattributed to one field in retrieval. This is wider than the earlier "running header inside a register block" note. Not in the samples. | `repro_r1.txt` case A | Write text that starts no field and follows a completed field (its access type already seen) as its own `- ` line in the register chunk, or close the register block on a figure caption. Needs an AC4/AC6 sentence. Known-limit candidate; check on the full TRM. |
| R1-2 | minor | `_denoise` / AC2 scope | Footer or header strings that Docling mislabels as **body** on only one or two pages leak into text chunks. Real case: NXP `-00005` (path `33.7.8 Automatic operation`) is only `Chapter 33: …`, `Rev. 1.8 - 24 October 2019`, `User manual`. Both Coder and Tester expect this residue to go away on full documents. That holds for the `Chapter 33` caption (≥3 pages) but **not** for `Rev. 1.8 …` / `User manual`: they are `page_footer` furniture on all 21 pages and body text only on p632, so the ≥3-page rule never sees them. | `data/parsed/lpc55s6x-um__p630-650.json` texts 42, 43 (body, p632) vs texts 27/28, 37/38, 68/69, … (furniture); `repro_r1.txt` case B | Treat a body text item whose normalized text equals a furniture-layer text in the same document as furniture, counted in the stats. Needs an AC2 amendment. Known-limit candidate; count such items in the full-document run. |
| R1-3 | nit | `_denoise` → `_clean` on text/heading elements (l. 455) | The continuation-suffix strip (`… (continued)`, `... continued`) runs on all body text, so a paragraph ending in those words silently loses them. AC2 aims it at captions. | `repro_r1.txt` case C | Apply `_SUFFIX_RE` only to captions and to `Table N.` headings. |
| R1-4 | nit | `_linearize` (`consumed`, l. 298–305, 339–346) | Caption de-duplication depends on tree order. A table caption referenced in the body *before* its table is emitted twice (as text and as caption). Picture captions are never marked consumed, so one that is also a body child is duplicated. Not seen in Docling output: captions are table/picture children there. | `repro_r1.txt` cases D, D2 | Collect all caption refs of tables and pictures before the walk. |
| R1-5 | nit | `_Assembler._piece` (l. 851–855) | The `head` and `join` parameters are unused, left over from the AC6 rework. | code | Drop them. |
| R1-6 | nit | `chunk_file` / `main` | `--all` calls `load_token_counter()` once per file, so the tokenizer is reloaded each time. `Tokenizer.from_pretrained` hub/network errors are not mapped to `ChunkError`, so the CLI shows a traceback instead of exit 1 with a message. | code; CLI run above (the missing-package path is clean) | Load the counter once in `main` and pass `count_tokens=`; wrap hub errors as `ChunkError`. |
| R1-7 | nit | `ingest/chunk.py` (1051 lines) | Maintainability. The passes are clear, but `_structure` (one loop, 5 pieces of mutable state, captions rewritten in place on `_El`) and `_register_table_lines` (about 60 lines, nested closures) are dense after three fix rounds. Fine for now. | code | Debt task after G2: split into `ingest/chunking/{linearize,denoise,structure,serialize,assemble}.py` with the same public API. |
| V4-1 | minor (confirmed) | `_register_table_lines` / `_resolve_merges` | A full-row merged note in a register table becomes `- Bits <note>: Reserved.` and takes over the next value rows. That breaks AC6's "grouped by field" and "nothing generated". Not in the samples. | `repro_v4.txt`, re-run | As the Tester proposes: a full-width row becomes a standalone line or is appended to the current field. Known limit. |
| V4-2 | nit (confirmed) | `_linearize` single-page items (`top=_height(prov[0])`) | A single-page multi-prov item is positioned by `prov[0]` only (a later higher or NaN box is ignored by the edge test). | `repro_v4.txt`, re-run | Use the union of boxes, as `_fragments` does. Known limit. |

**CR-5 (provisional reading (b)).** I agree with (b) for the case that motivated it: NXP reserved rows with Value+Description merged now read `Reserved, write zero.`, not a fake `Value` option.
- O-2 is a real side effect: a Symbol→Description merge loses its symbol and gets a generated `Reserved.`. It needs a Docling merge of a field name into its description, which I haven't seen.
- **Recommendation at G2:** confirm (b), and record the narrower refinement as a known limit: move the merge to Description only when it starts in the Value column.

### Earlier findings resolved?

This is review round 1; there were no earlier review rounds. I checked the Verify findings against the code and the locked tests:
- **V1-1:** fixed (`_relocate_fragments`; T20, S9; real sample has all 20 fields in `UART_INT_CLR_REG`).
- **V1-2:** fixed (bbox edge rule; T21, A2, S9 `== 22`).
- **V1-3:** fixed (strict bit grid; T22).
- **V2-1:** fixed (A1*).
- **V2-2:** fixed (A2; unknown is never an edge).
- **V2-3:** fixed (A3*; `ChunkError`).
- **V3-1:** fixed (A4*, `_resolve_merges`).
- **V3-2:** fixed (A5*; non-finite l/t/r/b is unknown).
- **O-1:** fixed (A6*, A6s; same-page union; reappearing page still `ChunkError`).
- **Still open (known limits):** V2-4 (mixed origins on one page), V4-1, V4-2.
- **Causes in `impl-log.md`** match the code. One exception: its "Noticed, not changed" claim about the NXP slice residue is only half right (R1-2).

### Checked, no issues

- Atomic write: no partial JSONL on error (T14c; the temp file is removed in `finally`).
- Import stays light (`probe_import_light`).
- No Docling import; `tokenizers` is imported inside `load_token_counter` only.
- `no_truncation()` and `no_padding()` keep real counts honest.
- `n_tokens == count(embed_text)` on every path, including heading-only registers and caption-only tables.
- `oversize` is set only for a single unit over max.
- Breadcrumb format as approved at G1.
- Chunk ids are contiguous, and `table_id` is stable across merged parts.
- Scope: only the 6 plan §5 files plus Tester probes changed.
- No secrets; no new dependency.

### Known limits to list at G2

1. **AC5 real-tokenizer check not yet run.** Run `python -m pytest -m integration tests/test_chunk_samples.py` on the laptop before accepting.
2. **V4-1** (minor): a full-row note in a register table becomes a fake reserved field.
3. **R1-1** (minor): non-field text in a register block is glued to the last field.
4. **R1-2** (minor): one-off body copies of footer/header text survive. The "goes away on full documents" expectation does not hold for them.
5. **V4-2** (nit): single-page multi-prov items are positioned by the first box only.
6. **V2-4:** mixed coordinate origins on one page.
7. **CR-5 reading (b)**, to be confirmed, with O-2 as its side effect.
8. **Heuristics to watch on the full-document run:**
   - `section_level` treats `32 kHz …` / `5 V …` headings as numbered sections, which resets the path.
   - Parameterized ESP register headings such as `(n: 0-48) (0x0074+4*n)` are not recognized as registers.
   - The ESP field-name heuristic: a continuation item starting with an identifier opens a bogus field.
   - A body-layer running header inside a register block is kept.
   - A `…continued` table that skips a page is not merged.
   - Docling's garbled repeated header rows are kept as data (Table 624).
   - Noise regexes are case-insensitive and also cut mid-sentence.
   - Small nits: R1-3 to R1-7.
9. **`key_value_items` / `form_items` refs** raise `ChunkError` for the whole document. That is loud, but it blocks that document. There are none in the samples.
10. **Vendor-text confirmation:** the four ESP boilerplate strings in T16 and the random probe, plus the short vendor quotes used as expected values in `tests/test_chunk_samples.py`.
