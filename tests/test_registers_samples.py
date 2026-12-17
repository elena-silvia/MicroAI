"""Step 5 real-file tests (plan docs/plans/2026-12-15-registers, S1-S6). Marker `samples` (excluded by default).
Run: `python -m pytest -m samples tests/test_registers_samples.py`.

They read the git-ignored real files (never committed):
  - data/raw/esp32s3.svd                (sha256 d7629249...e879e17, Espressif SVD version 21)
  - data/raw/LPC55S69_cm33_core0.xml    (sha256 c456f5dd...dd2d995, NXP CMSIS pack)
  - data/parsed/esp32s3-trm__p935-960.json, data/parsed/lpc55s6x-um__p630-650.json (step-3 outputs; real chunks are
    generated in-test with ingest.chunk.chunk_document and the deterministic fake counter len(t)//4+1, default budget)
Every ground-truth value below was checked by the Tester against these files (test-report.md §Attack matrix):
  - ESP UART0 CONF0 has 27 fields (plan §3/S1 says 28: CR-1 item f), INT_CLR 20 write-only fields;
  - the real chunks carry register_name/register_address `UART_CONF0_REG`/`0x0020` (chunk_type register, p956-957,
    2 chunks), `UART_INT_CLR_REG`/`0x0010` (p954-955), and NXP `CFG`/`0x000` (chunk_type table, p640-642, 4 chunks,
    section path ending `34.6.1 USART configuration register`).
A missing or changed real file FAILS loudly (no skip). New modules are imported inside the tests (Appendix B).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import pytest

from tests.test_registers import REPORT_LINE, _counts, _entry, _int, count_registers_json, count_svd_xml

pytestmark = pytest.mark.samples

ROOT = Path(__file__).resolve().parents[1]
ESP_SVD = ROOT / "data" / "raw" / "esp32s3.svd"
NXP_SVD = ROOT / "data" / "raw" / "LPC55S69_cm33_core0.xml"
ESP_SHA = "d7629249eba2ad660a960530d124966e9274c8228341380dd4102f251e879e17"
NXP_SHA = "c456f5dd73883f75d3eda2d25bb90808f7233cbf8b470e5b05dc4091eef2d995"
ESP_PARSED = ROOT / "data" / "parsed" / "esp32s3-trm__p935-960.json"
NXP_PARSED = ROOT / "data" / "parsed" / "lpc55s6x-um__p630-650.json"

# Independent counts from the raw XML (Tester's own expansion; recomputed in S3 with count_svd_xml as well).
ESP_COUNTS = {"peripherals": 54, "registers": 4000, "fields": 10447, "enums": 0}
NXP_COUNTS = {"peripherals": 96, "registers": 2654, "fields": 9571, "enums": 22228}

_CACHE: dict = {}


def _need(path: Path, sha: str | None = None) -> Path:
    if not path.is_file():
        pytest.fail(f"real file missing: {path}")
    if sha and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        pytest.fail(f"real file changed: {path} (sha256 != {sha[:12]}...)")
    return path


def _source(sid: str, sha: str, revision: str) -> dict:
    return {"id": sid, "doc_type": "svd", "sha256": sha, "revision": revision}


def _regs(which: str) -> dict:
    key = ("regs", which)
    if key not in _CACHE:
        from ingest import registers, svd  # inside: new modules on Base (Appendix B)
        if which == "esp":
            dev = svd.load_svd(_need(ESP_SVD, ESP_SHA))
            _CACHE[key] = registers.build_registers(dev, source=_source("esp32s3-svd", ESP_SHA, "21"))
        else:
            dev = svd.load_svd(_need(NXP_SVD, NXP_SHA))
            _CACHE[key] = registers.build_registers(dev, source=_source("lpc55s69-svd", NXP_SHA, "1.0"))
    return copy.deepcopy(_CACHE[key])


def _chunks(which: str) -> list[dict]:
    key = ("chunks", which)
    if key not in _CACHE:
        from ingest import chunk
        path = _need(ESP_PARSED if which == "esp" else NXP_PARSED)
        wrapper = json.loads(path.read_text(encoding="utf-8"))
        _CACHE[key] = [c.to_dict() for c in chunk.chunk_document(wrapper, lambda t: len(t) // 4 + 1)]
    return copy.deepcopy(_CACHE[key])


def _per(regs, name):
    (p,) = [p for p in regs["peripherals"] if p["name"] == name]
    return p


def _reg(per, name):
    found = [r for r in per["registers"] if r["name"] == name]
    assert len(found) == 1, f"{per['name']}.{name}"
    return found[0]


def _fields(r) -> dict:
    return {f["name"]: f for f in r["fields"]}


def _alnum(s):
    return re.sub(r"[^A-Za-z0-9]", "", s)


# ----------------------------------------------------------------------------------------------- S1 ESP

def test_s1_esp_uart_conf0():
    """S1 / AC1/AC2: UART0 CONF0 offset 0x20, reset 0x1000001C, 27 fields (CR-1 f), bits and per-field resets as in
    TRM p956 (BIT_NUM 3, STOP_BIT_NUM 1, MEM_CLK_EN 1)."""
    conf0 = _reg(_per(_regs("esp"), "UART0"), "CONF0")
    assert _int(conf0["offset"]) == 0x20 and _int(conf0["reset_value"]) == 0x1000001C
    fs = _fields(conf0)
    assert len(conf0["fields"]) == 27
    got = {n: (fs[n]["bits"], fs[n]["reset"]) for n in ("PARITY", "PARITY_EN", "BIT_NUM", "STOP_BIT_NUM", "SW_RTS",
                                                         "MEM_CLK_EN")}
    assert got == {"PARITY": ("0", 0), "PARITY_EN": ("1", 0), "BIT_NUM": ("3:2", 3), "STOP_BIT_NUM": ("5:4", 1),
                   "SW_RTS": ("6", 0), "MEM_CLK_EN": ("28", 1)}
    assert {f["access"] for f in conf0["fields"]} == {"read-write"}


def test_s1_esp_uart_instances_derived():
    """S1 / AC1/AC2: UART1/UART2 derive from UART0 at their own bases, no copied registers; lookup resolves."""
    from ingest import registers
    regs = _regs("esp")
    for name, base in (("UART1", 0x60010000), ("UART2", 0x6002E000)):
        p = _per(regs, name)
        assert (p["derived_from"], _int(p["base_address"]), p["registers"]) == ("UART0", base, [])
    assert _int(_per(regs, "UART0")["base_address"]) == 0x60000000
    assert _int(registers.lookup(regs, "UART1", "CONF0")["address"]) == 0x60010020


def test_s1_esp_int_clr_write_only_inherited_reset():
    """S1 / AC1: INT_CLR 0x10 has 20 write-only fields at bits 0-19; no own reset -> device 0 -> every field reset 0."""
    r = _reg(_per(_regs("esp"), "UART0"), "INT_CLR")
    assert _int(r["offset"]) == 0x10 and _int(r["reset_value"]) == 0 and _int(r["reset_mask"]) == 0xFFFFFFFF
    assert sorted(f["bit_offset"] for f in r["fields"]) == list(range(20))
    assert {f["access"] for f in r["fields"]} == {"write-only"} and {f["reset"] for f in r["fields"]} == {0}


def test_s1_esp_arrays_registers_and_fields():
    """S1 / AC1: AES KEY[%s] x8 -> KEY0..KEY7; RMT CH%s_RX_CONF0 dimIndex 4-7; RMT INT_RAW field dims (CR-1 a);
    AES IV_MEM[%s] registers have no fields."""
    regs = _regs("esp")
    aes, rmt = _per(regs, "AES"), _per(regs, "RMT")
    assert [_int(_reg(aes, f"KEY{i}")["offset"]) for i in range(8)] == [4 * i for i in range(8)]
    assert [_int(_reg(rmt, f"CH{i}_RX_CONF0")["offset"]) for i in range(4, 8)] == [0x30, 0x38, 0x40, 0x48]
    fs = _fields(_reg(rmt, "INT_RAW"))
    assert [fs[f"CH{i}_TX_END"]["bit_offset"] for i in range(4)] == [0, 1, 2, 3]
    assert [fs[f"CH{i}_RX_END"]["bit_offset"] for i in range(4, 8)] == [16, 17, 18, 19]
    assert not any("%s" in n for n in fs)
    assert _reg(aes, "IV_MEM0")["fields"] == []
    assert "21" in [str(v) for v in regs["source"].values()]


# ----------------------------------------------------------------------------------------------- S2 NXP

def test_s2_nxp_usart_cfg_enums():
    """S2 / AC1/AC2: USART0 CFG offset 0 reset 0; ENABLE "0" DISABLED/ENABLED; DATALEN "3:2" BIT_7/8/9;
    PARITYSEL "5:4" values 0/2/3."""
    cfg = _reg(_per(_regs("nxp"), "USART0"), "CFG")
    assert _int(cfg["offset"]) == 0 and _int(cfg["reset_value"]) == 0 and _int(cfg["reset_mask"]) == 0xFDDBFD
    fs = _fields(cfg)

    def ev(name):
        return [(e["name"], _int(e["value"])) for e in fs[name]["enums"]]

    assert fs["ENABLE"]["bits"] == "0" and ev("ENABLE") == [("DISABLED", 0), ("ENABLED", 1)]
    assert fs["DATALEN"]["bits"] == "3:2" and ev("DATALEN") == [("BIT_7", 0), ("BIT_8", 1), ("BIT_9", 2)]
    assert fs["PARITYSEL"]["bits"] == "5:4" and ev("PARITYSEL") == [("NO_PARITY", 0), ("EVEN_PARITY", 2),
                                                                   ("ODD_PARITY", 3)]
    assert {f["reset"] for f in cfg["fields"]} == {0}


def test_s2_nxp_derived_and_shared_address():
    """S2 / AC1: USART1 derived at 0x40087000 (lookup resolves CFG); FLEXCOMM0 shares USART0's 0x40086000."""
    from ingest import registers
    regs = _regs("nxp")
    u1 = _per(regs, "USART1")
    assert (u1["derived_from"], _int(u1["base_address"]), u1["registers"]) == ("USART0", 0x40087000, [])
    assert _int(registers.lookup(regs, "USART1", "CFG")["address"]) == 0x40087000
    assert _int(_per(regs, "FLEXCOMM0")["base_address"]) == _int(_per(regs, "USART0")["base_address"]) == 0x40086000


