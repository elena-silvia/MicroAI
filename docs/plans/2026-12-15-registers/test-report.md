# Test report: registers (step 5, Option C)

**Tester (red), 2026-12-15.** Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746`. **Lock:** `lock beb94af57fc1` (35 files).

Inputs read:
- `DEV_PIPELINE.md` §3, §5, §14 and Appendix B;
- `LESSONS.md` L1–L4;
- `pipeline.md`;
- `plan.md` §1–§5 and §7–§10. The Read tool also displayed §6; I did not use it for test design, and every test traces to §2/§4/§7 or to the real files.

## Baseline
Command: `python -m pytest -p no:cacheprovider --basetemp <fresh tmp> --junitxml docs/plans/2026-12-15-registers/evidence/tester/baseline.xml` (untouched Base)

| Run | Result | Evidence |
|---|---|---|
| default suite | **463 passed, 30 deselected**, exit 0 | `evidence/tester/baseline.xml`, `baseline.txt` |
| `-m samples` | 18 passed, exit 0 | `evidence/tester/baseline-samples.txt` |
| `pcheck.py probes` | 21 passed (parsing 8, chunking 13), exit 0 | `evidence/tester/baseline-probes.txt` |

There were no existing failures.

## Attack matrix

### Real-file ground truth (checked by the Tester; scripts kept in /tmp, not delivered)

**Identity**
- `esp32s3.svd` sha256 `d7629249…e879e17`, version 21.
- `LPC55S69_cm33_core0.xml` sha256 `c456f5dd73883f75d3eda2d25bb90808f7233cbf8b470e5b05dc4091eef2d995`. Plan §3's tail `…5c67c5ea2` is wrong (CR-1 f).

**ESP SVD**
- Peripherals: 54, of which 7 are derived. Derived peripherals have only name, description, baseAddress and interrupt, with no groupName. There are no chains, no missing targets, and no derived peripheral before its base.
- Device defaults: `resetValue 0x00000000`, `resetMask 0xFFFFFFFF`. There is no device-level size or access.
- Registers: 2,053 `<register>`.
  - 1,296 have no own resetValue.
  - 16 have no `<fields>`.
  - 5 have register-level access (RSA `*_MEM`, RNG DATA).
  - 96 use register `dim` (`KEY[%s]`, `IN_CONF0_CH%s`); 7 of those use a range `dimIndex` (`0-53`, `4-7`).
- **Field `dim`: 29 fields** (RMT `CH%s_*`), with dimIndex `0-3`/`4-7`/`0-7` and dimIncrement 0x1 (CR-1 a).
- No clusters, no enums, no modifiedWriteValues.
- Number forms: hex everywhere except dim, bitOffset and bitWidth (decimal).
- `UART0` at `0x60000000`. `UART1` (`0x60010000`) and `UART2` (`0x6002E000`) derive from it.
- `CONF0` at 0x20, reset 0x1000001C, **27 fields** (plan says 28, CR-1 f). BIT_NUM is 2:3 (reset 3), STOP_BIT_NUM 4:5 (reset 1), MEM_CLK_EN 28 (reset 1), all read-write.
- `INT_CLR` at 0x10 has 20 write-only fields at bits 0–19 and no own reset.
- `AES.KEY[%s]`: dim 8, increment 4, offset 0.
- `RMT.CH%s_RX_CONF0`: offset 0x30, increment 8, dimIndex 4-7.

**NXP SVD**
- Peripherals: 96, of which 46 are derived. No chains or missing targets.
- No device defaults: every register carries size, access, resetValue and resetMask (dec or hex).
- 571 registers have a mask other than 0xFFFFFFFF; `USART0.CFG` has 0xFDDBFD.
- 70 dim registers. dimIndex appears only in list form: `0,1,…`, `0,1`, `0,1,2,3,4`, and `1,2,3,4` (`ADC0.CV%s`).
- 8 clusters, all with dim: `DMA0.CHANNEL[%s]` ×23 at 0x400, increment 0x10, with CFG/CTLSTAT/XFERCFG. Two clusters have a **dim register inside** (`PLU.LUT[%s]`×26 / `LUT_INP_MUX%s`×5, and `GPIO.B/W[%s]` / `B_/W_[%s]`×32) (CR-1 c).
- 376 alternateGroup.
- 2,219 enumeratedValues and 7,987 enumeratedValue (value given as dec or hex, never `#`).
- modifiedWriteValues `oneToClear`: 12 on fields, **3 on registers** (CR-1 b).
- One field with access `read-writeOnce` (SYSCTL `SCKINSEL`).
- Peripheral-level `alternatePeripheral` ×33 and `headerStructName` ×10.
- `USART0` at 0x40086000 (the same address as `FLEXCOMM0`). `USART1` derived at 0x40087000.
- `CFG` enums: ENABLE DISABLED 0 / ENABLED 0x1; DATALEN BIT_7/8/9; PARITYSEL NO 0 / EVEN 0x2 / ODD 0x3.

**Independent counts after expansion** (own script, also `count_svd_xml` in tests)

| SVD | Peripherals | Registers | Fields | Enums |
|---|---|---|---|---|
| ESP | 54 | 4,000 | 10,447 | 0 |
| NXP | 96 | 2,654 | 9,571 | 22,228 |

**Real chunks** (`chunk_document`, counter `len(t)//4+1`, default budget)

| Doc | Register | Chunks | chunk_type | Address | Pages | Note |
|---|---|---|---|---|---|---|
| ESP | `UART_CONF0_REG` | 2 | `register` | `0x0020` | 956–957 and 957 | 23+4 = 27 lines `- UART_X (R/W): …` |
| ESP | `UART_INT_CLR_REG` | 1 | `register` | `0x0010` | 954–955 | 20 lines, all `(WT)` |
| NXP | `CFG` | 4 | `table` | `0x000` | 640–641, 641, 642, 642 | section path `34.6 Register description › 34.6.1 USART configuration register` (no chapter heading) |

Some NXP titles carry no group (`34.6.10 FIFO Configuration register`). They can't be resolved to one peripheral, because I2S0, SPI0 and USART0 all have FIFOCFG.

### Matrix (entry points: `svd.load_svd`, `svd.parse_number`, `registers.build_registers`, `crosscheck`, `lookup`, `build_part`, `main`/CLI, `download.load_sources`/`process`)

| Class | Attack | Locked tests | Probes |
|---|---|---|---|
| entry paths | Each public function directly, and every route through `build_part` → CLI: `--part`, `--chunks`, exit 0/1/2 and the report line. The real CLI path uses the real `sources.yaml` and `data/raw`. Also `download.load_sources`/`process` with `svd`. | T12, T13 CLI ×9, M14–M17, S6, `test_t12_svd_doc_type_accepted` | `probe_l1_type_matrix` |
| tampering / forgery | Wrong sha256 (checked before parsing, and the file is not even XML). External, parameter and billion-laughs entities. A frozen model. A tampered registers dict (missing target, derivation cycle, base deleted). Inputs mutated by crosscheck or lookup. | T12 checksum, M7, M9, M13, T10 no-mutation, T11 | `probe_xml_hostile`, `probe_lookup_tampering`, `probe_crosscheck_invariants` |
| malformed input | Malformed or truncated XML, wrong root, empty file, missing name/offset/base/bitOffset/value, bad literal, missing file. Every unsupported shape: `derivedFrom` on register/cluster/field/enumeratedValues, `bitRange`, `lsb`/`msb`, `alternateRegister`. Derived chain and missing target. dim without increment and dimIndex count mismatch. Broken JSONL. A register chunk missing keys. Unicode text. | T6 ×21, T3, T4, M12, M17, M6, M10 | `probe_parse_number_grammar` |
| ordering | Chunk order reversed or shuffled; register split over 2–4 chunks; alternate views at one offset; dimIndex list not starting at 0 (offset follows position, not value); range dimIndex starting at 4. | M11, T8 split ×2, T5, T4, S5 reversed | `probe_crosscheck_invariants` (300 permutations) |
| type and value edges | Bits `"0"` / `"3:2"` / `"31:0"`; per-field reset from the reset value; reset mask covering a field fully vs not at all (CR-1 e); 32-bit values; `#`-binary; unicode digits, underscores and signs refused; the `read-writeOnce` string kept. | T1 ×33, T7, M2 | `probe_parse_number_grammar` (4,021 strings), `probe_dim_random_invariants` |
| budget and caps | Huge counts: real ESP 4,000 registers and NXP 22,228 enums; deep nesting (200k) and an entity blow-up must stay bounded (< 3 s). | S3, S6 | `probe_xml_hostile` |
| leaks | No tmp or home paths in registers.json or crosscheck.json; only registers.json and crosscheck.json in `<out>/<part>/` (no temp files left). | M15, T12 | — |
| legacy | All 463 Base tests and 21 Base probes must keep passing. The SVD entries in `sources.yaml` break `test_real_sources_yaml_is_valid` (`.pdf` only): CR-1 g. | Base suite (unchanged) | existing 21 |
| **L1** exact types | A type-class matrix for every public argument: `path`, `text`, `device`, `source`, `registers`, `chunks` (str, tuple, dict, non-dict items), `part`, `peripheral`, `register`, `sources_path`, `raw_dir`, `out_dir`, `chunk_paths` (single str, tuple, non-path items) and `argv` (str). Covers bool-for-int and int-for-path (`load_svd(0)` would open fd 0). No coercion, nothing written. | T13 ×94 parametrized cases + `test_t13_cli_argv_type`, M8 | `probe_l1_type_matrix` (154 calls) |
| **L2** shapes from real files | A test for every shape seen in the two files (above), including the unlisted ones (field dim, register-level mwv, nested dims, alternatePeripheral, register access with no fields). Every listed unsupported shape raises `unsupported`. Samples tests lock each handled shape against the real files. Real chunk shapes are locked as a green control. | T2–T6, M1–M5, S1, S2, S4 shapes | `probe_dim_random_invariants` (150 random SVDs) |
| **L3** never force when unsure | Ambiguous ESP prefix (`FOO_BAR_CTRL_REG` → FOO+BAR_CTRL or FOO_BAR+CTRL); NXP group with 2 non-derived instances. Neither is matched or cited, and both are counted. An unmapped access code is `unmapped`, not a mismatch. Text chunks are ignored. svd_only and pdf_only are counted, and the SVD-side statuses add up to all registers. | T9 unmapped, T10 ×4, T8 text, S5 | `probe_crosscheck_invariants` |
| **L4** nothing lost | Counts and key multisets of (peripheral, offset, field, bit) and (…, enum, value) compared with an independent expansion: synthetic in T7, real in S3. Every enum present. | T7 nothing-lost, S3 ×2 | `probe_dim_random_invariants` |

