"""Probe (adk_hello, AC6): the CLI reads the .env shapes Windows editors write (BOM, CRLF, quotes, comment, spaces) and
turns an empty key, UTF-16 or a NUL into one error line; logging and warning filters are as before after success, error
and Ctrl+C; a real process that exits with a kept-alive connection adds nothing to stderr. 127.0.0.1 only.
Exit 0 = correct, 1 = defect."""
import contextlib
import io
import json
import logging
import os
import subprocess
import sys
import threading
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
for name in list(os.environ):
    if name.startswith(("GEMINI_", "GOOGLE_", "PYTHONWARN", "PYTHONDEV")) or name.upper().endswith("_PROXY"):
        del os.environ[name]
from agent import hello, llm  # noqa: E402

KEY = "-".join(["probe", "fake", "Vt38"])
status, keys = [200], []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"          # keep-alive like Google: a live connection exists when the process exits

    def log_message(self, *args):
        return None

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        keys.append(self.headers.get("x-goog-api-key"))
        body = {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}]}
        data = json.dumps(body).encode()
        self.send_response(status[0])
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_port}"
real_build, real_ask = llm.build_model, llm.ask
llm.build_model = lambda settings, **kw: real_build(settings, base_url=URL)
bad = []
filters = list(warnings.filters)          # taken before the first run


def main():
    """Exit code, stdout, stderr of one CLI run; load_dotenv's changes to os.environ are undone."""
    saved, out, err = dict(os.environ), io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return hello.main(["q"]), out.getvalue(), err.getvalue()
    finally:
        os.environ.clear()
        os.environ.update(saved)


line = f"GEMINI_API_KEY={KEY}"
good = {
    "bom": b"\xef\xbb\xbf" + line.encode() + b"\n", "crlf": f"{line}\r\nGEMINI_MODEL=\r\n".encode(),
    "double quotes": f'GEMINI_API_KEY="{KEY}"\r\n'.encode(), "single quotes": f"GEMINI_API_KEY='{KEY}'\n".encode(),
    "comment": f"{line}  # my key\n".encode(), "spaces": f"GEMINI_API_KEY = {KEY}\n".encode(),
}
refused = {"empty": b"GEMINI_API_KEY=\n", "no value": b"GEMINI_API_KEY\n", "utf-16": f"{line}\n".encode("utf-16"),
           "nul": line.encode() + b"\0\n"}
env_file = Path.cwd() / ".env"             # pcheck runs every probe in its own temp folder
if env_file.exists():
    print("DEFECT: run this probe in an empty folder")
    sys.exit(1)
try:
    for name, data in {**good, **refused}.items():
        env_file.write_bytes(data)
        keys.clear()
        code, out, err = main()
        if name in good and (code, err, keys) != (0, "", [KEY]):
            bad.append(f".env {name}: exit {code}, key sent correctly: {keys == [KEY]}")
        if name in refused and not (code == 1 and err.startswith("error:") and err.count("\n") == 1 and not keys
                                    and not out and KEY not in err):
            bad.append(f".env {name}: exit {code}, {len(keys)} requests, stderr lines {err.count(chr(10))}")
    env_file.write_text(line, encoding="utf-8")

    async def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    for level in (logging.NOTSET, logging.INFO):
        for outcome in ("success", "error", "Ctrl+C"):
            status[0] = 503 if outcome == "error" else 200
            llm.ask = interrupted if outcome == "Ctrl+C" else real_ask
            logging.disable(level)
            with contextlib.suppress(KeyboardInterrupt):
                main()
            if logging.root.manager.disable != level or list(warnings.filters) != filters:
                bad.append(f"logging or warning settings changed after {outcome}")
    logging.disable(logging.NOTSET)
finally:
    env_file.unlink(missing_ok=True)

driver = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); from agent import hello, llm; real = llm.build_model; "
          f"llm.build_model = lambda s, **kw: real(s, base_url={URL!r}); sys.exit(hello.main(['q']))")
for status[0], want in ((200, 0), (503, 1)):
    p = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=9,
                       env={**os.environ, "GEMINI_API_KEY": KEY})
    lines = p.stderr.splitlines()
    if p.returncode != want or len(lines) != want or not all(x.startswith("error:") for x in lines):
        bad.append(f"process with HTTP {status[0]}: exit {p.returncode}, stderr {lines[:2]}")
if bad:
    print(f"DEFECT: {len(bad)}: " + " | ".join(bad[:4]))
    sys.exit(1)
print(f"OK: {len(good) + len(refused)} .env shapes, settings restored after 6 runs, process stderr clean")
sys.exit(0)
