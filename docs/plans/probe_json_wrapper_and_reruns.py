"""Probe (parsing, verify attempt 2, after the V1-1 fix): the strict page checks must not break valid paths.
- Direct API: a list [A, B] and a tuple subclass are accepted; convert() receives a plain tuple of ints;
  JSON page_range / stats / stem match; the caller's list is not mutated.
- Non-sequence pair-likes (range, set, dict, iterator, generator) -> ValueError before convert, no files.
- Registry `pages` types with a range: int works; missing/None/str/float/bool -> ParseError (loud), no convert, no files.
- Whole-document parsing (pages=None) never depends on registry `pages` (legacy): works with it missing/None/str.
- CLI: --pages A-B / A and --all (registry with non-int `pages`) exit 0, convert gets int tuples / the default range.
Exit 0 = correct, 1 = defect. No real conversion."""
import collections, contextlib, hashlib, io, json, sys, tempfile, warnings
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
MAX = sys.maxsize


class Fake:
    def __init__(self):
        self.calls = []

    def convert(self, source, headers=None, raises_on_error=True, max_num_pages=sys.maxsize,
                max_file_size=sys.maxsize, page_range=(1, sys.maxsize)):
        self.calls.append(page_range)
        return SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="probe"))


class Pair(tuple):
    pass


def files(d):
    return sorted(p.name for p in d.rglob("*")) if d.exists() else []


