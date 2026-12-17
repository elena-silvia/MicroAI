# Plan: Register data from SVD, checked against the PDF (Phase 1, step 5, Option C)
**Date:** 2026-12-15 · **Type:** feature · **Size:** medium (upper end; one phase)

## 1. Summary
- **Goal:** `python -m ingest.registers` builds `data/structured/<part>/registers.json` for ESP32-S3 and LPC55S69.
  - The **exact register data** comes from the vendors' SVD files: peripherals, instances, addresses, registers, reset values, fields with bit positions, access and allowed values.
  - Each register gets **page citations** from the matching PDF chunks (step 4).
  - A **cross-check report** (`crosscheck.json`) lists every agreement and disagreement between the SVD and the PDF.
- **Why:**
  - `lookup_register` (agent tool) and later code generation need exact numbers.
  - ESP32-S3 bit positions exist in the PDF only as diagrams; the SVD has them as data.
  - The cross-check guards against errors in either source and gives a measurable result.

## 2. Done when
- [ ] AC1: **SVD parsing.** `load_svd()` reads a CMSIS-SVD file into a normalized model and handles every shape seen in the two real files:
  - **Inherited defaults:** device → peripheral → cluster → register for `size`, `access`, `resetValue` and `resetMask`. ESP has 1,296 registers with no own `resetValue`; they inherit the device's `0x00000000`.
  - **Derived peripherals:** `derivedFrom` on peripherals (7 in ESP, 46 in NXP, e.g. `USART1` from `USART0` at `0x40087000`).
  - **Arrays:** `dim` / `dimIncrement` / `dimIndex` on registers and clusters, with `%s` names (ESP `AES.KEY[%s]` ×8; NXP 70 dim registers, and clusters such as `DMA0.CHANNEL[%s]` ×23).
  - **Clusters:** nested offsets.
  - **Alternate views:** `alternateGroup` (376 in NXP) is kept on the register.
  - **Allowed values:** `enumeratedValues` (2,219 in NXP, 0 in ESP) and `modifiedWriteValues`.
  - **Numbers:** hex, decimal and `#`-binary literals.

  - **(amendment 1, CR-1a) Field arrays:** field-level `dim` (29 ESP fields, e.g. `CH%s_TX_END`) is expanded. `%s` becomes each index and `bitOffset` grows by position × `dimIncrement`.
  - **(amendment 1, CR-1b) Register-level `modifiedWriteValues`:** a field without its own value inherits the register's.
  - **(amendment 1, CR-1c) Cluster register names:** `<CLUSTER><i>_<REG>`, e.g. `CHANNEL0_CFG`, including dim registers inside dim clusters (e.g. cluster `LUT[%s]` with register `LUT_INP_MUX%s` gives `LUT0_LUT_INP_MUX3`; wording corrected).

  Shapes not seen in either file (`derivedFrom` on registers, clusters, fields or enumerations; `bitRange`; `lsb`/`msb`; `alternateRegister`) raise `SvdError("unsupported …")` instead of being guessed (**L2**, fail loudly). Malformed XML or missing required elements raise `SvdError`.
- [ ] AC2: **`registers.json` schema, nothing lost (L4).**
  - It is deterministic: byte-identical across runs.
  - It contains every peripheral, register (after array expansion) and field of the SVD. Counts are reported, and a test compares them with an independent count.
  - **Each field holds:** `name`, `bit_offset`, `bit_width`, `bits` (`"5:4"` or `"0"`), `access`, `reset` (the field's bits taken from the register's reset value) and `description`. **(amendment 1, CR-1e)** A field wholly outside the register's `resetMask` has `reset: null` (undefined, never a guessed 0). It also has `enums` (name, value, description) and `modified_write_values` where the SVD gives them.
  - **Each register holds:** `name`, `offset`, `size`, `access`, `reset_value`, `reset_mask`, `description`, `alternate_group`, `fields` and `citations`.
  - **Each peripheral holds:** `name`, `group`, `base_address`, `derived_from`, `description` and `registers`. A derived peripheral holds no copied registers; `lookup` resolves them.
  - The `source` block holds the SVD id, sha256 and SVD version.
