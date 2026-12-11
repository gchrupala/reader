# CLAUDE.md

## What this is

`paper` (package `paperreader`, in `src/paperreader/`) is a command-line tool that
downloads a research paper (or a book, or a book chapter) from a DOI, arXiv id, PMID/PMCID, ACL Anthology id,
OpenReview id, OSF id, ISBN, URL, exact title or library key. It stores the paper in the library
(`~/papers` by default): the document (PDF, JATS XML, a book's EPUB, or arXiv's HTML plus its PDF), a
Markdown text version (with `<!-- page N -->` markers for PDFs, and for EPUBs that keep print page numbers), a JSON metadata sidecar, and a
`<key>.figures/` folder with an image of each figure and table, linked from the text.

Goal: if a paper is open access or the user has institutional access to it, an
agent should be able to fetch and read it without the user downloading it by
hand, and without putting unreasonable load on any server.

## Commands

```console
curl -LsSf https://astral.sh/uv/install.sh | sh   # only if uv is missing; installs to ~/.local/bin
uv sync --all-extras         # install, with the extras: browser (Playwright) and figures (PyMuPDF, AGPL)
uv run paper install-browser # Chromium for the browser route, once per machine (~/.cache/ms-playwright)
uv run pytest                # unit tests; mocked transport, never touch the network
uvx ruff check src tests     # lint (line length 120)
uv run paper --help
```

Tests marked `network` hit real servers and are deselected by default; `uv run pytest -m network`
runs the real papers from `docs/literature-review-use-case.md` (no browser, your config, a temporary library).

## Versions and releases

The version is written once, in `src/paperreader/__init__.py` (`pyproject.toml` reads it from there; it is also
in the User-Agent and `paper --version`). `CHANGELOG.md` says what each version changed, under semantic
versioning: before 1.0, a new minor version for features, commands or a changed storage format, a patch
version for fixes.
- A PR that changes behaviour adds a line under "Unreleased" in `CHANGELOG.md`; it does not change the version
  (concurrent PRs would conflict).
- A release is a commit on main that turns "Unreleased" into `## X.Y.Z (date)` and sets `__version__`,
  followed by `uv lock` and an annotated tag `vX.Y.Z` pushed to GitHub. Release when the user asks.

## Layout

