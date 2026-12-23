"""Probe (adk_hello, AC10): importing agent.llm and agent.hello loads neither python-dotenv nor fastembed / docling /
qdrant_client, and ADK's own import makes no connection. Exit 0 = correct, 1 = defect."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
code = f"""
import sys, json
sys.path.insert(0, {str(ROOT)!r})
seen = []
sys.addaudithook(lambda e, a: seen.append(e) if e in ("socket.connect", "socket.getaddrinfo") else None)
import agent.llm, agent.hello
heavy = [m for m in ("dotenv", "fastembed", "docling", "qdrant_client", "ingest.index") if m in sys.modules]
print(json.dumps([seen, heavy]))
"""
proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=9)
if proc.returncode != 0:
    print(f"DEFECT: import failed: {(proc.stderr.strip().splitlines() or ['?'])[-1][:120]}")
    sys.exit(1)
seen, heavy = json.loads(proc.stdout.strip().splitlines()[-1])
if seen or heavy:
    print(f"DEFECT: import side effects: network {seen}, heavy modules {heavy}")
    sys.exit(1)
print("OK: agent.llm and agent.hello import without network, dotenv, fastembed, docling or qdrant_client")
sys.exit(0)
