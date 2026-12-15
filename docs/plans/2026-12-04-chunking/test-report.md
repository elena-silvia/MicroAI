# Test report: chunking (Phase 1, step 4)

Tester (red), 2026-12-04. Base `0eb5ebc96af9b7b10c263ba606749908058e140e`.

Disclosure: the file-read tool returned all of `plan.md`, so §6 was displayed. The tests were designed from §2 ACs, §3 Findings/Lessons (L1), §4 signatures, §5, §7 and §8, and were checked against a separate oracle (see "Test validation" below), not against §6.

## Baseline

- Command: `python -m pytest -p no:cacheprovider --basetemp <fresh tmp> --junitxml docs/plans/2026-12-04-chunking/evidence/tester/baseline.xml`
- Result: exit 0, **90 passed, 10 deselected** (the `integration` tests from step 3). There were no existing failures.
- Probes: `python -I docs/plans/pcheck.py probes` → `Probes OK (8 passed)` (parsing).
- Environment: Python 3.13.18. `tokenizers` and `fastembed` are not installed, and there is no Hugging Face network.

## Attack matrix

Entry points:
- direct API: `chunk_document`, `chunk_file`, `section_level`, `load_token_counter`, `Chunk.to_dict`
- CLI: `main` / `python -m ingest.chunk`
- real samples: `data/parsed/*.json`

Token counter: a fake, `fake_count(text) = len(text.split())` (whitespace word count). It is deterministic, and with a small `max_tokens` it makes splitting real. `probe_random_invariants` also uses a second counter, `len(text)//4 + 1`, so that tests can't depend on word counting. The real tokenizer is covered by `L1` (integration, laptop).

| Class | Entry points | Attack | Tests / probes |
|---|---|---|---|
| entry paths | `chunk_document`, `chunk_file`, `main`, samples | same contract through every path: fields, JSONL equal to `to_dict()`, CLI report line, exit codes 0/1/2; `count_tokens=None` → `load_token_counter()` | T1, T2, T14–T14f, S7, probe_l1_type_matrix (CLI part) |
| tampering / forgery | `chunk_document` | dangling `$ref`, negative index `#/texts/-1` (Python would silently take the last item), unknown kind, no `#/`, non-numeric or non-string ref, child without `$ref`; wrapper not mutated by chunking | T13 malformed (26 cases), M1, probe_malformed_documents (39 cases) |
| malformed input | all | missing wrapper/source/parser keys, wrong or missing `schema_name`, missing body, element without prov (text, heading, list item, table, picture), text without `text`, table without `data`, invalid JSON file, missing file; empty body; furniture-only body; no heading at all; unicode (µ Ω ≥ CJK emoji combining marks) | T13, T14b, M5, M6, M8, probe_malformed_documents |
| noise (AC2) | `chunk_document`, samples | furniture anywhere in the tree (in groups, under tables), page header/footer labels in the body layer, picture children, captionless pictures, running headers on ≥3 distinct pages with any label (also removed from section paths), numbered heading repeated on 3 pages kept, 2-page and same-page repeats kept, marker items (text or heading label), markers glued into field text, caption suffixes | T3, T4, T5, M3, T11, S3, S4, probe_random_invariants |
| ordering | `chunk_document` | reading order follows `body` and not the `texts[]` index; orphans excluded; caption child emitted once; nested groups depth-first; continued table merged with an `…continued` caption, a `- cont'd` caption, no caption + same header, or both parts captionless; noise between (furniture / running header / marker) doesn't block a merge; a numbered heading between, or a differing header → not merged; rows in order exactly once; real NXP 626/628/629 and ESP 26.5-1 / 26.6.1 shapes | T1c, M2, M4, T8 (5), T8b (2), T10b, probe_table_merge_matrix (18 permutations × 2 budgets), S1, S1b, S2, S6, S8 |
| sections (AC3) | `section_level`, `chunk_document` | levels 1–4, non-numbered → None; path by number prefix (7.4.2 sits under 7, not under sibling 7.3); missing ancestors omitted; text never crosses a section even when everything fits in one chunk; a `Table N.` heading becomes the caption; a register block ends at the next heading | T6 (9), T6b, T7, T11, S4 |
| type and value edges (L1) | every public argument | exact `int` only: `True`/`False`/`1.0`/`"512"`/`None`/`b"5"`/`0`/`-1`/int subclass/nan/inf/Decimal/Fraction/complex/list; `target > max`; non-callable counter; non-dict wrapper (including a JSON string); non-str heading / model name; path types | T13 (66 cases), probe_l1_type_matrix (118 cases) |
| budget and caps (AC5) | text, table, register | exactly at max (N) → 1 chunk, not oversize; max = N-1 → split, all ≤ N-1; a single over-max row/sentence is emitted alone with `oversize=True` and counted; max = target = 1; packing toward target; sentence split; header and caption repeated per piece; register heading repeated per piece; `n_tokens == count(embed_text)` under a non-word counter | T9, T9b, T9c, T11b, T11c, T12–T12f, M7, probe_random_invariants (80 random docs + a 4.7k-item doc under a time cap; an oversize chunk must hold exactly one sentence/row/field) |
| leaks | all outputs | no `#/texts/…`, `$ref` or `self_ref` in `text`/`embed_text`; breadcrumb exact; diagram/bit-grid content absent | `check_invariants` (every unit test), T11, S5, S6, probe_random_invariants |
| atomicity / fail loudly (§8) | `chunk_file` | counter failure mid-run → no partial or temp file, previous JSONL intact; rejected arguments write nothing | T14c, T13 entry-path, probe_l1_type_matrix |
| determinism | `chunk_file`, `chunk_document` | byte-identical JSONL over two runs; deep-copied input gives equal output | T2, S7, probe_random_invariants |
| legacy | existing suite, probes | the 90 baseline tests unchanged; 8 parsing probes pass; `import ingest.chunk` loads no docling/tokenizers/fastembed | default-suite reconciliation (below), probe_import_light |
| **lesson L1** (`ingest/` public functions: exact-int validation, no `int()` coercion, a type-class test per public argument) | `chunk_document(max_tokens, target_tokens, count_tokens, wrapper)`, `chunk_file(parsed_path, out_dir, count_tokens, max_tokens, target_tokens)`, `section_level(heading)`, `load_token_counter(model_name)`, `main --max-tokens/--target-tokens` | the failure L1 describes (bool/float/str accepted or coerced) attacked on every argument of every entry path | T13 (all cases), probe_l1_type_matrix |

### Sample ground truth, checked by the Tester against the files

**NXP** (`lpc55s6x-um__p630-650.json`):
- Table 628 is `tables/6` (p639, 15×6) plus `tables/7` (p640, `…continued`, same 6-column header). FIFOINTENSET is on p640.
- Table 629 (CFG, offset 0x000) is `tables/8` (p640, 10×5), `tables/9` (p641, 31×5) and **`tables/10` (p642, 21×5)**. The table continues to **p642**: plan §3 mentions only p641, and S2 asserts 640–642.
- Running header `Chapter 34: …USARTs`: `section_header` on 17 pages and `caption` on 2. `UM11126` appears on p632 / p637 / p650.
- `Table 625. USART pin description` is a `section_header`, followed by a captionless table under 34.4.
- Table 626 (p636–637) has the body text `UM11126` between its two parts.

**ESP** (`esp32s3-trm__p935-960.json`):
- `Register 26.9. UART_CONF0_REG (0x0020)` is a `section_header` on p956, repeated on p957 with a `Continued from the previous page...` heading. Its 27 field names each occur exactly once in the source field list.
- p956 bit grid: `tables/9`, 2×23, no column header. A 88-child picture holds the field names, so if it leaks, the count check catches it.
- `26.6.1` summary: `tables/5` (p944, 34×4) plus captionless `tables/6` (p945, same header, no heading between). Then the `26.6.2` heading, then `tables/7` + `tables/8` (UHCI).
- Markers also occur **inside** field texts (e.g. `… Continued on the next page...`).

## Red

Commands, run 3× serially, each with a fresh `--basetemp`:
- `python -m pytest tests/test_chunk.py`
- `python -m pytest -m samples tests/test_chunk_samples.py`
- `python -m pytest -m integration tests/test_chunk_samples.py`

| ID | Test(s) | AC | Cases | Result on Base | Expected reason? |
|---|---|---|---|---|---|
| T1 | test_t1_chunk_fields_types_ids, t1b_chunk_is_frozen, t1c_reading_order_follows_body_tree | AC1 | 3 | fail ImportError | yes |
| T2 | test_t2_deterministic_jsonl_bytes | AC1 | 1 | fail ImportError | yes |
| T3 | test_t3_furniture_headers_footers_picture_children_excluded | AC2 | 1 | fail ImportError | yes |
| T4 | test_t4_running_headers_dropped_numbered_and_two_page_kept | AC2 | 1 | fail ImportError | yes |
| T5 | test_t5_continuation_markers_dropped_caption_suffix_stripped | AC2 | 1 | fail ImportError | yes |
| T6 | test_t6_section_level_cases (9), t6b_section_path_from_numbering_and_boundaries | AC3 | 10 | fail ImportError | yes |
| T7 | test_t7_table_heading_is_caption_not_section | AC3 | 1 | fail ImportError | yes |
| T8 | test_t8_continued_table_merged (5), t8b_not_merged (2) | AC4 | 7 | fail ImportError | yes |
| T9 | test_t9_…, t9b_table_budget_exactly_at_max_and_one_over, t9c_single_oversize_row_emitted_alone | AC4/AC5 | 3 | fail ImportError | yes |
| T10 | test_t10_register_table_caption (3), t10b_register_table_continued_keeps_register | AC4 | 4 | fail ImportError | yes |
| T11 | test_t11_register_block (section_header + caption), t11b_register_split_heading_repeated, t11c_register_budget_exactly_at_max_and_one_over | AC4/AC5 | 4 | fail ImportError | yes |
| T12 | test_t12_text_packing_toward_target, t12b…t12f | AC5 | 6 | fail ImportError | yes |
| T13 | type-class matrix (max/target 13+13, target>max, counter 5, wrapper 6, heading 5, model name 4, parsed_path 5, out_dir 4, chunk_file entry path 11, str paths) + malformed → ChunkError (26) | AC5/L1/AC1 | 94 | fail ImportError | yes |
| T14 | test_t14_chunk_file_writes_jsonl_and_stats, t14b missing/invalid file, t14c no partial JSONL, t14d None counter, t14e CLI report, t14f exit codes | AC1/§8 | 6 | fail ImportError | yes |
| M1–M10 | m1 input not mutated, m2 caption once, m3 embedded markers, m4 nested groups, m5 unicode, m6 empty/furniture-only, m7 non-word counter, m8 no heading, m9 numeric table kept, m10 pages from prov | matrix | 10 | fail ImportError | yes |
| S1 | test_s1_nxp_table_628_merged_header_repeated, s1b_nxp_table_626_merged_across_running_header | AC4 | 2 | fail ImportError | yes |
| S2 | test_s2_nxp_table_629_cfg_register_table | AC4 | 1 | fail ImportError | yes |
| S3 | test_s3_noise_strings_absent (nxp, esp) | AC2 | 2 | fail ImportError | yes |
| S4 | test_s4_nxp_sections_without_running_headers | AC2/AC3 | 1 | fail ImportError | yes |
| S5 | test_s5_esp_uart_conf0_register, s5b_esp_register_continuation_merged_one_block | AC4 | 2 | fail ImportError | yes |
| S6 | test_s6_esp_uart_register_summary_table | AC2/AC4 | 1 | fail ImportError | yes |
| S7 | test_s7_metadata_pages_ids_budget_determinism (nxp, esp) | AC1/AC5 | 2 | fail ImportError | yes |
| S8 | test_s8_esp_table_26_5_1_merged_contd_captions (extra AC4 real-data check) | AC4 | 1 | fail ImportError | yes |
| L1 | test_l1_real_tokenizer_budget (nxp, esp), marker `integration` (laptop) | AC5 | 2 | fail ImportError | yes |

