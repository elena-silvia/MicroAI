"""Step 7 real-model test (plan docs/plans/2026-12-22-adk-hello, T11 / AC9). Laptop only: `python -m pytest -q -m gemini`.

Needs the free AI Studio key in GEMINI_API_KEY or in the repo's .env. One question (two model calls), because the free
quota is small. `agent.*` is imported INSIDE the test (Appendix B).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.gemini

ROOT = Path(__file__).resolve().parents[1]


def test_t11_real_model_uses_the_tool():
    """T11 / AC9: the real model calls supported_chips and names both chips."""
    from agent import hello, llm  # inside: new modules on Base (Appendix B)
    from dotenv import dotenv_values
    values = {k: v for k, v in dotenv_values(ROOT / ".env", interpolate=False).items() if v is not None}
    settings = llm.model_settings(values | dict(os.environ))      # set variables win, like the CLI
    agent = hello.build_hello_agent(llm.build_model(settings))
    answer = asyncio.run(llm.ask(agent, "Which microcontroller chips do you support, and who makes them?"))
    assert "supported_chips" in answer.tools_used
    text = answer.text.upper().replace(" ", "")
    assert "ESP32-S3" in text and "LPC55S69" in text