bad = []
with tempfile.TemporaryDirectory() as td:
    root = Path(td); raw = root / "raw"; raw.mkdir()
    body = b"%PDF-1.7 valid-path probe"; sha = hashlib.sha256(body).hexdigest(); (raw / "a.pdf").write_bytes(body)

    def registry(name, entries):
        p = root / f"{name}.yaml"; p.write_text(yaml.safe_dump({"documents": entries}), encoding="utf-8"); return p

    def entry(doc_id, **over):
        e = {"id": doc_id, "vendor": "v", "part": "p", "doc_type": "datasheet", "revision": "r",
             "url": "https://e.x/a.pdf", "filename": "a.pdf", "sha256": sha, "pages": PAGES, "status": "ready"}
        e.update(over)
        return {k: v for k, v in e.items() if v is not ...}

    src = registry("main", [entry("ok")])

    # 1. valid sequence forms
    PT = collections.namedtuple("PT", "start end")
    for pages, want in [([2, 3], (2, 3)), (Pair((4, 9)), (4, 9)), (PT(1, PAGES), (1, PAGES)), ([PAGES, PAGES], (PAGES, PAGES))]:
        fake, out = Fake(), root / f"v_{want[0]}_{want[1]}"
        before = list(pages) if isinstance(pages, list) else None
        try:
            r = parse.parse_document("ok", pages, sources_path=src, raw_dir=raw, out_dir=out, converter=fake)
        except Exception as exc:
            bad.append(f"valid {pages!r}: {type(exc).__name__}: {exc}"); continue
        got = fake.calls[0] if fake.calls else None
        if not (type(got) is tuple and got == want and all(type(x) is int for x in got)):
            bad.append(f"valid {pages!r}: convert got {got!r}")
        if r.json_path.name != f"ok__p{want[0]}-{want[1]}.json" or r.md_path.name != f"ok__p{want[0]}-{want[1]}.md":
            bad.append(f"valid {pages!r}: names {r.json_path.name}, {r.md_path.name}")
        data = json.loads(r.json_path.read_text(encoding="utf-8"))
        if data["page_range"] != list(want) or r.stats["pages_requested"] != list(want):
            bad.append(f"valid {pages!r}: page_range {data['page_range']!r} stats {r.stats['pages_requested']!r}")
        if before is not None and pages != before:
            bad.append(f"valid {before!r}: caller's list mutated to {pages!r}")

    # 2. pair-likes that are not tuple/list
    out = root / "pairlike"
    for pages in [range(2, 4), {2, 3}, {2: 3, 4: 5}, iter((2, 3)), (x for x in (2, 3)), [[2, 3]], [(2,), (3,)]]:
        fake = Fake()
        try:
            parse.parse_document("ok", pages, sources_path=src, raw_dir=raw, out_dir=out, converter=fake)
            bad.append(f"{type(pages).__name__} {pages!r} accepted")
        except ValueError:
            pass
        except Exception as exc:
            bad.append(f"{type(pages).__name__}: {type(exc).__name__} instead of ValueError")
        if fake.calls:
            bad.append(f"{type(pages).__name__}: convert called")
    if files(out):
        bad.append(f"pair-like refusal wrote {files(out)}")

    # 3. registry `pages` types, with a range
    for total in [..., None, "87", 87.0, True, [87]]:
        s = registry("regbad", [entry("ok", pages=total)])
        fake, out = Fake(), root / "regbad_out"
        try:
            parse.parse_document("ok", (1, 2), sources_path=s, raw_dir=raw, out_dir=out, converter=fake)
            bad.append(f"registry pages={total!r} accepted with a range")
        except parse.ParseError:
            pass
        except Exception as exc:
            bad.append(f"registry pages={total!r}: {type(exc).__name__} instead of ParseError")
        if fake.calls or files(out):
            bad.append(f"registry pages={total!r}: convert called or files written")
    s = registry("regbig", [entry("ok", pages=10**6)])
    fake = Fake()
    try:
        parse.parse_document("ok", (1, 10**6), sources_path=s, raw_dir=raw, out_dir=root / "big", converter=fake)
        if fake.calls != [(1, 10**6)]:
            bad.append(f"big registry: convert got {fake.calls}")
    except Exception as exc:
        bad.append(f"big registry (1, 10**6): {type(exc).__name__}: {exc}")

    # 4. whole document never depends on registry `pages` (legacy)
    for total in [..., None, "87", True]:
        s = registry("whole", [entry("ok", pages=total)])
        fake = Fake()
        try:
            r = parse.parse_document("ok", None, sources_path=s, raw_dir=raw, out_dir=root / "whole", converter=fake)
            if fake.calls != [(1, MAX)] or r.json_path.name != "ok.json":
                bad.append(f"whole doc, pages={total!r}: convert got {fake.calls}, {r.json_path.name}")
            if json.loads(r.json_path.read_text(encoding="utf-8"))["page_range"] is not None:
                bad.append(f"whole doc, pages={total!r}: page_range not null")
        except Exception as exc:
            bad.append(f"whole doc, registry pages={total!r}: {type(exc).__name__}: {exc}")

    # 5. CLI valid paths (routed to the temp registry; the argv parsing is the real one)
    cli_src = registry("cli", [entry("ok"), entry("noct", pages=...), entry("later", status="todo", url=..., sha256=...)])
    original = parse.parse_document
    for argv, want_calls, want_shown in [
        (["--doc", "ok", "--pages", "1-87"], [(1, 87)], ["ok pages=1-87"]),
        (["--doc", "ok", "--pages", "5"], [(5, 5)], ["ok pages=5-5"]),
        (["--doc", "ok", "--pages", " 3-5 "], [(3, 5)], ["ok pages=3-5"]),
        (["--doc", "ok", "--pages=0087"], [(87, 87)], ["ok pages=87-87"]),
        (["--doc", "noct"], [(1, MAX)], ["noct pages=all"]),
        (["--all"], [(1, MAX), (1, MAX)], ["ok pages=all", "noct pages=all"]),
    ]:
        fake, out = Fake(), root / "cli_out"
        parse.parse_document = lambda doc_id, pages=None, **_: original(doc_id, pages, sources_path=cli_src, raw_dir=raw,
                                                                        out_dir=out, converter=fake)
        saved_load = parse.load_sources
        parse.load_sources = lambda path=cli_src: saved_load(cli_src)
        so, se = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
                code = parse.main(argv)
        except SystemExit as exc:
            code = exc.code
        finally:
            parse.parse_document, parse.load_sources = original, saved_load
        lines = [ln for ln in so.getvalue().splitlines() if ln.strip()]
        if code != 0 or [tuple(c) for c in fake.calls] != want_calls or \
                [ln.split(" tables=")[0] for ln in lines] != want_shown:
            bad.append(f"CLI {argv}: exit {code}, calls {fake.calls}, out {lines}, err {se.getvalue().strip()!r}")
        if any(type(x) is not int for c in fake.calls for x in c):
            bad.append(f"CLI {argv}: non-int page in {fake.calls}")

if bad:
    print(f"DEFECT: {len(bad)} problems: " + "; ".join(bad[:5])); sys.exit(1)
print("OK: list/tuple-subclass ranges convert as int tuples; pair-likes refused; registry pages types gated; "
      "whole-doc and CLI valid paths work")
