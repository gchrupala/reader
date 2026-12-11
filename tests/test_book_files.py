"""Whole books: EPUBs, and a book joined from its chapters; JSTOR's cover pages and footers."""

import io
import zipfile

import pypdfium2 as pdfium
import pytest
from conftest import make_pdf

from paperreader.epub import epub_to_text, head_text, is_epub
from paperreader.extract import _clean, is_jstor_cover, join_pdfs, pdf_pages
from paperreader.fetch import Fetcher, FetchFailed
from paperreader.html import parse_page
from paperreader.identifiers import parse
from paperreader.library import Library

SPRINGER_BOOK = "10.1007/978-3-030-14596-5"
BOOK_DOI = "10.1515/9780691236247"
JSTOR_DOI = "10.2307/j.ctv25c4zkg"
JSTOR_COVER = ["Princeton University Press", "Chapter Title: {title}", "Book Title: The Mind of a Bee",
               "Stable URL: https://www.jstor.org/stable/{suffix}",
               "JSTOR is a not-for-profit service that helps scholars",
               "This content downloaded from 192.0.2.1 on Fri, 11 Dec 2026 20:13:42 UTC",
               "All use subject to https://about.jstor.org/terms"]
FOOTER = ["This content downloaded from 192.0.2.1 on Fri, 11 Dec 2026 20:13:42 UTC",
          "All use subject to https://about.jstor.org/terms"]


def fetcher(config, client, log=lambda s: None):
    return Fetcher(config, client, Library(config.library_dir), log=log)


def pdf_of_pages(pages: list[list[str]]) -> bytes:
    """A PDF with one page per list of lines."""
    out = pdfium.PdfDocument.new()
    for lines in pages:
        src = pdfium.PdfDocument(make_pdf(lines))
        out.import_pages(src)
        src.close()
    buf = io.BytesIO()
    out.save(buf)
    out.close()
    return buf.getvalue()


def jstor_chapter(title: str, suffix: str, body: str) -> bytes:
    cover = [line.format(title=title, suffix=suffix) for line in JSTOR_COVER]
    return pdf_of_pages([cover, [title, body, *FOOTER]])