## Red

### Tests written (IDs in names; AC/L in docstrings)

| File | Tests (incl. parametrized) | Content |
|---|---|---|
| `tests/test_svd.py` | 96 | T1–T6, T13 (svd), M1–M9. Synthetic ACME/FOO XML copying the real element shapes |
| `tests/test_registers.py` | 129 | T7–T13, M10–M17. Synthetic chunk dicts with the exact `Chunk.to_dict()` keys and AC6 line formats. Also holds the independent `count_svd_xml` |
| `tests/test_registers_samples.py` (`samples`) | 17 | S1 ×4, S2 ×4, S3 ×2, S4 ×3 (**`test_s4_real_chunk_shapes` = GREEN CONTROL**, uses only step-4 code), S5 ×2, S6 ×2 (real sources + CLI, byte-identical) |
| `tests/test_download.py` (+1, existing unchanged) | 1 | `test_t12_svd_doc_type_accepted` |
| `docs/plans/_probes/registers/` | 7 probes | import_light, parse_number_grammar, l1_type_matrix, dim_random_invariants, crosscheck_invariants, xml_hostile, lookup_tampering (synthetic only, each < 0.4 s on the reference) |

New-module imports sit inside tests and the `cli` factory fixture (Appendix B), so every file collects on Base.

The report schema, number format and cluster register names are read only through the helpers `_counts`, `_entry` and `_int`, and through separator-free name comparison (CR-1 c, d).

### Red, 3× (serial, fresh `--basetemp` each)

| Run | Default suite | `-m samples` | Probes |
|---|---|---|---|
| 1 | 226 failed, 463 passed, exit 1 | 16 failed, 19 passed, exit 1 | 7/28 failed, exit 1 |
| 2 | identical | identical | identical |
| 3 | identical | identical | identical |

Evidence: `evidence/tester/red-{unit,samples,probes}-run{1,2,3}.{txt,xml}` and `red-analysis.txt`. Per-test outcomes are identical across the 3 runs (no flakiness).

**Reasons** (from the junit XML):
- 240 new tests fail with `ImportError` (`ingest.svd` / `ingest.registers` missing).
- 2 fail with an assertion showing the missing behaviour:
  - `test_t12_svd_doc_type_accepted`: `'svd' in DOC_TYPES`;
  - `test_t12_real_sources_yaml_registers_both_svds`: the SVD entries are absent.
- 1 green control passes (`test_s4_real_chunk_shapes`).
- All 463 pre-existing tests and 18 pre-existing samples tests still pass.
- The 7 new probes exit 1 on Base (import fails, as expected); the 21 old probes pass.

There are no collection, fixture or syntax errors.

### Validation outside the repo (tests are satisfiable, not over-fitted)
- **Setup:** `/tmp/val` is a `git ls-files` copy of Base, plus the Tester's throwaway reference `ingest/svd.py` and `ingest/registers.py`, plus `DOC_TYPES` + svd and the two `sources.yaml` entries. None of it is delivered.
- **Unit results:** 688 passed. The 1 failure is `test_real_sources_yaml_is_valid` (CR-1 g, as predicted).
- **Other results:** samples 35/35 and probes 28/28 (`evidence/tester/validation-reference.txt`).
- **What the reference's cross-check gives on the real samples** (information only):
  - ESP: match 15, mismatch 2 (`FIFO` access; `CLKDIV` field `FRAG` vs PDF `CLKDIV_FRAG`), pdf_only 0, ambiguous 0.
  - NXP: match 9, ambiguous 3 (`FIFOCFG`/`FIFOSTAT`/`FIFOTRIG`: I2S0/SPI0/USART0, untitled group).

### Checks

| Check | Result | Evidence |
|---|---|---|
| `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers --phase red` | `Red scope OK (4 allowed paths)`, exit 0 | `evidence/tester/red-scope.txt` |
| `pcheck.py constraints` | 0 secret hits; review hits are the probes' deliberate broad `except` blocks, which report any exception as a defect (exit 1) and are not swallowed | — |
| `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers docs/plans/DEV_PIPELINE.md` | `Locked 35 file(s) (lock beb94af57fc1)`, exit 0 | `evidence/tester/red-snapshot.txt` |

### Change requests
- **CR-1** (pipeline.md):
  - (a) field-level dim;
  - (b) register-level modifiedWriteValues;
  - (c) cluster register names and nested dims;
  - (d) report schema and number format;
  - (e) reset-mask rule;
  - (f) plan ground-truth errors (CONF0 27 fields, NXP sha tail);
  - (g) the existing `.pdf` test breaks under AC4 and needs approval;
  - (h) information only.

  Items (a)–(f) are locked as proposed, so Build can start. Item (g) blocks a green full suite until it is decided.

## Re-lock, amendment 1 (CR-1 approved a–g, 2026-12-15)

### Approved test edit (CR-1 g)
`tests/test_download.py::test_real_sources_yaml_is_valid`:
- **Before:** every registry `filename` had to end in `.pdf`.
- **After:** `doc_type: svd` must end in `.svd` or `.xml`; every other doc type must still end in `.pdf`.
- Nothing else changed: the id check stays, and the assertion messages now name the file.

Demonstration (`evidence/tester/cr1g-demo.txt`, a scratch harness that patches `download.load_sources`, exit 0):

| Input | Result |
|---|---|
| Base `sources.yaml` (PDFs only) | passes |
| plus `svd` entries `.svd` / `.xml` | passes |
| a datasheet named `.svd` | rejected |
| a reference_manual named `.xml` | rejected |
| an errata named `.txt` | rejected |
| an `svd` named `.pdf` | rejected |
| an `svd` named `.json` | rejected |
| required ids missing | rejected |

- **On Base:** `tests/test_download.py` gives 10 passed and 1 failed. The failure is the expected red `test_t12_svd_doc_type_accepted`.
- **Out-of-repo reference** (`/tmp/val`): the full suite now passes, 689 passed.

### Amendment 1 against the locked tests
- **Inconsistency:** the CR-1c example `LUT0_INP_MUX3` contradicts the CR-1c rule `<CLUSTER><i>_<REG>`. The cluster is `LUT[%s]` and the register is `LUT_INP_MUX%s`, so the rule gives `LUT0_LUT_INP_MUX3`. Locked S2 (`test_s2_nxp_clusters_and_dims`) follows the rule: it compares names with separators removed and expects `LUT{i}LUTINPMUX{j}`. A Coder who follows the example fails S2. Not changed; the Orchestrator needs to correct the example.
- **Ambiguity:** CR-1d says "reset values" are `"0x…"` hex strings. The locked tests read register `reset_value`/`reset_mask`, offsets, sizes, base addresses, enum values and `address` through `_int`, which accepts both an int and `"0x…"`. That is compatible, just looser than the amendment. The locked tests also require each **field** `reset` to be an exact int or `null` (`test_t7_schema_keys_and_types`, `test_t7_bits_strings_and_per_field_reset`, S1, `probe_dim_random_invariants`). If "reset values" were read to include the field `reset`, those tests would fail. Proposal: clarify that the field `reset` is an int (or `null`).
- Everything else in amendment 1 (a, b, d, e, f) matches the locked tests.