| module | role |
| --- | --- |
| `identifiers.py` | parse user input into a normalized `Identifier` |
| `config.py` | TOML config, per-host `Limit`s, config template |
| `ratelimit.py` | per-host spacing plus hourly/daily caps, stored in SQLite and shared across processes |
| `http.py` | `PoliteClient`: rate-limits each redirect hop, honours `Retry-After`, caches API answers |
| `sources.py` | OpenAlex, Unpaywall, Semantic Scholar, arXiv, Europe PMC, NCBI E-utilities, ACL, OpenReview, bioRxiv/medRxiv, OSF, Crossref (search, publication details, a book by ISBN, a book's chapters) |
| `publishers.py` | PDF URL templates by DOI prefix, Elsevier API, institutional proxy URL rewriting |
| `html.py` | landing-page metadata (`citation_pdf_url`, meta refresh, Crossref chooser's platforms), bot-wall, sign-in and Cloudflare-error detection |
| `browser.py` | Playwright with a persistent profile, `login`, human-check handling |
| `fetch.py` | the pipeline: candidate order, attempts, browser retries, unfinished human checks, failure reason and hints |
| `verify.py` | is a document the requested paper: DOI, arXiv id or PMCID, or most title words, on its first pages |
| `extract.py` | PDF to text (pypdfium2; drops HAL and JSTOR cover pages, watermarks and JSTOR footers, joins exponents, bookmarks as headings), joining a book's chapter PDFs, and JATS to Markdown |
| `local.py` | PDF or EPUB bytes to text, figures and title (shared with `fetch.py`); `paper read FILE` with no network requests, cached in the state directory |
| `epub.py` | EPUB books: package metadata, the spine's XHTML to Markdown (headings, page markers, formulas as LaTeX, images), the opening text for the download check |
| `figures.py` | figure and table images: caption-anchored crops (PyMuPDF), whole-page renders (pypdfium2), markers |
| `html_paper.py` | arXiv's LaTeXML HTML to Markdown (headings, `$LaTeX$`, tables, figure markers) |
| `markdown.py` | shared by both converters: tables with row and column spans, `^{...}`/`_{...}` scripts |
| `mathml.py` | JATS formulas as LaTeX: the publisher's `<tex-math>`, or MathML converted (mathml-to-latex) |
| `sections.py` | headings of the text (Markdown, from JATS, HTML or PDF bookmarks; else guessed for PDFs), one section, text without references |
| `library.py` | storage, readable or user-chosen keys (`vaswani2017-attention-all-you-need`), lookup by any id or key |
| `pending.py` | papers that need a person, kept in the library as `pending.json` |
| `bibtex.py` | BibTeX entries from the stored metadata |
| `cli.py` | `get`, `read`, `figures`, `add`, `bib`, `pending`, `resolve`, `chapters`, `search`, `list`, `verify`, `login`, `usage`, `install-browser`, `install-skill`, `config` |

`src/paperreader/SKILL.md` is a Claude Code skill that tells agents how to use the CLI; `paper install-skill`
copies it to `~/.claude/skills/paperreader/`. Keep it in step with the commands.

## Fetch order

Cheapest and most polite first; stop at the first route that works:

1. The library, matched on any id (a paper fetched by arXiv id is found again by DOI).
2. Open repositories: arXiv (its HTML version first, from arxiv.org or ar5iv, then the PDF), ACL
   Anthology, OpenReview, PubMed Central full text via Europe PMC and NCBI E-utilities. Preprint servers through their APIs: bioRxiv/medRxiv (by DOI) and OSF
   (ids found in OpenAlex, Unpaywall or Semantic Scholar locations, or given directly).
3. Open-access copies listed by OpenAlex, Unpaywall and Semantic Scholar.
   Versions of record come before preprints.
4. The publisher over plain HTTP (works on a campus network or VPN).
5. The institution's proxy, in a real browser with a persistent profile that keeps the user's logins.
6. That browser for sites that refused scripts. It comes after the proxy because a paywalled publisher
   page fails there anyway, sometimes after a human check that waits for the user.

Lookups are lazy: Unpaywall and Semantic Scholar are only called if the earlier candidates fail.

An ISBN becomes the book's DOI through Crossref (not JSTOR's record when there is another: JSTOR has no
whole-book PDF). A DOI hosted on several platforms resolves to Crossref's chooser page (co-access, common for
books); its platforms are tried in order. A book that only comes chapter by chapter fails with a hint to
`paper chapters` and `--all-chapters`. Chapters are fetched in bulk only with `paper get --all-chapters`
(on 11 December 2026 the user first chose against bulk fetching, then asked for whole books the same day):
`Fetcher.get_book` tries the whole book first, then every chapter from the first platform whose first
chapter with Arabic page numbers comes (front matter is often free where chapters are not), each through
`get` and so through the same rate limits and download check, and joins them into one PDF stored under the
book; `source.chapters` keeps the chapters' keys, titles and first pages, for the headings and `rebuild`.
While the chapters are fetched, a host (or doi.org for a DOI prefix) that refused plain HTTP for one chapter is not
asked again for the next (`Fetcher._refused_plain`): JSTOR showed scripts a bot check for every chapter.
For a whole book, an EPUB comes before the PDF: Springer's by URL template (`publishers.EPUB_TEMPLATES`, for
a DOI Crossref types as a book), any platform's from an EPUB link on the book's page.

After the text is found, figure images: crops from the PDF (for arXiv HTML and bioRxiv XML, from
the paper's PDF, named as the candidate's `companion`), Europe PMC's zip for open-access PMC
articles, or PMC's article page in the browser for author manuscripts (images then from NCBI's CDN).

## Rules to preserve

Politeness:
- Every request goes through `RateLimiter.acquire`, including each redirect hop and each
  page the browser opens. Do not add a code path that bypasses it.
