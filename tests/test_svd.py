"""Step 5 unit tests for ingest/svd.py (plan docs/plans/2026-12-15-registers, T1-T6, M-rows of the attack matrix).

All SVD input is SYNTHETIC XML written here (invented ACME device, FOO/BAR peripherals). The element shapes copy the
shapes seen in the two real files (checked by the Tester, see test-report.md §Attack matrix):
  - ESP-style: device-level resetValue/resetMask defaults, register `KEY[%s]` dim with no dimIndex, `PIN%s` dim with
    a range dimIndex (`4-7`), field-level dim (`CH%s_TX_END`, dimIndex `0-3`, dimIncrement 0x1), registers with no
    <fields>, register-level <access> with no fields, `derivedFrom` peripherals with only name/description/baseAddress.
  - NXP-style: every register with its own size/access/resetValue/resetMask (decimal and hex literals), list dimIndex
    (`1,2,3,4`), clusters `CHANNEL[%s]` with dim and nested registers (also a dim register inside a dim cluster),
    alternateGroup, enumeratedValues/enumeratedValue (dec and hex values), modifiedWriteValues on fields and on
    registers, alternatePeripheral/headerStructName/interrupt/addressBlock on peripherals, access `read-writeOnce`.
`ingest.svd` is imported inside the tests (Appendix B): on Base every test fails with ImportError.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

TYPE_ERRORS = (TypeError, ValueError)


def _svd():
    from ingest import svd  # inside: new module on Base (Appendix B)
    return svd


# ----------------------------------------------------------------------------------------------- XML builders

DEVICE_HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<device schemaVersion="1.1" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance" xs:noNamespaceSchemaLocation="CMSIS-SVD_Schema_1_1.xsd">
  <vendor>ACME CORP</vendor>
  <vendorID>ACME</vendorID>
  <name>ACME1</name>
  <series>ACME test series</series>
  <version>7</version>
  <description>Synthetic test device</description>
  <licenseText>Synthetic, for tests only.</licenseText>
  <cpu>
    <name>CM33</name>
    <revision>r0p0</revision>
    <endian>little</endian>
    <mpuPresent>false</mpuPresent>
    <fpuPresent>true</fpuPresent>
    <nvicPrioBits>3</nvicPrioBits>
    <vendorSystickConfig>false</vendorSystickConfig>
  </cpu>
  <addressUnitBits>8</addressUnitBits>
  <width>32</width>
"""

ESP_DEFAULTS = "  <resetValue>0x00000000</resetValue>\n  <resetMask>0xFFFFFFFF</resetMask>\n"


def device(peripherals: str, defaults: str = ESP_DEFAULTS) -> str:
    return DEVICE_HEAD + defaults + "  <peripherals>\n" + peripherals + "  </peripherals>\n</device>\n"


def periph(name: str, base: str, registers: str | None, *, group: str | None = None, extra: str = "",
           derived: str | None = None, description: str | None = None) -> str:
    attr = f' derivedFrom="{derived}"' if derived else ""
    out = f"    <peripheral{attr}>\n      <name>{name}</name>\n"
    out += f"      <description>{description if description is not None else name + ' peripheral'}</description>\n"
    if group:
        out += f"      <groupName>{group}</groupName>\n"
    out += f"      <baseAddress>{base}</baseAddress>\n" + extra
    if registers is not None:
        out += ("      <addressBlock>\n        <offset>0x0</offset>\n        <size>0x1000</size>\n"
                "        <usage>registers</usage>\n      </addressBlock>\n")
        out += "      <registers>\n" + registers + "      </registers>\n"
    return out + "    </peripheral>\n"


def reg(name: str, offset: str, fields: str | None = None, *, extra: str = "", head: str = "",
        description: str = "a register", attr: str = "", size: str | None = "0x20") -> str:
    """Every real register carries its own <size> (ESP 0x20, NXP 32); size=None leaves it out (inheritance tests)."""
    out = f"        <register{attr}>\n{head}          <name>{name}</name>\n"
    out += f"          <description>{description}</description>\n          <addressOffset>{offset}</addressOffset>\n"
    if size is not None:
        out += f"          <size>{size}</size>\n"
    out += extra
    if fields is not None:
        out += "          <fields>\n" + fields + "          </fields>\n"
    return out + "        </register>\n"


def field(name: str, offset: int | str, width: int | str, access: str | None = "read-write", *, extra: str = "",
          head: str = "", description: str = "a field", attr: str = "") -> str:
    out = f"            <field{attr}>\n{head}              <name>{name}</name>\n"
    out += f"              <description>{description}</description>\n"
    out += f"              <bitOffset>{offset}</bitOffset>\n              <bitWidth>{width}</bitWidth>\n"
    if access is not None:
        out += f"              <access>{access}</access>\n"
    return out + extra + "            </field>\n"


def enums(*values: tuple[str, str, str], attr: str = "") -> str:
    out = f"              <enumeratedValues{attr}>\n"
    for name, value, desc in values:
        out += (f"                <enumeratedValue>\n                  <name>{name}</name>\n"
                f"                  <description>{desc}</description>\n                  <value>{value}</value>\n"
                f"                </enumeratedValue>\n")
    return out + "              </enumeratedValues>\n"


def dim(n: int | str, inc: str, index: str | None = None) -> str:
    out = f"          <dim>{n}</dim>\n          <dimIncrement>{inc}</dimIncrement>\n"
    if index is not None:
        out += f"          <dimIndex>{index}</dimIndex>\n"
    return out


def load(tmp_path: Path, xml: str, name: str = "acme.svd"):
    p = tmp_path / name
    p.write_text(xml, encoding="utf-8")
    return _svd().load_svd(p)


def P(dev, name):
    found = [p for p in dev.peripherals if p.name == name]
    assert len(found) == 1, f"peripheral {name!r}: {[p.name for p in dev.peripherals]}"
    return found[0]


def R(per, name):
    found = [r for r in per.registers if r.name == name]
    assert len(found) == 1, f"register {name!r} in {per.name}: {[r.name for r in per.registers]}"
    return found[0]


def F(r, name):
    found = [f for f in r.fields if f.name == name]
    assert len(found) == 1, f"field {name!r} in {r.name}: {[f.name for f in r.fields]}"
    return found[0]


def alnum(s: str) -> str:
    """Cluster register names are not pinned by the plan (CR-1 item c): compare with separators removed."""
    return re.sub(r"[^A-Za-z0-9]", "", s)


# ----------------------------------------------------------------------------------------------- T1 numbers

@pytest.mark.parametrize("text,value", [
    ("0x0", 0), ("0x00000000", 0), ("0x1000001C", 0x1000001C), ("0xFFFFFFFF", 0xFFFFFFFF), ("0xabcDEF", 0xABCDEF),
    ("0", 0), ("32", 32), ("1280", 1280), ("#0101", 5), ("#1", 1), ("#0", 0), ("#11111111", 255),
])
def test_t1_parse_number_valid_literals(text, value):
    """T1 / AC1: hex, decimal and #-binary literals."""
    got = _svd().parse_number(text)
    assert got == value and type(got) is int


