"""Probe (embeddings): load_chunks caps (L5): the MAX_RECORDS cap counts records across ALL given files (cap
patched to 5 for speed: 3 + 3 records -> EmbedError, 2 + 3 -> OK), and a 1 MiB + 1 byte line is rejected while a
line well under the limit loads. Exit 0 = correct, 1 = defect."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
    from ingest.chunk import Chunk
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed: {exc}")
    sys.exit(1)


def rec(doc, n, text="body"):
    return Chunk(chunk_id=f"{doc}-{n:05d}", doc_id=doc, vendor="v", part="P", doc_type="reference_manual",
                 revision="r", page_start=1, page_end=1, section_path=("S",), chunk_type="text", text=text,
                 embed_text="S\n" + text, n_tokens=1, oversize=False, table_id=None, register_name=None,
                 register_address=None, source_sha256="0" * 64, parser_version="t").to_dict()


def write(path, recs):
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    return path


with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    a3 = write(td / "a3.jsonl", [rec("a", i) for i in range(3)])
    b3 = write(td / "b3.jsonl", [rec("b", i) for i in range(3)])
    a2 = write(td / "a2.jsonl", [rec("c", i) for i in range(2)])
    saved = embed.MAX_RECORDS
    embed.MAX_RECORDS = 5
    try:
        try:
            embed.load_chunks([a3, b3])
            print("DEFECT: 6 records across two files accepted with MAX_RECORDS=5 (cap not counted across files)")
            sys.exit(1)
        except embed.EmbedError:
            pass
        if len(embed.load_chunks([a2, b3])) != 5:
            print("DEFECT: exactly MAX_RECORDS records not loaded")
            sys.exit(1)
    finally:
        embed.MAX_RECORDS = saved
    base = len(json.dumps(rec("d", 0, "")).encode())
    over = write(td / "over.jsonl", [rec("d", 0, "x" * (embed.MAX_LINE_BYTES - base + 50))])
    try:
        embed.load_chunks([over])
        print("DEFECT: line over MAX_LINE_BYTES accepted")
        sys.exit(1)
    except embed.EmbedError:
        pass
    under = write(td / "under.jsonl", [rec("d", 0, "x" * (embed.MAX_LINE_BYTES // 2 - base))])
    if len(embed.load_chunks([under])) != 1:
        print("DEFECT: line under MAX_LINE_BYTES rejected")
        sys.exit(1)
print("OK: MAX_RECORDS counted across files, MAX_LINE_BYTES enforced")
sys.exit(0)
