"""Probe (embeddings): QUERY_CACHE_SIZE grammar on 3000 random strings: accepted iff ASCII digits only with optional
surrounding ASCII whitespace and value 0..100000 (plan AC5, L1: no int() coercion of '+5', '1_000', '٣', '1e3').
Exit 0 = correct, 1 = defect."""
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed: {exc}")
    sys.exit(1)

rng = random.Random(7)
ALPH = list("0123456789") * 4 + list(" \t+-._eEx") + ["٣", "５", "\u00b2", "\x00", "a"]
ok_re = re.compile(r"[ \t]*([0-9]+)[ \t]*")
cases = ["0", "100000", "100001", " 1 ", "+1", "-0", "1_0", "٣", "1e2", "0x1", "", " ", "0000007"]
cases += ["".join(rng.choice(ALPH) for _ in range(rng.randint(0, 8))) for _ in range(3000)]
for raw in cases:
    m = ok_re.fullmatch(raw)
    expect = int(m.group(1)) if m and int(m.group(1)) <= 100000 else None
    try:
        got = embed.cache_size_from_env({"QUERY_CACHE_SIZE": raw})
    except embed.EmbedError:
        got = None
    except Exception as exc:  # report the wrong error type as a defect (fail loudly)
        print(f"DEFECT: {raw!r} raised {type(exc).__name__}, expected EmbedError")
        sys.exit(1)
    if got != expect or (got is not None and type(got) is not int):
        print(f"DEFECT: QUERY_CACHE_SIZE={raw!r} -> {got!r}, expected {expect!r}")
        sys.exit(1)
print(f"OK: QUERY_CACHE_SIZE grammar holds on {len(cases)} strings")
sys.exit(0)