def test_s2_nxp_clusters_and_dims():
    """S2 / AC1: DMA0 CHANNEL[%s] x23 cluster (CFG/CTLSTAT/XFERCFG at 0x400 + i*0x10); PLU LUT[%s] x26 with
    LUT_INP_MUX%s x5 inside (nested dims); ADC0 CV%s with list dimIndex 1-4 (names not pinned for clusters, CR-1 c)."""
    regs = _regs("nxp")
    dma = {(_alnum(r["name"]), _int(r["offset"])) for r in _per(regs, "DMA0")["registers"]}
    for i in range(23):
        for name, off in (("CFG", 0), ("CTLSTAT", 4), ("XFERCFG", 8)):
            assert (f"CHANNEL{i}{name}", 0x400 + i * 0x10 + off) in dma
    assert not any(n.startswith("CHANNEL23") for n, _ in dma)
    plu = {(_alnum(r["name"]), _int(r["offset"])) for r in _per(regs, "PLU")["registers"]}
    for i in range(26):
        for j in range(5):
            assert (f"LUT{i}LUTINPMUX{j}", i * 0x20 + j * 4) in plu
    adc = _per(regs, "ADC0")
    assert [_int(_reg(adc, f"CV{i}")["offset"]) for i in (1, 2, 3, 4)] == [0x200, 0x204, 0x208, 0x20C]
    assert _per(regs, "DMA1")["derived_from"] == "DMA0"


