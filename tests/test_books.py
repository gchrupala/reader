"""Books: ISBNs, Crossref's chooser page, chapters, and headings from a PDF's bookmarks."""

import pytest
from click.testing import CliRunner
from conftest import make_pdf

from paperreader import cli as cli_mod
from paperreader import sections, sources
from paperreader.extract import pdf_outline, pdf_to_text, with_outline
from paperreader.fetch import Fetcher, FetchFailed
from paperreader.html import parse_page
from paperreader.identifiers import UnrecognizedIdentifier, normalize_isbn, parse
from paperreader.library import Library
from paperreader.models import Paper

BOOK_DOI = "10.1515/9780691236247"
JSTOR_DOI = "10.2307/j.ctv25c4zkg"
PDF = make_pdf(["The Mind of a Bee", "Lars Chittka", "Princeton University Press"])

CHOOSER = f"""<html><head><title>The Mind of a Bee</title></head><body>
<div class="resource-line">
  <img class="resource-logo" src="/static/no_logo.svg"/>
  <a href="https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/html" alt="">degruyterbrill.com</a>
</div>
<div class="resource-line">
  <img class="resource-logo" src="/static/no_logo.svg"/>
  <a href="http://www.jstor.org/stable/{JSTOR_DOI}" alt="">jstor.org</a>
</div>
<a href="https://doi.org/{BOOK_DOI}"> https://doi.org/{BOOK_DOI}</a>
</body></html>""".encode()

DEGRUYTER_PAGE = (f'<html><head><meta name="citation_pdf_url" content="https://www.degruyterbrill.com/document/doi/'
                  f'{BOOK_DOI}/pdf"></head></html>').encode()


def fetcher(config, client):
    return Fetcher(config, client, Library(config.library_dir), log=lambda s: None)


# -- identifiers ---------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["isbn:978-0-691-23624-7", "9780691236247", "0691236240", "ISBN: 0-691-23624-0"])
def test_isbns_are_parsed_as_isbn_13(text):
    assert str(parse(text)) == "isbn:9780691236247"


def test_an_isbn_with_a_wrong_check_digit_is_refused():
    assert normalize_isbn("9780691236248") is None
    with pytest.raises(UnrecognizedIdentifier):
        parse("isbn:9780691236248")
    with pytest.raises(UnrecognizedIdentifier):
        parse("9780691236248")


def test_the_library_finds_a_book_by_any_of_its_isbns(config):
    lib = Library(config.library_dir)
    lib.save(Paper(title="The Mind of a Bee", doi=BOOK_DOI, isbn=["9780691236247", "9780691180472"]),
             PDF, "pdf", "text", {})
    assert lib.find(Paper.from_identifier(parse("978-0-691-18047-2"))).paper.doi == BOOK_DOI


# -- Crossref's chooser, and a refused licence ------------------------------------------------------


def test_chooser_page_lists_the_platforms():
    page = parse_page(CHOOSER.decode(), f"https://chooser.crossref.org/?doi={BOOK_DOI}")
    assert page.locations == [f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/html",
                              f"http://www.jstor.org/stable/{JSTOR_DOI}"]
    # Through EZproxy, and not on other pages.
    assert parse_page(CHOOSER.decode(), "https://chooser-crossref-org.proxy.example.edu/?doi=x").locations
    assert parse_page(CHOOSER.decode(), "https://example.org/").locations == []


def test_a_doi_with_several_platforms_is_followed_through_the_chooser(config, client, router):
    router.add(f"https://doi.org/{BOOK_DOI}", status=302,
               headers={"location": f"https://chooser.crossref.org/?doi={BOOK_DOI}"})
    router.add("https://chooser.crossref.org/", headers={"content-type": "text/html"}, content=CHOOSER)
    router.add(f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/html", headers={"content-type": "text/html"},
               content=DEGRUYTER_PAGE)
    router.add(f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/pdf",
               headers={"content-type": "application/pdf"}, content=PDF)
    rec = fetcher(config, client).get(parse(BOOK_DOI))
    assert rec.source["url"] == f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/pdf"
    assert f"http://www.jstor.org/stable/{JSTOR_DOI}" not in router.urls()  # the first platform was enough


