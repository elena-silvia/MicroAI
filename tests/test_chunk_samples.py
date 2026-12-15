"""Step 4 real-sample tests (plan docs/plans/2026-12-04-chunking, S1-S8 and L1).

They read the git-ignored step-3 outputs in data/parsed/ (never committed; present in the workspace and on the
laptop):
  - data/parsed/lpc55s6x-um__p630-650.json  (NXP UM11126, USART chapter)
  - data/parsed/esp32s3-trm__p935-960.json  (ESP32-S3 TRM, UART chapter)
Ground truth was checked by the Tester against these files (see test-report.md §Attack matrix / samples).

`samples` tests use the deterministic FAKE counter `fake_count(text) = len(text.split())` with a small budget
(max 150 / target 100) so splitting really happens. Run: `python -m pytest -m samples`.
`integration` test L1 uses the REAL tokenizer (laptop only). Run: `python -m pytest -m integration tests/test_chunk_samples.py`.
A missing sample file FAILS loudly (no skip). `ingest.chunk` is imported inside fixtures/tests (Appendix B).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NXP = ROOT / "data" / "parsed" / "lpc55s6x-um__p630-650.json"
ESP = ROOT / "data" / "parsed" / "esp32s3-trm__p935-960.json"
MAX, TARGET = 150, 100
SEP = " › "


def fake_count(text: str) -> int:
    """Deterministic fake token counter: whitespace word count."""
    return len(text.split())


def _load(path: Path) -> dict:
    if not path.is_file():
        pytest.fail(f"sample file missing: {path} (create it with python -m ingest.parse, step 3)")
    return json.loads(path.read_text(encoding="utf-8"))


_CACHE: dict = {}


def _chunks(path: Path):
    if path not in _CACHE:
        from ingest import chunk  # inside: new module on Base (Appendix B)
        _CACHE[path] = chunk.chunk_document(_load(path), fake_count, max_tokens=MAX, target_tokens=TARGET)
    return _CACHE[path]


def _by_table(chunks, table_id):
    return [c for c in chunks if c.chunk_type == "table" and c.table_id == table_id]


def _one_table(chunks, needle):
    ids = {c.table_id for c in chunks if c.chunk_type == "table" and needle in c.text}
    assert len(ids) == 1, f"{needle!r} in tables {ids}"
    return _by_table(chunks, ids.pop())


def _word(token, text):
    return re.search(r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])", text) is not None


# ================================================================= NXP

@pytest.mark.samples
def test_s1_nxp_table_628_merged_header_repeated():
    """S1 / AC4: NXP Table 628 (p639 + '…continued' p640) is one table; header repeated in every piece;
    rows CFG and FIFOINTENSET present and whole; no NXP chunk contains 'continued'."""
    chunks = _chunks(NXP)
    pieces = _one_table(chunks, "Table 628. USART register overview")
    assert min(c.page_start for c in pieces) == 639 and max(c.page_end for c in pieces) == 640
    for c in pieces:
        assert c.text.count("Table 628. USART register overview") == 1
        for h in ("Name", "Access", "Offset", "Description", "Reset value", "Section"):
            assert h in c.text, h
    joined = "\n".join(c.text for c in pieces)
    assert _word("CFG", joined) and "FIFOINTENSET" in joined and "FIFOINTENCLR" in joined
    holder = next(c for c in pieces if "FIFOINTENSET" in c.text)
    assert "R/W1S" in holder.text and "0xE10" in holder.text, "FIFOINTENSET row split"
    assert joined.index("0xE10") > joined.index("0x000"), "rows out of order"
    for c in chunks:
        assert "continued" not in c.text.lower(), c.text[:80]


@pytest.mark.samples
def test_s1b_nxp_table_626_merged_across_running_header():
    """S1 / AC4+AC2: NXP Table 626 (p636, continued p637 with the running header 'UM11126' between) is one table."""
    pieces = _one_table(_chunks(NXP), "Table 626. Suggested USART pin settings")
    assert min(c.page_start for c in pieces) == 636 and max(c.page_end for c in pieces) == 637


@pytest.mark.samples
def test_s2_nxp_table_629_cfg_register_table():
    """S2 / AC4: NXP Table 629 (CFG, offset 0x000) merged p640 -> p641 -> p642 (ground truth: the table continues
    on p642 too), register_name CFG / register_address 0x000 on every piece; ENABLE, PARITYSEL, TXPOL present;
    Table 630 (CTL, 0x004) is a different table."""
    chunks = _chunks(NXP)
    pieces = _one_table(chunks, "Table 629. USART Configuration register (CFG, offset 0x000)")
    assert min(c.page_start for c in pieces) == 640 and max(c.page_end for c in pieces) == 642
    for c in pieces:
        assert (c.register_name, c.register_address) == ("CFG", "0x000")
        # amendment 2 (AC6): register-table list format replaces the grid header row
        lines = c.text.splitlines()
        assert lines[0] == "Table 629. USART Configuration register (CFG, offset 0x000)"
        assert all(line.startswith(("- Bit ", "- Bits ")) for line in lines[1:]), lines[1:3]
    joined = "\n".join(c.text for c in pieces)
    for sym in ("ENABLE", "DATALEN", "PARITYSEL", "STOPLEN", "TXPOL"):
        assert _word(sym, joined), sym
    ctl = _one_table(chunks, "Table 630. USART Control register (CTL, offset 0x004)")
    assert ctl[0].table_id != pieces[0].table_id
    assert all((c.register_name, c.register_address) == ("CTL", "0x004") for c in ctl)


@pytest.mark.samples
def test_s4_nxp_sections_without_running_headers():
    """S4 / AC2+AC3: no section path element starts with 'Chapter 34:' or equals 'UM11126'; the running header
    text is in no chunk; the CFG text chunk's path ends '34.6 Register description' > '34.6.1 USART configuration
    register'; the 'Table 625.' heading is the caption of its table, not a section."""
    chunks = _chunks(NXP)
    for c in chunks:
        for s in c.section_path:
            assert not s.startswith("Chapter 34:") and s != "UM11126" and not s.startswith("Table 625"), s
        assert "Chapter 34: LPC55S6x/LPC55S2x/LPC552x USARTs" not in c.text
    cfg = [c for c in chunks if c.chunk_type == "text" and "The CFG register contains communication" in c.text]
    assert len(cfg) == 1
    assert cfg[0].section_path[-2:] == ("34.6 Register description", "34.6.1 USART configuration register")
    pin = [c for c in chunks if c.chunk_type == "table" and "Table 625. USART pin description" in c.text]
    assert pin and all("Name used in Pin Configuration chapter" in c.text for c in pin)
    assert all(c.section_path[-1] == "34.4 Pin description" for c in pin)


