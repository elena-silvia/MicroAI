# Implementation log: registers (Coder, build round 1)

Inputs read: `DEV_PIPELINE.md` §3, §6, §14; `LESSONS.md` (L1–L4); `plan.md` in full (incl. §3, §4, §10 amendment 1);
`test-report.md`; `pipeline.md`; locked tests `tests/test_svd.py`, `tests/test_registers.py`,
`tests/test_registers_samples.py`, `tests/test_download.py`; probes `docs/plans/_probes/registers/*.py`.

Ground checks before coding (real files, read-only):
- Real chunks generated into `/tmp/coder_chunks/{esp,nxp}.jsonl` (`chunk_document`, counter `len(t)//4+1`), never in `data/`.
  ESP: 45 chunks, 20 with `register_name` (all `chunk_type register`, section `26.7.1 UART Registers`).
  NXP: 57 chunks, 19 with `register_name` (all `table`); titles without a group: `Oversample selection register`,
  `Address register`, `FIFO Configuration/status/trigger ...`.
- ESP access codes in the samples vs SVD field access: `R/W`↔read-write 81, `R/WTC/SS`↔read-write 20, `RO`↔read-only 20
  (+1 read-write: FIFO, a real disagreement), `WT`↔write-only 20, `R/W/SS/SC`↔read-write 2.
- NXP reset cells seen: `0`, `0xF`, `NA`, or absent. Non-numeric/multiple resets are not compared (L3).
- Neither SVD contains `<!DOCTYPE`/`<!ENTITY`; pyexpat 2.9.0.

## Steps
### Step 1: `download.py` `svd` doc type; `sources.yaml` entries
- `DOC_TYPES` gains `"svd"` (the only change in `download.py`).
- `sources.yaml`: `esp32s3-svd` (ESP32-S3, `esp32s3.svd`, revision "SVD version 21", raw GitHub URL, ready, manual true)
  and `lpc55s69-svd` (LPC55S69, `LPC55S69_cm33_core0.xml`, revision "SVD version 1.0 (LPC55S69_DFP pack)", Keil pack
  page URL, ready, manual true). Ids are the ones the samples tests use.
- Verify: `python -m pytest tests/test_download.py -p no:cacheprovider -q` → `11 passed in 0.07s`
- Verify: `python -m ingest.download --verify` → 8 lines `verified ...` incl. `esp32s3-svd`, `lpc55s69-svd`;
  `8 ok, 0 todo, 0 failed`, exit 0.

### Step 2: `svd.py` parse, number literals, errors
- `parse_number`: exact str; `0x[0-9A-Fa-f]+` (lowercase x only), ASCII `[0-9]+`, `#[01]+` via `re.fullmatch`; all else `SvdError`.
- `load_svd`: str or Path only (int/bool/bytes/None refused: TypeError); read errors → `SvdError`; `<!DOCTYPE`/`<!ENTITY` →
  `SvdError("unsupported ...")`; `ET.ParseError` → `SvdError`; root must be `<device>`; name, version, peripherals required.
- Verify: `python -m pytest tests/test_svd.py -p no:cacheprovider -q -k "parse or number or malformed"` → `54 passed, 42 deselected in 0.06s`

### Step 3: inheritance + derived peripherals
- size/access/resetValue/resetMask inherit device → peripheral → cluster(s) → register. No resetValue anywhere → reset 0
  with mask 0 (undefined: every field reset null, never a guessed value); resetValue without any mask → full mask.
  No size anywhere → `SvdError`. Field access: own, else the register's effective access.
- `derivedFrom`: no copied registers; missing target, chained derivation, derived with own `<registers>` → `SvdError`.
- Verify: `python -m pytest tests/test_svd.py -p no:cacheprovider -q -k "inherit or derived"` → `10 passed, 86 deselected in 0.03s`

### Step 4: arrays, clusters, alternate groups, enums, modifiedWriteValues
- dim on registers, clusters and fields; dimIndex none / `a-b` / list; count mismatch, missing dimIncrement, `%s`
  without dim (or dim without `%s`), duplicate indices → `SvdError`. Offset/bitOffset step = position × dimIncrement.
- Cluster registers named `<CLUSTER><i>_<REG>` (nested clusters recurse the same way).
- Unsupported → `SvdError("... unsupported ...")`: derivedFrom on register/cluster/field/enumeratedValues, bitRange,
  lsb/msb, alternateRegister, peripheral dim. Field outside the register size, duplicate field/register/peripheral
  names → `SvdError`.
