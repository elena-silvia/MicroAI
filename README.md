# MicroAI

An AI agent that helps engineers read microcontroller datasheets. It answers questions about the **ESP32-S3** and **NXP LPC55S69** documentation with exact, page-cited facts.

**Stack:** Google ADK + Gemini · Qdrant hybrid search · FastEmbed · Docling · Docker · Hugging Face Spaces

> Status: step 1 of Phase 1 (project skeleton). See `docs/plans/` for the full plan.

## Project layout

| Folder | What lives there |
|--------|------------------|
| `ingest/` | Offline pipeline: download, parse (Docling), chunk, extract registers, index |
| `agent/` | Retrieval, context engineering, ADK agent, guardrails |
| `web/` | FastAPI app + chat page (port 7860) |
| `eval/` | Golden question set and evaluation scripts |
| `data/raw/` | Downloaded vendor PDFs (git-ignored, never committed) |
| `data/structured/` | Extracted register tables (JSON) |
| `tests/` | Unit tests |

## Getting started

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # fill in keys later
pytest
```

Runtime and ingestion dependencies are installed later, when their steps begin:
- `requirements-runtime.txt`: the app image
- `requirements-ingest.txt`: laptop-only parsing, adds Docling