# ================================================================= both

FORBIDDEN = ("subject to legal disclaimers", "© NXP B.V.", "of 1189", "GoBack",
             "Continued on the next page", "Continued from the previous page",
             # amendment 1 (CR-1b): ESP boilerplate as whole items, table children and merged into field text
             "Cont'd on next page", "Submit Documentation Feedback", "Espressif Systems", "ESP32-S3 TRM (Version")


@pytest.mark.samples
@pytest.mark.parametrize("path", [NXP, ESP], ids=["nxp", "esp"])
def test_s3_noise_strings_absent(path):
    """S3 / AC2: page furniture, continuation markers and (amendment 1) ESP boilerplate never reach chunk text or
    embed_text (incl. markers glued inside ESP field text)."""
    for c in _chunks(path):
        for bad in FORBIDDEN:
            assert bad not in c.text and bad not in c.embed_text, (bad, c.chunk_id, c.text[:80])
        assert "cont'd from previous page" not in c.text


@pytest.mark.samples
@pytest.mark.parametrize("path", [NXP, ESP], ids=["nxp", "esp"])
def test_s7_metadata_pages_ids_budget_determinism(path, tmp_path):
    """S7 / AC1+AC5: pages within page_range; metadata equals the wrapper source/parser; ids unique and
    f"{doc_id}-{seq:05d}" consecutive; n_tokens == count(embed_text) and <= max unless oversize; embed_text =
    breadcrumb + newline + text; chunk_file output is byte-identical across two runs and equals to_dict()."""
    from ingest import chunk
    w = _load(path)
    src, lo, hi = w["source"], w["page_range"][0], w["page_range"][1]
    chunks = _chunks(path)
    assert chunks
    seqs = []
    for c in chunks:
        assert lo <= c.page_start <= c.page_end <= hi
        assert (c.doc_id, c.vendor, c.part, c.doc_type, c.revision, c.source_sha256, c.parser_version) == (
            src["id"], src["vendor"], src["part"], src["doc_type"], src["revision"], src["sha256"],
            w["parser"]["version"])
        m = re.fullmatch(re.escape(src["id"]) + r"-(\d{5})", c.chunk_id)
        assert m
        seqs.append(int(m.group(1)))
        assert c.n_tokens == fake_count(c.embed_text)
        assert (c.n_tokens > MAX) if c.oversize else (c.n_tokens <= MAX)
        if c.section_path:
            assert c.embed_text == SEP.join([src["part"], src["doc_type"], *c.section_path]) + "\n" + c.text
        assert c.text.strip()
    assert seqs[0] in (0, 1) and seqs == list(range(seqs[0], seqs[0] + len(seqs)))
    r1 = chunk.chunk_file(path, out_dir=tmp_path / "a", count_tokens=fake_count, max_tokens=MAX, target_tokens=TARGET)
    r2 = chunk.chunk_file(path, out_dir=tmp_path / "b", count_tokens=fake_count, max_tokens=MAX, target_tokens=TARGET)
    b1 = Path(r1.jsonl_path).read_bytes()
    assert b1 == Path(r2.jsonl_path).read_bytes()
    assert [json.loads(x) for x in b1.decode("utf-8").splitlines()] == [c.to_dict() for c in chunks]
    assert r1.stats["chunks"] == len(chunks)