- Verify: `python -m pytest tests/test_svd.py -p no:cacheprovider -q -k "dim or cluster or alternate or enum"` → `14 passed, 82 deselected in 0.04s`
- Whole file: `python -m pytest tests/test_svd.py -p no:cacheprovider -q` → `96 passed in 0.09s`
- Real files: ESP 54 peripherals / 4000 registers / 10447 fields, version 21; NXP 96 / 2654 / 9571, version 1.0
  (equal to the Tester's independent counts).

### Step 5: `build_registers` (schema, bits strings, per-field reset, determinism, counts)
- `{"source", "counts", "peripherals"}`. Source block = registry keys id/vendor/part/revision/filename/url/sha256 (when
  given) + `svd_device`, `svd_vendor`, `svd_version` (from the file). Register `offset` `"0x%04X"`, `reset_value`,
  `reset_mask`, `base_address` `"0x%08X"`; `size`, bit offsets/widths, field `reset` (null unless the field is wholly
  inside `reset_mask`; a partly covered field is null too) and enum values are ints. `enums`, `modified_write_values`
  and `citations: []` are always present. Order = SVD source order (deterministic).
- L1: `device` must be an `ingest.svd.Device`, `source` an exact dict with non-empty str `id` and `sha256`.
- Verify: `python -m pytest tests/test_registers.py -p no:cacheprovider -q -k "schema or lost or determin"` → `4 passed, 125 deselected in 0.07s`

### Step 6: `crosscheck` + citations + `lookup`
- Taking part: `chunk_type == "register"` or `register_name` set; those chunks must carry chunk_id, doc_id, revision,
  page_start/page_end (int), register_name, register_address (0x-hex), section_path, text, else `ValueError`.
- ESP: `<GROUP>_<REG>_REG`, every `_` split tried against the groups of non-derived peripherals; candidates by name.
  NXP: group = tokens of the nearest section title that are a peripheral group (`34.6.1 USART configuration register`
  → USART); no group in the title → every non-derived peripheral. 1 candidate → resolved; >1 → `ambiguous` (listed with
  the candidates, never cited); 0 → `pdf_only`. pdf_only/ambiguous counted once per (name, address, hint/candidates).
- Compared over all chunks of a register: offset per chunk address; field-name sets (ESP group prefix stripped); NXP
  `Bit`/`Bits` and numeric `(reset …)`; ESP access through `ACCESS_MAP`. Unknown code → entry `unmapped`, never a
  mismatch; non-numeric PDF reset (`NA`) or SVD-undefined reset → `not_compared` (L3). Unparseable `- ` lines → `unparsed`.
- Report: `part`, `svd`, `counts` (5 statuses + `unmapped_access`, `not_compared`), `registers` (one entry per
  non-derived register: peripheral, register, status, differences, unmapped, not_compared, unparsed, chunks),
  `pdf_only`, `ambiguous`. Citations sorted (doc_id, pages, chunk_id), deduplicated. Inputs deep-copied, never mutated.
- `lookup`: follows `derived_from` with cycle detection (ValueError), missing target KeyError, `address` = instance
  base + offset as `"0x%08X"`; unknown names → KeyError with `difflib` close matches.
- Verify: `python -m pytest tests/test_registers.py -p no:cacheprovider -q -k "cross or match or citation or lookup"` → `57 passed, 72 deselected in 0.13s`

### Step 7: `build_part`, CLI, README
- `build_part`: L1 checks (part str; paths str|Path, not None/bytes/int/bool; chunk_paths None or a list of str|Path),
  unknown part / no or several svd entries / no sha256 / missing file → ValueError; `download.verify` (ChecksumError)
  before parsing; chunk files read strictly (bad JSON line → ValueError with file:line; a chunk of another part →
  ValueError); both files written atomically (temp names in the part dir, then `os.replace`; directories are created
  only at write time, so a failure leaves nothing). Default chunks: `data/chunks/*.jsonl` grouped by their `part`.
- `main`: argv must be a list of str (TypeError); `--part {ESP32-S3,LPC55S69}` | `--all` (required, exclusive),
  `--chunks PATH...` (with `--all`, files are grouped by part). Exit 1 on SvdError/ChecksumError/ValueError, 2 argparse.
  Report line + ` chunk_files=N` (and ` unmapped_access=N` when non-zero).
- README: new "Registers" section.
- Verify: `python -m pytest tests/test_registers.py -p no:cacheprovider -q -k "part or cli"` → `43 passed, 86 deselected in 0.14s`
- Verify: `python -m pytest -m samples tests/test_registers_samples.py -p no:cacheprovider -q` → `17 passed in 4.34s`
- Fix during the sanity run: `tempfile.mkstemp` left the outputs at mode 0600; replaced by an exclusive-create temp name
  (`open(tmp, "xb")`) so outputs get normal umask permissions (0644 here). Ambiguous/pdf_only addresses normalized to
  `0x%04X`. All tests re-run after both changes (below).

## Handover checks (all after the last code change; outputs in `evidence/coder/`)
| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py -p no:cacheprovider` | `236 passed in 0.37s` | 0 |
| `python -m pytest -m samples tests/test_registers_samples.py -p no:cacheprovider` | `17 passed in 3.81s` | 0 |
| `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py -p no:cacheprovider` | `453 passed in 2.05s` | 0 |
| `python -m pytest -p no:cacheprovider` (full default suite, extra) | `689 passed, 47 deselected in 2.61s` | 0 |
| `python -m ingest.download --verify` | `8 ok, 0 todo, 0 failed` | 0 |
| `python -I docs/plans/pcheck.py probes` | `Probes OK (28 passed)` (7 registers probes OK) | 0 |
| `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers` | `Scope OK (9 allowed paths)` | 0 |
| `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (35 locked, lock b85992535dd7)` | 0 |
| `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` | `3419 added lines, 0 secret hits, 27 review hits` (all 27 in Tester probes/tests; none in Coder files) | 0 |

`git status --short`: ` M README.md`, ` M data/sources.yaml`, ` M ingest/download.py`, ` M tests/test_download.py` (Tester,
CR-1 g), `?? docs/plans/2026-12-15-registers/`, `?? docs/plans/_probes/registers/`, `?? ingest/registers.py`,
`?? ingest/svd.py`, `?? tests/test_registers.py`, `?? tests/test_registers_samples.py`, `?? tests/test_svd.py`.

## Sanity report (real SVDs + real sample chunks)
`data/structured/` is not git-ignored (and `.gitignore` is out of scope), so the literal CLI ran in a throwaway copy
`/tmp/cli_run` (`ingest/`, `data/sources.yaml`, the two SVDs in `data/raw/`); chunks from `/tmp/coder_chunks/`
(`chunk_document`, counter `len(t)//4+1`). Nothing was written into the repo's `data/`.

Command (in `/tmp/cli_run`): `python -m ingest.registers --all --chunks /tmp/coder_chunks/esp.jsonl /tmp/coder_chunks/nxp.jsonl` → exit 0
```
ESP32-S3: peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0 chunk_files=1
LPC55S69: peripherals=96 registers=2654 fields=9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3 chunk_files=1
```
- A second run with the chunk files in reverse order gave byte-identical files (`sha256sum -c`: 4 × OK).
- ESP: 54 peripherals (7 derived), 4,000 registers, 10,447 fields, 0 enums; 17 registers cited (UART0).
  Mismatches (real disagreements, as in the Tester's reference): `UART0.FIFO` access `RXFIFO_RD_BYTE` SVD read-write vs
  PDF `RO`; `UART0.CLKDIV` SVD `FRAG` vs PDF `CLKDIV_FRAG`. unmapped_access 0.
- NXP: 96 peripherals (46 derived), 2,654 registers, 9,571 fields, 22,228 enums; 9 registers cited (USART0 CFG, CTL,
  STAT, INTENSET, INTENCLR, BRG, INTSTAT, OSR, ADDR). Ambiguous: `FIFOCFG 0x0E00`, `FIFOSTAT 0x0E04`, `FIFOTRIG 0x0E08`
  (I2S0 / SPI0 / USART0; untitled group). 17 per-field resets not compared (PDF `NA`, or SVD reset outside the mask).
- File sizes: ESP registers.json 5.5 MB, crosscheck.json 0.87 MB; NXP 8.8 MB / 0.59 MB.

## Change requests
None. No locked test or probe looked wrong.

# Fix round 1 (V1-1, V1-2, V1-3, CR-2)
Inputs re-read: `DEV_PIPELINE.md` §6, `plan.md`, `test-report.md` "Verify, attempt 1", "Regressions for V1-1..V1-3",
"Regressions for CR-2", pipeline.md CR-2, `evidence/tester-verify/repro/`, locked A1–A24. Changed only `ingest/svd.py`
and `ingest/registers.py`.

- **V1-1:** removed the `<!DOCTYPE`/`<!ENTITY` byte search. `load_svd` now parses with pyexpat directly, building
  the tree with `ET.TreeBuilder`. `StartDoctypeDeclHandler` and `EntityDeclHandler` raise
  `SvdError("unsupported: DOCTYPE/DTD …" / "… ENTITY …")` when expat sees the declaration. That happens after expat
  has decoded the input, in any encoding it reads, and before any entity is expanded. CDATA and comments are plain
  content (A3).
  Cause: the guard searched raw bytes for an ASCII spelling, so it only worked for ASCII-compatible encodings and also
  matched text that is not a declaration. The decision belongs to the parser, which is the only component that knows
  the encoding and the token type.
- **V1-2:** `_dim_count` enforces `dim` 1..65536 for registers, clusters and fields before any index list is built.
  `_count_registers` counts the expanded registers of every non-derived peripheral without creating them (nested dims
  multiply). If the device total exceeds 1,000,000, `SvdError` is raised before any `Register` is built.
  Cause: sizes from the file went straight into `range()`/list building with no bound. "Fail loudly" covered
  malformed values but not hostile sizes, so the work done was decided by the input.
- **CR-2 (same class as V1-2):** register `size` must be 1..64 (checked before `1 << size`). Field `bitWidth` must be
  1..size, and `bitOffset + bitWidth <= size` at every field-dim position (`bitOffset >= 0` is already guaranteed by
  `parse_number`). A register's own `resetValue`/`resetMask` wider than its size raises `SvdError`. An inherited mask
  wider than the register is unchanged, as instructed (deferred to G2).
  Cause: the same unbounded-number class as V1-2. A number from the file sizes a computation (`1 << size`,
  `1 << bit_width`), so every such number needs a range check where it is read, not only a syntax check.
- **V1-3:** `_need_registers` validates the whole registers dict (peripheral: name, registers list, derived_from str or
  null; register: name, offset, access, fields list; field: name, bits, access, reset) and raises `ValueError` naming
  the place. `crosscheck` and `lookup` both use it. `lookup` reads `base_address` through `.get` and raises
  `ValueError`, while an unknown name is still a `KeyError`. A new `_takes_part` validates `chunk_type` (present,
  non-empty str) and `register_name` (null or non-empty str) on every chunk before using them; the remaining keys are
  validated by `_check_chunk`. `build_part` also turns a malformed `sources.yaml` (`yaml.YAMLError`) into `ValueError`,
  so the CLI prints `error: …` and exits 1 with no traceback.
  Cause: values were read with `[]` before validation, so validation order depended on access order. The fix
  validates every external structure as a whole at the entry point, before reading from it.

## Fix round 1 checks (after the last change; outputs in `evidence/coder/fix1/`)
| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py -p no:cacheprovider` | `415 passed in 4.98s` | 0 |
| `python -m pytest -m samples tests/test_registers_samples.py -p no:cacheprovider` | `17 passed in 5.25s` | 0 |
| `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py -p no:cacheprovider` | `453 passed in 2.62s` | 0 |
| `python -m pytest -p no:cacheprovider` (extra) | `868 passed, 47 deselected in 7.86s` | 0 |
| `python -I docs/plans/pcheck.py probes` | `Probes OK (31 passed)` | 0 |
| `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers` | `Scope OK (9 allowed paths)` | 0 |
| `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (38 locked, lock beffa0dacf44)` | 0 |
| `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` | `4354 added lines, 0 secret hits, 45 review hits` (0 in `ingest/`) | 0 |

Real outputs unchanged: in `/tmp/cli_run`, `python -m ingest.registers --all --chunks /tmp/coder_chunks/esp.jsonl /tmp/coder_chunks/nxp.jsonl` → exit 0
```
ESP32-S3: peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0 chunk_files=1
LPC55S69: peripherals=96 registers=2654 fields=9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3 chunk_files=1
```
All 4 output files (registers.json and crosscheck.json for both parts) are byte-identical (`cmp`) to the build-round sanity run.

# Fix round 2 (R1-1, R1-2, R1-3, N-1; amendment 2)
Inputs re-read: `DEV_PIPELINE.md` §6, `plan.md` (§5 with the `.gitignore` row, §10 amendment 2), `review.md` Round 1,
`test-report.md` "Regressions for amendment 2", `evidence/reviewer/repro/` (`r1-1.out`: `01 RAISES ValueError`),
locked A25–A30. Changed: `ingest/registers.py`, `ingest/svd.py`, `data/sources.yaml`, `README.md`, `.gitignore`.
R1-4 needs no change (the current format is the locked one).

- **R1-1:** a new `_pdf_reset(text)` parses every PDF reset cell with an explicit base: `0[xX][0-9A-Fa-f]+` → hex,
  `[0-9]+` → decimal (leading zeros allowed, `010` is 10, not octal). Anything else returns None, which is reported as
  `not_compared` (what=reset). It never raises. The NXP field-line regex now accepts one level of nested parentheses
  in the reset cell (`(reset 1 (R/W))`), so the field is still recognized and its reset is listed as not compared.
  Cause: the cell was validated by one pattern (`0x…|[0-9]+`) and converted by a different rule (`int(t, 0)`, which
  infers the base and rejects leading zeros), and the line grammar assumed the cell had no parentheses. External text
  needs a single parse step whose accept set equals its convert set, and its failure path must be the L3 "not
  compared" path, not an exception.
- **R1-2:** the `esp32s3-svd` url is pinned to commit `be20aa12560889d6125d144cdb48cf615ac17628` (sha256 unchanged;
  `download --verify` still 8 ok). The README gains PowerShell steps: an `Invoke-WebRequest -Uri <pinned url> -OutFile
  data\raw\esp32s3.svd` line, then the NXP pack (keil.arm.com LPC55S69_DFP → rename `.pack` to `.zip` → copy
  `LPC55S69_cm33_core0.xml` to `data\raw\`), then `python -m ingest.download --verify`. It also notes that
  `ingest.download` does not fetch non-PDF URLs.
  Cause: the source entry pointed at a moving branch, and the docs covered only the step the plan called manual. The
  real download path (`download.process` skips non-`.pdf` URLs) was never checked against the docs, so every source
  needs an immutable URL and a documented way to obtain it.
- **R1-3:** `.gitignore` adds `data/structured/*/`. `git check-ignore --no-index` reports `.gitignore:16:data/structured/*/`
  for `data/structured/ESP32-S3/registers.json`; `data/structured/.gitkeep` is not ignored and is still tracked
  (`git ls-files`).
  Cause: a new generated output directory was added without its ignore rule, because that file was out of scope. The
  output location and its VCS policy have to be planned together.
- **N-1:** in `_register` the effective reset value and mask are `& ((1 << size) - 1)`. A register's own values are
  range-checked first (CR-2, still `SvdError`), so the mask only narrows values inherited from device, peripheral or
  cluster defaults.
  Cause: inherited defaults are written for the widest register in their scope (e.g. a device-wide 32-bit mask), but
  they were applied to narrower registers without being fitted to the receiving register's size.

## Fix round 2 checks (after the last change; outputs in `evidence/coder/fix2/`)
| Command | Result | Exit |
|---|---|---|
| `python -m pytest tests/test_svd.py tests/test_registers.py tests/test_download.py -p no:cacheprovider` | `472 passed in 4.99s` | 0 |
| `python -m pytest -m samples tests/test_registers_samples.py -p no:cacheprovider` | `17 passed in 4.01s` | 0 |
| `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_smoke.py -p no:cacheprovider` | `453 passed in 2.69s` | 0 |
| `python -m pytest -p no:cacheprovider` (extra) | `925 passed, 47 deselected in 7.40s` | 0 |
| `python -m ingest.download --verify` | `8 ok, 0 todo, 0 failed` | 0 |
| `python -I docs/plans/pcheck.py probes` | `Probes OK (34 passed)` | 0 |
| `python -I docs/plans/pcheck.py scope docs/plans/2026-12-15-registers` | `Scope OK (10 allowed paths)` | 0 |
| `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-12-15-registers` | `Snapshot OK (41 locked, lock 824c4b65f42b)` | 0 |
| `python -I docs/plans/pcheck.py constraints docs/plans/2026-12-15-registers` | `4926 added lines, 0 secret hits, 55 review hits` (0 in Coder files) | 0 |

Note: `git status` now shows the new files as ` A` (intent-to-add, `git add -N`, set outside this role). No content is staged by the Coder.

Real outputs: in `/tmp/cli_run`, `python -m ingest.registers --all --chunks /tmp/coder_chunks/esp.jsonl /tmp/coder_chunks/nxp.jsonl` → exit 0
```
ESP32-S3: peripherals=54 registers=4000 fields=10447 match=15 mismatch=2 svd_only=3983 pdf_only=0 ambiguous=0 chunk_files=1
LPC55S69: peripherals=96 registers=2654 fields=9571 match=9 mismatch=0 svd_only=2645 pdf_only=0 ambiguous=3 chunk_files=1
```
All 4 output files are byte-identical (`cmp`) to the fix-round-1 run. No difference from R1-1, because the sample chunks
contain no leading-zero, `0X` or parenthesized reset cells. No difference from N-1, because neither real SVD has an
inherited reset wider than a register.
