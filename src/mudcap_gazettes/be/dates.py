"""Read when the hazard of an act happened.

The event dates sit right after the hazard term, in the title far more often
than in the body. The difficulty is not reading a date but knowing which dates
are the event's: a title carries the dates of the acts it cites as readily as
the dates of the calamity, and "délimitée par arrêté royal du 20 février 1984"
is not when the storm blew. So the window is opened at the hazard term and
closed at the first legal reference.
"""

import calendar
import re

from .scope import ENACTING_RE, normalise, split_articles
from .titles import FRENCH_MONTHS, HAZARD_RE

Record = dict[str, str]

MONTHS_ALT = "|".join(FRENCH_MONTHS)

# The site renders ordinals glued to the next word: "du 1eroctobre 2023",
# "les 1eret 2 août 2024".
GLUED_ORDINAL_RE = re.compile(r"(\d)(er|re|ère)(?=[a-zà-ÿ])", re.I)

# One date, however much of it is written down. Longest form first: alternation
# is leftmost-first, so "6 juin 2016" must be tried before "6" alone.
DATE_ATOM_RE = re.compile(
    rf"(?P<d1>\d{{1,2}})(?:er)?\s+(?P<m1>{MONTHS_ALT})\s+(?P<y1>\d{{4}})"
    rf"|(?P<d2>\d{{1,2}})(?:er)?\s+(?P<m2>{MONTHS_ALT})"
    rf"|(?P<m3>{MONTHS_ALT})\s+(?P<y3>\d{{4}})"
    rf"|(?P<m4>{MONTHS_ALT})"
    rf"|(?P<d4>\d{{1,2}})(?:er)?(?=\s*(?:,|et\b|au\b|jusqu|$))"
    rf"|(?P<y4>(?:19|20)\d{{2}})",
    re.I,
)

# Everything after one of these is the act's own machinery, not the event.
EVENT_STOP_RE = re.compile(
    r"\b(?:délimit\w*|déterminant|en vue de|arrêté|loi|décret|ordonnance|"
    r"règlement|article)\b",
    re.I,
)


def event_window(text: str) -> str:
    """Return the stretch of a sentence that can hold the event's dates."""
    match = HAZARD_RE.search(text)
    if not match:
        return ""
    tail = GLUED_ORDINAL_RE.sub(r"\1\2 ", text[match.end():])
    stop = EVENT_STOP_RE.search(tail)
    return tail[: stop.start()] if stop else tail


def resolve_dates(window: str) -> tuple[list[str], list[tuple[int, int | None]]]:
    """Read the dates in a window as (exact, coarse).

    Acts write a date once and share its parts leftwards: "les 6, 7 et 8 juin
    2016" gives three days one month and one year, and "du 14 au 16 juillet et
    le 24 juillet 2021" gives three dates one year. So the atoms are walked
    right to left, each carrying the month and year it inherits to its left.

    ``exact`` holds the ISO dates the act states to the day. ``coarse`` holds
    the (year, month) of what it states only to the month or the year, which
    the caller widens to a period boundary.
    """
    atoms: list[tuple[int | None, int | None, int | None]] = []
    for match in DATE_ATOM_RE.finditer(window):
        found = match.groupdict()
        day = found["d1"] or found["d2"] or found["d4"]
        month = found["m1"] or found["m2"] or found["m3"] or found["m4"]
        year = found["y1"] or found["y3"] or found["y4"]
        atoms.append((
            int(day) if day else None,
            FRENCH_MONTHS.get(month.lower()) if month else None,
            int(year) if year else None,
        ))

    exact: list[str] = []
    coarse: list[tuple[int, int | None]] = []
    month: int | None = None
    year: int | None = None
    for day, atom_month, atom_year in reversed(atoms):
        year = atom_year or year
        month = atom_month or month
        if year is None:
            continue
        if day and month:
            exact.append(f"{year:04d}-{month:02d}-{day:02d}")
        else:
            coarse.append((year, month))
    return exact, coarse


def period_bounds(coarse: list[tuple[int, int | None]]) -> tuple[str, str]:
    """Widen month- or year-precision periods to the days that bound them.

    "d'août 2016 à juin 2017" becomes 2016-08-01 .. 2017-06-30. The widening is
    the act's own period, not a guess at when the hazard actually started and
    stopped, so anything derived from these two columns is only as precise as
    the act was.
    """
    starts: list[str] = []
    ends: list[str] = []
    for year, month in coarse:
        first, last = (month, month) if month else (1, 12)
        starts.append(f"{year:04d}-{first:02d}-01")
        ends.append(f"{year:04d}-{last:02d}-{calendar.monthrange(year, last)[1]:02d}")
    return (min(starts), max(ends)) if starts else ("", "")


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