# ================================================================= ESP

CONF0_FIELDS = ["UART_PARITY", "UART_PARITY_EN", "UART_BIT_NUM", "UART_STOP_BIT_NUM", "UART_SW_RTS", "UART_SW_DTR",
                "UART_TXD_BRK", "UART_IRDA_DPLX", "UART_IRDA_TX_EN", "UART_IRDA_WCTL", "UART_IRDA_TX_INV",
                "UART_IRDA_RX_INV", "UART_LOOPBACK", "UART_TX_FLOW_EN", "UART_IRDA_EN", "UART_RXFIFO_RST",
                "UART_TXFIFO_RST", "UART_RXD_INV", "UART_CTS_INV", "UART_DSR_INV", "UART_TXD_INV", "UART_RTS_INV",
                "UART_DTR_INV", "UART_CLK_EN", "UART_ERR_WR_MASK", "UART_AUTOBAUD_EN", "UART_MEM_CLK_EN"]


@pytest.mark.samples
def test_s5_esp_uart_conf0_register():
    """S5 / AC4: UART_CONF0_REG register chunk(s): address 0x0020, pages 956-957 (heading repeated on p957 merged),
    heading in every piece, all 27 fields from the field list each exactly once (diagram picture text and the
    bit grid excluded), no field of the next register (UART_CONF1_REG)."""
    chunks = _chunks(ESP)
    reg = [c for c in chunks if c.register_name == "UART_CONF0_REG"]
    assert reg and all(c.chunk_type == "register" and c.register_address == "0x0020" for c in reg)
    assert min(c.page_start for c in reg) == 956 and max(c.page_end for c in reg) == 957
    joined = "\n".join(c.text for c in reg)
    for c in reg:
        assert "UART_CONF0_REG (0x0020)" in c.text
    counts = {f: len(re.findall(r"(?<![A-Za-z0-9_])" + re.escape(f) + r"(?![A-Za-z0-9_])", joined)) for f in CONF0_FIELDS}
    assert counts == {f: 1 for f in CONF0_FIELDS}
    assert "UART_RXFIFO_FULL_THRHD" not in joined and "(reserved)" not in joined
    # amendment 2 (AC6): ESP field-list line format
    assert "- UART_PARITY_EN (R/W): Set this bit to enable UART parity check." in joined.splitlines()
    conf1 = [c for c in chunks if c.register_name == "UART_CONF1_REG"]
    assert conf1 and all(c.register_address == "0x0024" for c in conf1)


@pytest.mark.samples
def test_s5b_esp_register_continuation_merged_one_block():
    """S5 / AC4: with a budget large enough for the whole register, the p957 repeat of the UART_CONF0_REG heading
    is merged: exactly ONE register chunk spanning pages 956-957 holding all 27 fields."""
    from ingest import chunk
    chunks = chunk.chunk_document(_load(ESP), fake_count, max_tokens=4000, target_tokens=4000)
    reg = [c for c in chunks if c.register_name == "UART_CONF0_REG"]
    assert len(reg) == 1 and (reg[0].page_start, reg[0].page_end) == (956, 957)
    assert all(_word(f, reg[0].text) for f in CONF0_FIELDS)


