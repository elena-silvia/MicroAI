"""Probe (embeddings, Verify attempt 3): cache_size_from_env with real Mapping kinds (build 3, V2-O2). os.environ,
a copy of it, MappingProxyType, ChainMap, UserDict, OrderedDict, a collections.abc.Mapping subclass, Counter,
defaultdict(str) and a dict subclass with __missing__ all work: absent key -> 1000 (defaultdict / __missing__ are not
triggered and nothing is inserted), present "  42 " -> 42. A present value that is a str subclass, None or bytes
-> EmbedError. QueryEmbedder(cache_size=None) reads os.environ at construction ("12" -> capacity 12, "1e3" ->
EmbedError). Exit 0 = correct, 1 = defect."""
import collections
import os
import sys
import types
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import embed
except Exception as exc:  # report a missing/broken module as a defect line, exit 1
    print(f"DEFECT: cannot import ingest.embed: {type(exc).__name__}: {str(exc)[:100]}")
    sys.exit(1)

K = embed.CACHE_ENV if hasattr(embed, "CACHE_ENV") else "QUERY_CACHE_SIZE"
problems = []
os.environ.pop(K, None)


class Plain(Mapping):
    def __init__(self, d): self.d = d
    def __getitem__(self, k): return self.d[k]
    def __iter__(self): return iter(self.d)
    def __len__(self): return len(self.d)


class Missing(dict):
    def __missing__(self, k): return "5"


class StrSub(str):
    pass


def makers(d):
    return {
        "dict": lambda: dict(d),
        "environ copy": lambda: {**os.environ, **d},
        "MappingProxyType": lambda: types.MappingProxyType(dict(d)),
        "ChainMap": lambda: collections.ChainMap({}, dict(d)),
        "UserDict": lambda: collections.UserDict(d),
        "OrderedDict": lambda: collections.OrderedDict(d),
        "Mapping subclass": lambda: Plain(dict(d)),
        "dict __missing__": lambda: Missing(d),
        "defaultdict(str)": lambda: collections.defaultdict(str, d),
    }


for name, make in makers({}).items():
    env = make()
    try:
        got = embed.cache_size_from_env(env)
        if got != 1000:
            problems.append(f"{name} absent: {got}")
        if K in getattr(env, "keys", lambda: [])():
            problems.append(f"{name}: lookup inserted the key")
    except Exception as exc:
        problems.append(f"{name} absent: {type(exc).__name__}: {str(exc)[:50]}")
for name, make in makers({K: "  42 "}).items():
    try:
        got = embed.cache_size_from_env(make())
        if got != 42:
            problems.append(f"{name} '42': {got}")
    except Exception as exc:
        problems.append(f"{name} '42': {type(exc).__name__}: {str(exc)[:50]}")
for label, value in (("str subclass", StrSub("5")), ("None", None), ("bytes", b"5")):
    for name, make in makers({K: value}).items():
        if name == "environ copy" and value is None:
            continue
        try:
            embed.cache_size_from_env(make())
            problems.append(f"{name} {label}: accepted")
        except embed.EmbedError:
            pass
        except Exception as exc:
            problems.append(f"{name} {label}: {type(exc).__name__} instead of EmbedError")
try:
    if embed.cache_size_from_env(os.environ) != 1000 or embed.cache_size_from_env(None) != 1000:
        problems.append("os.environ without the key is not 1000")
    if embed.cache_size_from_env(Counter := collections.Counter()) != 1000 or Counter:
        problems.append("Counter: wrong result or key inserted")
except Exception as exc:
    problems.append(f"os.environ / Counter: {type(exc).__name__}")


class Backend:
    def embed_documents(self, texts): return []
    def embed_query(self, text): return []


try:
    os.environ[K] = "12"
    cap = embed.QueryEmbedder(Backend(), Backend()).stats()["capacity"]
    if cap != 12:
        problems.append(f"QueryEmbedder env '12': capacity {cap}")
    os.environ[K] = "1e3"
    try:
        embed.QueryEmbedder(Backend(), Backend())
        problems.append("QueryEmbedder env '1e3': accepted")
    except embed.EmbedError:
        pass
except Exception as exc:
    problems.append(f"QueryEmbedder env: {type(exc).__name__}: {str(exc)[:50]}")
finally:
    os.environ.pop(K, None)

if problems:
    print(f"DEFECT: {len(problems)} problem(s): " + "; ".join(problems[:3]))
    sys.exit(1)
print("OK: cache_size_from_env works with 10 Mapping kinds and refuses non-str values with EmbedError")
