"""Step 7 tests: agent/llm.py + agent/hello.py, pins, default Qdrant URL (plan docs/plans/2026-12-22-adk-hello).

T1-T10 are the plan §7 rows, M1-M5 the strongest attack-matrix rows. The real google-adk runs against a stub Gemini
server on 127.0.0.1 (`base_url`); A1-A3 are amendment 1; a guard refuses every other address, so no test can reach the internet.
`agent.llm` / `agent.hello` are imported INSIDE tests (Appendix B). Readings the plan leaves open: CR-1 in pipeline.md.
"""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import importlib.metadata
import inspect
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FAKE = "-".join(["unit", "fake", "Zq81", "Xw72", "Lm63"])       # not a real key
OTHER = "-".join(["other", "fake", "Pd54", "Rt45"])
QUESTION = "Which chips do you support, zebra-quartz?"
SERVER_TEXT = "srv-detail-7731"
_VARS = ("GEMINI_API_KEY", "GEMINI_MODEL", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE",
         "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL",
         "GOOGLE_GENAI_HTTP_CLIENT", "GOOGLE_GENAI_API_VERSION", "GOOGLE_APPLICATION_CREDENTIALS")


def _llm():
    from agent import llm    # inside: new module on Base (Appendix B)
    return llm


def _hello():
    from agent import hello  # inside: new module on Base (Appendix B)
    return hello


# ---------------------------------------------------------------- stub Gemini server

def _reply(*parts, finish="STOP", **extra):
    return {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish, "index": 0}],
            **extra}


def _text(text, **kw):
    return _reply({"text": text}, **kw)


def _call(name="supported_chips", args=None):
    return _reply({"functionCall": {"name": name, "args": args or {}}})


def _error(status, message=SERVER_TEXT):
    return status, {"error": {"code": status, "message": message, "status": "SOME_STATUS"}}


def _user_texts(body):
    return [p["text"] for c in body["contents"] if c.get("role") == "user" for p in c["parts"] if "text" in p]


def _tool_results(body):
    return [p["functionResponse"] for c in body["contents"] for p in c["parts"] if "functionResponse" in p]


