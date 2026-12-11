"""Turn PDFs and JATS XML into plain text an agent (or a person) can read."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

from .figures import FigureSpec, caption_label, label_of, marker
from .markdown import script, span
from .markdown import table as markdown_table
from .mathml import tex_math, to_latex

XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


def is_pdf(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


# Publisher watermarks on every page, e.g. "Downloaded from http://royalsocietypublishing.org/... " / "by guest"
# (Royal Society), "Downloaded from https://academic.oup.com/... by guest on 4 March 2024" (OUP), or IEEE's
# "Authorized licensed use limited to: <institution>. Downloaded on ... from IEEE Xplore. Restrictions apply."
WATERMARK_RE = re.compile(r"^(?:Downloaded from https?://\S+.*\n(?:(?:by guest|on \d).*\n)*"
                          r"|Authorized licensed use limited to: .*Restrictions apply\.[ \t]*\n)", re.MULTILINE)
# pdfium puts a superscript on a line of its own: "p = 3.2e" / "−6" / ", d = 0.4", or "× 10" / "−6".
EXPONENT_RE = re.compile(r"(\d(?:e|\s?[×x·]\s?10))\n([−–-]?\d{1,3})(?:\n(?=[,;:.)\]]))?")
HAL_COVER_MARKS = ("HAL is a multi-disciplinary open access archive", "L’archive ouverte pluridisciplinaire HAL")
# JSTOR's footer on every page names the downloading IP address and time. pdfium often glues it to the last
# word of the page ("variThis content downloaded from ..."), so it is matched anywhere in a line.
JSTOR_FOOTER_RE = re.compile(r"This content downloaded from \S+ on [^\n]*?UTC\s*All use subject to "
                             r"https?://about\.jstor\.org/terms[ \t]*")
JSTOR_COVER_MARKS = ("JSTOR is a not-for-profit service", "Stable URL: https://www.jstor.org/stable/")


def _join_exponent(m: re.Match) -> str:
    base, exponent = m.group(1), m.group(2)
    return f"{base}{exponent}" if base.endswith("e") else base + script("^", exponent)


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # pdfium marks hyphens it knows to be soft (line-break hyphenation) with U+FFFE.
    text = re.sub("\ufffe\n?", "", text)
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = WATERMARK_RE.sub("", text + "\n")
    text = JSTOR_FOOTER_RE.sub("", text)
    text = EXPONENT_RE.sub(_join_exponent, text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def is_jstor_cover(text: str) -> bool:
    """JSTOR puts a cover page (title, stable URL, terms of use) in front of every article and chapter."""
    return all(m in text for m in JSTOR_COVER_MARKS)


def _is_hal_cover(text: str) -> bool:
    """HAL puts a cover page with its bilingual disclaimer in front of every deposited PDF."""
    return text.startswith("HAL Id:") or any(m in text for m in HAL_COVER_MARKS)


def pdf_info(data: bytes) -> dict:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        meta = doc.get_metadata_dict()
        return {"pages": len(doc), "title": (meta.get("Title") or "").strip() or None}
    finally:
        doc.close()


def pdf_pages(data: bytes) -> list[str]:
    """The cleaned text of each page."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    pages = []
    try:
        for i in range(len(doc)):
            page = doc[i]
            textpage = page.get_textpage()
            text = _clean(textpage.get_text_range())
            if i == 0 and len(doc) > 1 and _is_hal_cover(text):
                text = "(HAL cover page omitted)"
            elif i == 0 and len(doc) > 1 and is_jstor_cover(text):
                text = "(JSTOR cover page omitted)"
            pages.append(text)
            textpage.close()
            page.close()
    finally:
        doc.close()
    return pages


def pdf_to_text(data: bytes, pages: list[str] | None = None,
                outline: list[tuple[int, str, int]] | None = None) -> str:
    """Text of every page, with `<!-- page N -->` markers so passages can be cited by page.

    When the PDF has a bookmark outline (books do), its entries become Markdown headings; `outline` gives
    them instead (a book joined from its chapters).
    """
    pages = pdf_pages(data) if pages is None else pages
    if outline := pdf_outline(data) if outline is None else outline:
        pages = with_outline(pages, outline)
    return "\n\n".join(f"<!-- page {i} -->\n\n{text}" for i, text in enumerate(pages, 1))


