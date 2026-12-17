"""Read a CMSIS-SVD register description into a normalized, frozen model (plan 2026-12-15-registers, AC1).

Handles exactly the shapes seen in the two real files (ESP32-S3 `esp32s3.svd` v21, NXP `LPC55S69_cm33_core0.xml`):
  - inherited defaults device -> peripheral -> cluster -> register for size, access, resetValue and resetMask;
  - `derivedFrom` on peripherals (the derived peripheral keeps its own base address and holds no copied registers);
  - `dim`/`dimIncrement`/`dimIndex` (none, `4-7` range, `1,2,3,4` list) on registers, clusters and fields, with
    `%s` / `[%s]` names; registers inside clusters are named `<CLUSTER><i>_<REG>` (amendment 1, CR-1c);
  - `alternateGroup`, `enumeratedValues`, `modifiedWriteValues` (a field without its own inherits the register's);
  - number literals: `0x` hex, decimal and `#` binary.
Shapes not seen in either file raise `SvdError("unsupported ...")`; malformed XML or missing required elements raise
`SvdError`. Stdlib only (pyexpat + `xml.etree.ElementTree.TreeBuilder`): any DOCTYPE or ENTITY declaration is refused
by the parser itself, in every encoding, before anything is expanded. Caps (V1-2 / CR-2, confirmed at G2): `dim`
1..65536 per array, at most 1,000,000 expanded registers per device (counted before expanding), register size 1..64
bits, fields and the register's own reset value/mask inside that size (inherited ones are masked to it).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


class SvdError(Exception):
    """The SVD file is missing, malformed, or uses a shape this reader does not support."""


@dataclass(frozen=True)
class Enum:
    name: str
    value: int
    description: str


@dataclass(frozen=True)
class Field:
    name: str
    bit_offset: int
    bit_width: int
    access: str | None
    description: str
    enums: tuple[Enum, ...]
    modified_write_values: str | None


@dataclass(frozen=True)
class Register:
    name: str
    offset: int
    size: int
    access: str | None
    reset_value: int
    reset_mask: int
    description: str
    alternate_group: str | None
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Peripheral:
    name: str
    group: str | None
    base_address: int
    derived_from: str | None
    description: str
    registers: tuple[Register, ...]


@dataclass(frozen=True)
class Device:
    name: str
    version: str
    vendor: str
    peripherals: tuple[Peripheral, ...]


_HEX_RE = re.compile(r"0x[0-9A-Fa-f]+")
_DEC_RE = re.compile(r"[0-9]+")
_BIN_RE = re.compile(r"#[01]+")
_RANGE_RE = re.compile(r"([0-9]+)-([0-9]+)")
_INDEX_RE = re.compile(r"[A-Za-z0-9_]+")
MAX_DIM = 65536                 # per array (register, cluster or field dim)
MAX_REGISTERS = 1_000_000       # expanded registers per device
MAX_SIZE = 64                   # register size in bits
_PROPS = (("size", "size"), ("access", "access"), ("resetValue", "reset_value"), ("resetMask", "reset_mask"))


def parse_number(text: str) -> int:
    """`0x…` hex, plain ASCII decimal or `#…` binary; anything else (signs, spaces, `_`, unicode digits, other
    prefixes) raises SvdError. Only an exact str is accepted (L1)."""
    if type(text) is not str:
        raise TypeError(f"parse_number needs a str, got {type(text).__name__}")
    if _HEX_RE.fullmatch(text):
        return int(text[2:], 16)
    if _DEC_RE.fullmatch(text):
        return int(text, 10)
    if _BIN_RE.fullmatch(text):
        return int(text[1:], 2)
    raise SvdError(f"not an SVD number literal: {text!r}")


# ----------------------------------------------------------------------------------------------- element helpers

def _text(el: ET.Element, tag: str, where: str, *, required: bool = False) -> str | None:
    child = el.find(tag)
    value = None if child is None else (child.text or "").strip()
    if required and not value:
        raise SvdError(f"{where}: missing <{tag}>")
    return value if value else None


def _number(el: ET.Element, tag: str, where: str, *, required: bool = False) -> int | None:
    text = _text(el, tag, where, required=required)
    if text is None:
        return None
    try:
        return parse_number(text)
    except SvdError as exc:
        raise SvdError(f"{where}: <{tag}> {exc}") from None


def _refuse(el: ET.Element, where: str, *, derived: bool = True, tags: tuple[str, ...] = ()) -> None:
    if derived and "derivedFrom" in el.attrib:
        raise SvdError(f"{where}: unsupported derivedFrom on <{el.tag}>")
    for tag in tags:
        if el.find(tag) is not None:
            raise SvdError(f"{where}: unsupported <{tag}>")


def _inherit(el: ET.Element, props: dict, where: str) -> dict:
    out = dict(props)
    for tag, key in _PROPS:
        if key == "access":
            value = _text(el, tag, where)
        else:
            value = _number(el, tag, where)
        if value is not None:
            out[key] = value
    return out


def _dim_count(el: ET.Element, where: str) -> int:
    """Number of array elements of `el` (1 without <dim>); outside 1..MAX_DIM -> SvdError before any expansion."""
    if el.find("dim") is None:
        return 1
    count = _number(el, "dim", where, required=True)
    if not 1 <= count <= MAX_DIM:
        raise SvdError(f"{where}: unsupported <dim> {count} (allowed 1..{MAX_DIM})")
    return count


def _count_registers(container: ET.Element, where: str) -> int:
    """Registers that expansion would create (nested dims multiply), without creating any."""
    total = 0
    for child in container:
        if child.tag == "register":
            total += _dim_count(child, f"{where}.{_text(child, 'name', where) or '?'}")
        elif child.tag == "cluster":
            cwhere = f"{where}.{_text(child, 'name', where) or '?'}"
            total += _dim_count(child, cwhere) * _count_registers(child, cwhere)
    return total


def _expand(el: ET.Element, name: str, where: str) -> list[tuple[str, int]]:
    """dim expansion: [(expanded name, position * dimIncrement)]; no dim -> [(name, 0)]."""
    if el.find("dim") is None:
        if "%s" in name:
            raise SvdError(f"{where}: name {name!r} has %s but no <dim>")
        return [(name, 0)]
    count = _dim_count(el, where)
    step = _number(el, "dimIncrement", where)
    if step is None:
        raise SvdError(f"{where}: <dim> without <dimIncrement>")
    if "%s" not in name:
        raise SvdError(f"{where}: <dim> on a name without %s: {name!r}")
    index_text = _text(el, "dimIndex", where)
    if index_text is None:
        indices = [str(i) for i in range(count)]
    elif (m := _RANGE_RE.fullmatch(index_text)) is not None:
        lo, hi = int(m.group(1)), int(m.group(2))
        if hi < lo:
            raise SvdError(f"{where}: <dimIndex> range {index_text!r} runs backwards")
        indices = [str(i) for i in range(lo, hi + 1)]
    else:
        indices = [s.strip() for s in index_text.split(",")]
        if not all(_INDEX_RE.fullmatch(s) for s in indices):
            raise SvdError(f"{where}: unsupported <dimIndex> {index_text!r}")
    if len(indices) != count:
        raise SvdError(f"{where}: <dim> {count} but <dimIndex> has {len(indices)} entries")
    if len(set(indices)) != len(indices):
        raise SvdError(f"{where}: duplicate entries in <dimIndex> {index_text!r}")
    pattern = "[%s]" if "[%s]" in name else "%s"
    return [(name.replace(pattern, idx), pos * step) for pos, idx in enumerate(indices)]


# ----------------------------------------------------------------------------------------------- model builders

def _enums(field_el: ET.Element, where: str) -> tuple[Enum, ...]:
    out = []
    for block in field_el.findall("enumeratedValues"):
        _refuse(block, where)
        for ev in block.findall("enumeratedValue"):
            name = _text(ev, "name", f"{where} enumeratedValue", required=True)
            value = _number(ev, "value", f"{where} enumeratedValue {name}", required=True)
            out.append(Enum(name=name, value=value, description=_text(ev, "description", where) or ""))
    return tuple(out)


def _fields(reg_el: ET.Element, size: int, access: str | None, mwv: str | None, where: str) -> tuple[Field, ...]:
    block = reg_el.find("fields")
    if block is None:
        return ()
    out: list[Field] = []
    for f in block.findall("field"):
        _refuse(f, where, tags=("bitRange", "lsb", "msb"))
        name = _text(f, "name", f"{where} field", required=True)
        fwhere = f"{where}.{name}"
        offset = _number(f, "bitOffset", fwhere, required=True)
        width = _number(f, "bitWidth", fwhere, required=True)
        if not 1 <= width <= size:
            raise SvdError(f"{fwhere}: <bitWidth> {width} outside 1..{size} (register size)")
        description = _text(f, "description", fwhere) or ""
        enums = _enums(f, fwhere)
        f_access = _text(f, "access", fwhere) or access
        f_mwv = _text(f, "modifiedWriteValues", fwhere) or mwv
        for fname, step in _expand(f, name, fwhere):
            bit = offset + step
            if bit + width > size:
                raise SvdError(f"{fwhere}: bits {bit + width - 1}:{bit} outside a {size}-bit register")
            out.append(Field(name=fname, bit_offset=bit, bit_width=width, access=f_access, description=description,
                             enums=enums, modified_write_values=f_mwv))
    names = [x.name for x in out]
    if len(set(names)) != len(names):
        raise SvdError(f"{where}: duplicate field names")
    return tuple(out)


def _register(el: ET.Element, props: dict, prefix: str, base: int, where: str) -> list[Register]:
    _refuse(el, where, tags=("alternateRegister",))
    name = _text(el, "name", f"{where} register", required=True)
    rwhere = f"{where}.{name}"
    offset = _number(el, "addressOffset", rwhere, required=True)
    p = _inherit(el, props, rwhere)
    size = p.get("size")
    if size is None:
        raise SvdError(f"{rwhere}: no register <size> (own or inherited)")
    if not 1 <= size <= MAX_SIZE:
        raise SvdError(f"{rwhere}: unsupported register <size> {size} (allowed 1..{MAX_SIZE})")
    full = (1 << size) - 1
    for tag in ("resetValue", "resetMask"):           # the register's own values must fit (inherited: unchanged)
        own = _number(el, tag, rwhere)
        if own is not None and own > full:
            raise SvdError(f"{rwhere}: own <{tag}> {own:#x} wider than the {size}-bit register")
    # Own values were checked above, so `& full` only narrows values inherited from a wider default (N-1).
    if p.get("reset_value") is None:
        reset_value, reset_mask = 0, 0          # reset undefined: an empty mask, never a guessed value
    else:
        reset_value = p["reset_value"] & full
        reset_mask = full if p.get("reset_mask") is None else p["reset_mask"] & full
    description = _text(el, "description", rwhere) or ""
    alternate = _text(el, "alternateGroup", rwhere)
    fields = _fields(el, size, p.get("access"), _text(el, "modifiedWriteValues", rwhere), rwhere)
    return [Register(name=prefix + rname, offset=base + offset + step, size=size, access=p.get("access"),
                     reset_value=reset_value, reset_mask=reset_mask, description=description,
                     alternate_group=alternate, fields=fields)
            for rname, step in _expand(el, name, rwhere)]


def _walk(container: ET.Element, props: dict, prefix: str, base: int, where: str) -> list[Register]:
    out: list[Register] = []
    for child in container:
        if child.tag == "register":
            out += _register(child, props, prefix, base, where)
        elif child.tag == "cluster":
            _refuse(child, where)
            name = _text(child, "name", f"{where} cluster", required=True)
            cwhere = f"{where}.{name}"
            offset = _number(child, "addressOffset", cwhere, required=True)
            cprops = _inherit(child, props, cwhere)
            for cname, step in _expand(child, name, cwhere):
                out += _walk(child, cprops, f"{prefix}{cname}_", base + offset + step, cwhere)
    return out


def _peripheral(el: ET.Element, props: dict) -> Peripheral:
    name = _text(el, "name", "peripheral", required=True)
    where = f"peripheral {name}"
    _refuse(el, where, derived=False, tags=("dim",))
    base = _number(el, "baseAddress", where, required=True)
    derived = el.get("derivedFrom")
    block = el.find("registers")
    if derived is not None:
        if not derived.strip():
            raise SvdError(f"{where}: empty derivedFrom")
        if block is not None:
            raise SvdError(f"{where}: unsupported derivedFrom with its own <registers>")
        registers: list[Register] = []
    else:
        registers = [] if block is None else _walk(block, _inherit(el, props, where), "", 0, where)
    names = [r.name for r in registers]
    if len(set(names)) != len(names):
        dup = sorted(n for n, k in Counter(names).items() if k > 1)
        raise SvdError(f"{where}: duplicate register names {dup[:5]}")
    return Peripheral(name=name, group=_text(el, "groupName", where), base_address=base, derived_from=derived,
                      description=_text(el, "description", where) or "", registers=tuple(registers))


def _refuse_doctype(*_args) -> None:
    raise SvdError("unsupported: DOCTYPE/DTD declaration in an SVD file")


def _refuse_entity(*_args) -> None:
    raise SvdError("unsupported: ENTITY declaration in an SVD file")


def _parse_xml(data: bytes) -> ET.Element:
    """Parse with expat directly so that a DOCTYPE or ENTITY declaration is refused by the parser at the moment it is
    seen (any encoding expat reads, before any entity is expanded); comments and CDATA are ordinary content."""
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _refuse_doctype
    parser.EntityDeclHandler = _refuse_entity
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise SvdError(f"malformed XML: {exc}") from None
    return builder.close()


def load_svd(path: Path | str) -> Device:
    """Parse the SVD file at `path` (str or Path). Raises SvdError for a missing, malformed or unsupported file."""
    if type(path) is not str and not isinstance(path, Path):
        raise TypeError(f"load_svd needs a str or Path, got {type(path).__name__}")
    if path == "":
        raise ValueError("load_svd needs a non-empty path")
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SvdError(f"cannot read SVD file {Path(path).name}: {exc.strerror or exc}") from None
    root = _parse_xml(data)
    if root.tag != "device":
        raise SvdError(f"root element is <{root.tag}>, expected <device>")
    name = _text(root, "name", "device", required=True)
    version = _text(root, "version", "device", required=True)
    block = root.find("peripherals")
    if block is None or not block.findall("peripheral"):
        raise SvdError("device: no <peripherals>")
    props = _inherit(root, {}, "device")
    total = 0
    for el in block.findall("peripheral"):
        regs_el = el.find("registers")
        if regs_el is not None and el.get("derivedFrom") is None:
            total += _count_registers(regs_el, f"peripheral {_text(el, 'name', 'peripheral') or '?'}")
            if total > MAX_REGISTERS:
                raise SvdError(f"unsupported: more than {MAX_REGISTERS} expanded registers in the device")
    peripherals = tuple(_peripheral(el, props) for el in block.findall("peripheral"))
    by_name: dict[str, Peripheral] = {}
    for p in peripherals:
        if p.name in by_name:
            raise SvdError(f"duplicate peripheral name {p.name}")
        by_name[p.name] = p
    for p in peripherals:
        if p.derived_from is None:
            continue
        target = by_name.get(p.derived_from)
        if target is None:
            raise SvdError(f"peripheral {p.name}: derivedFrom {p.derived_from!r} not found")
        if target.derived_from is not None:
            raise SvdError(f"peripheral {p.name}: unsupported chained derivedFrom ({p.derived_from} is derived)")
    return Device(name=name, version=version, vendor=_text(root, "vendor", "device") or "", peripherals=peripherals)
