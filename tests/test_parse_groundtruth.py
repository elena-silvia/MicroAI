"""Step 3 ground-truth suite (AC5): REAL Docling on real pages of both chips.

Laptop only (needs Docling models and the PDFs in data/raw/):
    python -m pytest -m integration tests/test_parse_groundtruth.py

Excluded from the default run (pyproject addopts). Its pass count is REPORTED, not required:
it measures Docling quality and decides the fallback work in a later task.
Page numbers are PDF page indices (1-based), from plan §3 / §7.
Each page range is parsed once per module; outputs go to a tmp dir, never data/parsed/.
`ingest.parse` is imported inside fixtures (Appendix B), so this file collects without it.
"""

from __future__ import annotations

import json
import re

import pytest

pytestmark = pytest.mark.integration

MINUS = str.maketrans({"–": "-", "−": "-", "‐": "-", "‑": "-"})


def norm(text: str) -> str:
    """Lowercase, unify minus/dash signs, drop markdown escapes, collapse whitespace."""
    return re.sub(r"\s+", " ", str(text).translate(MINUS).replace("\\", "")).strip().lower()


class Parsed:
    def __init__(self, data: dict, markdown: str):
        from docling_core.types.doc import DoclingDocument
        self.data = data
        self.markdown = markdown
        self.doc = DoclingDocument.model_validate(data["document"])

    def rows(self):
        """Every table row (header row included) as a list of normalised cell strings."""
        for table in self.doc.tables:
            df = table.export_to_dataframe(doc=self.doc)
            yield [norm(c) for c in df.columns]
            for row in df.itertuples(index=False):
                yield [norm(c) for c in row]

    def text(self) -> str:
        """All text items plus all table cells, normalised (independent of Markdown escaping)."""
        parts = [t.text for t in self.doc.texts]
        parts += [" ".join(r) for r in self.rows()]
        return norm(" ".join(parts))


@pytest.fixture(scope="module")
def parsed(tmp_path_factory):
    """parsed(doc_id, first, last) -> Parsed; each (doc_id, range) converted once per module."""
    out_dir = tmp_path_factory.mktemp("parsed")
    cache: dict[tuple[str, int, int], Parsed] = {}
    converters: list = []  # one real converter per module, built on first use

    def get(doc_id: str, first: int, last: int) -> Parsed:
        from ingest import parse  # imported at call time: a missing module fails the test, not the fixture

        if not converters:
            converters.append(parse.build_converter())
        key = (doc_id, first, last)
        if key not in cache:
            result = parse.parse_document(doc_id, (first, last), out_dir=out_dir, converter=converters[0])
            cache[key] = Parsed(json.loads(result.json_path.read_text(encoding="utf-8")),
                                result.md_path.read_text(encoding="utf-8"))
        return cache[key]

    return get


def _row(p: Parsed, predicate) -> list[str] | None:
    return next((r for r in p.rows() if predicate(r)), None)


def _has_cell(row, value: str) -> bool:
    return any(c == value for c in row)


def _contains(row, needle: str) -> bool:
    return any(needle in c for c in row)


def test_g1_nxp_um_p640_cfg_table_rows(parsed):
    """G1 / AC5: NXP UM p640 'Table 629 USART CFG' rows '0 ENABLE' and '3:2 DATALEN' survive as table rows."""
    p = parsed("lpc55s6x-um", 640, 640)
    assert _row(p, lambda r: _has_cell(r, "0") and _contains(r, "enable")), "row '0 | ENABLE' not found in any table"
    assert _row(p, lambda r: _has_cell(r, "3:2") and _contains(r, "datalen")), "row '3:2 | DATALEN' not found in any table"


def test_g2_nxp_um_p640_overview_continued(parsed):
    """G2 / AC5: NXP UM p640 'Table 628 ... continued' overview row FIFOSIZE ... 0xE48."""
    p = parsed("lpc55s6x-um", 640, 640)
    assert _row(p, lambda r: _contains(r, "fifosize") and _contains(r, "0xe48")), "row 'FIFOSIZE ... 0xE48' not found"


