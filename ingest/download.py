"""Fetch the source PDFs listed in data/sources.yaml and verify their checksums (plan part 1).

Usage:
    python -m ingest.download            # fetch missing 'ready' files, verify all present files
    python -m ingest.download --verify   # verify only, never download
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "sources.yaml"
RAW_DIR = ROOT / "data" / "raw"

REQUIRED_FIELDS = ("id", "vendor", "part", "doc_type", "filename", "status")
DOC_TYPES = {"datasheet", "reference_manual", "errata", "app_note", "svd"}
STATUSES = {"ready", "todo"}


class ChecksumError(Exception):
    """A file on disk does not match the sha256 recorded in sources.yaml."""


@dataclass
class Result:
    id: str
    state: str   # verified | downloaded | missing | todo | mismatch | no_checksum
    detail: str = ""


def load_sources(path: Path = SOURCES) -> list[dict]:
    """Load and validate the document registry."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    docs = data.get("documents") or []
    seen: set[str] = set()
    for doc in docs:
        missing = [f for f in REQUIRED_FIELDS if not doc.get(f)]
        if missing:
            raise ValueError(f"{doc.get('id', '?')}: missing fields {missing}")
        if doc["id"] in seen:
            raise ValueError(f"duplicate id {doc['id']}")
        seen.add(doc["id"])
        if doc["doc_type"] not in DOC_TYPES:
            raise ValueError(f"{doc['id']}: unknown doc_type {doc['doc_type']}")
        if doc["status"] not in STATUSES:
            raise ValueError(f"{doc['id']}: unknown status {doc['status']}")
        if doc["status"] == "ready" and not (doc.get("url") and doc.get("sha256")):
            raise ValueError(f"{doc['id']}: 'ready' documents need url and sha256")
    return docs


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(path: Path, expected: str) -> None:
    actual = sha256_of(path)
    if actual != expected:
        raise ChecksumError(f"{path.name}: expected {expected[:12]}..., got {actual[:12]}...")


def fetch(url: str, dest: Path) -> None:
    """Download url to dest (via a temporary name, so a failed download leaves nothing behind)."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "MicroAI-ingest/0.1"})
    with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as out:
        while block := resp.read(1 << 20):
            out.write(block)
    tmp.replace(dest)


def process(doc: dict, raw_dir: Path = RAW_DIR, allow_download: bool = True, fetcher=fetch) -> Result:
    path = raw_dir / doc["filename"]
    expected = doc.get("sha256")

    if not path.exists():
        if doc["status"] == "todo":
            return Result(doc["id"], "todo", "not obtained yet")
        if not allow_download:
            return Result(doc["id"], "missing", str(path))
        if not doc["url"].lower().split("?")[0].endswith(".pdf"):
            # e.g. a product page behind a sign-in: only a person can download it
            return Result(doc["id"], "missing", f"manual download from {doc['url']} to data/raw/{doc['filename']}")
        try:
            fetcher(doc["url"], path)
        except Exception as exc:  # network errors, HTTP 403 from vendor sites, ...
            hint = " (manual download: save it in a browser to data/raw/)" if doc.get("manual") else ""
            return Result(doc["id"], "missing", f"download failed: {exc}{hint}")
        state = "downloaded"
    else:
        state = "verified"

    if not expected:
        return Result(doc["id"], "no_checksum", f"sha256 to record: {sha256_of(path)}")
    try:
        verify(path, expected)
    except ChecksumError as exc:
        return Result(doc["id"], "mismatch", str(exc))
    return Result(doc["id"], state)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verify", action="store_true", help="verify only, never download")
    args = parser.parse_args(argv)

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    results = [process(d, allow_download=not args.verify) for d in load_sources()]
    for r in results:
        print(f"{r.state:<12} {r.id:<18} {r.detail}")
    failed = [r for r in results if r.state in {"mismatch", "missing"}]
    print(f"\n{sum(r.state in {'verified', 'downloaded'} for r in results)} ok, "
          f"{sum(r.state == 'todo' for r in results)} todo, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