@pytest.mark.parametrize("text", [
    "", " ", "0x", "#", "abc", "0xZZ", "1.5", "-1", "+5", "0x-1", "#012", "#1x0", "1_000", "0x1_0", "１２",
    "1e3", "0b101", "0o17", "nan", "inf", "0x10 junk",
])
def test_t1_parse_number_rejects_everything_else(text):
    """T1 / AC1 / L1: anything that is not 0x-hex, plain decimal or #-binary raises SvdError (no int() leniency:
    unicode digits, underscores, signs, other prefixes)."""
    svd = _svd()
    with pytest.raises(svd.SvdError):
        svd.parse_number(text)


@pytest.mark.parametrize("bad", [5, True, False, 1.0, None, b"0x10", ["0x10"], bytearray(b"1")])
def test_t13_parse_number_type_classes(bad):
    """T13 / L1: parse_number takes an exact str; int/bool/float/bytes/None/list are refused, never coerced."""
    svd = _svd()
    with pytest.raises(TYPE_ERRORS + (svd.SvdError,)):
        svd.parse_number(bad)


# ----------------------------------------------------------------------------------------------- T2 inheritance

def test_t2_inherit_device_peripheral_cluster_register(tmp_path):
    """T2 / AC1: size/access/resetValue/resetMask inherit device -> peripheral -> cluster -> register; own values win."""
    defaults = ("  <size>0x20</size>\n  <access>read-write</access>\n"
                "  <resetValue>0x11</resetValue>\n  <resetMask>0xFF</resetMask>\n")
    p1 = periph("FOO0", "0x40001000", reg("R1", "0x0", field("A", 0, 1), size=None), group="FOO")
    p2_extra = ("      <size>16</size>\n      <access>read-only</access>\n"
                "      <resetValue>0x22</resetValue>\n      <resetMask>0xF0</resetMask>\n")
    p2 = periph("BAR0", "0x40002000",
                reg("R2", "0x0", field("A", 0, 1, None), size=None) +
                reg("R3", "0x4", field("A", 0, 1, None), size="8"),
                group="BAR", extra=p2_extra)
    cluster = ("        <cluster>\n          <name>GRP</name>\n          <description>a cluster</description>\n"
               "          <addressOffset>0x100</addressOffset>\n          <size>8</size>\n"
               "          <resetValue>0x5</resetValue>\n" + reg("R4", "0x0", field("A", 0, 1), size=None) + "        </cluster>\n")
    p3 = periph("BAZ0", "0x40003000", cluster, group="BAZ")
    own = ("          <size>32</size>\n          <access>write-only</access>\n"
           "          <resetValue>0x12345678</resetValue>\n          <resetMask>0x0000FFFF</resetMask>\n")
    p4 = periph("QUX0", "0x40004000", reg("R5", "0x0", field("A", 0, 1), extra=own, size=None), group="QUX", extra=p2_extra)
    dev = load(tmp_path, device(p1 + p2 + p3 + p4, defaults))

    r1 = R(P(dev, "FOO0"), "R1")
    assert (r1.size, r1.access, r1.reset_value, r1.reset_mask) == (32, "read-write", 0x11, 0xFF)
    r2 = R(P(dev, "BAR0"), "R2")
    assert (r2.size, r2.access, r2.reset_value, r2.reset_mask) == (16, "read-only", 0x22, 0xF0)
    r3 = R(P(dev, "BAR0"), "R3")
    assert (r3.size, r3.access, r3.reset_value, r3.reset_mask) == (8, "read-only", 0x22, 0xF0)
    (r4,) = P(dev, "BAZ0").registers
    assert r4.offset == 0x100
    assert (r4.size, r4.access, r4.reset_value, r4.reset_mask) == (8, "read-write", 0x5, 0xFF)
    r5 = R(P(dev, "QUX0"), "R5")
    assert (r5.size, r5.access, r5.reset_value, r5.reset_mask) == (32, "write-only", 0x12345678, 0x0000FFFF)


def test_t2_esp_shape_register_without_reset_inherits_device_zero(tmp_path):
    """T2 / AC1 (ESP shape: 1,296 registers with no own resetValue, like INT_CLR): reset 0 and mask 0xFFFFFFFF
    come from the device; a register without own access keeps access None (fields carry their own)."""
    regs = reg("INT_CLR", "0x10", "".join(field(f"F{i}_INT_CLR", i, 1, "write-only") for i in range(20)),
               size="0x20")
    dev = load(tmp_path, device(periph("FOO0", "0x60000000", regs, group="FOO")))
    r = R(P(dev, "FOO0"), "INT_CLR")
    assert (r.offset, r.size, r.reset_value, r.reset_mask, r.access) == (0x10, 32, 0, 0xFFFFFFFF, None)
    assert len(r.fields) == 20 and {f.access for f in r.fields} == {"write-only"}
    assert [f.bit_offset for f in r.fields] == list(range(20))


def test_t2_nxp_shape_decimal_and_hex_literals(tmp_path):
    """T2 / AC1 (NXP shape: no device defaults; register size/resetValue/resetMask given in decimal or hex)."""
    own = ("          <size>32</size>\n          <access>read-write</access>\n"
           "          <resetValue>0</resetValue>\n          <resetMask>0xFDDBFD</resetMask>\n")
    own2 = ("          <size>32</size>\n          <access>read-only</access>\n"
            "          <resetValue>0x1F</resetValue>\n          <resetMask>1023</resetMask>\n")
    regs = reg("CFG", "0", field("ENABLE", 0, 1), extra=own, size=None) + reg(
        "STAT", "0x8", field("BUSY", 0, 1, "read-only"), extra=own2, size=None)
    dev = load(tmp_path, device(periph("FOO0", "0x40086000", regs, group="FOO"), defaults=""))
    cfg, stat = R(P(dev, "FOO0"), "CFG"), R(P(dev, "FOO0"), "STAT")
    assert (cfg.offset, cfg.size, cfg.reset_value, cfg.reset_mask, cfg.access) == (0, 32, 0, 0xFDDBFD, "read-write")
    assert (stat.offset, stat.reset_value, stat.reset_mask, stat.access) == (8, 0x1F, 1023, "read-only")


# ----------------------------------------------------------------------------------------------- T3 derived

def _derived_xml(extra_periphs: str = "") -> str:
    base = periph("FOO0", "0x40086000", reg("CFG", "0x0", field("ENABLE", 0, 1)), group="FOO")
    d1 = periph("FOO1", "0x40087000", None, derived="FOO0", description="FOO1 instance")
    return device(base + d1 + extra_periphs)


def test_t3_derived_peripheral_own_base_no_copied_registers(tmp_path):
    """T3 / AC1/AC2: a derived peripheral keeps its own base address and holds no copied registers."""
    dev = load(tmp_path, _derived_xml())
    d = P(dev, "FOO1")
    assert d.derived_from == "FOO0" and d.base_address == 0x40087000 and d.registers == ()
    assert P(dev, "FOO0").derived_from is None and len(P(dev, "FOO0").registers) == 1


def test_t3_derived_chain_raises(tmp_path):
    """T3 / AC1/L2: a peripheral derived from a derived peripheral (not seen in the real files) raises SvdError."""
    svd = _svd()
    chain = periph("FOO2", "0x40088000", None, derived="FOO1")
    with pytest.raises(svd.SvdError):
        load(tmp_path, _derived_xml(chain))


