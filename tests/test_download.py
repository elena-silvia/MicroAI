"""Step 2 tests: the document registry is valid and checksums are enforced."""

import hashlib

import pytest
import yaml

from ingest import download


def _doc(**overrides):
    doc = {
        "id": "x-ds", "vendor": "test", "part": "X", "doc_type": "datasheet",
        "filename": "x.pdf", "status": "ready", "url": "https://example.com/x.pdf",
        "sha256": hashlib.sha256(b"%PDF hello").hexdigest(),
    }
    doc.update(overrides)
    return doc


def test_real_sources_yaml_is_valid():
    docs = download.load_sources()
    ids = {d["id"] for d in docs}
    assert {"esp32s3-ds", "lpc55s6x-ds"} <= ids
    for d in docs:
        # amendment 1 / CR-1 (g), plan 2026-12-15-registers: SVD register descriptions are .svd/.xml, all else PDF
        if d["doc_type"] == "svd":
            assert d["filename"].endswith((".svd", ".xml")), d["filename"]
        else:
            assert d["filename"].endswith(".pdf"), d["filename"]


def test_ready_docs_need_url_and_checksum(tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"documents": [_doc(sha256=None)]}))
    with pytest.raises(ValueError, match="need url and sha256"):
        download.load_sources(path)


def test_duplicate_ids_rejected(tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"documents": [_doc(), _doc()]}))
    with pytest.raises(ValueError, match="duplicate"):
        download.load_sources(path)


def test_existing_file_with_good_checksum_is_verified(tmp_path):
    (tmp_path / "x.pdf").write_bytes(b"%PDF hello")
    assert download.process(_doc(), raw_dir=tmp_path).state == "verified"


def test_corrupted_file_is_reported_as_mismatch(tmp_path):
    (tmp_path / "x.pdf").write_bytes(b"%PDF tampered")
    assert download.process(_doc(), raw_dir=tmp_path).state == "mismatch"


def test_missing_file_is_downloaded_then_verified(tmp_path):
    def fake_fetch(url, dest):
        dest.write_bytes(b"%PDF hello")
    result = download.process(_doc(), raw_dir=tmp_path, fetcher=fake_fetch)
    assert result.state == "downloaded"


def test_failed_download_gives_manual_hint(tmp_path):
    def failing_fetch(url, dest):
        raise OSError("HTTP 403")
    result = download.process(_doc(manual=True), raw_dir=tmp_path, fetcher=failing_fetch)
    assert result.state == "missing" and "manual download" in result.detail


def test_non_pdf_url_is_never_fetched(tmp_path):
    def must_not_fetch(url, dest):
        raise AssertionError("fetched a web page instead of a PDF")
    doc = _doc(url="https://www.nxp.com/products/LPC55S6x", manual=True)
    result = download.process(doc, raw_dir=tmp_path, fetcher=must_not_fetch)
    assert result.state == "missing" and "manual download" in result.detail


def test_todo_docs_are_skipped(tmp_path):
    result = download.process(_doc(status="todo", sha256=None, url=None), raw_dir=tmp_path)
    assert result.state == "todo"


def test_verify_only_mode_never_downloads(tmp_path):
    def must_not_fetch(url, dest):
        raise AssertionError("downloaded in verify mode")
    result = download.process(_doc(), raw_dir=tmp_path, allow_download=False, fetcher=must_not_fetch)
    assert result.state == "missing"


def test_t12_svd_doc_type_accepted(tmp_path):
    """T12 / AC4 (plan 2026-12-15-registers): `doc_type: svd` is a registry doc type; an SVD entry loads and its
    file is verified by checksum like any document."""
    assert "svd" in download.DOC_TYPES
    content = b'<?xml version="1.0"?><device><name>ACME1</name></device>'
    doc = _doc(id="acme-svd", doc_type="svd", filename="acme.svd", url="https://example.com/acme.svd",
               sha256=hashlib.sha256(content).hexdigest())
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"documents": [_doc(), doc]}))
    docs = download.load_sources(path)
    assert [d["doc_type"] for d in docs] == ["datasheet", "svd"]
    (tmp_path / "acme.svd").write_bytes(content)
    assert download.process(doc, raw_dir=tmp_path).state == "verified"
    (tmp_path / "acme.svd").write_bytes(content + b" ")
    assert download.process(doc, raw_dir=tmp_path).state == "mismatch"
