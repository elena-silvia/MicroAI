"""Probe (embeddings, Verify attempt 2): parse_whole_number, shared by QUERY_CACHE_SIZE and eval.recall --k (fix round
1, O3). (1) One table of texts gives the same accept/refuse answer through cache_size_from_env and the --k argparse
type (ASCII digits, ASCII whitespace around, leading zeros; refused: sign, underscore, non-ASCII digits/whitespace,
NUL, U+001C, U+2028, U+0085, exponent, decimal point, inner space, empty). (2) Huge inputs: 100000 leading zeros + 7
accepted; 100000 nines refused without int() on the text. (3) Non-str raw -> EmbedError. (4) eval.recall.main with a
bad --k exits 2 before reading the golden file or loading models. Exit 0 = correct, 1 = defect."""
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
    from eval import recall
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed / eval.recall: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

problems = []
ACCEPT = {"5": 5, " 5 ": 5, "\t5\n": 5, "\v5\f": 5, "\r5\r": 5, "05": 5, "0005": 5, "100": 100,
          "0" * 100_000 + "7": 7}
REFUSE = ["", "   ", "-1", "+1", "1_0", "\u0665", "\uff15", "5\u00a0", "\u00a05", "1e1", "0x5", "5.", "5.0", " 5 5",
          "5\x00", "\x1c5", "5\u2028", "5\u0085", "9" * 100_000]


def env(text):
    return embed.cache_size_from_env({"QUERY_CACHE_SIZE": text})


def k(text):
    return recall._k_arg(text)


for text, want in ACCEPT.items():
    for name, fn in (("env", env), ("--k", k)):
        try:
            got = fn(text)
            if got != want or type(got) is not int:
                problems.append(f"{name} {text[:12]!r}: {got!r} != {want}")
        except Exception as exc:
            problems.append(f"{name} {text[:12]!r}: refused ({type(exc).__name__})")
for text in REFUSE:
    for name, fn, err in (("env", env, embed.EmbedError), ("--k", k, recall.argparse.ArgumentTypeError)):
        try:
            got = fn(text)
            problems.append(f"{name} {text[:12]!r}: accepted as {got!r}")
        except err:
            pass
        except Exception as exc:
            problems.append(f"{name} {text[:12]!r}: {type(exc).__name__} instead of {err.__name__}")
for raw in (b"5", 5, None, 5.0, True):
    try:
        embed.parse_whole_number("X", raw, 0, 10)
        problems.append(f"parse_whole_number accepted {raw!r}")
    except embed.EmbedError:
        pass
    except Exception as exc:
        problems.append(f"parse_whole_number {raw!r}: {type(exc).__name__}")
# range edges per caller
for text, ok in (("0", True), ("100000", True), ("100001", False)):
    try:
        env(text); good = True
    except embed.EmbedError:
        good = False
    if good != ok:
        problems.append(f"env range {text}: accepted={good}")
for text, ok in (("0", False), ("1", True), ("100", True), ("101", False)):
    try:
        k(text); good = True
    except recall.argparse.ArgumentTypeError:
        good = False
    if good != ok:
        problems.append(f"--k range {text}: accepted={good}")

# the CLI refuses before any work
work = []
saved = recall.load_golden, embed.load_backends
recall.load_golden = lambda *a, **kw: work.append("golden")
embed.load_backends = lambda *a, **kw: work.append("models")
try:
    for argv in (["--k", "\u0665"], ["--k", "0"], ["--k", "101"], ["--k", "+3"], ["--k=-1"], ["--k", ""]):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                rc = recall.main(argv)
                problems.append(f"main {argv}: returned {rc}")
            except SystemExit as exc:
                if exc.code != 2:
                    problems.append(f"main {argv}: exit {exc.code}")
    if work:
        problems.append(f"bad --k did work first: {work}")
finally:
    recall.load_golden, embed.load_backends = saved

if problems:
    print("DEFECT: " + " | ".join(problems[:6]) + (f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""))
    sys.exit(1)
print(f"OK: env and --k agree on {len(ACCEPT) + len(REFUSE)} texts; non-str refused; bad --k exits 2 before any work")
