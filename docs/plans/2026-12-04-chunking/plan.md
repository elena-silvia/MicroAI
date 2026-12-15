# Plan: Chunking parsed documents (Phase 1, step 4)
**Date:** 2026-12-04 · **Type:** feature · **Size:** medium

## 1. Summary
- **Goal:** `python -m ingest.chunk` turns a parsed document (`data/parsed/<stem>.json`, from step 3) into `data/chunks/<stem>.jsonl`. Each line is one chunk: section-aware text, whole table rows, or one register. Every chunk carries the metadata needed for search filters and page citations, and a token count that keeps it within the embedding model's 512-token limit.
- **Why:** search (step 6) and the agent can only be as good as the pieces they retrieve. Real Docling output contains noise (page furniture, running headers, register diagrams) and tables split across pages that must be cleaned and re-joined before embedding.

## 2. Done when
- [ ] AC1:
  - `chunk_document()` / `chunk_file()` / CLI produce chunks in reading order from the `body` tree.
  - Each chunk has: `chunk_id`, `doc_id`, `vendor`, `part`, `doc_type`, `revision`, `page_start`, `page_end`, `section_path`, `chunk_type` (`text` | `table` | `register`), `text`, `embed_text` (breadcrumb line + text), `n_tokens`, `oversize`, `table_id`, `register_name`, `register_address`, `source_sha256`, `parser_version`.
  - `chunk_id`s are unique and stable: same input and settings give byte-identical JSONL.
- [ ] AC2: **Noise removed.** Excluded:
  - page headers and footers (furniture layer)
  - running headers repeated as body text on 3 or more pages (e.g. NXP `Chapter 34: …USARTs`, `UM11126`). **(amendment 2, V1-2):** a candidate counts as a running header only if, on every page where it appears, it sits at the **top or bottom edge of that page by position** (`prov.bbox`) **(amendment 3, CR-3):** nothing above it, or nothing below it, is anything other than another running-header candidate. Stacked header lines (e.g. `UM11126` above `Chapter 34: …`) therefore all count. **(amendment 4, V2-2):** an item whose own position, or the position of the items it would be compared with on that page, is unknown (no `bbox`) is **never** treated as being at the page edge, so it's kept. **(amendment 5, V3-2):** a bbox with any non-finite coordinate (NaN, ±inf) counts as unknown. It must never be inside a register block or a list group. The number removed is reported as `stats['dropped_running_headers']`; real repeated body text (`(R/W)`, `0: Not add`, repeated steps) is kept.
  - continuation markers (`Continued on the next page...`, `Continued from the previous page...`, `…continued`, `- cont'd from previous page`)
  - captionless pictures (logos)
  - text that belongs to pictures (register bit diagrams)
  - ESP32-S3 bit-grid tables inside a register block **(amendment 1, CR-1c; tightened by amendment 2, V1-3):** a table whose row 0 is all bit positions 0–63 in **non-increasing order** across the columns (a cell may hold several, e.g. `29 28`), and whose last row holds reset values (digits) and/or `Reset`. That holds whatever its column-header flags, and even with a picture between it and the register heading. Any other numeric table inside a register block is kept.
  - **(amendment 1, CR-1b)** ESP noise strings anywhere in body text or table children: `Cont'd on next page`, `Submit Documentation Feedback`, `Espressif Systems`, `ESP32-S3 TRM (Version …)`. They're removed from inside merged text too, not only as whole items.
  - **Exemption (amendment 1, CR-1a):** register headings (`Register N.M. NAME (ADDR)`) and table/figure captions are **never** treated as running headers, however many pages repeat them
- [ ] AC3: **Sections.**
  - The section path is rebuilt from heading numbers (`34.6.1` → level 3), because Docling marks every heading as level 1. Missing ancestors are omitted.
  - **(amendment 2, V1-1) Page position wins over reading order for register content.** An item whose `prov` spans several pages is split into per-page fragments using `prov[].charspan`. **(amendment 4, V2-3):** charspans must be in range, non-overlapping and in page order, with each page appearing at most once. Anything else raises `ChunkError` (no duplicated or guessed text). **(amendment 5, O-1):** consecutive `prov` entries on the **same page** (e.g. pages `[p, p, p+1]`, as real Docling writes) are valid when their charspans are in text order and don't overlap. They form one fragment for that page, positioned by the union of their bboxes. A page that reappears **after a different page** (`[p, p+1, p]`) is still an error. A fragment on page P that lies **below** (by `prov.bbox`) a register heading on page P belongs to the **last such register heading above it**, even if Docling's reading order put the item before that heading. Page furniture inside such fragments is removed as in AC2.
  - `Register N.M. NAME (ADDR)` headings open a register **whatever their label (amendment 1, CR-1d):** `section_header`, `caption`, `text`, or a picture's caption. A register heading that only repeats the open register's heading (a continuation page) doesn't open a new one.
  - `Table N.` captions mislabelled as headings are treated as captions.
  - Text never crosses a section boundary.
