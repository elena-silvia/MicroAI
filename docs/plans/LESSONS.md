"""Probe (parsing, verify A2): JSON wrapper content and repeated runs.
Top-level keys in contract order; source has exactly the 7 metadata keys (no url, no absolute paths);
unicode text kept as-is (minus sign, micro, degree); parser.settings == PARSER_SETTINGS; three reruns of one range
replace the outputs (last run wins, no temp files); different ranges coexist; whole-doc and range stems differ.
Exit 0 = correct, 1 = defect. No real conversion."""
import hashlib, json, sys, tempfile, warnings
from pathlib import Path
from types import SimpleNamespace

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
try:
    import yaml
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, Size
    from ingest import parse
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.parse / dependencies: {exc}"); sys.exit(1)

TEXT = "Storage temperature −40 °C, IDD 5 µA – Ünïcode"  # no "_": Markdown export escapes it


def doc(tag):
    d = DoclingDocument(name="probe"); d.add_page(page_no=1, size=Size(width=600, height=800))
    d.add_heading(f"{tag} {TEXT}", level=1, prov=ProvenanceItem(page_no=1, bbox=BoundingBox(l=0, t=10, r=10, b=0), charspan=(0, 1)))
    return d


class Fake:
    def __init__(self, d):
        self.d = d

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=self.d)


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td); raw, out = root / "raw", root / "out"; raw.mkdir()
    body = b"%PDF-1.7 json probe"; sha = hashlib.sha256(body).hexdigest(); (raw / "a.pdf").write_bytes(body)
    e = {"id": "chip-ds", "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "Rev. 1",
         "url": "https://example.invalid/secret-path/a.pdf", "filename": "a.pdf", "sha256": sha, "pages": 87,
         "status": "ready", "manual": True}
    src = root / "sources.yaml"; src.write_text(yaml.safe_dump({"documents": [e]}), encoding="utf-8")
    kw = dict(sources_path=src, raw_dir=raw, out_dir=out)

    for tag in ("run1", "run2", "run3"):
        r = parse.parse_document("chip-ds", (87, 87), converter=Fake(doc(tag)), **kw)
    text = r.json_path.read_text(encoding="utf-8")
    data = json.loads(text)
    if list(data) != ["source", "page_range", "parser", "summary", "document"]:
        bad.append(f"top-level keys {list(data)}")
    if list(data["source"]) != ["id", "vendor", "part", "doc_type", "revision", "filename", "sha256"]:
        bad.append(f"source keys {list(data['source'])}")
    if any(data["source"][k] != e[k] for k in data["source"]):
        bad.append("source values differ from registry")
    if str(root) in text or "example.invalid" in text:
        bad.append("absolute path or url leaked into JSON")
    if TEXT not in text or TEXT not in r.md_path.read_text(encoding="utf-8"):
        bad.append("unicode text not preserved verbatim in JSON/MD")
    if data["parser"]["settings"] != parse.PARSER_SETTINGS or data["page_range"] != [87, 87]:
        bad.append("parser.settings or page_range wrong")
    if [h["text"] for h in data["summary"]["headings"]] != [f"run3 {TEXT}"]:
        bad.append(f"rerun did not replace outputs: {data['summary']['headings']}")
    parse.parse_document("chip-ds", (1, 2), converter=Fake(doc("r")), **kw)
    parse.parse_document("chip-ds", None, converter=Fake(doc("w")), **kw)
    names = sorted(p.name for p in out.iterdir())
    want = sorted(["chip-ds.json", "chip-ds.md", "chip-ds__p1-2.json", "chip-ds__p1-2.md", "chip-ds__p87-87.json", "chip-ds__p87-87.md"])
    if names != want:
        bad.append(f"outputs {names}")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:3])); sys.exit(1)
print("OK: JSON wrapper keys/order/content, no leaks, unicode kept, 3 reruns replace, ranges coexist")
sys.exit(0)