**3-run summary** (identical in every run):
- unit: exit 1, `152 failed`, all `ImportError: cannot import name 'chunk' from 'ingest'`
- samples: exit 1, `12 failed, 2 deselected`, all ImportError
- integration: exit 1, `2 failed, 12 deselected`, all ImportError

Every test is red; there are no green controls among the locked tests. Evidence: `evidence/tester/red-{unit,samples,integration}-run{1,2,3}.{xml,txt}`.

**Default suite** with the new `addopts`:
- result: `152 failed, 90 passed, 24 deselected`
- all 90 baseline IDs still pass; the only new IDs are the 152 unit tests; the 24 deselected are samples, integration and the 10 old integration tests
- evidence: `evidence/tester/red-default-suite.xml`

**Probes** (`python -I docs/plans/pcheck.py probes`): 8 parsing PASS; the 5 new chunking probes FAIL (1) with `DEFECT: cannot import ingest.chunk`. That's the expected result on Base.
- `probe_import_light`: `import ingest.chunk` loads no docling/tokenizers/fastembed
- `probe_l1_type_matrix`: 118 L1 cases on all entry paths, including the CLI
- `probe_malformed_documents`: 39 malformed documents → ChunkError
- `probe_table_merge_matrix`: 18 ordering permutations × 2 budgets
- `probe_random_invariants`: 80 seeded random documents + 1 large document

**Test validation (not part of the deliverable).** A throwaway oracle implementation was written from the ACs in `/tmp/oracle`, outside the repo; it was never added to the repo or shown to the Coder.
- Unit and sample tests: all pass on it.
- Unit tests kill 26/26 seeded mutants. Two assertions were added after mutation (register continuation merged into one chunk; only a lone paragraph may exceed target), plus S5b.
- Probes pass on it, except `probe_malformed_documents`, where the unhardened oracle raises KeyError (gaps in the oracle, not in the probe).

**Interpretations the tests encode** (from the plan text; challenge via CR if the Coder disagrees):
1. **Packing:** a text chunk above `target_tokens` holds a single paragraph, and no chunk could have absorbed the next paragraph of its section and stayed ≤ target.
2. **Section ancestry** is by number prefix; a non-ancestor sibling (7.3) is not kept above 7.4.2.
3. `chunk_id` sequence starts at 0 or 1 and is consecutive.
4. An oversize text chunk is a single sentence; an oversize table chunk is a single row.
5. **Table rendering format is not asserted:** only cell texts, caption once per piece, header once per piece.
6. A register heading with label `caption` (not a picture caption) opens a register (plan §3: "sometimes caption").
7. An empty document returns `[]` and writes an empty JSONL.
8. `int` subclasses are rejected (L1 "exact int").
9. `load_token_counter` validates `model_name` before importing a tokenizer.
10. **CLI:** a non-integer `--max-tokens`/`--target-tokens` is an argparse error (exit 2, `SystemExit(2)` accepted, as in `ingest.parse`); a missing file → 1.
11. **Monkeypatching:** the CLI tests patch `chunk.load_token_counter` and `chunk.chunk_file` as module attributes. So `chunk_file` must call `load_token_counter` through the module, and `main` must call `chunk_file` through the module (normal Python name lookup).

**Red scope:** `python -I docs/plans/pcheck.py scope docs/plans/2026-12-04-chunking --phase red` → `Red scope OK (3 allowed paths)`, exit 0.

**Constraints:** `pcheck.py constraints` → `2510 added lines, 0 secret hits, 2 review hits` (both are `tempfile` in `probe_l1_type_matrix.py`, which uses a temp dir for chunk_file/CLI outputs), exit 0. No vendor document text appears in `tests/test_chunk.py` or the probes.

**Lock:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/DEV_PIPELINE.md` → `Locked 19 file(s) (lock c9a05b2fa806)`. The locked files are plan.md, DEV_PIPELINE.md, pcheck.py, pyproject.toml, the 2 test files and 13 probes. `verify-snapshot` → `Snapshot OK (19 locked, lock c9a05b2fa806)`.

**lock c9a05b2fa806**

**Change request:** CR-1 in `pipeline.md` covers plan gaps found on the real samples. It does not block Build: no locked test depends on its answers.

## Red, amendment 1

Context: CR-1, which the user decided as "fix all five now". I re-read `plan.md` except §6: §2 AC2/AC3/AC4, §3, §7 rows T15–T19 and S8x, and §10 amendment 1.

### New sample ground truth (ESP, checked against the file)

- **Picture-caption register headings:** `Register 26.7. UART_CLKDIV_REG (0x0014)` (`pictures/9`) and `26.8 UART_RX_FILT_REG` (`pictures/10`) on p955. The same holds for 26.1/26.2 (p947), 26.3 and 26.5 (first page), 26.6 (p954), and 26.13/26.14 (p959).
- **Registers in the sample:** all 17 (26.1–26.17) have field text. S8x asserts the full name→address map.
- **p958 bit grid:** `tables/10` (2×7) comes after `pictures/13`, and 6 cells have `column_header: true`. Row 0 is `31 6 5 4 3 2 1 0`; the last row ends `0 Reset`.
- **p956 bit grid:** its reset row contains `3` (a multi-bit reset value). The reset-row check must therefore accept any digits.
- **ESP boilerplate:**
  - `Cont'd on next page` appears 3× as table children (inside groups, p938–940).
  - `Espressif Systems ESP32-S3 TRM (Version 1.8)` and `Submit Documentation Feedback` appear as whole body items on p950.
  - `Submit Documentation Feedback UART_RXFIFO_FULL_INT_CLR …` is merged into one item on p953. In Docling's reading order this item sits inside the UART_INT_ENA_REG block, so S8x asserts only that the field text survives in some register chunk.
- **NXP Table 629:** p640–642 (S2 and S8x).

### Added and changed tests

| ID | Test(s) | AC | Cases | Whole class covered |
|---|---|---|---|---|
| T15 | test_t15_register_heading_on_four_pages_not_a_running_header ×4, test_t15b_table_and_figure_captions_repeated_on_three_pages_kept | AC2/AC3 (CR-1a) | 5 | register heading on 4 pages with each label (section_header / caption / text / picture caption), large and small budget; table caption continued over 4 pages; figure caption on 3 pages |
| T16 | test_t16_esp_noise_strings_removed_everywhere ×5 | AC2 (CR-1b) | 5 | each of the 4 strings plus a different TRM version: as a whole item, as a direct table child, as a child of a group under a table, and merged at the start / middle / end of a field and at the end of a paragraph; the remaining text is kept |
| T17 | test_t17_bit_grid_dropped_whatever_header_flags ×5 | AC2 (CR-1c) | 5 | header flags none / partial / all × picture between yes / no; a normal headed table inside the register block is kept |
| T18 | test_t18_register_heading_any_label_opens_register ×16 | AC3 (CR-1d) | 16 | 4 opening labels × 4 repeat labels; diagram text excluded; no leak into the previous or next register |
| T19 | test_t19_merge_rule_own_caption_never_merged ×6 | AC4 (CR-1e) | 6 | own new caption → not merged (also when the first part is captionless, and with a running header between); captionless same header → merged; `…continued` and `- cont'd` captions → merged |
| S3 (changed) | test_s3_noise_strings_absent | AC2 | 2 | forbidden list extended with `Cont'd on next page`, `Submit Documentation Feedback`, `Espressif Systems`, `ESP32-S3 TRM (Version` |
| S8x | test_s8x_esp_registers_any_label_bit_grids_noise, test_s8x_nxp_table_629_spans_640_642 | AC2–AC4 | 2 | all 17 ESP registers with addresses; UART_CLKDIV_REG is its own chunk on p955; UART_RX_FILT_REG holds UART_GLITCH_FILT_EN; no bit grid (no table chunk on p947–960); boilerplate gone, merged field text kept; NXP 629 spans p640–642 |

### Probes

- **`probe_random_invariants.py`:**
  - The 2-page cap is lifted: a register can now continue 0–3 times, so it spans up to 4 pages.
  - Register-heading labels are random (section_header / caption / text / picture caption).
  - Bit grids get random header flags and an optional picture before them.
  - ESP boilerplate is merged into field text.
  - The leak check covers the new strings.
- **`probe_table_merge_matrix.py`:** adds 4 own-new-caption cases (not merged), for 22 permutations in total.
- The other probes are unchanged.

### Validation

The throwaway oracle was rebuilt in /tmp with amendment 1 applied and has been deleted again.
- 189 unit and 14 samples pass; all 5 chunking probes pass.
- 8 amendment-specific mutants are each killed by at least one locked test or probe:
  - no register exemption
  - no caption exemption
  - no ESP noise list
  - whole-item-only noise removal
  - old bit-grid rule
  - picture caption not treated as a register heading
  - only heading labels treated as register headings
  - merging tables that have their own caption

### Red, 3× (fresh `--basetemp` each)

- `python -m pytest tests/test_chunk.py`: exit 1, **189 failed** (152 + 37 new), all `ImportError: cannot import name 'chunk' from 'ingest'`, identical in all 3 runs.
- `python -m pytest -m samples tests/test_chunk_samples.py`: exit 1, **14 failed, 2 deselected** (12 + 2 S8x; S3 changed), all ImportError, identical 3×.
- `python -m pytest -m integration tests/test_chunk_samples.py`: exit 1, 2 failed (ImportError), 3×.
- Evidence: `evidence/tester/red-a1-{unit,samples,integration}-run{1,2,3}.*`
- Probes on Base: 8 parsing PASS; 5 chunking FAIL with `DEFECT: cannot import ingest.chunk`, as expected.

### Checks

- Red scope: `Red scope OK (3 allowed paths)`, exit 0.
- Constraints: `2815 added lines, 0 secret hits, 2 review hits` (the existing `tempfile` lines), exit 0.
- Vendor text: T16 and the random probe contain the four ESP boilerplate strings verbatim, because plan AC2 (amendment 1) names them as noise patterns. They are page boilerplate, not document content. All other unit and probe data stays synthetic.

### Re-lock

- Command: `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/2026-12-04-chunking/plan.md tests/test_chunk.py tests/test_chunk_samples.py docs/plans/_probes/chunking/probe_random_invariants.py docs/plans/_probes/chunking/probe_table_merge_matrix.py --replace`
- Files replaced: plan.md, the 2 test files, and the 2 probes.
- Result: `Locked 19 file(s) (lock d9d8dcbf7205)`. `verify-snapshot` → `Snapshot OK (19 locked, lock d9d8dcbf7205)`.

**lock d9d8dcbf7205** (supersedes c9a05b2fa806)

## Verify, attempt 1

