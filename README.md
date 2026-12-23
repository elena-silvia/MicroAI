# MicroAI

An AI agent that helps engineers read microcontroller datasheets. It answers questions about the **ESP32-S3** and **NXP LPC55S69** documentation with exact, page-cited facts.

**Stack:** Google ADK + Gemini · Qdrant hybrid search · FastEmbed · Docling · Docker · Hugging Face Spaces

> Status: Phase 1, step 7. Parsing, chunking, register extraction and the Qdrant index work; a demo ADK agent answers through Gemini. The real agent over the manuals comes next. See `docs/plans/` for the full plan.

## Project layout

| Folder | What lives there |
|--------|------------------|
| `ingest/` | Offline pipeline: download, parse (Docling), chunk, extract registers, index |
| `agent/` | Retrieval, context engineering, ADK agent, guardrails |
| `web/` | FastAPI app + chat page (port 7860) |
| `eval/` | Golden question set and evaluation scripts |
| `data/raw/` | Downloaded vendor PDFs (git-ignored, never committed) |
| `data/structured/` | Extracted register tables (JSON) |
| `tests/` | Unit tests |

## Getting started

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # fill in keys later
pytest
```

`requirements-dev.txt` installs everything. The other two files are subsets of it:
- `requirements-runtime.txt`: the app image
- `requirements-ingest.txt`: laptop-only parsing, adds Docling

## Parsing

Laptop only (Docling downloads models on first use). Needs the PDFs in `data/raw/` (`python -m ingest.download`).

```bash
python -m ingest.parse --doc lpc55s6x-um --pages 640-640   # one page range
python -m ingest.parse --doc esp32s3-ds                    # whole document
python -m ingest.parse --all                               # every ready document
```

Outputs go to `data/parsed/` (git-ignored): `<id>[__pA-B].json` (source metadata, parser settings, summary of tables and headings, full Docling document) and `<id>[__pA-B].md`. A PDF is parsed only if its sha256 matches `data/sources.yaml`.

Ground-truth quality checks on real pages (needs models, excluded from the default run):

```bash
python -m pytest -m integration tests/test_parse_groundtruth.py
```

## Chunking

Turns parsed documents into search chunks. Pure JSON (no Docling needed), but token counts use the embedding model's tokenizer (`BAAI/bge-small-en-v1.5`, from `tokenizers`, installed with `fastembed`; downloaded on first use).

```bash
python -m ingest.chunk --parsed data/parsed/lpc55s6x-um__p630-650.json   # one file (repeatable)
python -m ingest.chunk --all                                             # every data/parsed/*.json
python -m ingest.chunk --all --max-tokens 512 --target-tokens 350       # the defaults
```

Outputs go to `data/chunks/<stem>.jsonl` (git-ignored), one chunk per line:
- `chunk_type`: `text` (paragraphs packed toward `--target-tokens`), `table` (tables continued on the next page are merged) or `register` (one ESP-style register heading plus its field list, merged across pages; a field on a page below a register heading belongs to that register even when Docling's reading order puts it earlier)
- tables and registers are written as lists, one self-contained line per row or field (the PDF's own text, reformatted only); a split piece repeats the caption or register heading on its first line and never splits a line:
  - generic table: `- <Header>: <value>; <Header>: <value>` (empty cells omitted, a merged cell written once)
  - register table (header has `Bit`/`Bits` and `Symbol`/`Name`): `- Bit <b>, <SYMBOL> (reset <r>): <description>. Value <v>: <text>.` (`Bits` for ranges), reserved bits `- Bit <b>: Reserved. ...`
  - ESP register fields: `- <FIELD_NAME> (<ACCESS>): <description>`, one line per field even when Docling merged several fields into one item
- metadata for filters and citations: `doc_id`, `vendor`, `part`, `doc_type`, `revision`, `page_start`/`page_end`, `section_path` (rebuilt from heading numbers), `table_id`, `register_name`/`register_address`, `source_sha256`, `parser_version`
- `embed_text` = breadcrumb (`<part> › <doc_type> › <section path>`) + newline + `text`; `n_tokens` counts `embed_text`

Noise is removed before chunking: page headers/footers, running headers, continuation markers, vendor boilerplate, captionless pictures, diagram text and register bit-grid tables (bit positions 0–63 in descending order over a reset-value row). A running header is the same text on 3+ pages that sits at the top or bottom edge of every one of those pages, is not inside a register block or list, and is not a numbered heading, register heading or table/figure caption. `chunk_file` reports how many were dropped in `stats['dropped_running_headers']`.

Every chunk has `n_tokens <= --max-tokens`, except a single row, sentence or field that alone is bigger: it is emitted alone with `oversize: true` and counted in the report line (`... oversize=K -> <path>`). Check that count before indexing.

Sample checks on the git-ignored parsed samples, and the real-tokenizer check (needs the tokenizer download):

```bash
python -m pytest -m samples
python -m pytest -m integration tests/test_chunk_samples.py
```

## Registers

Exact register data comes from the vendors' CMSIS-SVD files (registered in `data/sources.yaml` as `doc_type: svd`, kept in git-ignored `data/raw/`, checksum-verified before parsing): ESP32-S3 `esp32s3.svd` (Espressif `svd` repo, version 21, Apache-2.0) and LPC55S69 `LPC55S69_cm33_core0.xml` (NXP LPC55S69_DFP CMSIS pack, BSD-3-Clause; download the pack manually and extract the core0 file). The PDF chunks (step above) add page citations and a cross-check.

`python -m ingest.download` does not fetch the SVDs (their URLs are not PDFs); download them once by hand (PowerShell, from the repo root), then verify:

```powershell
# ESP32-S3: commit-pinned raw file from the Espressif svd repo
Invoke-WebRequest -Uri https://raw.githubusercontent.com/espressif/svd/be20aa12560889d6125d144cdb48cf615ac17628/svd/esp32s3.svd -OutFile data\raw\esp32s3.svd
# LPC55S69: download the NXP LPC55S69_DFP pack from https://www.keil.arm.com/packs/lpc55s69_dfp-nxp,
# rename the .pack file to .zip, extract it, and copy LPC55S69_cm33_core0.xml to data\raw\
python -m ingest.download --verify
```

```bash
python -m ingest.registers --part ESP32-S3                       # chunks: data/chunks/*.jsonl of that part
python -m ingest.registers --all --chunks data/chunks/a.jsonl data/chunks/b.jsonl
```

Outputs go to `data/structured/<part>/`:
- `registers.json`: `source` (SVD id, sha256, SVD version), `counts`, and every peripheral (`name`, `group`, `base_address`, `derived_from`, `description`, `registers`). A derived peripheral (e.g. `USART1` from `USART0`) holds no copied registers. Each register has `name`, `offset`, `size`, `access`, `reset_value`, `reset_mask`, `description`, `alternate_group`, `fields` and `citations` (doc_id, revision, pages, chunk_id). Each field has `name`, `bit_offset`, `bit_width`, `bits` (`"5:4"` or `"0"`), `access`, `reset` (its bits of the register reset; `null` outside the reset mask), `description`, `enums` and `modified_write_values`. Register-level numbers are `"0x…"` strings; bit positions, field resets and enum values are integers. Arrays are expanded (`KEY[%s]` → `KEY0…`); registers inside clusters are named `<CLUSTER><i>_<REG>` (e.g. `CHANNEL0_CFG`).
- `crosscheck.json`: `counts` and one entry per SVD register with `status` `match`, `mismatch` (with `differences`: offset, missing/extra fields, NXP bits and per-field resets, ESP access codes), or `svd_only`; PDF register chunks with no SVD register are listed under `pdf_only`, those that fit several registers under `ambiguous` (never picked). Unknown ESP access codes are listed as `unmapped`, never counted as a mismatch.

The report line per part: `<part>: peripherals=N registers=N fields=N match=a mismatch=b svd_only=c pdf_only=d ambiguous=e`. Exit codes: 0 ok, 1 SVD/checksum/input error, 2 usage. Unsupported SVD shapes (e.g. `derivedFrom` on registers, `bitRange`) fail loudly instead of being guessed. `ingest.registers.lookup(registers, "USART1", "CFG")` resolves derived peripherals and returns the register with its absolute `address`.

Real-file checks (needs both SVDs in `data/raw/` and the parsed samples in `data/parsed/`):

```bash
python -m pytest -m samples tests/test_registers_samples.py
```

## Qdrant index

Needs the chunk files in `data/chunks/`. The local server runs in Docker; the embedding models are downloaded on first use.

```bash
docker compose up -d qdrant
python -m ingest.index --target local                          # index (--recreate rebuilds the collection)
python -m ingest.index --target local --check                  # point count and vector config
python -m ingest.index --target local --search "UART baud rate" --part LPC55S69
```

`local` uses `QDRANT_URL` (default `http://127.0.0.1:6333`). `--target cloud` uses `QDRANT_CLOUD_URL` and `QDRANT_CLOUD_API_KEY` from `.env`.

## Hello agent

A minimal Google ADK agent with one tool, used to check the Gemini setup. It does not search the manuals yet.

```bash
python -m agent.hello "Which chips do you support?"
```

It prints the answer, the tools used and the model. It reads `.env` from the current folder (variables that are already set win):

| Setting | Meaning |
|---------|---------|
| `GEMINI_API_KEY` | Required. A free key from Google AI Studio. |
| `GEMINI_MODEL` | Optional. Default `gemini-3.5-flash-lite`. `gemini-3.8-flash` can be set, but it is often overloaded on the free tier. |

On the free tier, Google uses the data you send to Gemini (questions and answers) to improve its products. Do not send anything private.

The real-model test (laptop, needs the key): `python -m pytest -q -m gemini`.