- [ ] AC4: **Tables.**
  - A table continued on the next page is merged into one logical table when **(amendment 1, CR-1e)** either its caption is a continuation of the previous table's caption, or it has **no caption of its own**, the same header and no heading in between. A table with its own new (non-continuation) caption is never merged.
  - It's then split into row groups that fit `max_tokens`, never splitting a row, with the caption (without "continued") and the header row repeated in every piece.
  - NXP register tables (`…register (CFG, offset 0x000)`) get `register_name` / `register_address`.
  - **Registers (ESP32-S3):** one `register` chunk per register heading, made of the heading plus its field-description list, merged across pages. It's split with the heading repeated if over budget.
- [ ] AC6 **(amendment 2): Tables and registers are written as lists, one self-contained line per row or field.** It's code-only reformatting: every value is the PDF's own text, nothing is generated.
  - **Generic table:** the caption line (continuation suffix removed), then one line per row: `- <Header1>: <value1>; <Header2>: <value2>; …`.
    - Empty cells are omitted.
    - When a **real Docling merged cell** (`col_span` > 1) repeats its value in adjacent columns of a row, it's written once **(amendment 3)**. Equal values in separate, unmerged cells are all kept.
  - **Register table:** a table whose header has a bit column (`Bit`/`Bits`) and a name column (`Symbol`/`Name`), matched case-insensitively.
    - Rows are grouped by field (same bit + symbol, merged cells resolved). Each field becomes one line: `- Bit <b>, <SYMBOL> (reset <r>): <description>.`, using `Bits` when `<b>` contains `:`.
    - Value rows are appended to their field's line as ` Value <v>: <text>.`, in source order.
    - Reserved rows: `- Bit <b>: Reserved. <rest of description>`, **plus any non-empty, non-`-` Value or Reset cells (amendment 4, V2-1):** ` Value <v>: <text>.` and ` (reset <r>)`.
    - A field whose rows carry **different** reset values lists them all, in source order: `(reset <r1>, <r2>)`. No cell value is ever dropped.
    - **(amendment 5, V3-1)** In register tables too, a **real Docling merged cell** (`col_span` > 1) is read once, in its first column. The columns it covers are not read again, so merged text never appears as a value or reset.
  - **ESP register field list:** **(amendment 3)** a Docling item that holds several fields (e.g. 16 `UART_*_INT_CLR` fields in one p953–954 item) is split into **one line per field**, at each field-name boundary. One line per field, `- <FIELD_NAME> (<ACCESS>): <description>`. The access comes from the trailing `(R/W)`/`(RO)`/`(WO)`/`(WT)`/… of the source item; if there's none, it's `- <FIELD_NAME>: <description>`.
  - **Splitting:** when a list is split to fit `max_tokens`, every piece repeats the caption (tables) or the register heading line (registers). A field line is never split.
  - Every source cell value and every field name appears in the output (nothing lost); `text` holds the list and `embed_text` = breadcrumb + list.
- [ ] AC5: **Token budget.**
  - Every chunk's `n_tokens` = `count_tokens(embed_text)` ≤ `max_tokens`. The one exception is a single row or paragraph that alone exceeds it: that's emitted alone with `oversize: true` and counted in the report.
  - Text chunks are packed toward `target_tokens` at paragraph boundaries; an over-long paragraph is split at sentence boundaries.
  - Arguments are validated per **L1**.
  - On the laptop, with the real `BAAI/bge-small-en-v1.5` tokenizer, both sample files produce no chunk over 512 tokens.

## 3. Findings
- **Lessons applied:** **L1** (`ingest/` public functions): `chunk_document`, `chunk_file`, `section_level` and `load_token_counter` validate argument types exactly:
  - `max_tokens` / `target_tokens` are exact `int`, not `bool`/`float`/`str`, with `1 ≤ target ≤ max`
  - `count_tokens` must be callable
  - `wrapper` must be a `dict`
  - paths must be `Path`/`str`
  - Nothing is coerced. §7 plans a type-class test per public argument.