Tester (verify), 2026-12-04. Fresh agent; trusted only receipts produced here. Base `0eb5ebc96af9b7b10c263ba606749908058e140e`; expected lock from the brief: `d9d8dcbf7205`. Python 3.13.18; `tokenizers` not installed, no HF access. Evidence: `evidence/tester-verify/`.

**Verdict: FAIL**: 2 major findings (V1-1, V1-2) and 1 minor (V1-3). Every locked test, probe and suite check passes. Both majors are gaps the current plan text allows, so fixing them needs a user decision (CR-2 in `pipeline.md`).

### Checks (in §7 order)

| Step | Command | Exit | Result |
|---|---|---|---|
| 1 anchor | `python -I /tmp/vanchor_*/anchor.py docs/plans/2026-12-04-chunking d9d8dcbf7205` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock d9d8dcbf7205, 19 files)` |
| 1 verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (19 locked, lock d9d8dcbf7205)` |
| 2 locked unit ×3 | `python -m pytest tests/test_chunk.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `189 passed` each; per-ID outcome hashes identical (`2beccf8ee3`) |
| 2 locked samples ×3 | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `14 passed, 2 deselected` each; hashes identical (`ea665a37c2`) |
| 2 integration | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/16 tests collected` (`test_l1_real_tokenizer_budget[nxp]`, `[esp]`); not run (laptop only) |
| 3 focused set | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider --basetemp <fresh>` | 0 | `279 passed` (no lint/type check in this project) |
| 4 probes (existing) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (13 passed)` |
| 4 probes (with 3 new) | same | 0 | `Probes OK (16 passed)` |
| 4 lock new probes | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking --add` | 0 | `Locked 22 file(s) (lock f6a318eff2ed)`; verify-snapshot OK; anchor re-run with `f6a318eff2ed` → `ANCHOR OK (lock f6a318eff2ed, 22 files)` |
| 5 full suite | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml .../verify-full.xml` | 0 | `279 passed, 26 deselected`. Reconciled by ID against `evidence/tester/baseline.xml`: all 90 baseline IDs are present and pass, and the only new IDs are exactly the 189 locked unit IDs, all passing |
| extra | `pcheck.py scope` / `constraints` | 0 / 0 | `Scope OK (6 allowed paths)`; `0 secret hits, 4 review hits` (all `tempfile` in Tester probes: l1_type_matrix ×2 and the new counter_return_contract) |

### New probes (locked, synthetic only, each < 0.2 s)

Each one was mutation-checked against a patched copy of `ingest/chunk.py` in `/tmp/mut`, outside the repo. All 5 mutants were killed.

- `probe_page_citations.py` (AC1 citations): over 60 random docs × 2 counters × random budgets, every chunk's `page_start`/`page_end` equals the page span of the units it holds. The units cover multi-page provenance, merged tables, registers continued across pages, and the heading page in a register's first piece. Kills: `hi` taken from the first unit; heading page ignored.
- `probe_section_paths_random.py` (AC3): 80 random valid outlines × 2 budgets. They include skipped levels, returns to shallower levels, non-numbered leaf headings, and a running header on ≥3 pages. Each `section_path` must equal an independent numbering oracle; no path or text may contain the running header; no chunk may cross a section. Kills: no non-prefix pop; leaf not replaced.
- `probe_counter_return_contract.py` (fail loudly): a counter returning `bool`, `float`, `None`, `str`, a negative number or an int subclass, or one that raises, must make both `chunk_document` and `chunk_file` fail loudly and leave no JSONL or temp file. A counter returning 0 is still valid. Kills: unchecked counter return type.

The uncovered class these probes target is noted in each docstring. The existing random probe uses unique tokens, so it never checked page citations, a section oracle, or the counter's return value.

### Findings

Reproduction for every finding: `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify/repro_v1.py` (exit 1; output in `repro_v1.txt`). It is synthetic, except for one real-sample check that reads the git-ignored `data/parsed/`.

**V1-1 (major): register fields attributed to the wrong register on the real ESP sample.**
- What happens: 16 of the 20 `UART_INT_CLR_REG` (0x0010) fields are emitted in `UART_INT_ENA_REG` chunks with `register_address 0x000C`. Chunk `esp32s3-trm-00032` (p953–954) holds `UART_RXFIFO_FULL_INT_CLR`, `…_TXFIFO_EMPTY_INT_CLR`, …, `UART_RS485_PARITY_ERR_INT_CLR`. `UART_INT_CLR_REG` keeps only 4 fields.
- Ground truth: the field names in each register's bit-diagram picture children. Every other register that has a diagram matches exactly: FIFO, MEM_CONF, INT_RAW, CLKDIV, RX_FILT, SWFC_CONF0/1.
- Cause: Docling merged the p953 footer `Submit Documentation Feedback` with the p954 field list into one text item, `texts/497`, with prov `[953, 954]`. That item precedes the p954 heading picture (`pictures/8`, `Register 26.6. UART_INT_CLR_REG (0x0010)`) in body order. The chunker follows body order (AC1), so the fields land in the open INT_ENA block. This breaks AC4 ("one register chunk per register heading, made of the heading plus its field-description list"). Retrieval for any `*_INT_CLR` field would cite the wrong register and address.
- The Red S8x test knowingly asserts only that the text survives in *some* register.
- Reachability: real sample, through `chunk_document`, `chunk_file` and the CLI.
- Fix direction (needs a plan decision, because it goes beyond pure reading order): use `prov[].bbox`. A fragment on a page that holds a register heading, and that lies below that heading (here the fragment top is 615 and the heading picture spans 760–631, BOTTOMLEFT), belongs to that heading's register. Alternatively, split such multi-page items per page fragment and place each fragment by geometry.

**V1-2 (major, full-document reach): the ≥3-page running-header rule silently drops real body content.**
- What happens: any non-exempt text with identical normalized content on ≥3 distinct pages is removed. The repro loses ESP-style split field parts `0: Not add`, `1: Add` and `(R/W)` (the field's access type) in 3 registers on 3 pages, and the procedure step `Enable the interrupt in the NVIC.` repeated in 3 sections.
- On the samples nothing real is lost yet. The candidates are only on 2 pages: NXP `Enable the USART interrupt in the NVIC.` (p635); ESP `The abbreviations given in Column Access are explained in Section Access Types for Registers.` (p944, p945); ESP p960 `0: Not add` / `(R/W)` on one page.
- On the full documents, which plan §5 has the user chunk after acceptance, these will reach 3 pages.
- AC2 authorizes removing *running headers*, and these are not running headers. §3 rule 12 forbids silent filtering, and nothing counts the dropped items in the stats.
- Plan §9 lists this risk, but its mitigation (exempt numbered headings) doesn't cover it. T4's "any label" wording is why the Coder could not narrow it (impl-log, "Noticed").
- Reachability: `chunk_document`, `chunk_file` and the CLI on any document where a short repeated phrase spans ≥3 pages.
- Fix direction (plan amendment):
  - Make a candidate count only where it is the first or last body element of its page (true running headers sit at page edges; check whether the NXP `Chapter 34:` items do), and/or require that it occurs on a large share of the document's pages.
  - Never drop text inside a register block or list.
  - Report a `dropped_running_headers` count in the stats.

**V1-3 (minor): an all-numeric data table inside a register block is dropped as a bit grid.**
- What happens: inside a register block, `_is_bit_grid` accepts any digits in row 0 and any digits in the last row, so a value table (row 0 `0 1 2`, last row `9600 19200 115200`) is silently discarded. So is a 2×2 numeric table with header flags.
- AC2 (CR-1c) says row 0 must be bit numbers and the last row reset values.
- Reachability: direct API, chunk_file or CLI, for an ESP-style register block containing a numeric table. Not seen in the samples.
- Fix direction: require row 0 to hold bit positions 0–63, descending left to right, and the last row to end in `Reset` or hold reset values.

### Quality observations on the real samples (not defects against the ACs)

Both samples were chunked and every chunk was inspected. Dumps were made outside the repo.

- No unexpected loss:
  - Every non-heading body text item is present in some chunk, except the running headers (NXP `Chapter 34: …USARTs` ×19, `UM11126` ×3).
  - Every source table row is emitted, except the 2 ESP bit grids (p956, p958).
  - There are no empty or near-empty chunks.
  - The only text repeated across chunks is text the source genuinely repeats.
- Section paths are right throughout. Examples:
  - `34.6 Register description › 34.6.x …`
  - `26.7 Registers › 26.7.1 UART Registers`
  - `26.5 Programming Procedures › 26.5.1 Register Type › 26.5.1.1 …`
  - The chapter-start chunks (NXP p630, ESP p935) have an empty path, because their heading lies outside the slice.
- Slice residue (already noted by the Coder): `lpc55s6x-um-00005` (p631–632, path `33.7.8 Automatic operation`) is only `Chapter 33: … I 2 C-bus Interfaces / Rev. 1.8 - 24 October 2019 / User manual`, and `-00000` starts with the Chapter 33 caption. Expected to go on full documents.
- Merged-cell section rows are repeated per column, which wastes tokens. Example: `Registers for the USART function: | ×6` in Table 628.
- NXP Table 624: the continuation part's differing header rows are kept as data rows (the Coder's interpretation 1).
- Table footnote `[1] RO = Read-Only, R/W1C = Write 1 to Clear.` is a separate 34-token text chunk (`-00036`), not attached to Table 631.
- ESP Docling merges several fields into one item, e.g. INT_ST/INT_ENA `… (RO) UART_TXFIFO_EMPTY_INT_ST …`. Field-level splitting can't happen inside those, but they fit the budget here.
- Nits:
  - Noise regexes are case-insensitive and apply mid-sentence. `… continued from the previous page of …` in prose would be cut. AC2 requires that for the ESP strings, not for lowercase prose.
  - A `…continued` table that skips a page (a full-page figure between) is not merged and gets a second `table_id`. This is literal AC4 ("next page").
  - A heading such as `32 kHz oscillator` is level 1 by the `section_level` spec and resets the path (A5 in exploration). Spec-conformant, but worth watching on full documents.
  - Parameterized ESP register headings such as `Register 6.2. X_PINn_REG (n: 0-48) (0x0074+4*n)` are not recognized as registers: their fields become text under a leaf section of that name. They aren't in the samples; check them on the full TRM.

### Lock

**lock f6a318eff2ed** (supersedes d9d8dcbf7205; adds the 3 Verify probes).

## Regressions + red, amendment 2

Tester (red), 2026-12-04. Inputs re-read: `plan.md` except §6, including §10 amendment 2 (AC2, AC3, new AC6, §7 T20–T25 and S9); `test-report.md` §Verify, attempt 1; `pipeline.md` CR-2. Trusted lock on entry: `f6a318eff2ed`, which `verify-snapshot` confirmed. The only differing file was `plan.md`, amended by the Orchestrator.

### Ground truth checked in the samples

- **ESP UART_INT_CLR_REG (0x0010), V1-1:**
  - The 20 field names come from the p954 bit-diagram picture (`pictures/8` children).
  - 16 of them are in `texts/497`, whose prov is p953 charspan [0,29] (`Submit Documentation Feedback`, bbox t=40) and p954 charspan [30,1404] (t=615).
  - That item precedes `pictures/8` in body order. The picture spans t=760 to b=631 and its caption `Register 26.6. UART_INT_CLR_REG (0x0010)` sits at t=782, both above the fragment.
  - The other 4 fields are on p955 (`texts/576–579`).
  - Each name occurs exactly once in that source text, and none occurs in the INT_ENA region.
