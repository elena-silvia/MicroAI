"""Step 5 unit tests for ingest/registers.py (plan docs/plans/2026-12-15-registers, T7-T13 and M-rows).

Synthetic SVD XML (built with the helpers of tests/test_svd.py: invented ACME device, FOO/BAR/QUX peripherals) and
synthetic chunk dicts with the exact `Chunk.to_dict()` keys of ingest/chunk.py and the AC6 line formats the chunker
writes:
  - ESP register chunk (chunk_type "register"): first line `Register 26.9. FOO_CTRL_REG (0x0000)`, then one line per
    field `- FOO_ENA (R/W): text` (access in parentheses, group prefix on the field name);
  - NXP register table chunk (chunk_type "table", register_name/register_address from the caption): first line
    `Table 9. FOO Control register (CTRL, offset 0x000)`, then `- Bit 0, ENA (reset 0): ...`,
    `- Bits 3:2, MODE (reset 3): ...`, reserved lines `- Bits 31:6: Reserved. ...`; group from the section path
    (`12.6.1 FOO control register`).
The crosscheck report schema is not pinned by plan §4: the tests read it ONLY through `_counts/_entry` below
(proposed schema in pipeline.md CR-1 item d). JSON numbers are read through `_int` (int or "0x.." accepted, CR-1 d).
`ingest.registers` / `ingest.svd` are imported inside tests (Appendix B): on Base the tests fail with ImportError.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml

from tests.test_svd import device, dim, enums, field, periph, reg

ROOT = Path(__file__).resolve().parents[1]
TYPE_ERRORS = (TypeError, ValueError)
STATUSES = ("match", "mismatch", "svd_only", "pdf_only", "ambiguous")
REPORT_LINE = re.compile(r"peripherals=(\d+) registers=(\d+) fields=(\d+) match=(\d+) mismatch=(\d+) "
                         r"svd_only=(\d+) pdf_only=(\d+) ambiguous=(\d+)")


def _mods():
    from ingest import registers, svd  # inside: new modules on Base (Appendix B)
    return svd, registers


# ----------------------------------------------------------------------------------------------- report / json helpers

def _int(v) -> int:
    """registers.json numbers: an exact int, or a '0x..' hex string (format not pinned, CR-1 d). Never bool."""
    if type(v) is int:
        return v
    assert isinstance(v, str) and re.fullmatch(r"0x[0-9A-Fa-f]+", v), f"not an int or 0x-hex string: {v!r}"
    return int(v, 16)


def _counts(report: dict) -> dict:
    c = report["counts"]
    assert set(STATUSES) <= set(c), c
    for k in STATUSES:
        assert type(c[k]) is int and c[k] >= 0
    return c


def _entry(report: dict, peripheral: str, register: str) -> dict:
    found = [e for e in report["registers"] if e["peripheral"] == peripheral and e["register"] == register]
    assert len(found) == 1, f"{peripheral}.{register}: {len(found)} report entries"
    return found[0]


def _status(report, p, r) -> str:
    return _entry(report, p, r)["status"]


def _diffs(report, p, r) -> str:
    return json.dumps(_entry(report, p, r).get("differences", []))


def _per(regs: dict, name: str) -> dict:
    found = [p for p in regs["peripherals"] if p["name"] == name]
    assert len(found) == 1, name
    return found[0]


def _reg(per: dict, name: str) -> dict:
    found = [r for r in per["registers"] if r["name"] == name]
    assert len(found) == 1, f"{per['name']}.{name}: {[r['name'] for r in per['registers']]}"
    return found[0]


def _fld(r: dict, name: str) -> dict:
    found = [f for f in r["fields"] if f["name"] == name]
    assert len(found) == 1, f"{r['name']}.{name}"
    return found[0]


def _cites(regs: dict, p: str, r: str) -> list:
    return _reg(_per(regs, p), r).get("citations", []) or []


# ----------------------------------------------------------------------------------------------- synthetic device

CTRL_FIELDS = (field("ENA", 0, 1) + field("PARITY_EN", 1, 1) + field("MODE", 2, 2) + field("STOPB", 4, 2))
MAIN_REGS = (
    reg("CTRL", "0x0", CTRL_FIELDS, extra="          <resetValue>0x1C</resetValue>\n")
    + reg("STAT", "0x4", field("BUSY", 0, 1, "read-only"))
    + reg("INT_CLR", "0x10", field("A_INT_CLR", 0, 1, "write-only") + field("B_INT_CLR", 1, 1, "write-only"))
    + reg("MASKED", "0x14", field("LO", 0, 4) + field("HI", 4, 4),
          extra="          <resetValue>0xA5</resetValue>\n          <resetMask>0x0F</resetMask>\n")
    + reg("WIDE", "0x18", field("VALUE", 0, 32), extra="          <resetValue>0x80000001</resetValue>\n")
    + reg("NOFIELDS", "0x1C", None)
    + reg("CFG", "0x20", field("ENABLE", 0, 1, extra=enums(("DISABLED", "0", "Disabled."), ("ENABLED", "0x1", "Enabled.")))
          + field("PARITYSEL", 4, 2, extra=enums(("NO_PARITY", "0", "None."), ("EVEN_PARITY", "0x2", "Even."),
                                                 ("ODD_PARITY", "0x3", "Odd.")))
          + field("CLR", 6, 1, extra="              <modifiedWriteValues>oneToClear</modifiedWriteValues>\n"))
    + reg("KEY[%s]", "0x40", field("KEY", 0, 32), head=dim(2, "0x4"))
)
MAIN_PERIPHS = (periph("FOO0", "0x60000000", MAIN_REGS, group="FOO")
                + periph("FOO1", "0x60010000", None, derived="FOO0", description="FOO1 instance"))
MAIN_XML = device(MAIN_PERIPHS)

SOURCE = {"id": "acme-svd", "vendor": "acme", "part": "ESP32-S3", "doc_type": "svd", "revision": "7",
          "filename": "acme.svd", "sha256": "ab" * 32, "status": "ready", "url": "https://example.com/acme.svd"}


def _device(tmp_path: Path, xml: str = MAIN_XML, name: str = "acme.svd"):
    svd, _ = _mods()
    p = tmp_path / name
    p.write_text(xml, encoding="utf-8")
    return svd.load_svd(p)


def _built(tmp_path, xml: str = MAIN_XML) -> dict:
    _, registers = _mods()
    return registers.build_registers(_device(tmp_path, xml), source=dict(SOURCE))


# ----------------------------------------------------------------------------------------------- chunk builders

def _chunk(cid: str, **kw) -> dict:
    out = {"chunk_id": cid, "doc_id": "acme-trm", "vendor": "acme", "part": "ESP32-S3", "doc_type": "reference_manual",
           "revision": "v1.0", "page_start": 10, "page_end": 10, "section_path": [], "chunk_type": "text", "text": "",
           "embed_text": "", "n_tokens": 10, "oversize": False, "table_id": None, "register_name": None,
           "register_address": None, "source_sha256": "cd" * 32, "parser_version": "docling 2.154.0"}
    out.update(kw)
    out["embed_text"] = " › ".join(out["section_path"]) + "\n" + out["text"]
    return out


def esp_chunk(cid: str, name: str, addr: str, lines: list[str], pages=(956, 957)) -> dict:
    return _chunk(cid, chunk_type="register", register_name=name, register_address=addr, page_start=pages[0],
                  page_end=pages[1], section_path=["26.7 Registers", "26.7.1 FOO Registers"],
                  text=f"Register 26.9. {name} ({addr})\n" + "\n".join(lines))


ESP_CTRL_LINES = ["- FOO_ENA (R/W): Enable the block.", "- FOO_PARITY_EN (R/W): Parity enable.",
                  "- FOO_MODE (R/W): Mode select.", "- FOO_STOPB (R/W): Stop bits."]


def nxp_chunk(cid: str, name: str, addr: str, lines: list[str], *, title: str = "FOO control register",
              pages=(640, 641), part: str = "LPC55S69") -> dict:
    return _chunk(cid, part=part, doc_id="acme-um", revision="UM1 Rev. 1", chunk_type="table",
                  table_id="acme-um-table-0008", register_name=name, register_address=addr, page_start=pages[0],
                  page_end=pages[1], section_path=["12.6 Register description", f"12.6.1 {title}"],
                  text=f"Table 9. {title} ({name}, offset {addr})\n" + "\n".join(lines))


NXP_CTRL_LINES = ["- Bit 0, ENA (reset 0): Enable. Value 0: Off. Value 1: On.",
                  "- Bit 1, PARITY_EN (reset 0): Parity enable.",
                  "- Bits 3:2, MODE (reset 3): Mode select. Value 0x0: A. Value 0x3: D.",
                  "- Bits 5:4, STOPB (reset 1): Stop bits.",
                  "- Bits 31:6: Reserved. Read value is undefined, only zero should be written."]


def _xc(regs, chunks, part="ESP32-S3"):
    _, registers = _mods()
    return registers.crosscheck(regs, chunks, part=part)


# ----------------------------------------------------------------------------------------------- T7 schema / L4

def test_t7_schema_keys_and_types(tmp_path):
    """T7 / AC2: registers.json dict has source + peripherals; every peripheral/register/field carries the AC2 keys
    with the right types."""
    regs = _built(tmp_path)
    assert {"source", "peripherals"} <= set(regs)
    for p in regs["peripherals"]:
        assert {"name", "group", "base_address", "derived_from", "description", "registers"} <= set(p)
        assert isinstance(p["name"], str) and isinstance(p["description"], str) and isinstance(p["registers"], list)
        assert p["group"] is None or isinstance(p["group"], str)
        assert p["derived_from"] is None or isinstance(p["derived_from"], str)
        _int(p["base_address"])
        for r in p["registers"]:
            assert {"name", "offset", "size", "access", "reset_value", "reset_mask", "description",
                    "alternate_group", "fields"} <= set(r)
            _int(r["offset"]), _int(r["size"]), _int(r["reset_value"]), _int(r["reset_mask"])
            assert r["access"] is None or isinstance(r["access"], str)
            assert r["alternate_group"] is None or isinstance(r["alternate_group"], str)
            assert isinstance(r["fields"], list) and isinstance(r["description"], str)
            assert r.get("citations", []) == [], "build_registers adds no citations"
            for f in r["fields"]:
                assert {"name", "bit_offset", "bit_width", "bits", "access", "reset", "description"} <= set(f)
                assert type(f["bit_offset"]) is int and type(f["bit_width"]) is int and isinstance(f["bits"], str)
                assert f["reset"] is None or type(f["reset"]) is int
    json.dumps(regs)  # plain JSON data only


def test_t7_source_block(tmp_path):
    """T7 / AC2: the source block holds the SVD id, sha256 and the SVD version (from the file, `7`)."""
    src = _built(tmp_path)["source"]
    assert src["id"] == "acme-svd" and src["sha256"] == "ab" * 32
    assert "7" in [str(v) for v in src.values()]


def test_t7_bits_strings_and_per_field_reset(tmp_path):
    """T7 / AC2 (TRM p956 shape: CONF0 reset 0x1000001C gives BIT_NUM 3, STOP_BIT_NUM 1): `bits` is "msb:lsb" or a
    single bit; `reset` is the field's bits of the register reset value."""
    r = _reg(_per(_built(tmp_path), "FOO0"), "CTRL")
    got = {f["name"]: (f["bits"], f["reset"], f["bit_offset"], f["bit_width"]) for f in r["fields"]}
    assert got == {"ENA": ("0", 0, 0, 1), "PARITY_EN": ("1", 0, 1, 1), "MODE": ("3:2", 3, 2, 2),
                   "STOPB": ("5:4", 1, 4, 2)}
    w = _fld(_reg(_per(_built(tmp_path), "FOO0"), "WIDE"), "VALUE")
    assert (w["bits"], w["reset"]) == ("31:0", 0x80000001)