def test_an_unlicensed_download_is_reported_with_the_chapters_hint(config, client, router):
    router.add(f"https://doi.org/{BOOK_DOI}", status=302,
               headers={"location": f"https://chooser.crossref.org/?doi={BOOK_DOI}"})
    router.add("https://chooser.crossref.org/", headers={"content-type": "text/html"}, content=CHOOSER)
    router.add(f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/html", headers={"content-type": "text/html"},
               content=DEGRUYTER_PAGE)
    denied = f"https://www.degruyterbrill.com/unauthorizedDownload/{BOOK_DOI}?action=Downloading+PDF&countDenial=true"
    router.add(f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/pdf", status=302, headers={"location": denied})
    router.add("https://www.degruyterbrill.com/unauthorizedDownload/9780691236247", status=202,
               headers={"content-type": "text/html"}, content=b"<html><head><title></title></head></html>")
    router.add(f"https://api.crossref.org/works/{BOOK_DOI}", json_body={"message": {
        "type": "edited-book", "title": ["The Mind of a Bee"], "ISBN": ["9780691236247"]}})
    with pytest.raises(FetchFailed) as e:
        fetcher(config, client).get(parse(BOOK_DOI))
    assert e.value.reason == "the institution has no licence for it at www.degruyterbrill.com"
    assert any(a.detail.startswith("not licensed") for a in e.value.attempts)
    assert any(f"paper chapters doi:{BOOK_DOI}" in h for h in e.value.hints)


# -- Crossref: books and chapters -----------------------------------------------------------------------


def test_an_isbn_finds_the_book_and_prefers_a_platform_with_a_whole_book_pdf(config, client, router):
    router.add("https://api.crossref.org/works", json_body={"message": {"items": [
        {"DOI": JSTOR_DOI, "type": "monograph", "title": ["The Mind of a Bee"], "ISBN": ["9780691236247", "0691236240",
         "9780691180472"], "author": [{"given": "LARS", "family": "CHITTKA"}], "issued": {"date-parts": [[2022]]}},
        {"DOI": BOOK_DOI, "type": "edited-book", "title": ["The Mind of a Bee"], "ISBN": ["9780691236247"],
         "author": [{"given": "Lars", "family": "Chittka"}], "issued": {"date-parts": [[2022]]}},
    ]}})
    paper = Paper.from_identifier(parse("9780691180472"))
    sources.crossref_isbn(client, config, paper)
    assert paper.doi == BOOK_DOI
    assert paper.authors == ["Lars Chittka"] and paper.year == 2022
    assert paper.isbn == ["9780691180472", "9780691236247"]


def test_a_chapter_takes_the_book_title_and_the_book_author(config, client, router):
    router.add(f"https://api.crossref.org/works/{JSTOR_DOI}.4", json_body={"message": {
        "type": "book-chapter", "title": ["Seeing in Strange Colors"], "container-title": ["The Mind of a Bee"],
        "page": "16-29", "relation": {"is-part-of": [{"id-type": "doi", "id": f"https://doi.org/{JSTOR_DOI}"}]}}})
    router.add(f"https://api.crossref.org/works/{JSTOR_DOI}", json_body={"message": {
        "type": "monograph", "author": [{"given": "LARS", "family": "CHITTKA"}]}})
    paper = Paper(doi=f"{JSTOR_DOI}.4", title="2 Seeing in Strange Colors", authors=["Lars Chıttka"],
                  venue="Princeton University Press eBooks")  # as OpenAlex has it
    sources.crossref(client, config, paper)
    assert (paper.title, paper.authors, paper.venue) == ("Seeing in Strange Colors", ["Lars Chittka"],
                                                         "The Mind of a Bee")
    assert paper.pub_type == "book-chapter" and paper.isbn == []


def test_a_springer_chapter_names_the_book_not_the_series(config, client, router):
    router.add("https://api.crossref.org/works/10.1007/978-3-662-48313-8_2", json_body={"message": {
        "type": "book-chapter", "title": ["Elements of Quantum Mechanics"],
        "container-title": ["The Information Retrieval Series",
                            "Introduction to Information Retrieval and Quantum Mechanics"],
        "author": [{"given": "Massimo", "family": "Melucci"}]}})
    paper = Paper(doi="10.1007/978-3-662-48313-8_2")
    sources.crossref(client, config, paper)
    assert paper.venue == "Introduction to Information Retrieval and Quantum Mechanics"


CHAPTERS = {"message": {"items": [
    {"DOI": f"{JSTOR_DOI}.4", "type": "book-chapter", "title": ["Seeing in Strange Colors"], "page": "16-29"},
    {"DOI": f"{BOOK_DOI}-001", "type": "book-chapter", "title": ["1 Introduction"], "page": "1-15"},
    {"DOI": f"{BOOK_DOI}-toc", "type": "book-chapter", "title": ["CONTENTS"], "page": "vii-viii"},
    {"DOI": f"{BOOK_DOI}-fm", "type": "book-chapter", "title": ["Frontmatter"], "page": "i-vi"},
    {"DOI": f"{BOOK_DOI}-002", "type": "other", "title": ["2 Seeing in Strange Colors"], "page": "16-29",
     "ISBN": ["9780691236247"]},  # Wiley types its chapters "other"
    {"DOI": BOOK_DOI, "type": "edited-book", "title": ["The Mind of a Bee"]},
]}}


def test_chapters_are_listed_by_platform_in_page_order(config, client, router):
    router.add("https://api.crossref.org/works", json_body=CHAPTERS)
    paper = Paper(doi=BOOK_DOI, isbn=["9780691236247"])
    found = sources.crossref_chapters(client, config, paper)
    assert [c["doi"] for c in found] == [f"{BOOK_DOI}-fm", f"{BOOK_DOI}-toc", f"{BOOK_DOI}-001", f"{BOOK_DOI}-002",
                                         f"{JSTOR_DOI}.4"]


def test_chapters_command(config, client, router, monkeypatch):
    monkeypatch.setattr(cli_mod.config_mod, "load", lambda path=None: config)
    monkeypatch.setattr(cli_mod.App, "client", property(lambda self: client))
    router.add("https://api.crossref.org/works", json_body=CHAPTERS)
    router.add(f"https://api.crossref.org/works/{BOOK_DOI}", json_body={"message": {
        "type": "edited-book", "title": ["The Mind of a Bee"], "ISBN": ["9780691236247"]}})
    out = CliRunner().invoke(cli_mod.cli, ["chapters", BOOK_DOI], catch_exceptions=False).output
    lines = out.splitlines()
    assert lines[0] == "The Mind of a Bee  (9780691236247)"
    assert "10.1515:" in lines[2] and lines[3].split()[:2] == [f"{BOOK_DOI}-fm", "i-vi"]
    assert "10.2307:" in out


# -- headings from the bookmarks -------------------------------------------------------------------


def test_bookmarks_become_headings_where_the_text_prints_them():
    pages = ["Cover", "Some text.\n1\nElements of Information\nRetrieval\nBody.\nA. Experimental setup\nMore.",
             "Body without the heading."]
    outline = [(1, "Elements of Information Retrieval", 1), (2, "Experimental setup", 1), (2, "Results", 2)]
    out = with_outline(pages, outline)
    assert out[1].split("\n") == ["Some text.", "1", "## Elements of Information Retrieval", "Body.",
                                  "### Experimental setup", "More."]
    assert out[2].split("\n") == ["### Results", "Body without the heading."]


def test_markdown_headings_replace_guessed_ones():
    text = ("# Book\n\n---\n\n<!-- page 1 -->\n\n## 1 Elements\n\nIntro\n\n1 Dj0ih0jCj1ih1j\n\n"
            "### 1.1 Introduction\n\nText\n\n<!-- page 2 -->\n\n## 2 Quantum Mechanics\n\nMore\n\nReferences\n")
    hs = sections.headings(text)
    assert [h.title for h in hs] == ["1 Elements", "1.1 Introduction", "2 Quantum Mechanics"]
    assert sections.extract(text, ["1.1"])[0].startswith("<!-- page 1 -->\n\n### 1.1 Introduction")
    assert sections.extract(text, ["2"])[0].endswith("References")


def test_pdf_outline():
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for title in ("Preface", "Chapter 1: Bees", "Colour vision"):
        doc.new_page().insert_text((72, 72), title)
    doc.set_toc([[1, "Preface", 1], [1, "Chapter 1: Bees", 2], [2, "Colour vision", 3]])
    data = doc.tobytes()
    assert pdf_outline(data) == [(1, "Preface", 0), (1, "Chapter 1: Bees", 1), (2, "Colour vision", 2)]
    assert "## Chapter 1: Bees" in pdf_to_text(data)
    doc.set_toc([[1, "Cover", 1]])
    assert pdf_outline(doc.tobytes()) == []  # too few entries to be a table of contents