- **NXP Table 629 grid:**
  - `0|ENABLE||USART Enable.|0`, `0|ENABLE|0|Disabled…`, `0||1|Enabled…` (the merged symbol is empty on the third row).
  - `1|-|-|Reserved…`, `3:2|DATALEN||Selects the data size…|0` with values `0x0..0x3`, and `31:24|-|-|Reserved…`.
  - Merged cells are single Docling cells with `col_span` 6 (Table 628 section rows) or `row_span` 3/2 (bit, symbol).
- **ESP UART_CONF0_REG:** the source item is `UART_PARITY_EN Set this bit to enable UART parity check. (R/W)`. p958 has `UART_SEND_XON … (R/W/SS/SC)`.
- **No `|`** in any cell or text of either sample.
- **NXP running headers,** for CR-3:
  - `Chapter 34:` (19 pages) is the first or last body element in reading order on only 12 of them. On 632, 633, 636–639 and 643 it comes after the page's section heading or `UM11126`.
  - By bbox it is the topmost body element on 16 pages. On the other 3 (632, 637, 650) only `UM11126` is above it, and that is itself a running header.
  - `UM11126` (3 items) is topmost on its pages.
  - Expected `dropped_running_headers` on NXP: 22.

### New tests (locked)

| ID | Test(s) | AC | Cases | Class covered |
|---|---|---|---|---|
| T20 | test_t20_multi_page_fragment_goes_to_register_by_page_position | AC3/AC4 (V1-1) | 6 | heading label section_header / picture caption × (item before heading in reading order, fragment below) / (item after heading, fragment below; its p1 fragment must go back to the p1 register) / (item before heading, fragment above → stays with p1 register); budgets 1000 and 40; furniture string inside the fragment removed; page citations per fragment |
| T21 | test_t21_running_header_only_at_page_edges | AC2 (V1-2) | 6 | first on every page → dropped; first/last mix → dropped; middle → kept; edge on only some pages → kept; inside a register block → kept; inside a list group → kept; `stats['dropped_running_headers']` exact (int). Repeated text is the real `0: Not add`. The bbox geometry follows reading order, so both readings agree. |
| T22 | test_t22_bit_grid_vs_numeric_tables_in_register | AC2 (V1-3) | 14 | 3 true bit grids (ESP shape, a second shape, reset digits without `Reset`) dropped; ascending values, a text last row, values over 63 and a 2×2 data table kept with every cell; × header flags off/on |
| T23 | test_t23_generic_table_as_list_lines (single, continued), test_t23b_… | AC6 | 3 | exact `- H: v; H: v` lines; empty cell omitted; a real merged cell (`col_span` = n, as Docling exports it) written once; a non-adjacent repeat kept; caption line on top of every piece, suffix removed; split rows whole and once |
| T24 | test_t24_register_table_one_line_per_field (Bit/Symbol, BITS/Name, lowercase), t24b split, t24c extra column | AC6 | 5 | exact field lines; value options in source order (1 before 0); `Bits` for ranges; reserved rows `- Bit 1: Reserved. <rest>` and `- Bit(s) 7:4: Reserved.`; merged symbol resolved; caption repeated on split pieces; field lines never split; an extra Access column value kept on its field line |
| T25 | test_t25_esp_field_list_lines, t25b split | AC6 | 2 | `(R/W)`, `(RO)`, `(WT)`, `(WO)`, `(R/W/SS/SC)`; earlier parentheses kept; no access → `- NAME: desc`; footer prefix removed; heading line on every split piece; fields in order, once |
| S9 | test_s9_esp_int_clr_fields_by_page_position, test_s9_nxp_register_and_generic_tables_as_lists, test_s9_esp_field_lines_access_format | AC2–AC6 | 3 | all 20 INT_CLR fields once in UART_INT_CLR_REG, none in INT_ENA, pages 954–955; NXP ENABLE / DATALEN / PARITYSEL / reserved lines and all 17 CFG symbols once; Table 628 generic line for FIFOINTENSET; merged section row once; no `|` grid; NXP `dropped_running_headers == 22`; ESP heading-first and the exact UART_PARITY_EN / UART_SEND_XON lines |

### Existing locked tests and probes changed (approved by amendment 2, AC6/AC3)

None of these edits weakens an assertion. Each replaces a grid-format or invalid-input assumption with the amended contract.

- **`tests/test_chunk.py`:**
  - **T8** (`test_t8_continued_table_merged`, 2 places): `c.text.count("HdrName") == 1` (a grid header row) becomes `assert_list_rows`: no `|` row, and every row line is `- HdrName: ROW_…; HdrOffset: …; HdrNotes: …`.
  - **T9 / T9b** (`_assert_table_pieces`): the per-piece header-cell count becomes: caption is line 1, `assert_list_rows`, and each row's exact AC6 line appears exactly once.
  - **T11b:** field order searched as `- <field> (R/W): Set` instead of `<field> Set`.
  - **T16:** the 4 merged field texts are checked by name plus description text, and the two single-field items by their exact AC6 line, instead of the raw `NAME desc (R/W)` string.
  - New helper `assert_list_rows`.
- **`tests/test_chunk_samples.py`:**
  - **S2:** `"Symbol" in text and "Reset Value" in text` becomes: line 1 is the caption, and every other line starts `- Bit ` or `- Bits `.
  - **S5:** the raw `UART_PARITY_EN … (R/W)` string becomes the exact AC6 line.
  - **S8x:** `UART_RXFIFO_FULL_INT_CLR Set this bit to clear` becomes `- UART_RXFIFO_FULL_INT_CLR (WT): Set this bit to clear`.
- **`probe_table_merge_matrix.py`:** "header exactly once per piece" becomes "no `|`; every row line is `- <Hdr0>: R…` with the header once".
- **`probe_page_citations.py`** (a Verify probe):
  - Multi-page paragraphs now carry real per-page charspans split at a sentence boundary, plus real bboxes. They used to have `[0,0]` charspans and `{}` bboxes, which amendment 2's split-by-charspan can't represent. Each fragment's tokens cite their own page.
  - Added a no-loss check: every paragraph token appears exactly once.
- **`probe_random_invariants.py`:** adds the V1-2 class. A repeated `0: Not add` item is inserted inside register blocks across many pages, and its exact kept count is checked.

### Validation (outside the repo)

My independent oracle was rebuilt in `/tmp` with amendment 2 applied, then deleted. Its running-header rule is geometric: an item counts as at the page edge if no non-candidate element lies above it, or none below. That is the only rule that satisfies both T21 and the locked S4.
- 225 unit and 17 samples pass on it.
- page_citations, the merge matrix and random invariants pass on it.
- 19/19 amendment-2 mutants are killed, each by at least one locked test or probe:
  - V1-1: no move, no backward move, no split
  - V1-2: old rule, register ignored, list ignored, stats off
  - V1-3: any digits, ascending accepted
  - AC6: empty cells kept, no merged-cell collapse, grid output, values sorted, always `Bit`, raw reserved text, extra column dropped, no access move, no caption repeat, no heading repeat
- Two test bugs were found and fixed through the oracle before locking:
  - T21 used an identifier-like repeated string that AC6 would rewrite as a field line.
  - T23's merged row was not a real Docling merged cell.

### Red on the current build (Coder's `ingest/chunk.py`, sha256 `bcab0b93…`, untouched)

3 serial runs, each with a fresh `--basetemp`; per-ID outcomes are identical in all 3.

- **`python -m pytest tests/test_chunk.py`:** exit 1, **39 failed, 186 passed**. All 39 are assertion failures showing the missing behaviour. T21's missing stats key is an explicit assertion.
  - **Failing:**
    - new: T20 ×4, T21 ×6, T22 ×6, T23 ×2, T23b, T24 ×3, T24b, T24c, T25, T25b
    - changed: T8 ×5, T9, T9b, T11b, T16 ×5
  - **Green controls** (class cases the current build already handles): T20 `before-above` ×2; T22 true-bit-grid ×6 and `text-last-row` ×2.
  - **Still green:** all 176 unchanged tests.
- **`python -m pytest -m samples tests/test_chunk_samples.py`:** exit 1, **6 failed, 11 passed** (all assertions).
  - Failing: S2, S5, S8x-esp (changed); S9 ×3 (new).
  - Still green: S1, S1b, S3 ×2, S4, S5b, S6, S7 ×2, S8, S8x-nxp.
- **Probes** (`pcheck.py probes`): 13 pass. 3 fail for the intended reason:
  - `probe_page_citations`: text pages (7,8) ≠ (7,7), because the fragment isn't split yet.
  - `probe_random_invariants`: `0: Not add` kept 0× of 7 (V1-2).
  - `probe_table_merge_matrix`: grid rows instead of list lines.
- **Evidence:** `evidence/tester/red-a2-{unit,samples}-run{1,2,3}.{xml,txt}`.

### Checks

- **Red rule for my files:** I edited only Tester-owned files (the 2 test files) and 3 probes. `git status` shows `ingest/chunk.py`, `.gitignore` and `README.md` as the Coder's Build changes. `ingest/chunk.py` was last modified at 09:59, before this round. `pcheck.py scope --phase red` therefore lists exactly those 3 Coder files (exit 1, expected after Build), and the full `pcheck.py scope` → `Scope OK (6 allowed paths)`, exit 0.
- **Re-lock:**
  - Command: `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/2026-12-04-chunking/plan.md tests/test_chunk.py tests/test_chunk_samples.py docs/plans/_probes/chunking/probe_random_invariants.py docs/plans/_probes/chunking/probe_table_merge_matrix.py docs/plans/_probes/chunking/probe_page_citations.py --replace`
  - Result: 6 locks replaced; `Locked 22 file(s) (lock 8bafb3bee8db)`. The 3 Verify probes stay locked. `verify-snapshot` → `Snapshot OK (22 locked, lock 8bafb3bee8db)`.

**lock 8bafb3bee8db** (supersedes f6a318eff2ed)

### Not locked (open, see CR-3)

- **The amended V1-2 rule as written contradicts S4/AC2.** "First or last body element of that page (reading order)" keeps NXP `Chapter 34:` on 7 of its 19 pages. T21 locks only cases where reading order and geometry agree; locked S4 still requires the NXP headers to be dropped on all pages.
- **Merged ESP items holding several fields** (e.g. `texts/497`, 16 fields) are not required to be split into one line per field. S9 checks only the first field's line prefix.
- **Equal values in separate `col_span`=1 adjacent cells:** whether they collapse is unspecified, so no test depends on it.

## Plan lock refresh, amendment 3

2026-12-04, Tester. I read amendment 3: AC2 bbox page-edge rule with stacked headers; AC6 multi-field ESP items split one line per field; merged-cell dedup only for `col_span` > 1.

