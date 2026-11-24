# Review: pdf-parsing

## Round 1

### Verdict
**APPROVE.** There are no blocker or major findings: 3 minor and 3 nit. The minor findings are listed for G2. The user can fix them now or carry them into the next task.

### Reviewed commit/tree
- Base `8a6787546b0b29809fcf577349b788d3db267165`, with the uncommitted working tree on `main`.
- Expected lock `18f1f66b41f8` (from the brief).
- sha256 prefixes of the reviewed Coder files: `ingest/parse.py` 9239c0067258, `README.md` 83518e56245d, `requirements-dev.txt` 550206042bb7, `pyproject.toml` 7d65461930ce.

### Pass 1 cold findings
These notes come from `plan.md` (incl. §10), `pipeline.md`, `LESSONS.md`, §14, `git diff <Base>` and the untracked files only. I wrote them before opening `impl-log.md` or `test-report.md`.

**`ingest/parse.py` against plan §4:**
- All names and signatures match plan §4: `PARSED_DIR`, `PARSER_SETTINGS`, `ParseError`, `parse_page_range`, `output_stem`, `find_source`, `build_converter`, `summarize`, `ParseResult`, `parse_document` and `main`.
- Validation runs in the planned order: id → status → file → checksum → range. Then the code builds the converter, converts, checks the status, builds the wrapper and writes both files (temp files, then `os.replace`).
- The JSON keys are exactly the 5 that the plan names.
- `parser.version` falls back from `docling-slim` to `docling`.

**Docling usage:**
- `build_converter` sets OCR off, table structure on, `TableFormerMode("accurate")` and cell matching on. Docling is imported inside the function.
- `convert(pdf, raises_on_error=True, page_range=pages or (1, sys.maxsize))` matches the plan.
- The status check compares `.value` against `"success"`.
- I checked `docling/document_converter.py:852-867` (docling-slim 2.152.0). With `raises_on_error=True`, Docling itself raises `docling.exceptions.ConversionError` for every status except SUCCESS and PARTIAL_SUCCESS. So the code's status check only ever sees PARTIAL_SUCCESS. A real FAILURE never becomes `ParseError`, and the CLI does not catch it. This is **R1-1**.

**`summarize` against real DoclingDocument semantics:**
- **Provenance:** `prov[0].page_no` is the absolute 1-based PDF index even when a page range is used. `base_pipeline.py:363-366` creates `Page(page_no=i + 1)` for pages inside the range. So G3's `page == 640` is meaningful.
- **Header:** `export_to_dataframe(doc=doc).columns` comes from `table.py:83-125`.
  - With column-header rows, the names are the joined header texts, as the plan says.
  - With no header rows, the columns are a RangeIndex, which becomes `["0","1",…]`. That is indistinguishable from a real header whose cells are "0","1". This is **R1-4**.
- **Heading levels:** `readingorder_model.py:1019-1027` calls `add_heading` without `level`. So every real PDF section header has `level=1`, and the `level` field carries no hierarchy yet. This is **R1-5**.
- **TITLE:** level 0 is handled. I checked that a TITLE added through `add_text(label=TITLE)`, the way the real pipeline adds it, comes out as level 0 and an `add_heading` default comes out as level 1.
- **Furniture:** PAGE_HEADER and PAGE_FOOTER are excluded by label. They are also in `ContentLayer.FURNITURE` (`readingorder_model.py:1041-1043`), so `export_to_markdown()` leaves them out by default.
- **Provenance gaps:** a heading or table without provenance raises `ParseError`, which is loud. A plain text without provenance is skipped for `pages`, as the plan says.

**Silent failures:** none found.
- There is no bare `except`.
- `_write_atomic` cleans up its temp files in `finally`.
- The JSON is replaced before the MD, so a failed second replace leaves new JSON next to old MD. This is **R1-6** (nit).