- **Files read:**
  - `ingest/parse.py`: the wrapper format (`source`, `page_range`, `parser`, `summary`, `document`); `ROOT`
  - `data/sources.yaml`
  - `.gitignore`: `data/parsed/` ignored; `data/chunks/` not yet
  - `pyproject.toml`: markers; `addopts = "-m 'not integration'"`
  - `requirements-runtime.txt`: `fastembed` present
- **Real Docling output studied.** User's laptop, Docling 2.154.0; samples `data/parsed/lpc55s6x-um__p630-650.json` (426 texts, 26 tables, 22 pictures) and `data/parsed/esp32s3-trm__p935-960.json` (940 texts, 11 tables, 20 pictures). Both are copied into the git-ignored `data/parsed/` here and on the laptop.
  - **Structure:** the document has `body.children` with `$ref` pointers (`#/texts/i`, `#/tables/i`, `#/pictures/i`, `#/groups/i`). Items carry `label`, `content_layer` (`body`/`furniture`), `prov[0].page_no` and `text`. Tables have `data.grid[r][c].text`, `table_cells[].column_header` and `captions[]` refs. Pictures have `children` (diagram text) and `captions`.
  - **Furniture:** 164 (NXP) and 148 (ESP) texts. `key_value_area` groups wrap footers.
  - **NXP:** the running header `Chapter 34: LPC55S6x/LPC55S2x/LPC552x USARTs` appears in the body as `caption` (p639, p640) and as `section_header` (17 pages). `UM11126` and `Table 625. USART pin description` also appear as `section_header`.
  - **NXP tables:**
    - `Table 628. USART register overview` (p639, 15×6) continues on p640 as `Table 628 … …continued` (10×6, same header `Name|Access|Offset|Description|Reset value|Section`).
    - `Table 629. USART Configuration register (CFG, offset 0x000)` is 10×5 on p640 and continues on p641 and p642 (amendment 1, CR-1f).
    - Merged cells are repeated in the grid (e.g. `0 | ENABLE` on several rows).
  - **ESP:**
    - Headings: `Register 26.9. UART_CONF0_REG (0x0020)` (`section_header`, sometimes `caption`), repeated at the top of p957, plus a `section_header` `Continued from the previous page...`.
    - Field list: `text` items `UART_PARITY_EN Set this bit … (R/W)` on p956–957, then `Continued on the next page...`.
    - Diagram: a 2×23 bit-grid table (bit positions / reset values, no header) and a picture with 88 children (bit numbers, names, reset values). Both are noise for chunks; bit positions belong to step 5.
    - `26.6.1 UART Register Summary` table (34×4, header `Name|Description|Address|Access`).
    - Page header `GoBack`. Table continuation captions `Table 26.5-1 - cont'd from previous page`.
  - **Heading numbering:** 25/44 (NXP) and 18/33 (ESP) headings are numbered (`^\d+(\.\d+)+\s`). All headings have `level: 1`.
- **Tokenizer:** `BAAI/bge-small-en-v1.5` (384-dim, 512-token limit). FastEmbed and HF tokenizer files can't be downloaded in this workspace, so the token counter is injected. Unit and sample tests use a deterministic fake counter; the real tokenizer is checked on the laptop (`integration`).
- **Commands:**
  - test: `python -m pytest`
  - focused: `python -m pytest tests/test_chunk.py tests/test_chunk_samples.py -m "not integration"`
  - regression: `python -m pytest tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py`
  - samples (workspace + laptop): `python -m pytest -m samples`
  - integration (laptop): `python -m pytest -m integration tests/test_chunk_samples.py`
  - lint: none

