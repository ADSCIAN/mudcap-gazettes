"""Run the Belgian pipeline: search, fetch, read and write the act table.

Each stage prints the drift signals it can see (titles without a known hazard,
unread scopes, widened dates), because a new drafting style shows up there long
before it shows up as a visibly wrong row.
"""

import csv
import sys
from collections import Counter
from pathlib import Path

from mudcap_gazettes.common.paths import data_dir

from .dates import add_event_dates
from .scope import LocationReport, add_locations
from .search import Record, scrape_all
from .text import add_full_texts

ACT_CSV_NAME = "moniteur_belge_calamites.csv"

ACT_FIELDS = [
    "author",
    "title",
    "link",
    "numac",
    "promulgation_date",
    "publication_date",
    "event_start_date",
    "event_end_date",
    "event_date_precision",
    "act_category",
    "calamity_type",
    "hazard_terms",
    "hazard_type",
    "location_terms",
    "location_scope",
    "location_level",
    "location_method",
    "text_source",
    "pdf_url",
    "text",
]


def act_csv() -> Path:
    """Return the path of the Belgian act table.

    Returns
    -------
    pathlib.Path
        ``data/be/moniteur_belge_calamites.csv``.
    """
    out = data_dir() / "be"
    out.mkdir(parents=True, exist_ok=True)
    return out / ACT_CSV_NAME


def write_csv(records: list[Record], path: Path) -> None:
    """Write the act records, one row per act.

    Parameters
    ----------
    records
        The act records.
    path
        The CSV to write.
    """
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=ACT_FIELDS, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(records)


def _list(header: str, records: list[Record], width: int = 90) -> None:
    """Print a header and one line per record, numac first."""
    if records:
        print(header, file=sys.stderr)
        for record in records:
            print(f"  {record['numac']}  {record['title'][:width]}", file=sys.stderr)


def report(
    records: list[Record],
    locations: LocationReport,
    approximate: list[Record],
    undated: list[Record],
) -> None:
    """Print the drift report of a run.

    Parameters
    ----------
    records
        All act records.
    locations
        What the scope reader saw.
    approximate
        Records whose event bounds widen a month or year the act named.
    undated
        Records naming a hazard but no date.
    """
    out = sys.stderr
    # New titles may use hazard wording not yet in HAZARD_TYPES.
    _list(
        f"{sum(not r['hazard_terms'] for r in records)} record(s) without a hazard "
        "term - check the lexicon:",
        [r for r in records if not r["hazard_terms"]],
    )
    # An unknown verb is a drafting style ACT_CATEGORIES has not seen; an unknown
    # regime is a new one or an act that is not about a calamity at all.
    for column, label in (("act_category", "verb"), ("calamity_type", "regime")):
        blank = [r for r in records if not r[column]]
        _list(f"{len(blank)} record(s) with no {label} recognised:", blank)
    for column in ("act_category", "calamity_type"):
        for value, count in Counter(r[column] for r in records).most_common():
            if value:
                print(f"{count:4d} {value}", file=out)
    if approximate:
        print(
            f"{len(approximate)} record(s) with widened, not stated, event dates:",
            file=out,
        )
        for record in approximate:
            print(
                f"  {record['numac']}  {record['event_start_date']}"
                f"..{record['event_end_date']}  {record['title'][:60]}",
                file=out,
            )
    _list(f"{len(undated)} record(s) with a hazard but no date:", undated)
    for source, count in Counter(
        r.get("text_source", "") for r in records
    ).most_common():
        if source:
            print(f"{count:4d} {source}", file=out)
    for scope, count in locations.scopes.most_common():
        print(f"{count:4d} location {scope}", file=out)
    _list(
        f"{len(locations.unreadable)} record(s) with an unreadable scope - check "
        "the frames:",
        locations.unreadable,
    )
    if locations.miscounts:
        print(
            f"{len(locations.miscounts)} record(s) where the act's own count "
            "disagrees:",
            file=out,
        )
        for numac, declared, found in locations.miscounts:
            print(f"  {numac}  act says {declared}, extracted {found}", file=out)
    if locations.rejects:
        print(
            f"{sum(locations.rejects.values())} fragment(s) dropped as prose, "
            "most common:",
            file=out,
        )
        for fragment, count in locations.rejects.most_common(5):
            print(f"  x{count}  {fragment[:88]}", file=out)


def run(text: bool = True, ocr: bool = True, llm: bool = True) -> list[Record]:
    """Scrape, read and write the Belgian act table.

    Parameters
    ----------
    text
        Fetch each act's page (needed for scope, OCR and body dates).
    ocr
        OCR the scanned pre-1997 acts (billed, cached).
    llm
        Use the model fallback for scopes the rules cannot read.

    Returns
    -------
    list of dict
        The act records as written.
    """
    records = scrape_all()
    locations = LocationReport()
    if text:
        add_full_texts(records, use_ocr=ocr)
        locations = add_locations(records, use_llm=llm)
    approximate, undated = add_event_dates(records)
    path = act_csv()
    write_csv(records, path)
    print(f"Scraped {len(records)} records -> {path}", file=sys.stderr)
    report(records, locations, approximate, undated)
    return records
