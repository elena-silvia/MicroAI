"""Probe (embeddings): SparseVector.from_pairs on 2000 random inputs: valid pairs come back sorted with the same
(index, value) multiset as int/float tuples; any invalid entry (dup, negative, >= 2^32, bool, float index, NaN/inf,
length mismatch) raises EmbedError. Exit 0 = correct, 1 = defect."""
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed: {exc}")
    sys.exit(1)

rng = random.Random(3)
BAD_IDX = [-1, 2 ** 32, True, False, 1.0, 2.5, "3", None]
BAD_VAL = [float("nan"), float("inf"), -float("inf"), True, "1.0", None]
for case in range(2000):
    n = rng.randint(0, 12)
    idx = rng.sample(range(0, 2 ** 32), n)
    val = [rng.uniform(-5, 5) for _ in range(n)]
    kind = rng.choice(["ok", "ok", "dup", "badidx", "badval", "len"]) if n else "ok"
    if kind == "dup":
        idx.append(idx[rng.randrange(n)])
        val.append(1.0)
    elif kind == "badidx":
        idx[rng.randrange(n)] = rng.choice(BAD_IDX)
    elif kind == "badval":
        val[rng.randrange(n)] = rng.choice(BAD_VAL)
    elif kind == "len":
        val.append(1.0)
    try:
        sv = embed.SparseVector.from_pairs(list(idx), list(val))
    except embed.EmbedError:
        if kind == "ok":
            print(f"DEFECT: valid pairs rejected: {idx[:4]} {val[:4]}")
            sys.exit(1)
        continue
    except Exception as exc:  # wrong error type is a defect (fail loudly)
        print(f"DEFECT: {kind} input raised {type(exc).__name__}, expected EmbedError")
        sys.exit(1)
    if kind != "ok":
        print(f"DEFECT: {kind} input accepted: indices={idx[:6]} values={val[:6]}")
        sys.exit(1)
    if list(sv.indices) != sorted(idx) or sorted(zip(sv.indices, sv.values)) != sorted(zip(idx, val)):
        print("DEFECT: from_pairs changed or mis-sorted the pairs")
        sys.exit(1)
    if not all(type(i) is int for i in sv.indices) or not all(type(v) is float and math.isfinite(v) for v in sv.values):
        print("DEFECT: from_pairs output is not tuples of int / finite float")
        sys.exit(1)
print("OK: SparseVector.from_pairs invariants hold on 2000 random inputs")
sys.exit(0)
