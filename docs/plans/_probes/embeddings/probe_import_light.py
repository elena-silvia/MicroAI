"""Probe (embeddings): importing ingest.embed and eval.recall loads no model runtime (fastembed, onnxruntime,
tokenizers, huggingface_hub) — models load only inside load_backends() (plan AC10). Exit 0 = correct, 1 = defect."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r}); before = set(sys.modules); "
        "import ingest.embed, eval.recall; "
        "print(json.dumps(sorted({m.split('.')[0] for m in set(sys.modules) - before})))")
proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=8)
if proc.returncode != 0:
    last = (proc.stderr.strip().splitlines() or ["?"])[-1]
    print(f"DEFECT: import ingest.embed/eval.recall failed: {last[:120]}")
    sys.exit(1)
new = set(json.loads(proc.stdout.strip().splitlines()[-1]))
heavy = sorted(new & {"fastembed", "onnxruntime", "tokenizers", "huggingface_hub", "docling", "torch"})
if heavy:
    print(f"DEFECT: import loaded model runtime modules: {heavy}")
    sys.exit(1)
print(f"OK: ingest.embed + eval.recall import without model runtimes ({len(new)} new top-level modules)")
sys.exit(0)
