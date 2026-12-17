"""Probe (registers): importing ingest.svd and ingest.registers loads no Docling/tokenizer modules and no new
third-party dependency beyond what yaml + ingest.download already load (plan §8: stdlib xml.etree only).
Exit 0 = correct, 1 = defect."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r}); import yaml, ingest.download; before = set(sys.modules); "
        "import ingest.svd, ingest.registers; "
        "new = sorted({m.split('.')[0] for m in set(sys.modules) - before}); print(json.dumps(new))")
proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=8)
if proc.returncode != 0:
    last = (proc.stderr.strip().splitlines() or ["?"])[-1]
    print(f"DEFECT: import ingest.svd/ingest.registers failed: {last[:120]}")
    sys.exit(1)
new = json.loads(proc.stdout.strip().splitlines()[-1])
allowed = set(sys.stdlib_module_names) | {"ingest", "yaml", "_yaml"}
third = [m for m in new if m not in allowed and not m.startswith("_")]
if third:
    print(f"DEFECT: import loaded non-stdlib modules: {third[:6]}")
    sys.exit(1)
print(f"OK: ingest.svd + ingest.registers import only stdlib/yaml/ingest ({len(new)} new top-level modules)")
sys.exit(0)
