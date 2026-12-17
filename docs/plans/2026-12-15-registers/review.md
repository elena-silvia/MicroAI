# Review: registers (step 5, Option C)

## Round 1

### Verdict
**APPROVE.** There are no blocker or major findings. There are 4 minor findings and 3 nits. Two of the minors (R1-1, R1-2) are small fixes that the user may want before acceptance, using the reserved fix round. The other two (R1-3, R1-4) are G2 decisions or follow-ups.

### Reviewed commit/tree
- Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746` plus the working tree on 2026-12-17.
- Modified: `README.md`, `data/sources.yaml`, `ingest/download.py`, `tests/test_download.py`.
- New: `ingest/svd.py` (376 lines), `ingest/registers.py` (588), `tests/test_svd.py`, `tests/test_registers.py`, `tests/test_registers_samples.py`, and 13 probes in `docs/plans/_probes/registers/`.
- Expected lock from the brief: `816247d408e0`.
- Evidence: `evidence/reviewer/`.

### Pass 1 cold findings (written from plan.md, pipeline.md, LESSONS.md and the diff, before opening the logs)
- **SVD semantics are correct as far as the plan pins them.**
  - Inheritance runs device → peripheral → cluster → register for size, access, resetValue and resetMask. Own values win.
  - No resetValue anywhere gives value 0 with mask 0, so every field `reset` is null. Nothing is guessed.
  - `derivedFrom` is supported on peripherals only. The derived peripheral keeps its own base and copies no registers. Chained, missing, empty, or derived-with-own-`<registers>` all raise `SvdError`.
  - `dim`, `dimIncrement` and `dimIndex` (none, `a-b`, list) work on registers, clusters and fields. Both `[%s]` and `%s` are handled. Count mismatches, duplicates, backwards ranges, `%s` without dim and dim without `%s` all raise.
  - Registers inside clusters are named `<CLUSTER><i>_<REG>`, and offsets add up.
  - `alternateGroup` is kept. Enums and `modifiedWriteValues` are kept, and a field inherits the register-level value.
  - Unsupported shapes raise `SvdError("unsupported …")`: `derivedFrom` on register, cluster, field or enumeratedValues; `bitRange`; `lsb`/`msb`; `alternateRegister`; peripheral `dim`.
  - The caps (V1-2 / CR-2) are checked before allocation.
  - Parsing uses raw expat, with handlers that refuse DOCTYPE and ENTITY declarations in any encoding.
- **Cross-check logic matches AC3, with one deviation.**
  - ESP tries every `_` split of `<GROUP>_<REG>_REG` against non-derived peripherals of that group.
  - NXP takes the group from the nearest section title. With no group in the title, it searches every non-derived peripheral.
  - Address is compared as a difference rather than used to filter candidates. That is acceptable: no real ambiguity is address-resolvable (checked in Pass 2).
  - Statuses: `match`, `mismatch`, `svd_only`, `pdf_only` and `ambiguous` are all counted. Unmapped access codes and `not_compared` resets are reported, never counted as mismatches (L3).
  - Citations are deduplicated and sorted. Inputs are deep-copied and never mutated.
- **Suspicions noted cold (confirmed in Pass 2):**
  - (a) `int(text.strip(), 0)` on an NXP reset cell (registers.py:288). A leading-zero decimal crashes it (R1-1).
  - (b) The ESP SVD entry is `manual: true`, and `download.process` never fetches a non-`.pdf` URL. The README does not tell the user how to get `esp32s3.svd` (R1-2).
  - (c) `data/structured/<part>/*.json` is not git-ignored (R1-3).
  - (d) Amendment 1 (d) number format: the tests read numbers through `_int`, which accepts int or hex. The format looked unpinned (R1-4).
  - (e) An inherited resetValue or resetMask wider than the register size is not checked. This is the deferred G2 item.
- **Dead code:** none found. The fix round removed the old byte search for `<!DOCTYPE`. Every helper is used.
- **Maintainability:** the two modules are cohesive and their docstrings match the behaviour. Size is fine for the scope.
- **Constraints:**
  - No new dependency: stdlib `xml.parsers.expat` and `ElementTree.TreeBuilder` only.
  - No Docling import.
  - Atomic writes: temp file, `fsync`, `os.replace`, and cleanup in `finally`.
- **Vendor content:** unit tests use only synthetic "ACME" XML. Samples tests read git-ignored `data/raw` and `data/parsed`, and write only to `tmp_path`. Nothing from an SVD or a PDF is committed or embedded.

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| Anchor | `python -I /tmp/rev_anchor.c59T/anchor.py docs/plans/2026-12-15-registers 816247d408e0` (fresh copy of the brief's script) | 0 | `ANCHOR OK (lock 816247d408e0, 41 files)` |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers` | 0 | `Scope OK (9 allowed paths)` |
| Snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | 0 | `Snapshot OK (41 locked, lock 816247d408e0)` |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` | 0 | 4,616 added lines, 0 secret hits, 55 review hits |
| Probes | `python -I docs/plans/pcheck.py probes` | 0 | `Probes OK (34 passed)` |
| Locked unit ×3 | `python -m pytest -q -p no:cacheprovider --basetemp /tmp/rev_bt_u{1,2,3} tests/test_svd.py tests/test_registers.py tests/test_download.py` | 0 ×3 | 415 passed ×3 |
| Locked samples ×3 | `python -m pytest -q -p no:cacheprovider --basetemp /tmp/rev_bt_s{1,2,3} -m samples tests/test_registers_samples.py` | 0 ×3 | 17 passed ×3 |
| Regression set | `python -m pytest -q -p no:cacheprovider tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py` | 0 | 453 passed |
| Full suite | `python -m pytest -q -p no:cacheprovider --basetemp /tmp/rev_bt_full --junitxml /tmp/rev_ev/full.xml` | 0 | 868 passed, 47 deselected |
| Reconcile | full.xml against `evidence/tester/baseline.xml`, by test ID | – | 463 baseline IDs unchanged, 0 missing, 405 new, all passing |
| Registry | `python -m ingest.download --verify` | 0 | `8 ok, 0 todo, 0 failed` (both SVDs `verified`) |
| Real build | `evidence/reviewer/repro/build_real.py` (chunks from `data/parsed/` with the `len//4+1` counter, outputs in `/tmp/rev_build`) | 0 | see below |

All 55 constraint review hits are in tests or probes. None is in `ingest/`. They break down as:
- 29 `except Exception` in probes, each of which records a defect line and exits 1;
- `tempfile.mkdtemp` in probes, which pcheck isolates in its own temp directory;
- `noqa` comments on imports and one lambda;
- one `type: ignore` in a frozen-dataclass mutation test.

None of these is a problem.

**Real outputs** (built in `/tmp/rev_build`, never in `data/`):
- **Report lines:**
  - `ESP32-S3: peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0`
  - `LPC55S69: peripherals=96 registers=2654 fields=9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3`
- **Determinism:** two builds are byte-identical. The default `data/chunks` discovery path (with `CHUNKS_DIR` patched to a temp dir) and `main(--all --chunks …)` give the same bytes and exit 0. `--part LPC55S69 --chunks esp.jsonl` gives exit 1 with `error: chunk file esp.jsonl holds part ['ESP32-S3'] …`.
- **ESP UART0 `CONF0`:**
  - offset `0x0020`, reset `0x1000001C`, mask `0xFFFFFFFF`, 27 fields;
  - `BIT_NUM` 3:2 reset 3, `STOP_BIT_NUM` 5:4 reset 1, `MEM_CLK_EN` 28 reset 1, all `read-write`;
  - cited by chunks 00035 (p956–957) and 00036 (p957).
- **ESP UART0 `INT_CLR`:** 0x10, 20 `write-only` fields at bits 0–19 with reset 0. Cited p954–955.
- **ESP UART0 `CLKDIV`:** 0x14, reset `0x2B6`. Fields `CLKDIV` 11:0 reset 694 and `FRAG` 23:20 reset 0. Cited p955.
- **ESP UART0 `FIFO`:** 0x0, `RXFIFO_RD_BYTE` 7:0 `read-write`. Cited p947.
- **NXP USART0 `CFG`:** offset 0, reset 0, mask `0x00FDDBFD`. The enums match UM Table 629. Cited by 4 chunks, p640–642.
- **Lookups:**
  - `UART1.CONF0` → `0x60010020`
  - `UART2.CLKDIV` → `0x6002E014`
  - `USART1.CFG` → `0x40087000` (peripheral `USART1`, with the citations of USART0's CFG)
- **The 2 ESP mismatches are genuine:**
  - `FIFO.RXFIFO_RD_BYTE`: SVD read-write against TRM `RO`.
  - `CLKDIV`: SVD `FRAG` against TRM `UART_CLKDIV_FRAG`. This is a naming difference.
- **The 3 NXP ambiguous are genuine:**
  - `FIFOCFG`/`FIFOSTAT`/`FIFOTRIG` at 0xE00/0xE04/0xE08 exist in I2S0, SPI0 and USART0, at the same offsets.
  - Their section path (`34.6 Register description › 34.6.1x FIFO … register`) has no group token, and the address cannot decide between them. Withholding them is correct (L3).
- **`not_compared` = 17 (NXP):** PDF `NA` cells, or fields outside the SVD reset mask.
- **Reset width:** no real register has an inherited reset value or mask wider than its size. All 96 NXP 8-bit registers fit, and ESP registers are all 32-bit.

### AC table
| AC | Tests | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 SVD parsing | T1 `parse_number`; T2 four-level inheritance with overrides; T3 derived, chain and missing target; T4 dim with and without dimIndex, range and list forms, cluster offsets, field dim; T5 alternateGroup, enums, mwv; M5 register-level mwv; T6 unsupported and malformed shapes; A1–A8 and A17–A21 (hostile XML, caps); S1 and S2 on the real files; probes `dim_random_invariants`, `dimindex_edges`, `expat_equivalence`, `caps_nested_boundaries` | Yes. The values are exact. Cluster naming is exact only in `probe_reset_mask_lookup` (`CH0_CFG`); the S2 tests compare names with separators removed | Yes |
| AC2 schema, nothing lost | T7 schema, source, bits, reset and mask (CR-1 e), enums, determinism; T7 nothing-lost against an independent `count_svd_xml` (key multisets); S3 on both real SVDs; S6 byte-identical files | Yes for content and counts. **Partly for the number format:** amendment 1 (d) hex strings are not pinned (R1-4). Field `reset` int-or-null is pinned | Yes |
| AC3 cross-check | T8 ESP and NXP match, split chunks, text chunks ignored; T9 offset, missing or extra field, NXP bits and reset, ESP access, unmapped is not a mismatch; T10 svd_only, pdf_only, ambiguous (ESP prefix, NXP two instances), no mutation; T11 lookup; S4 and S5 on the real chunks with pages; probes `crosscheck_invariants`, `crosscheck_names_seeds` | Yes | Yes |
| AC4 sources and integrity | T12 `svd` doc type and registry entries; checksum before parsing, with nothing written on mismatch; `test_real_sources_yaml_is_valid` (CR-1 g); `download --verify` | Yes | Yes |
| AC5 CLI and validation | T13 type classes for every public function; CLI exit codes 0/1/2 and report-line regex; A9–A16 and A22–A24 (exit 1, no traceback); S6 real CLI | Yes | Yes |

### Lessons
| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 exact types | yes | yes | `parse_number`, `load_svd`, `build_registers`, `crosscheck`, `lookup`, `build_part` and `main` check exact types (no bool for int, str/Path only), covered by the T13 type-class tests and `probe_l1_type_matrix`. The helpers `chunk_files_by_part` and `report_line` are public by name but outside plan §4 and not validated (nit). |
| L2 shapes from real files | yes | yes | Every handled shape is present in the real files and locked by S1/S2/S3. Unseen shapes on the AC1 list raise. The real-file children that are not read (peripheral `interrupt` 94/147, `addressBlock`, NXP `alternatePeripheral` 33, device `cpu`/`licenseText`) are outside the AC2 schema (N-3). |
| L3 keep when unsure | yes | yes, with one gap | `ambiguous` is never chosen. `unmapped` and `not_compared` are reported and counted, and partly masked fields get null. Gap: a numeric-looking PDF reset that `int(…, 0)` rejects aborts the run instead of being reported (R1-1). |
| L4 nothing lost | yes | yes | T7 and S3 compare register, field and enum key multisets with an independent count. My real build matches. |

`LESSONS.md` contains no lesson that touches this diff and is missing from plan §3.

### Findings
| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R1-1 | minor | `ingest/registers.py:284-288` (`_compare`, NXP reset) | A PDF reset cell that passes `_NXP_RESET_RE` (`[0-9]+`) but has a leading zero, such as `01` or `007`, makes `int(text, 0)` raise `ValueError: invalid literal for int() with base 0`. The whole part's cross-check aborts. The CLI exits 1 with an opaque message, and nothing is written. Other non-numeric cells (`NA`) correctly go to `not_compared`. This is reachable with ordinary, non-hostile PDF content through the CLI. It is not in the sample range, but the full UM is the planned next run. | `evidence/reviewer/repro/r1-1_leading_zero_reset.py` → `r1-1.out` (`01 RAISES ValueError`; `NA` → not_compared) | Parse with an explicit base: `int(t, 16)` for `0x…`, else `int(t, 10)`. Leading-zero decimals then compare as decimal. Lock a test: `(reset 01)` compares as 1 and never raises. |
| R1-2 | minor | `README.md` Registers section; `data/sources.yaml` `esp32s3-svd` | AC4 lists the ESP SVD as a `ready` raw-GitHub download, with `manual: true` only for NXP. But `download.process` treats any non-`.pdf` URL as a manual page (CR-1 h), and the entry is marked `manual: true`. So `python -m ingest.download` never fetches `esp32s3.svd`; it prints `missing … manual download from …`. The README explains the manual step only for the NXP pack. A Windows user following the README has no instruction for the ESP file. The URL also points at the moving `main` branch, so a future upstream change fails loudly as a checksum mismatch (good), but the file can no longer be fetched as registered. | `ingest/download.py` `process` (non-.pdf branch); `sources.yaml` lines added; README diff | Add to the README one line per file. For example: "download `esp32s3.svd` from the URL in `data/sources.yaml` to `data/raw/` (PowerShell: `Invoke-WebRequest <url> -OutFile data/raw/esp32s3.svd`)", and note that the `.pack` is a zip (rename it to `.zip` on Windows to extract it). Prefer a commit-pinned raw URL. Record at G2 that the `manual: true` deviation from AC4 is intended. |
| R1-3 | minor (G2 decision) | `.gitignore` (out of scope) and `data/structured/` | Generated `data/structured/<part>/registers.json` and `crosscheck.json` (about 15 MB of derived vendor data) are not git-ignored. The documented CLI writes them into the repo, so a `git add -A` would commit them. The plan defers that decision to step 13. The Coder noticed it and avoided it (`impl-log.md`). | `git check-ignore data/structured/ESP32-S3/registers.json` → not ignored | At G2, decide: add `data/structured/*/` to `.gitignore` now (a one-line change, needs scope or a CR), or accept and list it as a known limit until step 13. |
| R1-4 | minor | `tests/test_registers.py` `_int` (locked) | Amendment 1 (d) fixes the register-level number format as `"0x…"` strings (offset, reset_value, reset_mask, base_address, lookup `address`). Every locked test reads numbers through `_int`, which accepts an int as well. So no test would catch a regression to ints, and step 8 (`lookup_register`) depends on this format. The behaviour is correct today: I verified it in the real outputs. | `tests/test_registers.py:45-50`; no test asserts the `str` type for these keys | Tester: add a format test (exact `str` matching `0x[0-9A-F]+` for these keys; `int` for size, bit_offset, bit_width and enum values), now via CR or in the next task touching this file. |
| N-1 | nit | `ingest/svd.py` `_register` | An inherited resetValue or resetMask wider than the register size is passed through unchanged. This is the deferred G2 item. Real files have 0 such registers. Field resets are unaffected, because fields are bounded by size. | real build: 0 violations among 2,654 NXP and 4,000 ESP registers | At G2, choose between masking to `size` bits and refusing. I suggest masking the inherited mask, because the SVD default is device-wide. |
| N-2 | nit | `ingest/registers.py` `_compare` | NXP reset text `10` is read as decimal 10, not binary. Resets in the UM are decimal or `0x`, so this is a note only. | – | none now |
| N-3 | nit | registers.json schema | Peripheral interrupts, address blocks, `alternatePeripheral` and the device `licenseText` are not carried. None is in AC2. `licenseText` will matter for attribution at step 13, and interrupts for later agent tools. | real SVD child-tag census (Pass 2) | List as next work; no change now. |

### Earlier findings resolved?
This is the first review round. I re-checked the Verify defects against the code and tests:
- **V1-1** is fixed. Parser-level handlers refuse DOCTYPE and ENTITY in any encoding (A1–A3, `probe_expat_equivalence`).
- **V1-2** is fixed. `_dim_count` enforces 1..65,536, and `_count_registers` caps 1,000,000 before any `Register` is built (A4–A8).
- **CR-2** is fixed: size 1..64, bitWidth 1..size, `bitOffset + bitWidth` ≤ size at every field-dim position, and the register's own reset value and mask fit (A17–A24).
- **V1-3** is fixed. `_need_registers` and `_takes_part`/`_check_chunk` raise `ValueError`, and the CLI exits 1 without a traceback (A12–A16).
- Each fix-round `Cause:` line names the root cause, not the case.
- **V2-1..V2-4 and N1** remain as described in Verify attempt 2. I agree they need a hostile SVD and are checksum-gated. The user accepted them as known limits on 2026-12-17.

### Checked, no issues
- **Anchor and locks:** the anchor, `verify-snapshot`, scope (only §5 files and probes), and constraints (0 secrets).
- **Fail loudly:** no bare `except`. The `except` clauses in `ingest/` convert specific errors into `SvdError`/`ValueError` with context.
- **Atomic writes:** nothing is written when validation or checksum fails (A9, A15, A22, T12).
- **Determinism:** byte-identical across runs, across chunk order, and through the default discovery path.
- **Citations:** pages agree with the chunks and the S4 ground truth (ESP 954–957, 947, 955; NXP 640–642).
- **`lookup`:** resolves derived instances with an absolute address, detects cycles and missing targets, does not mutate its input, and gives close matches in `KeyError`.
- **`download.py`:** the only change is `DOC_TYPES`. The CR-1 g test edit is as approved.
- **README** matches the outputs, CLI flags, report line, exit codes and naming. The `#` comments are harmless in PowerShell. The only gap is R1-2.
- **No vendor content committed:** git status shows no `data/` files besides `sources.yaml`, and `data/raw/*` is ignored.