### Lock
- **Command:** `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers docs/plans/2026-12-15-registers/plan.md tests/test_download.py --replace`
- **Result:** `Locked 35 file(s) (lock 8e18b6b598b4)`. `verify-snapshot` reports `Snapshot OK`, and Red scope is OK (`evidence/tester/cr1-relock.txt`).

### Re-lock after the wording fixes (2026-12-15)
- The CR-1c example is now `LUT0_LUT_INP_MUX3`, and CR-1d now keeps field `reset` an int or null. Both match the locked tests.
- `snapshot … plan.md --replace` gave `Locked 35 file(s) (lock b85992535dd7)`, and verify-snapshot is OK (`evidence/tester/cr1-relock2.txt`).

## Verify, attempt 1

**Tester (verify), 2026-12-15.** Fresh agent; only receipts produced in this session count. Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746` (`git rev-parse HEAD` = Base). Expected lock from the brief: `b85992535dd7`. Evidence: `evidence/tester-verify/`.

**Verdict: FAIL.** All contract checks pass: anchor, snapshot, locked tests 3×, regression set, probes, and the full suite reconciliation. Adversarial probing found 3 minor defects (V1-1 to V1-3) on the direct API and the CLI. None of them affects the real outputs, which I verified independently.

### Checks
| # | Command | Result |
|---|---|---|
| 1 | `python -I /tmp/verify_anchor_818/anchor.py docs/plans/2026-12-15-registers b85992535dd7` (fresh copy of the brief's script, outside the repo) | `ANCHOR OK (lock b85992535dd7, 35 files)`, exit 0 |
| 1 | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (35 locked, lock b85992535dd7)`, exit 0 |
| 2 | `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py -p no:cacheprovider --basetemp <fresh>` ×3 | 236 passed ×3, exit 0; per-test outcomes identical (`locked-unit-run{1,2,3}.{txt,xml}`) |
| 2 | `python -m pytest -m samples tests/test_registers_samples.py -p no:cacheprovider --basetemp <fresh>` ×3 | 17 passed ×3, exit 0; identical (`locked-samples-run{1,2,3}.*`) |
| 3 | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py` | 453 passed, exit 0 (`regression.txt`); no lint configured |
| 4 | `python -I docs/plans/pcheck.py probes` (before new probes) | `Probes OK (28 passed)`, exit 0 (`probes-existing.txt`) |
| 4 | same, after adding 3 verify probes | `Probes OK (31 passed)`, exit 0 (`probes-with-new.txt`) |
| 4 | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers --add` | `Locked 38 file(s) (lock c82fc195e5f7)`; verify-snapshot OK; the anchor with `c82fc195e5f7` gives `ANCHOR OK (38 files)` (`snapshot-add.txt`) |
| 5 | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml evidence/tester-verify/full-suite.xml` | **689 passed, 47 deselected**, exit 0 |

**Reconciliation by test ID against `evidence/tester/baseline.xml`:**
- All 463 baseline IDs are present and unchanged (pass).
- 0 IDs are missing.
- There are exactly 226 new IDs, all passing: test_svd 96, test_registers 129, test_download 1. That equals the 226 red failures in the default suite.
- The 47 deselected are the 30 old and 17 new `samples`/`integration` tests.

### Real outputs (built into a temp dir, never into `data/`)
`build_part(part, chunk_paths=[<tmp jsonl>], out_dir=<tmp>)`, with chunks generated from `data/parsed/*` by `chunk_document` and the counter `len//4+1` (`repro/build_real.py`):

| Part | Peripherals | Registers | Fields | Enums | Match | Mismatch | svd_only | pdf_only | Ambiguous |
|---|---|---|---|---|---|---|---|---|---|
| ESP32-S3 | 54 | 4,000 | 10,447 | 0 | 15 | 2 | 3,983 | 0 | 0 |
| LPC55S69 | 96 | 2,654 | 9,571 | 22,228 | 9 | 0 | 2,645 | 0 | 3 |

- **Nothing lost (L4), recounted independently** (`repro/recount_real.py`, my own expansion, not the tests' `count_svd_xml`): the multiset of registers (peripheral, name, absolute offset, size, reset value, mask) and fields (name, bit offset, width, **per-field reset**, sorted enums), plus the derived peripherals, equals registers.json exactly for both SVDs. Derived peripherals hold `registers == []`.
- **Determinism:** the sha256 of both output files is identical under `PYTHONHASHSEED` 0, 1 and 12345.
- **Partial reset masks (judged against L3):** NXP has 20 fields that their register's `resetMask` covers only partly (e.g. `POWERQUAD.gpreg0.gpreg` 31:0 with mask 0x0007CF73; `CASPER.CTRL0.ABOFF` 12:2). They get `reset: null`, and the register keeps `reset_value` and `reset_mask`. Nothing is guessed and nothing is lost, so I judge this **correct**. 1,718 NXP fields lie wholly outside the mask and are also `null`. ESP has none.
- **The 2 ESP mismatches are genuine.**
  - `UART0.FIFO.RXFIFO_RD_BYTE`: the TRM p947 chunk says `(RO)`, while the raw SVD field has `access read-write`. The sources really disagree.
  - `UART0.CLKDIV`: the TRM p955 has `UART_CLKDIV_FRAG`, which normalizes to `CLKDIV_FRAG`, while the SVD field is `FRAG` (bits 23:20). This is a naming difference only, correctly reported as `field_missing_in_pdf FRAG` plus `field_not_in_svd CLKDIV_FRAG`. The plan's normalization strips only the group prefix, so this is the expected outcome.
- **The 3 NXP ambiguous are genuine and correctly withheld (L3).**
  - `FIFOCFG`/`FIFOSTAT`/`FIFOTRIG` (0xE00/0xE04/0xE08) exist in I2S0, SPI0 and USART0. All three are non-derived, at the same base 0x40086000 (FLEXCOMM0), and have the same offsets.
  - The chunks' section path is `34.6 Register description › 34.6.1x FIFO … register`, with no group token. The chapter ("Chapter 34: … USARTs") appears only in the page running header, which step 4 drops.
  - Not choosing is right. Possible later improvement (not a defect): carry the chapter title into `section_path`.
- **Access-code mapping on the real ESP chunks is complete.** The codes present are R/W ×82, RO ×21, R/WTC/SS ×20, WT ×20 and R/W/SS/SC ×2. All are in `ACCESS_MAP`, so `unmapped_access = 0`.
- **Citation pages, spot-checked with `pdftotext` on the raw PDFs:**
  - ESP: FIFO p947, CLKDIV p955, CONF0 pp956–957 (its caption is on 956 and 957), IDLE_CONF p960.
  - NXP: the `(NAME, offset …)` captions for CFG p640, CTL 643–644, STAT 644–645, INTENSET 645, INTENCLR 646, BRG/INTSTAT 647, OSR/ADDR 648.
  - All of these agree with the citations.
- **NXP `not_compared` = 17.** These are field resets where the SVD mask leaves the reset undefined, or where the PDF says `NA`. They are reported, not counted as mismatches, which is correct under L3.

### Adversarial probes (new classes)
| Class | Result |
|---|---|
| XML attacks, UTF-8 (DTD, ENTITY, external, billion-laughs) | refused by the `<!DOCTYPE`/`<!ENTITY` byte check, `SvdError` (existing `probe_xml_hostile`) |
| XML attacks, **UTF-16 correctly declared** (LE BOM and BE BOM) | **V1-1**: internal entities are **expanded silently**, without `SvdError`. External entities stay unread ("undefined entity"), and billion-laughs is stopped by expat 2.9's amplification limit |
| Huge `dim` | **V1-2**: `<dim>4000000000</dim>` (with or without a range dimIndex) raises `MemoryError` after about 2 s under a 1.5 GB cap. Nested dim clusters 1000×1000×10 raise `MemoryError` after 14 s. `dim` 1e6 loads 1M registers in 1.9 s |
| dimIndex edge forms | empty entry, trailing comma, duplicate, backwards, negative, mixed range+list, `%s` injection, letter range and count mismatch all raise `SvdError` in register, field and cluster positions. Letters, spaces and ranges starting at n>0 expand by position. Locked as `probe_dimindex_edges` |
| Negative or overflow numbers | signs raise `SvdError`; `bitOffset+bitWidth > size` raises `SvdError` (also via field dim). Nits: an offset above 32 bits, a reset value or mask wider than `size`, an enum value wider than its field, overlapping fields and `dimIncrement 0` are all accepted (none occurs in the real files) |
| Reset mask full/none/partial/undefined | correct (see above). Locked in `probe_reset_mask_lookup` |
| `lookup` on cluster registers and derived peripherals | DMA0 `CHANNEL0_CFG` 0x40082400, `CHANNEL22_XFERCFG` 0x40082568, DMA1 (derived) 0x400A7400, `PLU.LUT0_LUT_INP_MUX3` 0x4003D00C, `USART7.CFG` 0x40098000, `UART2.CONF0` 0x6002E020. A tampered derived-of-derived chain resolves. Locked synthetically in `probe_reset_mask_lookup` |
| Cross-check: duplicated chunks, the other part's chunks, chunks labelled with another `part`, 13 odd `register_name` forms on real data and 17 on synthetic data | counts unchanged under duplication, and citations deduplicated. Foreign chunks are all `pdf_only`, with no false match. Every odd name goes to `pdf_only`, so none is lost or guessed. Locked as `probe_crosscheck_names_seeds` (each chunk counted exactly once, plus determinism across 3 hash seeds) |
| Malformed chunk at the CLI | **V1-3**: a JSONL row with `register_name` but without `chunk_type` raises an uncaught `KeyError` traceback |

New probes, all synthetic, each under 0.3 s, all locked:
- `docs/plans/_probes/registers/probe_dimindex_edges.py`
- `docs/plans/_probes/registers/probe_reset_mask_lookup.py`
- `docs/plans/_probes/registers/probe_crosscheck_names_seeds.py`

The failing classes (V1-1, V1-2) are **not** locked as probes yet. That is the class-regression step (§7.6) the Orchestrator orders.

### Defects
- **V1-1 · minor · `ingest/svd.py` `load_svd` · the DTD/entity refusal is bypassed by UTF-16.**
  - The guard `b"<!DOCTYPE" in data or b"<!ENTITY" in data` only sees ASCII-compatible encodings.
  - A UTF-16 file with `encoding="UTF-16"` and `<!DOCTYPE device [<!ENTITY e "X">]>` loads, and `&e;` is expanded into descriptions. A 4-level laughs file gives a 3,000-character expansion.
  - This contradicts the module docstring ("DTDs are refused outright") and the hostile-XML criterion (raise `SvdError` without expanding).
  - **Reachability:** the direct API `load_svd(path)`. Through `build_part` or the CLI, only for a file whose sha256 is registered in `sources.yaml`.
  - **Impact:** bounded. No local file is read, and expat caps amplification.
  - **Fix direction:** refuse at parser level regardless of encoding. For example, use an `ET.XMLParser` whose expat `StartDoctypeDeclHandler`/`EntityDeclHandler` raises, or decode with the declared or BOM encoding before checking.
  - **Class to lock:** every encoding expat accepts (UTF-8, UTF-16 LE/BE with BOM, UTF-16 without BOM, ISO-8859-1) × {internal, external, parameter entity, DOCTYPE without entities}.
  - Repro: `evidence/tester-verify/repro/v1-1_utf16_dtd.py` → `v1-1.out`.
- **V1-2 · minor · `ingest/svd.py` `_expand` · `dim` expansion is unbounded.**
  - A file under 1 KB with `<dim>4000000000</dim>` raises `MemoryError` (not `SvdError`). Without a memory cap it would try to allocate gigabytes.
  - Nested dim clusters multiply the work.
  - **Reachability:** as for V1-1 (direct API; checksum-gated through `build_part` and the CLI).
  - The real maxima are small: the largest dim is 54, and there are 4,000 registers in total.
  - **Fix direction:** cap `dim` (e.g. ≤ 65,536) and the expanded registers or fields per peripheral, and raise `SvdError("unsupported …")` above the cap.
  - Repro: `repro/v1-2_dim_edges.py` → `v1-2.out`.
- **V1-3 · minor · `ingest/registers.py` `crosscheck` · a malformed chunk raises `KeyError`, not `ValueError`.**
  - `c["chunk_type"]` is read before `_check_chunk`, and `_need_registers` does `registers["peripherals"]`. So a chunk dict without `chunk_type`, or a registers dict without `peripherals`, raises `KeyError`.
  - Through the CLI (a public path) this escapes `main`'s `except (SvdError, ChecksumError, ValueError)` as a traceback. The process still exits 1, but not through the AC5 error path.
  - **Fix direction:** include `chunk_type` in the validated keys, raise `ValueError` for a missing `peripherals`, and lock the class "every required chunk key missing → `ValueError`/exit 1 with `error:`".
  - Repro: `repro/v1-3_cli_keyerror.py` → `v1-3.out`.
- **Nits (no fix required, listed for the Reviewer):**
  - `R[%s]_%s` leaves a literal `%s` in the name.
  - dimIndex `01-02` yields `R1`/`R2`.
  - `dimIncrement 0` stacks registers at one offset.
  - Values wider than `size` (offset, reset value, mask, enum value) are accepted.
  - `register_address` `0X20` is rejected. Step 4 always emits `0x`.
  - `lookup`'s close matches are case-sensitive: `conf0` suggests nothing.
  - `crosscheck` ignores each chunk's `part`/`doc_id`. `build_part` guards this per file.

### Lock
`lock c82fc195e5f7`: 38 files, the earlier 35 plus 3 verify probes.

## Regressions for V1-1..V1-3

**Tester (verify), 2026-12-15, ordered by the Orchestrator under §7.6.** The contract, within AC1/AC5 fail loudly:
- **V1-1:** a DOCTYPE or ENTITY declaration in any encoding raises `SvdError` before any expansion. The check is made by the parser, not a byte search.
- **V1-2:** `dim` must be 1..65536 per array, with at most 1,000,000 expanded registers per device. Anything beyond raises `SvdError` before allocating. No `MemoryError` or `OverflowError` may escape.
- **V1-3:** a malformed chunk or registers dict raises `ValueError` with a clear message. The CLI prints `error: …` and exits 1, with no traceback.

The caps were chosen by the Orchestrator; the user confirms them at G2.

### Tests added (IDs A1–A16; docstrings name V1-x and the AC)
| ID | File | Cases | Entry path | Asserts | Red now |
|---|---|---|---|---|---|
| A1 | test_svd.py | 70 = 10 encodings × 7 declaration kinds | `load_svd` | `SvdError` matching dtd/doctype/entit. Encodings: UTF-8 ±BOM, UTF-16 LE/BE with BOM, UTF-16/UTF-16LE/UTF-16BE without BOM, ISO-8859-1, windows-1252, US-ASCII. Kinds: internal entity used/unused, DOCTYPE only, DOCTYPE SYSTEM dtd, external entity, parameter entity, small laughs | 30: UTF-16 ×5 encodings × 6 kinds, `DID NOT RAISE`. UTF-16 external entity is already `SvdError` (expat "undefined entity"); the 35 non-UTF-16 cases are caught by the byte search |
| A2 | test_svd.py | 10 | `load_svd` | control: the same SVD without a declaration loads in every encoding and equals UTF-8 | 0 (green control) |
| A3 | test_svd.py | 1 | `load_svd` | `<!DOCTYPE`/`<!ENTITY` as character data only (CDATA, comment, escaped text) is not a declaration: it loads and keeps the text | 1: the byte search refuses it (`SvdError: unsupported: DTD …`), which shows the detection must happen in the parser |
| A4 | test_svd.py | 4 | `load_svd` | dim exactly 65536 loads (register, register + range index, cluster, field) | 0 (boundary control) |
| A5 | test_svd.py | 5 | `load_svd` | dim 65537 raises `SvdError` (register; range and list index; cluster; field) | 5, `DID NOT RAISE` |
| A6 | test_svd.py | 5 | `load_svd` in a child process (1 GiB address space, 20 s) | huge dim (4e9, 1e30, range 0-3999999999, cluster, field) raises `SvdError` | 5, `ESCAPED MemoryError` |
| A7 | test_svd.py | 1 | child process (4 GiB, 120 s) | exactly 1,000,000 registers per device load (2 peripherals × cluster 1000 × register 500) | 0 (boundary control, 2 s) |
| A8 | test_svd.py | 3 | child process (1 GiB, 20 s) | more than 1,000,000 registers raises `SvdError`: one over across peripherals, nested 1000×1000×2, three levels 1e9 | 3 (`LOADED 1000001`, `LOADED 2000000`, `ESCAPED MemoryError`) |
| A9 | test_registers.py | 1 | `build_part` | UTF-16 DTD with a registered sha raises `SvdError`; nothing written | 1, `DID NOT RAISE` |
| A10 | test_registers.py | 1 | CLI | the same file gives exit 1, `error:`, no traceback, nothing written | 1, exit 0 |
| A11 | test_registers.py | 4 = {build_part, CLI} × {dim 4e9, nested 2e6} | child process (1 GiB, 30 s) | `SvdError` / exit 1 with `error:`; nothing written | 4, `MemoryError` |
| A12 | test_registers.py | 15 | `crosscheck` | malformed chunk raises `ValueError` matching "chunk": chunk_type missing (register or text chunk), None, int or list; register_name int, bool, bytes, list, empty or missing; address int; page bool; section_path str; text None | 5: two raise `KeyError 'chunk_type'`, three `DID NOT RAISE` (chunk_type None/int/list accepted) |
| A13 | test_registers.py | 7 | `crosscheck` | malformed registers dict raises `ValueError`: no peripherals; peripheral without name or registers; registers not a list; register without name, offset or fields | 7 (`KeyError`/`TypeError`) |
| A14 | test_registers.py | 4 | `lookup` | malformed dict raises `ValueError`, distinct from the `KeyError` for an unknown name | 4 (`KeyError`/`AttributeError`) |
| A15 | test_registers.py | 6 | `build_part` (JSONL row) | `ValueError`, nothing written | 3 (`KeyError` ×2, `DID NOT RAISE` for chunk_type None) |
| A16 | test_registers.py | 6 | CLI | exit 1, stderr starts with `error:`, no traceback, nothing written | 3 (`KeyError` escapes ×2, exit 0 for chunk_type None) |

Every test traces to the contract above or to AC1/AC3/AC5. A14 extends V1-3 to `lookup`, the second entry point that takes a registers dict, because the brief asks for the whole class on every reachable path. The `KeyError` for an unknown name (T11) is unchanged.

### Red, 3× serially (fresh `--basetemp`, `-p no:cacheprovider`)
| Run | Full suite | `-m samples tests/test_registers_samples.py` |
|---|---|---|
| 1 | 72 failed, 760 passed, 47 deselected, exit 1 | 17 passed |
| 2 | identical | 17 passed |
| 3 | identical | 17 passed |

- Per-test outcomes are identical across the 3 runs, with 0 setup or collection errors (`evidence/tester-verify/regressions/full-run{1,2,3}.{txt,xml}`, `red-analysis.txt`).
- **New:** 143 tests. **72 red**, each for the expected reason in the table. **71 green**: controls A2, A4 and A7, plus class members already correct.
- **Everything else still passes:** all 689 tests from Verify attempt 1 pass, including all 463 baseline IDs.
- Regression set: 453 passed. Probes: `Probes OK (31 passed)`.
- **Run time:** in the red state the subprocess cases take up to about 10 s each, while the current code allocates. Once the fix rejects early they should take about 0.3 s. A7 takes about 2 s by design.

### Lock
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers tests/test_svd.py tests/test_registers.py --replace` printed `REPLACED LOCK` for both files and `Locked 38 file(s) (lock 38a5de44a3eb)`.
- verify-snapshot: `Snapshot OK (38 locked, lock 38a5de44a3eb)`.
- Fresh anchor: `ANCHOR OK (lock 38a5de44a3eb, 38 files)`.
- Scope OK. No probe changed.

### Change request
- **CR-2** (pipeline.md): `<size>` and `<bitWidth>` are unbounded too, a sibling of V1-2 outside the Orchestrator's contract. Not locked.

## Regressions for CR-2 (V1-2 class: register size, field bounds, reset widths)

**Tester (verify), 2026-12-15.** The Orchestrator accepted CR-2 into the V1-2 class; the user confirms at G2. The contract:
- register `size` is an int 1..64;
- field `bitWidth` is 1..size;
- `bitOffset` >= 0 and `bitOffset + bitWidth <= size`, also after field-dim expansion;
- `resetValue`/`resetMask` fit in `size` bits;
- anything else raises `SvdError` before allocation, on `load_svd`, `build_part` and the CLI.

### Real SVDs checked first
`evidence/tester-verify/regressions-cr2/real_bounds_check.py` is an independent pass over the raw XML, including inherited size and reset values and every field-dim position. It finds **0 violations**:

| SVD | Registers | Sizes | Field elements | Result |
|---|---|---|---|---|
| ESP32-S3 | 2,053 | all 32 | 7,360 | 0 violations |
| LPC55S69 | 1,280 | 1,247 × 32, 33 × 8 | 4,341 | 0 violations |

### Tests added
| ID | File | Cases | Path | Asserts | Red now |
|---|---|---|---|---|---|
| A17 | test_svd.py | 4 | `load_svd` | sizes 1/8/32/64 with an all-ones reset value and mask, and a field reaching the top bit, load unchanged | 0 (boundary control) |
| A18 | test_svd.py | 4 | `load_svd` | size 0/65/128/1024 raises `SvdError` | 3 (65/128/1024 `DID NOT RAISE`; 0 is already refused) |
| A19 | test_svd.py | 8 | `load_svd` | bitWidth 0, 33 in 32, 9 in 8, or 2^40; bitOffset 32 or −1; offset+width 33; field dim past the top bit: all raise `SvdError` | 0 (class lock, already enforced) |
| A20 | test_svd.py | 6 | `load_svd` | own resetValue/resetMask one bit wider than size (32, 8, 64) raises `SvdError` | 6 (`DID NOT RAISE`) |
| A21 | test_svd.py | 4 | child process (1 GiB, 20 s) | size 0xFFFFFFFFFFFF own, or inherited from cluster, peripheral or device, raises `SvdError` | 4 (`ESCAPED MemoryError`) |
| A22 | test_registers.py | 3 | `build_part` | size 65, a 33-bit resetValue, or a 9-bit resetMask in an 8-bit register raises `SvdError`; nothing written | 3 (`DID NOT RAISE`) |
| A23 | test_registers.py | 3 | CLI | the same cases give exit 1, `error:`, no traceback, nothing written | 3 (exit 0) |
| A24 | test_registers.py | 4 = {build_part, CLI} × {register, device level} | child process (1 GiB, 30 s) | huge size gives `SvdError` / exit 1; nothing written | 4 (`MemoryError`) |

**Not locked: a reset mask inherited from a higher level.** One question is left open for the Orchestrator: a device-level `resetMask 0xFFFFFFFF` inherited by an 8-bit register.
- Many vendor SVDs do this, and it occurs in neither real file.
- The current code loads it and writes `reset_mask "0xFFFFFFFF"` for that 8-bit register.
- The tests lock only a register's **own** values. Rejecting inherited values literally could refuse otherwise valid SVDs of future parts; clipping them to `size` is the alternative.
- I suggest deciding this at G2.

### Red, 3× serially (fresh `--basetemp`, `-p no:cacheprovider`)
| Run | Full suite | Samples |
|---|---|---|
| 1 | 95 failed, 773 passed, 47 deselected, exit 1 | 17 passed |
| 2 | identical | 17 passed |
| 3 | identical | 17 passed |

- Per-test outcomes are identical across the 3 runs, with 0 errors.
- **New:** 36 tests. **23 red** for the expected reasons above; **13 green** (A17, A18[0], A19).
- **Earlier tests:** all 832 IDs from "Regressions for V1-1..V1-3" are unchanged: 72 red, 760 green, baseline intact.
- Regression set: 453 passed. Probes: 31 passed.
- Evidence: `evidence/tester-verify/regressions-cr2/`.

### Lock
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers tests/test_svd.py tests/test_registers.py --replace` printed `REPLACED LOCK` ×2 and `Locked 38 file(s) (lock beffa0dacf44)`.
- verify-snapshot: OK.
- Fresh anchor: `ANCHOR OK (lock beffa0dacf44, 38 files)`.
- Scope OK.

## Verify, attempt 2

**Tester (verify), 2026-12-15, after Fix round 1.** I'm a fresh agent, and only receipts produced in this session count. Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746`. Expected lock from the brief: `beffa0dacf44`. Evidence: `evidence/tester-verify2/`.

**Verdict: FAIL, with 4 minor defects (V2-1 to V2-4).** All contract checks pass:
- the anchor, the snapshot, the locked tests 3×, the regression set, the probes and the full-suite reconciliation;
- V1-1, V1-2, V1-3 and CR-2 are fixed as locked;
- the real outputs are byte-identical to attempt 1.

The new probes found 4 minor defects, all in the classes the fix round touched: the parser, and bounded work. Each needs a hostile SVD. They are reachable through the direct API (`load_svd` / `build_registers`). Through `build_part` and the CLI, they are reachable only with a file whose sha256 is registered; there each escapes `main` as a traceback, with nothing written. The real files are unaffected.

### Checks
| # | Command | Result |
|---|---|---|
| 1 | `python -I /tmp/v2anchor_1882/anchor.py docs/plans/2026-12-15-registers beffa0dacf44` (fresh copy of the brief's script, outside the repo) | `ANCHOR OK (lock beffa0dacf44, 38 files)`, exit 0 |
| 1 | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (38 locked, lock beffa0dacf44)`, exit 0 |
| 2 | `python -m pytest -p no:cacheprovider --basetemp <fresh> tests/test_svd.py tests/test_registers.py tests/test_download.py` ×3 | 415 passed ×3, exit 0; per-test outcomes identical (`locked-unit-run{1,2,3}.{txt,xml}`) |
| 2 | `python -m pytest -p no:cacheprovider --basetemp <fresh> -m samples tests/test_registers_samples.py` ×3 | 17 passed ×3, exit 0; identical |
| 3 | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py` | 453 passed, exit 0 (`regression.txt`) |
| 4 | `python -I docs/plans/pcheck.py probes` (before / after the new probes) | `Probes OK (31 passed)` / `Probes OK (34 passed)`, exit 0 |
| 4 | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers --add` | `Locked 41 file(s) (lock 816247d408e0)`; verify-snapshot OK; fresh anchor `ANCHOR OK (lock 816247d408e0, 41 files)`; scope OK |
| 5 | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml evidence/tester-verify2/full-suite.xml` | **868 passed, 47 deselected**, exit 0 |

**Reconciliation by test ID against `evidence/tester/baseline.xml`:**
- All 463 baseline IDs are present and still pass.
- There are 405 new IDs, all passing: test_svd 221, test_registers 183 and test_download 1. That is 226 (attempt 1) + 143 (V1 regressions) + 36 (CR-2).
- None of attempt 1's IDs is missing.

### Real SVDs (built in `/tmp/vreal_v2run`, never in `data/`)
I ran `build_part` on both real parts. The chunks were generated in-test from the `data/parsed/` samples by `chunk_document` with the counter `len//4+1` (`repro/build_real_v2.py`).

**Report lines:**
- ESP32-S3: `peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0`
- LPC55S69: `… 96 / 2654 / 9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3`

**Comparison with attempt 1:** both chunk files and all 4 output files are **byte-identical** (`cmp`) to attempt 1's outputs in `/tmp/vreal_2r6oiy3p`. Those were written at 21:23, before the fix at 21:47 (`repro/real_identical.out`).

**Independent nothing-lost recount:** I ran attempt 1's ElementTree recount on the new outputs. The multiset of registers, fields (with per-field reset) and enums, plus the derived peripherals, is equal for both SVDs (`repro/recount.out`).

**Raw expat versus ElementTree on the real files:** `load_svd` with the production parser and with `_parse_xml` swapped for `ET.fromstring` gives equal `Device` models for both real SVDs (`repro/equiv.out`).

### Adversarial probes
| Class | Result |
|---|---|
| Raw expat versus ElementTree on valid files: comments, PIs and CDATA inside text and number elements, mixed CDATA+comment splits, whitespace/CRLF, char refs, extra attributes, CMSIS `xmlns:xs` attributes, prolog comment/PI × UTF-8 ±BOM, UTF-16 LE/BE BOM, declared UTF-16/ISO-8859-1/windows-1252/none | 117 cases, identical models, independent of encoding. Locked as `probe_expat_equivalence` |
| Namespaces | Declared prefixes behave the same as ElementTree. **Changed, benign:** a default-namespace `<device xmlns="…">` now loads (ElementTree refused it as `{uri}device`). A child with an unbound prefix (`<q:register>`) is ignored, as any unknown tag already was; ElementTree refused it ("unbound prefix"). Neither shape is in a real file. Not a defect (`repro/ns.out`) |
| Odd declared encodings | **V2-1** (below) |
| Caps at and over the limit across nested clusters and two peripherals; dim 65537 on nested clusters and on fields; field dim exactly filling the register and one over; size 64 to bit 63, and size 65 | All correct; refusals take under 0.05 s (counted before building). 1,000,000 by 100³ nesting loads in 1.8 s, and derived peripherals are not counted. Locked as `probe_caps_nested_boundaries` (`repro/caps_boundaries.out`) |
| Field count, nested clusters without registers, deep nesting | **V2-2, V2-3, V2-4** (below) |
| Validation against real shapes | 0 rejections: real files load, and the outputs are unchanged. Real shapes: field dims only `dimIncrement 0x1` (ESP 29, NXP 0), cluster depth ≤ 1, no cluster without registers, ≤ 32 field elements per register (`repro/realshape.out`) |
| V1-3 boundary | `lookup` gives `KeyError` with close matches for an unknown peripheral or register (also through a derived instance). A malformed offset, a non-str name or a missing instance `base_address` gives `ValueError` naming the peripheral and register. Chunk errors name the chunk id (`'?'` when it has none). Inputs are not mutated. Locked as `probe_v13_error_boundaries`. One nit, N1 (below) (`repro/v13.out`) |

**New probes:** all are synthetic, each runs in ≤ 0.11 s, and all are locked (`lock 816247d408e0`). I mutation-checked each one in a scratch copy of `ingest/`, and each fails on an injected fault:
- `probe_expat_equivalence` fails when the encoding is forced to UTF-8 (26 cases) and when a comment is turned into text (45 cases);
- `probe_caps_nested_boundaries` fails when the cap is off by one;
- `probe_v13_error_boundaries` fails when the unknown-name error becomes `ValueError`, and when the chunk id is dropped from the message.

### Defects

**V2-1 · minor · `ingest/svd.py` `_parse_xml`: an odd declared encoding escapes as a non-`SvdError`.**
- Declaring an unknown encoding (`nonexistent-enc`), a non-text codec (`rot13`, `base64`, `hex`, `zlib`, `uu_codec`, `bz2_codec`, `quopri`) or `mbcs` raises `LookupError`.
- A multi-byte codec (`utf-32`, `utf-7`, `shift_jis`, `gbk`, `punycode`) raises `ValueError: multi-byte encodings are not supported`.
- `idna` and `undefined` raise `UnicodeError`.
- pyexpat's unknown-encoding handler leaves the codec exception set, so `Parse` re-raises it instead of `ExpatError`.
- **Not new:** stdlib ElementTree, the pre-fix parser, behaves identically. It is still the V1-1 class (the parser path must only raise `SvdError`), and AC1 says malformed XML raises `SvdError`.
- **Reachability:**
  - direct `load_svd`;
  - `build_part` and the CLI only with a registered sha256. There `LookupError` escapes `main` as a traceback (`repro/cli_reach.out`). The `ValueError`/`UnicodeError` cases are caught, but print an expat-internal message.
- **Fix direction:** in `_parse_xml`, also turn `LookupError` and `ValueError` from `parser.Parse` into `SvdError("malformed XML: unsupported encoding …")`.
- **Known-limit candidate:** yes, but the fix is about 2 lines.
- Repro: `repro/enc.py`, `enc_et.py` → `v2-1_encodings.out`.

**V2-2 · minor · `ingest/svd.py` `_fields` and `ingest/registers.py` `build_registers`: the expanded field count is unbounded, so `MemoryError` escapes while every current cap is satisfied.**
- The fix caps `dim` per array and registers per device, but not fields.
- **(a)** A field dim with `dimIncrement 0` passes the bit-range check at every position, so each `<field>` element can give 65,536 fields. A 25,559-byte file with 200 such elements raises `MemoryError` from `load_svd` under 1 GiB after 9.5 s, the same budget as the locked A6/A21. 40 elements load 2.6M fields in 5.7 s.
- **(b)** Even with non-overlapping fields, each of the up to 1,000,000 register copies carries its fields into `build_registers`. A file of about 600 bytes, with cluster dim 15 × register dim 65,536 (983,040 registers, inside the cap) and a field dim 64 at `dimIncrement 1` in a 64-bit register, loads in 2 s. It then raises `MemoryError` in `build_registers` under **4 GiB**, because it would make 63M field dicts. Without fields the same file builds in 5.9 s.
- This contradicts the V1-2 contract: no `MemoryError` may escape, and work is counted before expanding.
- **Reachability:** as for V2-1. Through the CLI, `MemoryError` gives a traceback and nothing is written.
- **Fix direction:**
  - count the expanded fields per device before building (register copies × fields per register), and cap them (e.g. 4,000,000; the real totals are 10,447 and 9,571);
  - and/or refuse field `dimIncrement 0`, which no real file has.
- The cap value is the Orchestrator's choice, to confirm at G2.
- Repro: `repro/fielddim.py`, `atcap.py` → `v2-2_fields.out`.

**V2-3 · minor · `ingest/svd.py` `_walk`/`_count_registers`: clusters with no registers are counted as 0 but walked, so a tiny file hangs.**
- `_count_registers` multiplies dim by the registers inside, which is 0 for a cluster with no registers. `_walk` still expands every instance.
- A 482-byte file with cluster dim 65,536 holding an empty cluster dim 64 takes 2.2 s. At dim 65,536 × 65,536 it would take about 0.6 h (extrapolated), and three levels are unbounded.
- Real files have no empty clusters.
- **Reachability:** as for V2-1. The CLI hangs.
- **Fix direction:** count cluster instances as work too (e.g. cap total expanded cluster instances), or refuse a cluster with no `<register>` descendant as unsupported.
- Repro: `repro/emptycl.py`, `caps2.py` case 7 → `v2-3_v2-4.out`.

**V2-4 · minor · `ingest/svd.py` `_count_registers`/`_walk`: deep cluster nesting escapes `RecursionError`.**
- 1,200 nested clusters without dim (about 80 KB) raise `RecursionError` from `load_svd`, not `SvdError`.
- Both walkers are recursive. `_walk` was recursive before the fix; `_count_registers` is new and recursive too.
- The real maximum depth is 1.
- **Reachability:** as for V2-1. The CLI gives a traceback (`repro/cli_reach.out`).
- **Fix direction:** cap the cluster depth (e.g. 16) with `SvdError("unsupported …")`, checked in `_count_registers` before `_walk`.
- Repro: `caps2.py` case 13.

**N1 · nit (known-limit candidate) · `crosscheck`: a registers dict whose peripheral `group` is a list or dict raises `TypeError: unhashable type`, not `ValueError`.**
- `_need_registers` doesn't check `group`.
- It is reachable only by a hand-made dict passed to the direct API. `build_part` always writes a str or null.

V2-2, V2-3 and V2-4 are one class: the work and depth an SVD can demand must be bounded by a count taken before walking. V2-1 is the parser-error class of V1-1. All four are minor, and the real files are unaffected. If the last fix round is to be kept, all four could instead be accepted as known limits at G2 (hostile SVD, checksum-gated).

**Not locked yet:** the failing classes are not locked as tests or probes. That is the §7.6 class-regression step, which the Orchestrator orders.

### Lock
`lock 816247d408e0`: 41 files, the earlier 38 plus `probe_expat_equivalence.py`, `probe_caps_nested_boundaries.py` and `probe_v13_error_boundaries.py`.

## Regressions for amendment 2 (R1-1, R1-2, R1-3, R1-4, N-1)

**Tester, 2026-12-17, ordered by the Orchestrator under §7.6, before fix round 2.**

**Inputs:**
- I re-read `plan.md` (not §6), including §5 (new `.gitignore` row) and §10 amendment 2, plus `review.md` Round 1 and the Reviewer's R1-1 repro.
- Trusted lock from the brief: `816247d408e0`. On disk the anchor gave `LOCK MISMATCH: disk 5ea339016c57`, and verify-snapshot listed only `plan.md` as changed. That is the Orchestrator's announced amendment 2 (it changes only §5 and §10), not tampering. It is re-locked below.

**Ground truth checked first:**
- **R1-4:** both real outputs (`/tmp/vreal_v2run`) use these formats:
  - `base_address`, `reset_value` and `reset_mask` are `"0x"` + 8 uppercase hex digits, zero-padded;
  - `offset` is `"0x"` + 4 uppercase hex digits;
  - `size`, `bit_offset`, `bit_width` and enum values are ints, field `reset` is an int or null, and `bits` is a str.

  Counts: ESP 54 base addresses and 4,000 registers; NXP 96 and 2,654. The tests lock exactly this format.
- **R1-2:** I downloaded the pinned URL `…/espressif/svd/be20aa12560889d6125d144cdb48cf615ac17628/svd/esp32s3.svd`. It is 2,781,196 bytes with sha256 `d7629249…e879e17`, equal to the registered value (`regressions-am2/pinned_url_download.txt`).
- **R1-3:** `git check-ignore` matches a `data/structured/*/` pattern even for paths that don't exist (checked in a scratch repo). The tests use `--no-index` and never write into `data/`.

### Tests added
All are synthetic except A29, which reads `data/sources.yaml`.

| ID | File | Cases | Path | Asserts | Red now |
|---|---|---|---|---|---|
| A25 | test_svd.py | 7 + 2 | `load_svd` | N-1: an inherited (device, peripheral or cluster) resetValue/resetMask wider than an 8- or 16-bit register is masked to the size, also with an own value or mask that fits. Own too-wide values still raise `SvdError` (2 cases with device defaults; A20/A22/A23 kept) | 6 (wide value or mask passed through). Green: 1 control (already fits) + 2 own-too-wide |
| A26 | test_registers.py | 13 × {crosscheck, build_part, CLI} = 39 | all three | R1-1: cells `0x1F`, `0X1F`, `01`, `007`, `10` → match. `010` vs SVD 8 → mismatch (decimal, not octal). `0x10` vs 10 and `10` vs 16 → mismatch. `NA`, `-`, empty, `n/a`, `1 (R/W)` → `not_compared` (what=reset). The field is never reported missing, the run never raises, and the CLI exits 0 with the report line | 15 = 5 cells × 3 paths: `01`, `007` and `010` raise `int(…, 0)` (CLI exit 1); `0X1F` goes to not_compared; `1 (R/W)` gives `field_missing_in_pdf VAL` (see note). Green: 24 |
| A27 | test_registers.py | 2 | `build_registers`, `lookup`, `build_part` file | R1-4: exact str formats, with an offset above 0xFFFF (`"0x12345"`) and a 64-bit reset (`"0x100000000"`, `"0xFFFFFFFFFFFFFFFF"`); `lookup` `address` `"0x60010014"`; registers.json on disk has the same formats | 0 (green characterization of the current, correct format, pinned against regression) |
| A28 | test_registers.py | 1 | `build_registers` | N-1 in output: an 8-bit register inheriting 0x12345678/0xFFFFFFFF gives `"0x00000078"`/`"0x000000FF"` and field reset 0x78 | 1 |
| A29 | test_registers.py | 1 | `data/sources.yaml` + `download.load_sources` | R1-2: esp32s3-svd `url` equals the pinned commit URL; sha256, filename, doc_type and part unchanged; the registry loads; a local copy, when present, hashes to the sha | 1 (URL is `…/main/…`) |
| A30 | test_registers.py | 4 + 1 | `git check-ignore --no-index` | R1-3: `data/structured/{ESP32-S3,LPC55S69}/{registers,crosscheck}.json` are ignored; `data/structured/.gitkeep` is not ignored and is still tracked | 4. Green: the 1 `.gitkeep` control |

**Note on `1 (R/W)` (A26):**
- The NXP field-line regex stops at the first `)`, so `- Bits 7:0, VAL (reset 1 (R/W)): …` is not parsed as a field line at all, and VAL is reported missing from the PDF.
- Amendment 2 ("text … is reported as not compared") requires the field to stay recognized with its reset not compared. So the fix must handle a nested parenthesis in the reset cell, not only the number base.
- This is within the amendment's wording, so no CR is needed. I flag it so the Coder sees it is part of the class.

**Not locked:** the README PowerShell/NXP-pack lines of R1-2 are prose; the Reviewer checks them.

### Red, 3× serially (fresh `--basetemp`, `-p no:cacheprovider`)
| Run | Full default suite | `-m samples tests/test_registers_samples.py` |
|---|---|---|
| 1 | 27 failed, 898 passed, 47 deselected, exit 1 | 17 passed |
| 2 | identical | 17 passed |
| 3 | identical | 17 passed |

- Per-test outcomes are identical across the 3 runs, with 0 errors (`evidence/tester-verify2/regressions-am2/full-run{1,2,3}.{txt,xml}`, `red-analysis.txt`).
- **New:** 57 tests (test_svd 9, test_registers 48). **27 red**, each for the expected reason in the table. **30 green:** controls, characterizations and class members already correct.
- **Everything else:** all 868 test IDs from Verify attempt 2 are present and unchanged. Probes: `Probes OK (34 passed)`.

### Lock
- `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers docs/plans/2026-12-15-registers/plan.md tests/test_svd.py tests/test_registers.py tests/test_download.py --replace` printed:
  - `REPLACED LOCK` for `plan.md`, `tests/test_svd.py` and `tests/test_registers.py` (`tests/test_download.py` is unchanged);
  - `Locked 41 file(s) (lock 824c4b65f42b)`.
- verify-snapshot: `Snapshot OK (41 locked, lock 824c4b65f42b)`.
- Fresh anchor: `ANCHOR OK (lock 824c4b65f42b, 41 files)`.
- Scope OK (10 allowed paths). No probe changed.

## Verify, attempt 3

**Tester (verify), 2026-12-17, after Fix round 2 (amendment 2).** I'm a fresh agent, and only receipts produced in this session count. Base `2ab0ee485f9d169e1cbf1920aa471061ba4db746`. Expected lock from the brief: `824c4b65f42b`. Evidence: `evidence/tester-verify3/`.

**Verdict: PASS.** No defect on normal inputs. R1-1, R1-2, R1-3, R1-4 and N-1 behave as amendment 2 says. Four nits and notes are listed below as known-limit candidates.

### Checks
| # | Command | Result |
|---|---|---|
| 1 | `python -I /tmp/anchorv3.l5W1/anchor.py docs/plans/2026-12-15-registers 824c4b65f42b` (fresh copy of the brief's script, outside the repo) | `ANCHOR OK (lock 824c4b65f42b, 41 files)`, exit 0 (`anchor.txt`) |
| 1 | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (41 locked, lock 824c4b65f42b)`, exit 0 |
| 2 | `python -m pytest -p no:cacheprovider --basetemp <fresh> tests/test_svd.py tests/test_registers.py tests/test_download.py` ×3 | 472 passed ×3, exit 0; per-test outcomes identical (`locked-unit-run{1,2,3}.{txt,xml}`, `locked-identical.txt`) |
| 2 | `python -m pytest -p no:cacheprovider --basetemp <fresh> -m samples tests/test_registers_samples.py` ×3 | 17 passed ×3, exit 0; identical |
| 3 | `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py` | 453 passed, exit 0 (`regression.txt`) |
| 3 | `python -m ingest.download --verify` | `8 ok, 0 todo, 0 failed`, exit 0 (both SVDs verified) |
| 4 | `python -I docs/plans/pcheck.py probes` (before / after the new probes) | `Probes OK (34 passed)` / `Probes OK (37 passed)`, exit 0 |
| 4 | `python -I docs/plans/pcheck.py snapshot docs/plans/2026-12-15-registers --add` | `Locked 44 file(s) (lock 40bffe156abb)`; verify-snapshot OK; scope OK (10 allowed paths); fresh anchor `ANCHOR OK (lock 40bffe156abb, 44 files)` |
| 5 | `python -m pytest -p no:cacheprovider --basetemp <fresh> --junitxml evidence/tester-verify3/full-suite.xml` | **925 passed, 47 deselected**, exit 0 |
| – | `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` (extra) | 0 secret hits |