**Ground-truth suite G1–G10:** it parses through the real `parse_document` and `build_converter`, so the settings under test are the shipped ones. Outputs go to a tmp dir. I confirmed every page number and anchor string against the real PDFs in `data/raw/` with `pdftotext -f N -l N` (they are present in this workspace):
- UM p640: Table 629, `0 ENABLE`, `3:2 DATALEN`, `FIFOSIZE … 0xE48`, `34.6.1 USART configuration register`, the legal-disclaimer footer and `continued`.
- TRM p944: `UART_FIFO_REG … 0x0000 … RO`.
- TRM p956: `UART_CONF0_REG (0x0020)` and the UART_PARITY_EN description.
- DS p72: `VDD Main IO supply -0.3 3.96`.
- DS p10: `Pin description … continued`.
- ESP DS p64: `Storage temperature` and 150.
- Errata p7: `CACHE-126`.

So the suite will be meaningful on the laptop, with one exception: G1's first assertion can give a false pass. This is **R1-2**.

**README for a Windows/PowerShell user:**
- Every `python -m …` command works unchanged in PowerShell. The `#` comments are also PowerShell comments.
- `pytest -m integration` overrides the ini `addopts = "-m 'not integration'"`, because the command-line `-m` comes later. The ini value is split with shlex, not by the shell, so it is OS-independent.
- The doc ids `lpc55s6x-um` and `esp32s3-ds` exist in `data/sources.yaml`. `--pages 640-640` is within that document's 1190 pages.
- One problem: "Getting started" still says that ingestion dependencies are installed later. `requirements-dev.txt` now pulls in `requirements-ingest.txt`, which brings full `docling` plus the runtime requirements. This is **R1-3**.

**requirements-dev change:** `-r requirements-ingest.txt` is what plan §5 asks for. It adds no new dependency (§8).

**Dead code from the fix round:** none.
- `_check_range` is used by both `parse_page_range` and `parse_document`.
- The only `int()` calls left are on regex-validated digit strings.
- `HEADING_LABELS` and `SOURCE_KEYS` are both used.

**Constraints (§8, §14):**
- No secrets.
- No PDFs in tests: the fixtures use fake bytes in `tmp_path`.
- Docling is imported only in `ingest/parse.py` and the tests. `agent/` and `web/` do not import it (M9 checks this).
- `data/parsed/` is git-ignored.
- The checksum gate runs before conversion.

### Checks run
| Check | Command | Exit | Result |
|---|---|---|---|
| Anchor (fresh temp copy, outside the repo) | `python -I /tmp/rev-anchor-*/anchor.py docs/plans/2026-11-24-pdf-parsing 18f1f66b41f8` | 0 | `ANCHOR OK (lock 18f1f66b41f8, 15 files)` |
| scope | `python -I docs/plans/pcheck.py scope docs/plans/2026-11-24-pdf-parsing` | 0 | Scope OK (7 allowed paths) |
| verify-snapshot | `python -I docs/plans/pcheck.py verify-snapshot docs/plans/2026-11-24-pdf-parsing` | 0 | Snapshot OK (15 locked, lock 18f1f66b41f8) |
| constraints | `python -I docs/plans/pcheck.py constraints docs/plans/2026-11-24-pdf-parsing` | 0 | 1625 added lines, 0 secret hits, 12 review hits. I reviewed all 12: each is `import tempfile` or `tempfile.TemporaryDirectory()` in one of 6 locked probes. These are scratch dirs for fake PDFs, which is fine. |
| probes | `python -I docs/plans/pcheck.py probes` | 0 | 8 passed |
| locked tests 3× | `python -m pytest tests/test_parse.py tests/test_parse_regressions.py -q -p no:cacheprovider --basetemp <fresh>` | 0 / 0 / 0 | 77 passed ×3 |
| focused set | `python -m pytest tests/test_download.py tests/test_smoke.py tests/test_parse.py -q -p no:cacheprovider --basetemp <fresh>` | 0 | 68 passed |
| full suite | `python -m pytest -q -p no:cacheprovider --basetemp <fresh>` | 0 | 90 passed, 10 deselected (13 baseline + 77 new) |
| integration collection | `python -m pytest -m integration tests/test_parse_groundtruth.py --collect-only -q` | 0 | 10 collected (no models here, so not run) |
| own probe (R1-1) | `/tmp/revprobe/p.py`: `main(["--doc","x"])` with a converter raising `docling.exceptions.ConversionError` | — | the exception escapes `main` uncaught (`docling.exceptions ConversionError`), with no `error:` line and no return 1 |
| ground-truth pages | `pdftotext -layout -f N -l N data/raw/<pdf>` for all 7 pages | 0 | every G1–G10 anchor is on the stated PDF page |

