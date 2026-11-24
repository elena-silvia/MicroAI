"""Step 1 smoke tests: the skeleton imports, and secrets/PDFs can't be committed by accident."""

import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_packages_import():
    for name in ("ingest", "agent", "web"):
        assert importlib.import_module(name) is not None


def test_env_example_lists_required_keys():
    text = (ROOT / ".env.example").read_text()
    for key in ("GEMINI_API_KEY", "QDRANT_URL", "QDRANT_API_KEY"):
        assert f"{key}=" in text


def test_gitignore_protects_secrets_and_pdfs():
    lines = (ROOT / ".gitignore").read_text().splitlines()
    for pattern in (".env", "data/raw/*", "*.pdf"):
        assert pattern in lines