**Reconciliation by test ID against `evidence/tester/baseline.xml`** (`reconcile.txt`):
- All 463 baseline IDs are present and still pass.
- There are 462 new IDs, all passing: test_registers 231, test_svd 230 and test_download 1. That is 405 (attempt 2) + 57 (amendment 2).
- None of attempt 2's IDs is missing.

### Real SVDs (built in `/tmp/v3work/real`, never in `data/`)
I ran `build_part` on both real parts with my own script, `repro/build_real_v3.py`. The chunks were generated in-test from the `data/parsed/` samples by `chunk_document` with the counter `len//4+1`. `data/structured/` still holds only `.gitkeep`.

**Report lines** (equal to attempt 2):
- ESP32-S3: `peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0`
- LPC55S69: `peripherals=96 registers=2654 fields=9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3` (enums 22,228)

**Comparison with attempt 2** (`/tmp/vreal_v2run`, `repro/real_identical.out`):
- Both chunk files, both `crosscheck.json` files and the LPC55S69 `registers.json` are **byte-identical**.
- ESP32-S3 `registers.json` differs **only** in `source.url`: `…/svd/main/svd/esp32s3.svd` became the pinned `…/svd/be20aa12…/svd/esp32s3.svd` (`repro/real_semantic.out`: equal after removing `source.url`). This is the intended R1-2 effect. The Coder's "all 4 files byte-identical" in `impl-log.md` came from `/tmp/cli_run`, which still holds a Dec 15 copy of `sources.yaml` with the old URL (note C-4 below).
- A second build gives all 6 files byte-identical to the first (determinism).