@pytest.mark.samples
def test_s6_esp_uart_register_summary_table():
    """S6 / AC2+AC4: '26.6.1 UART Register Summary' table (p944 + captionless same-header part p945, no heading
    between) is one table under '26.6 Register Summary' > '26.6.1 UART Register Summary', header repeated, row
    UART_FIFO_REG / FIFO data register / 0x0000 / RO whole; the UHCI summary after the 26.6.2 heading is a different
    table; no table chunk is the p956 register bit grid."""
    chunks = _chunks(ESP)
    pieces = _one_table(chunks, "UART_FIFO_REG")
    for c in pieces:
        assert c.section_path[-2:] == ("26.6 Register Summary", "26.6.1 UART Register Summary")
        for h in ("Name", "Description", "Address", "Access"):
            assert h in c.text
    assert min(c.page_start for c in pieces) == 944 and max(c.page_end for c in pieces) == 945
    holder = next(c for c in pieces if "UART_FIFO_REG" in c.text)
    assert "FIFO data register" in holder.text and "0x0000" in holder.text and _word("RO", holder.text)
    joined = "\n".join(c.text for c in pieces)
    assert "UART_ID_REG" in joined and "UART_DATE_REG" in joined, "p945 part not merged"
    assert "UHCI_CONF0_REG" not in joined
    uhci = _one_table(chunks, "UHCI_CONF0_REG")
    assert uhci[0].table_id != pieces[0].table_id
    assert all(c.section_path[-1] == "26.6.2 UHCI Register Summary" for c in uhci)
    for c in chunks:
        if c.chunk_type == "table":
            assert not (c.page_start <= 956 <= c.page_end), ("bit grid emitted as table", c.text[:80])


@pytest.mark.samples
def test_s8_esp_table_26_5_1_merged_contd_captions():
    """S8 / AC4: ESP Table 26.5-1 (p938, "- cont'd from previous page" on p939 and p940) is one table with the
    original caption in every piece; Table 26.5-2 (p940-941) is a different table."""
    chunks = _chunks(ESP)
    pieces = _one_table(chunks, "Table 26.5-1. UARTn Synchronous Registers")
    assert min(c.page_start for c in pieces) == 938 and max(c.page_end for c in pieces) == 940
    for c in pieces:
        assert c.text.count("Table 26.5-1. UARTn Synchronous Registers") == 1
    other = _one_table(chunks, "Table 26.5-2. UARTn Static Registers")
    assert other[0].table_id != pieces[0].table_id
    assert min(c.page_start for c in other) == 940 and max(c.page_end for c in other) == 941


ESP_REGISTERS = {  # every register heading in the ESP sample (labels: section_header, caption, picture caption)
    "UART_FIFO_REG": "0x0000", "UART_MEM_CONF_REG": "0x0060", "UART_INT_RAW_REG": "0x0004",
    "UART_INT_ST_REG": "0x0008", "UART_INT_ENA_REG": "0x000C", "UART_INT_CLR_REG": "0x0010",
    "UART_CLKDIV_REG": "0x0014", "UART_RX_FILT_REG": "0x0018", "UART_CONF0_REG": "0x0020",
    "UART_CONF1_REG": "0x0024", "UART_FLOW_CONF_REG": "0x0034", "UART_SLEEP_CONF_REG": "0x0038",
    "UART_SWFC_CONF0_REG": "0x003C", "UART_SWFC_CONF1_REG": "0x0040", "UART_TXBRK_CONF_REG": "0x0044",
    "UART_IDLE_CONF_REG": "0x0048", "UART_RS485_CONF_REG": "0x004C",
}


