"""`paper read FILE`: a local PDF or EPUB, converted without network requests or a library entry (issue #21)."""

import pytest
from click.testing import CliRunner
from test_book_files import make_epub, pdf_of_pages
from test_figures import make_paper_pdf

from paperreader import cli as cli_mod
from paperreader import local
from paperreader.local import looks_like_file

MANUSCRIPT = pdf_of_pages([
    ["Confidential manuscript", "1 Introduction", "We study bees."],
    ["2 Methods", "Bees were counted.", "References", "Smith, J. (2020). Bees."],
])


@pytest.fixture
def run(config, client, router, monkeypatch):
    monkeypatch.setattr(cli_mod.config_mod, "load", lambda path=None: config)
    monkeypatch.setattr(cli_mod.App, "client", property(lambda self: client))

    def invoke(*args):
        return CliRunner().invoke(cli_mod.cli, list(args), catch_exceptions=False)

    return invoke


def test_a_local_pdf_is_read_without_any_request_and_not_stored(run, router, config, tmp_path):
    path = tmp_path / "manuscript.pdf"
    path.write_bytes(MANUSCRIPT)
    r = run("read", str(path))
    assert r.exit_code == 0
    assert "<!-- page 1 -->" in r.output and "We study bees." in r.output
    assert f"Source: {path} (local file" in r.output
    sections = run("read", str(path), "--sections").output
    assert "1 Introduction" in sections and "2 Methods" in sections
    assert "Bees were counted." in run("read", str(path), "--section", "Methods").output
    assert "We study bees." not in run("read", str(path), "--pages", "2").output
    assert "Smith, J." not in run("read", str(path), "--no-refs").output
    assert router.requests == []
    assert not config.library_dir.exists() or not any(config.library_dir.iterdir())


def test_a_local_file_is_converted_once(run, config, tmp_path, monkeypatch):
    path = tmp_path / "draft.pdf"
    path.write_bytes(MANUSCRIPT)
    calls = []
    convert = local.document_text
    monkeypatch.setattr(local, "document_text", lambda *a, **k: calls.append(1) or convert(*a, **k))
    first = run("read", str(path)).output
    assert run("read", str(path)).output == first and len(calls) == 1
    assert len(list((config.state_dir / local.CACHE_DIR).iterdir())) == 1


def test_figures_of_a_local_pdf_are_files_with_absolute_paths(run, config, tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(make_paper_pdf())
    out = run("read", str(path), "--figures").output
    paths = [line.strip() for line in out.splitlines() if line.startswith("      ")]
    assert paths and all(p.startswith(str(config.state_dir)) and p.endswith(".png") for p in paths)
    assert all((tmp_path / p).exists() for p in paths)


def test_a_local_epub_is_read(run, router, tmp_path):
    path = tmp_path / "book.epub"
    path.write_bytes(make_epub())
    out = run("read", str(path)).output
    assert out.startswith("# Deep Learning for NLP and Speech Recognition") and "## 1. Introduction" in out
    assert router.requests == []


def test_a_missing_file_is_not_searched_for(run, router, tmp_path):
    r = CliRunner().invoke(cli_mod.cli, ["read", str(tmp_path / "manuscrpt.pdf")])
    assert r.exit_code != 0 and "no such file" in r.output
    assert router.requests == []


def test_a_file_that_is_not_a_pdf_or_epub_is_refused(run, router, tmp_path):
    path = tmp_path / "notes.pdf"
    path.write_text("just text")
    r = CliRunner().invoke(cli_mod.cli, ["read", str(path)])
    assert r.exit_code != 0 and "not a PDF or EPUB" in r.output
    assert router.requests == []


@pytest.mark.parametrize("arg, expected", [
    ("./manuscript.pdf", True), ("draft.EPUB", True), ("~/papers/x", True), ("/tmp/a", True),
    ("https://example.org/paper.pdf", False), ("10.1038/nature14539", False), ("Attention is all you need", False),
])
def test_what_looks_like_a_file(arg, expected):
    assert looks_like_file(arg) is expected


def test_a_doi_ending_in_pdf_is_still_an_identifier():
    assert cli_mod._is_identifier("10.1234/abc.pdf") and not cli_mod._is_identifier("./manuscript.pdf")