def test_t7_reset_mask_effect_on_field_reset(tmp_path):
    """T7 / AC2 + CR-1 e: reset 0xA5 with resetMask 0x0F: the field inside the mask gets its bits (5); the field
    wholly outside the mask has an undefined reset -> None (never a plausible 0xA)."""
    r = _reg(_per(_built(tmp_path), "FOO0"), "MASKED")
    assert _int(r["reset_value"]) == 0xA5 and _int(r["reset_mask"]) == 0x0F
    assert _fld(r, "LO")["reset"] == 5
    assert _fld(r, "HI")["reset"] is None


def test_t7_enums_mwv_and_derived(tmp_path):
    """T7 / AC2: enums (name, value, description) and modified_write_values where given; a derived peripheral has
    derived_from and no copied registers; registers with no fields have fields []."""
    regs = _built(tmp_path)
    foo0 = _per(regs, "FOO0")
    cfg = _reg(foo0, "CFG")
    assert [(e["name"], _int(e["value"]), e["description"]) for e in _fld(cfg, "PARITYSEL")["enums"]] == [
        ("NO_PARITY", 0, "None."), ("EVEN_PARITY", 2, "Even."), ("ODD_PARITY", 3, "Odd.")]
    assert _fld(cfg, "CLR").get("modified_write_values") == "oneToClear"
    assert _fld(cfg, "ENABLE").get("modified_write_values") is None
    assert _reg(foo0, "NOFIELDS")["fields"] == []
    foo1 = _per(regs, "FOO1")
    assert foo1["derived_from"] == "FOO0" and foo1["registers"] == [] and _int(foo1["base_address"]) == 0x60010000


def test_t7_deterministic_byte_identical(tmp_path):
    """T7 / AC2: building twice gives byte-identical JSON."""
    a = json.dumps(_built(tmp_path), sort_keys=False, ensure_ascii=False)
    b = json.dumps(_built(tmp_path), sort_keys=False, ensure_ascii=False)
    assert a == b


# --- independent count (own expansion, never the code under test) ------------------------------------------------

def count_svd_xml(text: str) -> dict:
    """Independent count of what registers.json must hold: peripherals, registers and fields after dim/cluster
    expansion (registers, clusters, fields), enums, plus multisets of field and enum keys. Derived peripherals hold
    no registers. Used by the unit tests here and by tests/test_registers_samples.py (S3)."""
    import xml.etree.ElementTree as ET

    def num(t):
        t = t.strip()
        if t.lower().startswith("0x"):
            return int(t, 16)
        if t.startswith("#"):
            return int(t[1:], 2)
        return int(t)

    def indices(e):
        n = num(e.findtext("dim"))
        di = e.findtext("dimIndex")
        if di is None:
            return [str(i) for i in range(n)]
        m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", di)
        out = [str(i) for i in range(int(m[1]), int(m[2]) + 1)] if m else [s.strip() for s in di.split(",")]
        assert len(out) == n
        return out

    def expand(e):
        if e.find("dim") is None:
            return [(e.findtext("name"), 0)]
        inc, name = num(e.findtext("dimIncrement")), e.findtext("name")
        return [(name.replace("[%s]", i) if "[%s]" in name else name.replace("%s", i), k * inc)
                for k, i in enumerate(indices(e))]

    out = {"peripherals": 0, "registers": 0, "fields": 0, "enums": 0, "alternate": 0,
           "field_keys": Counter(), "enum_keys": Counter(), "register_keys": Counter()}
    root = ET.fromstring(text.encode("utf-8"))

    def walk(pname, node, base):
        for ch in node:
            if ch.tag == "cluster":
                for _, step in expand(ch):
                    walk(pname, ch, base + num(ch.findtext("addressOffset")) + step)
            elif ch.tag == "register":
                for _, step in expand(ch):
                    off = base + num(ch.findtext("addressOffset")) + step
                    out["registers"] += 1
                    out["register_keys"][(pname, off)] += 1
                    out["alternate"] += ch.find("alternateGroup") is not None
                    fs = ch.find("fields")
                    for f in (list(fs) if fs is not None else []):
                        for fname, fstep in expand(f):
                            bo = num(f.findtext("bitOffset")) + fstep
                            out["fields"] += 1
                            out["field_keys"][(pname, off, fname, bo, num(f.findtext("bitWidth")))] += 1
                            for ev in f.findall("enumeratedValues/enumeratedValue"):
                                out["enums"] += 1
                                out["enum_keys"][(pname, off, fname, bo, ev.findtext("name"),
                                                  num(ev.findtext("value")))] += 1

    for p in root.find("peripherals"):
        out["peripherals"] += 1
        regs = p.find("registers")
        if regs is not None:
            walk(p.findtext("name"), regs, 0)
    return out


def count_registers_json(regs: dict) -> dict:
    out = {"peripherals": 0, "registers": 0, "fields": 0, "enums": 0, "alternate": 0,
           "field_keys": Counter(), "enum_keys": Counter(), "register_keys": Counter()}
    for p in regs["peripherals"]:
        out["peripherals"] += 1
        for r in p["registers"]:
            off = _int(r["offset"])
            out["registers"] += 1
            out["register_keys"][(p["name"], off)] += 1
            out["alternate"] += r["alternate_group"] is not None
            for f in r["fields"]:
                out["fields"] += 1
                out["field_keys"][(p["name"], off, f["name"], f["bit_offset"], f["bit_width"])] += 1
                for e in f.get("enums") or []:
                    out["enums"] += 1
                    out["enum_keys"][(p["name"], off, f["name"], f["bit_offset"], e["name"], _int(e["value"]))] += 1
    return out


LOST_REGS = (
    reg("KEY[%s]", "0x0", field("KEY", 0, 32), head=dim(4, "0x4"))
    + reg("PIN%s", "0x40", field("PAD", 0, 3, extra=enums(("IN", "0", "in"), ("OUT", "0x1", "out"))),
          head=dim(3, "0x4", "4-6"))
    + reg("CV%s", "0x80", field("CV", 0, 16), head=dim(2, "0x4", "1,3"))
    + reg("INT_RAW", "0x90", field("CH%s_DONE", 0, 1, head="              <dim>4</dim>\n"
                                    "              <dimIncrement>0x1</dimIncrement>\n              <dimIndex>0-3</dimIndex>\n",
                                    extra=enums(("NO", "0", "no"), ("YES", "1", "yes")))
          + field("ERR", 8, 1))
    + reg("MEM[%s]", "0x100", None, head=dim(4, "0x4"))
    + reg("ALT_A", "0x200", field("X", 0, 8)).replace("<description>a register</description>",
                                                       "<description>a register</description>\n"
                                                       "          <alternateGroup>VIEW_A</alternateGroup>")
    + reg("ALT_B", "0x200", field("Y", 0, 4) + field("Z", 4, 4))
    + "        <cluster>\n" + dim(3, "0x20") + "          <name>CHANNEL[%s]</name>\n"
    "          <description>channel</description>\n          <addressOffset>0x400</addressOffset>\n"
    + reg("CFG", "0", field("EN", 0, 1, extra=enums(("OFF", "0", "o"), ("ON", "1", "n"))) + field("PRIO", 1, 3))
    + reg("MUX%s", "0x4", field("SEL", 0, 4), head=dim(2, "0x4", "0,1"))
    + "        </cluster>\n"
)
LOST_XML = device(periph("BAR0", "0x40000000", LOST_REGS, group="BAR")
                  + periph("BAR1", "0x40001000", None, derived="BAR0") + MAIN_PERIPHS)


def test_t7_nothing_lost_counts_and_keys(tmp_path):
    """T7 / AC2 / L4: every peripheral, register (after dim and cluster expansion), field (after field dim) and enum
    of the SVD is in registers.json, compared with an independent count and key multisets."""
    want = count_svd_xml(LOST_XML)
    got = count_registers_json(_built(tmp_path, LOST_XML))
    assert want["registers"] == 4 + 3 + 2 + 1 + 4 + 2 + 3 * 3 + len(re.findall(r"<register>", MAIN_REGS)) + 1
    for k in ("peripherals", "registers", "fields", "enums", "alternate"):
        assert got[k] == want[k], (k, got[k], want[k])
    assert got["register_keys"] == want["register_keys"]
    assert got["field_keys"] == want["field_keys"]
    assert got["enum_keys"] == want["enum_keys"]