def join_pdfs(parts: list[tuple[str, bytes]]) -> tuple[bytes, list[tuple[int, str, int]]]:
    """One PDF from a book's chapters, in order, without the cover page a platform puts in front of each
    (JSTOR, HAL). Returns it with an outline: (1, chapter title, index of its first page)."""
    import pypdfium2 as pdfium

    out = pdfium.PdfDocument.new()
    outline = []
    try:
        for title, data in parts:
            src = pdfium.PdfDocument(data)
            try:
                n = len(src)
                page = src[0]
                textpage = page.get_textpage()
                first = _clean(textpage.get_text_range())
                textpage.close()
                page.close()
                skip = 1 if n > 1 and (is_jstor_cover(first) or _is_hal_cover(first)) else 0
                outline.append((1, title, len(out)))
                out.import_pages(src, pages=list(range(skip, n)))
            finally:
                src.close()
        buf = io.BytesIO()
        out.save(buf)
    finally:
        out.close()
    return buf.getvalue(), outline


def with_bookmarks(data: bytes, outline: list[tuple[int, str, int]]) -> bytes:
    """The PDF with these bookmarks, for other readers of the file. Needs PyMuPDF (the figures extra);
    without it the PDF is returned as it is (pdfium cannot write bookmarks)."""
    try:
        import pymupdf
    except ImportError:
        return data
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        doc.set_toc([[level, title, index + 1] for level, title, index in outline])
        return doc.tobytes(garbage=1, deflate=True)
    finally:
        doc.close()


MIN_OUTLINE = 3  # entries; fewer is a cover or title bookmark, not a table of contents
PAGE_BOOKMARK_RE = re.compile(r"(?:page|p\.)\s*\d+", re.IGNORECASE)


def pdf_outline(data: bytes) -> list[tuple[int, str, int]]:
    """The PDF's bookmarks: (level from 1, title, page index from 0), in order. Empty if there are too few."""
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        return []
    out = []
    try:
        n = len(doc)
        for b in doc.get_toc(max_depth=6):
            title = " ".join((b.get_title() or "").split())
            dest = b.get_dest()
            index = dest.get_index() if dest is not None else None
            if title and index is not None and 0 <= index < n and not PAGE_BOOKMARK_RE.fullmatch(title):
                out.append((b.level + 1, title, index))
    except Exception:  # a broken outline: fall back to guessed headings
        return []
    finally:
        doc.close()
    return out if len(out) >= MIN_OUTLINE else []


# Numbering in front of a heading, in the outline or in the text: "2.1", "II-A", "B.", "A" (appendix),
# "Chapter 3:", ". ", "1 | ".
NUMBERING_RE = re.compile(r"^(?:\d+(?:\.\d+)*\.?|[IVXLC]+(?:-[A-Z])?\.?(?=\s)|[A-Z]\.?(?=\s)|(?i:chapter)\s+\d+:?"
                          r"|[.|·:\u200b])\s*")


def _bare(s: str) -> str:
    """Letters and digits of a heading without its numbering, in lower case."""
    s = s.strip()
    while (m := NUMBERING_RE.match(s)) and m.end():
        s = s[m.end():]
    return re.sub(r"\W+", "", s).casefold()


def with_outline(pages: list[str], outline: list[tuple[int, str, int]]) -> list[str]:
    """Put each bookmark into its page as a Markdown heading: in place of the line that prints its title,
    numbered or not, else at the top of the page."""
    pages = list(pages)
    for level, title, index in reversed(outline):  # in reverse, so a page's headings keep their order on top
        lines = pages[index].split("\n")
        heading = "#" * min(level + 1, 6) + " " + title
        wanted = _bare(title)
        hit, span = None, 1
        for k, line in enumerate(lines):
            bare = _bare(line)
            if not (wanted and bare and wanted.startswith(bare)):
                continue
            if bare == wanted:
                hit = k
                break
            if k + 1 < len(lines) and _bare(line + " " + lines[k + 1]) == wanted:  # a title on two lines
                hit, span = k, 2
                break
        if hit is not None:
            lines[hit:hit + span] = [heading]
        else:
            lines.insert(0, heading)
        pages[index] = "\n".join(lines)
    return pages