def test_t3_missing_derived_target_raises(tmp_path):
    """T3 / AC1: derivedFrom naming an absent peripheral raises SvdError (never a silent empty peripheral)."""
    svd = _svd()
    with pytest.raises(svd.SvdError):
        load(tmp_path, _derived_xml(periph("FOO9", "0x40089000", None, derived="NOPE")))


def test_m1_derived_peripheral_esp_shape_with_interrupt(tmp_path):
    """M1 / L2 (ESP derived shape: name, description, baseAddress, interrupt only) loads."""
    irq = "      <interrupt>\n        <name>FOO1</name>\n        <value>28</value>\n      </interrupt>\n"
    base = periph("FOO0", "0x60000000", reg("CONF0", "0x20", field("PARITY", 0, 1)), group="FOO")
    d = periph("FOO1", "0x60010000", None, derived="FOO0", extra=irq)
    dev = load(tmp_path, device(base + d))
    assert P(dev, "FOO1").base_address == 0x60010000 and P(dev, "FOO1").registers == ()


# ----------------------------------------------------------------------------------------------- T4 arrays and clusters

def test_t4_dim_without_dimindex_bracket_name(tmp_path):
    """T4 / AC1 (ESP `KEY[%s]` x8 shape): `[%s]` names expand to KEY0..KEYn, offsets step by dimIncrement."""
    r = reg("KEY[%s]", "0x10", field("KEY", 0, 32), head=dim(4, "0x4"), description="key register %s")
    dev = load(tmp_path, device(periph("FOO0", "0x6003A000", r, group="FOO")))
    regs = P(dev, "FOO0").registers
    assert sorted((x.name, x.offset) for x in regs) == [("KEY0", 0x10), ("KEY1", 0x14), ("KEY2", 0x18), ("KEY3", 0x1C)]
    assert all(len(x.fields) == 1 and x.fields[0].bit_width == 32 for x in regs)


def test_t4_dim_with_range_dimindex(tmp_path):
    """T4 / AC1 (ESP `CH%s_RX_CONF0` dimIndex `4-7` shape): names use the index values, offsets use the position."""
    r = reg("CH%s_RX_CONF0", "0x30", field("DIV_CNT", 0, 8), head=dim(4, "0x8", "4-7"))
    dev = load(tmp_path, device(periph("FOO0", "0x60016000", r, group="FOO")))
    assert sorted(((x.name, x.offset) for x in P(dev, "FOO0").registers), key=lambda t: t[1]) == [
        ("CH4_RX_CONF0", 0x30), ("CH5_RX_CONF0", 0x38), ("CH6_RX_CONF0", 0x40), ("CH7_RX_CONF0", 0x48)]


def test_t4_dim_with_list_dimindex_not_starting_at_zero(tmp_path):
    """T4 / AC1 (NXP `CV%s` dimIndex `1,2,3,4` shape; here non-contiguous): offset = position * dimIncrement."""
    r = reg("CV%s", "0x200", field("CV", 0, 16), head=dim(3, "0x4", "1,5,9"))
    dev = load(tmp_path, device(periph("FOO0", "0x400A0000", r, group="FOO")))
    assert sorted(((x.name, x.offset) for x in P(dev, "FOO0").registers), key=lambda t: t[1]) == [("CV1", 0x200), ("CV5", 0x204), ("CV9", 0x208)]


def test_t4_cluster_dim_with_nested_registers_offsets_add_up(tmp_path):
    """T4 / AC1 (NXP `DMA0.CHANNEL[%s]` and `PLU.LUT[%s]` shapes): cluster dim x register (incl. a dim register inside
    the cluster); offset = cluster offset + i*cluster increment + register offset (+ j*register increment).
    Register names: separators not pinned (CR-1 c), compared without them."""
    inner = (reg("CFG", "0", field("PERIPHREQEN", 0, 1)) + reg("XFERCFG", "0x8", field("CFGVALID", 0, 1)) +
             reg("MUX%s", "0xC", field("SEL", 0, 4), head=dim(2, "0x4", "0,1")))
    cluster = ("        <cluster>\n" + dim(3, "0x20") + "          <name>CHANNEL[%s]</name>\n"
               "          <description>channel %s</description>\n          <addressOffset>0x400</addressOffset>\n"
               + inner + "        </cluster>\n")
    regs = reg("CTRL", "0", field("ENABLE", 0, 1)) + cluster
    dev = load(tmp_path, device(periph("FOO0", "0x40082000", regs, group="FOO")))
    got = sorted((alnum(r.name), r.offset) for r in P(dev, "FOO0").registers)
    want = [("CTRL", 0)]
    for i in range(3):
        base = 0x400 + i * 0x20
        want += [(f"CHANNEL{i}CFG", base), (f"CHANNEL{i}XFERCFG", base + 8),
                 (f"CHANNEL{i}MUX0", base + 0xC), (f"CHANNEL{i}MUX1", base + 0x10)]
    assert got == sorted(want)


def test_t4_field_level_dim_expanded(tmp_path):
    """T4 / AC1 + AC2/L4 (ESP RMT `CH%s_TX_END` field dim, 29 such fields in the real file; CR-1 a): a field with
    dim expands to one field per index, bitOffset stepping by dimIncrement; nothing collapsed to a `%s` name."""
    fs = (field("CH%s_TX_END", 0, 1, head="              <dim>4</dim>\n              <dimIncrement>0x1</dimIncrement>\n"
                "              <dimIndex>0-3</dimIndex>\n") +
          field("CH%s_RX_END", 16, 1, head="              <dim>4</dim>\n              <dimIncrement>0x1</dimIncrement>\n"
                "              <dimIndex>4-7</dimIndex>\n") +
          field("TX_CH3_DMA_ACCESS_FAIL", 28, 1))
    dev = load(tmp_path, device(periph("FOO0", "0x60016000", reg("INT_RAW", "0x70", fs), group="FOO")))
    r = R(P(dev, "FOO0"), "INT_RAW")
    got = [(f.name, f.bit_offset, f.bit_width) for f in r.fields]
    assert sorted(got, key=lambda t: t[1]) == (
        [(f"CH{i}_TX_END", i, 1) for i in range(4)] + [(f"CH{i}_RX_END", 12 + i, 1) for i in range(4, 8)]
        + [("TX_CH3_DMA_ACCESS_FAIL", 28, 1)])


def test_t4_dim_count_mismatch_with_dimindex_raises(tmp_path):
    """T4 / AC1/L2: dimIndex with a different number of entries than dim is malformed -> SvdError."""
    svd = _svd()
    r = reg("CV%s", "0x200", field("CV", 0, 16), head=dim(3, "0x4", "0,1"))
    with pytest.raises(svd.SvdError):
        load(tmp_path, device(periph("FOO0", "0x400A0000", r, group="FOO")))


def test_t4_dim_without_dimincrement_raises(tmp_path):
    """T4 / AC1/L2: dim without dimIncrement is malformed -> SvdError (no guessed stride)."""
    svd = _svd()
    r = reg("KEY[%s]", "0x0", field("KEY", 0, 32), head="          <dim>4</dim>\n")
    with pytest.raises(svd.SvdError):
        load(tmp_path, device(periph("FOO0", "0x6003A000", r, group="FOO")))


# ----------------------------------------------------------------------------------------------- T5 alt groups, enums, mwv