### Open items for G2
- **Known limits accepted 2026-12-17:** V2-1 (odd declared encodings escape as LookupError/ValueError/UnicodeError), V2-2 (expanded field count unbounded), V2-3 (empty dim clusters walked but not counted, hang), V2-4 (deep nesting, RecursionError), N1 (non-str `group` → TypeError on hand-made dicts). All need a hostile SVD and are checksum-gated.
- **Confirm the Orchestrator's caps:** dim ≤ 65,536 per array; ≤ 1,000,000 expanded registers per device; register size 1..64; bitWidth 1..size; own reset value and mask within size (V1-2 / CR-2).
- **Decide the inherited reset-mask question** (N-1).
- **Decide the R1-3 `.gitignore` question.**
- **Optionally spend the reserved fix round** on R1-1 and R1-2, plus a Tester format test for R1-4. All three are small.
- **Next work:** carry the chapter title into `section_path`, so the 3 FIFO tables resolve to USART; vendor naming aliases such as `CLKDIV_FRAG`↔`FRAG`; keep `licenseText` and interrupts (N-3).

## Round 2

### Verdict
**APPROVE.** All round-1 findings (R1-1, R1-2, R1-3, R1-4, N-1) are resolved as amendment 2 asks. Each fix is minimal and causes no regression. There are no blocker, major or minor findings. There are 3 new nits (R2-1..R2-3), and I agree that Verify's K-1..K-3 are nits.

