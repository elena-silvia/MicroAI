"""Build registers.json from a vendor SVD and cross-check it against the PDF chunks (plan 2026-12-15-registers).

Usage:
    python -m ingest.registers --part ESP32-S3            # chunks: data/chunks/*.jsonl whose chunks are this part
    python -m ingest.registers --all --chunks a.jsonl b.jsonl

For each part it verifies the SVD checksum (data/sources.yaml), loads the SVD (ingest.svd), builds the register data,
matches register chunks / register tables to SVD registers, and writes data/structured/<part>/registers.json and
crosscheck.json atomically. One report line per part:
    <part>: peripherals=N registers=N fields=N match=a mismatch=b svd_only=c pdf_only=d ambiguous=e
Exit codes: 0 ok, 1 SvdError / ChecksumError / ValueError, 2 usage error.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from ingest import download
from ingest.svd import Device, SvdError, load_svd

ROOT = Path(__file__).resolve().parents[1]
STRUCTURED_DIR = ROOT / "data" / "structured"
CHUNKS_DIR = ROOT / "data" / "chunks"
SOURCES = download.SOURCES
RAW_DIR = download.RAW_DIR

PARTS = {"ESP32-S3": "esp", "LPC55S69": "nxp"}      # part -> chunk matching style (plan AC3)
STATUSES = ("match", "mismatch", "svd_only", "pdf_only", "ambiguous")

# ESP TRM access codes -> SVD access (fixed; from the TRM legend). Anything else is reported "unmapped" (L3).
ACCESS_MAP: dict[str, str] = {
    "R/W": "read-write",
    "R/W/SC": "read-write",
    "R/W/SS": "read-write",
    "R/W/SS/SC": "read-write",
    "R/WTC/SS": "read-write",
    "R/SS/WTC": "read-write",
    "RO": "read-only",
    "WO": "write-only",
    "WT": "write-only",
}

_HEX_RE = re.compile(r"0x[0-9A-Fa-f]+")
_ESP_FIELD_RE = re.compile(r"- ([A-Za-z][A-Za-z0-9_]*(?:\[\d+(?::\d+)?\])?)(?: \(([^)]*)\))?(?::|$)")
# reset cell: any text with at most one level of nested parentheses, e.g. `(reset 1 (R/W))` (R1-1)
_NXP_FIELD_RE = re.compile(r"- Bits? (\d+)(?::(\d+))?, ([A-Za-z_][A-Za-z0-9_]*)"
                           r"(?: \(reset ((?:[^()]|\([^()]*\))*)\))?:")
_NXP_RESERVED_RE = re.compile(r"- Bits? \d+(?::\d+)?(?: \(reset [^)]*\))?: Reserved", re.IGNORECASE)
_RESET_HEX_RE = re.compile(r"0[xX][0-9A-Fa-f]+")
_RESET_DEC_RE = re.compile(r"[0-9]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_CHUNK_KEYS = ("chunk_id", "doc_id", "revision", "page_start", "page_end", "register_name", "register_address",
               "section_path", "text")


# ----------------------------------------------------------------------------------------------- small helpers

def _hex(value: int, digits: int = 8) -> str:
    return f"0x{value:0{digits}X}"


def _to_int(value, what: str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and _HEX_RE.fullmatch(value):
        return int(value, 16)
    raise ValueError(f"{what}: expected an int or a 0x-hex string, got {value!r}")


def _bits(offset: int, width: int) -> str:
    return str(offset) if width == 1 else f"{offset + width - 1}:{offset}"


def _need_str(name: str, value) -> None:
    if type(value) is not str:
        raise TypeError(f"{name} must be a str, got {type(value).__name__}")


def _need_path(name: str, value) -> None:
    if type(value) is not str and not isinstance(value, Path):
        raise TypeError(f"{name} must be a str or Path, got {type(value).__name__}")
    if value == "":
        raise ValueError(f"{name} must not be empty")


_PERIPHERAL_KEYS = ("name", "registers")
_REGISTER_KEYS = ("name", "offset", "access", "fields")
_FIELD_KEYS = ("name", "bits", "access", "reset")


def _need_registers(registers) -> list:
    """Validate the shape of a registers dict (as build_registers writes it) before use: a wrong outer type is a
    TypeError (L1); a malformed content (missing key, wrong container, non-str name, bad offset) is a ValueError
    naming the place, never a KeyError/TypeError from deep inside (V1-3)."""
    if type(registers) is not dict:
        raise TypeError(f"registers must be a dict, got {type(registers).__name__}")
    if "peripherals" not in registers:
        raise ValueError("malformed registers dict: no 'peripherals'")
    peripherals = registers["peripherals"]
    if type(peripherals) is not list:
        raise ValueError("malformed registers dict: 'peripherals' must be a list")
    for i, p in enumerate(peripherals):
        if type(p) is not dict or any(k not in p for k in _PERIPHERAL_KEYS):
            raise ValueError(f"malformed registers dict: peripheral #{i} needs keys {list(_PERIPHERAL_KEYS)}")
        if type(p["name"]) is not str or type(p["registers"]) is not list:
            raise ValueError(f"malformed registers dict: peripheral #{i} needs a str name and a registers list")
        derived = p.get("derived_from")
        if derived is not None and type(derived) is not str:
            raise ValueError(f"malformed registers dict: {p['name']}.derived_from must be a str or null")
        for j, r in enumerate(p["registers"]):
            where = f"{p['name']} register #{j}"
            if type(r) is not dict or any(k not in r for k in _REGISTER_KEYS):
                raise ValueError(f"malformed registers dict: {where} needs keys {list(_REGISTER_KEYS)}")
            if type(r["name"]) is not str or type(r["fields"]) is not list:
                raise ValueError(f"malformed registers dict: {where} needs a str name and a fields list")
            _to_int(r["offset"], f"malformed registers dict: {where} offset")
            for f in r["fields"]:
                if type(f) is not dict or any(k not in f for k in _FIELD_KEYS) or type(f["name"]) is not str:
                    raise ValueError(f"malformed registers dict: a field of {where} needs keys {list(_FIELD_KEYS)}")
    return peripherals


# ----------------------------------------------------------------------------------------------- build

def build_registers(device: Device, *, source: dict) -> dict:
    """The registers.json dict (AC2), without citations: source block, counts and every peripheral, register (after
    array expansion) and field of the SVD. Register-level numbers are "0x…" strings; bit positions, field resets
    (null when outside the reset mask) and enum values are ints."""
    if not isinstance(device, Device):
        raise TypeError(f"device must be an ingest.svd.Device, got {type(device).__name__}")
    if type(source) is not dict:
        raise TypeError(f"source must be a dict, got {type(source).__name__}")
    for key in ("id", "sha256"):
        if type(source.get(key)) is not str or not source[key]:
            raise ValueError(f"source needs a non-empty str {key!r}")
    src = {key: source[key] for key in ("id", "vendor", "part", "revision", "filename", "url", "sha256")
           if key in source}
    src.update(svd_device=device.name, svd_vendor=device.vendor, svd_version=device.version)

    peripherals, n_regs, n_fields, n_enums = [], 0, 0, 0
    for p in device.peripherals:
        regs = []
        for r in p.registers:
            fields = []
            for f in r.fields:
                mask = ((1 << f.bit_width) - 1) << f.bit_offset
                reset = (r.reset_value & mask) >> f.bit_offset if r.reset_mask & mask == mask else None
                fields.append({
                    "name": f.name, "bit_offset": f.bit_offset, "bit_width": f.bit_width,
                    "bits": _bits(f.bit_offset, f.bit_width), "access": f.access, "reset": reset,
                    "description": f.description,
                    "enums": [{"name": e.name, "value": e.value, "description": e.description} for e in f.enums],
                    "modified_write_values": f.modified_write_values,
                })
                n_enums += len(f.enums)
            n_fields += len(fields)
            regs.append({
                "name": r.name, "offset": _hex(r.offset, 4), "size": r.size, "access": r.access,
                "reset_value": _hex(r.reset_value), "reset_mask": _hex(r.reset_mask), "description": r.description,
                "alternate_group": r.alternate_group, "fields": fields, "citations": [],
            })
        n_regs += len(regs)
        peripherals.append({
            "name": p.name, "group": p.group, "base_address": _hex(p.base_address), "derived_from": p.derived_from,
            "description": p.description, "registers": regs,
        })
    counts = {"peripherals": len(peripherals), "registers": n_regs, "fields": n_fields, "enums": n_enums}
    return {"source": src, "counts": counts, "peripherals": peripherals}


# ----------------------------------------------------------------------------------------------- cross-check

def _takes_part(c: dict) -> bool:
    """Whether a chunk takes part in the cross-check; validates the two keys that decide it (V1-3: ValueError)."""
    where = f"chunk {c.get('chunk_id', '?')!r}"
    if "chunk_type" not in c:
        raise ValueError(f"{where}: no chunk_type")
    if type(c["chunk_type"]) is not str or not c["chunk_type"]:
        raise ValueError(f"{where}: chunk_type must be a non-empty str, got {c['chunk_type']!r}")
    name = c.get("register_name")
    if name is not None and (type(name) is not str or not name):
        raise ValueError(f"{where}: register_name must be a non-empty str or null, got {name!r}")
    return c["chunk_type"] == "register" or name is not None


def _check_chunk(c: dict) -> None:
    where = f"chunk {c.get('chunk_id', '?')!r}"
    missing = [k for k in _CHUNK_KEYS if k not in c]
    if missing:
        raise ValueError(f"{where}: register chunk without {missing}")
    if type(c["chunk_id"]) is not str or type(c["doc_id"]) is not str:
        raise ValueError(f"{where}: chunk_id and doc_id must be str")
    if type(c["page_start"]) is not int or type(c["page_end"]) is not int:
        raise ValueError(f"{where}: page_start/page_end must be int")
    if type(c["register_name"]) is not str or not c["register_name"]:
        raise ValueError(f"{where}: register chunk without a register_name")
    if type(c["register_address"]) is not str or not _HEX_RE.fullmatch(c["register_address"]):
        raise ValueError(f"{where}: register_address must be a 0x-hex string, got {c['register_address']!r}")
    if type(c["text"]) is not str:
        raise ValueError(f"{where}: text must be a str")
    if type(c["section_path"]) is not list or not all(type(s) is str for s in c["section_path"]):
        raise ValueError(f"{where}: section_path must be a list of str")


def _group_hint(section_path: list, groups: set) -> list:
    """NXP: the peripheral group named in the nearest section title (e.g. `34.6.1 USART configuration register`)."""
    for title in reversed(section_path):
        hits = sorted({t for t in _TOKEN_RE.findall(title) if t in groups})
        if hits:
            return hits
    return []


def _pdf_fields(style: str, chunks: list, prefix: str | None) -> tuple[dict, list]:
    """Field lines of all chunks of one register -> ({name: [info, ...]}, unparsed lines)."""
    fields: dict[str, list] = defaultdict(list)
    unparsed: list[str] = []
    for c in chunks:
        for line in c["text"].splitlines():
            line = line.strip()
            if not line.startswith("- "):
                continue
            if style == "esp":
                m = _ESP_FIELD_RE.match(line)
                if not m:
                    unparsed.append(line[:120])
                    continue
                name = m.group(1)
                if prefix and name.startswith(prefix + "_"):
                    name = name[len(prefix) + 1:]
                info = {"access": m.group(2)}
            else:
                if _NXP_RESERVED_RE.match(line):
                    continue
                m = _NXP_FIELD_RE.match(line)
                if not m:
                    unparsed.append(line[:120])
                    continue
                a, b = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else None
                bits = str(a) if b is None or a == b else f"{max(a, b)}:{min(a, b)}"
                name, info = m.group(3), {"bits": bits, "reset": m.group(4)}
            if info not in fields[name]:
                fields[name].append(info)
    return fields, sorted(set(unparsed))


def _pdf_reset(text: str) -> int | None:
    """A PDF reset cell with an explicit base: `0x`/`0X` -> hex, plain digits (leading zeros allowed) -> decimal.
    Anything else (`NA`, `-`, empty, text) -> None, i.e. "not compared" (L3); never raises."""
    t = text.strip()
    if _RESET_HEX_RE.fullmatch(t):
        return int(t[2:], 16)
    if _RESET_DEC_RE.fullmatch(t):
        return int(t, 10)
    return None


def _compare(style: str, reg: dict, chunks: list, prefix: str | None) -> dict:
    offset = _to_int(reg["offset"], f"{reg['name']} offset")
    diffs, unmapped, not_compared = [], [], []
    for addr in sorted({int(c["register_address"], 16) for c in chunks}):
        if addr != offset:
            diffs.append({"item": "offset", "svd": _hex(offset, 4), "pdf": _hex(addr, 4)})
    pdf, unparsed = _pdf_fields(style, chunks, prefix)
    svd = {f["name"]: f for f in reg["fields"]}
    for name in sorted(set(svd) - set(pdf)):
        diffs.append({"item": "field_missing_in_pdf", "field": name})
    for name in sorted(set(pdf) - set(svd)):
        diffs.append({"item": "field_not_in_svd", "field": name})
    for name in sorted(set(svd) & set(pdf)):
        f = svd[name]
        for info in pdf[name]:
            if style == "esp":
                code = info["access"]
                want = f["access"] if f["access"] is not None else reg["access"]
                if code is None:
                    not_compared.append({"field": name, "what": "access", "reason": "no access code in the PDF"})
                elif code not in ACCESS_MAP:
                    unmapped.append({"field": name, "code": code, "svd": want})
                elif ACCESS_MAP[code] != want:
                    diffs.append({"item": "access", "field": name, "svd": want, "pdf": code})
                continue
            if info["bits"] != f["bits"]:
                diffs.append({"item": "bits", "field": name, "svd": f["bits"], "pdf": info["bits"]})
            text = info["reset"]
            if text is None:
                continue
            value = _pdf_reset(text)
            if value is None:
                not_compared.append({"field": name, "what": "reset", "reason": f"PDF reset {text!r}"})
            elif f["reset"] is None:
                not_compared.append({"field": name, "what": "reset", "reason": "SVD reset undefined (mask)"})
            elif value != f["reset"]:
                diffs.append({"item": "reset", "field": name, "svd": f["reset"], "pdf": text})
    return {"differences": diffs, "unmapped": unmapped, "not_compared": not_compared, "unparsed": unparsed}


def _citation(c: dict) -> dict:
    return {"doc_id": c["doc_id"], "revision": c["revision"], "page_start": c["page_start"],
            "page_end": c["page_end"], "chunk_id": c["chunk_id"]}


def _cite_key(c: dict) -> tuple:
    return (c["doc_id"], c["page_start"], c["page_end"], c["chunk_id"])


def crosscheck(registers: dict, chunks: list[dict], *, part: str) -> tuple[dict, dict]:
    """Match register chunks / register tables to SVD registers and compare them (AC3).

    Returns (a copy of `registers` with `citations` on matched registers, the crosscheck report). Never mutates its
    inputs; never picks one of several candidates (`ambiguous`); every status is counted."""
    peripherals = _need_registers(registers)
    if type(chunks) is not list:
        raise TypeError(f"chunks must be a list of dicts, got {type(chunks).__name__}")
    bad = [type(c).__name__ for c in chunks if type(c) is not dict]
    if bad:
        raise TypeError(f"chunks must be a list of dicts, got items of type {sorted(set(bad))}")
    _need_str("part", part)
    if part not in PARTS:
        raise ValueError(f"unknown part {part!r}; expected one of {sorted(PARTS)}")
    style = PARTS[part]

    out = copy.deepcopy(registers)
    out_peripherals = out["peripherals"]
    by_group: dict[str, list] = defaultdict(list)      # group -> [(peripheral name, {register name: reg})]
    owners: list = []
    for p in out_peripherals:
        regs = {r["name"]: r for r in p["registers"]}
        if p.get("derived_from") is None and regs:
            owners.append((p["name"], regs))
            if p.get("group"):
                by_group[p["group"]].append((p["name"], regs))

    resolved: dict[tuple, list] = defaultdict(list)   # (peripheral, register) -> [(chunk, prefix)]
    ambiguous: dict[tuple, set] = defaultdict(set)
    pdf_only: dict[tuple, set] = defaultdict(set)
    for c in chunks:
        if not _takes_part(c):
            continue                                    # text and plain table chunks take no part
        _check_chunk(c)
        name, addr = c["register_name"], _hex(int(c["register_address"], 16), 4)
        cands: list[tuple] = []
        hint: tuple = ()
        if style == "esp":
            stem = name[:-4] if name.endswith("_REG") else None
            for i, ch in enumerate(stem or ""):
                if ch == "_":
                    group, reg_name = stem[:i], stem[i + 1:]
                    cands += [(pname, reg_name, group) for pname, regs in by_group.get(group, []) if reg_name in regs]
        else:
            hint = tuple(_group_hint(c["section_path"], set(by_group)))
            pool = [x for g in hint for x in by_group[g]] if hint else owners
            cands = [(pname, name, None) for pname, regs in pool if name in regs]
        if len(cands) == 1:
            pname, reg_name, prefix = cands[0]
            resolved[(pname, reg_name)].append((c, prefix))
        elif cands:
            key = (name, addr, tuple(sorted((p, r) for p, r, _ in cands)))
            ambiguous[key].add(c["chunk_id"])
        else:
            pdf_only[(name, addr, hint)].add(c["chunk_id"])

    entries, counts = [], dict.fromkeys(STATUSES, 0)
    counts.update(unmapped_access=0, not_compared=0)
    for p in out_peripherals:
        for r in p["registers"]:
            hits = resolved.get((p["name"], r["name"]), [])
            entry = {"peripheral": p["name"], "register": r["name"], "status": "svd_only", "differences": [],
                     "unmapped": [], "not_compared": [], "unparsed": [], "chunks": []}
            cites = {}
            if hits:
                prefixes = {prefix for _, prefix in hits}
                cmp = _compare(style, r, [c for c, _ in hits], prefixes.pop() if len(prefixes) == 1 else None)
                entry.update(cmp)
                entry["status"] = "mismatch" if cmp["differences"] else "match"
                for c, _ in hits:
                    cites[_cite_key(c)] = _citation(c)
                entry["chunks"] = sorted({c["chunk_id"] for c, _ in hits})
                counts["unmapped_access"] += len(cmp["unmapped"])
                counts["not_compared"] += len(cmp["not_compared"])
            r["citations"] = [cites[k] for k in sorted(cites)]
            counts[entry["status"]] += 1
            entries.append(entry)
    counts["pdf_only"], counts["ambiguous"] = len(pdf_only), len(ambiguous)
    report = {
        "part": part,
        "svd": out.get("source", {}).get("id") if isinstance(out.get("source"), dict) else None,
        "counts": counts,
        "registers": entries,
        "pdf_only": [{"register_name": n, "register_address": a, "group_hint": list(h), "chunks": sorted(ids)}
                     for (n, a, h), ids in sorted(pdf_only.items())],
        "ambiguous": [{"register_name": n, "register_address": a,
                       "candidates": [{"peripheral": p, "register": r} for p, r in cands], "chunks": sorted(ids)}
                      for (n, a, cands), ids in sorted(ambiguous.items())],
    }
    return out, report


# ----------------------------------------------------------------------------------------------- lookup

def lookup(registers: dict, peripheral: str, register: str) -> dict:
    """One register of one peripheral instance, with its absolute `address` (instance base + offset). A derived
    peripheral is resolved through `derived_from`. Unknown names raise KeyError naming close matches."""
    peripherals = _need_registers(registers)
    _need_str("peripheral", peripheral)
    _need_str("register", register)
    by_name = {p.get("name"): p for p in peripherals}
    if peripheral not in by_name:
        close = difflib.get_close_matches(peripheral, [n for n in by_name if isinstance(n, str)], n=5)
        raise KeyError(f"no peripheral {peripheral!r}; close matches: {close}")
    instance = by_name[peripheral]
    owner, seen = instance, [peripheral]
    while owner.get("derived_from") is not None:
        target = owner["derived_from"]
        if target in seen:
            raise ValueError(f"derived_from cycle: {' -> '.join(seen + [target])}")
        if target not in by_name:
            raise KeyError(f"{owner['name']} derives from {target!r}, which is not in registers")
        seen.append(target)
        owner = by_name[target]
    found = [r for r in owner["registers"] if r.get("name") == register]
    if not found:
        close = difflib.get_close_matches(register, [r.get("name") for r in owner["registers"]], n=5)
        raise KeyError(f"no register {register!r} in {peripheral}; close matches: {close}")
    if len(found) > 1:
        raise ValueError(f"{peripheral}: {len(found)} registers named {register!r}")
    out = copy.deepcopy(found[0])
    base = _to_int(instance.get("base_address"), f"malformed registers dict: {peripheral} base_address")
    out["peripheral"] = peripheral
    out["address"] = _hex(base + _to_int(out["offset"], f"{peripheral}.{register} offset"))
    return out


# ----------------------------------------------------------------------------------------------- files

def _read_chunks(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot read chunk file {path.name}: {exc}") from None
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{n}: not a JSON line ({exc.msg})") from None
        if type(row) is not dict:
            raise ValueError(f"{path.name}:{n}: a chunk line must be a JSON object")
        rows.append(row)
    return rows


def _parts_of(path: Path, rows: list[dict]) -> set:
    parts = {row.get("part") for row in rows}
    if len(parts) > 1:
        raise ValueError(f"chunk file {path.name} mixes parts {sorted(map(str, parts))}")
    return parts


def chunk_files_by_part(paths: list[Path]) -> dict[str, list[Path]]:
    """Group chunk files by the `part` of their chunks (one part per file; empty files are ignored)."""
    out: dict[str, list[Path]] = {}
    for path in paths:
        parts = _parts_of(path, _read_chunks(path))
        if parts:
            out.setdefault(parts.pop(), []).append(path)
    return out


def _write_atomic(files: dict[Path, bytes]) -> None:
    """Write every file to a temp name next to it, then os.replace them; nothing half-written is left behind."""
    temps: list[str] = []
    try:
        for dest, data in files.items():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(dest.parent / f".{dest.name}.{os.getpid()}.tmp")   # normal umask permissions (not 0600)
            with open(tmp, "xb") as fh:
                temps.append(tmp)
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        for dest, tmp in zip(files, temps):
            os.replace(tmp, dest)
    finally:
        for tmp in temps:
            if os.path.exists(tmp):
                os.unlink(tmp)


def _dump(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_part(part: str, *, sources_path=SOURCES, raw_dir=RAW_DIR, chunk_paths: list[Path] | None = None,
               out_dir=STRUCTURED_DIR) -> dict:
    """Verify the part's SVD checksum, load it, build registers.json, cross-check it against the chunks and write
    <out_dir>/<part>/registers.json and crosscheck.json atomically. Returns the stats of the report line."""
    _need_str("part", part)
    _need_path("sources_path", sources_path)
    _need_path("raw_dir", raw_dir)
    _need_path("out_dir", out_dir)
    if chunk_paths is not None:
        if type(chunk_paths) is not list:
            raise TypeError(f"chunk_paths must be a list of paths or None, got {type(chunk_paths).__name__}")
        for p in chunk_paths:
            _need_path("chunk_paths item", p)
    if part not in PARTS:
        raise ValueError(f"unknown part {part!r}; expected one of {sorted(PARTS)}")

    try:
        docs = download.load_sources(Path(sources_path))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read sources registry: {exc}") from None
    entries = [d for d in docs if d["doc_type"] == "svd" and d["part"] == part]
    if len(entries) != 1:
        raise ValueError(f"{part}: expected one doc_type svd entry in sources.yaml, found {len(entries)}")
    entry = entries[0]
    if not entry.get("sha256"):
        raise ValueError(f"{entry['id']}: no sha256 recorded; refusing to parse an unverified SVD")
    svd_path = Path(raw_dir) / entry["filename"]
    if not svd_path.is_file():
        raise ValueError(f"{entry['id']}: {entry['filename']} not in the raw dir (python -m ingest.download)")
    download.verify(svd_path, entry["sha256"])           # ChecksumError before any parsing (§14.5)

    device = load_svd(svd_path)
    regs = build_registers(device, source=dict(entry))

    if chunk_paths is None:
        found = sorted(CHUNKS_DIR.glob("*.jsonl")) if CHUNKS_DIR.is_dir() else []
        paths = chunk_files_by_part(found).get(part, [])
    else:
        paths = [Path(p) for p in chunk_paths]
    chunks: list[dict] = []
    for path in paths:
        rows = _read_chunks(path)
        other = _parts_of(path, rows) - {part}
        if other:
            raise ValueError(f"chunk file {path.name} holds part {sorted(map(str, other))}, not {part}")
        chunks += rows

    out, report = crosscheck(regs, chunks, part=part)
    part_dir = Path(out_dir) / part
    _write_atomic({part_dir / "registers.json": _dump(out), part_dir / "crosscheck.json": _dump(report)})
    stats = {"part": part, **regs["counts"]}
    stats.update({k: report["counts"][k] for k in STATUSES})
    stats.update(unmapped_access=report["counts"]["unmapped_access"], chunk_files=len(paths), chunks=len(chunks))
    return stats


def report_line(stats: dict) -> str:
    return (f"{stats['part']}: peripherals={stats['peripherals']} registers={stats['registers']} "
            f"fields={stats['fields']} match={stats['match']} mismatch={stats['mismatch']} "
            f"svd_only={stats['svd_only']} pdf_only={stats['pdf_only']} ambiguous={stats['ambiguous']}")


def main(argv: list[str] | None = None) -> int:
    if argv is not None and (type(argv) is not list or not all(type(a) is str for a in argv)):
        raise TypeError("argv must be a list of str or None")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--part", choices=sorted(PARTS))
    which.add_argument("--all", action="store_true", help="every part")
    parser.add_argument("--chunks", nargs="+", metavar="PATH",
                        help="chunk JSONL files (default: data/chunks/*.jsonl of the part)")
    args = parser.parse_args(argv)

    parts = sorted(PARTS) if args.all else [args.part]
    try:
        if args.chunks is None:
            plan = {p: None for p in parts}
        elif args.all:
            grouped = chunk_files_by_part([Path(c) for c in args.chunks])
            unknown = sorted(set(grouped) - set(PARTS), key=str)
            if unknown:
                raise ValueError(f"chunk files of unknown parts {unknown}")
            plan = {p: grouped.get(p, []) for p in parts}
        else:
            plan = {parts[0]: [Path(c) for c in args.chunks]}
        for part in parts:
            kwargs = {} if plan[part] is None else {"chunk_paths": plan[part]}
            stats = build_part(part, **kwargs)
            line = report_line(stats)
            if stats.get("unmapped_access"):
                line += f" unmapped_access={stats['unmapped_access']}"
            print(line + f" chunk_files={stats.get('chunk_files', 0)}")
    except (SvdError, download.ChecksumError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