- Defaults: at least 5 s between requests to the same host, at most 60 per hour and 300
  per day. APIs get their published rates (arXiv: one request per 3 s). Be careful
  raising publisher limits: publishers can cut off a whole university's access over
  bulk downloading.
- `paper usage` shows consumption against the budgets.

Dealing with blocking:
- Plain HTTP requests identify themselves honestly (`paperreader/<version> (+repo; mailto:...)`).
- When a site shows a human check, a visible browser window opens and the user completes it;
  the session is reused afterwards. A check nobody completes is not shown again for that site: not
  for the rest of the run, and not for `browser.check_memory_hours` (12) in later runs unless they are
  `--visible` or `paper pending --retry`. One paper waits for a person at most `browser.paper_wait`
  (180 s). Closing the window or tab during a check skips the paper.
- The tool does not solve CAPTCHAs, spoof browser fingerprints or fake user agents, and it does
  not use shadow libraries. The browser is only launched without automation markers (`UNMARKED_ARGS`);
  headless, it still reports HeadlessChrome.

Storage:
- Every download is checked against the requested paper before it is stored (`verify.check`): its first
  pages show the DOI, arXiv id or PMCID, or most of the title's words. A URL that is already the source of
  another paper in the library is refused. `paper verify` runs the same check over the library.

## Status

Verified on real papers: arXiv, ACL Anthology, PMLR, HAL (the green open-access copy of a
paywalled Nature paper) and PubMed Central. The browser's PDF download path works.
The institutional proxy works: on 10 October 2026 an IEEE paper came through the user's institutional EZproxy
after `paper login`, with the saved session and a visible window.
Figures and tables were checked by eye on about 40 papers in the user's library (PNAS, IEEE, Royal
Society, Cognitive Science, CVPR-style arXiv, APA manuscripts, PMC author manuscripts): crops are
complete; a few pages with unusual captions are rendered whole.
There are 179 unit tests, all passing, and 24 network tests.

Books, on 11 December 2026 through the Tilburg EZproxy: a whole Springer book (Melucci 2015, 247 pages) came
with the code as it was (the Springer PDF template gives the book for a book DOI). "The Mind of a Bee"
(Chittka 2022) reached De Gruyter's page through the chooser, where it is "Unlicensed" for the institution;
two of its chapters came from JSTOR through the proxy (`/stable/pdf/<suffix>.pdf?acceptTC=true`). Bookmark
headings: 84% of the 2254 bookmarks of the 71 library PDFs that have an outline were placed on the line that
prints them, the rest at the top of their page; SLP3 (646 pages) gets all 499 chapter and section headings.