- **Contradictions:** I found no locked test that contradicts it. T16, T20, S8x and S9 are compatible with per-field splitting. T23 uses real `col_span` merges, and no test expects equal unmerged cells to collapse.
- **Interpretation note:** T4, T8/T19 `running`, T10b and `probe_table_merge_matrix` give every item the same default bbox and still require the running header to be dropped. They therefore read "above"/"below" strictly: equal coordinates are not above. Amendment 3's text doesn't state this.
- **Re-lock:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/2026-12-04-chunking/plan.md --replace` → `Locked 22 file(s) (lock d28e5ae4c8c4)`. `verify-snapshot` OK.

**lock d28e5ae4c8c4** (supersedes 8bafb3bee8db)

## Verify, attempt 2

Tester (verify), 2026-12-04. I'm a fresh agent and trusted only receipts I produced here. Base `0eb5ebc96af9b7b10c263ba606749908058e140e`; the expected lock from the brief was `d28e5ae4c8c4`. Environment: Python 3.13.18; `tokenizers` not installed; no HF access. Evidence is in `evidence/tester-verify2/`. Sample dumps contain vendor text, so they stay outside the repo (`/tmp/v2q`).

**Verdict: FAIL.** Three minor defects (V2-1 to V2-3) plus one nit. Every locked test, probe and suite check passes. The fixes for V1-1, V1-2 and V1-3 and the AC6 list format hold on both real samples. The defects are on input shapes the samples don't contain.

### Checks (in §7 order)

| Step | Command | Exit | Result |
|---|---|---|---|
| 1 anchor | `python -I /tmp/anchor.*/anchor.py docs/plans/2026-12-04-chunking d28e5ae4c8c4` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock d28e5ae4c8c4, 22 files)` |
| 1 verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (22 locked, lock d28e5ae4c8c4)` |
| 2 locked unit ×3 | `python -m pytest tests/test_chunk.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `225 passed` each; per-ID outcome hash identical (`866edf7ccc`) |
| 2 locked samples ×3 | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `17 passed, 2 deselected` each; hash identical (`e84eb11412`) |
| 2 integration | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/19 tests collected` (`test_l1_real_tokenizer_budget[nxp]`, `[esp]`); not run (laptop only) |
| 3 focused set | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider --basetemp <fresh>` | 0 | `315 passed` (no lint/type check in this project) |
| 4 probes (existing) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (16 passed)` |
| 4 probes (with 3 new) | same | 0 | `Probes OK (19 passed)` |
| 4 lock new probes | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking --add` | 0 | `Locked 25 file(s) (lock eedabc581b86)`; verify-snapshot OK; anchor re-run with `eedabc581b86` → `ANCHOR OK (lock eedabc581b86, 25 files)` |
| 5 full suite | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml .../verify2-full.xml` | 0 | `315 passed, 29 deselected`. Reconciled by ID against `evidence/tester/baseline.xml`: all 90 baseline IDs present and unchanged; the new IDs are exactly the 225 locked unit IDs, all passing |
| extra | `pcheck.py scope` / `constraints` | 0 / 0 | `Scope OK (6 allowed paths)`; `0 secret hits, 4 review hits` (all `tempfile` in Tester probes) |

**`repro_v1.py` (Verify 1):** it now stops with `ChunkError: #/texts/5: multi-page item text not covered by its charspans`. That is correct under the plan. Amendment 2 splits multi-page items by `prov[].charspan`, and that repro's multi-page item has `[0,0]` on both pages, so no span covers its text. Guessing would break §3 rule 12. The V1-1 class is covered with valid charspans by T20, S9 and the new `probe_fragment_geometry`.

### New probes (locked, synthetic only, each ≈0.1 s)

I mutation-checked them against patched copies of `ingest/chunk.py` in `/tmp/mut`, outside the repo. All 10 mutants were killed: no relocation, TOPLEFT sign, list-marker offset ignored, candidates blocking the edge, top-edge-only, merged cell never detected, equal neighbours collapsed, bit-grid order ignored, values sorted, extras dropped.

- **`probe_fragment_geometry.py`** (AC3 / V1-1 class, 80 cases):
  - multi-page items over 2–3 pages, with `orig` list markers (`· `, `12. `), unicode (µΩ, é, emoji, CJK) and both coord origins, under two counters and two budgets
  - each fragment lands in the register heading above it on its own page, cites that page, and appears exactly once
  - a fragment above its page's heading stays put
  - a numbered heading between heading and fragment makes the fragment section text
  - an ESP-style footer-only first fragment is removed
  - 7 invalid charspan shapes raise `ChunkError`
- **`probe_running_header_geometry.py`** (AC2 / V1-2 class, 32 layouts × both origins):
  - dropped: stacked headers at the top, stacked footers at the bottom, top on some pages and bottom on others, and a header the reading order puts after the body
  - kept on every page: the same text mid-page on one page, a two-column right-column top, a repeat inside a register block, a repeat on only 2 pages, and a stacked line separated from the edge by a non-candidate
  - `stats['dropped_running_headers']` checked exactly through `chunk_file`
- **`probe_ac6_list_edges.py`** (AC6 + AC2 bit grid, 23 cases):
  - generic cells with `;`, `:`, newlines and `- Fake: row` text; empty header names; all-empty rows
  - a real `col_span` merge written once next to equal unmerged cells that are all kept
  - two header rows; a 40-column table under a tiny budget
  - non-reserved register fields with every Value option in source order and extras; tables without a Reset or Description column
  - bit grid vs numeric tables (`x` in the reset row, ascending, >63)

### Findings

Reproduction for all three defects: `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify2/repro_v2.py` (exit 1, output in `repro_v2.txt`). It uses synthetic data only. The samples don't trigger any of them.

**V2-1 (minor): the register-table serializer drops source cells, against AC6 "every source cell value … appears in the output (nothing lost)".**
- What is lost:
  - on reserved rows (symbol `-`/empty/`Reserved`), the `Value` and `Reset value` cells
  - within one field group, every distinct reset value after the first
- Repro: a `Reserved` row with Value `VAL_U4` and Reset `RST_U5`, and a `-` row with Reset `RST_U6`, become `- Bits 3:1: Reserved bits.` and `- Bits 7:4: Reserved. Must be zero.`. `RST_U3`, a second reset on a value row of `ENA`, is also gone.
- Cause: `_register_table_lines` routes reserved-row values to nothing (`if v … and not reserved` / `elif d`), never writes `reset` for reserved groups, and keeps only the first reset (`and not reset`).
- In the samples every NXP reserved row has `-` in Value/Reset, so nothing is lost there. Vendor tables that give reserved bits a reset of `0`/`NA` (common) would lose it silently.
- Reachability: `chunk_document`, `chunk_file` and the CLI, on any table with Bit + Symbol/Name headers.
- Fix direction: write reserved-row reset/value on the reserved line (e.g. `- Bits 7:4 (reset 0): Reserved. …`). The AC6 reserved template doesn't show a reset, so the Orchestrator should confirm the exact wording. Also keep every distinct reset (or emit `Value v` rows with their own reset).

**V2-2 (minor): the running-header rule treats an unknown position as a page edge.**
- What happens:
  - A repeated body sentence with no `prov.bbox`, on 3 pages, is silently dropped even though it sits mid-page in reading order (kept 0/3, counted as 3 in `dropped_running_headers`).
  - The same happens when the candidate has a bbox but its page neighbours don't.
- Cause: `_running_headers.at_edge` returns `True` for `x.top is None`, and ignores neighbours with `top is None`.
- AC2 (amendments 2–3) makes a candidate a running header only if it sits at the edge *by position (`prov.bbox`)*. An unknown position can't satisfy that. The Coder's own design note says "equal or unknown coordinates are neither above nor below", yet the candidate itself is treated as being at the edge.
- Real Docling 2.x output always has bboxes; both samples do (all BOTTOMLEFT). Reachability: direct API, `chunk_file` or the CLI with documents lacking bboxes.
- Fix direction: a candidate with an unknown position, or with any same-page neighbour of unknown position, is not at the edge (keep it). Check the locked tests and probes for items without a bbox first.

**V2-3 (minor): `_fragments` accepts overlapping or out-of-order charspans and duplicates text silently.**
- What happens:
  - Spans `[0,18]` on p1 and `[8,28]` on p2 emit `three four` twice.
  - Prov order p1, p2, p1 merges p1's spans into `[0,26]`, so p1's fragment also holds p2's text, with a wrong page citation and the text duplicated.
- The coverage check catches gaps but not overlaps, which is against §3 rule 12 (fail loudly).
- Not seen in the samples (one multi-page item, spans `[0,29]`/`[30,1404]`). Reachability: direct API with such provenance.
- Fix direction: raise `ChunkError` when spans overlap or a page's spans aren't contiguous.

**Nit (V2-4):** `_height` compares BOTTOMLEFT heights with negated TOPLEFT `t` values. Items on one page with *different* origins are therefore compared wrongly: a fragment low on the page stays with the previous register. The page height is available (`document.pages[n].size.height`), so this could be normalized or rejected loudly. Both samples and normal Docling exports use one origin.

### Real-sample quality (both samples chunked; every chunk read)

Counter `len(text)//4+1`, defaults 512/350.
- NXP: 57 chunks (31 text / 26 table), max 504, `dropped_running_headers=22`.
- ESP: 45 chunks (19 text / 6 table / 20 register), max 512, 0 dropped.

- **Right register per field:**
  - All 20 `UART_INT_CLR_REG` fields are in `UART_INT_CLR_REG` (p954–955), none in INT_ENA.
  - Each of the 17 ESP registers holds exactly its own fields; `UART_CONF0_REG` spans p956–957.
  - Multi-field Docling items are split one line per field. The p960 `0: Not add / 1: Add` parts are folded into `UART_DL0_EN`/`UART_DL1_EN`.
