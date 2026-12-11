"""EPUB books: metadata, text as Markdown with page markers, and their images.

An EPUB is a zip: META-INF/container.xml names the package document (OPF), whose manifest lists the files and
whose spine gives the reading order of the XHTML documents. The print page numbers, where the publisher kept
them, are empty elements marked `epub:type="pagebreak"` or `role="doc-pagebreak"`; they become
`<!-- page N -->` markers, as in PDF text (there N counts pages; here it is the printed number).
"""

from __future__ import annotations

import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from .figures import image_line
from .markdown import script
from .mathml import tex_math, to_latex

MIMETYPE = b"application/epub+zip"
OPF_NS = "{http://www.idpf.org/2007/opf}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
XHTML_TYPES = ("application/xhtml+xml", "text/html")
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp",
               "image/svg+xml": "svg"}
HEAD_CHARS = 6000  # text for the download check: the front matter, where title and ISBN or DOI are printed


def is_epub(data: bytes) -> bool:
    """A zip whose first entry is the `mimetype` file saying application/epub+zip (as the format requires)."""
    return data[:2] == b"PK" and MIMETYPE in data[:120]


@dataclass
class Book:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    publisher: str | None = None
    year: int | None = None
    spine: list[str] = field(default_factory=list)  # zip paths of the XHTML documents, in reading order
    media: dict[str, str] = field(default_factory=dict)  # zip path -> media type


def _read(z: zipfile.ZipFile, path: str) -> bytes:
    return z.read(path)


def _package(z: zipfile.ZipFile) -> Book:
    container = ET.fromstring(_read(z, "META-INF/container.xml"))
    rootfile = container.find(f".//{CONTAINER_NS}rootfile")
    if rootfile is None:
        raise ValueError("EPUB without a package document")
    opf_path = rootfile.get("full-path") or ""
    opf = ET.fromstring(_read(z, opf_path))
    base = posixpath.dirname(opf_path)
    book = Book()
    meta = opf.find(f"{OPF_NS}metadata")
    if meta is not None:
        book.title = " ".join((meta.findtext(f"{DC_NS}title") or "").split()) or None
        book.authors = [" ".join((c.text or "").split()) for c in meta.findall(f"{DC_NS}creator") if c.text]
        book.identifiers = [(i.text or "").strip() for i in meta.findall(f"{DC_NS}identifier") if i.text]
        book.publisher = (meta.findtext(f"{DC_NS}publisher") or "").strip() or None
        if m := re.match(r"\d{4}", (meta.findtext(f"{DC_NS}date") or "").strip()):
            book.year = int(m.group(0))
    items = {}
    for item in opf.iter(f"{OPF_NS}item"):
        path = posixpath.normpath(posixpath.join(base, unquote(item.get("href") or "")))
        items[item.get("id")] = path
        book.media[path] = item.get("media-type") or ""
    for ref in opf.iter(f"{OPF_NS}itemref"):
        path = items.get(ref.get("idref"))
        if path and book.media.get(path) in XHTML_TYPES and ref.get("linear") != "no":
            book.spine.append(path)
    return book


def epub_info(data: bytes) -> Book:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return _package(z)


# --- XHTML to Markdown ---------------------------------------------------------------------------