@pytest.mark.samples
def test_s8x_esp_registers_any_label_bit_grids_noise():
    """S8x / AC2-AC4 (amendment 1, CR-1b/c/d): every ESP register heading (section_header, caption or picture
    caption) yields its own register chunk(s) with the right address; UART_CLKDIV_REG (p955, picture caption) holds
    UART_CLKDIV and UART_CLKDIV_FRAG and they are not in UART_INT_CLR_REG; UART_RX_FILT_REG holds UART_GLITCH_FILT_EN;
    the p958 UART_FLOW_CONF_REG bit grid (header flags set, picture between) is not emitted; no table chunk exists in
    the register section (p947-960); the ESP boilerplate is gone but the field text merged with it is kept."""
    chunks = _chunks(ESP)
    regs = {}
    for c in chunks:
        if c.chunk_type == "register":
            regs.setdefault(c.register_name, set()).add(c.register_address)
    assert regs == {k: {v} for k, v in ESP_REGISTERS.items()}
    clk = [c for c in chunks if c.register_name == "UART_CLKDIV_REG"]
    assert all(c.page_start == 955 and c.page_end == 955 for c in clk)
    clk_txt = "\n".join(c.text for c in clk)
    assert _word("UART_CLKDIV", clk_txt) and _word("UART_CLKDIV_FRAG", clk_txt)
    clr_txt = "\n".join(c.text for c in chunks if c.register_name == "UART_INT_CLR_REG")
    assert "UART_CLKDIV" not in clr_txt and "UART_GLITCH_FILT" not in clr_txt
    filt_txt = "\n".join(c.text for c in chunks if c.register_name == "UART_RX_FILT_REG")
    assert _word("UART_GLITCH_FILT", filt_txt) and _word("UART_GLITCH_FILT_EN", filt_txt)
    flow_txt = "\n".join(c.text for c in chunks if c.register_name == "UART_FLOW_CONF_REG")
    for f in ("UART_SW_FLOW_CON_EN", "UART_XONOFF_DEL", "UART_FORCE_XON", "UART_FORCE_XOFF", "UART_SEND_XON",
              "UART_SEND_XOFF"):
        assert _word(f, flow_txt), f
    assert "Reset" not in flow_txt and "0 0 0 0 0 0" not in flow_txt
    for c in chunks:
        if c.chunk_type == "table":
            assert c.page_end < 947, ("table chunk in the register section (bit grid?)", c.page_start, c.text[:60])
    reg_txt = "\n".join(c.text for c in chunks if c.chunk_type == "register")
    # was merged after the p953 footer text; amendment 2 (AC6) field-line format
    assert "- UART_RXFIFO_FULL_INT_CLR (WT): Set this bit to clear" in reg_txt
    for c in chunks:
        for bad in ("Submit Documentation Feedback", "Cont'd on next page", "Espressif Systems", "ESP32-S3 TRM (Version"):
            assert bad not in c.text and bad not in c.embed_text, (bad, c.chunk_id)


@pytest.mark.samples
def test_s8x_nxp_table_629_spans_640_642():
    """S8x / AC4 (amendment 1, CR-1f): NXP Table 629 is one table spanning p640-642 (also asserted in S2)."""
    pieces = _one_table(_chunks(NXP), "Table 629. USART Configuration register (CFG, offset 0x000)")
    assert (min(c.page_start for c in pieces), max(c.page_end for c in pieces)) == (640, 642)


INT_CLR_FIELDS = [  # ground truth: field names in the p954 UART_INT_CLR_REG bit-diagram picture (pictures/8)
    "UART_WAKEUP_INT_CLR", "UART_AT_CMD_CHAR_DET_INT_CLR", "UART_RS485_CLASH_INT_CLR", "UART_RS485_FRM_ERR_INT_CLR",
    "UART_RS485_PARITY_ERR_INT_CLR", "UART_TX_DONE_INT_CLR", "UART_TX_BRK_IDLE_DONE_INT_CLR",
    "UART_TX_BRK_DONE_INT_CLR", "UART_GLITCH_DET_INT_CLR", "UART_SW_XOFF_INT_CLR", "UART_SW_XON_INT_CLR",
    "UART_RXFIFO_TOUT_INT_CLR", "UART_BRK_DET_INT_CLR", "UART_CTS_CHG_INT_CLR", "UART_DSR_CHG_INT_CLR",
    "UART_RXFIFO_OVF_INT_CLR", "UART_FRM_ERR_INT_CLR", "UART_PARITY_ERR_INT_CLR", "UART_TXFIFO_EMPTY_INT_CLR",
    "UART_RXFIFO_FULL_INT_CLR",
]


def _count(name, text):
    return len(re.findall(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text))