def test_m10_unicode_survives_registers_json(tmp_path):
    """M10: non-ASCII descriptions are kept exactly in registers.json."""
    text = "Contrôle µs — 温度 ✓"
    xml = device(periph("FOO0", "0x40001000", reg("CTRL", "0x0", field("EN", 0, 1, description=text),
                                                  description=text), group="FOO", description=text))
    regs = _built(tmp_path, xml)
    p = _per(regs, "FOO0")
    assert p["description"] == text and _reg(p, "CTRL")["description"] == text
    assert _fld(_reg(p, "CTRL"), "EN")["description"] == text
    assert json.loads(json.dumps(regs, ensure_ascii=False)) == regs


# ----------------------------------------------------------------------------------------------- T8 matching

def test_t8_esp_style_match_prefix_suffix_stripped(tmp_path):
    """T8 / AC3 (ESP UART_CONF0_REG shape): `FOO_CTRL_REG` -> group FOO, register CTRL; address equal; field names
    with the group prefix (`FOO_PARITY_EN` -> `PARITY_EN`); R/W <-> read-write -> match with a citation."""
    regs = _built(tmp_path)
    ch = esp_chunk("acme-trm-00035", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)
    out, report = _xc(regs, [ch])
    assert _status(report, "FOO0", "CTRL") == "match"
    (c,) = _cites(out, "FOO0", "CTRL")
    assert {k: c[k] for k in ("doc_id", "revision", "page_start", "page_end", "chunk_id")} == {
        "doc_id": "acme-trm", "revision": "v1.0", "page_start": 956, "page_end": 957, "chunk_id": "acme-trm-00035"}


def test_t8_esp_register_split_over_two_chunks(tmp_path):
    """T8 / AC3 (real CONF0 is split into chunks p956-957 and p957): the fields of all chunks of one register are
    compared together -> match, one citation per chunk (not `ambiguous`, not a field-set mismatch)."""
    regs = _built(tmp_path)
    a = esp_chunk("acme-trm-00035", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES[:2], pages=(956, 957))
    b = esp_chunk("acme-trm-00036", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES[2:], pages=(957, 957))
    out, report = _xc(regs, [a, b])
    assert _status(report, "FOO0", "CTRL") == "match"
    assert sorted(c["chunk_id"] for c in _cites(out, "FOO0", "CTRL")) == ["acme-trm-00035", "acme-trm-00036"]
    assert _counts(report)["ambiguous"] == 0


def test_t8_esp_write_only_register_match(tmp_path):
    """T8 / AC3 (UART_INT_CLR_REG shape): WO fields <-> write-only fields, register without own reset -> match."""
    regs = _built(tmp_path)
    ch = esp_chunk("c1", "FOO_INT_CLR_REG", "0x0010", ["- FOO_A_INT_CLR (WO): Clear A.", "- FOO_B_INT_CLR (WO): Clear B."],
                   pages=(954, 955))
    _, report = _xc(regs, [ch])
    assert _status(report, "FOO0", "INT_CLR") == "match"


def test_t8_nxp_style_match_caption_offset_section_group(tmp_path):
    """T8 / AC3 (NXP Table 629 shape): register_name + register_address from the caption + group FOO from the
    section path; bits and per-field resets equal; reserved lines are not fields -> match."""
    regs = _built(tmp_path)
    ch = nxp_chunk("acme-um-00026", "CTRL", "0x000", NXP_CTRL_LINES)
    out, report = _xc(regs, [ch], part="LPC55S69")
    assert _status(report, "FOO0", "CTRL") == "match", _diffs(report, "FOO0", "CTRL")
    (c,) = _cites(out, "FOO0", "CTRL")
    assert (c["doc_id"], c["revision"], c["page_start"], c["page_end"], c["chunk_id"]) == (
        "acme-um", "UM1 Rev. 1", 640, 641, "acme-um-00026")


def test_t8_nxp_table_split_over_chunks(tmp_path):
    """T8 / AC3 (real CFG table spans p640-642 in 4 chunks): all chunks together -> match, 2 citations."""
    regs = _built(tmp_path)
    a = nxp_chunk("acme-um-00026", "CTRL", "0x000", NXP_CTRL_LINES[:2], pages=(640, 641))
    b = nxp_chunk("acme-um-00027", "CTRL", "0x000", NXP_CTRL_LINES[2:], pages=(642, 642))
    out, report = _xc(regs, [a, b], part="LPC55S69")
    assert _status(report, "FOO0", "CTRL") == "match", _diffs(report, "FOO0", "CTRL")
    assert sorted((c["page_start"], c["page_end"]) for c in _cites(out, "FOO0", "CTRL")) == [(640, 641), (642, 642)]


def test_t8_access_map_core_codes():
    """T8 / AC3: the fixed ESP access mapping holds the plan's codes."""
    _, registers = _mods()
    assert registers.ACCESS_MAP["R/W"] == "read-write"
    assert registers.ACCESS_MAP["RO"] == "read-only"
    assert registers.ACCESS_MAP["WO"] == "write-only"
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in registers.ACCESS_MAP.items())


def test_t8_text_chunks_are_not_matched_or_counted(tmp_path):
    """T8 / AC3: only register chunks and register tables take part; a text chunk mentioning a register is ignored."""
    regs = _built(tmp_path)
    txt = _chunk("t1", text="Set FOO_CTRL_REG to 0 before use.", section_path=["26.5 Programming"])
    tbl = _chunk("t2", chunk_type="table", text="Table 3. Summary\n- Name: FOO_CTRL_REG. Address: 0x0000.")
    _, report = _xc(regs, [txt, tbl])
    c = _counts(report)
    assert c["pdf_only"] == 0 and c["ambiguous"] == 0 and c["match"] == 0


# ----------------------------------------------------------------------------------------------- T9 mismatch details

@pytest.mark.parametrize("case,lines,addr,needle", [
    ("offset", ESP_CTRL_LINES, "0x0030", "offset"),
    ("missing_field", ESP_CTRL_LINES[:3], "0x0000", "STOPB"),
    ("extra_field", ESP_CTRL_LINES + ["- FOO_GHOSTLY (R/W): Not in the SVD."], "0x0000", "GHOSTLY"),
    ("access", [ESP_CTRL_LINES[0], ESP_CTRL_LINES[1], "- FOO_MODE (RO): Mode select.", ESP_CTRL_LINES[3]], "0x0000",
     "MODE"),
])
def test_t9_esp_mismatch_details(tmp_path, case, lines, addr, needle):
    """T9 / AC3: name-matched ESP register with a different offset, a missing or extra field, or a different access
    code -> `mismatch` with differences naming the item; still cited (the chunk is about this register)."""
    regs = _built(tmp_path)
    out, report = _xc(regs, [esp_chunk("c1", "FOO_CTRL_REG", addr, lines)])
    assert _status(report, "FOO0", "CTRL") == "mismatch"
    assert needle.lower() in _diffs(report, "FOO0", "CTRL").lower()
    assert len(_cites(out, "FOO0", "CTRL")) == 1


