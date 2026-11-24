"""Probe (parsing): every refusal in AC3 happens before converter.convert() and writes nothing;
every non-SUCCESS ConversionStatus raises ParseError and writes nothing.
Uses a fake converter and fake PDF bytes in a temp dir. Exit 0 = correct, 1 = defect. No real conversion."""
import hashlib
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
try:
    import yaml
    from docling.datamodel.base_models import ConversionStatus
    from ingest import parse
    from ingest.download import ChecksumError
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.parse / dependencies: {exc}")
    sys.exit(1)


class Fake:
    def __init__(self, status=ConversionStatus.SUCCESS):
        self.status, self.calls = status, 0

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls += 1
        return SimpleNamespace(status=self.status, document=None)


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    raw, out = root / "raw", root / "out"
    raw.mkdir()
    body = b"%PDF-1.7 probe"
    (raw / "ok.pdf").write_bytes(body)
    (raw / "bad.pdf").write_bytes(body + b"x")
    sha = hashlib.sha256(body).hexdigest()

    def entry(i, f, **kw):
        d = {"id": i, "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "r", "url": "https://e.x/a.pdf",
             "filename": f, "sha256": sha, "pages": 10, "status": "ready"}
        d.update(kw)
        return d

    docs = [entry("ok", "ok.pdf"), entry("bad", "bad.pdf"), entry("gone", "gone.pdf"),
            {"id": "todo", "vendor": "v", "part": "p", "doc_type": "errata", "filename": "ok.pdf", "status": "todo"}]
    src = root / "sources.yaml"
    src.write_text(yaml.safe_dump({"documents": docs}), encoding="utf-8")

    gates = [("unknown", None, parse.ParseError), ("todo", None, parse.ParseError), ("gone", None, parse.ParseError),
             ("bad", None, ChecksumError), ("ok", (10, 11), ValueError), ("ok", (0, 3), ValueError),
             ("ok", (4, 2), ValueError)]
    for doc_id, pages, exc in gates:
        fake = Fake()
        try:
            parse.parse_document(doc_id, pages, sources_path=src, raw_dir=raw, out_dir=out, converter=fake)
            bad.append(f"{doc_id} {pages}: no {exc.__name__}")
        except exc:
            pass
        except Exception as other:  # report the wrong exception type as a defect, never swallow silently
            bad.append(f"{doc_id} {pages}: {type(other).__name__} instead of {exc.__name__}")
        if fake.calls:
            bad.append(f"{doc_id} {pages}: convert() called before refusal")
    for status in ConversionStatus:
        if status == ConversionStatus.SUCCESS:
            continue
        try:
            parse.parse_document("ok", (1, 2), sources_path=src, raw_dir=raw, out_dir=out, converter=Fake(status))
            bad.append(f"status {status.value}: no ParseError")
        except parse.ParseError:
            pass
        except Exception as other:
            bad.append(f"status {status.value}: {type(other).__name__} instead of ParseError")
    leftovers = sorted(p.name for p in out.rglob("*")) if out.exists() else []
    if leftovers:
        bad.append(f"files written on refusal: {leftovers[:3]}")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:3]))
    sys.exit(1)
print(f"OK: {len(gates)} input gates + {len(ConversionStatus) - 1} non-success statuses refused before writing")
sys.exit(0)
