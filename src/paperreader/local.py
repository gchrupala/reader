"""Text and figures of a PDF or EPUB, made on this machine alone: for the library, and for `paper read FILE`.

A local file is read without any network request: no metadata lookup, title search or resolver. Its text and
figure images go to a cache in the state directory, keyed by the file's content, not to the library, so a
manuscript under review stays out of the library and off the network (issue #21).
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from .epub import epub_to_text, is_epub
from .extract import is_pdf, pdf_info, pdf_pages, pdf_to_text
from .figures import FIGDIR, pdf_figures, with_page_figures

FORMATS = {".pdf": "pdf", ".epub": "epub"}
CACHE_DIR = "local-files"  # in the state directory
MAX_CACHED = 50  # local files whose text is kept; the oldest go first


def document_text(content: bytes, fmt: str,
                  outline: list[tuple[int, str, int]] | None = None) -> tuple[str, dict[str, bytes], dict]:
    """A PDF's or EPUB's text (figure images linked through FIGDIR), its figure images by name, and the
    metadata the document itself gives (title; for an EPUB also authors, year, publisher)."""
    if fmt == "pdf":
        pages = pdf_pages(content)
        figures = pdf_figures(content, pages)
        text = pdf_to_text(content, with_page_figures(pages, figures), outline=outline)
        if len("".join(pages)) < 200:
            text += "\n\n(No text layer found: this PDF is probably a scan.)"
        return text, {f.name: f.png for f in figures}, {"title": pdf_info(content)["title"]}
    if fmt == "epub":
        text, meta, files = epub_to_text(content)  # the EPUB's own images are the figures
        return text, files, meta
    raise ValueError(f"not a PDF or EPUB: {fmt}")


def file_format(content: bytes) -> str | None:
    if is_pdf(content):
        return "pdf"
    if is_epub(content):
        return "epub"
    return None


def looks_like_file(arg: str) -> bool:
    """An argument meant as a file: it names a PDF or EPUB, or is a path (not a URL or an identifier)."""
    if re.match(r"^[a-z][a-z0-9+.-]*://", arg, re.IGNORECASE):
        return False
    return Path(arg).suffix.lower() in FORMATS or arg.startswith(("./", "../", "/", "~/"))


def read_local(path: Path, state_dir: Path) -> Path:
    """The Markdown text of a local PDF or EPUB, converted once and cached; returns the text file's path.

    Figure image links in it are absolute paths into the cache.
    """
    content = path.read_bytes()
    fmt = file_format(content)
    if fmt is None:
        raise ValueError(f"{path} is not a PDF or EPUB file")
    digest = hashlib.sha256(content).hexdigest()[:20]
    root = state_dir / CACHE_DIR
    folder = root / digest
    text_path = folder / "text.md"
    if text_path.exists():
        text_path.touch()  # recently read: kept longest
        return text_path
    text, files, meta = document_text(content, fmt)
    folder.mkdir(parents=True, exist_ok=True)
    figdir = folder / "figures"
    if files:
        figdir.mkdir(exist_ok=True)
        for name, data in files.items():
            (figdir / name).write_bytes(data)
    text = text.replace(FIGDIR, str(figdir))
    title = meta.get("title") or path.name
    header = (f"# {title}\n\nSource: {path.resolve()} (local file, read without network lookups; "
              "not in the library)\n\n---\n\n")
    tmp = folder / "text.md.tmp"
    tmp.write_text(header + text + "\n")
    tmp.replace(text_path)
    _prune(root, keep=folder)
    return text_path


def _prune(root: Path, keep: Path) -> None:
    """Drop the least recently read conversions beyond MAX_CACHED."""
    folders = [f for f in root.iterdir() if f.is_dir() and f != keep]
    if len(folders) < MAX_CACHED:
        return

    def last_read(f: Path) -> float:
        t = f / "text.md"
        return t.stat().st_mtime if t.exists() else 0.0

    for f in sorted(folders, key=last_read)[: len(folders) - MAX_CACHED + 1]:
        shutil.rmtree(f, ignore_errors=True)