def test_t9_unmapped_access_is_not_a_mismatch(tmp_path):
    """T9 / AC3 / L3: an access code outside ACCESS_MAP is reported `unmapped`, never as a mismatch."""
    _, registers = _mods()
    code = "R/W/Q9"
    assert code not in registers.ACCESS_MAP
    regs = _built(tmp_path)
    lines = [ESP_CTRL_LINES[0], ESP_CTRL_LINES[1], f"- FOO_MODE ({code}): Mode select.", ESP_CTRL_LINES[3]]
    _, report = _xc(regs, [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", lines)])
    assert _status(report, "FOO0", "CTRL") == "match"
    assert "unmapped" in json.dumps(report)


@pytest.mark.parametrize("case,lines,needle", [
    ("bits", [NXP_CTRL_LINES[0], NXP_CTRL_LINES[1], "- Bits 4:2, MODE (reset 3): Mode select.", NXP_CTRL_LINES[3]],
     "MODE"),
    ("reset", [NXP_CTRL_LINES[0], NXP_CTRL_LINES[1], "- Bits 3:2, MODE (reset 0): Mode select.", NXP_CTRL_LINES[3]],
     "MODE"),
    ("missing_field", NXP_CTRL_LINES[:3], "STOPB"),
    ("offset", None, "offset"),
])
def test_t9_nxp_mismatch_details(tmp_path, case, lines, needle):
    """T9 / AC3: NXP bits (`Bits 4:2` vs SVD 3:2), per-field reset (0 vs 3), missing field, offset -> mismatch."""
    regs = _built(tmp_path)
    ch = nxp_chunk("c1", "CTRL", "0x030", NXP_CTRL_LINES) if case == "offset" else nxp_chunk("c1", "CTRL", "0x000", lines)
    _, report = _xc(regs, [ch], part="LPC55S69")
    assert _status(report, "FOO0", "CTRL") == "mismatch"
    assert needle.lower() in _diffs(report, "FOO0", "CTRL").lower()


# ----------------------------------------------------------------------------------------------- T10 statuses / L3

def test_t10_svd_only_pdf_only_counted(tmp_path):
    """T10 / AC3 / L3: an SVD register with no chunk -> svd_only (no citations); a register chunk with no SVD
    register -> pdf_only; every SVD register has exactly one status and counts agree with the entries."""
    regs = _built(tmp_path)
    chunks = [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES),
              esp_chunk("c2", "FOO_GHOST_REG", "0x0050", ["- FOO_X (R/W): x."])]
    out, report = _xc(regs, chunks)
    c = _counts(report)
    assert _status(report, "FOO0", "STAT") == "svd_only" and _cites(out, "FOO0", "STAT") == []
    assert c["pdf_only"] == 1 and c["match"] == 1
    n_svd = sum(len(p["registers"]) for p in regs["peripherals"])
    assert len(report["registers"]) == n_svd
    assert c["match"] + c["mismatch"] + c["svd_only"] == n_svd
    for s in ("match", "mismatch", "svd_only"):
        assert c[s] == sum(e["status"] == s for e in report["registers"])
    assert "FOO_GHOST_REG" in json.dumps(report)


def _ambiguous_esp_xml():
    return device(periph("FOO0", "0x60000000", reg("BAR_CTRL", "0x10", field("ENA", 0, 1)), group="FOO")
                  + periph("FOO_BAR0", "0x60001000", reg("CTRL", "0x10", field("ENA", 0, 1)), group="FOO_BAR"))


def test_t10_esp_ambiguous_prefix_never_chosen(tmp_path):
    """T10 / AC3 / L3: `FOO_BAR_CTRL_REG` (0x0010) fits group FOO + BAR_CTRL and group FOO_BAR + CTRL ->
    `ambiguous`, counted, and neither candidate is matched or cited."""
    regs = _built(tmp_path, _ambiguous_esp_xml())
    out, report = _xc(regs, [esp_chunk("c1", "FOO_BAR_CTRL_REG", "0x0010", ["- FOO_BAR_ENA (R/W): x."])])
    assert _counts(report)["ambiguous"] == 1
    for p, r in (("FOO0", "BAR_CTRL"), ("FOO_BAR0", "CTRL")):
        assert _status(report, p, r) not in ("match", "mismatch")
        assert _cites(out, p, r) == []


def test_t10_nxp_ambiguous_two_instances_never_chosen(tmp_path):
    """T10 / AC3 / L3: group QUX has two non-derived peripherals with CFG at 0 -> the QUX table chunk is
    `ambiguous`; neither gets a citation."""
    xml = device(periph("QUX0", "0x40000000", reg("CFG", "0", field("ENA", 0, 1)), group="QUX")
                 + periph("QUX1", "0x40001000", reg("CFG", "0", field("ENA", 0, 1)), group="QUX"))
    regs = _built(tmp_path, xml)
    ch = nxp_chunk("c1", "CFG", "0x000", ["- Bit 0, ENA (reset 0): x."], title="QUX configuration register")
    out, report = _xc(regs, [ch], part="LPC55S69")
    assert _counts(report)["ambiguous"] == 1
    assert _cites(out, "QUX0", "CFG") == [] and _cites(out, "QUX1", "CFG") == []
    assert _status(report, "QUX0", "CFG") not in ("match", "mismatch")


def test_t10_inputs_not_mutated_and_citations_only_in_result(tmp_path):
    """T10 / AC3: crosscheck never mutates its inputs; citations appear only in the returned registers."""
    regs = _built(tmp_path)
    chunks = [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)]
    regs0, chunks0 = copy.deepcopy(regs), copy.deepcopy(chunks)
    out, _ = _xc(regs, chunks)
    assert regs == regs0 and chunks == chunks0
    assert out is not regs and len(_cites(out, "FOO0", "CTRL")) == 1
    assert _reg(_per(regs, "FOO0"), "CTRL").get("citations", []) == []


def test_m11_chunk_order_does_not_change_result(tmp_path):
    """M11 / ordering: permuting the chunk list gives the same statuses, counts and citation sets."""
    regs = _built(tmp_path)
    chunks = [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES[:2], pages=(956, 957)),
              esp_chunk("c2", "FOO_GHOST_REG", "0x0050", ["- FOO_X (R/W): x."]),
              esp_chunk("c3", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES[2:], pages=(957, 957)),
              esp_chunk("c4", "FOO_INT_CLR_REG", "0x0010", ["- FOO_A_INT_CLR (WO): a.", "- FOO_B_INT_CLR (WO): b."])]
    o1, r1 = _xc(regs, chunks)
    o2, r2 = _xc(regs, list(reversed(chunks)))
    assert _counts(r1) == _counts(r2)
    for e in r1["registers"]:
        assert _status(r2, e["peripheral"], e["register"]) == e["status"]
        key = lambda cs: sorted(json.dumps(c, sort_keys=True) for c in cs)  # noqa: E731
        assert key(_cites(o1, e["peripheral"], e["register"])) == key(_cites(o2, e["peripheral"], e["register"]))
    assert json.dumps(_xc(regs, chunks)[1]) == json.dumps(r1), "same input twice -> identical report"


@pytest.mark.parametrize("drop", ["page_start", "chunk_id", "register_name"])
def test_m12_register_chunk_missing_keys_raises(tmp_path, drop):
    """M12 / fail loudly: a register chunk missing a key needed for matching or citation raises (never a citation
    with None pages)."""
    regs = _built(tmp_path)
    ch = esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)
    del ch[drop]
    with pytest.raises((ValueError, KeyError)):
        _xc(regs, [ch])


# ----------------------------------------------------------------------------------------------- T11 lookup

def test_t11_lookup_derived_absolute_address(tmp_path):
    """T11 / AC2/AC3: lookup resolves a derived peripheral: register from FOO0, address = FOO1 base + offset."""
    _, registers = _mods()
    regs = _built(tmp_path)
    regs0 = copy.deepcopy(regs)
    r = registers.lookup(regs, "FOO1", "CTRL")
    assert _int(r["address"]) == 0x60010000 and r["name"] == "CTRL" and len(r["fields"]) == 4
    r0 = registers.lookup(regs, "FOO0", "KEY1")
    assert _int(r0["address"]) == 0x60000000 + 0x44
    assert regs == regs0, "lookup must not mutate the registers dict"


def test_t11_lookup_unknown_keyerror_with_close_matches(tmp_path):
    """T11 / AC3: unknown register or peripheral -> KeyError naming close matches."""
    _, registers = _mods()
    regs = _built(tmp_path)
    with pytest.raises(KeyError) as e1:
        registers.lookup(regs, "FOO0", "CTLR")
    assert "CTRL" in str(e1.value)
    with pytest.raises(KeyError) as e2:
        registers.lookup(regs, "FOO9", "CTRL")
    assert "FOO0" in str(e2.value) or "FOO1" in str(e2.value)


@pytest.mark.parametrize("tamper", ["missing_target", "cycle"])
def test_m13_lookup_tampered_derivation_raises(tmp_path, tamper):
    """M13 / tampering: a registers dict whose derived_from points nowhere or loops raises (KeyError/ValueError),
    never returns a register or hangs."""
    _, registers = _mods()
    regs = _built(tmp_path)
    foo0, foo1 = _per(regs, "FOO0"), _per(regs, "FOO1")
    if tamper == "missing_target":
        foo1["derived_from"] = "NOPE"
    else:
        foo0["derived_from"], foo0["registers"] = "FOO1", []
        foo1["derived_from"] = "FOO0"
    with pytest.raises((KeyError, ValueError)):
        registers.lookup(regs, "FOO1", "CTRL")


# ----------------------------------------------------------------------------------------------- T12 sources / build_part

def test_t12_real_sources_yaml_registers_both_svds():
    """T12 / AC4: data/sources.yaml registers both SVDs with doc_type svd and the checked sha256 values."""
    docs = yaml.safe_load((ROOT / "data" / "sources.yaml").read_text(encoding="utf-8"))["documents"]
    by_file = {d["filename"]: d for d in docs}
    esp, nxp = by_file.get("esp32s3.svd"), by_file.get("LPC55S69_cm33_core0.xml")
    assert esp and nxp, "both SVD entries are registered"
    assert (esp["doc_type"], esp["part"], esp["status"]) == ("svd", "ESP32-S3", "ready")
    assert esp["sha256"] == "d7629249eba2ad660a960530d124966e9274c8228341380dd4102f251e879e17"
    assert "raw.githubusercontent.com" in esp["url"] and "21" in str(esp.get("revision"))
    assert (nxp["doc_type"], nxp["part"], nxp.get("manual")) == ("svd", "LPC55S69", True)
    assert nxp["sha256"] == "c456f5dd73883f75d3eda2d25bb90808f7233cbf8b470e5b05dc4091eef2d995"


def _workspace(tmp_path: Path, xml: str = MAIN_XML, *, sha: str | None = None, chunks: list | None = None):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "acme.svd").write_text(xml, encoding="utf-8")
    real_sha = hashlib.sha256((raw / "acme.svd").read_bytes()).hexdigest()
    entry = dict(SOURCE, sha256=sha or real_sha)
    pdf = {"id": "acme-trm", "vendor": "acme", "part": "ESP32-S3", "doc_type": "reference_manual",
           "filename": "acme.pdf", "status": "todo"}
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"documents": [pdf, entry]}), encoding="utf-8")
    jsonl = tmp_path / "acme-trm__p1-2.jsonl"
    rows = chunks if chunks is not None else [esp_chunk("acme-trm-00035", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)]
    jsonl.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in rows), encoding="utf-8")
    return {"sources_path": sources, "raw_dir": raw, "chunk_paths": [jsonl], "out_dir": out}


def test_t12_build_part_writes_both_files(tmp_path):
    """T12 / AC2/AC5: build_part verifies, loads, builds, cross-checks and writes <out>/<part>/registers.json and
    crosscheck.json (and nothing else: atomic writes leave no temp files)."""
    _, registers = _mods()
    ws = _workspace(tmp_path)
    stats = registers.build_part("ESP32-S3", **ws)
    assert isinstance(stats, dict)
    part_dir = ws["out_dir"] / "ESP32-S3"
    assert sorted(p.name for p in part_dir.iterdir()) == ["crosscheck.json", "registers.json"]
    regs = json.loads((part_dir / "registers.json").read_text(encoding="utf-8"))
    assert _cites(regs, "FOO0", "CTRL")[0]["chunk_id"] == "acme-trm-00035"
    report = json.loads((part_dir / "crosscheck.json").read_text(encoding="utf-8"))
    assert _status(report, "FOO0", "CTRL") == "match"


