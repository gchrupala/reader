# Changelog

Versions follow [semantic versioning](https://semver.org/). Before 1.0, the minor number (0.x.0) goes up
for new features, new commands and changes to how papers are stored; the patch number (0.x.y) for fixes.
Changes not yet in a release are listed under "Unreleased".

## Unreleased

- `paper read FILE` reads a local PDF or EPUB, such as a manuscript under review, with all the options of
  `paper read`. It makes no network requests and does not add the file to the library; the text and figures are
  kept in a cache in the state directory (the 50 files read most recently). A path that does not exist is
  reported as missing instead of being searched for as a title (#21).

## 0.3.0 (2026-12-11)

Whole books.

- Books come as EPUB where the platform offers one: Springer's EPUB (by URL, for a book), or an EPUB linked from a
  book's page (De Gruyter). The EPUB is stored; its text has the book's headings, formulas as LaTeX, its images in
  the figures folder, and page markers where the publisher kept the print page numbers.
- `paper get --all-chapters BOOK` fetches a book that platforms give only chapter by chapter: every chapter from the
  first platform that gives them, joined into one PDF stored under the book, with a heading per chapter. Each
  chapter is also stored on its own; a run stopped by the hourly limits is finished by running it again.
- JSTOR's cover page and its "This content downloaded from ..." footer (with the downloading IP address) are left
  out of the text.
- The download check asks Crossref for the title when OpenAlex and Semantic Scholar have none (book chapters).
- A download refused for lack of a licence (De Gruyter's `/unauthorizedDownload/`) no longer keeps the browser waiting
  for a person to complete the check that page shows.

## 0.2.1 (2026-12-11)

- Downloads over plain HTTP stop after `max_download_seconds` (600 s by default, set in the config) in all,
  however slowly the data arrives; before, only each read had a time limit. `paper config` shows the limit.
  (Bruno Nicenboim, #20)

## 0.2.0 (2026-12-11)

Books and book chapters.

- An ISBN works as an identifier (`isbn:978-0-691-23624-7`, or a bare ISBN-10 or ISBN-13); Crossref gives
  the book's DOI. A book's ISBNs are ids the library matches on.
- A DOI hosted on several platforms (Crossref's chooser page, common for books) leads to each platform in turn.
- `paper chapters BOOK` lists a book's chapters with their DOIs, per platform. A book that only comes chapter
  by chapter fails with a hint to it.
- Chapters get the book title as venue and the book's authors from Crossref.
- A download the institution has no licence for (De Gruyter) is reported as such.
- A PDF's bookmarks become the headings of its text; `paper read --section` also takes a number (`2.4`).
- JSTOR PDFs (articles and book chapters).
- `paper --version`.
- Fixed: a run crashed when the browser window had been closed by hand during a check.

## 0.1.0

The state of the tool before versions were numbered (main at 6c8993b, 11 December 2026): `paper get`, `read`,
`figures`, `add`, `bib`, `pending`, `resolve`, `search`, `list`, `verify`, `login`, `usage`,
`install-browser`, `install-skill` and `config`; open repositories, open-access copies, the publisher and the
institution's proxy in a browser; figure and table images; the download check.
