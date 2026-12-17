"""Probe (registers, verify A3, L3): odd ESP register_name forms (case, spaces, missing _REG, doubled suffix, numbered
instance, empty group, fullwidth letters), chunks of the other vendor's style, and duplicated chunks are never matched
by a guess: every register-like chunk id lands in exactly one of match/mismatch, pdf_only or ambiguous, and only
exact names cite (QUX_CFG_REG is exact and becomes an offset mismatch). registers.json + crosscheck.json are byte-identical across PYTHONHASHSEED 0/1/987.
Exit 0 = correct, 1 = defect."""
import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import registers, svd
except Exception as exc:  # noqa: BLE001
    print(f"DEFECT: cannot import: {type(exc).__name__}: {exc}")
    sys.exit(1)

F = lambda n, o, a="read-write": (f"<field><name>{n}</name><bitOffset>{o}</bitOffset><bitWidth>1</bitWidth>"
                                  f"<access>{a}</access></field>")
R = lambda n, off, fs: (f"<register><name>{n}</name><addressOffset>{off}</addressOffset><size>32</size>"
                        f"<resetValue>0</resetValue><fields>{fs}</fields></register>")
XML = ("<device><vendor>A</vendor><name>A</name><version>1</version><peripherals>"
       f"<peripheral><name>FOO0</name><groupName>FOO</groupName><baseAddress>0x60000000</baseAddress><registers>"
       f"{R('CONF0', '0x20', F('ENA', 0) + F('MODE', 1))}{R('CTRL', '0x24', F('GO', 0))}</registers></peripheral>"
       '<peripheral derivedFrom="FOO0"><name>FOO1</name><baseAddress>0x60010000</baseAddress></peripheral>'
       f"<peripheral><name>QUX0</name><groupName>QUX</groupName><baseAddress>0x40000000</baseAddress><registers>"
       f"{R('CFG', '0x0', F('ENA', 0))}</registers></peripheral></peripherals></device>")


def ch(cid, name, addr="0x0020", ctype="register", text="- FOO_ENA (R/W): a.\n- FOO_MODE (R/W): b.", sp=None):
    return {"chunk_id": cid, "doc_id": "d", "vendor": "v", "part": "ESP32-S3", "doc_type": "reference_manual",
            "revision": "1", "page_start": 5, "page_end": 6, "section_path": sp or ["1 Regs"], "chunk_type": ctype,
            "text": f"Register 1. {name} ({addr})\n{text}", "embed_text": "", "n_tokens": 1, "oversize": False,
            "table_id": None, "register_name": name, "register_address": addr, "source_sha256": "0" * 64,
            "parser_version": "p"}


ODD = ["foo_conf0_reg", "FOO_CONF0_REG ", " FOO_CONF0_REG", "FOO_CONF0", "CONF0", "FOO_CONF0_REG_REG", "FOOn_CONF0_REG",
       "FOO0_CONF0_REG", "FOO__CONF0_REG", "_CONF0_REG", "_REG", "FOO_REG", "ＦOO_CONF0_REG", "FOO_CONF0_REG\n",
       "FOO1_CONF0_REG", "QUX_CFG_REG", "CFG"]
bad = []
tmp = Path(tempfile.mkdtemp())
path = tmp / "a.svd"
path.write_text(XML, encoding="utf-8")
regs = registers.build_registers(svd.load_svd(path), source={"id": "a", "sha256": "0" * 64})
good = [ch("g1", "FOO_CONF0_REG"), ch("g2", "FOO_CTRL_REG", "0x0024", text="- FOO_GO (R/W): g.")]
odd = [ch(f"o{i}", n) for i, n in enumerate(ODD)]
nxp = [ch("n1", "CFG", "0x000", "table", "- Bit 0, ENA (reset 0): e.", ["9.1 QUX configuration register"])]
for tag, chunks in (("odd", good + odd), ("odd+dup", good + odd + copy.deepcopy(good + odd)), ("nxp-style", good + nxp)):
    try:
        out, rep = registers.crosscheck(regs, chunks, part="ESP32-S3")
    except Exception as exc:  # noqa: BLE001
        bad.append((tag, type(exc).__name__, str(exc)[:80]))
        continue
    seen = {}
    for e in rep["registers"]:
        for cid in e["chunks"]:
            seen.setdefault(cid, []).append("reg")
    for k in ("pdf_only", "ambiguous"):
        for item in rep[k]:
            for cid in item["chunks"]:
                seen.setdefault(cid, []).append(k)
    ids = {c["chunk_id"] for c in chunks}
    if set(seen) != ids or any(len(set(v)) != 1 or (v[0] == "reg" and len(v) != 1) for v in seen.values()):
        bad.append((tag, "chunk not counted exactly once", sorted(ids - set(seen))[:4]))
    cited = sorted(c["chunk_id"] for p in out["peripherals"] for r in p["registers"] for c in r["citations"])
    want_cited = ["g1", "g2", "o15"] if tag != "nxp-style" else ["g1", "g2"]   # o15 QUX_CFG_REG: exact name
    if cited != want_cited:
        bad.append((tag, "citations", cited))
    want_mm = 0 if tag == "nxp-style" else 1                                    # o15: offset 0x20 vs SVD 0x0
    if rep["counts"]["match"] != 2 or rep["counts"]["mismatch"] != want_mm or rep["counts"]["ambiguous"] != 0:
        bad.append((tag, "counts", rep["counts"]))
    qux = [e for e in rep["registers"] if e["peripheral"] == "QUX0"][0]
    if want_mm and "offset" not in [d["item"] for d in qux["differences"]]:
        bad.append((tag, "QUX_CFG_REG differences", qux["differences"]))
chunk_file = tmp / "c.jsonl"
chunk_file.write_text("".join(json.dumps(c) + "\n" for c in good + odd + nxp), encoding="utf-8")
SCRIPT = ("import sys, json; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from ingest import svd, registers\n"
          "r = registers.build_registers(svd.load_svd(sys.argv[2]), source={'id': 'a', 'sha256': '0' * 64})\n"
          "c = [json.loads(l) for l in Path(sys.argv[3]).read_text(encoding='utf-8').splitlines()]\n"
          "o, rep = registers.crosscheck(r, c, part='ESP32-S3')\n"
          "sys.stdout.write(json.dumps([o, rep], sort_keys=False, ensure_ascii=False))\n")
outs = set()
for seed in ("0", "1", "987"):
    env = dict(os.environ, PYTHONHASHSEED=seed)
    res = subprocess.run([sys.executable, "-I", "-c", SCRIPT, str(ROOT), str(path), str(chunk_file)],
                         capture_output=True, env=env, timeout=8)
    if res.returncode != 0:
        bad.append(("seed", seed, res.stderr.decode()[-200:]))
    outs.add(res.stdout)
if len(outs) != 1:
    bad.append(("hash seed", f"{len(outs)} different outputs"))
if bad:
    print(f"DEFECT: cross-check names/seeds: {bad[:5]}")
    sys.exit(1)
print(f"OK: {len(ODD)} odd register_name forms + duplicates + NXP-style chunks: each counted once, no guessed match; "
      "output identical across 3 hash seeds")
sys.exit(0)