def test_t5_alternate_group_kept(tmp_path):
    """T5 / AC1 (NXP: 376 registers with alternateGroup): two views at one offset both kept, group on the register."""
    regs = (reg("IV_CODE0", "0x30", field("FIELD", 0, 32), head="", extra="",
                description="no description available").replace(
                    "<description>no description available</description>",
                    "<description>no description available</description>\n          "
                    "<alternateGroup>IV_CODE</alternateGroup>") +
            reg("IV_HEADER0", "0x30", field("TYPE", 0, 2)).replace(
                "<description>a register</description>",
                "<description>a register</description>\n          <alternateGroup>IV_CODE_CORE</alternateGroup>") +
            reg("PLAIN", "0x34", field("X", 0, 1)))
    dev = load(tmp_path, device(periph("FOO0", "0x9DE00", regs, group="FOO")))
    p = P(dev, "FOO0")
    assert R(p, "IV_CODE0").alternate_group == "IV_CODE" and R(p, "IV_CODE0").offset == 0x30
    assert R(p, "IV_HEADER0").alternate_group == "IV_CODE_CORE" and R(p, "IV_HEADER0").offset == 0x30
    assert R(p, "PLAIN").alternate_group is None


def test_t5_enumerated_values_dec_hex_binary(tmp_path):
    """T5 / AC1 (NXP CFG shape: `0` and `0x1` values; #-binary per AC1 numbers): enums in source order with int
    values and descriptions."""
    f = (field("DATALEN", 2, 2, extra=enums(("BIT_7", "0", "7 bit Data length."), ("BIT_8", "0x1", "8 bit."),
                                            ("BIT_9", "#10", "9 bit."))) +
         field("ENABLE", 0, 1, extra=enums(("DISABLED", "0", "Disabled."), ("ENABLED", "0x1", "Enabled."))) +
         field("PLAIN", 4, 1))
    dev = load(tmp_path, device(periph("FOO0", "0x40086000", reg("CFG", "0", f), group="FOO")))
    r = R(P(dev, "FOO0"), "CFG")
    assert [(e.name, e.value, e.description) for e in F(r, "DATALEN").enums] == [
        ("BIT_7", 0, "7 bit Data length."), ("BIT_8", 1, "8 bit."), ("BIT_9", 2, "9 bit.")]
    assert [(e.name, e.value) for e in F(r, "ENABLE").enums] == [("DISABLED", 0), ("ENABLED", 1)]
    assert F(r, "PLAIN").enums == ()
    assert all(type(e.value) is int for e in F(r, "DATALEN").enums)


def test_t5_modified_write_values_kept(tmp_path):
    """T5 / AC1 (NXP: oneToClear on 12 fields): field modifiedWriteValues kept verbatim; absent -> None."""
    f = (field("WAITING", 0, 1, extra="              <modifiedWriteValues>oneToClear</modifiedWriteValues>\n") +
         field("OTHER", 1, 1))
    dev = load(tmp_path, device(periph("FOO0", "0x40086000", reg("INTENCLR", "0xC", f), group="FOO")))
    r = R(P(dev, "FOO0"), "INTENCLR")
    assert F(r, "WAITING").modified_write_values == "oneToClear"
    assert F(r, "OTHER").modified_write_values is None


def test_m2_read_write_once_access_kept_verbatim(tmp_path):
    """M2 / L2 (NXP SYSCTL SCKINSEL uses `read-writeOnce`): the access string is kept as given, not normalized."""
    dev = load(tmp_path, device(periph("FOO0", "0x40023000", reg("SEL", "0x40", field("SCKINSEL", 8, 1, "read-writeOnce")),
                                       group="FOO")))
    assert F(R(P(dev, "FOO0"), "SEL"), "SCKINSEL").access == "read-writeOnce"


def test_m3_peripheral_metadata_seen_in_real_files_loads(tmp_path):
    """M3 / L2 (NXP: alternatePeripheral x33, headerStructName x10, interrupt, addressBlock): these peripheral elements
    are seen in the real file and must not raise; group and description are kept."""
    extra = ("      <alternatePeripheral>BARCOMM0</alternatePeripheral>\n      <headerStructName>FOO</headerStructName>\n"
             "      <interrupt>\n        <name>FOO0</name>\n        <value>14</value>\n      </interrupt>\n")
    p = periph("FOO0", "0x40086000", reg("CFG", "0", field("ENABLE", 0, 1)), group="FOO", extra=extra,
               description="Flexcomm USART")
    q = periph("BARCOMM0", "0x40086000", reg("PSELID", "0xFF8", field("PERSEL", 0, 3)), group="BARCOMM",
               extra="      <headerStructName>BARCOMM</headerStructName>\n")
    dev = load(tmp_path, device(p + q, defaults=""))
    assert P(dev, "FOO0").group == "FOO" and P(dev, "FOO0").description == "Flexcomm USART"
    assert P(dev, "BARCOMM0").base_address == P(dev, "FOO0").base_address == 0x40086000


def test_m4_register_without_fields_and_register_level_access(tmp_path):
    """M4 / L2 (ESP: 16 registers with no <fields>, e.g. AES IV_MEM[%s], RSA M_MEM[%s] with register access)."""
    regs = (reg("IV_MEM[%s]", "0x50", None, head=dim(4, "0x1")) +
            reg("M_MEM[%s]", "0x0", None, head=dim(2, "0x1"), size="0x8",
                extra="          <access>write-only</access>\n"))
    dev = load(tmp_path, device(periph("FOO0", "0x6003A000", regs, group="FOO")))
    p = P(dev, "FOO0")
    assert sorted(r.name for r in p.registers) == ["IV_MEM0", "IV_MEM1", "IV_MEM2", "IV_MEM3", "M_MEM0", "M_MEM1"]
    assert all(r.fields == () for r in p.registers)
    assert R(p, "M_MEM1").access == "write-only" and R(p, "M_MEM1").size == 8 and R(p, "M_MEM1").offset == 1


def test_m5_register_level_modified_write_values_not_lost(tmp_path):
    """M5 / L4 (NXP: register-level modifiedWriteValues on TSTAT/INTENCLR x3; CR-1 b): the register's value is
    not dropped: a field without its own value carries the register's (CMSIS default), one with its own keeps it."""
    f = field("DONE", 0, 1) + field("OWN", 1, 1, extra="              <modifiedWriteValues>zeroToClear</modifiedWriteValues>\n")
    r = reg("INTENCLR", "0x14", f, extra="          <modifiedWriteValues>oneToClear</modifiedWriteValues>\n")
    dev = load(tmp_path, device(periph("FOO0", "0x40086000", r, group="FOO")))
    reg_ = R(P(dev, "FOO0"), "INTENCLR")
    assert F(reg_, "DONE").modified_write_values == "oneToClear"
    assert F(reg_, "OWN").modified_write_values == "zeroToClear"


def test_m6_unicode_descriptions_kept(tmp_path):
    """M6: non-ASCII descriptions survive exactly (UTF-8 file)."""
    text = "Contrôle µs — 温度 ✓"
    r = reg("CTRL", "0x0", field("EN", 0, 1, description=text), description=text)
    dev = load(tmp_path, device(periph("FOO0", "0x40001000", r, group="FOO", description=text)))
    p = P(dev, "FOO0")
    assert p.description == text and R(p, "CTRL").description == text
    assert F(R(p, "CTRL"), "EN").description == text