- [ ] AC3: **Cross-check against PDF chunks.** Register chunks (`chunk_type == "register"`) and register tables (`register_name` set) are matched to SVD registers.
  - **Matching:**
    - **ESP:** the chunk's `register_name` is `UART_CONF0_REG`. Strip the peripheral-group prefix (`UART_`) and the `_REG` suffix to get the SVD peripheral group (`UART`) and register (`CONF0`). The chunk's `register_address` (`0x0020`) must equal the SVD `addressOffset`.
    - **NXP:** `register_name` plus `register_address` from the table caption, plus the peripheral group taken from the chunk's section path (e.g. `USART`).
  - **Compared:**
    - the offset
    - the field-name sets, with the vendor's name normalization (`UART_PARITY_EN` → `PARITY_EN`)
    - **NXP:** each field's bits (`Bit 0` / `Bits 3:2` from the AC6 list lines) and per-field reset values
    - **ESP:** access codes, using a fixed mapping (`R/W`→`read-write`, `RO`→`read-only`, `WO`→`write-only`, …). An unmapped code is reported as `unmapped`, never as a mismatch (**L3**: keep when unsure).
  - Each SVD register gets **one status:** `match`, `mismatch` (with a list of differences), `svd_only` (no PDF chunk) or `pdf_only` (a chunk with no SVD register).
  - Matched registers gain `citations` (doc_id, revision, page_start, page_end, chunk_id).
  - Ambiguous matches (several candidates) are reported as `ambiguous`, never silently chosen.
- [ ] AC4: **Sources and integrity.**
  - Both SVDs are registered in `data/sources.yaml` with a new `doc_type: svd`, accepted by `download.py`.
  - The checksum is verified before parsing (project rule §14.5).
  - ESP: `esp32s3.svd` (Espressif `svd` repo, version 21, Apache-2.0, raw GitHub URL, `ready`).
  - NXP: `LPC55S69_cm33_core0.xml` (from the NXP CMSIS device pack, BSD-3-Clause, `manual: true`).
- [ ] AC5: **CLI and validation.**
  - Command: `python -m ingest.registers --part ESP32-S3|LPC55S69 | --all [--chunks PATH ...]` writes `registers.json` and `crosscheck.json`.
  - It prints one report line per part: `peripherals=N registers=N fields=N match=a mismatch=b svd_only=c pdf_only=d ambiguous=e`.
  - Exit codes: 0 / 1 (`SvdError`, `ChecksumError`, `ValueError`) / 2 (argparse).
  - Public functions validate argument types exactly (**L1**).

## 3. Findings
- **Lessons applied:**
  - **L1:** exact-type validation on every public argument (`part`, paths, `chunks`), with no coercion; a type-class test per argument.
  - **L2:** the SVD shapes handled are exactly those seen in the two real files (counts above); unseen shapes raise; samples tests lock each handled shape against the real files.
  - **L3:** the cross-check never drops or forces a match when unsure (`ambiguous`, `unmapped`), and every status is counted.
  - **L4:** a nothing-lost test compares SVD register and field counts (after expansion) with `registers.json`, and checks every enum value is present.
- **Files read:**
  - `ingest/download.py`: `DOC_TYPES` = datasheet/reference_manual/errata/app_note, `load_sources`, `verify`, `ChecksumError`
  - `data/sources.yaml`
  - `ingest/chunk.py`: the `Chunk` fields `chunk_type`, `register_name`, `register_address`, `section_path` and `text` (AC6 list lines)
  - `data/structured/` (exists, `.gitkeep`)
  - the real SVDs (below)