# --- JATS XML (PubMed Central, many OA publishers) --------------------------------------------


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _inline(el: ET.Element, scripts: bool = True, skip: tuple[str, ...] = ()) -> str:
    """Text of an element. Superscripts and subscripts are marked (10^{-4}, K_δ) unless `scripts` is false.

    Children named in `skip` are left out (a paragraph's lists and display formulas follow it as blocks).
    """
    out = [el.text or ""]
    for child in el:
        name = _local(child.tag)
        if name in ("fig", "table-wrap", "fn", "supplementary-material") or name in skip:
            out.append(" ")  # rendered as blocks elsewhere; keeps the words around it apart
        elif name in ("math", "inline-formula", "disp-formula"):
            out.append(_formula(child, display=False))
        elif name in ("sup", "sub") and scripts:
            if text := _squash(_inline(child)):
                out.append(script("^" if name == "sup" else "_", text))
        else:
            out.append(_inline(child, scripts))
        out.append(child.tail or "")
    return "".join(out)


def _squash(s: str) -> str:
    return " ".join(s.split())


def _caption(el: ET.Element, kind: str) -> str:
    label = _squash("".join(t.text or "" for t in el if _local(t.tag) == "label"))
    caption = next((c for c in el if _local(c.tag) == "caption"), None)
    text = _squash(" ".join(_inline(p) for p in caption)) if caption is not None else ""
    return f"**{label or kind}.** {text}".strip()


def _table(el: ET.Element) -> str:
    head = {id(tr) for part in el.iter() if _local(part.tag) == "thead" for tr in part.iter() if _local(tr.tag) == "tr"}
    rows = [[(_squash(_inline(c)), span(c.get("rowspan")), span(c.get("colspan")))
             for c in tr if _local(c.tag) in ("td", "th")]
            for tr in el.iter() if _local(tr.tag) == "tr"]
    return markdown_table(rows, len(head) or None)


def _figure(el: ET.Element, kind: str, out: list[str], figs: list[FigureSpec]) -> None:
    """Caption, table, and a marker where the image goes."""
    out.append(_caption(el, kind.capitalize()))
    if kind == "table" and (table := next((t for t in el.iter() if _local(t.tag) == "table"), None)) is not None:
        out.append(_table(table))
    label = _squash("".join(t.text or "" for t in el if _local(t.tag) == "label"))
    lab = caption_label(label) or ((kind, label) if re.fullmatch(r"S?\d+", label) else None)
    if lab is None:
        lab = (kind, str(1 + sum(f.kind == kind for f in figs)))
    caption = next((c for c in el if _local(c.tag) == "caption"), None)
    text = _squash(" ".join(_inline(p) for p in caption)) if caption is not None else ""
    sources = [g.get(XLINK_HREF) for g in el.iter() if _local(g.tag) == "graphic" and g.get(XLINK_HREF)]
    figs.append(FigureSpec(kind, label_of(*lab), text, sources, el.get("id")))
    out.append(marker(len(figs) - 1))


def _blocks(el: ET.Element, level: int, out: list[str], figs: list[FigureSpec]) -> None:
    for child in el:
        name = _local(child.tag)
        if name == "sec":
            title = next((t for t in child if _local(t.tag) == "title"), None)
            if title is not None:
                out.append("#" * min(level, 6) + " " + _squash(_inline(title)))
            _blocks(child, level + 1, out, figs)
        elif name in ("title", "label"):
            continue
        elif name == "p":
            out.append(_squash(_inline(child, skip=NESTED_BLOCKS)))
            _blocks_nested(child, level, out, figs)
        elif name == "fig":
            _figure(child, "figure", out, figs)
        elif name == "table-wrap":
            _figure(child, "table", out, figs)
        elif name == "list":
            items = [i for i in child if _local(i.tag) == "list-item"]
            out.append("\n".join("- " + _squash(_inline(i)) for i in items))
        elif name == "disp-formula":
            out.append(_formula(child, display=True))
        else:
            _blocks(child, level, out, figs)


