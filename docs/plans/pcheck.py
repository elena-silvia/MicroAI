"""Probe (parsing): `import ingest.parse` must not import Docling (it is imported inside build_converter),
so the CLI/helpers stay light and Docling never leaks into code that merely imports the module.
Exit 0 = correct, 1 = defect. No Docling conversion."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r}); import ingest.parse; "
        "print(json.dumps(sorted(m for m in sys.modules if m == 'docling' or m.startswith('docling.'))))")
proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=8)
if proc.returncode != 0:
    last = (proc.stderr.strip().splitlines() or ["?"])[-1]
    print(f"DEFECT: import ingest.parse failed: {last[:120]}")
    sys.exit(1)
loaded = json.loads(proc.stdout.strip())
if loaded:
    print(f"DEFECT: import ingest.parse loaded {len(loaded)} docling modules (e.g. {loaded[0]})")
    sys.exit(1)
print("OK: import ingest.parse loads no docling modules")
sys.exit(0)
