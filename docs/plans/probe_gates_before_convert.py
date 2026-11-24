"""Probe (parsing, verify V1-1 class regression): parse_document(doc_id, pages=...) refuses every malformed
page range with ValueError BEFORE converter.convert() and writes no outputs (AC3, §3 rule 12: no coercion).
Class: bool, float, str, bytes, wrong length (0/1/3 items), inf/NaN, negative/zero, start > end, end beyond
the document's pages. Valid int tuples still convert with exactly that range.
Exit 0 = correct, 1 = defect. No real conversion."""
import hashlib, sys, tempfile, warnings
from pathlib import Path
from types import SimpleNamespace

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
try:
    import yaml
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DoclingDocument
    from ingest import parse
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.parse / dependencies: {exc}"); sys.exit(1)

PAGES = 87
MALFORMED = [
    (True, True), (1, True), (True, 2), (False, 1),                 # bool is not a page number
    (1.0, 2.0), (1.9, 2), (1, 2.5),                                 # floats (even integral ones)
    ("3", "4"), (1, "2"), "1-2", "12", "",                          # strings (a str is also not a tuple)
    (b"1", 2), b"12",                                               # bytes
    (), (2,), (1, 2, 3),                                            # wrong length 0/1/3
    (1, float("inf")), (float("-inf"), 2), (1, float("nan")),       # inf / NaN
    (0, 5), (-1, 2), (0, 0), (-3, -1),                              # zero / negative
    (5, 3), (2, 1),                                                 # start > end
    (PAGES, PAGES + 1), (PAGES + 1, PAGES + 1), (1, 10**30),        # end beyond the document
]
VALID = [(1, 1), (1, PAGES), (PAGES, PAGES), (2, 3)]


class Fake:
    def __init__(self):
        self.calls = []

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls.append(page_range)
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="probe"))


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td); raw = root / "raw"; raw.mkdir()
    body = b"%PDF-1.7 tuple probe"; sha = hashlib.sha256(body).hexdigest(); (raw / "a.pdf").write_bytes(body)
    e = {"id": "ok", "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "r", "url": "https://e.x/a.pdf",
         "filename": "a.pdf", "sha256": sha, "pages": PAGES, "status": "ready"}
    src = root / "sources.yaml"; src.write_text(yaml.safe_dump({"documents": [e]}), encoding="utf-8")

    refused_out = root / "refused"
    for pages in MALFORMED:
        fake = Fake()
        try:
            parse.parse_document("ok", pages, sources_path=src, raw_dir=raw, out_dir=refused_out, converter=fake)
            bad.append(f"{pages!r} accepted")
        except ValueError:
            pass
        except Exception as other:  # wrong exception type is a defect; reported, never swallowed
            bad.append(f"{pages!r}: {type(other).__name__} instead of ValueError")
        if fake.calls:
            bad.append(f"{pages!r}: convert() called with {fake.calls[0]!r}")
    left = sorted(p.name for p in refused_out.rglob("*")) if refused_out.exists() else []
    if left:
        bad.append(f"files written on refusal: {left[:3]}")

    for pages in VALID:
        fake, out = Fake(), root / f"ok_{pages[0]}_{pages[1]}"
        try:
            r = parse.parse_document("ok", pages, sources_path=src, raw_dir=raw, out_dir=out, converter=fake)
        except Exception as other:
            bad.append(f"valid {pages!r}: {type(other).__name__}: {other}"); continue
        if [tuple(c) for c in fake.calls] != [pages] or not (r.json_path.is_file() and r.md_path.is_file()):
            bad.append(f"valid {pages!r}: convert got {fake.calls}")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:4])); sys.exit(1)
print(f"OK: {len(MALFORMED)} malformed page ranges refused with ValueError before convert; {len(VALID)} valid ranges work")
sys.exit(0)