BLOCKS = {"p", "div", "section", "article", "aside", "blockquote", "figure", "figcaption", "li", "dt", "dd",
          "table", "tr", "pre", "header", "footer", "nav", "ol", "ul", "dl", "caption", "hr", "body"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
SKIP = {"head", "script", "style", "title"}
VOID = {"img", "br", "hr", "meta", "link", "input", "col", "area", "source", "wbr"}
DISPLAY_CLASS_RE = re.compile(r"(?<!Inline)Equation\b|\bdisplay-?(?:math|formula)\b", re.IGNORECASE)


def _math_text(el: ET.Element) -> str:
    """LaTeX for a MathML element: the publisher's (an image's alt text or an annotation), else converted."""
    for img in el.iter("img"):
        if "$" in (alt := img.get("alt") or ""):
            return tex_math(alt)
    return to_latex(el) or ""


def _flat(el: ET.Element) -> str:
    """The text of a formula that could not be converted, without its alternative representations."""
    if el.tag in ("annotation", "annotation-xml"):
        return el.tail or ""
    return (el.text or "") + "".join(_flat(c) for c in el) + (el.tail or "")


def _is_pagebreak(a: dict[str, str]) -> bool:
    return "pagebreak" in a.get("epub:type", "") or a.get("role") == "doc-pagebreak"


def _page_label(a: dict[str, str]) -> str | None:
    label = a.get("aria-label") or a.get("title") or ""
    if not label:
        m = re.search(r"(?:page|pg|p)[_-]?(\d+)$", a.get("id", ""), re.IGNORECASE)
        label = m.group(1) if m else ""
    label = re.sub(r"^(?:page|p\.)\s*", "", label.strip(), flags=re.IGNORECASE)
    return label if label.isdigit() else None  # roman numbers in the front matter get no marker


class _Converter(HTMLParser):
    """One XHTML document to Markdown lines; images are collected through `image`."""

    def __init__(self, image):
        super().__init__(convert_charrefs=True)
        self.image = image  # (src, alt) -> name of the stored figure file, or None
        self.blocks: list[str] = []
        self.buf: list[str] = []
        self.skip = 0
        self.heading = 0
        self.prefix = ""  # list bullet or quote mark of the current block
        self.lists: list[str] = []  # "ul" / "ol" with counters
        self.counters: list[int] = []
        self.quote = 0
        self.scripts: list[tuple[str, int]] = []  # open <sup>/<sub>: (kind, buffer position)
        self.pre = 0
        self.classes: list[str] = []  # class attributes of the open elements
        self.math: ET.TreeBuilder | None = None  # a <math> element being read
        self.math_depth = 0
        self.math_display = False

    def _flush(self) -> None:
        text = "".join(self.buf)
        self.buf = []
        if not self.pre:
            text = " ".join(text.split())
            text = re.sub(r"(?<=\$) (?=[.,;:!?)\]])|(?<=[(\[]) (?=\$)", "", text)  # "$x$ ." -> "$x$."
        if not text.strip():
            return
        if self.heading:
            text = "#" * min(self.heading + 1, 6) + " " + text  # the book title is the record's own heading
        elif self.prefix:
            text = self.prefix + text
        if self.quote:
            text = "\n".join("> " + line for line in text.split("\n"))
        self.blocks.append(text)

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if self.math is not None or (tag == "math" and not self.skip):
            if self.math is None:
                self.math = ET.TreeBuilder()
                self.math_display = a.get("display") == "block" or any(DISPLAY_CLASS_RE.search(c)
                                                                        for c in self.classes)
            self.math.start(tag, a)
            self.math_depth += 1
            return
        if tag not in VOID:
            self.classes.append(a.get("class", ""))
        if self.skip or tag in SKIP:
            self.skip += tag in SKIP
            return
        if _is_pagebreak(a):
            if label := _page_label(a):
                self._flush()
                self.blocks.append(f"<!-- page {label} -->")
            return
        if tag in HEADINGS:
            self._flush()
            self.heading = HEADINGS[tag]
        elif tag in ("ul", "ol"):
            self._flush()
            self.lists.append(tag)
            self.counters.append(0)
        elif tag == "li":
            self._flush()
            if self.lists and self.lists[-1] == "ol":
                self.counters[-1] += 1
                self.prefix = "  " * (len(self.lists) - 1) + f"{self.counters[-1]}. "
            else:
                self.prefix = "  " * max(len(self.lists) - 1, 0) + "- "
        elif tag == "blockquote":
            self._flush()
            self.quote += 1
        elif tag == "pre":
            self._flush()
            self.pre += 1
        elif tag == "br":
            self.buf.append("\n" if self.pre else " ")
        elif tag in ("td", "th"):
            self.buf.append(" | " if self.buf else "| ")
        elif tag in BLOCKS:
            self._flush()
        elif tag in ("sup", "sub"):
            self.scripts.append((tag, len(self.buf)))
        elif tag in ("img", "image"):
            src = a.get("src") or a.get("xlink:href") or a.get("href") or ""
            if name := self.image(src, a.get("alt", "")):
                # In the line: images inside a sentence are often formulas. A figure's image is its own block.
                self.buf.append(" " + image_line(a.get("alt") or name, name) + " ")

    def handle_endtag(self, tag):
        if self.math is not None:
            self.math.end(tag)
            self.math_depth -= 1
            if self.math_depth == 0:
                self._formula(self.math.close())
                self.math = None
            return
        if tag not in VOID and self.classes:
            self.classes.pop()
        if self.skip:
            self.skip -= tag in SKIP
            return
        if tag in HEADINGS:
            self._flush()
            self.heading = 0
        elif tag in ("ul", "ol"):
            self._flush()
            if self.lists:
                self.lists.pop()
                self.counters.pop()
            self.prefix = ""
        elif tag == "li":
            self._flush()
            self.prefix = ""
        elif tag == "blockquote":
            self._flush()
            self.quote = max(0, self.quote - 1)
        elif tag == "pre":
            self._flush()
            self.pre = max(0, self.pre - 1)
        elif tag == "tr":
            self.buf.append(" |")
            self._flush()
        elif tag in ("sup", "sub") and self.scripts:
            kind, start = self.scripts.pop()
            inner = "".join(self.buf[start:]).strip()
            del self.buf[start:]
            if inner:
                self.buf.append(script("^" if kind == "sup" else "_", inner))
        elif tag in BLOCKS:
            self._flush()

    def handle_data(self, data):
        if self.math is not None:
            self.math.data(data)
        elif not self.skip:
            self.buf.append(data)

    def _formula(self, el: ET.Element) -> None:
        tex = _math_text(el)
        if not tex:
            self.buf.append(" ".join(_flat(el).split()))
        elif self.math_display:
            self._flush()
            self.blocks.append(f"$${tex}$$")
        else:
            self.buf.append(f" ${tex}$ ")

    def close(self):
        super().close()
        self._flush()


def epub_to_text(data: bytes) -> tuple[str, dict, dict[str, bytes]]:
    """Markdown of the whole book in reading order, metadata for the record, and image files by name."""
    figures: dict[str, bytes] = {}
    names: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        book = _package(z)
        parts = []
        for doc in book.spine:

            def image(src: str, alt: str, doc=doc) -> str | None:
                if not src or urlsplit(src).scheme:
                    return None
                path = posixpath.normpath(posixpath.join(posixpath.dirname(doc), unquote(src.split("#")[0])))
                if path in names:
                    return names[path]
                ext = IMAGE_TYPES.get(book.media.get(path, ""))
                if not ext:
                    return None
                try:
                    content = z.read(path)
                except KeyError:
                    return None
                name = f"image-{len(names) + 1}.{ext}"
                names[path] = name
                figures[name] = content
                return name

            conv = _Converter(image)
            try:
                conv.feed(z.read(doc).decode("utf-8", "replace"))
            except KeyError:
                continue
            conv.close()
            if conv.blocks:
                parts.append("\n\n".join(conv.blocks))
    meta = {"title": book.title, "authors": book.authors, "year": book.year, "publisher": book.publisher}
    return "\n\n".join(parts), {k: v for k, v in meta.items() if v}, figures


def head_text(data: bytes) -> str:
    """Title and identifiers from the package, then the opening text: what the download check compares."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            book = _package(z)
            out = [book.title or "", " ".join(book.identifiers)]
            size = 0
            for doc in book.spine:
                conv = _Converter(lambda src, alt: None)
                conv.feed(z.read(doc).decode("utf-8", "replace"))
                conv.close()
                text = "\n".join(conv.blocks)
                out.append(text)
                size += len(text)
                if size > HEAD_CHARS:
                    break
    except (zipfile.BadZipFile, KeyError, ET.ParseError, ValueError):
        return ""
    return "\n".join(out)