def test_t12_checksum_verified_before_parsing_nothing_written(tmp_path):
    """T12 / AC4 (§14.5): a wrong sha256 raises download.ChecksumError before parsing (the file is not even valid
    XML) and writes nothing."""
    _, registers = _mods()
    from ingest import download
    ws = _workspace(tmp_path, "not xml at all <device>", sha="0" * 64)
    with pytest.raises(download.ChecksumError):
        registers.build_part("ESP32-S3", **ws)
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*"))


def test_m14_failed_rebuild_keeps_previous_output(tmp_path):
    """M14 / atomic: after a good build, a failing rebuild (SvdError: malformed SVD with a matching checksum) leaves
    the previous registers.json and crosscheck.json byte-identical."""
    svd, registers = _mods()
    ws = _workspace(tmp_path)
    registers.build_part("ESP32-S3", **ws)
    part_dir = ws["out_dir"] / "ESP32-S3"
    before = {p.name: p.read_bytes() for p in part_dir.iterdir()}
    bad = "<device><peripherals><peripheral></device>"
    (ws["raw_dir"] / "acme.svd").write_text(bad, encoding="utf-8")
    sources = yaml.safe_load(ws["sources_path"].read_text(encoding="utf-8"))
    sources["documents"][1]["sha256"] = hashlib.sha256(bad.encode()).hexdigest()
    ws["sources_path"].write_text(yaml.safe_dump(sources), encoding="utf-8")
    with pytest.raises(svd.SvdError):
        registers.build_part("ESP32-S3", **ws)
    assert {p.name: p.read_bytes() for p in part_dir.iterdir()} == before


def test_m15_build_part_deterministic_and_no_path_leak(tmp_path):
    """M15 / AC2 determinism + leaks: two runs into different out dirs give byte-identical files, and no local
    path (tmp dirs, chunk file paths) is written into them."""
    _, registers = _mods()
    ws = _workspace(tmp_path)
    registers.build_part("ESP32-S3", **ws)
    registers.build_part("ESP32-S3", **dict(ws, out_dir=tmp_path / "out2"))
    for name in ("registers.json", "crosscheck.json"):
        a = (ws["out_dir"] / "ESP32-S3" / name).read_bytes()
        b = (tmp_path / "out2" / "ESP32-S3" / name).read_bytes()
        assert a == b, name
        assert str(tmp_path).encode() not in a and str(Path.home()).encode() + b"/" not in a


def test_m16_build_part_unknown_part_or_no_svd_entry(tmp_path):
    """M16 / fail loudly: a part with no `svd` entry in sources.yaml raises ValueError and writes nothing."""
    _, registers = _mods()
    ws = _workspace(tmp_path)
    with pytest.raises(ValueError):
        registers.build_part("LPC55S69", **ws)
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*"))


def test_m17_malformed_chunk_jsonl_raises(tmp_path):
    """M17 / fail loudly: a broken JSONL line in a chunk file raises ValueError (no silent skip), nothing written."""
    _, registers = _mods()
    ws = _workspace(tmp_path)
    ws["chunk_paths"][0].write_text('{"chunk_id": "x"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        registers.build_part("ESP32-S3", **ws)
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*.json"))


# ----------------------------------------------------------------------------------------------- T13 L1 type classes

BAD_STR = [None, 1, True, b"ESP32-S3", ["ESP32-S3"], 1.0]
BAD_DICT = [None, [], "x", 1, True, ()]
BAD_CHUNKS = [None, "chunks", {"a": 1}, 1, True, (), [None], ["chunk"], [1]]


@pytest.mark.parametrize("bad", BAD_DICT + [{"peripherals": "x"}])
def test_t13_build_registers_device_types(tmp_path, bad):
    """T13 / L1: build_registers needs a Device (a dict or anything else is refused)."""
    _, registers = _mods()
    with pytest.raises(TYPE_ERRORS):
        registers.build_registers(bad, source=dict(SOURCE))


@pytest.mark.parametrize("bad", BAD_DICT)
def test_t13_build_registers_source_types(tmp_path, bad):
    """T13 / L1: source must be a dict."""
    _, registers = _mods()
    dev = _device(tmp_path)
    with pytest.raises(TYPE_ERRORS):
        registers.build_registers(dev, source=bad)


@pytest.mark.parametrize("arg,bad", [("registers", b) for b in BAD_DICT] + [("chunks", b) for b in BAD_CHUNKS]
                         + [("part", b) for b in BAD_STR])
def test_t13_crosscheck_types(tmp_path, arg, bad):
    """T13 / L1: crosscheck(registers: dict, chunks: list[dict], part: str) refuses every other type class, including
    a str for chunks (would iterate characters), a tuple, and non-dict list items."""
    _, registers = _mods()
    kw = {"registers": _built(tmp_path), "chunks": [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)],
          "part": "ESP32-S3"}
    kw[arg] = bad
    with pytest.raises(TYPE_ERRORS):
        registers.crosscheck(kw["registers"], kw["chunks"], part=kw["part"])


@pytest.mark.parametrize("arg,bad", [("registers", b) for b in BAD_DICT] + [("peripheral", b) for b in BAD_STR]
                         + [("register", b) for b in BAD_STR])
def test_t13_lookup_types(tmp_path, arg, bad):
    """T13 / L1: lookup(registers: dict, peripheral: str, register: str): wrong types are TypeError/ValueError,
    not a KeyError 'not found'."""
    _, registers = _mods()
    kw = {"registers": _built(tmp_path), "peripheral": "FOO0", "register": "CTRL"}
    kw[arg] = bad
    with pytest.raises(TYPE_ERRORS):
        registers.lookup(kw["registers"], kw["peripheral"], kw["register"])


@pytest.mark.parametrize("arg,bad", [("part", b) for b in BAD_STR]
                         + [("sources_path", b) for b in (1, True, b"s.yaml", ["s.yaml"])]
                         + [("raw_dir", b) for b in (1, True, b"raw", None)]
                         + [("out_dir", b) for b in (1, True, b"out", None)]
                         + [("chunk_paths", b) for b in ("a.jsonl", 1, True, ("a.jsonl",), [1], [None], [b"a.jsonl"])])
def test_t13_build_part_types(tmp_path, arg, bad):
    """T13 / L1: build_part refuses wrong types for every argument (a single str for chunk_paths, a tuple, list
    items that are not paths) before writing anything."""
    _, registers = _mods()
    ws = _workspace(tmp_path)
    kw = dict(ws)
    part = "ESP32-S3"
    if arg == "part":
        part = bad
    else:
        kw[arg] = bad
    with pytest.raises(TYPE_ERRORS):
        registers.build_part(part, **kw)
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*.json"))


# ----------------------------------------------------------------------------------------------- T13 CLI

@pytest.fixture
def cli(tmp_path, monkeypatch):
    """Factory: main() with build_part forced onto a temp workspace (the default paths point at the real repo data).
    The module import happens when the test calls it (Appendix B: a red test FAILS, never ERRORs in setup)."""
    def make():
        _, registers = _mods()
        ws = _workspace(tmp_path)
        real = registers.build_part
        calls = []

        def wrapped(part, **kw):
            calls.append(part)
            kw.update(sources_path=ws["sources_path"], raw_dir=ws["raw_dir"], out_dir=ws["out_dir"])
            return real(part, **kw)

        monkeypatch.setattr(registers, "build_part", wrapped)
        monkeypatch.setattr(registers, "STRUCTURED_DIR", ws["out_dir"], raising=False)
        return registers, ws, calls
    return make


def test_t13_cli_success_report_line(cli, capsys):
    """T13 / AC5: `--part ESP32-S3 --chunks F` exits 0 and prints the report line with the right numbers."""
    registers, ws, calls = cli()
    rc = registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])])
    out = capsys.readouterr().out
    assert rc == 0 and calls == ["ESP32-S3"]
    m = REPORT_LINE.search(out)
    assert m, out
    n_regs = len(re.findall(r"<register>", MAIN_REGS)) + 1   # KEY[%s] x2
    n_fields = len(re.findall(r"<field>", MAIN_REGS)) + 1
    assert tuple(int(x) for x in m.groups()) == (2, n_regs, n_fields, 1, 0, n_regs - 1, 0, 0)


def test_t13_cli_checksum_error_exit_1(cli, capsys):
    """T13 / AC5: ChecksumError -> exit 1 with a message (no traceback), nothing written."""
    registers, ws, _ = cli()
    data = yaml.safe_load(ws["sources_path"].read_text(encoding="utf-8"))
    data["documents"][1]["sha256"] = "0" * 64
    ws["sources_path"].write_text(yaml.safe_dump(data), encoding="utf-8")
    rc = registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])])
    err = capsys.readouterr()
    assert rc == 1 and "Traceback" not in err.err + err.out
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*.json"))


def test_t13_cli_svd_error_exit_1(cli, capsys):
    """T13 / AC5: SvdError -> exit 1."""
    registers, ws, _ = cli()
    bad = "<device></device>"
    (ws["raw_dir"] / "acme.svd").write_text(bad, encoding="utf-8")
    data = yaml.safe_load(ws["sources_path"].read_text(encoding="utf-8"))
    data["documents"][1]["sha256"] = hashlib.sha256(bad.encode()).hexdigest()
    ws["sources_path"].write_text(yaml.safe_dump(data), encoding="utf-8")
    assert registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])]) == 1


@pytest.mark.parametrize("argv", [[], ["--part"], ["--part", "ESP32-S3", "--all"], ["--bogus"]])
def test_t13_cli_usage_errors_exit_2(cli, argv):
    """T13 / AC5: argparse errors (no part, both --part and --all, unknown option, part not in the choices) exit 2
    and never build."""
    registers, _, calls = cli()
    with pytest.raises(SystemExit) as e:
        registers.main(argv)
    assert e.value.code == 2 and calls == []


def test_t13_cli_argv_type(cli):
    """T13 / L1: main(argv) with a str instead of a list is refused (no character-by-character parsing, no build)."""
    registers, _, calls = cli()
    try:
        rc = registers.main("--part ESP32-S3")
    except (TypeError, ValueError, SystemExit) as exc:
        rc = getattr(exc, "code", 2)
    assert rc != 0 and calls == []


