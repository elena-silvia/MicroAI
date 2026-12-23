"""Probe (qdrant_index, AC1 / L1 / L5): target_from_env grammar over many inputs, and the API key never appears in any
error message, repr or str (also for keys with odd characters and over-long keys). A key that is not visible ASCII
(accents, emoji, NBSP, zero-width, smart quotes) cannot travel in an HTTP header, so it is refused at entry with
IndexingError (D1, CR-3), never echoed. Exit 0 = correct, 1 = defect."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from ingest import index
except ImportError as exc:
    print(f"DEFECT: cannot import ingest.index: {exc}")
    sys.exit(1)

KEYS_OK = ["k", "sk-probe-ABCDEFGHIJKLMNOP", "key with spaces inside", "k" * 2048, "x\ty"]
KEYS_BAD = ["ключ-ünïcode-🔑", "caf\u00e9-probe-key", "nbsp\u00a0probe-key", "zero\u200bwidth-key",
            "\u201csmart-quoted-key\u201d"]
KEYS = KEYS_OK + KEYS_BAD
bad = []
ok_cases = [
    ("local", {}, ("http://127.0.0.1:6333", None)),
    ("local", {"QDRANT_URL": "https://h"}, ("https://h", None)),
    ("local", {"QDRANT_URL": "http://h:1", "QDRANT_API_KEY": "\n"}, ("http://h:1", None)),
    ("cloud", {"QDRANT_CLOUD_URL": "https://h", "QDRANT_CLOUD_API_KEY": "c"}, ("https://h", "c")),
]
for name, env, want in ok_cases:
    try:
        t = index.target_from_env(name, env)
        if (t.url, t.api_key) != want:
            bad.append(f"{name} {env}: got {(t.url, t.api_key)} want {want}")
    except Exception as exc:
        bad.append(f"{name} {env}: raised {type(exc).__name__}")
for key in KEYS_OK:
    t = index.target_from_env("cloud", {"QDRANT_CLOUD_URL": "https://h", "QDRANT_CLOUD_API_KEY": key})
    if t.api_key != key.strip():
        bad.append(f"key {key[:10]!r} not kept")
    for text in (repr(t), str(t)):
        if key.strip() in text:
            bad.append(f"key {key[:10]!r} in repr/str")
for key in KEYS_BAD:
    for name, env in (("cloud", {"QDRANT_CLOUD_URL": "https://h", "QDRANT_CLOUD_API_KEY": key}),
                      ("local", {"QDRANT_API_KEY": key})):
        try:
            index.target_from_env(name, env)
            bad.append(f"{name}: non-visible-ASCII key {key[:10]!r} accepted")
        except index.IndexingError as exc:
            if key.strip() in f"{exc} {exc!r}":
                bad.append(f"{name}: non-visible-ASCII key {key[:10]!r} echoed in error")
        except Exception as exc:
            bad.append(f"{name}: key {key[:10]!r}: {type(exc).__name__} instead of IndexingError")
    for url in ("http://h", ":memory:", "/x", "h:6333", "HTTPS//h", "https:/h", "file:///h", "", "  "):
        for name, env in (("cloud", {"QDRANT_CLOUD_URL": url, "QDRANT_CLOUD_API_KEY": key}),
                          ("local", {"QDRANT_URL": url or "x", "QDRANT_API_KEY": key})):
            if name == "local" and (url.startswith("http") or not url.strip()):
                continue
            try:
                index.target_from_env(name, env)
                bad.append(f"{name} url {url!r} accepted")
            except index.IndexingError as exc:
                if key.strip() and len(key.strip()) > 2 and key.strip() in f"{exc} {exc!r}":
                    bad.append(f"{name} url {url!r}: key in error")
            except Exception as exc:
                bad.append(f"{name} url {url!r}: {type(exc).__name__} instead of IndexingError")
over = "sk-over-" + "z" * 2041
for name, env in (("local", {"QDRANT_API_KEY": over}), ("cloud", {"QDRANT_CLOUD_URL": "https://h", "QDRANT_CLOUD_API_KEY": over})):
    try:
        index.target_from_env(name, env)
        bad.append(f"{name}: key of {len(over)} chars accepted")
    except index.IndexingError as exc:
        if "z" * 40 in f"{exc} {exc!r}":
            bad.append(f"{name}: over-long key echoed in error")
for name in ("Local", "CLOUD", "local ", "", "lo\x00cal", None, 0, True, b"local", ["local"]):
    try:
        index.target_from_env(name, {})
        bad.append(f"name {name!r} accepted")
    except index.IndexingError:
        pass
    except Exception as exc:
        bad.append(f"name {name!r}: {type(exc).__name__}")
if bad:
    print(f"DEFECT: {len(bad)} target problems, first: {bad[0]}")
    sys.exit(1)
print(f"OK: target grammar holds; {len(KEYS_BAD)} non-ASCII keys refused; keys never echoed ({len(KEYS)} keys x URL cases)")
sys.exit(0)
