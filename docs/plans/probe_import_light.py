"""Probe (parsing, verify A3): document ids match exactly. A unicode registry id round-trips into the output stem;
near-miss ids (case, surrounding whitespace, newline, NUL, fullwidth letters, path-like) raise ParseError before
convert() and write nothing. Exit 0 = correct, 1 = defect. No real conversion."""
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


class Fake:
    def __init__(self):
        self.calls = 0

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls += 1
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="probe"))


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td); raw, out = root / "raw", root / "out"; raw.mkdir()
    body = b"%PDF-1.7 id probe"; sha = hashlib.sha256(body).hexdigest(); (raw / "a.pdf").write_bytes(body)

    def entry(i):
        return {"id": i, "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "r",
                "url": "https://e.x/a.pdf", "filename": "a.pdf", "sha256": sha, "pages": 5, "status": "ready"}

    src = root / "sources.yaml"
    src.write_text(yaml.safe_dump({"documents": [entry("ok-ds"), entry("µcu-ds")]}, allow_unicode=True), encoding="utf-8")
    kw = dict(sources_path=src, raw_dir=raw, out_dir=out)

    r = parse.parse_document("µcu-ds", (1, 1), converter=Fake(), **kw)
    if r.json_path.name != "µcu-ds__p1-1.json" or not r.md_path.is_file():
        bad.append(f"unicode id stem {r.json_path.name}")
    out_before = sorted(p.name for p in out.iterdir())
    near = ["OK-DS", "ok-ds ", " ok-ds", "ok-ds\n", "ok-ds\x00", "ｏｋ-ds", "ok_ds", "ok-ds/", "./ok-ds", "../raw/a",
            "mcu-ds", "μcu-ds"]  # last: Greek mu U+03BC, registry uses micro sign U+00B5
    for doc_id in near:
        fake = Fake()
        try:
            parse.parse_document(doc_id, None, converter=fake, **kw)
            bad.append(f"{doc_id!r} accepted")
        except parse.ParseError:
            pass
        except Exception as other:
            bad.append(f"{doc_id!r}: {type(other).__name__} instead of ParseError")
        if fake.calls:
            bad.append(f"{doc_id!r}: convert() called")
    if sorted(p.name for p in out.iterdir()) != out_before:
        bad.append("files written for a refused id")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:3])); sys.exit(1)
print(f"OK: unicode id round-trips; {len(near)} near-miss ids refused before convert")
sys.exit(0)
