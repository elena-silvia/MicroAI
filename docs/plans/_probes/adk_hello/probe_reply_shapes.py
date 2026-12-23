"""Probe (adk_hello, AC5 / L6, L10): about 45 odd HTTP 200 replies and every 'blocked' finish reason, through the real ADK
against a stub on 127.0.0.1: ask() either raises a chain-free AgentError or returns a non-blank answer, and a blocked
finish reason is never an answer even with partial text. Exit 0 = correct, 1 = defect."""
import asyncio
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
logging.disable(logging.CRITICAL)
try:
    from agent import hello, llm
except ImportError as exc:
    print(f"DEFECT: cannot import agent: {exc}")
    sys.exit(1)

current = [b"{}"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return None

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(current[0])))
        self.end_headers()
        self.wfile.write(current[0])


def reply(parts, finish="STOP"):
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}]}


ODD = (None, 0, True, "x", [], {}, [None], [1], [[]], [{}])
cases = [("body", x, False) for x in ODD] + [("candidates", {"candidates": x}, False) for x in ODD]
cases += [("content", {"candidates": [{"content": x, "finishReason": "STOP"}]}, False) for x in ODD]
cases += [("parts", reply(x), False) for x in ODD]
cases += [("text", reply([{"text": x}]), False) for x in ("", " ", "\n", "\u00a0")]
cases += [(f, reply([{"text": "partial"}], f), True) for f in
          ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII")]
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
model = llm.build_model(llm.model_settings({"GEMINI_API_KEY": "-".join(["probe", "fake"])}),
                        base_url=f"http://127.0.0.1:{server.server_port}")
bad = []


async def run():
    agent = hello.build_hello_agent(model)
    for name, body, blocked in cases:
        current[0] = json.dumps(body).encode()
        label = f"{name} {json.dumps(body)[:70]}"
        try:
            answer = await llm.ask(agent, "q")
            if blocked or type(answer.text) is not str or not answer.text.strip():
                bad.append(f"{label}: returned {answer.text!r}")
        except llm.AgentError as exc:
            if exc.__cause__ is not None or exc.__context__ is not None:
                bad.append(f"{label}: exception chain")
        except Exception as exc:
            bad.append(f"{label}: raw {type(exc).__name__}")


asyncio.run(run())
if bad:
    print(f"DEFECT: {len(bad)} of {len(cases)}: " + " | ".join(bad[:4]))
    sys.exit(1)
print(f"OK: {len(cases)} odd replies: AgentError or a real answer every time")
sys.exit(0)
