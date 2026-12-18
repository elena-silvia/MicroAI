"""Probe (embeddings, Verify attempt 1): line/JSON edge cases for BOTH load_chunks and load_golden (written to a
temp dir). Accepted: CRLF line ends, last line without newline, U+2028 and NUL escapes inside strings. Refused with
EmbedError naming file:line: UTF-8 BOM, duplicate keys (top level and nested), NaN / Infinity / -Infinity / 1e0 / 1.0 /
true / -0 for an int field, a 5000-digit integer, 100000-deep nesting, CR-only line ends, Latin-1 bytes, a trailing
whitespace-only line. Exit 0 = correct, 1 = defect."""
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
    from ingest.chunk import Chunk
    from eval import recall
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed / eval.recall: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

problems = []
tmp = Path(tempfile.mkdtemp(prefix="probe_json_edges_"))


def rec(cid):
    return Chunk(chunk_id=cid, doc_id="d", vendor="v", part="P", doc_type="reference_manual", revision="r",
                 page_start=1, page_end=1, section_path=("S",), chunk_type="text", text="t", embed_text=f"t {cid}",
                 n_tokens=2, oversize=False, table_id=None, register_name=None, register_address=None,
                 source_sha256="0" * 64, parser_version="t").to_dict()


def gold(gid, page="1"):
    return '{"id": "%s", "question": "what is it", "part": "P", "expect": {"doc_id": "d", "page": %s}}' % (gid, page)


C1, C2 = json.dumps(rec("c1")), json.dumps(rec("c2"))
INT_FIELD = '"page_start": 1'
assert INT_FIELD in C1
CHUNK_CASES = {
    "crlf": ((C1 + "\r\n" + C2 + "\r\n").encode(), ["c1", "c2"]),
    "no final newline": ((C1 + "\n" + C2).encode(), ["c1", "c2"]),
    "u2028 and nul in text": ((json.dumps({**rec("c1"), "text": "a\u2028b\u0000c"}, ensure_ascii=False) + "\n").encode(),
                              ["c1"]),
    "bom": (("\ufeff" + C1 + "\n").encode(), 1),
    "dup key top": ((C1[:-1] + ', "chunk_id": "c9"}\n').encode(), 1),
    "cr only": ((C1 + "\r" + C2 + "\r").encode(), 1),
    "latin1": (C1.replace('"text": "t"', '"text": "caf\xe9"').encode("latin-1") + b"\n", 1),
    "trailing ws line": ((C1 + "\n \t \n").encode(), 2),
    "deep nesting": (('{"a": ' + "[" * 100000 + "]" * 100000 + "}\n").encode(), 1),
}
for lit in ("NaN", "Infinity", "-Infinity", "1e0", "1.0", "true", "-0", "9" * 5000):
    CHUNK_CASES[f"page_start {lit[:10]}"] = ((C1.replace(INT_FIELD, f'"page_start": {lit}') + "\n").encode(), 1)

GOLD_CASES = {
    "crlf": ((gold("q1") + "\r\n" + gold("q2") + "\r\n").encode(), ["q1", "q2"]),
    "no final newline": ((gold("q1") + "\n" + gold("q2")).encode(), ["q1", "q2"]),
    "bom": (("\ufeff" + gold("q1") + "\n").encode(), 1),
    "dup key top": ((gold("q1")[:-1] + ', "id": "q9"}\n').encode(), 1),
    "dup key nested": ((gold("q1", '1, "page": 2') + "\n").encode(), 1),
    "cr only": ((gold("q1") + "\r" + gold("q2") + "\r").encode(), 1),
    "latin1": (gold("q1").replace("what is it", "caf\xe9").encode("latin-1") + b"\n", 1),
    "trailing ws line": ((gold("q1") + "\n   \n").encode(), 2),
    "deep nesting": ((gold("q1", "[" * 100000 + "]" * 100000) + "\n").encode(), 1),
}
for lit in ("NaN", "Infinity", "-Infinity", "1e0", "1.0", "true", "-0", "0", "9" * 5000):
    GOLD_CASES[f"page {lit[:10]}"] = ((gold("q1", lit) + "\n").encode(), 1)


def run(kind, loader, key, cases):
    for n, (name, (data, want)) in enumerate(cases.items()):
        p = tmp / f"{kind}_{n}.jsonl"
        p.write_bytes(data)
        try:
            got = loader(p)
        except embed.EmbedError as exc:
            if isinstance(want, list):
                problems.append(f"{kind} {name}: refused: {exc}"[:160])
            elif not re.search(re.escape(p.name) + r"\D{0,12}" + str(want) + r"\b", str(exc)):
                problems.append(f"{kind} {name}: message does not name {p.name} line {want}: {exc}"[:160])
            continue
        except Exception as exc:  # wrong exception type
            problems.append(f"{kind} {name}: {type(exc).__name__} instead of EmbedError")
            continue
        if not isinstance(want, list):
            problems.append(f"{kind} {name}: accepted")
        elif [r[key] for r in got] != want:
            problems.append(f"{kind} {name}: got {[r[key] for r in got]}")


run("chunks", lambda p: embed.load_chunks([p]), "chunk_id", CHUNK_CASES)
run("golden", recall.load_golden, "id", GOLD_CASES)

if problems:
    print(f"DEFECT: {len(problems)} problem(s); first: {problems[0]}")
    sys.exit(1)
print(f"OK: {len(CHUNK_CASES)} chunk-file and {len(GOLD_CASES)} golden-file line/JSON edge cases handled")
