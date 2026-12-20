"""Retrieve the text of each act: the HTML page, or an OCR of its scan.

Acts published since mid-1997 carry their text in the page. Older acts exist
only as a scanned page of the gazette issue; their text is read with Mistral OCR
(billed, so every page is cached) when a key is available, and the record is
flagged ``pdf-pending-ocr`` otherwise.
"""

import hashlib
import re
import sys

from bs4 import BeautifulSoup

from mudcap_gazettes.common import http, mistral
from mudcap_gazettes.common.paths import CACHE_ROOT
from mudcap_gazettes.common.text import fold

Record = dict[str, str]

CACHE_DIR = CACHE_ROOT / "be"
SITE_ROOT = "https://www.ejustice.just.fgov.be"

PDF_LINK_RE = re.compile(r"/mopdf/\d{4}/\d{2}/\d{2}_\d+\.pdf(?:#page=(\d+))?")
PDF_ONLY_MARKER = "uniquement au format PDF"


def extract_article_text(html: str) -> tuple[str, str, int | None]:
    """Pull the act text out of a gazette page.

    Returns (text, pdf_url, pdf_page). The text is empty for pre-1997 acts,
    which the site publishes only as a scanned image: those pages carry a
    placeholder plus a link to the PDF of the whole gazette issue.
    """
    soup = BeautifulSoup(html, "html.parser")
    main = soup.select_one("main.article-text")
    if main is None:
        return "", "", None

    pdf_url, pdf_page = "", None
    match = PDF_LINK_RE.search(html)
    if match:
        pdf_url = SITE_ROOT + match.group(0).split("#")[0]
        pdf_page = int(match.group(1)) if match.group(1) else None

    # '.no-print' is the page chrome (language switch, copy-link box, footer
    # links); the act itself is the remaining prose.
    for chrome in main.select(".no-print, button"):
        chrome.decompose()

    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))
    if PDF_ONLY_MARKER in text:
        return "", pdf_url, pdf_page
    return text, pdf_url, pdf_page


# Each act on a scanned gazette page opens with its sequence marker, e.g.
# "F. 82 - 1714" (F = French, N = Dutch), which is what separates one act from
# the next when a page carries several.
SECTION_MARKER_RE = re.compile(r"^#*\s*[FN]\.\s*\d{2}\s*[-—–]\s*\d+\s*$", re.MULTILINE)


def _normalise(text: str) -> str:
    """Lowercase, strip accents and collapse punctuation, for fuzzy matching."""
    return re.sub(r"[^a-z0-9]+", " ", fold(text)).strip()


def trim_to_act(markdown: str, title: str) -> str:
    """Keep only the section of a scanned gazette page that holds our act.

    A page image may carry several acts one after another, plus the running
    header of the issue. Sections are cut on their sequence markers, and the
    one whose wording overlaps the known title the most is kept.
    """
    starts = [m.start() for m in SECTION_MARKER_RE.finditer(markdown)]
    if not starts:
        return markdown.strip()

    bounds = list(zip(starts, [*starts[1:], len(markdown)], strict=True))
    words = set(_normalise(title).split()) - {"de", "du", "des", "la", "le", "les"}
    if not words:
        return markdown[starts[0] :].strip()

    def overlap(bound: tuple[int, int]) -> float:
        section = set(_normalise(markdown[bound[0] : bound[1]]).split())
        return len(words & section) / len(words)

    best = max(bounds, key=overlap)
    return strip_trailing_headings(markdown[best[0] : best[1]].strip())


# Headings that introduce the next item and are left dangling, without a body,
# once the act above them has been cut out.
TRAILING_HEADING_RE = re.compile(
    r"(?:^#*\s*(?:VERTALING|TRADUCTION|(?:U|Ü)BERSETZUNG|MINISTERIE\b.*|"
    r"MINIST(?:E|È)RE\b.*|MINISTERIUM\b.*)\s*$\s*)+\Z",
    re.MULTILINE | re.IGNORECASE,
)


def strip_trailing_headings(text: str) -> str:
    """Drop heading lines left hanging at the end of a trimmed section."""
    return TRAILING_HEADING_RE.sub("", text).strip()