def test_t13_cli_unknown_part_fails(cli, capsys):
    """T13 / AC5: a part outside ESP32-S3|LPC55S69 fails (argparse exit 2, or exit 1 via ValueError) and writes
    nothing."""
    registers, ws, _ = cli()
    try:
        rc = registers.main(["--part", "ATMEGA328", "--chunks", str(ws["chunk_paths"][0])])
    except SystemExit as exc:
        rc = exc.code
    assert rc in (1, 2)
    assert not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*.json"))


# ----------------------------------------------------------------------------------------------- Verify regressions
# V1-1 / V1-2 on the build_part and CLI paths, and V1-3 (a malformed chunk or registers dict must raise ValueError with
# a clear message; the CLI prints `error: ...` and exits 1, no traceback). Contract from the Orchestrator, within
# AC1/AC5 fail loudly.

import subprocess  # noqa: E402
import sys  # noqa: E402


def _reregister(ws: dict, data: bytes) -> None:
    """Put `data` in the workspace as the SVD and register its real sha256 (so the checksum gate passes)."""
    (ws["raw_dir"] / "acme.svd").write_bytes(data)
    sources = yaml.safe_load(ws["sources_path"].read_text(encoding="utf-8"))
    sources["documents"][1]["sha256"] = hashlib.sha256(data).hexdigest()
    ws["sources_path"].write_text(yaml.safe_dump(sources), encoding="utf-8")


def _nothing_written(ws: dict) -> bool:
    return not ws["out_dir"].exists() or not any(ws["out_dir"].rglob("*.json"))


_UTF16_DTD = ('<!DOCTYPE device [<!ENTITY e "EXPANDED-ENTITY">]>', "&e;")


def _utf16_dtd_svd() -> bytes:
    xml = MAIN_XML.replace('encoding="UTF-8"', 'encoding="UTF-16"', 1)
    xml = xml.replace("?>", "?>\n" + _UTF16_DTD[0], 1).replace("<description>", f"<description>{_UTF16_DTD[1]}", 1)
    return b"\xff\xfe" + xml.encode("utf-16-le")


def test_a9_build_part_utf16_dtd_raises_nothing_written(tmp_path):
    """A9 / V1-1 on the build_part path: a UTF-16 SVD with a DOCTYPE/ENTITY declaration and a registered checksum
    raises SvdError and writes nothing."""
    svd, registers = _mods()
    ws = _workspace(tmp_path)
    _reregister(ws, _utf16_dtd_svd())
    with pytest.raises(svd.SvdError):
        registers.build_part("ESP32-S3", **ws)
    assert _nothing_written(ws)


def test_a10_cli_utf16_dtd_exit_1(cli, capsys):
    """A10 / V1-1 on the CLI path: exit 1 with `error:` on stderr, no traceback, nothing written."""
    registers, ws, _ = cli()
    _reregister(ws, _utf16_dtd_svd())
    rc = registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])])
    err = capsys.readouterr()
    assert rc == 1 and "error:" in err.err and "Traceback" not in err.err + err.out
    assert _nothing_written(ws)


_CHILD = r"""
import json, sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
except (ImportError, ValueError, OSError):
    pass
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ingest import registers, svd
ws = json.loads(sys.argv[3])
kw = dict(sources_path=Path(ws["sources_path"]), raw_dir=Path(ws["raw_dir"]), out_dir=Path(ws["out_dir"]))
try:
    if sys.argv[2] == "build_part":
        registers.build_part("ESP32-S3", chunk_paths=[Path(ws["chunk"])], **kw)
        print("BUILT")
    else:
        real = registers.build_part
        registers.build_part = lambda part, **k: real(part, **dict(k, **kw))
        print("RC", registers.main(["--part", "ESP32-S3", "--chunks", ws["chunk"]]))
except svd.SvdError as exc:
    print("SVDERROR", str(exc)[:200])
except BaseException as exc:
    print("ESCAPED", type(exc).__name__)
"""


@pytest.mark.parametrize("path", ["build_part", "cli"])
@pytest.mark.parametrize("case", ["dim_4e9", "nested_2e6"])
def test_a11_huge_dim_on_build_part_and_cli(tmp_path, path, case):
    """A11 / V1-2 on the build_part and CLI paths (child process, 1 GiB address space where supported, 30 s):
    build_part raises SvdError; the CLI exits 1 with `error:`; no MemoryError escapes, nothing written."""
    big = {"dim_4e9": reg("R%s", "0x0", None, extra="<dim>4000000000</dim><dimIncrement>4</dimIncrement>"),
           "nested_2e6": ("<cluster><name>C[%s]</name><dim>1000</dim><dimIncrement>0x10000</dimIncrement>"
                          "<addressOffset>0x0</addressOffset><cluster><name>D[%s]</name><dim>1000</dim>"
                          "<dimIncrement>0x10</dimIncrement><addressOffset>0x0</addressOffset>"
                          + reg("R%s", "0x0", None, extra=dim(2, "0x4")) + "</cluster></cluster>")}[case]
    ws = _workspace(tmp_path)
    _reregister(ws, device(periph("FOO0", "0x60000000", big, group="FOO")).encode("utf-8"))
    arg = json.dumps({"sources_path": str(ws["sources_path"]), "raw_dir": str(ws["raw_dir"]),
                      "out_dir": str(ws["out_dir"]), "chunk": str(ws["chunk_paths"][0])})
    try:
        res = subprocess.run([sys.executable, "-I", "-c", _CHILD, str(ROOT), path, arg], capture_output=True,
                             text=True, timeout=30)
        out = (res.stdout.strip().splitlines() or [f"NO OUTPUT {res.stderr[-200:]}"])[-1]
    except subprocess.TimeoutExpired:
        out, res = "TIMEOUT", None
    if path == "build_part":
        assert out.startswith("SVDERROR"), out
    else:
        assert out == "RC 1" and "error:" in res.stderr and "Traceback" not in res.stderr, (out, res and res.stderr)
    assert _nothing_written(ws)


# --- V1-3: malformed chunks and registers dicts -> ValueError ------------------------------------------------------

def _bad_chunk(case: str) -> dict:
    ch = esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)
    text = _chunk("t1", text="FOO_CTRL_REG is set first.")
    if case == "register_chunk_without_chunk_type":
        del ch["chunk_type"]
    elif case == "text_chunk_without_chunk_type":
        del text["chunk_type"]
        return text
    elif case.startswith("chunk_type_"):
        ch["chunk_type"] = {"chunk_type_none": None, "chunk_type_int": 1, "chunk_type_list": ["register"]}[case]
    elif case.startswith("register_name_"):
        ch["register_name"] = {"register_name_int": 1, "register_name_bool": True, "register_name_bytes": b"FOO",
                               "register_name_list": ["FOO_CTRL_REG"], "register_name_empty": ""}[case]
    elif case == "register_chunk_without_register_name":
        del ch["register_name"]
    elif case == "register_address_int":
        ch["register_address"] = 0
    elif case == "page_start_bool":
        ch["page_start"] = True
    elif case == "section_path_str":
        ch["section_path"] = "26.7 Registers"
    elif case == "text_none":
        ch["text"] = None
    return ch


BAD_CHUNK_CASES = ["register_chunk_without_chunk_type", "text_chunk_without_chunk_type", "chunk_type_none",
                   "chunk_type_int", "chunk_type_list", "register_name_int", "register_name_bool",
                   "register_name_bytes", "register_name_list", "register_name_empty",
                   "register_chunk_without_register_name", "register_address_int", "page_start_bool",
                   "section_path_str", "text_none"]


@pytest.mark.parametrize("case", BAD_CHUNK_CASES)
def test_a12_crosscheck_malformed_chunk_raises_valueerror(tmp_path, case):
    """A12 / V1-3, AC3/AC5 fail loudly: a malformed chunk (chunk_type missing or not a str, register_name of the
    wrong type or empty or missing on a register chunk, wrong-typed address/pages/section path/text) raises
    ValueError with a message naming the chunk, never KeyError/TypeError, and is never skipped."""
    regs = _built(tmp_path)
    with pytest.raises(ValueError, match=r"chunk"):
        _xc(regs, [esp_chunk("ok", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES), _bad_chunk(case)])


def _bad_registers(regs: dict, case: str) -> dict:
    regs = copy.deepcopy(regs)
    if case == "no_peripherals_key":
        del regs["peripherals"]
    elif case == "peripheral_without_name":
        del regs["peripherals"][0]["name"]
    elif case == "peripheral_without_registers":
        del regs["peripherals"][0]["registers"]
    elif case == "registers_not_a_list":
        regs["peripherals"][0]["registers"] = "CTRL"
    elif case == "register_without_name":
        del regs["peripherals"][0]["registers"][0]["name"]
    elif case == "register_without_offset":
        for r in regs["peripherals"][0]["registers"]:
            del r["offset"]
    elif case == "register_without_fields":
        for r in regs["peripherals"][0]["registers"]:
            del r["fields"]
    return regs


BAD_REGS_CASES = ["no_peripherals_key", "peripheral_without_name", "peripheral_without_registers",
                  "registers_not_a_list", "register_without_name", "register_without_offset",
                  "register_without_fields"]


@pytest.mark.parametrize("case", BAD_REGS_CASES)
def test_a13_crosscheck_malformed_registers_dict_raises_valueerror(tmp_path, case):
    """A13 / V1-3: crosscheck with a malformed registers dict (missing keys, wrong container types) raises
    ValueError, never KeyError/TypeError."""
    regs = _bad_registers(_built(tmp_path), case)
    with pytest.raises(ValueError):
        _xc(regs, [esp_chunk("c1", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES)])


@pytest.mark.parametrize("case", ["no_peripherals_key", "peripheral_without_registers", "registers_not_a_list",
                                  "register_without_offset"])
