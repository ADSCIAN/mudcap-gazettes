"""Search the Moniteur belge for calamity acts and parse the result lists.

The gazette search (``cgi/list.pl``) is queried on the title word "calamité"
for each document type, page by page, and every hit becomes one record with its
title-level fields filled in (:mod:`.titles`).
"""

import sys
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup, Tag

from mudcap_gazettes.common import http

from .titles import (
    extract_act_category,
    extract_calamity_type,
    extract_hazards,
    parse_french_date,
    split_title,
    to_iso_date,
)

Record = dict[str, str]

BASEURL = "https://www.ejustice.just.fgov.be/cgi/list.pl?"

PARAMS = {
    "language": "fr",
    "dt": "Arrêté",
    "htit": "calamité",
    "choix1": "et",
    "choix2": "et",
    "fr": "f",
    "nl": "n",
    "du": "d",
    "trier": "promulgation",
}

# `dt` is an EXACT document-type match, not a prefix: "Arrêté" does not include
# "Arrêté royal". That mattered enormously. Recognition of a calamité was federal
# — and therefore issued as a royal decree — until the Calamity Fund was
# regionalised, so querying only "Arrêté" returned the regional acts (2014→ plus a
# 1982-87 tail) and silently dropped the entire federal era: 251 acts spanning
# 1978-2016, 143 of them flood-worded, including 21 acts in 2002 and 23 in 2010.
# The result was a well-formed CSV with a 1988-2013 hole that looked like history.
#
# Verified 2026-08-31 that these two types are the whole recognition set: the same
# query with no `dt` at all returns 400 acts, and the 26 beyond this union are all
# procedural (ministerial orders indexing compensation amounts, a circular, some
# decrees) — no recognition among them.
DOC_TYPES = ("Arrêté", "Arrêté royal")


ELI_BASEURL = "https://www.ejustice.just.fgov.be/eli/arrete/"
SITE_ROOT = "https://www.ejustice.just.fgov.be"


def build_eli_url(promulgation_date: str, numac: str, fallback: str) -> str:
    """Build the short, permanent ELI url of a publication.

    The gazette exposes a stable "copy link" of the form
    ``/eli/arrete/YYYY/MM/DD/<numac>/moniteur``. Per the site's own ELI help
    page, that date is the *promulgation* date (the date in the title), not
    the publication date of the gazette issue.

    Returns ``fallback`` (the long article url) if the date cannot be parsed.
    """
    parsed = parse_french_date(promulgation_date)
    if parsed is None:
        return fallback
    year, month, day = parsed
    return f"{ELI_BASEURL}{year}/{month:02d}/{day:02d}/{numac}/moniteur"


def build_query_url(
    baseurl: str = BASEURL, page: int = 1, params: dict[str, str] | None = None
) -> str:
    """URL-encode params and build the query url for a given page.

    Note: this site expects non-ASCII query values encoded as Latin-1 (ISO-8859-1)
    percent-escapes rather than UTF-8, e.g. 'é' -> %E9 instead of %C3%A9.
    Using the wrong encoding silently returns zero results instead of an error.
    """
    full_params: dict[str, str | int] = dict(PARAMS if params is None else params)
    full_params["page"] = page
    query = urlencode(full_params, encoding="latin-1")
    return baseurl + query


def fetch_page(page: int, doc_type: str = PARAMS["dt"]) -> list[Record]:
    """Fetch one page of search results and parse its list items.

    Parameters
    ----------
    page
        The 1-based results page.
    doc_type
        The exact document type to query (see :data:`DOC_TYPES`).

    Returns
    -------
    list of dict
        One record per act; empty past the last page, which ends the caller's
        loop.
    """
    url = build_query_url(page=page, params={**PARAMS, "dt": doc_type})
    # The server serves Latin-1 HTML without declaring it.
    resp = http.get(url, timeout=60, encoding="iso-8859-1")

    soup = BeautifulSoup(resp.text, "html.parser")
    items = soup.select(".list-item")

    records = []
    for item in items:
        author_tag = item.select_one(".list-item--subtitle")
        title_tag = item.select_one(".list-item--title")
        date_tag = item.select_one(".list-item--date")
        numac_tag = item.select_one(".list-item--button a")

        if not (title_tag and numac_tag):
            continue

        author = author_tag.get_text(strip=True) if author_tag else ""
        promulgation_date, title = split_title(title_tag.get_text(strip=True))
        publication_date = date_tag.get_text(strip=True) if date_tag else ""
        numac = numac_tag.get_text(strip=True)
        href = title_tag.get("href", "") if isinstance(title_tag, Tag) else ""
        article_url = urljoin(url, str(href))
        link = build_eli_url(promulgation_date, numac, article_url)

        hazard_terms, hazard_type = extract_hazards(title)

        records.append(
            {
                "author": author,
                "title": title,
                "link": link,
                "numac": numac,
                "promulgation_date": to_iso_date(promulgation_date),
                "publication_date": to_iso_date(publication_date),
                "act_category": extract_act_category(title),
                "calamity_type": extract_calamity_type(title),
                "hazard_terms": hazard_terms,
                "hazard_type": hazard_type,
            }
        )
    return records


def scrape_all(doc_types: tuple[str, ...] = DOC_TYPES) -> list[Record]:
    """Loop through result pages of every document type until each runs out.

    Deduplicated on numac: the types are disjoint today, but a single act
    reappearing under both would otherwise be fetched and counted twice.
    """
    all_records: dict[str, Record] = {}
    for doc_type in doc_types:
        before = len(all_records)
        page = 1
        while True:
            records = fetch_page(page, doc_type)
            if not records:
                break
            for record in records:
                all_records.setdefault(record["numac"], record)
            page += 1
        print(
            f"  dt={doc_type!r}: {len(all_records) - before} new act(s)",
            file=sys.stderr,
        )
    return list(all_records.values())