# Running header repeated at the top of every scanned page, e.g.
# "BELGISCH STAATSBLAD - 19.11.1982 - MONITEUR BELGE 13411". Dropped so it does
# not land in the middle of an act that spans several pages.
PAGE_HEADER_RE = re.compile(
    r"^\s*#*\s*\d*\s*(?:BELGISCH STAATSBLAD|MONITEUR BELGE)\s*[-—–]\s*[\d.]+\s*"
    r"[-—–]\s*(?:MONITEUR BELGE|BELGISCH STAATSBLAD)\s*\d*\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# An act rarely fits on one page; this caps how far a continuation is followed.
MAX_OCR_PAGES = 4


def ocr_pdf_page(pdf_url: str, pdf_page: int) -> str:
    """OCR a single page (1-based) of a scanned gazette issue.

    Results are cached on disk: OCR calls are billed, so a re-run must not pay
    for the same page twice. Requires MISTRAL_API_KEY; returns an empty string
    when it is missing or rejected.
    """
    cache_key = hashlib.sha1(f"{pdf_url}#{pdf_page}".encode()).hexdigest()
    cache_file = CACHE_DIR / f"ocr_{cache_key}.md"
    if cache_file.exists():
        return cache_file.read_text(encoding="utf-8")

    client = mistral.client()
    if client is None:
        return ""
    try:
        result = client.ocr.process(
            model="mistral-ocr-latest",
            document={"type": "document_url", "document_url": pdf_url},
            pages=[pdf_page - 1],
            include_image_base64=False,
        )
    except Exception as error:  # network, auth or quota problems
        print(f"  OCR failed for {pdf_url} p{pdf_page}: {error}", file=sys.stderr)
        return ""

    markdown: str = "\n\n".join(page.markdown for page in result.pages).strip()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(markdown, encoding="utf-8")
    return markdown


def ocr_act(pdf_url: str, first_page: int) -> str:
    """OCR the pages a scanned act occupies, starting at ``first_page``.

    Acts routinely run past the bottom of their opening page, so continuation
    pages are pulled in one at a time and the walk stops as soon as a page
    introduces the next act. Only those pages are submitted, never the whole
    issue.
    """
    pages = []
    for offset in range(MAX_OCR_PAGES):
        markdown = ocr_pdf_page(pdf_url, first_page + offset)
        if not markdown:
            break
        pages.append(PAGE_HEADER_RE.sub("", markdown))
        # The marker of the following act closes ours; keep the page so that
        # trim_to_act() can cut on it, then stop.
        if offset and SECTION_MARKER_RE.search(markdown):
            break
    return "\n\n".join(pages).strip()


def fetch_full_text(
    link: str, title: str = "", use_ocr: bool = True
) -> tuple[str, str, str]:
    """Retrieve the text of one act as (text, text_source, pdf_url)."""
    html = http.cached_text(link, CACHE_DIR, encoding="iso-8859-1")
    if "Aide ELI" in html:
        return "", "eli-not-resolved", ""

    text, pdf_base_url, pdf_page = extract_article_text(html)
    # Keep the anchor on every row: it points at the exact page of the official
    # scan, the authoritative version of the act. The unanchored url is what
    # the OCR API needs, so the two are kept apart.
    pdf_url = (
        f"{pdf_base_url}#page={pdf_page}" if pdf_base_url and pdf_page else pdf_base_url
    )

    if text:
        return text, "html", pdf_url
    if pdf_base_url and pdf_page:
        if use_ocr:
            text = ocr_act(pdf_base_url, pdf_page)
            if text:
                return trim_to_act(text, title), "pdf-ocr", pdf_url
        return "", "pdf-pending-ocr", pdf_url
    return "", "not-found", pdf_url


def add_full_texts(records: list[Record], use_ocr: bool = True) -> None:
    """Fetch the text of every act in place, one page request per record."""
    total = len(records)
    for index, record in enumerate(records, start=1):
        text, source, pdf_url = fetch_full_text(
            record["link"], record["title"], use_ocr=use_ocr
        )
        record["text"] = text
        record["text_source"] = source
        record["pdf_url"] = pdf_url
        print(
            f"  [{index}/{total}] {record['numac']} {source} ({len(text)} chars)",
            file=sys.stderr,
        )