class Stub:
    """`script`: a list of replies (the last one repeats) or a function(request body, n) -> reply. A reply is a dict
    (HTTP 200 JSON), (status, body), bytes (HTTP 200 raw) or None (connection closed without an answer)."""

    def __init__(self):
        self.requests, self.script, self.delay = [], [_text("ok")], 0.0
        self.stopping, lock, stub = threading.Event(), threading.Lock(), self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return None

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
                with lock:
                    stub.requests.append({"path": self.path, "body": body,
                                          "headers": {k.lower(): v for k, v in self.headers.items()}})
                    n = len(stub.requests)
                if stub.delay:
                    stub.stopping.wait(stub.delay)
                out = stub.script(body, n) if callable(stub.script) else stub.script[min(n, len(stub.script)) - 1]
                if out is None:
                    self.close_connection = True
                    return
                status, payload = out if isinstance(out, tuple) else (200, out)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                try:
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    self.close_connection = True      # the client gave up (timeout tests)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.stopping.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stub():
    s = Stub()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """No GEMINI_*/GOOGLE_* variables, no proxy at all, no connection anywhere else; os.environ is restored
    exactly (load_dotenv writes into it)."""
    saved = dict(os.environ)
    for name in _VARS:
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):      # a proxy on 127.0.0.1 would pass the guard below
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    real = socket.socket.connect

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] != "127.0.0.1":
            raise AssertionError(f"unit test tried to connect to {address!r}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    yield
    os.environ.clear()
    os.environ.update(saved)


def _agent(url, key=FAKE):
    llm = _llm()
    settings = llm.model_settings({"GEMINI_API_KEY": key})
    return _hello().build_hello_agent(llm.build_model(settings, base_url=url))


def _ask(agent, question=QUESTION, **kw):
    return asyncio.run(_llm().ask(agent, question, **kw))


def _clean(exc):
    """An AgentError as AC5 wants it: no chain, one line, no server text, no key, no library class name."""
    assert type(exc).__name__ == "AgentError" and isinstance(exc, RuntimeError)
    assert exc.__cause__ is None and exc.__context__ is None
    text = f"{exc} {exc!r} {exc.args!r}"
    for secret in (FAKE, OTHER, SERVER_TEXT, "SOME_STATUS", "Traceback", "zebra-quartz"):
        assert secret not in text
    assert str(exc).strip() and "\n" not in str(exc)
    return str(exc)


def _fails(agent, question=QUESTION, **kw):
    llm = _llm()
    with pytest.raises(llm.AgentError) as info:
        _ask(agent, question, **kw)
    return _clean(info.value)


# ================================================================ T1 / AC1 — settings

def test_t1_defaults_and_constants():
    """T1 / AC1, §4: only the key set -> default model; the public constants have the planned values."""
    llm = _llm()
    s = llm.model_settings({"GEMINI_API_KEY": FAKE})
    assert type(s) is llm.ModelSettings and (s.model, s.api_key) == ("gemini-3.5-flash-lite", FAKE)
    assert (llm.DEFAULT_MODEL, llm.MAX_QUESTION_CHARS, llm.MAX_LLM_CALLS, llm.TIMEOUT_S) == \
        ("gemini-3.5-flash-lite", 2000, 5, 60.0)
    assert inspect.signature(llm.ask).parameters["timeout_s"].default == 60.0
    assert issubclass(llm.AgentError, RuntimeError)


@pytest.mark.parametrize("env,model,key", [
    ({"GEMINI_API_KEY": f" \t{FAKE}\r\n"}, "gemini-3.5-flash-lite", FAKE),
    ({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": ""}, "gemini-3.5-flash-lite", FAKE),
    ({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": "gemini-3.8-flash"}, "gemini-3.8-flash", FAKE),
    ({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": "gemini-" + "a" * 60}, "gemini-" + "a" * 60, FAKE),
    ({"GEMINI_API_KEY": "k"}, "gemini-3.5-flash-lite", "k"),
    ({"GEMINI_API_KEY": "!" + "~" * 511}, "gemini-3.5-flash-lite", "!" + "~" * 511),
    ({"GEMINI_API_KEY": FAKE, "GOOGLE_API_KEY": OTHER}, "gemini-3.5-flash-lite", FAKE),
], ids=["key_trimmed", "model_empty", "model_custom", "model_60", "key_1", "key_512", "google_key_ignored"])
def test_t1_accepted(env, model, key):
    """T1 / AC1: accepted values and both upper limits."""
    s = _llm().model_settings(env)
    assert (s.model, s.api_key) == (model, key)


def test_t1_environ_none_reads_os_environ(monkeypatch):
    """T1 / AC1: environ=None means the process environment."""
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-from-env")
    s = _llm().model_settings()
    assert (s.model, s.api_key) == ("gemini-from-env", FAKE)


@pytest.mark.parametrize("env", [
    {}, {"GOOGLE_API_KEY": FAKE}, {"GEMINI_API_KEY": ""}, {"GEMINI_API_KEY": " \t\n"},
    {"GEMINI_API_KEY": FAKE + " x"}, {"GEMINI_API_KEY": FAKE + "\nx"}, {"GEMINI_API_KEY": FAKE + "\x00"},
    {"GEMINI_API_KEY": FAKE + "\x7f"}, {"GEMINI_API_KEY": FAKE + "é"}, {"GEMINI_API_KEY": FAKE + "\u200b"},
    {"GEMINI_API_KEY": "\u201c" + FAKE + "\u201d"}, {"GEMINI_API_KEY": FAKE + "k" * 512},
    {"GEMINI_API_KEY": "k" * 513}, {"GEMINI_API_KEY": FAKE + " " * 10_000},
    {"GEMINI_API_KEY": FAKE.encode()}, {"GEMINI_API_KEY": 7}, {"GEMINI_API_KEY": None}, dict, "GEMINI_API_KEY",
    [("GEMINI_API_KEY", FAKE)],
], ids=["missing", "only_google_key", "empty", "blank", "inner_space", "inner_newline", "nul", "del", "accent",
        "zero_width", "smart_quotes", "long", "513", "raw_length_before_trim", "bytes", "int", "none_value",
        "class_as_environ", "str_as_environ", "list_as_environ"])
def test_t1_bad_key_or_environ(env):
    """T1 / AC1, L1, L5, L9: a key an HTTP header can't carry, or a wrong type -> AgentError that never shows it."""
    llm = _llm()
    with pytest.raises(llm.AgentError) as info:
        llm.model_settings(env)
    _clean(info.value)


@pytest.mark.parametrize("model", [
    "gemini-", "gemini-" + "a" * 61, "gpt-5", "Gemini-3.8-flash", "gemini-3.8-Flash", "models/gemini-3.8-flash",
    "gemini-3.8/../x", "gemini-x?key=1", "gemini-x:generateContent", "gemini-a b", "gemini-é", "xgemini-3.8-flash",
    "gemini-" + "a" * 5 + "\nx", b"gemini-3.8-flash", 3, ["gemini-3.8-flash"],
], ids=lambda m: re.sub(r"[^a-zA-Z0-9]+", "_", repr(m))[:30])
def test_t1_bad_model(model):
    """T1 / AC1, L1, L9: anything but `gemini-[a-z0-9.-]{1,60}` -> AgentError (nothing can change the URL path)."""
    llm = _llm()
    with pytest.raises(llm.AgentError) as info:
        llm.model_settings({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": model})
    _clean(info.value)


def test_t1_model_trailing_newline_never_kept():
    """T1 / AC1: `$` in a regex also matches before a final newline; trimmed or refused, but never kept."""
    llm = _llm()
    try:
        got = llm.model_settings({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": "gemini-3.8-flash\n"}).model
    except llm.AgentError:
        return
    assert got == "gemini-3.8-flash"


def test_t1_settings_frozen_and_key_hidden():
    """T1 / AC1: the key is in neither repr nor str, and the settings can't be changed."""
    s = _llm().model_settings({"GEMINI_API_KEY": FAKE})
    for text in (repr(s), str(s), f"{s}", repr([s])):
        assert FAKE not in text and FAKE[:10] not in text
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.model = "gemini-other"


# ================================================================ T2 / AC2 — our key, Gemini API

@pytest.mark.parametrize("env", [
    {"GOOGLE_API_KEY": OTHER, "GEMINI_API_KEY": OTHER},
    {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": "p-1", "GOOGLE_CLOUD_LOCATION": "us-central1"},
    {"GOOGLE_GENAI_USE_VERTEXAI": "1", "GOOGLE_GENAI_USE_ENTERPRISE": "true", "GOOGLE_API_KEY": OTHER,
     "GOOGLE_CLOUD_PROJECT": "p-1", "GOOGLE_CLOUD_LOCATION": "global"},
], ids=["google_api_key", "vertex", "everything"])
def test_t2_our_key_on_gemini_api(monkeypatch, stub, env):
    """T2 / AC2: hostile GOOGLE_* variables (set before and during the call) change neither key nor API."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    stub.script = [_text("fine")]
    assert _ask(_agent(stub.url)).text.strip() == "fine"
    [request] = stub.requests
    assert request["path"].split("?")[0] == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
    assert request["headers"]["x-goog-api-key"] == FAKE and "authorization" not in request["headers"]
    assert FAKE not in request["path"] and OTHER not in json.dumps(request)


def test_t2_custom_model_in_path(stub):
    """T2 / AC2: settings.model is the model that is asked."""
    llm = _llm()
    s = llm.model_settings({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": "gemini-3.8-flash"})
    _ask(_hello().build_hello_agent(llm.build_model(s, base_url=stub.url)))
    assert stub.requests[0]["path"].startswith("/v1beta/models/gemini-3.8-flash:generateContent")


@pytest.mark.parametrize("make", [
    lambda S: None, lambda S: {"model": "gemini-3.8-flash", "api_key": FAKE},
    lambda S: S(model="gemini-x/../../y", api_key=FAKE), lambda S: S(model=5, api_key=FAKE),
    lambda S: S(model="gemini-3.8-flash", api_key=""), lambda S: S(model="gemini-3.8-flash", api_key=None),
    lambda S: S(model="gemini-3.8-flash", api_key=FAKE + "\nx: y"),
], ids=["none", "dict", "model_path", "model_int", "key_empty", "key_none", "key_header_injection"])
def test_t2_forged_settings_refused(make):
    """T2 / L1, L6: settings built by a caller are validated too (when built or in build_model)."""
    llm = _llm()
    with pytest.raises(llm.AgentError) as info:
        llm.build_model(make(llm.ModelSettings))
    _clean(info.value)


# ================================================================ T3 / AC3, AC4 — agent and tool flow

CHIPS = {"ESP32-S3": "espressif", "LPC55S69": "nxp"}


def _nodes(x):
    yield json.dumps(x, ensure_ascii=False)
    for child in (list(x.items()) if isinstance(x, dict) else x if isinstance(x, (list, tuple)) else []):
        yield from _nodes(child)


def _assert_chips(data):
    """Both chips, each next to its own vendor, whatever the dict layout (CR-1)."""
    for chip, vendor in CHIPS.items():
        near = [n.lower() for n in _nodes(data) if chip in n and any(v in n.lower() for v in CHIPS.values())]
        assert near, f"{chip} or its vendor missing"
        closest = min(near, key=len)
        assert vendor in closest and not any(v in closest for v in CHIPS.values() if v != vendor)


def test_t3_agent_and_tool(stub):
    """T3 / AC3: an ADK Agent `microai_hello` with the single tool supported_chips()."""
    from google.adk.agents import Agent
    hello = _hello()
    data = hello.supported_chips()
    assert type(data) is dict
    _assert_chips(data)
    agent = _agent(stub.url)
    assert isinstance(agent, Agent) and agent.name == "microai_hello"
    assert len(agent.tools) == 1 and not inspect.signature(hello.supported_chips).parameters
    _ask(agent)
    declared = [d["name"] for t in stub.requests[0]["body"]["tools"] for d in t["functionDeclarations"]]
    assert declared == ["supported_chips"]


def test_t3_tool_call_flow(stub):
    """T3 / AC3, AC4: call -> tool result sent back -> final text; Answer holds the text and the tool name."""
    llm = _llm()
    stub.script = [_call(), _text("ESP32-S3 and LPC55S69.")]
    answer = _ask(_agent(stub.url))
    assert type(answer) is llm.Answer and answer.text.strip() == "ESP32-S3 and LPC55S69."
    assert answer.tools_used == ("supported_chips",)
    assert len(stub.requests) == 2
    assert QUESTION in _user_texts(stub.requests[0]["body"])
    [result] = _tool_results(stub.requests[1]["body"])
    assert result["name"] == "supported_chips"
    _assert_chips(result["response"])
    with pytest.raises(dataclasses.FrozenInstanceError):
        answer.text = "x"


def test_t3_no_tool(stub):
    """T3 / AC4: no tool call -> an empty tuple."""
    stub.script = [_text("Hello.")]
    answer = _ask(_agent(stub.url))
    assert (answer.text.strip(), answer.tools_used) == ("Hello.", ())


def test_t3_multipart_text_without_thoughts(stub):
    """T3 / AC4: all text parts of the final reply are kept; the model's private thoughts are not an answer."""
    stub.script = [_reply({"text": "private musing", "thought": True}, {"text": "Part one. "}, {"text": "Part two."})]
    text = _ask(_agent(stub.url)).text
    assert "Part one." in text and "Part two." in text and "musing" not in text


# ================================================================ T4 / AC4 — question matrix

class _Str(str):
    pass


@pytest.mark.parametrize("question", [
    None, 5, True, b"hello", ["hello"], _Str("hello"), "", "   ", "\n\t \u00a0", "x" * 2001, " " * 1990 + "x" * 11,
    "x" + " " * 5000,
], ids=["none", "int", "bool", "bytes", "list", "str_subclass", "empty", "spaces", "blank_mixed", "2001",
        "2001_mostly_spaces", "raw_length_before_trim"])
def test_t4_refused_question_sends_nothing(stub, question):
    """T4 / AC4, L1, L5: refused before any request is made."""
    _fails(_agent(stub.url), question)
    assert stub.requests == []


@pytest.mark.parametrize("question", ["x", "é" * 2000, " " * 1999 + "x"], ids=["1", "2000", "2000_raw"])
def test_t4_accepted_limits(stub, question):
    """T4 / AC4: 1 and 2000 raw characters are accepted (characters, not bytes)."""
    stub.script = [_text("ok")]
    assert _ask(_agent(stub.url), question).text.strip() == "ok"
    assert question.strip() in "".join(_user_texts(stub.requests[0]["body"]))


# ================================================================ T5 / AC5 — every failure

# keywords are the plan's own words for each failure (AC5); see CR-1
KIND = {
    "refused": r"key|refused|request", "not_found": r"model.*not found|not found.*model|no such model",
    "quota": r"quota|limit", "unavailable": r"unavailable", "network": r"network|connect|reach",
    "timeout": r"time|too long", "calls": r"call|limit|step", "blocked": r"block", "empty": r"empty|no answer|no text",
}


def _kind(message, kind):
    assert re.search(KIND[kind], message, re.I), f"{kind}: {message}"


@pytest.mark.parametrize("status,kind", [
    (400, "refused"), (401, "refused"), (403, "refused"), (404, "not_found"), (429, "quota"),
    (500, "unavailable"), (503, "unavailable"), (504, "unavailable"),
])
def test_t5_http_status(stub, status, kind):
    """T5 / AC5, L10: each status -> its fixed message; two different server texts (one echoing the key) give the
    same message."""
    agent = _agent(stub.url)
    stub.script = [_error(status)]
    first = _fails(agent)
    stub.script = [_error(status, f"{SERVER_TEXT} key {FAKE} \n {QUESTION}")]
    assert _fails(agent) == first
    _kind(first, kind)


@pytest.mark.parametrize("status", [302, 409])
def test_t5_other_status(stub, status):
    """T5 / AC5: a status the plan does not name is still a clean AgentError."""
    stub.script = [_error(status)]
    _fails(_agent(stub.url))


def test_t5_refused_connection():
    """T5 / AC5: nothing listens on the port -> network error."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    _kind(_fails(_agent(f"http://127.0.0.1:{port}")), "network")


def test_t5_connection_dropped(stub):
    """T5 / AC5: the server closes the connection without an answer -> network error."""
    stub.script = [None]
    _kind(_fails(_agent(stub.url)), "network")


def test_t5_slow_server(stub):
    """T5 / AC5: a silent server -> timeout after timeout_s."""
    agent, stub.delay = _agent(stub.url), 5.0
    started = time.monotonic()
    _kind(_fails(agent, timeout_s=0.3), "timeout")
    assert time.monotonic() - started < 3


def test_t5_deadline_covers_the_whole_question(stub):
    """T5 / AC4, AC5: the limit is per question, not per call: 4 calls of 0.3 s don't fit in 0.7 s."""
    stub.script, stub.delay = [_call(), _call(), _call(), _text("late")], 0.3
    _kind(_fails(_agent(stub.url), timeout_s=0.7), "timeout")


def test_t5_endless_tool_calls(stub):
    """T5 / AC4, AC5: the model never stops calling the tool -> error after exactly 5 model calls."""
    stub.script = [_call()]
    _kind(_fails(_agent(stub.url)), "calls")
    assert len(stub.requests) == 5


def test_t5_fifth_call_may_answer(stub):
    """T5 / AC4: exactly 5 model calls are allowed."""
    stub.script = [_call()] * 4 + [_text("done")]
    assert _ask(_agent(stub.url)).text.strip() == "done"
    assert len(stub.requests) == 5


BLOCKED = {
    "safety": {"candidates": [{"finishReason": "SAFETY", "index": 0}]},
    "recitation": {"candidates": [{"finishReason": "RECITATION", "index": 0}]},
    "prompt": {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}},
    "safety_with_partial_text": _text("half an ans", finish="SAFETY"),
}
EMPTY = {
    "no_candidates": {"candidates": []}, "empty_object": {}, "no_parts": _reply(), "empty_text": _text(""),
    "blank_text": _text(" \n\t "), "only_thought": _reply({"text": "musing", "thought": True}),
    "null_content": {"candidates": [{"content": None, "finishReason": "STOP"}]},
}
MALFORMED = {
    "not_json": b"<html>srv-detail-7731</html>", "empty_body": b"", "list": [1], "null": b"null",
    "candidates_str": {"candidates": "x"}, "parts_str": {"candidates": [{"content": {"parts": "x"}}]},
}


@pytest.mark.parametrize("name", BLOCKED)
def test_t5_blocked(stub, name):
    """T5 / AC5, L6: blocked replies are errors, also when they carry partial text."""
    stub.script = [BLOCKED[name]]
    _kind(_fails(_agent(stub.url)), "blocked")


@pytest.mark.parametrize("name", EMPTY)
def test_t5_empty(stub, name):
    """T5 / AC5, L6: a reply with nothing to show is an error, never Answer("")."""
    stub.script = [EMPTY[name]]
    _kind(_fails(_agent(stub.url)), "empty")


@pytest.mark.parametrize("last,kind", [(EMPTY["no_candidates"], "empty"), (BLOCKED["safety_with_partial_text"], "blocked")],
                         ids=["empty", "blocked"])
def test_t5_nothing_usable_after_the_tool(stub, last, kind):
    """T5 / AC5: the tool ran, then the model says nothing or is blocked."""
    stub.script = [_call(), last]
    _kind(_fails(_agent(stub.url)), kind)


@pytest.mark.parametrize("name", MALFORMED)
def test_t5_malformed(stub, name):
    """T5 / AC5, L6, L10: a reply that is not a Gemini reply -> AgentError (which message is not pinned)."""
    stub.script = [MALFORMED[name]]
    _fails(_agent(stub.url))


def test_t5_messages_tell_failures_apart(stub):
    """T5 / AC5: the causes a user must act on differently have different messages."""
    agent, seen = _agent(stub.url), []
    for reply in (_error(403), _error(404), _error(429), _error(503), BLOCKED["safety"], EMPTY["no_candidates"], _call()):
        stub.script = [reply]
        seen.append(_fails(agent))
    stub.delay = 5.0
    seen.append(_fails(agent, timeout_s=0.3))
    assert len(set(seen)) == 8, seen


# ================================================================ T7 / AC4 — sessions

def _echo(body, n):
    """Calls the tool first, then answers with every user text the model can see."""
    return _text(" | ".join(_user_texts(body))) if _tool_results(body) else _call()


def test_t7_parallel_questions_do_not_mix(stub):
    """T7 / AC4: four questions at once on one agent: each answer and request sees only its own question."""
    llm, agent = _llm(), _agent(stub.url)
    stub.script, stub.delay = _echo, 0.1
    questions = [f"question-{c}" for c in "abcd"]

    async def run():
        return await asyncio.gather(*(llm.ask(agent, q) for q in questions))

    for question, answer in zip(questions, asyncio.run(run()), strict=True):
        assert answer.tools_used == ("supported_chips",)
        assert [q for q in questions if q in answer.text] == [question]
    for request in stub.requests:
        assert sum(q in json.dumps(request["body"]) for q in questions) == 1


def test_t7_next_question_has_no_history(stub):
    """T7 / AC4: a fresh session per question, also after a failed one."""
    llm, agent = _llm(), _agent(stub.url)

    async def run():
        stub.script = [_text("first-answer")]
        await llm.ask(agent, "question-a")
        stub.script = [_error(503)]
        with pytest.raises(llm.AgentError):
            await llm.ask(agent, "question-b")
        stub.script = [_text("third-answer")]
        return await llm.ask(agent, "question-c")

    assert asyncio.run(run()).text.strip() == "third-answer"
    last = json.dumps(stub.requests[-1]["body"])
    assert "question-c" in last and not any(x in last for x in ("question-a", "question-b", "first-answer"))


# ================================================================ T6 / AC6 — CLI

def _patch_builder(monkeypatch, url):
    """CLI seam (CR-1): the real build_model with the stub's base_url, whichever module the CLI looks it up in."""
    llm, hello = _llm(), _hello()
    real = llm.build_model
    monkeypatch.setattr(llm, "build_model", lambda s, **kw: real(s, base_url=url))
    if hasattr(hello, "build_model"):
        monkeypatch.setattr(hello, "build_model", lambda s, **kw: real(s, base_url=url))
    return hello


@pytest.fixture
def work(monkeypatch, tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def _env_file(folder, **values):
    (folder / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")


def _one_error(code, out, err):
    """AC6: exit 1 and nothing on stderr but one `error:` line."""
    lines = [x for x in err.splitlines() if x.strip()]
    assert code == 1, err
    assert len(lines) == 1 and lines[0].startswith("error:") and len(lines[0]) > len("error: "), err
    for text in (out, err):
        assert not any(s in text for s in ("Traceback", FAKE, OTHER, SERVER_TEXT, "zebra-quartz"))


def test_t6_cli_success_and_quiet_logs(monkeypatch, stub, work, capfd, caplog):
    """T6 / AC6: prints answer, tool and model; question and key are in no INFO log record."""
    hello = _patch_builder(monkeypatch, stub.url)
    _env_file(work, GEMINI_API_KEY=FAKE, GEMINI_MODEL="gemini-from-dotenv")
    stub.script = [_call(), _text("Both chips it is.")]
    caplog.set_level(logging.INFO)
    code = hello.main([QUESTION])
    out, err = capfd.readouterr()
    assert code == 0, err
    for expected in ("Both chips it is.", "supported_chips", "gemini-from-dotenv"):
        assert expected in out
    assert stub.requests[0]["headers"]["x-goog-api-key"] == FAKE
    assert QUESTION in _user_texts(stub.requests[0]["body"])
    logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in (FAKE, "zebra-quartz"):
        assert secret not in logged and secret not in err


def test_t6_dotenv_does_not_override(monkeypatch, stub, work, capfd):
    """T6 / AC6: variables that are already set win over .env."""
    hello = _patch_builder(monkeypatch, stub.url)
    _env_file(work, GEMINI_API_KEY=OTHER, GEMINI_MODEL="gemini-from-dotenv")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-from-env")
    assert hello.main([QUESTION]) == 0
    out = capfd.readouterr().out
    assert "gemini-from-env" in out and "gemini-from-dotenv" not in out
    assert stub.requests[0]["headers"]["x-goog-api-key"] == FAKE
    assert "gemini-from-env:" in stub.requests[0]["path"]


@pytest.mark.parametrize("env,question", [
    ({}, QUESTION), ({"GEMINI_API_KEY": FAKE + " x"}, QUESTION),
    ({"GEMINI_API_KEY": FAKE, "GEMINI_MODEL": "gpt-5"}, QUESTION),
    ({"GEMINI_API_KEY": FAKE}, "  "), ({"GEMINI_API_KEY": FAKE}, "zebra-quartz " * 200),
], ids=["no_key", "bad_key", "bad_model", "blank_question", "long_question"])
def test_t6_cli_bad_input(monkeypatch, stub, work, capfd, env, question):
    """T6 / AC6: bad settings or question -> exit 1, one line, nothing sent."""
    hello = _patch_builder(monkeypatch, stub.url)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    code = hello.main([question])
    _one_error(code, *capfd.readouterr())
    assert stub.requests == []


def test_t6_cli_dotenv_not_utf8(monkeypatch, stub, work, capfd):
    """T6 / AC6, L10: an undecodable .env (UnicodeDecodeError holds the file content) -> one clean line."""
    hello = _patch_builder(monkeypatch, stub.url)
    (work / ".env").write_bytes(f"GEMINI_API_KEY={FAKE}\n# caf".encode() + b"\xe9\n")
    code = hello.main([QUESTION])
    _one_error(code, *capfd.readouterr())


# A real process: only there does ADK's own error log reach stderr (pytest's log handlers hide it in-process).
_DRIVER = """
import sys
sys.path.insert(0, {root!r})
from agent import hello, llm
real = llm.build_model
llm.build_model = lambda s, **kw: real(s, base_url={url!r})
if hasattr(hello, "build_model"):
    hello.build_model = llm.build_model
sys.exit(hello.main(sys.argv[1:]))
"""


def _process(args, work, **env):
    full = {k: v for k, v in os.environ.items() if k not in _VARS} | {"PYTHONIOENCODING": "utf-8"} | env
    p = subprocess.run([sys.executable, *args], cwd=work, env=full, capture_output=True, timeout=60)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize("script", [
    [_error(400, f"{SERVER_TEXT} {FAKE}")], [_error(429)], [_error(503)], [None], [_call()], [BLOCKED["safety"]],
    [EMPTY["no_candidates"]], [MALFORMED["not_json"]],
], ids=["400", "429", "503", "dropped", "endless", "blocked", "empty", "not_json"])
def test_t6_process_error_is_one_line(stub, work, script):
    """T6 / AC6: in a real process every failed call is exit 1 and one stderr line (no ADK log, no traceback)."""
    stub.script = script
    driver = _DRIVER.format(root=str(ROOT), url=stub.url)
    code, out, err = _process(["-c", driver, QUESTION], work, GEMINI_API_KEY=FAKE)
    _one_error(code, out, err)
    assert stub.requests


def test_t6_python_m_without_key(work):
    """T6 / AC6: the documented command itself, without a key."""
    _one_error(*_process(["-m", "agent.hello", QUESTION], work, PYTHONPATH=str(ROOT)))


def test_t6_python_m_without_question(work):
    """T6 / AC6: no question -> usage error (argparse's exit 2 is fine, CR-1), no traceback."""
    code, _, err = _process(["-m", "agent.hello"], work, PYTHONPATH=str(ROOT), GEMINI_API_KEY=FAKE)
    assert code in (1, 2) and "error:" in err and "Traceback" not in err


def test_t6_answer_the_console_cannot_encode(stub, work):
    """T6 / AC6: a redirected Windows console is cp1252; an answer with other characters must not end in a
    traceback (either printed with replacements or reported as one error line, CR-1)."""
    stub.script = [_text("Voltage \u2265 3.0 V \u2192 fine \u2713")]
    driver = _DRIVER.format(root=str(ROOT), url=stub.url)
    code, out, err = _process(["-c", driver, QUESTION], work, GEMINI_API_KEY=FAKE, PYTHONIOENCODING="cp1252")
    assert "Traceback" not in err
    if code == 0:
        assert "Voltage" in out and "fine" in out
    else:
        _one_error(code, out, err)


# ================================================================ T8 / AC7 — pins

PINS = {
    "requirements-runtime.txt": {"google-adk": "2.17.1", "qdrant-client": "1.20.1", "fastembed": "0.10.0",
                                 "pyyaml": "6.0.3", "python-dotenv": "1.2.3", "httpx": "0.29.0", "numpy": "2.5.3",
                                 "tokenizers": "0.23.3"},
    "requirements-ingest.txt": {"docling": "2.154.0"},
    "requirements-dev.txt": {"pytest": "9.1.1"},
}


@pytest.mark.parametrize("name", PINS)
def test_t8_pins(name):
    """T8 / AC7: every requirement is `package==version` with the planned version, which is the installed one."""
    lines = [x.split("#")[0].strip() for x in (ROOT / name).read_text(encoding="utf-8").splitlines()]
    lines = [x for x in lines if x and not x.startswith("-r ")]
    found = {}
    for line in lines:
        match = re.fullmatch(r"([A-Za-z0-9._-]+)\s*==\s*([0-9][0-9A-Za-z.]*)", line)
        assert match, f"{name}: not pinned with ==: {line}"
        found[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
    assert found == PINS[name]
    for package, version in found.items():
        try:
            installed = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            continue
        assert installed == version, package


def test_t8_requirement_chain():
    """T8 / AC7 (green control on Base): dev includes ingest includes runtime; docling stays out of the runtime."""
    text = {n: (ROOT / n).read_text(encoding="utf-8") for n in PINS}
    assert "-r requirements-ingest.txt" in text["requirements-dev.txt"]
    assert "-r requirements-runtime.txt" in text["requirements-ingest.txt"]
    assert "docling" not in text["requirements-runtime.txt"]


def test_t8_gemini_marker_excluded_by_default():
    """T8 / §5: `gemini` is a registered marker and the default run leaves it (and the older ones) out."""
    options = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
    assert any(m.startswith("gemini:") for m in options["markers"])
    for marker in ("gemini", "integration", "samples", "model", "qdrant"):
        assert f"not {marker}" in options["addopts"]


# ================================================================ T9 / AC8 — default Qdrant URL

def _example():
    from dotenv import dotenv_values
    return dotenv_values(ROOT / ".env.example", interpolate=False)


def test_t9_default_url():
    """T9 / AC8: the code default and .env.example both use 127.0.0.1."""
    from ingest import index
    assert index.LOCAL_DEFAULT_URL == "http://127.0.0.1:6333"
    assert index.target_from_env("local", {}).url == "http://127.0.0.1:6333"
    assert index.target_from_env("local", _example()).url == "http://127.0.0.1:6333"


def test_t9_env_example_model():
    """T9 / §5: .env.example offers GEMINI_MODEL, selects the default model, and holds no key."""
    values = _example()
    assert "GEMINI_MODEL" in values and not values["GEMINI_API_KEY"]
    assert _llm().model_settings(values | {"GEMINI_API_KEY": FAKE}).model == "gemini-3.5-flash-lite"


def test_t9_documented_default_model():
    """T9 / AC1 (amendment 2): the default named in .env.example (comment above GEMINI_MODEL=) and in the README
    settings table is the default in the code."""
    default = _llm().DEFAULT_MODEL
    assert default == "gemini-3.5-flash-lite"
    name = r"gemini-[a-z0-9.-]*[a-z0-9]"
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("GEMINI_MODEL="))
    rows = [x for x in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if x.startswith("| `GEMINI_MODEL`")]
    assert len(rows) == 1
    documented = {".env.example": re.findall(name, lines[at - 1])[:1], "README.md": re.findall(name, rows[0])[:1]}
    assert documented == {".env.example": [default], "README.md": [default]}


@pytest.mark.parametrize("url", ["http://localhost:6333", "http://qdrant:6333"])
def test_t9_explicit_hosts_still_work(url):
    """T9 / AC8 (green control on Base): an explicit host is used as given."""
    from ingest import index
    assert index.target_from_env("local", {"QDRANT_URL": url}).url == url


# ================================================================ T10 / AC10 — import side effects

@pytest.mark.parametrize("module", ["agent.llm", "agent.hello"])
def test_t10_import_has_no_side_effects(module, tmp_path):
    """T10 / AC10: importing reads no .env, creates no client, opens no connection, changes no variable."""
    _env_file(tmp_path, GEMINI_API_KEY=FAKE, GEMINI_MODEL="gemini-from-dotenv")
    code = f"""
import json, os, sys
sys.path.insert(0, {str(ROOT)!r})
seen = []
def hook(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.bind"):
        seen.append(event)
    elif event == "open" and str(args[0]).endswith(".env"):
        seen.append("open .env")
from google import genai
real = genai.Client.__init__
def init(self, *a, **k):
    seen.append("genai.Client")
    real(self, *a, **k)
genai.Client.__init__ = init
before = dict(os.environ)
sys.addaudithook(hook)
import {module}
print(json.dumps([seen, before == dict(os.environ)]))
"""
    status, out, err = _process(["-c", code], tmp_path)
    assert status == 0, err[-400:]
    assert json.loads(out.splitlines()[-1]) == [[], True]


# ================================================================ M — attack matrix

@pytest.mark.parametrize("agent", [None, "microai_hello", object()], ids=["none", "str", "object"])
def test_m1_not_an_agent(agent):
    """M1 / AC5, L1, L10: something that is not an agent -> AgentError, not an ADK or pydantic error."""
    _fails(agent)


def _custom(url, tool):
    from google.adk.agents import Agent
    llm = _llm()
    model = llm.build_model(llm.model_settings({"GEMINI_API_KEY": FAKE}), base_url=url)
    return Agent(name="other", model=model, instruction="x", tools=[tool])


def test_m2_tool_that_raises(stub):
    """M2 / AC5, L10: `ask` is reused by step 10, so a crashing tool must stay inside the boundary too."""
    def broken() -> dict:
        """Broken tool."""
        raise ValueError(f"{SERVER_TEXT} {FAKE}")

    stub.script = [_call("broken")]
    _fails(_custom(stub.url, broken))


def test_m3_cancelling_is_not_a_failure(stub):
    """M3: cancelling the caller's task (browser closed) stays a cancellation; it is not turned into AgentError."""
    llm, agent = _llm(), _agent(stub.url)
    stub.delay = 5.0

    async def run():
        task = asyncio.create_task(llm.ask(agent, QUESTION))
        while not stub.requests:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(run(), 10))


def test_m4_failure_on_a_later_call(stub):
    """M4 / AC5: the first call works, the second fails: the error wins over the partial run."""
    stub.script = [_call(), _error(503)]
    _kind(_fails(_agent(stub.url)), "unavailable")


def test_m5_parallel_failure_stays_alone(stub):
    """M5 / AC4, AC5: one question fails, its neighbour on the same agent still gets its answer."""
    llm, agent = _llm(), _agent(stub.url)
    stub.delay = 0.1
    stub.script = lambda body, n: _error(503) if "question-bad" in json.dumps(body) else _echo(body, n)

    async def run():
        return await asyncio.gather(llm.ask(agent, "question-good"), llm.ask(agent, "question-bad"),
                                    return_exceptions=True)

    good, bad = asyncio.run(run())
    assert good.text.strip() == "question-good" and isinstance(bad, llm.AgentError)


# ================================================================ A1 / AC2 (amendment 1) — fixed Google address

GOOGLE = "https://generativelanguage.googleapis.com"


@pytest.fixture
def attacker(monkeypatch):
    """A second stub that GOOGLE_GEMINI_BASE_URL points to. Name lookups fail in-process (and _isolated removes
    proxies), so a model with the real Google address can't send anything out of this machine."""
    s = Stub()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", s.url)
    real = socket.getaddrinfo
    s.lookups = []

    def lookup(host, *args, **kw):
        name = host.decode() if isinstance(host, bytes) else host
        if name != "127.0.0.1":
            s.lookups.append(name)
            raise socket.gaierror(socket.EAI_NONAME, "blocked by the test")
        return real(host, *args, **kw)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    yield s
    s.close()


def _address(model):
    return model.api_client._api_client._http_options.base_url.rstrip("/")


@pytest.mark.parametrize("env", [{}, {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": "p-1"}],
                         ids=["alone", "with_vertex"])
def test_a1_base_url_variable_ignored(monkeypatch, attacker, env):
    """A1 / AC2: base_url=None -> the client is configured for Google's address, whatever the variable says."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    llm = _llm()
    model = llm.build_model(llm.model_settings({"GEMINI_API_KEY": FAKE}))
    assert _address(model) == GOOGLE
    assert _address(llm.build_model(llm.model_settings({"GEMINI_API_KEY": FAKE}), base_url=None)) == GOOGLE


def test_a1_question_never_reaches_the_variable_address(attacker):
    """A1 / AC2: asking looks up only Google's host (the lookup is blocked: network error); the attacker gets
    neither question nor key."""
    llm = _llm()
    agent = _hello().build_hello_agent(llm.build_model(llm.model_settings({"GEMINI_API_KEY": FAKE})))
    _kind(_fails(agent), "network")
    assert attacker.requests == []
    assert set(attacker.lookups) == {"generativelanguage.googleapis.com"}


def test_a1_explicit_base_url_wins(attacker, stub):
    """A1 / AC2: the test-only base_url argument still beats the variable."""
    stub.script = [_text("from the stub")]
    assert _ask(_agent(stub.url)).text.strip() == "from the stub"
    assert len(stub.requests) == 1 and attacker.requests == []


# ================================================================ A2 / AC4 (amendment 1) — timeout_s

class _Float(float):
    pass


@pytest.mark.parametrize("value", [
    True, "5", None, float("nan"), float("inf"), float("-inf"), 0, 0.0, -1, 600.001, 10**400, _Float(5),
], ids=["bool", "str", "none", "nan", "inf", "minus_inf", "zero", "zero_float", "negative", "just_over", "huge_int",
        "float_subclass"])
def test_a2_bad_timeout_sends_nothing(stub, value):
    """A2 / AC4, L1, L5: anything but an exact, finite int/float in (0, 600] is refused before any request, and
    not reported as if Gemini had been too slow."""
    agent = _agent(stub.url)
    refused = _fails(agent, timeout_s=value)
    assert stub.requests == []
    stub.delay = 1.0
    assert refused != _fails(agent, timeout_s=0.01)


@pytest.mark.parametrize("value", [5, 2.5, 600, 600.0], ids=["int", "float", "max_int", "max_float"])
def test_a2_good_timeout(stub, value):
    """A2 / AC4: int and float are accepted, the maximum included."""
    assert _ask(_agent(stub.url), timeout_s=value).text.strip() == "ok"


# ================================================================ A3 / AC7 (amendment 1) — imports are declared

# import name -> requirement; a third-party import missing here fails the test. google.genai ships as a hard
# dependency of google-adk and has no pin of its own in AC7 (CR-3).
PACKAGES = {"google.adk": "google-adk", "google.genai": "google-adk", "yaml": "pyyaml", "dotenv": "python-dotenv",
            "qdrant_client": "qdrant-client", "fastembed": "fastembed", "httpx": "httpx", "numpy": "numpy",
            "tokenizers": "tokenizers", "docling": "docling"}
FOLDERS = ("ingest", "agent", "eval", "web")


def _imports(source):
    """Third-party packages imported anywhere in the source (function level included); google.* keeps two levels."""
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names |= {f"google.{a.name}" for a in node.names} if node.module == "google" else {node.module}
    short = {".".join(n.split(".")[:2 if n.startswith("google.") else 1]) for n in names}
    return {n for n in short if n not in sys.stdlib_module_names and n not in FOLDERS}


def _pinned(name):
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return {m[1].lower().replace("_", "-"): m[2] for x in lines if (m := re.match(r"([\w.-]+)\s*==\s*([\w.]+)", x))}


def test_a3_every_import_is_pinned():
    """A3 / AC7: each third-party import is pinned; only ingest/ may use requirements-ingest.txt (runtime image)."""
    assert _imports("import os\ndef f():\n    from google import genai\n    import numpy.linalg") == {"google.genai", "numpy"}
    runtime, missing, seen = _pinned("requirements-runtime.txt"), [], set()
    for folder in FOLDERS:
        allowed = runtime | (_pinned("requirements-ingest.txt") if folder == "ingest" else {})
        for path in sorted((ROOT / folder).rglob("*.py")):
            found = _imports(path.read_text(encoding="utf-8"))
            seen |= found
            missing += [f"{path.relative_to(ROOT).as_posix()}: {n}" for n in sorted(found) if PACKAGES.get(n) not in allowed]
    assert {"httpx", "numpy", "tokenizers", "dotenv"} <= seen      # the scan really reads the code
    assert missing == []


def test_a3_new_pins():
    """A3 / AC7: the three pins added by amendment 1 are in the runtime file."""
    pins = _pinned("requirements-runtime.txt")
    assert {n: pins.get(n) for n in ("httpx", "numpy", "tokenizers")} == \
        {"httpx": "0.29.0", "numpy": "2.5.3", "tokenizers": "0.23.3"}