**Independent nothing-lost recount** (`repro/recount_v3.py` → `recount.out`): this is an ElementTree recount with inherited reset values and masks masked to the register size (N-1). The multiset of registers, fields (with per-field reset) and enums, plus the derived peripherals, is equal for both SVDs: ESP 54/4000/10447/0 and NXP 96/2654/9571/22228.

**Pinned URL (R1-2):** I downloaded it again into an empty temp dir: 2,781,196 bytes, and the sha256 `d7629249…e879e17` equals the registered value (`repro/pinned_url_download.txt`). I could not reach `www.keil.arm.com` from this sandbox (proxy 403), so the NXP pack step is unchecked here.

**Real reset-cell census** (sample chunks): `0` ×77, none ×38, `1` ×4, `NA` ×2, `0xF` ×1. None has parentheses. The 17 `not_compared` entries are all `NA` cells or SVD masks.

### Adversarial probes
| Class | Result |
|---|---|
| Reset-cell grammar (R1-1) through `crosscheck`: 47 edge cells plus 600 seeded random cells, checked against an independent explicit-base oracle. Edge cells include `0X`, leading zeros, `010` vs 8, `0x` alone, `0x1G`, `0b1`, `#01`, `1_0`, `±1`, `1e3`, NBSP/tab padding, full-width and Arabic-Indic digits, `0, 1`, 60-digit values, `1 (R/W)` | 607 cases agree; it never raised, and a field was never reported missing. Locked as `probe_reset_cell_grammar` |
| Widened NXP field-line pattern: descriptions with parentheses, `(reset …)` text in the description, `:` and parentheses after the cell, one nesting level, two groups, several resets, `:` inside the cell, reserved lines with and without a cell, two fields on one line, 20,000-char lines (balanced and unbalanced) | All as specified. Descriptions never change the reset read; reserved lines never become fields; no super-linear backtracking (each case ≤ 0.002 s). A random differential (1,438 lines the pre-fix pattern accepted with no `(` in the cell) parses to identical groups. Two shapes are outside the grammar (K-1); both are loud. Locked as `probe_nxp_line_shapes` |
| Inherited-mask masking (N-1): 8/16/32/64-bit × device/peripheral/cluster default × {no own, own value fits, own mask fits}; size inherited from a cluster; a 64-bit register under 32-bit defaults; own too-wide value or mask at 8/16/32 bits | 44 cases correct in both the model and `registers.json` (masked numbers and field resets). The 64-bit register is not widened, and its upper field has `reset: null`. Own too-wide values still raise `SvdError`. Locked as `probe_inherited_mask_sizes` |
| README (R1-2) | PowerShell lines read correctly: `Invoke-WebRequest -Uri <pinned url> -OutFile data\raw\esp32s3.svd` (`data/raw/.gitkeep` is tracked, so the folder exists), the `.pack`→`.zip` note, and `python -m ingest.download --verify`. The `bash`-labelled block also runs in PowerShell (`#` comments, forward-slash paths). Not executed: there is no PowerShell in this sandbox |
| `.gitignore` (R1-3) | `data/structured/*/` is present; locked A30 passes (generated files ignored, `.gitkeep` tracked) |