def test_a14_lookup_malformed_registers_dict_raises_valueerror(tmp_path, case):
    """A14 / V1-3 on the other registers-dict entry point: lookup with a malformed dict raises ValueError, which a
    caller can tell apart from the KeyError of a name that is simply not there (T11)."""
    _, registers = _mods()
    regs = _bad_registers(_built(tmp_path), case)
    with pytest.raises(ValueError):
        registers.lookup(regs, "FOO0", "CTRL")


@pytest.mark.parametrize("case", ["register_chunk_without_chunk_type", "text_chunk_without_chunk_type",
                                  "chunk_type_none", "register_name_int", "register_name_list", "section_path_str"])
def test_a15_build_part_malformed_chunk_row_raises_nothing_written(tmp_path, case):
    """A15 / V1-3 on the build_part path: a chunk JSONL row with a malformed chunk raises ValueError and writes
    nothing."""
    _, registers = _mods()
    ws = _workspace(tmp_path, chunks=[esp_chunk("ok", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES), _bad_chunk(case)])
    with pytest.raises(ValueError):
        registers.build_part("ESP32-S3", **ws)
    assert _nothing_written(ws)


@pytest.mark.parametrize("case", ["register_chunk_without_chunk_type", "text_chunk_without_chunk_type",
                                  "chunk_type_none", "register_name_int", "register_name_list", "section_path_str"])
def test_a16_cli_malformed_chunk_row_exit_1_no_traceback(cli, capsys, case):
    """A16 / V1-3, AC5 on the CLI path: a malformed chunk row gives exit 1 and `error: ...` on stderr, no
    traceback (no exception escapes main), nothing written."""
    registers, ws, _ = cli()
    rows = [esp_chunk("ok", "FOO_CTRL_REG", "0x0000", ESP_CTRL_LINES), _bad_chunk(case)]
    ws["chunk_paths"][0].write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    rc = registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])])
    err = capsys.readouterr()
    assert rc == 1 and err.err.startswith("error:") and "Traceback" not in err.err + err.out
    assert _nothing_written(ws)


# --- CR-2 (V1-2 class) on the build_part and CLI paths ------------------------------------------------------------

_CR2_BAD = {
    "size_65": reg("R", "0x0", None, size="65"),
    "reset_value_33_bits": reg("R", "0x0", None, extra="<resetValue>0x100000000</resetValue>"),
    "reset_mask_9_bits_in_8": reg("R", "0x0", None, size="8",
                                  extra="<resetValue>0x0</resetValue><resetMask>0x1FF</resetMask>"),
}


@pytest.mark.parametrize("case", sorted(_CR2_BAD))
def test_a22_build_part_size_or_reset_out_of_bounds_raises(tmp_path, case):
    """A22 / CR-2, V1-2 on the build_part path: a register size outside 1..64 or a reset value/mask wider than the
    register (checksum registered) raises SvdError and writes nothing."""
    svd, registers = _mods()
    ws = _workspace(tmp_path)
    _reregister(ws, device(periph("FOO0", "0x60000000", _CR2_BAD[case], group="FOO")).encode("utf-8"))
    with pytest.raises(svd.SvdError):
        registers.build_part("ESP32-S3", **ws)
    assert _nothing_written(ws)


@pytest.mark.parametrize("case", sorted(_CR2_BAD))
def test_a23_cli_size_or_reset_out_of_bounds_exit_1(cli, capsys, case):
    """A23 / CR-2, V1-2 on the CLI path: exit 1 with `error:` on stderr, no traceback, nothing written."""
    registers, ws, _ = cli()
    _reregister(ws, device(periph("FOO0", "0x60000000", _CR2_BAD[case], group="FOO")).encode("utf-8"))
    rc = registers.main(["--part", "ESP32-S3", "--chunks", str(ws["chunk_paths"][0])])
    err = capsys.readouterr()
    assert rc == 1 and err.err.startswith("error:") and "Traceback" not in err.err + err.out
    assert _nothing_written(ws)


@pytest.mark.parametrize("path", ["build_part", "cli"])
@pytest.mark.parametrize("level", ["register", "device"])
def test_a24_huge_size_on_build_part_and_cli(tmp_path, path, level):
    """A24 / CR-2, V1-2 on the build_part and CLI paths (child process, 1 GiB address space where supported, 30 s):
    size 0xFFFFFFFFFFFF (own or device-level) gives SvdError / exit 1 with `error:`; no MemoryError escapes, nothing
    written."""
    huge = "0xFFFFFFFFFFFF"
    if level == "register":
        xml = device(periph("FOO0", "0x60000000", reg("R", "0x0", None, size=huge), group="FOO"))
    else:
        xml = device(periph("FOO0", "0x60000000", reg("R", "0x0", None, size=None), group="FOO"),
                     "  <size>" + huge + "</size>\n  <resetValue>0x0</resetValue>\n")
    ws = _workspace(tmp_path)
    _reregister(ws, xml.encode("utf-8"))
    arg = json.dumps({"sources_path": str(ws["sources_path"]), "raw_dir": str(ws["raw_dir"]),
                      "out_dir": str(ws["out_dir"]), "chunk": str(ws["chunk_paths"][0])})
    try:
        res = subprocess.run([sys.executable, "-I", "-c", _CHILD, str(ROOT), path, arg], capture_output=True,
                             text=True, timeout=30)
        out = (res.stdout.strip().splitlines() or [f"NO OUTPUT {res.stderr[-200:]}"])[-1]
    except subprocess.TimeoutExpired:
        out, res = "TIMEOUT", None
    if path == "build_part":
        assert out.startswith("SVDERROR"), out
    else:
        assert out == "RC 1" and "error:" in res.stderr and "Traceback" not in res.stderr, (out, res and res.stderr)
    assert _nothing_written(ws)


# --- Amendment 2, R1-1 (AC3/L3): PDF per-field reset cells -------------------------------------------------------
# Contract (plan §10 amendment 2): `0x`/`0X` -> hex; plain digits (leading zeros allowed) -> decimal; anything else
# (`NA`, `-`, empty, text) -> "not compared" (L3); the cross-check never raises on a reset cell. The field itself is
# always recognized (never reported missing because of its reset cell). One NXP register FOO0.CTRL, field VAL 7:0,
# whose SVD reset is `svd`; the PDF line is `- Bits 7:0, VAL (reset <cell>): ...`.

_R11 = {  # case id: (PDF reset cell, SVD reset of VAL, expected: "match" | "mismatch" | "not_compared")
    "hex_lower_0x1F": ("0x1F", 0x1F, "match"),
    "hex_upper_0X1F": ("0X1F", 0x1F, "match"),
    "leading_zero_01": ("01", 1, "match"),
    "leading_zeros_007": ("007", 7, "match"),
    "decimal_10": ("10", 10, "match"),
    "decimal_not_octal_010_vs_8": ("010", 8, "mismatch"),
    "hex_not_decimal_0x10_vs_10": ("0x10", 10, "mismatch"),
    "decimal_not_hex_10_vs_16": ("10", 16, "mismatch"),
    "NA": ("NA", 1, "not_compared"),
    "dash": ("-", 1, "not_compared"),
    "empty": ("", 1, "not_compared"),
    "n/a": ("n/a", 1, "not_compared"),
    "text_with_parens_1_RW": ("1 (R/W)", 1, "not_compared"),
}
_R11_GREEN_NOW = {"hex_lower_0x1F", "decimal_10", "hex_not_decimal_0x10_vs_10", "decimal_not_hex_10_vs_16", "NA",
                  "dash", "empty", "n/a"}


def _r11_xml(svd_reset: int) -> str:
    body = reg("CTRL", "0x0", field("VAL", 0, 8), extra=f"<resetValue>{hex(svd_reset)}</resetValue>")
    return device(periph("FOO0", "0x40086000", body, group="FOO"))


def _r11_chunk(cell: str) -> dict:
    return nxp_chunk("acme-um-00010", "CTRL", "0x000",
                     [f"- Bits 7:0, VAL (reset {cell}): Value.",
                      "- Bits 31:8: Reserved. Read value is undefined, only zero should be written."])


def _r11_check(report: dict, case: str) -> None:
    cell, svd_reset, want = _R11[case]
    e = _entry(report, "FOO0", "CTRL")
    diffs = e.get("differences", [])
    assert not [d for d in diffs if d.get("item") != "reset"], f"{case}: field/offset differences {diffs}"
    resets = [d for d in diffs if d.get("item") == "reset" and d.get("field") == "VAL"]
    skipped = [n for n in e.get("not_compared", []) if n.get("field") == "VAL" and n.get("what") == "reset"]
    if want == "match":
        assert e["status"] == "match" and not resets and not skipped, (case, e)
    elif want == "mismatch":
        assert e["status"] == "mismatch" and len(resets) == 1 and not skipped, (case, e)
        assert _int(resets[0]["svd"]) == svd_reset, resets
    else:
        assert e["status"] == "match" and not resets and len(skipped) == 1, (case, e)
    c = _counts(report)
    assert (c["pdf_only"], c["ambiguous"]) == (0, 0)


@pytest.mark.parametrize("case", sorted(_R11))
def test_a26_r1_1_pdf_reset_cells_crosscheck(tmp_path, case):
    """A26 / amendment 2 R1-1, AC3/L3 (crosscheck): every reset cell form compares with an explicit base (0x/0X hex,
    plain digits decimal with leading zeros) or is reported "not compared"; crosscheck never raises. Cases in
    _R11_GREEN_NOW already pass on the current code (class members); the others are red."""
    regs = _built(tmp_path, _r11_xml(_R11[case][1]))
    _, report = _xc(regs, [_r11_chunk(_R11[case][0])], part="LPC55S69")
    _r11_check(report, case)


def _r11_workspace(tmp_path: Path, case: str) -> dict:
    ws = _workspace(tmp_path, _r11_xml(_R11[case][1]), chunks=[_r11_chunk(_R11[case][0])])
    sources = yaml.safe_load(ws["sources_path"].read_text(encoding="utf-8"))
    sources["documents"][1]["part"] = "LPC55S69"
    ws["sources_path"].write_text(yaml.safe_dump(sources), encoding="utf-8")
    return ws


