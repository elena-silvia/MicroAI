# Lessons

Standing rules learned from fixed defects. The Orchestrator reads this in full before every plan (Phase 1) and appends to it only after G2 acceptance (§8.1).
Format: `- L<n> · <area> · <rule> · from <task-folder> <defect/finding ID>`

## Lessons
- L1 · ingest/ public functions · Validate argument types at the public boundary (exact int, not bool/float/str) and never coerce with int(); plan a type-class test for every public argument · from 2026-11-24-pdf-parsing V1-1

## Retired
<!-- - L<n> · retired <date>: <reason> (approved at G2 of <task-folder>) -->