def test_m7_device_identity_and_determinism(tmp_path):
    """M7 / AC2: Device carries name/version/vendor; two loads are equal; the model is frozen (no tampering)."""
    xml = _derived_xml()
    a, b = load(tmp_path, xml, "a.svd"), load(tmp_path, xml, "b.svd")
    assert (a.name, a.version, a.vendor) == ("ACME1", "7", "ACME CORP")
    assert a == b
    assert isinstance(a.peripherals, tuple) and isinstance(a.peripherals[0].registers, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        a.peripherals[0].registers[0].offset = 4  # type: ignore[misc]


def test_m8_str_and_path_accepted(tmp_path):
    """M8 / L1: load_svd accepts str and Path."""
    p = tmp_path / "acme.svd"
    p.write_text(_derived_xml(), encoding="utf-8")
    svd = _svd()
    assert svd.load_svd(str(p)) == svd.load_svd(p)


@pytest.mark.parametrize("bad", [0, 1, True, False, 1.5, None, b"acme.svd", ["acme.svd"], {"path": "x"}])
def test_t13_load_svd_type_classes(bad):
    """T13 / L1: load_svd refuses int (would open a file descriptor), bool, float, bytes, None, list, dict."""
    svd = _svd()
    with pytest.raises(TYPE_ERRORS + (svd.SvdError,)):
        svd.load_svd(bad)


# ----------------------------------------------------------------------------------------------- T6 unsupported / malformed

def _ok_field():
    return field("EN", 0, 1)


UNSUPPORTED = {
    "register_derivedFrom": lambda: periph("FOO0", "0x0", reg("A", "0x0", _ok_field()) +
                                           reg("B", "0x4", None, attr=' derivedFrom="A"'), group="FOO"),
    "cluster_derivedFrom": lambda: periph("FOO0", "0x0", "        <cluster>\n          <name>C0</name>\n"
                                          "          <description>c</description>\n          <addressOffset>0x0</addressOffset>\n"
                                          + reg("A", "0x0", _ok_field()) + "        </cluster>\n"
                                          "        <cluster derivedFrom=\"C0\">\n          <name>C1</name>\n"
                                          "          <description>c</description>\n          <addressOffset>0x10</addressOffset>\n"
                                          "        </cluster>\n", group="FOO"),
    "field_derivedFrom": lambda: periph("FOO0", "0x0", reg("A", "0x0", _ok_field() + field("EN2", 1, 1, attr=' derivedFrom="EN"')),
                                        group="FOO"),
    "enumeratedValues_derivedFrom": lambda: periph("FOO0", "0x0", reg("A", "0x0", field(
        "EN", 0, 1, extra=enums(("OFF", "0", "off"))) + field("EN2", 1, 1, extra=enums(("OFF", "0", "off"), attr=' derivedFrom="EN"'))),
        group="FOO"),
    "bitRange": lambda: periph("FOO0", "0x0", reg("A", "0x0", "            <field>\n              <name>X</name>\n"
                                                 "              <description>x</description>\n"
                                                 "              <bitRange>[7:0]</bitRange>\n            </field>\n"), group="FOO"),
    "lsb_msb": lambda: periph("FOO0", "0x0", reg("A", "0x0", "            <field>\n              <name>X</name>\n"
                                                "              <description>x</description>\n"
                                                "              <lsb>0</lsb>\n              <msb>7</msb>\n            </field>\n"),
                              group="FOO"),
    "alternateRegister": lambda: periph("FOO0", "0x0", reg("A", "0x0", _ok_field()) + reg(
        "B", "0x0", _ok_field(), extra="          <alternateRegister>A</alternateRegister>\n"), group="FOO"),
}


@pytest.mark.parametrize("shape", sorted(UNSUPPORTED))
def test_t6_unsupported_shapes_raise(tmp_path, shape):
    """T6 / AC1/L2: shapes not seen in either real file raise SvdError("unsupported ...") instead of being guessed."""
    svd = _svd()
    with pytest.raises(svd.SvdError, match=r"(?i)unsupported"):
        load(tmp_path, device(UNSUPPORTED[shape]()))


MALFORMED = {
    "not_xml": "this is not xml <device>",
    "truncated": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field()), group="FOO"))[:-40],
    "wrong_root": "<?xml version=\"1.0\"?>\n<peripherals><peripheral><name>X</name></peripheral></peripherals>\n",
    "empty": "",
    "peripheral_no_name": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace("<name>FOO0</name>", "")),
    "peripheral_no_base": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace(
        "<baseAddress>0x0</baseAddress>", "")),
    "register_no_name": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace(
        "<name>A</name>", "")),
    "register_no_offset": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace(
        "<addressOffset>0x0</addressOffset>", "")),
    "register_bad_offset": device(periph("FOO0", "0x0", reg("A", "0xZZ", _ok_field()))),
    "field_no_name": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace("<name>EN</name>", "")),
    "field_no_position": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field())).replace(
        "<bitOffset>0</bitOffset>", "").replace("<bitWidth>1</bitWidth>", "")),
    "enum_no_value": device(periph("FOO0", "0x0", reg("A", "0x0", field("EN", 0, 1, extra=enums(("OFF", "0", "off")))))
                            .replace("<value>0</value>", "")),
    "bad_reset": device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field(), extra="          <resetValue>zero</resetValue>\n"))),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_t6_malformed_raises_svderror(tmp_path, case):
    """T6 / AC1: malformed XML or missing required elements raise SvdError (not a raw ParseError/KeyError/None)."""
    svd = _svd()
    with pytest.raises(svd.SvdError):
        load(tmp_path, MALFORMED[case])


def test_t6_missing_file_raises_svderror(tmp_path):
    """T6 / AC1: a missing file raises SvdError."""
    svd = _svd()
    with pytest.raises(svd.SvdError):
        svd.load_svd(tmp_path / "nope.svd")


def test_m9_external_entity_not_resolved(tmp_path):
    """M9 / tampering: an SVD with an external entity never pulls a local file into the model (SvdError or the
    entity left unexpanded)."""
    svd = _svd()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET-42", encoding="utf-8")
    xml = device(periph("FOO0", "0x0", reg("A", "0x0", _ok_field(), description="&ext;"), group="FOO"))
    xml = xml.replace("<device ", f'<!DOCTYPE device [<!ENTITY ext SYSTEM "{secret.as_uri()}">]>\n<device ', 1)
    try:
        dev = load(tmp_path, xml)
    except svd.SvdError:
        return
    assert "TOPSECRET" not in repr(dev)


# ----------------------------------------------------------------------------------------------- Verify regressions
# Verify attempt 1 found V1-1 (DTD refusal bypassed by UTF-16) and V1-2 (unbounded dim expansion). Contract from the
# Orchestrator (within AC1 fail-loudly): any DOCTYPE/ENTITY declaration in any encoding -> SvdError, decided by the
# parser (not a byte search); dim is 1..65536 per array and at most 1,000,000 expanded registers per device ->
# SvdError before allocating; no MemoryError/OverflowError escapes.

import subprocess  # noqa: E402
import sys  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

