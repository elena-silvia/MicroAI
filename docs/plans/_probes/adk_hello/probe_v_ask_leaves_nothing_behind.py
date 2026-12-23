"""Probe (adk_hello, AC4, AC5): many questions in one event loop (the later web server): after answers, server errors,
timeouts and cancellations no task or loop error is left, and connections do not pile up (the client library keeps one
idle connection per loop for reuse; more than that after 8 questions in a row is a leak). 127.0.0.1 only.
Exit 0 = correct, 1 = defect."""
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

ROUNDS = 8
mode, arrived, release = ["ok"], threading.Semaphore(0), threading.Event()
lock, open_now = threading.Lock(), [0]     # connections the server still holds open


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # keep-alive: a client that is not closed keeps its connection open

    def log_message(self, *args):
        return None

    def setup(self):
        super().setup()
        with lock:
            open_now[0] += 1

    def finish(self):
        with lock:
            open_now[0] -= 1
        try:
            super().finish()
        except OSError:
            return

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        arrived.release()
        if mode[0] in ("timeout", "cancel"):
            release.wait(5)
        body = {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}]}
        data = json.dumps(body).encode()
        try:
            self.send_response(503 if mode[0] == "error" else 200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            self.close_connection = True


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
agent = hello.build_hello_agent(llm.build_model(llm.model_settings({"GEMINI_API_KEY": "-".join(["probe", "fake"])}),
                                                base_url=f"http://127.0.0.1:{server.server_port}"))
bad = []


async def one():
    if mode[0] == "cancel":
        while arrived.acquire(blocking=False):
            pass
        task = asyncio.create_task(llm.ask(agent, "q"))
        while not arrived.acquire(blocking=False):
            await asyncio.sleep(0.005)
        task.cancel()
        try:
            await task
            return "answered"
        except asyncio.CancelledError:
            return "cancel"
    try:
        await llm.ask(agent, "q", timeout_s=0.1 if mode[0] == "timeout" else 5)
        return "ok"
    except llm.AgentError as exc:
        return "timeout" if "timed out" in str(exc) else "error"


async def run(kind):
    mode[0] = kind
    release.clear()
    before = open_now[0]                   # an older loop's idle connection may still be there
    asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: bad.append(f"{kind}: loop error {ctx['message']}"))
    for _ in range(ROUNDS):
        got = await one()
        if got != kind:
            bad.append(f"{kind}: outcome was {got}")
    release.set()
    for _ in range(100):                   # the server notices closed connections within moments
        if open_now[0] - before <= 1:
            break
        await asyncio.sleep(0.01)
    if open_now[0] - before > 1:
        bad.append(f"{kind}: {open_now[0] - before} of {ROUNDS} connections still open")
    left = len(asyncio.all_tasks()) - 1
    if left:
        bad.append(f"{kind}: {left} tasks left")


for kind in ("ok", "error", "timeout", "cancel"):
    asyncio.run(run(kind))
if bad:
    print(f"DEFECT: {len(bad)}: " + " | ".join(bad[:4]))
    sys.exit(1)
print(f"OK: {4 * ROUNDS} questions (answered, failed, timed out, cancelled) left no task and at most one idle connection")
sys.exit(0)
