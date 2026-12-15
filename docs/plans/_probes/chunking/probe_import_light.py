"""Probe (chunking): `import ingest.chunk` must not import Docling, tokenizers or fastembed (the tokenizer is
imported inside load_token_counter only; plan §8). Exit 0 = correct, 1 = defect."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r}); import ingest.chunk; "
        "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in ('docling', 'docling_core', "
        "'tokenizers', 'fastembed', 'onnxruntime', 'huggingface_hub'))))")
proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=8)
if proc.returncode != 0:
    last = (proc.stderr.strip().splitlines() or ["?"])[-1]
    print(f"DEFECT: import ingest.chunk failed: {last[:120]}")
    sys.exit(1)
loaded = json.loads(proc.stdout.strip())
if loaded:
    print(f"DEFECT: import ingest.chunk loaded heavy modules: {loaded[:4]}")
    sys.exit(1)
print("OK: import ingest.chunk loads no docling/tokenizers/fastembed modules")
sys.exit(0)
