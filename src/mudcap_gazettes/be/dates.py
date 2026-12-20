"""Read when the hazard of an act happened.

The event dates sit right after the hazard term, in the title far more often
than in the body. The difficulty is not reading a date but knowing which dates
are the event's: a title carries the dates of the acts it cites as readily as
the dates of the calamity, and "délimitée par arrêté royal du 20 février 1984"
is not when the storm blew. So the window is opened at the hazard term and
closed at the first legal reference.
"""

import re

from mudcap_gazettes.common.frdates import (
    GLUED_ORDINAL_RE,
    period_bounds,
    resolve_dates,
)

from .scope import ENACTING_RE, normalise, split_articles
from .titles import HAZARD_RE

Record = dict[str, str]

# Everything after one of these is the act's own machinery, not the event.
EVENT_STOP_RE = re.compile(
    r"\b(?:délimit\w*|déterminant|en vue de|arrêté|loi|décret|ordonnance|"
    r"règlement|article)\b",
    re.IGNORECASE,
)


def event_window(text: str) -> str:
    """Return the stretch of a sentence that can hold the event's dates."""
    match = HAZARD_RE.search(text)
    if not match:
        return ""
    tail = GLUED_ORDINAL_RE.sub(r"\1\2 ", text[match.end() :])
    stop = EVENT_STOP_RE.search(tail)
    return tail[: stop.start()] if stop else tail


def extract_event_dates(title: str, text: str = "") -> tuple[str, str, bool]:
    """Return (start, end, approximate) for the hazard an act recognises.

    The title is tried first and answers for almost every act; the enacting
    articles are the fallback for the few that keep the dates out of it. A day
    stated anywhere wins over a month stated anywhere, so the search runs to the
    end before falling back on the coarse periods it collected. ``approximate``
    marks the rows whose bounds come from such a period rather than from days
    the act actually names.
    """
    windows = [event_window(title)]
    if text:
        windows += [
            event_window(article)
            for article in split_articles(normalise(text))
            if ENACTING_RE.match(article)
        ]

    coarse: list[tuple[int, int | None]] = []
    for window in windows:
        exact, window_coarse = resolve_dates(window)
        if exact:
            return min(exact), max(exact), False
        coarse.extend(window_coarse)

    start, end = period_bounds(coarse)
    return start, end, bool(start)


def add_event_dates(records: list[Record]) -> tuple[list[Record], list[Record]]:
    """Fill the event date columns in place.

    Returns the records whose bounds are a widened period and those left with
    no date at all.
    """
    approximate: list[Record] = []
    undated: list[Record] = []
    for record in records:
        start, end, is_approximate = extract_event_dates(
            record["title"], record.get("text", "")
        )
        record["event_start_date"] = start
        record["event_end_date"] = end
        # "day": bounds the act states to the day; "period": a month or a year
        # the act names, widened to its first and last day.
        record["event_date_precision"] = (
            "period" if is_approximate else "day" if start else ""
        )
        if is_approximate:
            approximate.append(record)
        elif not start and record["hazard_terms"]:
            undated.append(record)
    return approximate, undated