### AC table
| AC | Tests | Really asserts? | Passes for me? |
|---|---|---|---|
| AC1 | T1, T3, T6, T6b, M1, M5, T12 (+ probes json_wrapper, cli_edges, valid_paths) | yes. Both files are written and the stem has the range. The JSON keys are exactly the 5 planned, `source` matches the registry and `parser.settings` == PARSER_SETTINGS. The converter gets the right path, `raises_on_error` and `page_range`. The CLI report line is checked with a regex. | yes |
| AC2 | T5, M8 | yes. The real `DocumentConverter` options are read back (OCR off, which is not Docling's default, so the test discriminates). | yes |
| AC3 | T2, M2, T4, T7, T8, M6, T9, M3, T10, M7, T12 exit 1/2, M4, A1 (22 cases) + probes | yes for the unknown/todo/missing/checksum/range cases: each asserts no `convert()` call and no files. For a failed conversion: T10 uses a returned status, and M7 accepts `ConversionError` **or** `ParseError`. So the real Docling FAILURE path is not required to be `ParseError` (R1-1). | yes |
| AC4 | T11, T11b | yes, on a real `DoclingDocument`: tables, headings by label with levels, furniture excluded, pages sorted and unique. The headerless header `["0","1"]` is locked in as expected (R1-4). | yes |
| AC5 | G1–G10, the pyproject marker and addopts | Present, excluded by default (10 deselected), and collected with `-m integration`. The assertions match the plan §3/§7 ground truth on the correct PDF pages. G1's first check is weak (R1-2). | collection only (no models here) |

### Lessons
| L-id | Applies? | Followed? | Evidence |
|---|---|---|---|
| — | `LESSONS.md` has no lessons, and plan §3 says "none apply" | n/a | `docs/plans/LESSONS.md` (empty Lessons section) |

**Lesson candidate for G2 (Orchestrator, §8.1):** V1-1 was fixed (a Verify FAIL whose fix passed). Cause: the `pages` API contract was enforced only in the CLI text parser, and `parse_document` coerced the value with `int()`. A possible rule:

`ingest/ public functions · validate argument types at the API boundary (exactly the planned shape, type(x) is int), never coerce with int(); plan one malformed-type test per public entry path · from 2026-11-24-pdf-parsing V1-1`

### Findings
| ID | Severity | Location | Finding | Evidence | Direction |
|---|---|---|---|---|---|
| R1-1 | minor | `ingest/parse.py:160-163`, `main` lines 193-204 | **A real Docling failure is not a `ParseError`.** With `raises_on_error=True`, Docling raises `docling.exceptions.ConversionError` for FAILURE, SKIPPED and similar statuses before returning. So AC3's "a conversion that isn't a full success → `ParseError`" holds only for PARTIAL_SUCCESS. Through the CLI, the error escapes `main`: a traceback instead of the planned `error: …` line, and `--all` stops. It is still loud and writes no outputs, so it is not major. Cause: plan §4 prescribed both `raises_on_error=True` and a status check, without noting that Docling raises first. M7 was written to accept either exception. | `document_converter.py:852-867`; own probe: `main(["--doc","x"])` → uncaught `ConversionError` | Wrap `convert()` and turn `ConversionError` into `ParseError` with `raise … from exc`. Tighten M7 to expect `ParseError` (this needs a CR because M7 is locked). |
| R1-2 | minor | `tests/test_parse_groundtruth.py:89` (G1) | **G1's first check can pass even if Table 629 is lost.** The predicate is "any cell == '0' and any cell contains 'enable'". On real p640, the Table 628 overview row `FIFOINTENSET … FIFO interrupt enable set (enable) … 0 …` also matches it. The quality measure that decides the fallback work could then report a false pass. | `pdftotext -f 640 -l 640 NXP_LPC55S6x_UM.pdf` line 7 vs line 35 | Require an exact symbol cell: `_has_cell(r, "0") and _has_cell(r, "enable")`. Optionally also check that a table on p640 has a `bit`/`symbol` header. This needs a CR (locked Tester file). |
| R1-3 | minor | `README.md:31-33`, `requirements-dev.txt` | **README "Getting started" is out of date.** It says runtime and ingestion dependencies "are installed later". `pip install -r requirements-dev.txt` now installs full `docling` (with torch, several GB) and the runtime set (google-adk, qdrant-client, fastembed). This is surprising on a laptop install, and contradicts the README a few lines below. | diff of README, `requirements-dev.txt`, `requirements-ingest.txt` | Change the line to say that dev setup now includes ingestion and Docling (a large download), and that the runtime image still uses only `requirements-runtime.txt`. |
| R1-4 | nit | `ingest/parse.py:95` | **A headerless table reports a fake header.** Its `header` comes out as `["0","1",…]` (DataFrame RangeIndex), which looks like real header cells. This matches plan §4 and is locked in T11. | `table.py:105-123`; T11 `EXPECTED_TABLES` | In a later task, give `[]` when the table has no column-header rows (`table.data._count_column_header_rows` or `any(c.column_header …)`). |
| R1-5 | nit | `ingest/parse.py:104` | **Heading levels are always 1 in real output.** Docling's PDF reading-order model calls `add_heading` without `level`, so every real section header has level 1. The summary `level` carries no hierarchy, which matters for the chunking task. | `readingorder_model.py:1019-1027` | Note this for the chunking plan: infer the level from the numbering (`34.6.1` → 3), or use Docling's hierarchy post-processor. |
| R1-6 | nit | `ingest/parse.py:133-134` | **A failure between the two replaces leaves mismatched outputs.** The JSON is replaced before the MD, so if the second `os.replace` fails, new JSON sits next to old (or no) MD. This is the same as Verify's V1-2 and is contrived to reach. | test-report V1-2 | Optional: write the MD first and the JSON last, so the JSON's presence marks a complete pair. |

### Earlier findings resolved?
- There are no earlier review rounds.
- **V1-1 (Verify attempt 1) is resolved:**
  - `_check_range` accepts only 2-item tuples or lists of exact ints, with 1 ≤ A ≤ B.
  - The registry `pages` value must be an int.
  - There is no `int()` coercion left on the API path.
  - A1 (22 cases) and `probe_page_tuple_strict` / `probe_page_valid_paths_after_strict` pass for me.
- I re-read everything the fix touched (`_check_range`, `parse_page_range`, the range block in `parse_document`) and found no regression.
- The Coder's cause line matches my reading.
- Verify's V1-2 is still open as R1-6. V1-3 (an id with `../` in the trusted registry) and V1-4 (a repeated `--pages`) are nits that I agree with.

### Checked, no issues
- **Scope:** only §5 files changed, plus probes and task docs.
- **Constraints:** all 12 hits reviewed.
- **Docling import boundary:** `import ingest.parse` loads no docling (M8, `probe_import_light`). `agent/` and `web/` do not import Docling.
- **Checksum gate:** it runs before `convert()`, and before the range check (§14 rule 5).
- **Output stem and JSON wrapper:** they match the plan. The output is `ensure_ascii=False`, so `−40 °C` survives.
- **`--pages` restriction:** it is allowed only with exactly one `--doc`, which gives argparse exit 2 otherwise.
- **pyproject:** the marker is registered and `addopts` excludes integration by default.
- **Test bodies:** they assert each AC (table above). Fakes are only at the Docling seam, and the document is a real `DoclingDocument`.
- **Real CLI path in this workspace:** Verify 2 showed it gets past every gate and reaches Docling.