def test_s2_nxp_alternate_groups_mwv_access():
    """S2 / AC1: alternate groups kept (two PRINCE views at 0x30), modifiedWriteValues oneToClear (ADC0 TSTAT),
    access read-writeOnce kept (SYSCTL FCCTRLSEL%s.SCKINSEL)."""
    regs = _regs("nxp")
    scratch = _per(regs, "FLASH_CFPA_SCRATCH")
    a, b = _reg(scratch, "PRINCE_REGION0_IV_CODE0"), _reg(scratch, "PRINCE_REGION0_IV_HEADER0")
    assert (a["alternate_group"], _int(a["offset"])) == ("PRINCE_REGION0_IV_CODE", 0x30)
    assert (b["alternate_group"], _int(b["offset"])) == ("PRINCE_REGION0_IV_CODE_CORE", 0x30)
    tstat = _reg(_per(regs, "ADC0"), "TSTAT")
    assert _fields(tstat)["TEXC_NUM"].get("modified_write_values") == "oneToClear"
    sysctl = _per(regs, "SYSCTL")
    for i in range(8):
        r = _reg(sysctl, f"FCCTRLSEL{i}")
        assert _int(r["offset"]) == 0x40 + 4 * i and _fields(r)["SCKINSEL"]["access"] == "read-writeOnce"
    n_alt = sum(r["alternate_group"] is not None for p in regs["peripherals"] for r in p["registers"])
    assert n_alt >= 376


