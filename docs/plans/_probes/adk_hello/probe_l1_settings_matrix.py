"""Probe (adk_hello, AC1 / L1, L5, L9): every ASCII and some non-ASCII characters at the start, middle and end of the key
and the model name: accepted exactly when the AC1 grammar says so, always AgentError otherwise, and no refused key is
echoed. Exit 0 = correct, 1 = defect."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
try:
    from agent import llm
except ImportError as exc:
    print(f"DEFECT: cannot import agent.llm: {exc}")
    sys.exit(1)

KEY = "-".join(["probe", "fake", "Hq52"])
chars = [chr(i) for i in range(128)] + list("\x85\u00a0\u00e9\u0430\u0661\u200b\u2028\ufeff\uff21\U0001f511\ud800")
bad, n = [], 0
for ch in chars:
    for where, key in (("start", ch + KEY), ("middle", KEY[:5] + ch + KEY[5:]), ("end", KEY + ch)):
        n += 1
        want = re.fullmatch(r"[!-~]{1,512}", key.strip())
        try:
            got = llm.model_settings({"GEMINI_API_KEY": key}).api_key
            if not want or got != key.strip():
                bad.append(f"key {ch!r} at {where} accepted as given")
        except llm.AgentError as exc:
            if want:
                bad.append(f"key {ch!r} at {where} refused")
            if KEY[5:] in f"{exc!r}{exc.__cause__!r}{exc.__context__!r}":
                bad.append(f"key {ch!r} at {where} echoed")
        except Exception as exc:
            bad.append(f"key {ch!r} at {where}: {type(exc).__name__}")
    model = "gemini-3" + ch + "x"
    n += 1
    try:
        llm.model_settings({"GEMINI_API_KEY": KEY, "GEMINI_MODEL": model})
        if not re.fullmatch(r"gemini-[a-z0-9.-]{1,60}", model):
            bad.append(f"model with {ch!r} accepted")
    except llm.AgentError:
        if re.fullmatch(r"gemini-[a-z0-9.-]{1,60}", model):
            bad.append(f"model with {ch!r} refused")
    except Exception as exc:
        bad.append(f"model with {ch!r}: {type(exc).__name__}")
if bad:
    print(f"DEFECT: {len(bad)} of {n}: " + "; ".join(bad[:5]))
    sys.exit(1)
print(f"OK: {n} key and model variants follow the AC1 grammar, no refused key echoed")
sys.exit(0)
