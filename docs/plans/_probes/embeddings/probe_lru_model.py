"""Probe (embeddings): QueryEmbedder cache == a reference LRU model over 400 random operation sequences
(capacities 0..4, whitespace variants, case variants, clear()). Checks which lookups call the backends and the
stats() counters. Exit 0 = correct, 1 = defect."""
import random
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.embed: {exc}")
    sys.exit(1)


class Dense:
    def __init__(self):
        self.calls = []

    def embed_documents(self, texts):
        return [[1.0] + [0.0] * 383 for _ in texts]

    def embed_query(self, text):
        self.calls.append(text)
        return [float(len(text))] + [0.0] * 383


class Sparse:
    def embed_documents(self, texts):
        return [([1], [1.0]) for _ in texts]

    def embed_query(self, text):
        return [len(text)], [1.0]


rng = random.Random(20261218)
WORDS = ["uart", "UART", "fifo", "baud", "clk div", "rs485"]
for case in range(400):
    cap = rng.randint(0, 4)
    d = Dense()
    qe = embed.QueryEmbedder(d, Sparse(), cache_size=cap)
    model, hits, misses = OrderedDict(), 0, 0
    for step in range(rng.randint(1, 30)):
        if rng.random() < 0.05:
            qe.clear()
            model.clear()
            continue
        base = rng.choice(WORDS)
        q = rng.choice(["", " ", "\t", "\n "]) + base.replace(" ", rng.choice([" ", "  ", "\t", "\n"])) + rng.choice(["", " ", "\r\n"])
        key = " ".join(q.split())
        n_before = len(d.calls)
        qe.embed(q)
        called = len(d.calls) > n_before
        if key in model:
            model.move_to_end(key)
            hits += 1
            expect_call = False
        else:
            misses += 1
            expect_call = True
            if cap:
                model[key] = True
                while len(model) > cap:
                    model.popitem(last=False)
        if called != expect_call:
            print(f"DEFECT: case {case} step {step} cap={cap} query={key!r}: backend called={called}, LRU model says {expect_call}")
            sys.exit(1)
        if called and d.calls[-1] != key:
            print(f"DEFECT: backend got {d.calls[-1]!r}, expected normalized {key!r}")
            sys.exit(1)
    st = qe.stats()
    want = {"hits": hits, "misses": misses, "size": len(model), "capacity": cap}
    if any(st.get(k) != v for k, v in want.items()):
        print(f"DEFECT: case {case}: stats {st} != model {want}")
        sys.exit(1)
print("OK: QueryEmbedder matches the reference LRU model on 400 random sequences")
sys.exit(0)