def test_g3_nxp_um_p640_heading(parsed):
    """G3 / AC5: heading '34.6.1 USART configuration register' detected as a section heading on p640."""
    p = parsed("lpc55s6x-um", 640, 640)
    headings = [(norm(h["text"]), h["page"]) for h in p.data["summary"]["headings"]]
    assert any("34.6.1" in t and "usart configuration register" in t and page == 640 for t, page in headings), headings


def test_g4_nxp_um_p640_footer_not_in_markdown(parsed):
    """G4 / AC5: the legal-disclaimer page footer is not in the Markdown (page furniture removed)."""
    p = parsed("lpc55s6x-um", 640, 640)
    md = norm(p.markdown)
    assert "usart" in md, "Markdown is empty or lost the page body"
    assert "all information provided in this document is subject to legal disclaimers" not in md


def test_g5_esp_trm_p944_register_summary_row(parsed):
    """G5 / AC5: ESP TRM p944 register summary row UART_FIFO_REG | FIFO data register | 0x0000 | RO."""
    p = parsed("esp32s3-trm", 944, 944)
    row = _row(p, lambda r: _contains(r, "uart_fifo_reg"))
    assert row, "no table row with UART_FIFO_REG"
    assert _contains(row, "0x0000"), row
    assert _has_cell(row, "ro"), row


def test_g6_esp_trm_p956_register_text(parsed):
    """G6 / AC5: ESP TRM p956 text keeps 'UART_CONF0_REG (0x0020)' and the UART_PARITY_EN description."""
    text = parsed("esp32s3-trm", 956, 956).text()
    assert re.search(r"uart_conf0_reg\s*\(\s*0x0020\s*\)", text), "UART_CONF0_REG (0x0020) not found"
    assert "uart_parity_en" in text
    assert "set this bit to enable uart parity check" in text


def test_g7_lpc_ds_p72_vdd_limits(parsed):
    """G7 / AC5: LPC DS p72 'Table 11 Limiting values' row VDD | Main IO supply | -0.3 | 3.96 (sign kept)."""
    p = parsed("lpc55s6x-ds", 72, 72)
    row = _row(p, lambda r: any(c.replace(" ", "") == "vdd" for c in r) and _contains(r, "3.96"))
    assert row, "no VDD row with 3.96"
    assert re.search(r"(?<![\w.])-\s*0\.3\b", " | ".join(row)), f"minimum -0.3 lost its sign: {row}"


def test_g8_lpc_ds_p10_continued_pin_table(parsed):
    """G8 / AC5: LPC DS p10 'Table 3. Pin description...continued' detected as a table on p10."""
    p = parsed("lpc55s6x-ds", 10, 10)
    tables = [t for t in p.data["summary"]["tables"] if t["page"] == 10]
    assert tables and max(t["rows"] for t in tables) >= 2 and max(t["cols"] for t in tables) >= 3, tables
    text = p.text()
    assert "pin description" in text and "continued" in text


def test_g9_esp_ds_p64_storage_temperature_sign(parsed):
    """G9 / AC5: ESP DS p64 'Table 5-1 Absolute Maximum Ratings' storage temperature min keeps its minus
    sign (-40, any of '-', '–', '−') and max 150."""
    p = parsed("esp32s3-ds", 64, 64)
    row = _row(p, lambda r: _contains(r, "storage temperature"))
    assert row, "no 'Storage temperature' table row"
    joined = " | ".join(row)
    assert re.search(r"(?<![\w.])-\s*40\b", joined), f"minimum -40 lost its sign: {row}"
    assert re.search(r"\b150\b", joined), row


def test_g10_esp_errata_p7_cache_126_row(parsed):
    """G10 / AC5: ESP errata p7 'Table 2.1 Errata summary' row CACHE-126 with its Y marks."""
    p = parsed("esp32s3-errata", 7, 7)
    row = _row(p, lambda r: _contains(r, "cache-126"))
    assert row, "no table row with CACHE-126"
    assert _has_cell(row, "y"), row