def make_epub(title="Deep Learning for NLP and Speech Recognition", isbn="978-3-030-14596-5") -> bytes:
    container = ('<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                 'version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" '
                 'media-type="application/oebps-package+xml"/></rootfiles></container>')
    opf = f"""<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:title>{title}</dc:title><dc:creator>Uday Kamath</dc:creator><dc:creator>John Liu</dc:creator>
  <dc:identifier>urn:isbn:{isbn}</dc:identifier><dc:publisher>Springer</dc:publisher><dc:date>2019-06-10</dc:date>
 </metadata>
 <manifest>
  <item id="c1" href="html/ch1.xhtml" media-type="application/xhtml+xml"/>
  <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
  <item id="c2" href="html/ch2.xhtml" media-type="application/xhtml+xml"/>
  <item id="f1" href="images/fig1.png" media-type="image/png"/>
  <item id="e1" href="images/eq1.gif" media-type="image/gif"/>
 </manifest>
 <spine><itemref idref="c1"/><itemref idref="nav" linear="no"/><itemref idref="c2"/></spine>
</package>"""
    ch1 = """<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head>
<title>Ch 1</title><style>p {}</style></head><body>
<h1>1. Introduction</h1><span epub:type="pagebreak" id="page_1" title="1"/>
<p>Deep learning is a set of methods.</p>
<h2>1.1 Machine Learning</h2>
<p>An arbitrary set <span class="InlineEquation"><math xmlns="http://www.w3.org/1998/Math/MathML"><semantics>
<mi>X</mi><annotation-xml encoding="application/xhtml+xml"><span xmlns="http://www.w3.org/1999/xhtml">
<img alt="$$\\mathcal {X}$$" src="../images/eq1.gif"/></span></annotation-xml></semantics></math></span>.
Water is H<sub>2</sub>O.</p>
<div class="Equation NumberedEquation"><math xmlns="http://www.w3.org/1998/Math/MathML"><mi>y</mi><mo>=</mo>
<msup><mi>x</mi><mn>2</mn></msup></math></div>
<span role="doc-pagebreak" aria-label="2"/>
<figure><img src="../images/fig1.png" alt="Figure 1.1"/><figcaption>Fig. 1.1 The process</figcaption></figure>
<ul><li>one</li><li>two</li></ul>
</body></html>"""
    ch2 = """<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>2. Machine Learning</h1>
<span epub:type="pagebreak" title="xii"/><p>Second chapter.</p></body></html>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/html/ch1.xhtml", ch1)
        z.writestr("OEBPS/html/ch2.xhtml", ch2)
        z.writestr("OEBPS/nav.xhtml", "<html><body><nav><ol><li>Contents</li></ol></nav></body></html>")
        z.writestr("OEBPS/images/fig1.png", b"\x89PNG fig")
        z.writestr("OEBPS/images/eq1.gif", b"GIF89a eq")
    return buf.getvalue()


# -- JSTOR -------------------------------------------------------------------------------------------


def test_jstor_footer_is_removed_even_when_glued_to_a_word():
    text = ("brood from brighter to darker areas. Then he passed the light through vari"
            "This content downloaded from 154.59.124.143 on Fri, 11 Dec 2026 20:13:42 UTC\n"
            "All use subject to https://about.jstor.org/terms\nous filters")
    assert _clean(text) == "brood from brighter to darker areas. Then he passed the light through vari\nous filters"


def test_jstor_cover_page_is_omitted():
    pages = pdf_pages(jstor_chapter("Seeing in Strange Colors", "j.ctv25c4zkg.4", "Bees see ultraviolet."))
    assert pages[0] == "(JSTOR cover page omitted)"
    assert pages[1] == "Seeing in Strange Colors\nBees see ultraviolet."
    assert is_jstor_cover(_clean("\n".join(JSTOR_COVER)))


# -- EPUB --------------------------------------------------------------------------------------------


def test_epub_text_has_headings_page_markers_formulas_and_images():
    data = make_epub()
    assert is_epub(data) and not is_epub(make_pdf(["x"]))
    text, meta, files = epub_to_text(data)
    assert meta == {"title": "Deep Learning for NLP and Speech Recognition", "authors": ["Uday Kamath", "John Liu"],
                    "year": 2019, "publisher": "Springer"}
    blocks = text.split("\n\n")
    assert blocks[:3] == ["## 1. Introduction", "<!-- page 1 -->", "Deep learning is a set of methods."]
    assert "### 1.1 Machine Learning" in blocks
    # The publisher's LaTeX for a formula (its image is not kept), a converted displayed formula, scripts.
    assert r"An arbitrary set $\mathcal {X}$. Water is H_2O." in blocks
    assert "$$y = x^{2}$$" in blocks
    assert "<!-- page 2 -->" in blocks and "<!-- page xii -->" not in text  # only Arabic page numbers
    assert "![Figure 1.1](@@figures@@/image-1.png)" in blocks and "Fig. 1.1 The process" in blocks
    assert files == {"image-1.png": b"\x89PNG fig"}
    assert "- one" in blocks and "- two" in blocks
    assert "Contents" not in text  # not in the reading order (linear="no")
    assert blocks[-2:] == ["## 2. Machine Learning", "Second chapter."]


def test_epub_head_text_gives_title_and_isbn():
    head = head_text(make_epub())
    assert head.startswith("Deep Learning for NLP and Speech Recognition\nurn:isbn:978-3-030-14596-5")
    assert "Deep learning is a set of methods." in head


def test_book_pages_link_their_epub():
    springer = (f'<a class="c-pdf-download" href="/download/epub/{SPRINGER_BOOK}.epub">Download book EPUB</a>'
                f'<a href="/content/pdf/{SPRINGER_BOOK}.pdf">Download book PDF</a>')
    page = parse_page(springer, f"https://link.springer.com/book/{SPRINGER_BOOK}")
    assert page.epub_links == [f"https://link.springer.com/download/epub/{SPRINGER_BOOK}.epub"]
    degruyter = f'<a href="/document/doi/{BOOK_DOI}/epub?licenseType=restricted&amp;x=1">Download eBook (EPUB)</a>'
    page = parse_page(degruyter, f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/html")
    assert page.epub_links == [f"https://www.degruyterbrill.com/document/doi/{BOOK_DOI}/epub?licenseType=restricted&x=1"]


def springer_book(router):
    router.add(f"https://api.crossref.org/works/{SPRINGER_BOOK}", json_body={"message": {
        "type": "book", "title": ["Deep Learning for NLP and Speech Recognition"], "ISBN": ["9783030145965"],
        "author": [{"given": "Uday", "family": "Kamath"}], "issued": {"date-parts": [[2019]]}}})


def test_a_springer_book_comes_as_epub_first(config, client, router):
    springer_book(router)
    router.add(f"https://link.springer.com/download/epub/{SPRINGER_BOOK}.epub",
               headers={"content-type": "application/epub+zip"}, content=make_epub())
    rec = fetcher(config, client).get(parse(SPRINGER_BOOK))
    assert rec.source["url"] == f"https://link.springer.com/download/epub/{SPRINGER_BOOK}.epub"
    assert rec.files["epub"].read_bytes()[:2] == b"PK" and "pdf" not in rec.files
    text = rec.text_path.read_text()
    assert text.startswith("# Deep Learning for NLP and Speech Recognition") and "## 1. Introduction" in text
    assert (rec.files["figures"] / "image-1.png").exists()
    assert f"https://link.springer.com/content/pdf/{SPRINGER_BOOK}.pdf" not in router.urls()
    # Rebuilding reads the stored EPUB again.
    assert fetcher(config, client).rebuild(rec).text_path.read_text() == text


def test_without_the_epub_the_book_pdf_is_taken(config, client, router):
    springer_book(router)
    router.add(f"https://link.springer.com/download/epub/{SPRINGER_BOOK}.epub", headers={"content-type": "text/html"},
               content=b"<html><head><title>Deep Learning for NLP</title></head><body>Buy</body></html>")
    router.add(f"https://link.springer.com/content/pdf/{SPRINGER_BOOK}.pdf",
               headers={"content-type": "application/pdf"},
               content=make_pdf(["Deep Learning for NLP and Speech Recognition"]))
    rec = fetcher(config, client).get(parse(SPRINGER_BOOK))
    assert "pdf" in rec.files and rec.source["url"].endswith(".pdf")


def test_an_article_gets_no_epub_attempt(config, client, router):
    router.add("https://api.crossref.org/works/10.1007/s10994-020-05000-1", json_body={"message": {
        "type": "journal-article", "title": ["An article"]}})
    router.add("https://link.springer.com/content/pdf/10.1007/s10994-020-05000-1.pdf",
               headers={"content-type": "application/pdf"}, content=make_pdf(["An article"]))
    fetcher(config, client).get(parse("10.1007/s10994-020-05000-1"))
    assert not any("epub" in u for u in router.urls())


# -- a book joined from its chapters ------------------------------------------------------------------


def chapters_of_the_bee(router):
    router.add(f"https://api.crossref.org/works/{BOOK_DOI}", json_body={"message": {
        "type": "monograph", "title": ["The Mind of a Bee"], "ISBN": ["9780691236247"],
        "author": [{"given": "Lars", "family": "Chittka"}], "issued": {"date-parts": [[2022]]}}})
    router.add("https://api.crossref.org/works", json_body={"message": {"items": [
        {"DOI": f"{BOOK_DOI}-fm", "type": "book-chapter", "title": ["Frontmatter"], "page": "i-vi"},
        {"DOI": f"{BOOK_DOI}-001", "type": "book-chapter", "title": ["1 Introduction"], "page": "1-15"},
        {"DOI": f"{JSTOR_DOI}.3", "type": "book-chapter", "title": ["Introduction"], "page": "1-15"},
        {"DOI": f"{JSTOR_DOI}.4", "type": "book-chapter", "title": ["Seeing in Strange Colors"], "page": "16-29"},
    ]}})
    for n, title in ((3, "Introduction"), (4, "Seeing in Strange Colors")):
        router.add(f"https://api.crossref.org/works/{JSTOR_DOI}.{n}", json_body={"message": {
            "type": "book-chapter", "title": [title], "container-title": ["The Mind of a Bee"]}})


def test_a_book_is_joined_from_the_chapters_of_the_platform_that_gives_them(config, client, router):
    chapters_of_the_bee(router)
    for n, title, body in ((3, "Introduction", "Alien minds are all around you."),
                           (4, "Seeing in Strange Colors", "Bees see ultraviolet.")):
        router.add(f"https://www.jstor.org/stable/pdf/j.ctv25c4zkg.{n}.pdf",
                   headers={"content-type": "application/pdf"},
                   content=jstor_chapter(title, f"j.ctv25c4zkg.{n}", body))
    logged = []
    rec = fetcher(config, client, log=logged.append).get_book(parse(BOOK_DOI))

    # De Gruyter gave not even its first real chapter (its free front matter was not tried), so JSTOR's chapters.
    assert f"https://doi.org/{BOOK_DOI}-001" in router.urls() and f"https://doi.org/{BOOK_DOI}-fm" not in router.urls()
    assert rec.key == "chittka2022-mind-bee" and rec.source["source"] == "chapters"
    assert [(c["doi"], c["title"], c["page"]) for c in rec.source["chapters"]] == [
        (f"{JSTOR_DOI}.3", "Introduction", 0), (f"{JSTOR_DOI}.4", "Seeing in Strange Colors", 1)]
    assert len(pdfium.PdfDocument(rec.files["pdf"].read_bytes())) == 2  # the cover pages are left out
    text = rec.text_path.read_text()
    assert "## Introduction\nAlien minds are all around you." in text
    assert "## Seeing in Strange Colors\nBees see ultraviolet." in text
    assert "JSTOR" not in text.split("---", 1)[1] and "192.0.2.1" not in text
    # Each chapter is in the library too, and the headings survive a rebuild.
    lib = Library(config.library_dir)
    assert {c["key"] for c in rec.source["chapters"]} <= {r.key for r in lib.all()}
    assert "## Seeing in Strange Colors" in fetcher(config, client).rebuild(rec).text_path.read_text()
    assert any(line.startswith("joined 2 chapters") for line in logged)
    # Asked again, the book comes from the library.
    n = len(router.requests)
    assert fetcher(config, client).get_book(parse(BOOK_DOI)).key == rec.key
    assert len(router.requests) == n


def test_a_run_cut_short_says_how_far_it_got(config, client, router):
    chapters_of_the_bee(router)
    router.add("https://www.jstor.org/stable/pdf/j.ctv25c4zkg.3.pdf", headers={"content-type": "application/pdf"},
               content=jstor_chapter("Introduction", "j.ctv25c4zkg.3", "Alien minds."))
    with pytest.raises(FetchFailed) as e:
        fetcher(config, client).get_book(parse(BOOK_DOI))
    assert e.value.reason.startswith(f"1 of 2 chapters from 10.2307; chapter {JSTOR_DOI}.4: ")
    assert "run the same command later" in e.value.hints[0]
    assert e.value.paper.doi == BOOK_DOI


def test_joining_keeps_page_offsets():
    a = pdf_of_pages([["Chapter A"], ["more A"]])
    b = pdf_of_pages([["Chapter B"]])
    data, outline = join_pdfs([("A", a), ("B", b)])
    assert outline == [(1, "A", 0), (1, "B", 2)] and len(pdfium.PdfDocument(data)) == 3


def test_chapters_skip_plain_http_where_an_earlier_chapter_was_refused(config, client, router):
    """JSTOR shows scripts a bot check and gives the chapters through the proxy: after the first chapter,
    the plain HTTP requests to JSTOR (and to doi.org for its DOIs) are not made again."""
    import httpx

    from paperreader.http import Response

    chapters = {f"j.ctv25c4zkg.{n}": jstor_chapter(t, f"j.ctv25c4zkg.{n}", "Text.")
                for n, t in ((3, "Introduction"), (4, "Seeing in Strange Colors"))}

    class FakeBrowser:
        wait = None

        def fetch(self, url, human_wait=0.0, may_ask=None):
            suffix = next((s for s in chapters if f"/{s}.pdf" in url), None)
            if url.startswith("https://proxy.example.edu/") and suffix:
                return Response(url, 200, httpx.Headers({"content-type": "application/pdf"}), chapters[suffix])
            return Response(url, 404, httpx.Headers({"content-type": "text/html"}), b"")

        def close(self):
            pass

    config.browser_enabled = True
    config.proxy = "https://proxy.example.edu/login?url={url}"
    chapters_of_the_bee(router)
    check = (403, {"content-type": "text/html"}, b"<html><head><title>Just a moment...</title></head></html>")
    for suffix in chapters:
        router.add(f"https://www.jstor.org/stable/pdf/{suffix}.pdf", check)
        router.add(f"https://doi.org/10.2307/{suffix}", check)
    f = fetcher(config, client)
    f._browser = FakeBrowser()
    rec = f.get_book(parse(BOOK_DOI))
    assert len(rec.source["chapters"]) == 2
    plain = [u for u in router.urls() if u.startswith(("https://www.jstor.org/", "https://doi.org/10.2307/"))]
    assert plain == ["https://www.jstor.org/stable/pdf/j.ctv25c4zkg.3.pdf?acceptTC=true",
                     "https://doi.org/10.2307/j.ctv25c4zkg.3"]
    assert f._refused_plain is None  # only while a book's chapters are fetched