@pytest.mark.samples
def test_s9_esp_int_clr_fields_by_page_position():
    """S9 / AC3 (amendment 2, V1-1): all 20 UART_INT_CLR_REG fields (16 of them in a p953-954 item that Docling
    puts before the p954 register heading) are in the UART_INT_CLR_REG chunk(s) (0x0010), each exactly once, and
    none in UART_INT_ENA_REG; the p954 fragment's first field keeps its AC6 line."""
    chunks = _chunks(ESP)
    clr = [c for c in chunks if c.register_name == "UART_INT_CLR_REG"]
    ena = [c for c in chunks if c.register_name == "UART_INT_ENA_REG"]
    assert clr and ena and all(c.register_address == "0x0010" for c in clr)
    clr_txt, ena_txt = "\n".join(c.text for c in clr), "\n".join(c.text for c in ena)
    assert {f: _count(f, clr_txt) for f in INT_CLR_FIELDS} == {f: 1 for f in INT_CLR_FIELDS}
    assert [f for f in INT_CLR_FIELDS if _count(f, ena_txt)] == []
    assert any(line.startswith("- UART_RXFIFO_FULL_INT_CLR (WT): Set this bit to clear the UART_THE RXFIFO_FULL_INT "
                               "interrupt.") for line in clr_txt.splitlines())
    assert min(c.page_start for c in clr) == 954 and max(c.page_end for c in clr) == 955


@pytest.mark.samples
def test_s9_nxp_register_and_generic_tables_as_lists(tmp_path):
    """S9 / AC6 (amendment 2): NXP Table 629 (CFG) is written as field lines (bits, symbol, reset, description,
    value options in source order; Bits for ranges; reserved rows); Table 628 is written as generic
    'Header: value; ...' lines with its merged section row written once; no table chunk holds a '|' grid row;
    stats count the 22 dropped NXP running headers (Chapter 34 x19, UM11126 x3)."""
    from ingest import chunk
    chunks = _chunks(NXP)
    cfg = "\n".join(c.text for c in _one_table(chunks, "Table 629. USART Configuration register (CFG, offset 0x000)"))
    lines = cfg.splitlines()
    enable = [line for line in lines if line.startswith("- Bit 0, ENABLE (reset 0): USART Enable.")]
    assert len(enable) == 1, lines[:4]
    assert enable[0].index("Value 0: Disabled.") < enable[0].index("Value 1: Enabled.")
    datalen = [line for line in lines if line.startswith("- Bits 3:2, DATALEN (reset 0): Selects the data size")]
    assert len(datalen) == 1 and "Value 0x0: 7 bit Data length." in datalen[0]
    assert datalen[0].index("Value 0x0") < datalen[0].index("Value 0x1") < datalen[0].index("Value 0x2")
    assert any(line.startswith("- Bits 5:4, PARITYSEL (reset 0): Selects what type of parity") for line in lines)
    assert any(line.startswith("- Bit 1: Reserved.") for line in lines)
    assert any(re.match(r"- Bits? 31:24: Reserved\.", line) for line in lines)
    for sym in ("ENABLE", "DATALEN", "PARITYSEL", "STOPLEN", "MODE32K", "LINMODE", "CTSEN", "SYNCEN", "CLKPOL",
                "SYNCMST", "LOOP", "OETA", "AUTOADDR", "OESEL", "OEPOL", "RXPOL", "TXPOL"):
        assert len([line for line in lines if re.match(r"- Bits? [0-9:]+, " + sym + r" \(reset ", line)]) == 1, sym
    ovw = "\n".join(c.text for c in _one_table(chunks, "Table 628. USART register overview")).splitlines()
    assert any(line.startswith("- Name: FIFOINTENSET; Access: R/W1S; Offset: 0xE10; Description: FIFO interrupt "
                               "enable set") and "Section: 34.6.13" in line for line in ovw)
    grp = [line for line in ovw if "Registers for the USART function:" in line]
    assert len(grp) == 1 and grp[0].count("Registers for the USART function:") == 1
    for path in (NXP, ESP):
        for c in _chunks(path):
            if c.chunk_type == "table":
                assert not any(re.fullmatch(r"\s*\|.*\|\s*", line) for line in c.text.splitlines()), c.text[:80]
                assert " | " not in c.text
    res = chunk.chunk_file(NXP, out_dir=tmp_path, count_tokens=fake_count, max_tokens=MAX, target_tokens=TARGET)
    assert res.stats["dropped_running_headers"] == 22