- **No furniture:** there's no `Chapter 34:`, `UM11126`, legal footer, `GoBack`, `Cont'd`, `Submit Documentation Feedback` or `Espressif Systems` in any chunk, and no bit grid chunk.
- **Nothing lost** (independent checks, `/tmp/v2q/noloss*.py`):
  - Every non-empty table cell of both samples appears in its table's chunks, except the NXP register-table header labels (`Symbol`, `Reset Value`, `Description`), which the AC6 field format expresses structurally, and the 2 ESP bit grids.
  - Every word of every body text item appears in the output, except the 22 running headers and the empty `34.1 How to read this chapter` heading. That heading has no body in the source, so no chunk carries it in its path.
- **List lines are sensible:**
  - NXP register tables, e.g. `- Bits 3:2, DATALEN (reset 0): Selects the data size… Value 0x0: 7 bit Data length. …`; extras such as `Access [1]: RO.` and `Access: R/W.`; reserved lines.
  - Generic tables, e.g. `- Name: CFG; Access: R/W; Offset: 0x000; …`; the Table 628 merged section rows are written once (`- Registers for the USART function:`).
- **Quality notes (not defects against the plan):**
  - **Field-name heuristic:** any item that starts with an identifier holding `_` or a digit opens a new field. A synthetic register continuation item `I2C mode when APB_CLK is selected. (R/W)` becomes a bogus field `- I2C (R/W): …`, and the real field before it loses its access type. Not in the samples. On the full TRM a description split across a page break whose second item starts with a field reference would be misfiled. Worth a check in the full-document report.
  - **Running header inside a register block:** a body-layer running header that occurs once inside a register block is kept on all its pages, per AC2's literal "never inside a register block", and gets appended to field descriptions. Not in the samples (ESP headers are furniture).
  - **Docling quirks carried through verbatim:**
    - NXP Table 624: the continuation part's header rows read as data.
    - NXP Table 629 bit 15 `Value 0 1: Normal operation. Loopback mode.`
    - ESP 26.5-1 rows with an empty Register cell (`- Field: UART_BIT_NUM`).
    - ESP register-summary section rows (`- Name: FIFO Configuration`) aren't real merged cells.
    - The ESP summary tables have no caption, so their pieces have no caption line.
  - **Slice residue:** the Chapter 33 caption, `Rev. 1.8 …` and `User manual` sit under `33.7.8`, as noted in Verify 1.
  - **Token budget:** the largest chunks reach exactly 512 under the fake counter (ESP INT_RAW piece). The real tokenizer check (L1 integration) must run on the laptop.

### Lock

**lock eedabc581b86** (supersedes d28e5ae4c8c4; adds the 3 Verify-2 probes).

## Regressions for V2-1..V2-3 (amendment 4)

Tester, 2026-12-04, at the Orchestrator's request (§7.6) before fix round 2.
- **Trusted lock on entry:** `eedabc581b86`. The anchor check reported a mismatch, and `verify-snapshot` listed only `plan.md` as changed: that is the Orchestrator's amendment 4.
- **Inputs read:** plan AC2 (V2-2), AC3 (V2-3), AC6 (V2-1) and §10 amendment 4.

### Reading of amendment 4 the tests encode

- **V2-1:**
  - Reserved lines keep `(reset <r>)` and `Value <v>`. Placement is not asserted, because the amendment doesn't fix it. Only these are asserted:
    - exactly one line per reserved row
    - each kept cell exactly once on that line
    - the description text present
    - no `(reset -)` and no `Value -`
  - Field lines must start `- Bit <b>, <SYM> (reset r1, r2): …`: distinct values, in source order, `-` and empty cells omitted.
- **V2-2:** an unknown position is a `bbox` key that is missing or `{}`. It applies to the candidate itself and to any compared item on the page (body text or table). With one, the text is kept on every page and the stats count is 0.
- **V2-3:**
  - These raise `ChunkError`: overlap (including by one character), pages out of order, spans out of text order, a page listed twice (split or adjacent), out of range, a negative start, a reversed span, and a gap holding non-whitespace text (that would be guessed text).
  - These stay valid: whitespace-only gaps (the real ESP sample has `[0,29]`/`[30,1404]`, locked by S9), touching spans and list-marker offsets.

### New tests (locked)

| ID | Test(s) | AC | Cases | Class covered |
|---|---|---|---|---|
| A1 | `test_a1_reserved_row_value_and_reset_cells_kept` | AC6 (V2-1) | 32 | symbol `-` / empty / `Reserved` / `RESERVED`, crossed with reset `0`, `NA`, a value cell, value+reset, `-` value + reset, value + `-` reset, `-`/`-`, empty/empty; neighbouring fields unchanged |
| A1 | `test_a1b_field_lists_every_distinct_reset` | AC6 (V2-1) | 5 | 2 and 3 distinct resets, duplicates once, source order (not sorted), `-`/empty skipped, first reset on a later row, all `-` → no `(reset` |
| A1 | `test_a1c_reserved_and_reset_cells_on_every_entry_path` | AC6/AC1 | 1 | same lines via `chunk_document`, `chunk_file` JSONL and the CLI |
| A2 | `test_a2_unknown_position_is_never_a_page_edge` | AC2 (V2-2) | 12 | unknown position (key missing / `{}`) on the candidate (all pages, one page), on a body neighbour (all pages, one page), on a table neighbour (one page); known-position control drops 3; text count and `stats['dropped_running_headers']` via `chunk_document` and `chunk_file` |
| A3 | `test_a3_invalid_charspans_raise_chunk_error` | AC3 (V2-3) | 12 | the shapes listed above |
| A3 | `test_a3b_valid_charspans_split_once_per_page` | AC3 | 4 | controls: 2 and 3 pages, touching spans, list marker; every word exactly once |
| A3 | `test_a3c_invalid_charspans_fail_loudly_on_file_and_cli` | AC3/§8 | 3 | `chunk_file` raises and writes nothing; the CLI exits 1 with a stderr message |

### Validation (outside the repo)

- **Oracle:** I applied amendment 4 to a throwaway copy of `ingest/chunk.py` in `/tmp/oracle4`.
  - All 294 unit tests (225 existing + 69 new) and all 17 sample tests pass on it.
  - 7/7 mutants are killed by the new tests: resets sorted, duplicate resets kept, reserved value dropped, unknown neighbours ignored, unknown candidate treated as an edge, overlap allowed, duplicate page allowed.
- **Probe conflict (CR-4):** on the oracle, `probe_table_merge_matrix` fails 6 of 44 cases (`running` between the two table parts). Its builder gives tables and pictures `"bbox": {}`. Under amendment 4, a running header on such a page sits next to an unknown position, so it is kept, and it then blocks the table merge.
  - The fix is fixture-only, with no assertion change: real bboxes on the probe's table/picture prov. The patch is in `evidence/tester-verify2/cr4_probe_table_merge_matrix.patch`.
  - The patched probe passes on both the oracle and the current build.
  - I did not apply it: a locked probe change needs approval (§5.1). Raised as CR-4.

### Red on the current build (3 serial runs, fresh `--basetemp` each, identical per-ID hash `6a412934d8`)

- **`python -m pytest tests/test_chunk.py`:** exit 1, **49 failed, 245 passed**.
  - All 225 earlier locked IDs still pass.
  - New: 69 tests, of which 49 are red and 20 are green controls.
  - Red reasons:
    - A1: an assertion showing the missing `(reset …)` or `Value …` cell, or the first-reset-only line (24 + 3 + 1)
    - A2: an assertion that the text was kept 0 of 3 times (10)
    - A3: `DID NOT RAISE ChunkError` (11)
  - Green controls:
    - A1 with only `-`/empty cells (8)
    - A1b `late-first` and `all-dash`
    - A2 control (2)
    - A3 out-of-range / negative / reversed / non-whitespace gap, which were already loud (4)
    - A3b (4)
- **`python -m pytest -m samples tests/test_chunk_samples.py`:** `17 passed, 2 deselected` ×3, unchanged.
- **Evidence:** `evidence/tester-verify2/red-a4-{unit,samples}-run{1,2,3}.*`

### Checks and lock

- **Checks:** probes `Probes OK (19 passed)` on the current build; `Scope OK (6 allowed paths)`; constraints `0 secret hits, 6 review hits` (all `tempfile` in Tester probes).
- **Vendor text:** none in the new tests.
- **Re-lock:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/2026-12-04-chunking/plan.md tests/test_chunk.py --replace` → `Locked 25 file(s) (lock 2ab7256b5b8a)`.
  - `verify-snapshot` OK.
  - Anchor with `2ab7256b5b8a` → `ANCHOR OK (lock 2ab7256b5b8a, 25 files)`.

**lock 2ab7256b5b8a** (supersedes eedabc581b86)

**CR-4 applied (user-approved):**
- **Change:** a fixture-only patch to `probe_table_merge_matrix.py` (tables/pictures get a real bbox; no assertion change).
- **Checks:** the probe passes on the current build and on the amendment-4 oracle; `Probes OK (19 passed)`.
- **Re-lock:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/_probes/chunking/probe_table_merge_matrix.py --replace` → `Locked 25 file(s) (lock dd6e7d696e4f)`; `verify-snapshot` OK; anchor OK.

**lock dd6e7d696e4f** (supersedes 2ab7256b5b8a)

## Verify, attempt 3

Tester (verify), 2026-12-04, after fix round 2 (V2-1, V2-2, V2-3; amendment 4). I'm a fresh agent and trusted only receipts I produced here.
- **Inputs:** Base `0eb5ebc96af9b7b10c263ba606749908058e140e`; expected lock from the brief `dd6e7d696e4f`.
- **Evidence:** `evidence/tester-verify3/`. Sample dumps contain vendor text, so they stay outside the repo (`/tmp/v3q`).
- **`repro_v2.py`:** it exits 1 by design (its V2-3 inputs must raise `ChunkError`, locked A3), so I don't count it as a defect.

**Verdict: FAIL (minor only).**
- Every locked test, probe and suite check passes.
- The V2-1, V2-2 and V2-3 fixes hold, both in the locked tests and against new adversarial cases.
- Both real samples chunk byte-identically to Verify attempt 2: no regression.
- One minor defect (V3-1, partly made worse by fix round 2) and one nit (V3-2). Both are known-limit candidates (see below).
- One plan-level risk for full documents (O-1). It is not a code defect.

### Checks (in §7 order)

| Step | Command | Exit | Result |
|---|---|---|---|
| 1 anchor | `python -I /tmp/anchor3.*/anchor.py docs/plans/2026-12-04-chunking dd6e7d696e4f` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock dd6e7d696e4f, 25 files)` |
| 1 verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (25 locked, lock dd6e7d696e4f)` |
| 2 locked unit ×3 | `python -m pytest tests/test_chunk.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `294 passed` each; per-ID outcome hash identical (`65bd8196b167`) |
| 2 locked samples ×3 | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `17 passed, 2 deselected` each; hash identical (`f662c3871c56`) |
| 2 integration | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q` | 0 | `2/19 tests collected`; not run (real tokenizer is on the laptop only) |
| 3 focused set | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider --basetemp <fresh>` | 0 | `384 passed` (no lint/type check in this project) |
| 4 probes (existing) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (19 passed)` |
| 4 probes (with new) | same | 0 | `Probes OK (20 passed)` |
| 4 lock new probe | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking --add` | 0 | `Locked 26 file(s) (lock 16a641f47bcb)`; verify-snapshot OK; anchor re-run (fresh copy) with `16a641f47bcb` → `ANCHOR OK (lock 16a641f47bcb, 26 files)` |
| 5 full suite | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml .../verify3-full.xml` | 0 | `384 passed, 29 deselected`. Reconciled by ID against `evidence/tester/baseline.xml`: all 90 baseline IDs present and unchanged; the new IDs are exactly the 294 locked unit IDs, all passing (`verify3-reconcile.txt`) |
| extra | `pcheck.py scope` / `constraints` | 0 / 0 | `Scope OK (6 allowed paths)`; `0 secret hits, 9 review hits` (all `tempfile` in Tester probes, including the new one) |

### Real samples (fake counter `len//4+1`, 512/350)

- **Output unchanged:**
  - Both samples re-chunked with Verify 2's dump script give text dumps byte-identical to Verify 2's (`/tmp/v2q` vs `/tmp/v3q`; sha256 `b7e9c008…` NXP, `95aa82c4…` ESP).
  - Verify 2 read every chunk of those dumps.
  - NXP: 57 chunks (31 text / 26 table), max 504, `dropped_running_headers=22`. ESP: 45 chunks (19 text / 6 table / 20 register), max 512, 0 dropped.
- **Right register per field:** all 20 `UART_INT_CLR_REG` fields are in `UART_INT_CLR_REG`, and every ESP register holds only its own fields (unchanged).
- **No furniture:** no `Chapter 34:`, `UM11126`, legal footer, `GoBack`, `Cont'd`, ESP boilerplate or bit-grid chunk (unchanged).
- **Nothing lost:** I re-ran the independent no-loss scripts. The only absent table cells are the two ESP bit grids (intended). The only absent body words are the 22 NXP running headers (intended). Same as Verify 2.
- **Deterministic:** JSONL is byte-identical under `PYTHONHASHSEED` 0, 1, 12345 and random.
- **Charspans in real Docling output:** all 126 list items with `orig != text` have `orig.endswith(text)`, and their charspan ends at `len(orig)`. Charspans therefore index `orig`, as the implementation assumes. The ESP multi-page item `texts/497` (`[0,29]/[30,1404]`) splits correctly.

### New probe (locked, synthetic only, 0.15 s)

**`docs/plans/_probes/chunking/probe_fix2_interactions.py`** (131 cases, aimed at what fix round 2 touched). I mutation-checked it against patched copies in `/tmp/mut3`: 10/10 mutants killed (reserved value dropped, first reset only, resets sorted, unknown position as edge, unknown fragment moved, lenient origin, gap unchecked, overlap allowed, list-marker offset ignored, range unchecked).
- **(a) V2-1, register tables on odd inputs (no merged cells):**
  - Inputs:
    - reserved rows (`-`, empty, `Reserved`, `RESERVED`) over several rows, with Value cells on later rows
    - resets distinct, repeated and not in sorted order
    - a reserved row without a bit cell, an all-dash reserved row
    - tables continued on the next page; tiny budgets
  - Asserts: every non-empty, non-dash cell on its field's line; one line per field; resets once each in source order; no `(reset -)` or `Value -`; caption and register metadata on every piece.
- **(b) V2-2 × AC3 relocation:**
  - Inputs: eight unknown-bbox shapes (missing, `{}`, no `t`, string `t`, bool `t`, no origin, lower-case origin, a list), placed on the running-header candidate (all pages or one page) or on a relocated page fragment.
  - Asserts:
    - Unknown is never an edge: the header is kept on 3 pages, stats 0.
    - An unknown fragment is never moved.
    - With all positions known, the header is dropped (stats 3) and the fragment goes to the register heading above it on its page.
- **(c) V2-3 in real-Docling shapes:**
  - Valid inputs: spans index `orig`; list markers `· `/`12. `, with the first span at 0 or after the marker; whitespace-only gaps (space, newline, tab, NBSP, 3 spaces); touching spans; 2 and 3 pages; unicode. Each fragment's words appear once, in the register on its own page.
  - Invalid shapes (non-whitespace gap, uncovered tail, uncovered non-marker head, end past `orig`, overlap) raise `ChunkError`, and `chunk_file` leaves no output.

### Findings

Repro: `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify3/repro_v3.py` (exit 0, prints observations; output in `repro_v3.txt`). Synthetic only.

**V3-1 (minor): register tables ignore real Docling merged cells (`col_span` > 1).**
- `_register_table_lines` never reads the merged-continuation flags that `_generic_lines` uses. Text spanning several grid columns is therefore read once per column, so it shows up as a fake value option and as a reset value:
  - field row, Value+Description merged: `- Bit 0, EN (reset 0): Value Enable the block.: Enable the block.`
  - reserved row, Description+Reset merged: `- Bits 7:1 (reset Reserved, read undefined.): Reserved, read undefined.`
  - reserved row, Symbol..Reset merged: `- Bits 31:8 (reset Reserved): Reserved. Value Reserved: Reserved.`
- **Against:** AC6 "merged cells resolved" (register tables) and amendment 3 "a real `col_span` > 1 merged cell is written once". A description shown as a reset value is misleading to an engineer.
- **What fix round 2 changed:**
  - The field-row case already existed after fix round 1.
  - For reserved rows, round 2 made it worse. Writing reserved Value/Reset cells (V2-1) turns merged reserved text into `Value …` and `(reset …)`.
  - A fix-round-1-like reference copy (`/tmp/mut/r`, not trusted as exact) printed `- Bits 31:8: Reserved.` for the last case.
- **Reachability:** `chunk_document`, `chunk_file` and the CLI, on any register table (Bit + Symbol/Name header) with a real `col_span` cell.
  - Real Docling emits `col_span` > 1 (NXP Table 628 section rows, ESP 26.6.1 row 33).
  - Neither sample has one inside a register table: the NXP register-table merges are row spans. The samples are unaffected.
- **Fix direction (small):** in `_register_table_lines`, treat merged-continuation columns (`skips`) as empty, as `_generic_lines` does. A cell spanning Value..Reset then counts once, in its start column.
- **Known-limit candidate:** yes, if the user prefers not to spend the last fix round. It isn't in the samples, and no information is lost, but the output is misleading. Recommended check: count register-table `col_span` cells in the full-document run.

**V3-2 (nit): a NaN bbox `t` counts as a known position.**
- `_height` accepts any float, and every comparison with NaN is false. A candidate at NaN therefore has "nothing above it" and is treated as a page edge.
- Repro: a mid-page repeat with `t: NaN` on 3 pages, written to JSON (Python writes and reads the `NaN` literal) and run through `chunk_file`, gives `kept 0/3, dropped_running_headers=3`. That is the V2-2 class, but by NaN rather than by a missing value.
- **Reachability:** `chunk_file`/CLI only if Docling ever writes a NaN bbox (step 3 uses `json.dumps` defaults, which would write `NaN`). Not seen in any real output.
- **Fix:** `math.isfinite(t)` in `_height`.
- **Known-limit candidate:** yes.

**O-1 (plan risk, not a code defect): one multi-page item with two provs on the same page aborts the whole document.**
- Locked A3 `duplicate-page-adjacent` and AC3 amendment 4 ("each page appearing at most once") require `ChunkError` for prov pages `[p, p, p+1]`. The implementation conforms.
- **Why it matters:**
  - Real Docling does merge same-page cells into one item with two provs on that page (ESP `texts/401`, `Espressif Systems` + `ESP32-S3 TRM (Version 1.8)`, pages `[950, 950]`).
  - It also merges a page-end footer with the next page's body (`texts/497`, `[953, 954]`).
  - Both happen in the 26-page ESP slice. If both occur in one item in the full 1531-page TRM, `chunk_file` raises and the whole TRM produces no chunks (loud, not silent). The CLI's `--all` stops at that file.
- **Proposal for the Orchestrator/user:** decide at G2, or after the full-document run. A plan change would allow consecutive same-page spans that are contiguous in text order and merge them into one page fragment (amending A3 `duplicate-page-adjacent` with a CR). Otherwise, list it as a known limit with that workaround.

**Still open from earlier rounds (unchanged, not re-reported):**
- V2-4: mixed coordinate origins on one page (known limit per amendment 4).
- The ESP field-name heuristic.
- A body-layer running header inside a register block is kept.

### Lock

**lock 16a641f47bcb** (supersedes dd6e7d696e4f; adds `probe_fix2_interactions.py`).

## Regressions for V3-1, V3-2, O-1 (amendment 5)

Tester, 2026-12-14, at the Orchestrator's request (§7.6) before the extra fix round.
- **Lock on entry:** the trusted lock is `16a641f47bcb`. The anchor reported a mismatch, and `verify-snapshot` listed only `plan.md` as changed: that is the Orchestrator's amendment 5. `ingest/chunk.py` is unchanged since Verify attempt 3 (sha256 `43a1375f…`).
- **Inputs read:** `plan.md` (except §6), including AC2, AC3 and AC6 amendment 5 and §10.

### Reading of amendment 5 the tests encode

- **V3-1 (AC6):** a real merged cell (`col_span` > 1, the same cell repeated over the grid positions it covers, as Docling exports it) is read once, in its first column; covered columns are empty.
  - Exact lines are asserted where the rule leaves one answer (merge starting at Bit, Symbol or Description).
  - Where the merge **starts in the Value column**, the literal rule ("read in its first column") makes the text a `Value` option. AC6's stated aim ("merged text never appears as a value or reset") says it must not be one. The tests assert only what holds under both readings: the text appears exactly once, never as a reset, never as `Value X: X`. See CR-5.
- **V3-2 (AC2):** any non-finite coordinate (NaN, inf, -inf in `l`, `t`, `r` or `b`) makes a bbox unknown. Asserted for the running-header rule only (AC2), on the candidate and on compared items (body text, table).
  - Fragment relocation with a non-finite bbox is not asserted: amendment 5 places the rule in AC2.
- **O-1 (AC3):**
  - **Valid:** consecutive same-page entries in text order, without overlap, with whitespace-only gaps. They form one fragment, positioned by the union of the entry boxes (highest top). The fragment moves only if the union lies below a register heading on its page.
  - **Still errors:** overlap, entries out of text order or with a non-whitespace gap on the same page, a page reappearing after another, decreasing pages.

### New and changed tests (locked)

| ID | Test(s) | AC | Cases | Class covered |
|---|---|---|---|---|
| A3 (changed, approved by amendment 5) | `test_a3_invalid_charspans_raise_chunk_error`: case `duplicate-page-adjacent` [p1, p1, p2] removed; `test_a3b_valid_charspans_split_once_per_page`: case `same-page-adjacent` (same spans) added | AC3 | −1 / +1 | the old O-1 rule reversed; no other A3 assertion changed |
| A4 | `test_a4_register_table_merged_cell_read_once` | AC6 (V3-1) | 11 | merges of 2, 3 and 4 columns. Field rows: Description+Reset, Symbol+Value, Value+Description, Value..Reset. Value rows: Description+Reset, Value+Description. Reserved rows: Description+Reset, Value..Reset, Symbol..Description, Symbol..Reset. Bit+Symbol. Neighbouring fields unchanged, one line per field |
| A4 | `test_a4b_unmerged_equal_cells_all_kept` | AC6 | 1 | control: equal unmerged cells all kept |
| A4 | `test_a4c_merged_cells_on_every_entry_path` | AC6/AC1 | 1 | `chunk_document`, `chunk_file` JSONL, CLI; split by a small budget |
| A5 | `test_a5_non_finite_bbox_is_unknown_never_a_page_edge` | AC2 (V3-2) | 48 | NaN/inf/-inf × l/t/r/b × candidate (all pages, one page), body neighbour, table neighbour. Kept 3/3, stats 0, via `chunk_document` and `chunk_file` (JSON `NaN`/`Infinity`) |
| A5 | `test_a5b_finite_control_still_dropped` | AC2 | 1 | control |
| A6 | `test_a6_same_page_consecutive_prov_entries_form_one_fragment` | AC3 (O-1) | 10 | [1,1,2], [1,1,1,2], [1,2,2], [1,1,2,2]; `· ` and `12. ` markers; newline gaps; touching spans; the union reaching above the heading (from the first box or the second) stays put, the union below moves. Every word once, its register, its page, one chunk per page fragment in text order |
| A6 | `test_a6b_invalid_same_page_shapes_still_raise` | AC3 | 6 | same-page overlap, out of text order, non-whitespace gap; [1,2,1], [1,1,2,1], [2,2,1] |
| A6 | `test_a6c_same_page_entries_on_every_entry_path` | AC3/AC1 | 1 | `chunk_file` and CLI |
| A6s | `test_a6s_esp_real_same_page_prov_shapes_chunk_without_error` (`tests/test_chunk_samples.py`, `samples`) | AC3 (O-1) | 1 | checks first that ESP `texts/401` is [950, 950] and `texts/497` is [953, 954]. A derived copy gives 497 the 401 shape on both pages ([953, 953, 954, 954], boxes whose union is the original) and must chunk to exactly the same chunks as the sample |

- **Vendor text:** none in `tests/test_chunk.py`. The samples test reads the git-ignored sample at runtime.
- **Probes:** none encodes the old O-1 rule. Every probe's multi-page items have distinct pages, and `probe_fix2_interactions.py` already left the same-page case out. No probe changed.

### Validation (outside the repo)

- **Oracle:** `/tmp/oracle5`, the current `ingest/chunk.py` plus amendment 5 (non-finite coordinates are unknown; same-page entries merged with union top; register tables blank merged-continuation columns).
  - It passes all 373 unit tests, 18 sample tests and 20 probes.
- **Mutants of the oracle:** 7 of 8 are killed by the new tests: union by min top, union from the first box only, same-page entries as separate fragments, non-finite checked on `t` only, NaN only, merges ignored, merges honoured on reserved rows only.
  - The survivor, "page reappearing allowed", is equivalent: a reappearing page always decreases, which is already an error.
- **Oracle output for the CR-5 cases** (literal rule): `- Bit 2, BAR_MD (reset 0): Value Keep these bits zero..`. The merged description becomes a value, with a double period.

### Red on the current build (3 serial runs, fresh `--basetemp` each, identical per-ID hashes)

- **`python -m pytest tests/test_chunk.py`:** exit 1, **70 failed, 303 passed** ×3 (hash `65f8ccf993`).
  - All 293 earlier IDs still pass.
  - The removed ID is `test_a3_…[duplicate-page-adjacent]` (approved).
  - New: 80 IDs, 70 red and 10 green:
    - A4b and A5b controls
    - 6 A6b still-error shapes (already raised)
    - A5 `neighbour-one-page-t-inf` and `table-neighbour-one-page-t-inf`: an infinite neighbour above the candidate already makes it not an edge. They pass coincidentally and are kept as class members.
  - Red reasons:
    - A4: line assertions (merged text twice, as a reset, or as the symbol)
    - A5: the repeat kept 0/3 (46)
    - A6/A6c/A3b `same-page-adjacent`: `ChunkError … lists page N after page N`
- **`python -m pytest -m samples tests/test_chunk_samples.py`:** exit 1, **1 failed, 17 passed, 2 deselected** ×3 (hash `af4e35db85`).
  - The red test is A6s: `ChunkError: #/texts/497: multi-page item lists page 953 after page 953`. All 17 earlier sample IDs pass.
- **Other suites:** `tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py`: 90 passed. Probes: `Probes OK (20 passed)`.
- **Evidence:** `evidence/tester-verify3/red-a5-{unit,samples}-run{1,2,3}.*`, `red-a5-other-suites.txt`, `red-a5-probes.txt`.

### Checks and lock

- `Scope OK (6 allowed paths)`; constraints `0 secret hits, 9 review hits` (all `tempfile` in Tester probes).
- **Re-lock:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking docs/plans/2026-12-04-chunking/plan.md tests/test_chunk.py tests/test_chunk_samples.py --replace` → `Locked 26 file(s) (lock f0c7f03bc6c2)`.
  - `verify-snapshot` OK.
  - Anchor (fresh copy) → `ANCHOR OK (lock f0c7f03bc6c2, 26 files)`.

**lock f0c7f03bc6c2** (supersedes 16a641f47bcb)

## Verify, attempt 4

Tester (verify), 2026-12-14, after the extra fix round 3 (V3-1, V3-2, O-1; amendment 5; CR-5 provisional reading (b)). I'm a fresh agent and trusted only receipts I produced here.
- **Inputs:** Base `0eb5ebc96af9b7b10c263ba606749908058e140e`; expected lock from the brief `f0c7f03bc6c2`.
- **Evidence:** `evidence/tester-verify4/`. Sample dumps contain vendor text, so they stay outside the repo (`/tmp/v4q`).

**Verdict: FAIL (minor only).**
- Every locked test, probe and suite check passes. The V3-1, V3-2 and O-1 fixes hold in the locked tests and against a new 95-case probe.
- Both real samples chunk byte-identically to Verify attempt 3: no regression.
- One minor defect (V4-1) and one nit (V4-2). Both are known-limit candidates. One observation on CR-5 for G2 (O-2).

### Checks (in §7 order)

| Step | Command | Exit | Result |
|---|---|---|---|
| 1 anchor | `python -I /tmp/v4anchor_930/anchor.py docs/plans/2026-12-04-chunking f0c7f03bc6c2` (fresh temp copy of the brief's script) | 0 | `ANCHOR OK (lock f0c7f03bc6c2, 26 files)` |
| 1 verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-04-chunking` | 0 | `Snapshot OK (26 locked, lock f0c7f03bc6c2)` |
| 2 locked unit ×3 | `python -m pytest tests/test_chunk.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `373 passed` each; per-ID outcome hash identical (`44b08b1668b6`) |
| 2 locked samples ×3 | `python -m pytest -m samples tests/test_chunk_samples.py -p no:cacheprovider --basetemp <fresh> -q` | 0,0,0 | `18 passed, 2 deselected` each (incl. A6s); hash identical (`ecf814b11d1f`) |
| 2 integration | `python -m pytest -m integration tests/test_chunk_samples.py --collect-only -q -p no:cacheprovider` | 0 | `2/20 tests collected (18 deselected)`; not run (real tokenizer is on the laptop only) |
| 3 focused set | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py -p no:cacheprovider --basetemp <fresh>` | 0 | `463 passed` (no lint/type check in this project) |
| 4 probes (existing) | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (20 passed)` |
| 4 probes (with new) | same | 0 | `Probes OK (21 passed)` |
| 4 lock new probe | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-04-chunking --add` | 0 | `Locked 27 file(s) (lock 9d0ea8b030f7)`; verify-snapshot OK; anchor re-run (fresh copy) with `9d0ea8b030f7` → `ANCHOR OK (lock 9d0ea8b030f7, 27 files)` |
| 5 full suite | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml .../verify4-full.xml` | 0 | `463 passed, 30 deselected`. Reconciled by ID against `evidence/tester/baseline.xml`: all 90 baseline IDs present and unchanged; the new IDs are exactly the 373 locked unit IDs, all passing (`verify4-reconcile.txt`) |
| extra | `pcheck.py scope` / `constraints` | 0 / 0 | `Scope OK (6 allowed paths)`; `0 secret hits, 12 review hits` (all `tempfile` in Tester probes: the 9 earlier ones + 3 in the new probe) |

### Real samples (fake counter `len//4+1`, 512/350)

- **Output unchanged:** re-chunked with Verify 3's dump script (`/tmp/v4q/dump.py`). The dumps are byte-identical to Verify 3's (`/tmp/v3q`; sha256 `b7e9c008…` NXP, `95aa82c4…` ESP). Expected: the samples hold no register-table `col_span` merge, no non-finite bbox and no same-page + next-page prov item (only `texts/401` [950, 950] and `texts/497` [953, 954], checked).
- NXP: 57 chunks, `dropped_running_headers=22`. ESP: 45 chunks, 0 dropped.
- **Nothing lost:** the no-loss scripts give the same result as before (absent cells: ESP bit grids and NXP register-table header labels; absent body words: the 22 NXP running headers).
- **Deterministic:** identical dumps under `PYTHONHASHSEED` 0, 1, 12345.

### New probe (locked, synthetic only, 0.2 s)

**`docs/plans/_probes/chunking/probe_fix3_interactions.py`** (95 cases, aimed at what fix round 3 touched). Mutation-checked against patched copies in `/tmp/mut4`: 9/10 killed (no blanking of covered columns, no CR-5 move, CR-5 move also from the Bit column, merges ignored in continuation rows, non-finite as known, union by min, union from the first box, unknown entry ignored in the union, double period). The survivor, "page reappearing allowed", is equivalent (a reappearing page always decreases, already an error). `verify4-mutants.txt`.
- **(a) V3-1 + CR-5:** merges of 2–5 columns starting in Bit, Symbol, Value, Description and Reset, on field, value and reserved rows; table continued on the next page (merge in the continuation part); split budgets. Asserts merged text exactly once, never a reset (unless the merge starts at Reset), never `Value X: X`, never `..`, never a `Value` option when it covers Description; neighbours unchanged; one line per field; caption and register metadata on every piece; `chunk_document` = `chunk_file`.
- **(b) V3-2 × relocation:** NaN/inf/-inf in l/t/r/b on either same-page entry of a next-page fragment → never moved; a non-finite register heading is never a target; finite controls move. Via `chunk_document` and `chunk_file` (JSON `NaN`/`Infinity`).
- **(c) O-1 union:** BOTTOMLEFT and TOPLEFT unions below the heading move, reaching above (from either box, or equal) stay; 3 pages with two entries each; reappearing/decreasing pages raise `ChunkError` and `chunk_file` writes no JSONL.

### Findings

Repro: `python -I docs/plans/2026-12-04-chunking/evidence/tester-verify4/repro_v4.py` (exit 0, prints observations; output in `repro_v4.txt`). Synthetic only.

**V4-1 (minor): a full-row merged cell inside a register table becomes a fake field and captures the next value rows.**
- Shape: a note row (`col_span` = all columns) between a field's value rows. `_generic_lines` writes such a row alone; `_register_table_lines` reads it once "in its first column" (the Bit column), so it starts a new group with an empty symbol:
  - `- Bits Note: write 1 to bits 2:1 only when idle.: Reserved. Value 0x1: On.`
  - The note is shown as a bit label with a generated `Reserved.`, and SEL's `Value 0x1: On.` is filed under it instead of under `Bits 2:1, SEL`.
- **Against:** AC6 "rows are grouped by field" and "nothing is generated". Round 3 did not cause it (before, the same row was written into every column), but it is in the class this round touched.
- **Reachability:** `chunk_document`, `chunk_file`, CLI, on a register table with a full-width row. Not in the samples (the NXP register-table merges there are row spans).
- **Fix direction:** in `_register_table_lines`, treat a row whose only resolved cell spans all columns like `_generic_lines` does (a standalone line, not a group), or append it to the current field's line.
- **Known-limit candidate:** yes. Recommended check: count full-width rows in register tables in the full-document run.

**V4-2 (nit): a single-page item with several prov boxes is positioned by `prov[0]` only.**
- The running-header edge test reads only the first box. A repeated line at t=750 is dropped on 3 pages (`dropped_running_headers=3`) although on each page the same body item's second box lies above it (t=800). The same happens when that second box is NaN: that non-finite box is never consulted, so it is not "unknown".
- **Against:** AC2 "by `prov.bbox`" and amendment 5 V3-2 ("a bbox with any non-finite coordinate counts as unknown"). The O-1 union rule was applied to multi-page fragments only.
- **Reachability:** `chunk_document`/`chunk_file`/CLI. Real Docling writes single-page multi-prov items (ESP `texts/401`, both boxes at the same height), but a later box higher than the first, on ≥3 pages next to a repeated line, has not been seen. The drop is counted in the stats.
- **Fix direction:** position single-page multi-prov items by the union of their boxes (unknown if any box is unknown), as `_fragments` does.
- **Known-limit candidate:** yes.

**O-2 (observation for the CR-5 decision at G2, not a defect):** under reading (b), a merge that starts in the Symbol column and covers Description becomes the description, so the row has no symbol and is written as reserved: `- Bit 3 (reset 0): Reserved. MODE selects the mode.` Text is not lost; the label is generated. This only arises if Docling merges a real field name with its description. Related, pre-existing: a value row whose Value+Description merge becomes description text is written before the field's `Value` options, out of source order.

**Still open from earlier rounds (unchanged, not re-reported):** V2-4 mixed coordinate origins on one page (known limit); the ESP field-name heuristic; a body-layer running header inside a register block is kept. A register heading with an unknown position is no relocation target, so a fragment below it may go to a known heading above it on the same page (same behaviour as before round 3).

### Lock

**lock 9d0ea8b030f7** (supersedes f0c7f03bc6c2; adds `probe_fix3_interactions.py`).