# ----------------------------------------------------------------------------------------------- S3 nothing lost

@pytest.mark.parametrize("which", ["esp", "nxp"])
def test_s3_counts_equal_independent_count(which):
    """S3 / AC2 / L4: peripherals, registers, fields and enums in registers.json (after expansion) equal the
    Tester's independent count from the raw XML, and every field/enum key is present exactly once."""
    path, sha, known = (ESP_SVD, ESP_SHA, ESP_COUNTS) if which == "esp" else (NXP_SVD, NXP_SHA, NXP_COUNTS)
    want = count_svd_xml(_need(path, sha).read_text(encoding="utf-8"))
    assert {k: want[k] for k in known} == known
    got = count_registers_json(_regs(which))
    for k in ("peripherals", "registers", "fields", "enums", "alternate"):
        assert got[k] == want[k], (k, got[k], want[k])
    assert got["register_keys"] == want["register_keys"]
    assert got["field_keys"] == want["field_keys"]
    assert got["enum_keys"] == want["enum_keys"]


# ----------------------------------------------------------------------------------------------- S4 cross-check

def _ids(chunks, name):
    return sorted(c["chunk_id"] for c in chunks if c["register_name"] == name)


def test_s4_real_chunk_shapes():
    """S4 / L2 — GREEN CONTROL (passes on Base: uses only step-4 code): the real chunks carry the shapes the matcher
    relies on (checked, not assumed)."""
    esp, nxp = _chunks("esp"), _chunks("nxp")
    conf0 = [c for c in esp if c["register_name"] == "UART_CONF0_REG"]
    assert len(conf0) == 2 and {(c["chunk_type"], c["register_address"]) for c in conf0} == {("register", "0x0020")}
    assert (min(c["page_start"] for c in conf0), max(c["page_end"] for c in conf0)) == (956, 957)
    clr = [c for c in esp if c["register_name"] == "UART_INT_CLR_REG"]
    assert len(clr) == 1 and (clr[0]["register_address"], clr[0]["page_start"], clr[0]["page_end"]) == ("0x0010", 954, 955)
    assert sum(ln.startswith("- UART_") for ln in clr[0]["text"].splitlines()) == 20
    cfg = [c for c in nxp if c["register_name"] == "CFG"]
    assert len(cfg) == 4 and {(c["chunk_type"], c["register_address"]) for c in cfg} == {("table", "0x000")}
    assert {c["section_path"][-1] for c in cfg} == {"34.6.1 USART configuration register"}
    assert (min(c["page_start"] for c in cfg), max(c["page_end"] for c in cfg)) == (640, 642)


def test_s4_esp_conf0_and_int_clr_match_with_citations():
    """S4 / AC3: UART_CONF0_REG <-> UART0/CONF0 match (27 names after the UART_ prefix, R/W <-> read-write), cited
    p956-957 by both chunks; UART_INT_CLR_REG <-> UART0/INT_CLR match (20 fields), cited p954-955."""
    from ingest import registers
    chunks = _chunks("esp")
    out, report = registers.crosscheck(_regs("esp"), chunks, part="ESP32-S3")
    assert _entry(report, "UART0", "CONF0")["status"] == "match", _entry(report, "UART0", "CONF0")
    assert _entry(report, "UART0", "INT_CLR")["status"] == "match", _entry(report, "UART0", "INT_CLR")
    uart0 = _per(out, "UART0")
    c0 = _reg(uart0, "CONF0")["citations"]
    assert sorted(c["chunk_id"] for c in c0) == _ids(chunks, "UART_CONF0_REG")
    assert {(c["doc_id"], c["revision"]) for c in c0} == {("esp32s3-trm", "v1.8")}
    assert (min(c["page_start"] for c in c0), max(c["page_end"] for c in c0)) == (956, 957)
    c1 = _reg(uart0, "INT_CLR")["citations"]
    assert [(c["chunk_id"], c["page_start"], c["page_end"]) for c in c1] == [
        (_ids(chunks, "UART_INT_CLR_REG")[0], 954, 955)]
    assert _per(out, "UART1")["registers"] == []


