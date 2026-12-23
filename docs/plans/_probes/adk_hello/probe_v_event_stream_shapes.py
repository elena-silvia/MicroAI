"""Probe (adk_hello, AC4, AC5 / L6): model turns with more than one item, through the real ADK against a stub on 127.0.0.1.
Parallel calls all run and are all listed; only the first candidate is the answer; text next to a tool call is never the
answer, also when the last reply is empty; a reply cut off before any text is an error; an invented tool name or
unexpected arguments do not break the run. Exit 0 = correct, 1 = defect."""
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
from agent import hello, llm  # noqa: E402

script, bodies = [], []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return None

    def do_POST(self):
        bodies.append(json.loads(self.rfile.read(int(self.headers.get("content-length", 0)))))
        data = json.dumps(script[min(len(bodies), len(script)) - 1]).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def reply(*parts, finish="STOP"):
    return {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish}]}


def call(name="supported_chips", args=None):
    return {"functionCall": {"name": name, "args": args or {}}}


CHIPS, OK = "supported_chips", {"text": "final"}
two = reply({"text": "first"})
two["candidates"] += reply({"text": "second"})["candidates"]
# name, replies, expected text (None = AgentError), expected tools, tool results sent back
cases = [
    ("parallel calls", [reply(call(), call()), reply(OK)], "final", (CHIPS, CHIPS), 2),
    ("two candidates", [two], "first", (), 0),
    ("text with the call", [reply({"text": "Let me look. "}, call()), reply(OK)], "final", (CHIPS,), 1),
    ("text with the call, then nothing", [reply({"text": "Let me look. "}, call()), reply()], None, (), 1),
    ("cut off before any text", [reply(finish="MAX_TOKENS")], None, (), 0),
    ("invented tool", [reply(call("nope")), reply(OK)], "final", ("nope",), 1),
    ("unexpected argument", [reply(call(args={"x": 1})), reply(OK)], "final", (CHIPS,), 1),
]
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
agent = hello.build_hello_agent(llm.build_model(llm.model_settings({"GEMINI_API_KEY": "-".join(["probe", "fake"])}),
                                                base_url=f"http://127.0.0.1:{server.server_port}"))
bad = []


async def run():
    for name, replies, text, tools, results in cases:
        script[:], bodies[:] = replies, []
        try:
            got = await llm.ask(agent, "q")
            if (got.text, got.tools_used) != (text, tools):
                bad.append(f"{name}: {got}")
        except llm.AgentError as exc:
            if text is not None:
                bad.append(f"{name}: {exc}")
        sent = sum("functionResponse" in p for c in bodies[-1]["contents"] for p in c["parts"])
        if sent != results:
            bad.append(f"{name}: {sent} tool results sent, expected {results}")


asyncio.run(run())
if bad:
    print(f"DEFECT: {len(bad)}: " + " | ".join(bad[:4]))
    sys.exit(1)
print(f"OK: {len(cases)} multi-item model turns give the right answer, tools and errors")
sys.exit(0)