# (python codec, declared encoding, BOM bytes) - every encoding expat accepts for an SVD (all load as controls, A2)
ENCODINGS = [
    ("utf-8", "UTF-8", b""),
    ("utf-8", "UTF-8", b"\xef\xbb\xbf"),
    ("utf-16-le", "UTF-16", b"\xff\xfe"),
    ("utf-16-be", "UTF-16", b"\xfe\xff"),
    ("utf-16-le", "UTF-16", b""),
    ("utf-16-le", "UTF-16LE", b""),
    ("utf-16-be", "UTF-16BE", b""),
    ("iso-8859-1", "ISO-8859-1", b""),
    ("cp1252", "windows-1252", b""),
    ("ascii", "US-ASCII", b""),
]
ENC_IDS = [f"{c}-{d}-{'bom' if b else 'nobom'}" for c, d, b in ENCODINGS]
_LOL = "".join(f'<!ENTITY l{i} "{("&l%d;" % (i - 1)) * 10 if i else "lol"}">' for i in range(4))
DECLARATIONS = {                       # name -> (DOCTYPE text, description text in the register)
    "internal_entity_used": ('<!DOCTYPE device [<!ENTITY e "EXPANDED-ENTITY">]>', "&e;"),
    "internal_entity_unused": ('<!DOCTYPE device [<!ENTITY e "EXPANDED-ENTITY">]>', "plain"),
    "doctype_only": ("<!DOCTYPE device>", "plain"),
    "doctype_system_dtd": ('<!DOCTYPE device SYSTEM "CMSIS-SVD.dtd">', "plain"),
    "external_entity": ('<!DOCTYPE device [<!ENTITY e SYSTEM "{secret}">]>', "&e;"),
    "parameter_entity": ('<!DOCTYPE device [<!ENTITY % p "x">]>', "plain"),
    "small_laughs": (f"<!DOCTYPE device [{_LOL}]>", "&l3;"),
}


def _encoded(xml: str, codec: str, decl: str, bom: bytes) -> bytes:
    xml = xml.replace('encoding="UTF-8"', f'encoding="{decl}"', 1)
    if codec == "ascii":
        xml = xml.encode("ascii", "xmlcharrefreplace").decode("ascii")
    return bom + xml.encode(codec)


def _dtd_xml(kind: str, secret: Path) -> str:
    doctype, desc = DECLARATIONS[kind]
    xml = device(periph("FOO0", "0x0", reg("A", "0x0", field("F", 0, 1), description=desc), group="FOO"))
    return xml.replace("?>", "?>\n" + doctype.replace("{secret}", secret.as_uri()), 1)


@pytest.mark.parametrize("kind", sorted(DECLARATIONS))
@pytest.mark.parametrize("codec,decl,bom", ENCODINGS, ids=ENC_IDS)
def test_a1_dtd_or_entity_in_any_encoding_raises(tmp_path, codec, decl, bom, kind):
    """A1 / V1-1, AC1 fail loudly: a DOCTYPE or ENTITY declaration raises SvdError in every encoding the parser
    accepts (UTF-8 with/without BOM, UTF-16 LE/BE with/without BOM, declared single-byte encodings); nothing is
    expanded or loaded, no local file is read."""
    svd = _svd()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET-42", encoding="utf-8")
    path = tmp_path / "dtd.svd"
    path.write_bytes(_encoded(_dtd_xml(kind, secret), codec, decl, bom))
    with pytest.raises(svd.SvdError, match=r"(?i)dtd|doctype|entit"):
        svd.load_svd(path)


@pytest.mark.parametrize("codec,decl,bom", ENCODINGS, ids=ENC_IDS)
def test_a2_control_plain_svd_loads_in_every_encoding(tmp_path, codec, decl, bom):
    """A2 / V1-1 control (GREEN on the current code): the same SVD without any declaration loads in every encoding
    and gives the same model as UTF-8, so the V1-1 fix must not refuse legitimate encodings."""
    svd = _svd()
    xml = device(periph("FOO0", "0x0", reg("A", "0x0", field("F", 0, 1), description="café 50°"),
                        group="FOO"))
    ref = load(tmp_path, xml, "ref.svd")
    path = tmp_path / "enc.svd"
    path.write_bytes(_encoded(xml, codec, decl, bom))
    assert svd.load_svd(path) == ref


def test_a3_declaration_text_in_cdata_comment_or_escaped_is_not_a_declaration(tmp_path):
    """A3 / V1-1 (decided by the parser, not a byte search): `<!DOCTYPE` / `<!ENTITY` appearing only as character
    data (CDATA section, comment, escaped text) is not a declaration: the SVD loads and the text is kept verbatim."""
    xml = device(periph("FOO0", "0x0",
                        reg("A", "0x0", field("F", 0, 1), description="<![CDATA[see <!DOCTYPE x> and <!ENTITY y>]]>")
                        + reg("B", "0x4", field("G", 0, 1), description="literal &lt;!ENTITY z&gt;"),
                        group="FOO"))
    xml = xml.replace("<peripherals>", "<!-- an old note: <!DOCTYPE device> -->\n  <peripherals>", 1)
    dev = load(tmp_path, xml)
    per = P(dev, "FOO0")
    assert R(per, "A").description == "see <!DOCTYPE x> and <!ENTITY y>"
    assert R(per, "B").description == "literal <!ENTITY z>"


# --- V1-2: dim caps ----------------------------------------------------------------------------------------------

def _dim_reg(n: int, index: str | None = None) -> str:
    return reg("R%s", "0x0", None, extra=dim(n, "0x4", index))


def _dim_cluster(n: int, inner: str) -> str:
    return (f"<cluster><name>C[%s]</name><dim>{n}</dim><dimIncrement>0x10000</dimIncrement>"
            f"<addressOffset>0x0</addressOffset>{inner}</cluster>")


def _dim_field(n: int) -> str:
    return reg("R", "0x0", field("F%s", 0, 1, extra="<dim>%d</dim><dimIncrement>0</dimIncrement>" % n))


def _one(xml_body: str) -> str:
    return device(periph("FOO0", "0x40000000", xml_body, group="FOO"))


@pytest.mark.parametrize("where", ["register", "register_range_index", "cluster", "field"])
def test_a4_dim_at_cap_65536_loads(tmp_path, where):
    """A4 / V1-2 boundary (GREEN control): dim exactly 65536 is accepted on a register (with and without a range
    dimIndex), a cluster and a field."""
    body = {"register": _dim_reg(65536), "register_range_index": _dim_reg(65536, "0-65535"),
            "cluster": _dim_cluster(65536, reg("X", "0x0")), "field": _dim_field(65536)}[where]
    dev = load(tmp_path, _one(body))
    regs = P(dev, "FOO0").registers
    n = len(regs[0].fields) if where == "field" else len(regs)
    assert n == 65536


@pytest.mark.parametrize("where", ["register", "register_range_index", "register_list_index", "cluster", "field"])
def test_a5_dim_over_cap_raises(tmp_path, where):
    """A5 / V1-2, AC1 fail loudly: dim 65537 (one over the per-array cap) raises SvdError on a register (no
    dimIndex, range and list dimIndex), a cluster and a field."""
    svd = _svd()
    body = {"register": _dim_reg(65537), "register_range_index": _dim_reg(65537, "0-65536"),
            "register_list_index": _dim_reg(65537, ",".join(str(i) for i in range(65537))),
            "cluster": _dim_cluster(65537, reg("X", "0x0")), "field": _dim_field(65537)}[where]
    with pytest.raises(svd.SvdError):
        load(tmp_path, _one(body))