def test_s4_nxp_cfg_match_with_citations():
    """S4 / AC3: CFG (caption) + 0x000 + group USART (section path) <-> USART0/CFG match, bits and resets equal;
    cited by the 4 Table 629 chunks, p640-642."""
    from ingest import registers
    chunks = _chunks("nxp")
    out, report = registers.crosscheck(_regs("nxp"), chunks, part="LPC55S69")
    assert _entry(report, "USART0", "CFG")["status"] == "match", _entry(report, "USART0", "CFG")
    cites = _reg(_per(out, "USART0"), "CFG")["citations"]
    assert sorted(c["chunk_id"] for c in cites) == _ids(chunks, "CFG")
    assert {(c["doc_id"], c["revision"]) for c in cites} == {("lpc55s6x-um", "UM11126 Rev. 1.8 (24 Oct 2019)")}
    assert (min(c["page_start"] for c in cites), max(c["page_end"] for c in cites)) == (640, 642)


# ----------------------------------------------------------------------------------------------- S5 summary

@pytest.mark.parametrize("which,part,keys", [
    ("esp", "ESP32-S3", [("UART0", "CONF0"), ("UART0", "INT_CLR")]),
    ("nxp", "LPC55S69", [("USART0", "CFG")]),
])
def test_s5_summary_counted_deterministic(which, part, keys):
    """S5 / AC3 / L3: every status counted (SVD side adds up to all SVD registers), no `ambiguous` for the S4
    registers, the report is identical across runs and with the chunk order reversed."""
    from ingest import registers
    regs, chunks = _regs(which), _chunks(which)
    out1, rep1 = registers.crosscheck(regs, chunks, part=part)
    out2, rep2 = registers.crosscheck(regs, chunks, part=part)
    assert json.dumps(rep1) == json.dumps(rep2) and json.dumps(out1) == json.dumps(out2)
    c = _counts(rep1)
    n_svd = sum(len(p["registers"]) for p in regs["peripherals"])
    assert c["match"] + c["mismatch"] + c["svd_only"] == n_svd
    assert c["match"] >= len(keys)
    _, rep3 = registers.crosscheck(regs, list(reversed(chunks)), part=part)
    assert _counts(rep3) == c
    for p, r in keys:
        assert _entry(rep1, p, r)["status"] == _entry(rep3, p, r)["status"] == "match"


# ----------------------------------------------------------------------------------------------- S6 build_part / CLI

@pytest.mark.parametrize("which,part", [("esp", "ESP32-S3"), ("nxp", "LPC55S69")])
def test_s6_cli_real_sources_report_line_and_bytes(which, part, tmp_path, monkeypatch, capsys):
    """S6 / AC4/AC5: with the real sources.yaml and data/raw (checksum verified), `--part P --chunks F` prints the
    report line whose peripherals/registers/fields equal the independent count, and two runs give byte-identical
    files."""
    from ingest import registers
    jsonl = tmp_path / f"{which}.jsonl"
    jsonl.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in _chunks(which)), encoding="utf-8")
    real = registers.build_part
    outs = [tmp_path / "o1", tmp_path / "o2"]

    def wrapped(p, **kw):
        kw["out_dir"] = outs[0]
        return real(p, **kw)

    monkeypatch.setattr(registers, "build_part", wrapped)
    assert registers.main(["--part", part, "--chunks", str(jsonl)]) == 0
    m = REPORT_LINE.search(capsys.readouterr().out)
    known = ESP_COUNTS if which == "esp" else NXP_COUNTS
    assert m and tuple(int(x) for x in m.groups()[:3]) == (known["peripherals"], known["registers"], known["fields"])
    assert int(m.group(4)) >= 1 and int(m.group(8)) >= 0
    outs.reverse()
    assert registers.main(["--part", part, "--chunks", str(jsonl)]) == 0
    for name in ("registers.json", "crosscheck.json"):
        assert (outs[0] / part / name).read_bytes() == (outs[1] / part / name).read_bytes(), name