- **Real SVDs studied:**
  - **ESP32-S3:** `esp32s3.svd`, 2,781,196 bytes, sha256 `d7629249…e879e17`, version 21, Apache-2.0, 54 peripherals (7 derived), device defaults `resetValue 0x00000000`, `resetMask 0xFFFFFFFF`, `addressUnitBits 32`.
    - `UART0` is at `0x60000000`; `UART1` and `UART2` derive from it (`0x60010000`, `0x6002E000`).
    - `CONF0` is at offset `0x20` with reset `0x1000001C` and 27 fields (amendment 1, CR-1f): `PARITY` 0, `PARITY_EN` 1, `BIT_NUM` 2:3, `STOP_BIT_NUM` 4:5, … `MEM_CLK_EN` 28. These match TRM p956's diagram, including resets 3, 1 and 1.
    - `INT_CLR` has 20 write-only fields at bits 0–19 and no own reset.
    - `CONF0`'s description in the SVD is just "a". The PDF provides the explanations.
  - **LPC55S69:** `LPC55S69_cm33_core0.xml`, sha256 `c456f5dd…dd2d995` (amendment 1, CR-1f), version 1.0, BSD-3-Clause, 96 peripherals (46 derived), `addressUnitBits 8`.
    - `USART0` is at `0x40086000` (shared with `FLEXCOMM0`); `USART1` is at `0x40087000`, derived.
    - `CFG` is at offset 0 with reset 0. Its fields match UM11126 Table 629: `ENABLE` 0 (`DISABLED`/`ENABLED`), `DATALEN` 2:3 (`BIT_7`/`BIT_8`/`BIT_9`), `PARITYSEL` 4:5 (0/2/3) and so on.
    - The core1 file exists; it's not used (core0 is the main core).
- **Docs vs SVD naming:** the TRM writes `UART_CONF0_REG` and `UART_PARITY_EN`; the SVD writes `CONF0` and `PARITY_EN`. The NXP UM and SVD both write `CFG` and `ENABLE`.
- **Commands:**
  - test: `python -m pytest`
  - focused: `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py`
  - regression: `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py`
  - samples: `python -m pytest -m samples`
  - lint: none

