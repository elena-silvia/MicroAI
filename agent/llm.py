"""Ask one question to an ADK agent that runs on Gemini: settings, model, limits and error messages."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.adk.agents.run_config import RunConfig
from google.adk.models import Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types
from google.genai.errors import APIError

DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = "https://generativelanguage.googleapis.com"
MAX_QUESTION_CHARS = 2000
MAX_LLM_CALLS = 5
TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 600
MAX_KEY_CHARS = 512

_KEY = re.compile(r"[!-~]+")  # visible ASCII, no spaces: what an HTTP header can carry
_MODEL = re.compile(r"gemini-[a-z0-9.-]{1,60}")
_NORMAL_FINISH = (None, "STOP", "MAX_TOKENS")  # every other reason means the answer was blocked or cut off
_APP = "microai"
_USER = "local"


class AgentError(RuntimeError):
    """A failure with a fixed message that is safe to show: no key, no question, no server text."""


@dataclass(frozen=True)
class ModelSettings:
    """Which Gemini model to call and with which key. The key is left out of repr."""

    model: str
    api_key: str = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.api_key) is not str or not _KEY.fullmatch(self.api_key) or len(self.api_key) > MAX_KEY_CHARS:
            raise AgentError("GEMINI_API_KEY is missing or is not a valid key (see .env.example)")
        if type(self.model) is not str or not _MODEL.fullmatch(self.model):
            raise AgentError("GEMINI_MODEL must look like gemini-<name>, for example " + DEFAULT_MODEL)


@dataclass(frozen=True)
class Answer:
    """The agent's final text and the names of the tools it called."""

    text: str
    tools_used: tuple[str, ...]


def model_settings(environ: Mapping[str, str] | None = None) -> ModelSettings:
    """Read GEMINI_API_KEY and GEMINI_MODEL from `environ` (default: the process environment)."""
    environ = os.environ if environ is None else environ
    if not isinstance(environ, Mapping):
        raise AgentError("settings must be given as a mapping of variable names to values")
    key = environ.get("GEMINI_API_KEY")
    # The length limit applies to the raw value, before trimming.
    key = key.strip() if type(key) is str and len(key) <= MAX_KEY_CHARS else None
    model = environ.get("GEMINI_MODEL")
    return ModelSettings(DEFAULT_MODEL if model is None or model == "" else model, key)


def build_model(settings: ModelSettings, *, base_url: str | None = None) -> Gemini:
    """A Gemini API model that uses our key, whatever GOOGLE_* variables say. `base_url` is for tests."""
    if type(settings) is not ModelSettings:
        raise AgentError("model settings are required")
    return Gemini(
        model=settings.model,
        base_url=GEMINI_URL if base_url is None else base_url,
        client_kwargs={"api_key": settings.api_key, "enterprise": False},  # enterprise=False: not Vertex AI
    )


async def ask(agent: BaseAgent, question: str, *, timeout_s: float = TIMEOUT_S) -> Answer:
    """Answer one question in a fresh session. Every failure is raised as AgentError."""
    if not isinstance(agent, BaseAgent):
        raise AgentError("an ADK agent is required")
    if type(question) is not str or len(question) > MAX_QUESTION_CHARS or not question.strip():
        raise AgentError(f"the question must be text of 1 to {MAX_QUESTION_CHARS} characters, not blank")
    if type(timeout_s) not in (int, float) or not 0 < timeout_s <= MAX_TIMEOUT_S:
        raise AgentError(f"the timeout must be a number of seconds above 0 and at most {MAX_TIMEOUT_S}")
    try:
        return await asyncio.wait_for(_run(agent, question), timeout_s)
    except Exception as error:  # cancellation is not an Exception, so it passes through
        message = _describe(error)
    # Raised outside `except`, so no library exception (which may quote the server) is attached.
    raise AgentError(message)


async def _run(agent: BaseAgent, question: str) -> Answer:
    """Run the agent once and check the whole event stream before returning an answer."""
    runner = InMemoryRunner(agent=agent, app_name=_APP)
    try:
        session = await runner.session_service.create_session(app_name=_APP, user_id=_USER)
        message = types.Content(role="user", parts=[types.Part(text=question)])
        tools: list[str] = []
        blocked = False
        last = None
        async for event in runner.run_async(
            user_id=_USER,
            session_id=session.id,
            new_message=message,
            run_config=RunConfig(max_llm_calls=MAX_LLM_CALLS),
        ):
            tools += [call.name for call in event.get_function_calls()]
            blocked = blocked or (event.finish_reason or event.error_code) not in _NORMAL_FINISH
            last = event
    finally:
        await runner.close()

    if blocked:
        raise AgentError("Gemini blocked the answer; try rephrasing the question")
    parts = (last.content.parts if last and last.content else None) or []
    text = "".join(part.text for part in parts if part.text and not part.thought)
    if not text.strip():
        raise AgentError("Gemini returned an empty answer; try again")
    return Answer(text, tuple(tools))


def _describe(error: Exception) -> str:
    """The fixed message for a failure. Nothing from the error's own text is used."""
    if isinstance(error, AgentError):
        return str(error)
    if isinstance(error, TimeoutError):
        return "timed out waiting for the answer"
    if isinstance(error, LlmCallsLimitExceededError):
        return f"stopped at the limit of {MAX_LLM_CALLS} model calls without an answer"
    if isinstance(error, APIError):
        if error.code in (400, 401, 403):
            return "Gemini refused the request; check GEMINI_API_KEY"
        if error.code == 404:
            return "Gemini model not found; check GEMINI_MODEL"
        if error.code == 429:
            return "the free Gemini quota is used up; try again later"
        if isinstance(error.code, int) and error.code >= 500:
            return "Gemini is unavailable; try again later"
        return "the Gemini request failed"
    # Not an API error: in practice the network failed or the reply could not be read.
    return "could not get a readable reply from Gemini; check your network connection"
