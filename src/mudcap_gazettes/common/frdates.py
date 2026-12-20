"""Read French dates as the gazettes write them.

Both gazettes write dates in French prose, and share their parts leftwards:
"les 6, 7 et 8 juin 2016" gives three days of one month and one year; "du 1er
janvier 2019 au 31 décembre 2019" gives two. :func:`resolve_dates` reads such a
stretch into the days it states and the coarser periods (a month, a year) it
names, and :func:`bounds` turns them into a first and last day.
"""

import calendar
import re

FRENCH_MONTHS = {
    "janvier": 1,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
}

MONTHS_ALT = "|".join(FRENCH_MONTHS)

# The site renders ordinals glued to the next word: "du 1eroctobre 2023",
# "les 1eret 2 août 2024".
GLUED_ORDINAL_RE = re.compile(r"(\d)(er|re|ère)(?=[a-zà-ÿ])", re.IGNORECASE)

# One date, however much of it is written down. Longest form first: alternation
# is leftmost-first, so "6 juin 2016" must be tried before "6" alone.
DATE_ATOM_RE = re.compile(
    rf"(?P<d1>\d{{1,2}})(?:er)?\s+(?P<m1>{MONTHS_ALT})\s+(?P<y1>\d{{4}})"
    rf"|(?P<d2>\d{{1,2}})(?:er)?\s+(?P<m2>{MONTHS_ALT})"
    rf"|(?P<m3>{MONTHS_ALT})\s+(?P<y3>\d{{4}})"
    rf"|(?P<m4>{MONTHS_ALT})"
    rf"|(?P<d4>\d{{1,2}})(?:er)?(?=\s*(?:,|et\b|au\b|jusqu|$))"
    rf"|(?P<y4>(?:19|20)\d{{2}})",
    re.IGNORECASE,
)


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
        day_text = found["d1"] or found["d2"] or found["d4"]
        month_text = found["m1"] or found["m2"] or found["m3"] or found["m4"]
        year_text = found["y1"] or found["y3"] or found["y4"]
        atoms.append(
            (
                int(day_text) if day_text else None,
                FRENCH_MONTHS.get(month_text.lower()) if month_text else None,
                int(year_text) if year_text else None,
            )
        )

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


def bounds(window: str) -> tuple[str, str, str]:
    """Return the first and last day a stretch of text states, and how precisely.

    Days stated anywhere win over months or years stated anywhere; a stretch
    that names only months or years is widened to their first and last day.

    Parameters
    ----------
    window
        Text holding the dates, e.g. "du 5 au 6 novembre 2000".

    Returns
    -------
    tuple of str
        ``(start, end, precision)`` with ISO dates and precision ``"day"`` or
        ``"period"``, or three empty strings when no date is found.
    """
    exact, coarse = resolve_dates(GLUED_ORDINAL_RE.sub(r"\1\2 ", window))
    if exact:
        return min(exact), max(exact), "day"
    start, end = period_bounds(coarse)
    return (start, end, "period") if start else ("", "", "")