_ISOLATED = r"""
import sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, ({mem}, {mem}))
except (ImportError, ValueError, OSError):
    pass
sys.path.insert(0, sys.argv[1])
from ingest import svd
try:
    dev = svd.load_svd(sys.argv[2])
    print("LOADED", sum(len(p.registers) for p in dev.peripherals))
except svd.SvdError as exc:
    print("SVDERROR", str(exc)[:200])
except BaseException as exc:
    print("ESCAPED", type(exc).__name__)
"""


def _load_isolated(tmp_path: Path, xml: str, *, mem: int = 1 << 30, timeout: float = 30) -> str:
    """load_svd in a child process with an address-space cap (where the OS supports it) and a timeout, so an
    unbounded allocation in the code under test cannot take the test run down. Returns the child's outcome line."""
    path = tmp_path / "big.svd"
    path.write_text(xml, encoding="utf-8")
    try:
        res = subprocess.run([sys.executable, "-I", "-c", _ISOLATED.format(mem=mem), str(ROOT), str(path)],
                             capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    return (res.stdout.strip().splitlines() or [f"NO OUTPUT rc={res.returncode} {res.stderr[-200:]}"])[-1]


@pytest.mark.parametrize("case", ["dim_4e9", "dim_1e30", "range_4e9", "cluster_4e9", "field_4e9"])
def test_a6_huge_dim_raises_svderror_without_allocating(tmp_path, case):
    """A6 / V1-2: a tiny file with a huge dim raises SvdError quickly within a 1 GiB address space; no MemoryError,
    OverflowError or timeout."""
    body = {"dim_4e9": reg("R%s", "0x0", None, extra="<dim>4000000000</dim><dimIncrement>4</dimIncrement>"),
            "dim_1e30": reg("R%s", "0x0", None, extra="<dim>%d</dim><dimIncrement>4</dimIncrement>" % 10 ** 30),
            "range_4e9": reg("R%s", "0x0", None, extra="<dim>4000000000</dim><dimIncrement>4</dimIncrement>"
                                                        "<dimIndex>0-3999999999</dimIndex>"),
            "cluster_4e9": _dim_cluster(4000000000, reg("X", "0x0")).replace("0x10000", "0x4"),
            "field_4e9": _dim_field(4000000000)}[case]
    out = _load_isolated(tmp_path, _one(body), timeout=20)
    assert out.startswith("SVDERROR"), out


def test_a7_device_total_exactly_one_million_loads(tmp_path):
    """A7 / V1-2 boundary (GREEN control): nested dims giving exactly 1,000,000 registers per device load
    (cluster 1000 x register 500 in each of two peripherals)."""
    inner = _dim_cluster(1000, _dim_reg(500))
    xml = device(periph("FOO0", "0x40000000", inner, group="FOO") + periph("BAR0", "0x50000000", inner, group="BAR"))
    out = _load_isolated(tmp_path, xml, mem=4 << 30, timeout=120)
    assert out == "LOADED 1000000", out


@pytest.mark.parametrize("case", ["one_over_across_peripherals", "nested_2e6", "nested_three_levels_1e9"])
def test_a8_device_total_over_one_million_raises(tmp_path, case):
    """A8 / V1-2: more than 1,000,000 expanded registers per device (nested dims multiply, counted across
    peripherals) raises SvdError before allocating them: within a 1 GiB address space and 20 s."""
    if case == "one_over_across_peripherals":
        inner = _dim_cluster(1000, _dim_reg(500))
        xml = device(periph("FOO0", "0x40000000", inner, group="FOO")
                     + periph("BAR0", "0x50000000", inner + reg("EXTRA", "0x7FFFFFF0"), group="BAR"))
    elif case == "nested_2e6":
        xml = _one(_dim_cluster(1000, _dim_cluster(1000, _dim_reg(2)).replace("C[%s]", "D[%s]")))
    else:
        xml = _one(_dim_cluster(1000, _dim_cluster(1000, _dim_reg(1000)).replace("C[%s]", "D[%s]")))
    out = _load_isolated(tmp_path, xml, timeout=20)
    assert out.startswith("SVDERROR"), out


# --- CR-2 (V1-2 class): register size, field bounds and reset widths ---------------------------------------------
# Contract (Orchestrator, accepted into the V1-2 class; user confirms at G2): register size is an int 1..64; field
# bitWidth 1..size; bitOffset >= 0 and bitOffset + bitWidth <= size (after field-dim expansion too); the register's own
# resetValue/resetMask fit in size bits; anything else -> SvdError before allocation. Both real SVDs satisfy this
# (Tester check: ESP 2,053 registers all size 32; NXP 1,280 registers, sizes 32 and 8; 0 violations).

def _sized(size, fields: str | None = None, extra: str = "") -> str:
    return _one(reg("R", "0x0", fields, size=str(size), extra=extra))


@pytest.mark.parametrize("size,fields,extra", [
    (1, field("F", 0, 1), "<resetValue>0x1</resetValue><resetMask>0x1</resetMask>"),
    (8, field("F", 0, 8), "<resetValue>0xFF</resetValue><resetMask>0xFF</resetMask>"),
    (32, field("F", 31, 1), "<resetValue>0xFFFFFFFF</resetValue><resetMask>0xFFFFFFFF</resetMask>"),
    (64, field("F", 0, 64), "<resetValue>0xFFFFFFFFFFFFFFFF</resetValue><resetMask>0xFFFFFFFFFFFFFFFF</resetMask>"),
], ids=["size1", "size8", "size32", "size64"])
def test_a17_size_and_reset_at_bounds_load(tmp_path, size, fields, extra):
    """A17 / CR-2, V1-2 boundary (GREEN control): sizes 1, 8, 32 and 64, a field reaching the top bit, and a reset
    value and mask using every bit of the register load unchanged."""
    dev = load(tmp_path, _sized(size, fields, extra))
    r = R(P(dev, "FOO0"), "R")
    assert r.size == size and r.reset_value == (1 << size) - 1 and r.reset_mask == (1 << size) - 1


@pytest.mark.parametrize("size", [0, 65, 128, 1024])
def test_a18_register_size_out_of_range_raises(tmp_path, size):
    """A18 / CR-2, V1-2: a register size outside 1..64 raises SvdError (0 already does; 65, 128 and 1024 load on
    the current code)."""
    svd = _svd()
    with pytest.raises(svd.SvdError):
        load(tmp_path, _sized(size))


@pytest.mark.parametrize("case", ["width_0", "width_33_in_32", "offset_32_width_1", "offset_plus_width_33",
                                  "width_9_in_8", "width_2pow40", "negative_offset", "field_dim_past_top"])
def test_a19_field_bounds_raise(tmp_path, case):
    """A19 / CR-2, V1-2: field bitWidth outside 1..size, a negative bitOffset, or bitOffset + bitWidth > size
    (also at any field-dim position) raises SvdError (class lock; already enforced on the current code)."""
    svd = _svd()
    xml = {"width_0": _sized(32, field("F", 0, 0)),
           "width_33_in_32": _sized(32, field("F", 0, 33)),
           "offset_32_width_1": _sized(32, field("F", 32, 1)),
           "offset_plus_width_33": _sized(32, field("F", 30, 3)),
           "width_9_in_8": _sized(8, field("F", 0, 9)),
           "width_2pow40": _sized(32, field("F", 0, 1 << 40)),
           "negative_offset": _sized(32, field("F", "-1", 1)),
           "field_dim_past_top": _sized(32, field("F%s", 24, 4, extra="<dim>3</dim><dimIncrement>4</dimIncrement>")),
           }[case]
    with pytest.raises(svd.SvdError):
        load(tmp_path, xml)


@pytest.mark.parametrize("case", ["value_33_bits_in_32", "mask_33_bits_in_32", "value_9_bits_in_8",
                                  "mask_9_bits_in_8", "value_65_bits_in_64", "mask_65_bits_in_64"])
def test_a20_reset_value_or_mask_wider_than_size_raises(tmp_path, case):
    """A20 / CR-2, V1-2: a register's own resetValue or resetMask that does not fit in its size bits raises
    SvdError (no silent truncation, no value wider than the register)."""
    svd = _svd()
    size, tag, value = {"value_33_bits_in_32": (32, "resetValue", "0x100000000"),
                        "mask_33_bits_in_32": (32, "resetMask", "0x1FFFFFFFF"),
                        "value_9_bits_in_8": (8, "resetValue", "0x100"),
                        "mask_9_bits_in_8": (8, "resetMask", "0x1FF"),
                        "value_65_bits_in_64": (64, "resetValue", "0x10000000000000000"),
                        "mask_65_bits_in_64": (64, "resetMask", "0x1FFFFFFFFFFFFFFFF")}[case]
    other = "resetMask" if tag == "resetValue" else "resetValue"
    extra = f"<{tag}>{value}</{tag}><{other}>0x0</{other}>"
    with pytest.raises(svd.SvdError):
        load(tmp_path, _sized(size, None, extra))


@pytest.mark.parametrize("level", ["register", "cluster", "peripheral", "device"])
def test_a21_huge_size_raises_svderror_without_allocating(tmp_path, level):
    """A21 / CR-2, V1-2: size 0xFFFFFFFFFFFF (own, or inherited from cluster, peripheral or device level) raises
    SvdError in a child process with a 1 GiB address space and 20 s; no MemoryError/OverflowError escapes."""
    huge = "0xFFFFFFFFFFFF"
    if level == "register":
        xml = _sized(huge)
    elif level == "cluster":
        xml = _one(f"<cluster><name>C</name><addressOffset>0x0</addressOffset><size>{huge}</size>"
                   + reg("R", "0x0", size=None) + "</cluster>")
    elif level == "peripheral":
        xml = device(periph("FOO0", "0x0", reg("R", "0x0", size=None), group="FOO", extra=f"<size>{huge}</size>"))
    else:
        xml = device(periph("FOO0", "0x0", reg("R", "0x0", size=None), group="FOO"),
                     ESP_DEFAULTS + f"  <size>{huge}</size>\n")
    out = _load_isolated(tmp_path, xml, timeout=20)
    assert out.startswith("SVDERROR"), out


# --- Amendment 2, N-1 (AC1): an INHERITED resetValue/resetMask wider than the register is masked to its size ------
# Contract (plan §10 amendment 2, user decision 2026-12-17): a resetValue or resetMask inherited from the device,
# peripheral or cluster that is wider than the register's size is masked to the register's size bits. A register's OWN
# too-wide value still raises SvdError (CR-2; locked by A20/A22/A23, kept unchanged).

_N1_CASES = {
    # case: (device defaults, peripheral extra, register body) -> expected (size, reset_value, reset_mask)
    "device_mask_into_8bit": (ESP_DEFAULTS, "", reg("R", "0x0", field("F", 0, 8), size="8"), (8, 0x00, 0xFF)),
    "device_value_and_mask_into_16bit": (
        "  <resetValue>0x12345678</resetValue>\n  <resetMask>0xFFFFFFFF</resetMask>\n", "",
        reg("R", "0x0", field("F", 0, 16), size="16"), (16, 0x5678, 0xFFFF)),
    "peripheral_value_and_mask_into_8bit": (
        "", "      <resetValue>0xABCD</resetValue>\n      <resetMask>0xFFFF</resetMask>\n",
        reg("R", "0x0", field("F", 0, 8), size="8"), (8, 0xCD, 0xFF)),
    "cluster_value_and_mask_into_8bit": (
        ESP_DEFAULTS, "",
        "        <cluster>\n          <name>C</name>\n          <description>c</description>\n"
        "          <addressOffset>0x0</addressOffset>\n          <resetValue>0x1A5</resetValue>\n"
        "          <resetMask>0x3FF</resetMask>\n" + reg("R", "0x0", field("F", 0, 8), size="8")
        + "        </cluster>\n", (8, 0xA5, 0xFF)),
    "own_value_fits_inherited_mask_too_wide": (
        ESP_DEFAULTS, "", reg("R", "0x0", field("F", 0, 8), size="8", extra="<resetValue>0x12</resetValue>"),
        (8, 0x12, 0xFF)),
    "own_mask_fits_inherited_value_too_wide": (
        "  <resetValue>0x1234</resetValue>\n  <resetMask>0xFFFFFFFF</resetMask>\n", "",
        reg("R", "0x0", field("F", 0, 8), size="8", extra="<resetMask>0x0F</resetMask>"), (8, 0x34, 0x0F)),
    "fits_already_unchanged_control": (
        "  <resetValue>0x5</resetValue>\n  <resetMask>0xFF</resetMask>\n", "",
        reg("R", "0x0", field("F", 0, 8), size="8"), (8, 0x05, 0xFF)),
}


@pytest.mark.parametrize("case", sorted(_N1_CASES))
def test_a25_inherited_reset_wider_than_register_is_masked(tmp_path, case):
    """A25 / amendment 2 N-1, AC1: a resetValue/resetMask inherited from device, peripheral or cluster level that is
    wider than an 8- or 16-bit register is masked to the register's size (no error, no value wider than the
    register); own values that fit are kept; `fits_already_unchanged_control` is a GREEN control."""
    defaults, pextra, body, want = _N1_CASES[case]
    dev = load(tmp_path, device(periph("FOO0", "0x40000000", body, group="FOO", extra=pextra), defaults))
    (r,) = P(dev, "FOO0").registers
    assert (r.size, r.reset_value, r.reset_mask) == want
    assert r.reset_value <= (1 << r.size) - 1 and r.reset_mask <= (1 << r.size) - 1


@pytest.mark.parametrize("tag,value", [("resetValue", "0x100"), ("resetMask", "0x1FF")])
def test_a25_own_too_wide_still_raises_with_inherited_defaults(tmp_path, tag, value):
    """A25 / amendment 2 N-1 boundary, CR-2 kept: masking applies only to INHERITED values. A register's own
    resetValue/resetMask wider than its 8 bits still raises SvdError, also when device defaults are present (GREEN
    control on the current code; guards the N-1 fix against masking own values too)."""
    svd = _svd()
    body = reg("R", "0x0", field("F", 0, 8), size="8", extra=f"<{tag}>{value}</{tag}>")
    with pytest.raises(svd.SvdError):
        load(tmp_path, device(periph("FOO0", "0x40000000", body, group="FOO"), ESP_DEFAULTS))