## 4. Design
- **Approach:** a pure-JSON module, `ingest/chunk.py`. No Docling import: it reads the step-3 wrapper as plain `dict`s. It runs in five passes, so each one can be tested separately:
  1. **Linearize:** resolve `$ref`s depth-first over `body` into a flat list of elements (kind, label, text, page, table grid / caption). It skips the furniture layer, page headers/footers and picture children (keeping only picture captions).
  2. **Denoise:** drop running headers (the same normalized text on ≥3 distinct pages, unless it's a numbered heading), continuation markers (a configurable regex list), captionless pictures, and bit-grid tables (no column header, first row all bit numbers, directly after a register heading). Strip continuation suffixes from captions.
  3. **Structure:** walk the elements with a section stack driven by `section_level()`. Register headings open a register block that runs until the next heading of any kind (continuation repeats of the same register heading are merged). Tables are merged with their continuations.
  4. **Assemble:** text blocks are packed to `target_tokens`; tables and registers are split by row or field to stay ≤ `max_tokens`, repeating the caption, header or heading.
  5. **Emit:** `embed_text = breadcrumb + "\n" + text`, where the breadcrumb is `"<part> › <doc_type> › <section path joined by ' › '>"`. Count tokens, assign `chunk_id = f"{doc_id}-{seq:05d}"` in emission order, write JSONL atomically.
- **Alternatives:**
  - Docling's built-in `HybridChunker`: rejected. It doesn't merge cross-page continued tables, doesn't know vendor running headers, register blocks or bit-grid noise, and would add Docling to anything that imports chunking.
  - Fixed-size sliding windows: rejected, because they split table rows and mix sections.
  - Characters-per-token estimate: rejected, because it's unsafe against the hard 512-token model limit.
- **Interfaces/data changes** (`ingest/chunk.py`):
  - `CHUNKS_DIR: Path = ROOT / "data" / "chunks"`
  - `EMBED_MODEL = "BAAI/bge-small-en-v1.5"`
  - `DEFAULT_MAX_TOKENS = 512`
  - `DEFAULT_TARGET_TOKENS = 350`
  - `class ChunkError(Exception)`: malformed wrapper or document (missing keys, `schema_name` ≠ `"DoclingDocument"`, a dangling `$ref`, an element without page provenance)
  - `@dataclass(frozen=True) class Chunk`:
    - fields as in AC1, in that order
    - `section_path: tuple[str, ...]`
    - `table_id`, `register_name`, `register_address`: `str | None`
    - `oversize: bool`
    - `def to_dict(self) -> dict` (`section_path` as a list)
  - `def section_level(heading: str) -> int | None`: `"34.6.1 X"` → 3, `"26.6 Register Summary"` → 2, `"33 Foo"` → 1; non-numbered → `None`. Non-`str` → `ValueError`.
  - `def chunk_document(wrapper: dict, count_tokens: Callable[[str], int], *, max_tokens: int = DEFAULT_MAX_TOKENS, target_tokens: int = DEFAULT_TARGET_TOKENS) -> list[Chunk]`. Bad argument types/values → `ValueError` (L1); malformed document → `ChunkError`.
  - `def load_token_counter(model_name: str = EMBED_MODEL) -> Callable[[str], int]`: imports a tokenizer inside the function (`tokenizers.Tokenizer.from_pretrained(model_name)`; `tokenizers` is a fastembed dependency); counts `len(encode(text).ids)`, special tokens included.
  - `@dataclass class ChunkResult: jsonl_path: Path; stats: dict`, where `stats` keys are `chunks`, `by_type` (dict), `max_tokens_seen`, `mean_tokens`, `oversize`.
  - `def chunk_file(parsed_path: Path | str, *, out_dir: Path = CHUNKS_DIR, count_tokens: Callable[[str], int] | None = None, max_tokens: int = DEFAULT_MAX_TOKENS, target_tokens: int = DEFAULT_TARGET_TOKENS) -> ChunkResult`:
    - reads the wrapper
    - `count_tokens=None` → `load_token_counter()`
    - writes `<out_dir>/<parsed stem>.jsonl` atomically
    - missing file → `ChunkError`
  - `def main(argv: list[str] | None = None) -> int`:
    - `--parsed PATH` (repeatable) or `--all` (every `*.json` in `data/parsed/`); one is required
    - `--max-tokens N` / `--target-tokens N` are optional
    - prints `<stem> chunks=N text=a table=b register=c max_tokens=M mean=X oversize=K -> <path>`
    - returns 0 on success, 1 on `ChunkError`/`ValueError` (message on stderr), 2 on argparse errors
- **complex:** yes (tree linearization, denoising heuristics, cross-page merging, budgeted splitting; several interacting passes)

## 5. Scope
| File | Change | Owner | Reason |
|---|---|---|---|
| `ingest/chunk.py` | add | Coder | the chunker |
| `.gitignore` | modify | Coder | ignore `data/chunks/` (re-creatable) |
| `README.md` | modify | Coder | "Chunking" section |
| `tests/test_chunk.py` | add | Tester | unit tests on synthetic Docling-shaped documents (no vendor text) |
| `tests/test_chunk_samples.py` | add | Tester | real-sample checks (`samples` marker, fake counter) + real-tokenizer check (`integration`, laptop) |
| `pyproject.toml` | modify | Tester | register the `samples` marker; `addopts = "-m 'not integration and not samples'"` |

**Out of scope:**
- embeddings and Qdrant (step 6)
- register bit positions and `registers.json` (step 5)
- figure image captioning
- parsing changes
- chunking full documents (run by the user after acceptance)
- committing any parsed or vendor text as fixtures

## 6. Implementation steps (Coder — skipped by Tester during Red)
1. Constants, `ChunkError`, `Chunk`, `section_level` with L1 validation → verify `python -m pytest tests/test_chunk.py -k "level or chunk_dataclass or validate"`
2. Linearize (`$ref` resolution, furniture and picture-children skipping, page provenance) → verify `-k linear`
3. Denoise (running headers ≥3 pages, continuation markers, captionless pictures, bit-grid tables, caption suffix strip) → verify `-k noise`
4. Structure (section stack from numbering, register blocks with continuation merge, `Table N.` headings as captions, table continuation merge) → verify `-k "section or register or continued"`
5. Assemble and emit (text packing, sentence split, table row groups with repeated caption/header, register split, breadcrumb, token counts, `oversize`, ids) → verify `-k "pack or split or budget or emit"`
6. `chunk_file` (atomic JSONL, stats), `load_token_counter`, `main` CLI → verify `-k "file or cli or counter"`
7. `.gitignore`, README → verify `python -m pytest -m samples` and the default `python -m pytest`

## 7. Test plan (Tester)
| ID | AC | Level | Asserts | Expected red reason |
|---|---|---|---|---|
| T1 | AC1 | unit | chunk fields/types per AC1; `to_dict` JSON-serializable; ids unique, `f"{doc_id}-{seq:05d}"` | ImportError |
| T2 | AC1 | unit | determinism: two runs → identical JSONL bytes | ImportError |
| T3 | AC2 | unit | furniture, page headers/footers, picture children, captionless pictures excluded | ImportError |
| T4 | AC2 | unit | running header on ≥3 pages dropped (any label); a numbered heading repeated on 3 pages is kept; text on only 2 pages is kept | ImportError |
| T5 | AC2 | unit | continuation markers dropped; caption suffixes `…continued` / `- cont'd from previous page` stripped | ImportError |
| T6 | AC3 | unit | `section_level` cases; the section path is built from numbering (34 → 34.6 → 34.6.1; missing ancestors omitted); a text chunk never spans two sections | ImportError |
| T7 | AC3 | unit | a `Table N.` heading is treated as a caption, not a section | ImportError |
| T8 | AC4 | unit | a continued table across 2 pages is merged: one `table_id`, pages 1–2, rows in order, caption without the suffix | ImportError |
| T9 | AC4 | unit | table split: no row split, header and caption repeated in every piece, every piece ≤ max | ImportError |
| T10 | AC4 | unit | NXP-style caption `(CFG, offset 0x000)` → `register_name="CFG"`, `register_address="0x000"` | ImportError |
| T11 | AC4 | unit | register block: heading + field list across pages, continuation heading merged, bit-grid table and diagram text excluded, `register_name`/`address` from the heading, split with the heading repeated | ImportError |
| T12 | AC5 | unit | text packing toward target; an over-long paragraph split by sentences; a single over-max row → `oversize=True` alone; `n_tokens == count_tokens(embed_text)`; `embed_text` starts with the breadcrumb | ImportError |
| T13 | AC5/L1 | unit | type-class rejection for every public argument (`max_tokens`/`target_tokens` bool/float/str/0/negative/target>max, non-callable counter, non-dict wrapper, non-str heading, bad path type) → `ValueError`; malformed wrapper/document → `ChunkError` | ImportError |
| T14 | AC1 | unit | `chunk_file` writes JSONL atomically to `out_dir` (one JSON object per line, stats correct); missing file → `ChunkError`; `main` exit codes 0/1/2 and the report line | ImportError |
| S1 | AC4 | samples | NXP Table 628 merged p639–640: header repeated in every piece, rows include `FIFOINTENSET`; no caption contains "continued" | ImportError |
| S2 | AC4 | samples | NXP Table 629 merged p640–641, `register_name="CFG"`, `register_address="0x000"`, rows `ENABLE` and `PARITYSEL` present | ImportError |
| S3 | AC2 | samples | no chunk text contains "subject to legal disclaimers", "© NXP B.V.", "of 1189", "GoBack", "Continued on the next page", "Continued from the previous page" | ImportError |
| S4 | AC2/AC3 | samples | no section path element starts with "Chapter 34:" or equals "UM11126"; the CFG text chunk's path ends with "34.6.1 USART configuration register" preceded by "34.6 Register description" | ImportError |
| S5 | AC4 | samples | ESP `UART_CONF0_REG` register chunk(s): address `0x0020`, pages 956–957, contain `UART_PARITY_EN` and `UART_AUTOBAUD_EN`, each field name appears exactly once across the register's chunks | ImportError |
| S6 | AC2/AC4 | samples | ESP `26.6.1 UART Register Summary` table chunks: path `…26.6 Register Summary › 26.6.1 UART Register Summary`, header `Name/Description/Address/Access` repeated, a row with `UART_FIFO_REG`, `0x0000`, `RO`; no table chunk is the p956 bit grid | ImportError |
| S7 | AC1 | samples | both samples: pages within `page_range`, metadata equals the wrapper `source`, ids unique, deterministic | ImportError |
| T15 | AC2/AC3 | unit | (CR-1a) a register heading repeated on 4 pages is kept: its fields stay in that register, not the previous one; a table caption repeated on ≥3 pages is not dropped | assertion (amendment 1) |
| T16 | AC2 | unit | (CR-1b) `Cont'd on next page`, `Submit Documentation Feedback`, `Espressif Systems`, `ESP32-S3 TRM (Version 1.8)` removed as whole items, as table children, and when merged into a field description | assertion |
| T17 | AC2 | unit | (CR-1c) a bit grid with column-header flags and a picture between it and the register heading is dropped; a normal table inside a register block with a real header is kept | assertion |
| T18 | AC3 | unit | (CR-1d) register headings as `caption`, `text` and picture caption each open a register; a repeated heading of the open register on the next page doesn't open a new one | assertion |
| T19 | AC4 | unit | (CR-1e) the next table with its own new caption and the same header is NOT merged; a captionless same-header table on the next page IS merged; a continuation caption IS merged | assertion |
| S8x | AC2–AC4 | samples | (CR-1b/c/d) ESP p958 `UART_FLOW_CONF_REG` bit grid not emitted; `UART_CLKDIV_REG` (p955) is its own register chunk; no chunk contains `Submit Documentation Feedback` or `Cont'd on next page`; NXP Table 629 spans p640–642 | assertion |
| T20 | AC3/AC4 | unit | (V1-1) a multi-page item whose p2 fragment lies below a p2 register heading but comes before it in reading order: the p2 fragment goes to the p2 register and the p1 fragment to the p1 register; furniture inside the fragment is removed | assertion (amendment 2) |
| T21 | AC2 | unit | (V1-2) repeated body text on ≥3 pages that isn't first or last on its pages is kept; a first/last-on-page repeat is dropped; a repeat inside a register block or list is kept; `stats['dropped_running_headers']` is correct | assertion |
| T22 | AC2 | unit | (V1-3) a numeric data table inside a register block (not descending bit positions) is kept; a true bit grid (descending + reset row) is dropped | assertion |
| T23 | AC6 | unit | generic table → list lines `Header: value; …`, empty cells omitted, merged duplicates once, every cell value present, caption on top of every piece | assertion |
| T24 | AC6 | unit | register table → one line per field with bits, symbol, reset, description and grouped `Value v:` options in source order; `Bit` vs `Bits`; reserved rows; a split repeats the caption and never splits a field line | assertion |
| T25 | AC6 | unit | ESP field list → `- NAME (ACCESS): description`, no access → `- NAME: description`, the register heading is repeated on split pieces | assertion |
| S9 | AC2–AC6 | samples | ESP: all 20 `UART_INT_CLR_REG` fields are in the `UART_INT_CLR_REG` chunk(s) (address 0x0010) and none in `UART_INT_ENA_REG`; NXP CFG chunk contains `- Bit 0, ENABLE (reset 0): USART Enable.` and a `Bits 3:2, DATALEN` line with its `Value 0x0` option; ESP `UART_CONF0_REG` contains `- UART_PARITY_EN (R/W): Set this bit to enable UART parity check.`; no table chunk text contains a `|` grid row | assertion |
| L1 | AC5 | integration (laptop) | real `load_token_counter()`: both samples → all `n_tokens ≤ 512`, `n_tokens` equals the real count, report printed | ImportError on Base |
- **Full suite:** `python -m pytest` (excludes `samples` and `integration`)
- **Samples:** `python -m pytest -m samples` (runs here and on the laptop)
- **Focused regression set:** `python -m pytest tests/test_chunk.py tests/test_parse.py tests/test_parse_regressions.py tests/test_download.py tests/test_smoke.py`

## 8. Constraints
- [ ] no secrets
- [ ] no new dependency (`tokenizers` comes with `fastembed`, already in `requirements-runtime.txt`; imported inside `load_token_counter` only)
- [ ] no vendor text in committed tests or fixtures (synthetic documents only; samples are read from git-ignored `data/parsed/`)
- [ ] no Docling import in `ingest/chunk.py`
- [ ] fail loudly: no bare `except`, no partial JSONL on error, explicit `oversize` flag instead of silent truncation

## 9. Risks & open questions
- **Risks:**
  - Running-header detection could drop real repeated text. Mitigation: the ≥3-pages rule excludes numbered headings and is tested on both samples; parameters are exposed as constants.
  - Other chapters may have patterns not seen in these 46 sample pages. Mitigation: after acceptance, chunk the full documents and review the report (`oversize`, `by_type`) before step 6.
  - The real tokenizer is only on the laptop. Mitigation: L1 integration test; `n_tokens` is computed from the same tokenizer that embedding will use.
- **Open questions:**
  1. Budget defaults: target 350 / max 512 tokens. OK? (Recommended: yes.)
  2. Breadcrumb format `LPC55S69 › reference_manual › 34.6 Register description › 34.6.1 …`. OK?

## 10. Amendments
- **Amendment 5 (Verify attempt 3 findings; fix-round limit reached; user decision 2026-12-14: one extra fix round):**
  - V3-1 (AC6): register tables respect real merged cells.
  - V3-2 (AC2): non-finite bboxes count as unknown.
  - O-1 (AC3): consecutive same-page `prov` entries are valid and form one fragment; a page reappearing after another page is still an error.
  - Locked test A3 `duplicate-page-adjacent` must change to the new rule (Tester, `--replace`, logged).
- **Amendment 4 (Verify attempt 2 findings, user decision 2026-12-04: fix all three now, fix round 2 of 2):**
  - V2-1 (AC6): reserved rows keep their Value/Reset cells; fields list every distinct reset value.
  - V2-2 (AC2): items with unknown position are never edge candidates.
  - V2-3 (AC3): invalid charspans raise `ChunkError`.
  - V2-4 (nit, mixed coordinate origins on one page) is out of scope and listed as a known limit.
- **Amendment 3 (CR-3, user decision 2026-12-04: yes):**
  - AC2: the running-header edge test uses page position (bbox) and allows stacked header lines.
  - AC6: multi-field ESP items are split into one line per field; "merged cell written once" applies only to real `col_span` > 1 cells.
  - No locked test changes; the plan lock is refreshed.
- **Amendment 2 (CR-2 + user's serialization idea, user decision 2026-12-04: fix all three and write tables as lists):**
  - V1-1: page position (bbox and charspan) assigns multi-page fragments to the register heading above them (AC3).
  - V1-2: running headers must be first or last on each of their pages, never inside register or list blocks, and are counted in the stats (AC2).
  - V1-3: bit grid = non-increasing bit positions plus a reset row (AC2).
  - New AC6: tables, register tables and ESP field lists are serialized as one self-contained line per row or field.
  - §7: T20–T25 and S9 added. Existing tests that assert the Markdown table format must be updated by the Tester (`--replace`, logged).
  - Resume at phase 2, then 3.
- **Amendment 1 (CR-1, user decision 2026-12-04: fix all five now):** AC2 gains the bit-grid definition (c), the ESP noise strings (b) and the register-heading/caption exemption from the running-header rule (a). AC3: register headings open a register whatever their label, including picture captions (d). AC4: refined merge rule (e). §3: Table 629 spans p640–642 (f). §7: T15–T19 and S8x added. Resume at phase 2 (Tester adds tests and re-locks with `--replace`), then phase 3.