## 4. Design
- **Approach:** two modules with one seam between them.
  1. `ingest/svd.py`: a pure SVD reader using stdlib `xml.etree.ElementTree` (no new dependency; ElementTree doesn't resolve external entities). It works in three steps:
     - parse
     - resolve inheritance and `derivedFrom` (peripheral level)
     - expand arrays and clusters

     It returns plain frozen dataclasses.
  2. `ingest/registers.py`: builds `registers.json` from the model, loads chunks (JSONL, or a list of chunk dicts), matches them, runs the cross-check, adds citations, and writes both files atomically. The chunk files come from step 4 (`data/chunks/*.jsonl`, git-ignored); `--chunks` defaults to the files whose `part` metadata matches.
- **Alternatives:**
  - The `cmsis-svd` PyPI package: rejected. It's a new dependency with its own handling of `derivedFrom` and `dim` that we can't lock against our real shapes (L2), and it's heavier than the subset we need.
  - Rebuilding ESP bit positions from diagram coordinates: rejected as the primary source (fragile). It's kept as a possible later cross-check.
  - pdfplumber as a second PDF reader: rejected for now; the SVD is the independent second source.
- **Interfaces/data changes:**
  - `ingest/svd.py`:
    - `class SvdError(Exception)`
    - `@dataclass(frozen=True) class Field: name, bit_offset: int, bit_width: int, access: str | None, description: str, enums: tuple[Enum, ...], modified_write_values: str | None`
    - `Enum: name: str, value: int, description: str`
    - `Register: name, offset: int, size: int, access: str | None, reset_value: int, reset_mask: int, description: str, alternate_group: str | None, fields: tuple[Field, ...]`
    - `Peripheral: name, group: str | None, base_address: int, derived_from: str | None, description: str, registers: tuple[Register, ...]`
    - `Device: name, version: str, vendor: str, peripherals: tuple[Peripheral, ...]`
    - `def load_svd(path: Path | str) -> Device`: raises `SvdError`; L1 validation
    - `def parse_number(text: str) -> int`: `0x…`, decimal, `#0101`; anything else raises `SvdError`
  - `ingest/registers.py`:
    - `STRUCTURED_DIR = ROOT / "data" / "structured"`
    - `ACCESS_MAP: dict[str, str]`
    - `def build_registers(device: Device, *, source: dict) -> dict`: the registers.json dict, without citations
    - `def crosscheck(registers: dict, chunks: list[dict], *, part: str) -> tuple[dict, dict]`: returns (registers with citations, crosscheck report); never mutates its inputs
    - `def lookup(registers: dict, peripheral: str, register: str) -> dict`: resolves derived peripherals, returns a register with an absolute `address`; raises `KeyError` with close matches when not found
    - `def build_part(part: str, *, sources_path=SOURCES, raw_dir=RAW_DIR, chunk_paths: list[Path] | None = None, out_dir=STRUCTURED_DIR) -> dict`: verifies the checksum, loads the SVD, builds, cross-checks, writes `<out_dir>/<part>/registers.json` and `crosscheck.json` atomically, and returns stats
    - `def main(argv=None) -> int`
    - **(amendment 1, CR-1d) Report schema:**
      - `crosscheck.json` has `counts` (int `match`, `mismatch`, `svd_only`, `pdf_only`, `ambiguous`) and `registers`: one entry per non-derived SVD register after expansion, each with `peripheral`, `register`, `status` ∈ {`match`, `mismatch`, `svd_only`} and `differences` (a list naming the field or `"offset"`).
      - `pdf_only` and `ambiguous` items are listed under `pdf_only` and `ambiguous` with their `register_name`.
      - An unmapped access code is reported as `"unmapped"`.
      - In `registers.json`, register-level addresses, offsets, `reset_value` and `reset_mask` are `"0x…"` hex strings. Bit offsets, widths and each field's `reset` are ints (field `reset` may be `null`); enum values are ints. (Wording corrected.)
  - `ingest/download.py`: `DOC_TYPES` gains `"svd"` (the only change).
  - `data/sources.yaml`: two new entries.
- **complex:** yes (SVD inheritance, derivation and array semantics; cross-source matching rules; several seams)

## 5. Scope
| File | Change | Owner | Reason |
|---|---|---|---|
| `ingest/svd.py` | add | Coder | SVD reader |
| `ingest/registers.py` | add | Coder | registers.json, cross-check, lookup, CLI |
| `ingest/download.py` | modify | Coder | `doc_type: svd` |
| `data/sources.yaml` | modify | Coder | register both SVDs |
| `README.md` | modify | Coder | "Registers" section |
| `.gitignore` | modify | Coder | (amendment 2, R1-3) ignore generated `data/structured/*/` output |
| `tests/test_svd.py` | add | Tester | unit tests on synthetic SVD XML |
| `tests/test_registers.py` | add | Tester | unit tests: schema, nothing lost, cross-check, lookup, CLI |
| `tests/test_registers_samples.py` | add | Tester | real SVDs (+ real chunks generated in-test from `data/parsed/` samples), `samples` marker |
| `tests/test_download.py` | modify | Tester | `svd` doc type accepted |

**Out of scope:**
- the `lookup_register` agent tool (step 8)
- diagram-based ESP bit extraction
- pdfplumber
- core1 SVD
- committing generated `registers.json` (decided at packaging, with license attribution)
- pins, electrical limits, errata structuring
- any SVD shape not in the two real files

## 6. Implementation steps (Coder — skipped by Tester during Red)
1. `download.py` `svd` doc type; `sources.yaml` entries → verify `python -m pytest tests/test_download.py` and `python -m ingest.download --verify`
2. `svd.py` parse + number literals + errors → `-k "parse or number or malformed"`
3. Inheritance + derived peripherals → `-k "inherit or derived"`
4. Arrays and clusters, alternate groups, enums, `modifiedWriteValues` → `-k "dim or cluster or alternate or enum"`
5. `build_registers` (schema, bits strings, per-field reset, determinism, counts) → `-k "schema or lost or determin"`
6. `crosscheck` + citations + `lookup` → `-k "cross or match or citation or lookup"`
7. `build_part`, CLI, README → `-k "part or cli"`, then `python -m pytest -m samples tests/test_registers_samples.py`

## 7. Test plan (Tester)
| ID | AC | Level | Asserts | Expected red reason |
|---|---|---|---|---|
| T1 | AC1 | unit | `parse_number` hex/dec/`#` binary; invalid → `SvdError` | ImportError |
| T2 | AC1 | unit | inheritance device→peripheral→cluster→register for size/access/resetValue/resetMask; a register's own values override | ImportError |
| T3 | AC1 | unit | derived peripheral: own base address, no copied registers, `lookup` resolves; chained or missing `derivedFrom` target → `SvdError` | ImportError |
| T4 | AC1 | unit | `dim` with and without `dimIndex` (list and range forms), `%s` names, `dimIncrement` offsets; cluster with dim and nested registers; offsets add up | ImportError |
| T5 | AC1 | unit | `alternateGroup` kept; enums parsed (hex/dec values); `modifiedWriteValues` kept | ImportError |
| T6 | AC1/L2 | unit | unsupported shapes (`derivedFrom` on register/cluster/field/enumeratedValues, `bitRange`, `lsb`/`msb`, `alternateRegister`) → `SvdError("unsupported…")`; malformed XML / missing name / missing offset → `SvdError` | ImportError |
| T7 | AC2/L4 | unit | schema keys and types; `bits` strings; per-field reset from register reset and mask; every register and field present (counted independently); byte-identical twice | ImportError |
| T8 | AC3 | unit | ESP-style match (prefix/suffix stripped, offset equal) and NXP-style match (caption name + offset + section group); field-name normalization | ImportError |
| T9 | AC3 | unit | mismatch details: offset, missing or extra fields, NXP bit and per-field reset mismatch, ESP access mismatch; `unmapped` access is not a mismatch | ImportError |
| T10 | AC3/L3 | unit | `svd_only`, `pdf_only`, `ambiguous` reported and counted; citations added to matched registers; inputs not mutated | ImportError |
| T11 | AC3 | unit | `lookup` on a derived peripheral → absolute address = instance base + offset; unknown → `KeyError` with close matches | ImportError |
| T12 | AC4 | unit | `download.load_sources` accepts `doc_type: svd`; `build_part` verifies the checksum before parsing (mismatch → `ChecksumError`, nothing written) | ImportError / assertion |
| T13 | AC5/L1 | unit | type-class rejection for every public argument; CLI exit codes 0/1/2 and the report line | ImportError |
| S1 | AC1/AC2 | samples | ESP real SVD: UART0 `CONF0` offset 0x20, reset 0x1000001C, 27 fields (amendment 1, CR-1f); `BIT_NUM` bits "3:2" reset 3; `STOP_BIT_NUM` "5:4" reset 1; `MEM_CLK_EN` "28" reset 1; UART1 derived at 0x60010000; `INT_CLR` 20 write-only fields with reset 0 inherited; `AES.KEY0..KEY7` from dim | ImportError |
| S2 | AC1/AC2 | samples | NXP real SVD: USART0 `CFG` offset 0 reset 0, `ENABLE` "0" enums DISABLED 0 / ENABLED 1, `DATALEN` "3:2" enums BIT_7/BIT_8/BIT_9, `PARITYSEL` "5:4" values 0/2/3; USART1 derived at 0x40087000; `DMA0.CHANNEL0..22` from cluster dim; alternate groups present | ImportError |
| S3 | AC2/L4 | samples | for both real SVDs: register, field and enum counts in registers.json equal an independent count from the raw XML (after expansion) | ImportError |
| S4 | AC3 | samples | real chunks generated in-test from the two `data/parsed/` samples: ESP `UART_CONF0_REG` ↔ UART0/CONF0 `match` (field names; access R/W ↔ read-write); `UART_INT_CLR_REG` ↔ INT_CLR (20 fields); NXP `CFG` ↔ USART0/CFG `match` with bits equal; citations carry the right pages (ESP 956–957, NXP 640–642) | ImportError |
| S5 | AC3 | samples | cross-check summary on the samples: every status counted, no `ambiguous` for these registers, report deterministic | ImportError |
- **Full suite:** `python -m pytest`
- **Samples:** `python -m pytest -m samples`
- **Focused:** `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py`

## 8. Constraints
- [ ] no secrets
- [ ] no new dependency (stdlib `xml.etree`)
- [ ] SVD files are not committed (git-ignored `data/raw/`, checksum-registered); unit tests use synthetic SVD XML only
- [ ] no Docling import
- [ ] fail loudly: unsupported or malformed SVD raises; no silent match choice; atomic writes

## 9. Risks & open questions
- **Risks:**
  - **ESP SVD "in-progress":** registers can be missing; they show up as `pdf_only` in the report, which is the purpose.
  - **NXP peripheral-group detection from the section path:** may fail on unusual sections. Mitigation: `ambiguous`/`pdf_only`, never a guess; the samples test locks the USART case.
  - **The cross-check only covers pages already chunked:** the full manuals are needed for a complete report. Mitigation: run on the full chunked docs after acceptance.
- **Open questions:**
  1. ~~Use only the **core0** NXP SVD?~~ **Decided 2026-12-15: yes, core0 only.**
  2. ~~Commit the generated `registers.json`?~~ **Decided 2026-12-15: decide at step 13; generated locally for now.**

## 10. Amendments
- **Amendment 2 (Review round 1 findings; user decision 2026-12-17: use the reserved fix round, confirm caps and inherited-mask rule, approve lessons):**
  - **R1-1 (AC3):** PDF per-field reset cells are parsed with an explicit base: `0x`/`0X` → hex; plain digits (leading zeros allowed, e.g. `01`) → decimal. Anything else (`NA`, `-`, empty, text) is reported as "not compared" (L3) and never stops the cross-check.
  - **R1-2 (AC4):**
    - The ESP SVD URL in `sources.yaml` is pinned to commit `be20aa12560889d6125d144cdb48cf615ac17628`: `https://raw.githubusercontent.com/espressif/svd/be20aa12560889d6125d144cdb48cf615ac17628/svd/esp32s3.svd`. The checksum is verified equal to the registered sha256.
    - The README gains a PowerShell download line for it (`Invoke-WebRequest -Uri <url> -OutFile data\raw\esp32s3.svd`) and the NXP pack steps.
  - **R1-3:** `.gitignore` ignores generated `data/structured/*/` (keeps `.gitkeep`). Committing generated files is decided at step 13.
  - **R1-4 (AC2):** a locked test asserts the register-level `"0x…"` string format of addresses, offsets, `reset_value` and `reset_mask`.
  - **N-1 (AC1):** an **inherited** `resetValue`/`resetMask` wider than the register's size is masked to the register's size. A register's **own** too-wide value still raises `SvdError` (CR-2).
  - **Confirmed by the user:** the V1-2/CR-2 caps (`dim` 1..65536 per array, ≤ 1,000,000 expanded registers per device, size 1..64, `bitWidth` 1..size, own reset/mask within size).
  - Resume: phase 2 (Tester locks R1-1, R1-4 and N-1 tests, plus R1-2/R1-3 checks where testable), then phase 3 (fix round 2 of 2).
- **Amendment 1 (CR-1, user decision 2026-12-15: approve all):**
  - (a) field-level dim expansion
  - (b) register-level `modifiedWriteValues` inherited by fields
  - (c) cluster register naming `<CLUSTER><i>_<REG>`
  - (d) crosscheck report schema and hex-string number format
  - (e) a field outside `resetMask` has `reset: null`
  - (f) ground-truth corrections: CONF0 has 27 fields; NXP sha256 `c456f5dd…dd2d995`
  - (g) approved change to the locked `tests/test_download.py::test_real_sources_yaml_is_valid`: `.pdf` for non-`svd` doc types, `.svd`/`.xml` for `svd` (Tester, `--replace`)
  - Resume: phase 2 for (g) and the plan re-lock, then phase 3.