### Reviewed commit/tree
- Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746` plus the working tree on 2026-12-17. The fix-round-2 changes are in `ingest/svd.py`, `ingest/registers.py`, `data/sources.yaml`, `README.md` and `.gitignore`. The new tests are A25–A30, and there are 3 new probes.
- Expected lock from the brief: `40bffe156abb`.
- Evidence: `evidence/reviewer2/`.

### Pass 1 cold findings (from plan.md §10 amendments 1–2, pipeline.md CRs, LESSONS.md, review.md Round 1 findings, and the diff, before opening the logs)
- **R1-1:** `_pdf_reset` uses an explicit base: `0[xX]…` is hex and `[0-9]+` is decimal (ASCII only, so leading zeros are fine). Anything else returns None, which becomes `not_compared`. `_NXP_FIELD_RE` accepts one nesting level in the reset cell, so `(reset 1 (R/W))` keeps the field. The old `int(t, 0)` path and its regex are gone, and no dead helper is left behind. *Draft:* a decimal cell over 4,300 digits still raises (Python's int-string limit). That contradicts the docstring's "never raises" → R2-1.
- **R1-2:** the URL is pinned to commit `be20aa1…`, and the sha256 is unchanged. The README has a PowerShell `Invoke-WebRequest` line, the `.pack`→`.zip` note, and `download --verify`. *Draft:* in Windows PowerShell 5.1 the line has no `-UseBasicParsing` → R2-2. The NXP pack version is not recorded anywhere → R2-3.
- **R1-3:** `.gitignore` has `data/structured/*/` with a comment. This pattern cannot match `.gitkeep`.
- **R1-4:** A27 asserts the exact `str` format, including an offset above 0xFFFF and 64-bit values, both in memory and in the written file. No code change was needed, which is correct.
- **N-1:** `& full` is applied only after the register's own values have been range-checked, so only inherited values are narrowed. A25 checks both sides of that rule. *Draft:* the comment at `svd.py:253` "(inherited: unchanged)" is stale (= K-3).
- **Lessons:** L3 is followed: an unparseable cell is "not compared", never dropped or forced. L1, L2 and L4 are not affected by this round. No lesson that the diff touches was missed.

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| Anchor | `python -I /tmp/anchor-r2-*/anchor.py docs/plans/2026-12-15-registers 40bffe156abb` (fresh copy outside the repo) | 0 | `ANCHOR OK (lock 40bffe156abb, 44 files)` |
| Scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers` | 0 | Scope OK (10 allowed paths) |
| Snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | 0 | Snapshot OK (44 locked, lock 40bffe156abb) |
| Constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` | 0 | 0 secret hits. 68 review hits, none in `ingest/`. All are test `noqa` imports or probe-harness `except Exception` that reports a FAIL |
| Probes | `python -I docs/plans/pcheck.py probes` | 0 | Probes OK (37 passed) |
| Locked unit ×3 | `python -m pytest -q -p no:cacheprovider tests/test_svd.py tests/test_registers.py tests/test_download.py` | 0 ×3 | 472 passed ×3 |
| Locked samples ×3 | `python -m pytest -q -p no:cacheprovider -m samples tests/test_registers_samples.py` | 0 ×3 | 17 passed ×3 |
| Regression set | `python -m pytest -q tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py` | 0 | 453 passed |
| Full suite | `python -m pytest -q -p no:cacheprovider --junitxml evidence/reviewer2/full.xml` | 0 | 925 passed, 47 deselected. All 463 baseline IDs are unchanged and there are 462 new IDs. All 868 round-1 IDs are present, plus 57 new, with 0 failures |
| Download | `python -m ingest.download --verify` | 0 | 8 ok, 0 todo, 0 failed (both SVDs verified) |
| Ignore | `git check-ignore --no-index -v data/structured/{ESP32-S3/registers.json,LPC55S69/crosscheck.json,.gitkeep}` | 0/0/1 | The outputs match `.gitignore:16:data/structured/*/`. `.gitkeep` is not ignored and is still tracked (`git ls-files`) |
| Real build | my own script in a temp dir: `build_part` for both parts, with chunks generated in-test from `data/parsed/` | 0 | The report lines equal round 1 (ESP match 15 / mismatch 2 / ambiguous 0; NXP match 9 / ambiguous 3). The 4 output sha256 values equal Verify 3's. `data/structured/` holds only `.gitkeep` (`real_build.txt`) |
| R1-1 edges | `_pdf_reset` on `01`, `0X1F`, Arabic-Indic digit, `1_0`, ` 7 `, `0x`, 4,301 digits, 5,000 hex digits | – | All are correct except the 4,301-digit decimal, which raises `ValueError` (R2-1) (`pdf_reset_edges.txt`) |

### AC table (changed ACs only)
| AC | Test | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 (N-1) | A25 (7 masked + 2 own-too-wide), A28 | yes: exact size, value and mask, the bound, and the own-value `SvdError` | yes |
| AC2 (R1-4) | A27 ×2 | yes: `type is str`, exact padding and case, ints for widths/enums | yes |
| AC3 (R1-1) | A26 13 cells × {crosscheck, build_part, CLI} | yes: match/mismatch/not_compared, the field never missing, CLI exit 0 with no `error:` | yes |
| AC4 (R1-2) | A29 | yes: exact pinned URL, sha unchanged, registry loads | yes |
| – (R1-3) | A30 ×5 | yes: `--no-index` ignore rule; `.gitkeep` not ignored and tracked | yes |

### Lessons
| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| L1 | no new public args | – | unchanged |
| L2 | N-1 shape | yes | real files have 0 inherited-too-wide registers. The rule is a user decision (amendment 2), locked by A25/A28 and the probe |
| L3 | R1-1 | yes | non-numeric cells become `not_compared` and are counted (17 on real NXP). Exception: R2-1 (pathological length) |
| L4 | outputs | yes | Verify 3 recount with N-1 masking is equal; my hashes equal Verify 3's |

### Findings
| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R2-1 | nit | `ingest/registers.py` `_pdf_reset` | A decimal reset cell longer than 4,300 digits raises `ValueError` (Python's int-string limit), contrary to the docstring "never raises". Through `build_part` or the CLI this is a loud exit 1, not a crash. It needs a pathological PDF cell from a checksum-registered PDF. | `evidence/reviewer2/pdf_reset_edges.txt` | Cap the digit count (e.g. > 20 digits → None, "not compared"), or soften the docstring. A later task is fine. |
| R2-2 | nit | `README.md` Registers, PowerShell block | Since the December 2025 Windows updates (KB5074596), `Invoke-WebRequest` in Windows PowerShell 5.1 shows an interactive security prompt unless `-UseBasicParsing` is given. The README line works after the user answers the prompt. In PowerShell 7 the flag is harmless. | Microsoft support article 5074596 | Add `-UseBasicParsing` to the line. |
| R2-3 | nit | `data/sources.yaml` `lpc55s69-svd`; README NXP step | The NXP pack version is not recorded, and the README points at the latest pack on keil.arm.com. A newer pack may contain a different `LPC55S69_cm33_core0.xml`. In that case `--verify` fails loudly (good), but the registered file cannot be reproduced from the instructions. This is the NXP sibling of R1-2. | `sources.yaml` revision "SVD version 1.0 (LPC55S69_DFP pack)" | Record the pack version the user downloaded (e.g. `LPC55S69_DFP <x.y.z>`) in `revision` and in the README. A later task is fine. |

**Verify's known-limit candidates, judged:**
- **K-1:** nit, agree. A 2-level or unbalanced `(` in the reset cell gives `field_missing_in_pdf` plus `unparsed`. It is loud, but it is a false mismatch on a malformed cell, and it is absent from the samples.
- **K-2:** nit, agree. A reserved line with a nested cell is listed only as `unparsed`, and the status is unaffected.
- **K-3:** nit, agree. The stale comment at `ingest/svd.py:253`. It is a one-word fix ("inherited: masked below") that can go into the next change to the file.
- **C-4:** agree. The Coder compared against a stale `sources.yaml`. My hashes equal Verify 3's, and the only change is ESP `source.url`.
- **C-5:** stands. The README commands and the keil step have not been executed on Windows.

### Earlier findings resolved?
- **R1-1:** resolved. It now parses with an explicit base (`01`, `007` → decimal; `010` ≠ 8). Non-numeric cells and `1 (R/W)` → `not_compared`, and the field stays recognized. A26 locks the crosscheck, build_part and CLI paths. Cause line accepted. The residual edge is R2-1.
- **R1-2:** resolved. The URL is pinned, the sha256 is the same (Verify 3 downloaded the pinned file again), and the README has the PowerShell and NXP steps. The `manual: true` on ESP remains the intended deviation from AC4 and should be confirmed at G2. Residual nits: R2-2, R2-3.
- **R1-3:** resolved. `data/structured/*/` is ignored, `.gitkeep` is tracked, and A30 locks both.
- **R1-4:** resolved. A27 pins the exact hex-string format. No code change was needed.
- **N-1:** resolved. Inherited values are masked to the size, and the register's own too-wide values still raise. Locked by A25, A28 and `probe_inherited_mask_sizes`. The only leftover is the stale comment K-3.
- **N-2, N-3:** unchanged, still known limits or next work.

### Checked, no issues
- No leftover base-0 parsing (`int(…, 0)`) or dead helper in `ingest/`.
- The widened field regex has disjoint alternatives, so there is no catastrophic backtracking (Verify 3 timed 20,000-char lines).
- Determinism: real outputs are equal to Verify 3's by sha256.
- `download.py` is still a one-line change.
- The duplicated `manual: true` on `lpc55s6x-um` in `sources.yaml` is already in Base, so it is not part of this diff.

### Open items for G2
- **Commit hygiene:** the 3 new locked probes (`probe_inherited_mask_sizes.py`, `probe_nxp_line_shapes.py`, `probe_reset_cell_grammar.py`) are untracked (`??`), so they must be added explicitly in the G2 commit. Evidence folders stay out.
- **Confirm:** ESP `manual: true` (non-PDF URLs are never auto-fetched); the caps (already confirmed in amendment 2).
- **Known limits:** V2-1..V2-4 and N1 (accepted 2026-12-17); N-2; N-3; K-1; K-2; K-3; R2-1; R2-2; R2-3; C-5.
