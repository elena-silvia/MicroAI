"""Probe (parsing, verify A1): CLI edge cases through main() with a fake converter and a temp registry.
Exact page count allowed, one over refused (exit 1); unicode/fullwidth digits, blanks, spaced dashes refused (exit 1);
--pages with a repeated --doc and stray positional args are argparse errors (exit 2); a checksum failure on a
later --doc exits 1. Exit 0 = correct, 1 = defect. No real conversion."""
import contextlib, hashlib, io, sys, tempfile, warnings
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
        self.calls = []

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls.append(tuple(page_range))
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="probe"))


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td); raw, out = root / "raw", root / "out"; raw.mkdir()
    body = b"%PDF-1.7 cli probe"; sha = hashlib.sha256(body).hexdigest()
    (raw / "a.pdf").write_bytes(body); (raw / "b.pdf").write_bytes(body + b"x")

    def entry(i, f):
        return {"id": i, "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "r",
                "url": "https://e.x/a.pdf", "filename": f, "sha256": sha, "pages": 87, "status": "ready"}

    src = root / "sources.yaml"
    src.write_text(yaml.safe_dump({"documents": [entry("esp32s3-ds", "a.pdf"), entry("lpc55s6x-ds", "b.pdf")]}), encoding="utf-8")
    fake, original = Fake(), parse.parse_document
    parse.parse_document = lambda doc_id, pages=None, **_: original(doc_id, pages, sources_path=src, raw_dir=raw,
                                                                    out_dir=out, converter=fake)
    parse.build_converter = lambda: fake

    def run(argv):
        with contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
            try:
                code = parse.main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, o.getvalue(), e.getvalue()

    D = ["--doc", "esp32s3-ds"]
    cases = [(D + ["--pages", "87-87"], 0, (87, 87)), (D + ["--pages", "87"], 0, (87, 87)), (D + ["--pages", "1-87"], 0, (1, 87)),
             (D + ["--pages", "87-88"], 1, None), (D + ["--pages", "88"], 1, None), (D + ["--pages", "٣"], 1, None),
             (D + ["--pages", "１-２"], 1, None), (D + ["--pages", ""], 1, None), (D + ["--pages", " 1 - 2 "], 1, None),
             (D + ["--pages=-5"], 1, None), (D + ["--pages", "99999999999999999999"], 1, None),
             (D + ["--doc", "esp32s3-ds", "--pages", "1-2"], 2, None), (D + ["stray"], 2, None),
             (["--doc", "ESP32S3-DS"], 1, None), (["--doc", ""], 1, None)]
    for argv, want, conv in cases:
        before = len(fake.calls)
        code, stdout, stderr = run(argv)
        if code != want:
            bad.append(f"{argv[2:] or argv}: exit {code}, want {want}")
        if want == 1 and not stderr.strip():
            bad.append(f"{argv}: exit 1 with no stderr message")
        if want == 0 and (len(fake.calls) != before + 1 or fake.calls[-1] != conv or f"pages={conv[0]}-{conv[1]}" not in stdout):
            bad.append(f"{argv}: convert/report mismatch {fake.calls[before:]} {stdout.strip()[:60]}")
        if want != 0 and len(fake.calls) != before:
            bad.append(f"{argv}: convert() called on refusal")
    code, stdout, _ = run(["--doc", "esp32s3-ds", "--doc", "lpc55s6x-ds"])
    if code != 1 or "esp32s3-ds" not in stdout:
        bad.append(f"checksum failure on second --doc: exit {code}")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:3])); sys.exit(1)
print(f"OK: {len(cases) + 1} CLI edge cases give the specified exit codes")
sys.exit(0)