@pytest.mark.samples
def test_s9_esp_field_lines_access_format():
    """S9 / AC6 (amendment 2): ESP register chunks hold the heading line first, then '- NAME (ACCESS): ...' lines;
    UART_CONF0_REG holds the exact UART_PARITY_EN line; the p958 R/W/SS/SC access is kept."""
    chunks = _chunks(ESP)
    for c in chunks:
        if c.chunk_type == "register":
            assert re.match(r"Register \d+\.\d+\. " + re.escape(c.register_name), c.text.splitlines()[0])
    conf0 = "\n".join(c.text for c in chunks if c.register_name == "UART_CONF0_REG").splitlines()
    assert "- UART_PARITY_EN (R/W): Set this bit to enable UART parity check." in conf0
    flow = "\n".join(c.text for c in chunks if c.register_name == "UART_FLOW_CONF_REG").splitlines()
    assert any(line.startswith("- UART_SEND_XON (R/W/SS/SC): Set this bit to send an XON character.") for line in flow)


# ================================================================= L1 (integration, laptop)

@pytest.mark.integration
@pytest.mark.parametrize("path", [NXP, ESP], ids=["nxp", "esp"])
def test_l1_real_tokenizer_budget(path, tmp_path):
    """L1 / AC5 (laptop): with the real BAAI/bge-small-en-v1.5 tokenizer (load_token_counter) and default
    budgets, no chunk is over 512 tokens and n_tokens equals an independent real count of embed_text."""
    from ingest import chunk
    count = chunk.load_token_counter()
    from tokenizers import Tokenizer  # independent count (fastembed dependency, laptop)
    tok = Tokenizer.from_pretrained("BAAI/bge-small-en-v1.5")
    res = chunk.chunk_file(path, out_dir=tmp_path, count_tokens=count)
    rows = [json.loads(x) for x in Path(res.jsonl_path).read_text(encoding="utf-8").splitlines()]
    assert rows
    for r in rows:
        assert r["n_tokens"] == len(tok.encode(r["embed_text"]).ids)
        assert r["n_tokens"] <= 512 and r["oversize"] is False, (r["chunk_id"], r["n_tokens"])
    print(f"{path.stem} {res.stats}")


# ================================================================= amendment 5 (O-1): real same-page prov shapes

@pytest.mark.samples
def test_a6s_esp_real_same_page_prov_shapes_chunk_without_error():
    """A6 / AC3 (amendment 5, O-1), real data: the ESP sample holds both Docling shapes behind O-1, verified first:
    texts/401 (two consecutive prov entries on page 950, side by side) and texts/497 (page-end footer on 953 merged
    with the 954 field list). The sample chunks without error, and a derived copy in which texts/497 carries the
    401 shape (two consecutive entries on 953 split at a space, side-by-side boxes; two on 954 split at a space,
    stacked boxes whose union is the original box: pages [953, 953, 954, 954]) chunks without error into exactly
    the same chunks (one fragment per page, positioned by the union of its boxes)."""
    import copy as _copy
    from ingest import chunk
    w = _load(ESP)
    texts = w["document"]["texts"]
    t401, t497 = texts[401], texts[497]
    assert [p["page_no"] for p in t401["prov"]] == [950, 950], "sample changed: texts/401 shape"
    assert [p["page_no"] for p in t497["prov"]] == [953, 954], "sample changed: texts/497 shape"
    base = [c.to_dict() for c in _chunks(ESP)]

    w2 = _copy.deepcopy(w)
    item = w2["document"]["texts"][497]
    text = item["orig"]
    (p953, p954) = item["prov"]
    s1, e1 = p953["charspan"]
    s2, e2 = p954["charspan"]
    cut1 = text.index(" ", s1) if " " in text[s1:e1] else None
    cut2 = text.index(" ", s2 + (e2 - s2) // 2)
    assert cut1 is not None and s1 < cut1 < e1 and s2 < cut2 < e2
    b1, b2 = p953["bbox"], p954["bbox"]
    mid_x = (b1["l"] + b1["r"]) / 2
    mid_y = (b2["t"] + b2["b"]) / 2
    item["prov"] = [
        {"page_no": 953, "bbox": dict(b1, r=mid_x), "charspan": [s1, cut1]},
        {"page_no": 953, "bbox": dict(b1, l=mid_x), "charspan": [cut1 + 1, e1]},
        {"page_no": 954, "bbox": dict(b2, b=mid_y), "charspan": [s2, cut2]},
        {"page_no": 954, "bbox": dict(b2, t=mid_y), "charspan": [cut2 + 1, e2]},
    ]
    derived = [c.to_dict() for c in chunk.chunk_document(w2, fake_count, max_tokens=MAX, target_tokens=TARGET)]
    assert derived == base