**New probes:** all are synthetic, each runs in ≤ 0.15 s, and all are locked (`lock 40bffe156abb`). I mutation-checked each in a scratch copy of `ingest/` (`/tmp/v3work/mut`):
- `probe_reset_cell_grammar` fails with `int(t, 0)` (leading zeros raise), with lowercase-only `0x`, without `strip()`, and with the pre-fix line pattern;
- `probe_nxp_line_shapes` fails with the pre-fix line pattern and when reserved lines are not skipped;
- `probe_inherited_mask_sizes` fails without the N-1 mask (19 of 44 cases).

### Defects
None.

### Known-limit candidates (none is a FAIL)
- **K-1 · nit · `ingest/registers.py` `_NXP_FIELD_RE`:** a reset cell with two nesting levels (`(reset 1 ((a)))`) or an unbalanced `(` (`(reset 0 (see)`) no longer matches the field line. The field is reported `field_missing_in_pdf` (a mismatch), and the line is listed under `unparsed`. This is loud, never silent and never a raise. For the unbalanced `(` case, the pre-fix pattern gave `not_compared`, so it is a narrow behaviour change on a malformed cell. Neither shape is in the samples. The probe accepts either outcome, so a later improvement is not blocked. Repro: `repro/explore_lines.out`.
- **K-2 · nit · `_NXP_RESERVED_RE`:** this pattern was not widened the way the field pattern was. A reserved line with a nested reset cell (`- Bits 31:1 (reset (undefined)): Reserved.`) is listed under `unparsed`. The status is unaffected.
- **K-3 · nit · `ingest/svd.py:253`:** the comment still says "(inherited: unchanged)", but the code now masks inherited values (comment at line 257).
- **C-4 · note (process):** the `impl-log.md` Fix round 2 claim that all 4 outputs are "byte-identical" is true only against a stale `sources.yaml` copy. With the repo's `sources.yaml`, ESP `registers.json` differs in `source.url` (intended).
- **C-5 · note:** the README PowerShell commands and the keil.arm.com pack step were checked by reading only. There is no PowerShell here, and that host is blocked.

### Lock
`lock 40bffe156abb`: 44 files, the earlier 41 plus `probe_reset_cell_grammar.py`, `probe_nxp_line_shapes.py` and `probe_inherited_mask_sizes.py`.