def _formula(el: ET.Element, display: bool) -> str:
    """A formula as LaTeX: the publisher's <tex-math>, or its MathML converted; its number after it.

    Only when neither works is it flattened to text, without `$`: that tells the reader that its
    fractions, exponents and subscripts are lost.
    """
    label = _squash("".join(t.text or "" for t in el if _local(t.tag) == "label"))
    tex = next((tex_math("".join(t.itertext())) for t in el.iter() if _local(t.tag) == "tex-math"), None)
    if not tex and (math := next((t for t in el.iter() if _local(t.tag) == "math"), None)) is not None:
        tex = to_latex(math)
    if tex:
        text = f"$${tex}$$" if display else f"${tex}$"
    else:
        parts = [" ".join(c.itertext()) + " " + (c.tail or "") for c in el if _local(c.tag) != "label"]
        text = _squash(" ".join([el.text or "", *parts]))
    return f"{text} {label}" if label else text


NESTED_BLOCKS = ("fig", "table-wrap", "list", "disp-formula")


def _blocks_nested(p: ET.Element, level: int, out: list[str], figs: list[FigureSpec]) -> None:
    """Figures, tables, lists and display formulas are often nested inside paragraphs."""
    for child in p:
        if _local(child.tag) in NESTED_BLOCKS:
            _blocks(_wrap(child), level, out, figs)


def _wrap(el: ET.Element) -> ET.Element:
    w = ET.Element("wrap")
    w.append(el)
    return w


def _find(root: ET.Element, *path: str) -> ET.Element | None:
    el = root
    for name in path:
        el = next((c for c in el.iter() if _local(c.tag) == name), None)
        if el is None:
            return None
    return el


def jats_to_text(xml: bytes) -> tuple[str, dict, list[FigureSpec]]:
    """Markdown body, metadata ({title, authors}) and the figures and tables of a JATS article."""
    root = ET.fromstring(xml)
    if _local(root.tag) == "pmc-articleset":  # NCBI efetch wraps the article
        root = next((c for c in root if _local(c.tag) == "article"), root)
    meta: dict = {}
    if (t := _find(root, "article-meta", "article-title")) is not None:
        meta["title"] = _squash(_inline(t, scripts=False))  # plain: it goes into the key and the download check
    authors = []
    if (am := _find(root, "article-meta")) is not None:
        for contrib in am.iter():
            if _local(contrib.tag) == "contrib" and contrib.get("contrib-type") == "author":
                given = _find(contrib, "given-names")
                surname = _find(contrib, "surname")
                name = " ".join(_squash(x.text or "") for x in (given, surname) if x is not None)
                if name:
                    authors.append(name)
    meta["authors"] = authors

    out: list[str] = []
    figs: list[FigureSpec] = []
    if (abstract := _find(root, "article-meta", "abstract")) is not None:
        out.append("## Abstract")
        _blocks(abstract, 3, out, figs)
    if (body := next((c for c in root if _local(c.tag) == "body"), None)) is not None:
        _blocks(body, 2, out, figs)
    # Figures and tables that publishers put in <floats-group> after the body.
    for group in (c for c in root if _local(c.tag) == "floats-group"):
        _blocks(group, 2, out, figs)
    if (refs := _find(root, "back", "ref-list")) is not None:
        entries = []
        for ref in refs.iter():
            if _local(ref.tag) != "ref":
                continue
            label = _squash("".join(t.text or "" for t in ref if _local(t.tag) == "label"))
            cit = next((c for c in ref if "citation" in _local(c.tag)), None)
            if cit is None:
                continue
            text = _squash(" ".join(cit.itertext()) if _local(cit.tag) == "element-citation" else _inline(cit))
            entries.append(f"{label + '. ' if label else '- '}{text}")
        if entries:
            out.append("## References\n\n" + "\n".join(entries))
    return "\n\n".join(s for s in out if s.strip()), meta, figs
