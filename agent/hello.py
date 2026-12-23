"""Demo agent with one tool: `python -m agent.hello "Which chips do you support?"`."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import warnings
from pathlib import Path

from google.adk.agents import Agent

from agent import llm


def supported_chips() -> dict:
    """List the microcontroller chips MicroAI supports, with their vendors."""
    return {"chips": [{"chip": "ESP32-S3", "vendor": "Espressif"}, {"chip": "LPC55S69", "vendor": "NXP"}]}


def build_hello_agent(model) -> Agent:
    """The smallest useful agent: one model, one instruction, one tool."""
    return Agent(
        name="microai_hello",
        model=model,
        instruction="You are MicroAI. Use the supported_chips tool to answer which chips you support.",
        tools=[supported_chips],
    )


@contextlib.contextmanager
def _quiet_libraries():
    """Silence library logs and warnings for a while, so the CLI shows only its own lines."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            yield
    finally:
        logging.disable(previous)


def _printable(text: str) -> str:
    """`text` with characters the console cannot show replaced (redirected Windows output is cp1252)."""
    encoding = sys.stdout.encoding or "utf-8"
    return text.encode(encoding, "replace").decode(encoding)


def _fail(message: object) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    """Run the command line. Returns the exit code."""
    parser = argparse.ArgumentParser(prog="python -m agent.hello", description="Ask the MicroAI demo agent.")
    parser.add_argument("question")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv  # imported here: importing this module must not load dotenv

    with _quiet_libraries():
        try:
            load_dotenv(Path.cwd() / ".env", override=False, interpolate=False)
        except (OSError, ValueError):  # ValueError covers a file that is not UTF-8
            return _fail("could not read .env; it must be a UTF-8 text file")
        try:
            settings = llm.model_settings()
            agent = build_hello_agent(llm.build_model(settings))
            answer = asyncio.run(llm.ask(agent, args.question))
        except llm.AgentError as error:
            return _fail(error)

    print(_printable(answer.text))
    print(f"tools used: {', '.join(answer.tools_used) or 'none'}")
    print(f"model: {settings.model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