The handling of human checks (issue #4) was tested with a fake browser in the unit tests, and with real
headless Chromium against a local server (check not completed, mark remembered by the next process,
tab or browser closed during the wait). It has not been tried on a real site with a visible window.
On 10 October 2026, from the user's desktop: with the browser launched without automation switches (issue #9),
the checks at www.science.org, pubs.aip.org, cell.com, www.sciencedirect.com and a university's Pure repository
were all passed in the visible window, where before none was. Pages see `navigator.webdriver` false, headless and
visible. The same day doi.org was skipped for Science in a later run, with no window (issue #7), and PDFs came
through the proxy from Annual Reviews and from ScienceDirect (three papers: headless refused, then the visible
window).
The download check (issue #5) finds no mismatch among the 39 papers in the library of 10 October 2026,
and finds the one known wrong entry.

Whole books, on 11 December 2026 through the Tilburg EZproxy (driving an already open, signed-in browser with
`cdp_url`): a 2019 Springer book (Kamath et al., 10.1007/978-3-030-14596-5) came as its EPUB (80 MB) and passed the
download check; its 460 images went to the figures folder and its formulas became LaTeX. `--all-chapters` on "The
Mind of a Bee": De Gruyter refused its first chapter, so JSTOR's chapters were fetched; after 10 of 18, JSTOR answered
HTTP 503 and then a human check, and the run stopped with "10 of 18 chapters" as designed. JSTOR had served about 46
chapter PDFs to that proxy session in two hours (most by scripts outside this tool), so it was likely pushing back on
volume. Joining was then checked offline on all 18 JSTOR chapter PDFs: 273 pages (18 cover pages left out), 18
bookmarks (PyMuPDF), no footer or IP address in the text; ibuki's `book2epub.py` made an EPUB of the joined PDF with
the 18 chapters as parts and no footer in it. Not tried: a whole book joined and stored in one live run, and a
licensed De Gruyter EPUB.

Not verified:
- The proxy route for publishers other than IEEE, Annual Reviews, ScienceDirect, Springer (books) and JSTOR
  (book chapters) (AIP reached the article page through it).
- Books on other platforms: Oxford Academic, Cambridge Core, Taylor & Francis, Wiley, Elsevier, MIT Press
  Direct; nor a De Gruyter book the institution has a licence for. ProQuest Ebook Central and EBSCO
  (DRM) are not supported.
- ScienceDirect blocked the development server's IP, even in the browser.
- ACM and OpenReview show a Cloudflare check whose verification server was blocked by the
  development sandbox's network, so they failed there. They may work from a normal
  machine and network.

## Setup the user needs

`paper config --init` writes `~/.config/paperreader/config.toml`. Then:
- `email`: required by Unpaywall.
- `keys.openalex`: free. Without it, OpenAlex shares a small daily allowance with everyone
  on the same IP address; once it runs out, title search falls back to Crossref, which
  matches poorly (it did not find "Attention is all you need"). The key can also come from
  the `OPENALEX_API_KEY` environment variable (how cloud sessions get it).
- `institution.proxy`: the library's proxy URL template, then `paper login` once to sign in.
  OCLC-hosted EZproxy looks like `https://<institution>.idm.oclc.org/login?url={url}`; sign-in may
  pass through a federation such as SURFconext.

## Things learned the hard way

- Headless Chromium shows PDFs in its viewer instead of downloading them. `browser.py`
  sets `plugins.always_open_pdf_externally` in the profile's Preferences, with an in-page
  `fetch()` as a fallback.
- Cloudflare injects `/cdn-cgi/challenge-platform/...` into ordinary pages; it is not a
  bot wall by itself. `_cf_chl_opt` and titles like "Just a moment..." are.
- Springer served the PDF to the honest user agent but blocked a fake browser one.
- pypdfium2 marks soft line-break hyphens with U+FFFE; `extract._clean` removes them.
- Elsevier's DOI landing goes through linkinghub with a `<meta http-equiv="refresh">`;
  the pipeline follows it.
- Elsevier's API returns a first-page preview when not entitled; a one-page result counts
  as a failure.
- OpenAlex charges title search 10x a lookup against the shared free allowance; the key is
  sent as an `Authorization: Bearer` header so it stays out of URLs and cache keys.
- Semantic Scholar often returns 429 without a key.
- PMC article pages (ncbi.nlm.nih.gov/pmc, pmc.ncbi.nlm.nih.gov) show a bot check to scripts, so PMC
  locations from OpenAlex and Unpaywall are turned into a PMCID instead of being fetched. Europe PMC's
  `fullTextXML` serves only the open-access subset (HTTP 500 otherwise). NCBI `efetch` (`db=pmc`) also
  serves author manuscripts, wrapped in `<pmc-articleset>`; for publishers that refuse XML downloads
  (PNAS, for one) it returns the front matter only, which counts as a failure.
- Institutional sign-in passes through identity providers (EZproxy, SURFconext, Microsoft, ADFS).
  `html.looks_like_sign_in` spots those pages; the browser waits on them, and if the chain stops there
  (Microsoft's "Pick an account" needs a click) the page counts as a check and a visible window opens.
- Microsoft's sign-in page has a `<noscript>` refresh to `/jsdisabled`; the page parser ignores
  everything inside `<noscript>`.
- EZproxy and the identity providers keep the sign-in in session cookies, which Chromium drops on exit.
  `browser.py` saves them to `session-cookies.json` in the state directory (also while `paper login`
  is open) and restores them at the next start.
- A visible Chromium (153) crashes with SIGTRAP when a download starts if its history lists an earlier
  download. `_forget_downloads` clears the download tables of the profile's `History` before each launch.
- IEEE Xplore answers headless Chromium with HTTP 418, which counts as a bot check (visible retry). Its
  pages have no `citation_pdf_url`; the PDF is `/stampPDF/getPDF.jsp?tp=&arnumber=N`, with N from the
  `/document/N` URL.
- www.biorxiv.org answers scripts with HTTP 429 and Cloudflare's error 1015 (a ban, not a slow-down):
  `http.CloudflareBlocked`, not retried; the run skips plain HTTP to that host and queues its URLs for the
  browser. api.biorxiv.org answers fine and lists every version with a `jatsxml` URL. bioRxiv DOIs are
  10.1101/... and, since 2025, 10.64898/...
- OSF preprint pages (osf.io, psyarxiv.com) are JavaScript without a PDF link. `api.osf.io/v2/guids/<id>/`
  redirects to the preprint; its `primary_file` gives the file, whose `links.download` is the PDF.
- OpenAlex's `publication_year` is often the online year; bibliographies cite the issue year. Crossref's
  `published-print` gives it, so the Crossref lookup after a download replaces the year (not for
  `posted-content`). It also gives volume, issue and pages for `paper bib`.
- Europe PMC's rendered PDF (`europepmc.org/articles/PMC…?pdf=render`) refuses scripts with 403; it is a
  candidate anyway, so it lands in the browser queue for papers whose publisher refuses XML (PNAS).
  Headless, it shows Cloudflare's "Just a moment..."; in the visible window that follows, the check
  cleared by itself and the PDF arrived (from `europepmc.org/api/getPdf`).
- pypdfium2 puts superscripts on their own line ("p = 3.2e" / "−6"); `extract._clean` joins them.
- On 10 October 2026 a browser download stored Lisman & Grace 2005 (fetched 3 minutes earlier by another
  process) under Versace et al. 2018; the sidecar's URL was the Lisman PDF's. The cause is unknown. Ruled
  out on a local server with headless Chromium: Playwright gives a page only the downloads its own frames
  or its popups start, not those of other tabs; after a process is killed mid-download or with a tab
  open, the next start neither restores the tab nor requests the file again. Not tested: a visible
  window's session restore, and the Elsevier/Cell.com pages themselves (a site redirect or script that
  sends the page to the last PDF would explain it). Hence the content check before storing.
- Title words alone barely tell papers of one field apart: on the first two pages of the library's 39
  papers, other papers' titles reached 4 of 5 and 6 of 8 of their distinctive words, while every paper had
  all of its own. The check needs 85% of the words (all of them up to six) within about twice the title's
  length. The DOI settles most cases before that: 37 of the 39 print it on the first two pages.
- Cloudflare checks shown to the user in the automated Chromium were never passed (Science, AIP and Pure,
  10 October 2026, issue #9), even when completed. Launched without `--enable-automation` and with
  `--disable-blink-features=AutomationControlled` (`browser.UNMARKED_ARGS`), so that `navigator.webdriver` is
  false, the browser passed them all the same evening. If a site still refuses: the installed Chrome
  (`browser.channel = "chrome"`) or the user's own Chrome (`browser.cdp_url`).
- ScienceDirect answers headless Chromium (user agent HeadlessChrome) with "There was a problem providing the
  content you requested" (HTTP 403, some 770 kB into the page), also through the proxy. Like IEEE's 418 it
  counts as a bot check (`html.refuses_headless`), and the visible window gets the article page. That page has
  no `citation_pdf_url`; the PDF link is built from its `"pdfDownload"` data (`/pdfft?md5=..&pid=..`) and
  redirects to a signed pdf.sciencedirectassets.com URL that expires after 300 s.
- Annual Reviews has no `citation_pdf_url`; its PDF is the action of a POST form in the page body
  (`/deliver/fulltext/...pdf?...mimeType=pdf`, `html.DELIVER_FORM_RE`), and a GET of it returns the PDF too.
  Its PDFs carry "Downloaded from www.annualreviews.org. <institution> IP: ..." on every page.
- dspace.mit.edu (CloudFront) answers scripts with AWS WAF's CAPTCHA: HTTP 405, title "Human Verification".
  A check page with any error status is now left for the browser.
- Through the proxy, Science's page for a 1977 article offers "Check Access" and "Purchase", and its PDF URL
  returns that page: the institution seems to lack the archive. 10.1121/10.0040820 is an ASA meeting abstract in a
  JASA supplement, with no PDF.
- Twice on 10 October 2026 a `paper get` hung for good in its first browser page (a proxied Elsevier DOI,
  headless): Python waited on a Playwright call that never returned while the browser sat idle, with no
  download started. It did not happen in 8 repeats of that page alone, nor against a local server with a
  meta refresh into a large 403 page; the cause is not known. Since then a page load that runs past
  2 x `timeout` + the wait for a person + 30 s ends the browser (its pid comes from the profile's
  `SingletonLock` link; not on Windows, and never with `cdp_url`), and fails as `BrowserHung`.
- The browser's log of a human check names the host where the page ended up (www.science.org), not the
  requested one (doi.org); unfinished checks are kept per site in `ratelimit.sqlite` (table `checks`).
  A page that leads to such a site is skipped too (issue #7): where plain HTTP ended up after redirects
  tells within the run, and the URLs that led to the check in the browser are kept (table `check_urls`).
- PyMuPDF's layout model (`pymupdf-layout`, `pymupdf4llm`) found captions but no pictures at all in
  PNAS and Royal Society PDFs, and took 30 s on one paper; its Markdown split words and turned margin
  text into tables. So figures are cropped by geometry instead: from each caption, grow over graphics,
  labels and table cells until body text (body font size, lines of 30+ characters) or another caption;
  figures upwards first, tables downwards. Running heads are found by repetition across pages.
- arXiv's HTML lacks some figure images (PDF figures LaTeXML could not convert, e.g. Figure 1 of
  2201.02639), hence the crops from the PDF. Its image paths are relative to `/html/`.
- PMC's article pages show a proof-of-work check (`__identity_pow`) that a headless browser solves by
  itself when it waits; the images are on cdn.ncbi.nlm.nih.gov, open to plain HTTP. Author manuscripts
  in PMC's open-data bucket and Europe PMC's `supplementaryFiles` have no images (license).
  By November 2026 the article pages linked figures as `.webp`; WebP is accepted there and in Europe PMC's
  zip (not checked whether the zips contain any). The page is opened within the paper's run, so it shares
  the paper's `browser.paper_wait`.
- IEEE PDFs fetched through the proxy carry "Authorized licensed use limited to: ..." on every page.
- Tables lost their columns silently (12 November 2026): a cell spanning rows pushed the next row's values one
  column left (PMC11706453, Table 1), and a second header row slid under the wrong labels (arXiv 1706.03762,
  Table 2). `markdown.table` lays spans out on a grid. LaTeXML often has no `<thead>`: its header rows show only
  as a first-row cell spanning them ("Model"), which is how the header is guessed.
- `<sup>`/`<sub>` outside formulas were dropped ("×10<sup>6</sup>" read "×106"); they are now `^{...}`/`_{...}`,
  except in the title, which feeds the key and the download check. PDF text loses equations and table columns
  (`pos/100002i/dmodel`, `1.0 · 1020`); SKILL.md tells agents to check against the table images or the PDF.
- JATS maths (12 November 2026, one 2024 article from each of 10 journals plus 2 PLoS): 8 of 10 journals give
  MathML only, which was flattened to symbols (`d T d t = - β T V`). `mathml.py` converts it with mathml-to-latex
  1.0 (MIT, pure Python): all 4150 formulas of the sample converted, and where Nature Communications gives its
  LaTeX too, 34 of 35 agree in letters, digits and the counts of fractions, roots and scripts (the other is
  `exp` against `\exp`). That library added parentheses around a script's base of several tokens ((TΔ)′,
  ((x+y))²), wrote prescripts as a literal underscore (`\_{}^{Δ}H`), turned `*` into `\star` and `{` into
  `\left{`, so `mathml.py` replaces its script converters and tidies the output; it subclasses the library's
  internals, hence the pin to 1.0.x. `mathml2latex` (2019) changed a denominator silently; pandoc's converter
  is 155 MB. Springer Nature's `<tex-math>` holds a whole LaTeX document (`\documentclass` ... `\begin{document}
  $$...$$`), which went into the text as it was. A display formula or list inside a `<p>` was written twice,
  inline and as a block after it (200 in 5 of the 12 articles).
- Book DOIs often resolve to Crossref's chooser (chooser.crossref.org, through EZproxy chooser-crossref-org.<proxy>):
  "co-access", one book on the publisher's site and on JSTOR. Its links are `<div class="resource-line">`
  anchors, primary first. Crossref types books book, monograph, edited-book or reference-book; Wiley types its
  chapters "other". A chapter's `container-title` is [series, book] at Springer. Crossref lists a book's
  chapters by `filter=isbn:...`; one platform's record may lack the print ISBN, hence a second query with the
  ISBNs the first found. JSTOR writes author names in capitals; OpenAlex gave a chapter of Chittka's book the
  author "Lars Chıttka" (dotless ı) and the title "2 Seeing in Strange Colors", so chapters take Crossref's
  title and the monograph's authors.
- De Gruyter Brill: a book page has `citation_pdf_url` for the whole book and links to chapter PDFs. Without a
  licence the PDF URL redirects to `/unauthorizedDownload/<doi>?...&countDenial=true`, served as AWS WAF's
  JavaScript challenge (`window.gokuProps`, HTTP 202, then 403) that neither headless nor a visible window got
  past in 30 s. The page's own "Licensed"/"Unlicensed" badges are set by JavaScript after load.
- JSTOR answers plain HTTP with a bot check, and showed one in the browser too on the first run; later runs
  through the proxy got chapter PDFs without one. Chapter PDFs came from
  `/stable/pdf/<suffix>.pdf?acceptTC=true` (the parameter accepts JSTOR's terms of use; without it was not
  tried). A JSTOR book has no whole-book PDF.

- EPUBs (11 December 2026, through the Tilburg EZproxy): Springer's book page links "Download book EPUB" at
  `/download/epub/<doi>.epub` (not for older books: a 2015 one had PDFs only); plain HTTP gets the book page
  there, the proxied browser the EPUB (80 MB for a 600-page book). De Gruyter Brill links
  `/document/doi/<doi>/epub?licenseType=restricted`, which goes to `/unauthorizedDownload/` without a licence.
  Springer writes each formula as MathML whose `annotation-xml` holds an image with the LaTeX as alt text
  (`$$\mathcal {X}$$`); `epub.py` takes that LaTeX, else converts the MathML, and drops the formula images
  (1582 images became 460). An EPUB's first zip entry must be `mimetype` (`application/epub+zip`): `is_epub`.
- JSTOR's PDFs (11 December 2026): a cover page (chapter and book title, stable URL, terms) in front of each,
  and on every page "This content downloaded from <IP> on <date> UTC / All use subject to
  https://about.jstor.org/terms", which pdfium glues to the last word of the page ("variThis content ...").
  The footer names the user's proxy IP, so it is removed from the text (`JSTOR_FOOTER_RE`); the cover page is
  replaced by "(JSTOR cover page omitted)", and left out when chapters are joined. De Gruyter Brill gives a
  book's front matter and contents as PDFs without a licence; its chapters it does not.
- The browser stops at once on a page whose address is `/unauthorizedDownload/` (`html.NOT_LICENSED_RE`): De Gruyter
  serves AWS WAF's challenge there, and before, a visible window waited `browser.challenge_wait` (120 s) for a person
  to solve a check whose answer was already known.

## Next steps

- An MCP server so other agent apps can use the tool.
- `docs/literature-review-use-case.md` lists what a literature-review agent needed (10 October 2026);
  its items are implemented. Not verified: bioRxiv full text through the browser after a Cloudflare 1015
  (from the user's network plain HTTP got through), and section guessing on more PDF layouts.
- Fetching arXiv LaTeX source for maths-heavy papers.
- In PDF text, replace the text of a cropped table with a pointer to its image; crop display equations too.