@pytest.mark.parametrize("case", sorted(_R11))
def test_a26_r1_1_pdf_reset_cells_build_part(tmp_path, case):
    """A26 / amendment 2 R1-1, AC3/AC5 (build_part, checksum registered): the run completes, both files are written,
    and crosscheck.json reports the cell as compared (hex/decimal) or not compared."""
    _, registers = _mods()
    ws = _r11_workspace(tmp_path, case)
    stats = registers.build_part("LPC55S69", **ws)
    assert isinstance(stats, dict)
    report = json.loads((ws["out_dir"] / "LPC55S69" / "crosscheck.json").read_text(encoding="utf-8"))
    _r11_check(report, case)


@pytest.mark.parametrize("case", sorted(_R11))
def test_a26_r1_1_pdf_reset_cells_cli(tmp_path, monkeypatch, capsys, case):
    """A26 / amendment 2 R1-1, AC5 (CLI): `--part LPC55S69 --chunks F` exits 0 with the report line for every reset
    cell form, never `error:`; crosscheck.json carries the expected outcome."""
    _, registers = _mods()
    ws = _r11_workspace(tmp_path, case)
    real = registers.build_part
    monkeypatch.setattr(registers, "build_part", lambda part, **kw: real(part, **{
        **kw, "sources_path": ws["sources_path"], "raw_dir": ws["raw_dir"], "out_dir": ws["out_dir"]}))
    rc = registers.main(["--part", "LPC55S69", "--chunks", str(ws["chunk_paths"][0])])
    out = capsys.readouterr()
    assert rc == 0 and REPORT_LINE.search(out.out) and "error:" not in out.err, (rc, out.err[-300:])
    report = json.loads((ws["out_dir"] / "LPC55S69" / "crosscheck.json").read_text(encoding="utf-8"))
    _r11_check(report, case)


# --- Amendment 2, R1-4 (AC2): register-level numbers are "0x…" strings in the exact current format ----------------
# Format checked first on both real outputs (Tester, 2026-12-17: ESP 54 base / 4,000 registers, NXP 96 / 2,654): base
# address, reset_value, reset_mask and lookup address are "0x" + at least 8 uppercase hex digits (zero-padded);
# offset is "0x" + at least 4 uppercase hex digits; size, bit_offset, bit_width and enum values are ints; field reset
# is an int or null; bits is a str.

def _hex8(v: int) -> str:
    return f"0x{v:08X}"


def _hex4(v: int) -> str:
    return f"0x{v:04X}"


def _assert_r14_format(regs: dict) -> None:
    for p in regs["peripherals"]:
        assert type(p["base_address"]) is str and p["base_address"] == _hex8(int(p["base_address"], 16)), p["name"]
        for r in p["registers"]:
            where = f"{p['name']}.{r['name']}"
            for key, fmt in (("offset", _hex4), ("reset_value", _hex8), ("reset_mask", _hex8)):
                v = r[key]
                assert type(v) is str and re.fullmatch(r"0x[0-9A-F]+", v) and v == fmt(int(v, 16)), (where, key, v)
            assert type(r["size"]) is int, where
            for f in r["fields"]:
                assert type(f["bit_offset"]) is int and type(f["bit_width"]) is int, (where, f["name"])
                assert type(f["bits"]) is str and (f["reset"] is None or type(f["reset"]) is int), (where, f["name"])
                assert all(type(e["value"]) is int for e in f.get("enums", [])), (where, f["name"])


_R14_EXTRA = reg("WIDE64", "0x12345", field("V", 0, 64), size="64",
                 extra="<resetValue>0x100000000</resetValue><resetMask>0xFFFFFFFFFFFFFFFF</resetMask>")


def test_a27_r1_4_register_numbers_are_hex_strings_exact_format(tmp_path):
    """A27 / amendment 2 R1-4, AC2 + amendment 1 (d) (GREEN characterization: the current format, pinned): exact str
    "0x…" values with the real outputs' padding and case, including an offset above 0xFFFF and a 64-bit reset."""
    xml = device(periph("FOO0", "0x60000000", MAIN_REGS + _R14_EXTRA, group="FOO")
                 + periph("FOO1", "0x60010000", None, derived="FOO0", description="FOO1 instance"))
    regs = _built(tmp_path, xml)
    _assert_r14_format(regs)
    foo0 = _per(regs, "FOO0")
    assert foo0["base_address"] == "0x60000000" and _per(regs, "FOO1")["base_address"] == "0x60010000"
    ctrl, masked = _reg(foo0, "CTRL"), _reg(foo0, "MASKED")
    assert (ctrl["offset"], ctrl["reset_value"], ctrl["reset_mask"]) == ("0x0000", "0x0000001C", "0xFFFFFFFF")
    assert (masked["offset"], masked["reset_value"], masked["reset_mask"]) == ("0x0014", "0x000000A5", "0x0000000F")
    assert _reg(foo0, "KEY1")["offset"] == "0x0044"
    wide = _reg(foo0, "WIDE64")
    assert (wide["offset"], wide["reset_value"], wide["reset_mask"]) == ("0x12345", "0x100000000",
                                                                         "0xFFFFFFFFFFFFFFFF")


def test_a27_r1_4_lookup_address_and_written_file_format(tmp_path):
    """A27 / amendment 2 R1-4, AC2/AC3 (GREEN characterization): lookup's `address` (derived instance) is "0x" + 8
    uppercase hex digits, and registers.json written by build_part has the same exact formats as build_registers."""
    _, registers = _mods()
    regs = _built(tmp_path)
    hit = registers.lookup(regs, "FOO1", "MASKED")
    assert hit["address"] == "0x60010014" and type(hit["offset"]) is str and hit["offset"] == "0x0014"
    (tmp_path / "ws").mkdir()
    ws = _workspace(tmp_path / "ws")
    registers.build_part("ESP32-S3", **ws)
    written = json.loads((ws["out_dir"] / "ESP32-S3" / "registers.json").read_text(encoding="utf-8"))
    _assert_r14_format(written)
    assert _reg(_per(written, "FOO0"), "CTRL")["reset_value"] == "0x0000001C"


# --- Amendment 2, N-1 (AC1/AC2) in registers.json -----------------------------------------------------------------

def test_a28_n1_inherited_wide_mask_masked_in_registers_json(tmp_path):
    """A28 / amendment 2 N-1, AC1/AC2: an 8-bit register inheriting device resetValue 0x12345678 / resetMask
    0xFFFFFFFF gets reset_value "0x00000078" and reset_mask "0x000000FF" in registers.json, and its field reset is
    the masked value."""
    body = reg("R8", "0x0", field("F", 0, 8), size="8")
    xml = device(periph("FOO0", "0x40000000", body, group="FOO"),
                 "  <resetValue>0x12345678</resetValue>\n  <resetMask>0xFFFFFFFF</resetMask>\n")
    r = _reg(_per(_built(tmp_path, xml), "FOO0"), "R8")
    assert (r["size"], r["reset_value"], r["reset_mask"]) == (8, "0x00000078", "0x000000FF")
    assert _fld(r, "F")["reset"] == 0x78


# --- Amendment 2, R1-2 (AC4): the ESP SVD URL is pinned to a commit -------------------------------------------------

PINNED_ESP_SVD_URL = ("https://raw.githubusercontent.com/espressif/svd/be20aa12560889d6125d144cdb48cf615ac17628/"
                      "svd/esp32s3.svd")
ESP_SVD_SHA256 = "d7629249eba2ad660a960530d124966e9274c8228341380dd4102f251e879e17"


def test_a29_r1_2_esp_svd_url_pinned_and_sha_unchanged():
    """A29 / amendment 2 R1-2, AC4: the esp32s3-svd entry's url is exactly the commit-pinned raw URL, its sha256 is
    still the registered value (the Tester downloaded the pinned URL on 2026-12-17: 2,781,196 bytes, this sha256),
    the registry still loads, and a local copy, when present, hashes to it."""
    from ingest import download
    docs = yaml.safe_load((ROOT / "data" / "sources.yaml").read_text(encoding="utf-8"))["documents"]
    (esp,) = [d for d in docs if d.get("id") == "esp32s3-svd"]
    assert esp["url"] == PINNED_ESP_SVD_URL
    assert (esp["sha256"], esp["filename"], esp["doc_type"], esp["part"]) == (ESP_SVD_SHA256, "esp32s3.svd", "svd",
                                                                              "ESP32-S3")
    assert any(d["id"] == "esp32s3-svd" for d in download.load_sources(ROOT / "data" / "sources.yaml"))
    local = ROOT / "data" / "raw" / "esp32s3.svd"
    if local.is_file():
        assert hashlib.sha256(local.read_bytes()).hexdigest() == ESP_SVD_SHA256


# --- Amendment 2, R1-3: generated data/structured/<part>/ output is git-ignored, .gitkeep stays tracked -------------

def _check_ignore(path: str) -> int:
    return subprocess.run(["git", "check-ignore", "--no-index", "-q", path], cwd=ROOT, capture_output=True).returncode


@pytest.mark.parametrize("path", ["data/structured/ESP32-S3/registers.json", "data/structured/ESP32-S3/crosscheck.json",
                                  "data/structured/LPC55S69/registers.json", "data/structured/LPC55S69/crosscheck.json"])
def test_a30_r1_3_generated_structured_output_is_ignored(path):
    """A30 / amendment 2 R1-3: `.gitignore` ignores the generated data/structured/<part>/ files (git check-ignore
    --no-index, so the rule itself is tested, not tracking state)."""
    assert _check_ignore(path) == 0, f"{path} is not ignored by .gitignore"


def test_a30_r1_3_structured_gitkeep_stays_tracked():
    """A30 / amendment 2 R1-3 (GREEN control, guards an over-broad pattern): data/structured/.gitkeep is not matched
    by any ignore rule and is still tracked."""
    assert _check_ignore("data/structured/.gitkeep") == 1
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "data/structured/.gitkeep"], cwd=ROOT,
                             capture_output=True)
    assert tracked.returncode == 0
