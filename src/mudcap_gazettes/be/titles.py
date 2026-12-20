"""Read what an act is from its title: dates, hazards, regime and category.

Every function here works on the one-line title of the search results, so the
whole corpus can be classified before any act page is fetched.
"""

import re

from mudcap_gazettes.common.frdates import FRENCH_MONTHS


def parse_french_date(text: str) -> tuple[int, int, int] | None:
    """Parse '1er juillet 2022' / '06 février 1985' into (year, month, day)."""
    match = re.match(r"\s*(\d{1,2})(?:er)?\s+([^\W\d_]+)\s+(\d{4})", text)
    if not match:
        return None
    month = FRENCH_MONTHS.get(match.group(2).lower())
    if month is None:
        return None
    return int(match.group(3)), month, int(match.group(1))


def to_iso_date(text: str) -> str:
    """Convert '1er juillet 2022' to '2022-07-01'.

    Returns the original string when it cannot be parsed, so an unexpected
    date format shows up in the output instead of silently becoming empty.
    """
    parsed = parse_french_date(text)
    if parsed is None:
        return text
    year, month, day = parsed
    return f"{year:04d}-{month:02d}-{day:02d}"


MONTHS_FR = (
    "janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|"
    "novembre|décembre"
)

# Titles start with the promulgation date, followed by a separator whose shape
# varies over the years: ". - ", " - ", ".   " or just spaces.
TITLE_DATE_RE = re.compile(
    rf"^\s*(\d{{1,2}}(?:er)?\s+(?:{MONTHS_FR})\s+\d{{4}})\s*[.\-–—\s]*",
    re.IGNORECASE,
)


# Hazard vocabulary observed in the titles, mapped to EM-DAT-style types.
# The keys are matched verbatim against the title; keep them lowercase.
#
# Judgment calls worth knowing about:
#  - heavy-rain terms all map to "Flood": these acts compensate water damage,
#    and Wallonia routinely pairs them with "inondations" in the same title.
#  - "période estivale exceptionnelle" maps to "Extreme temperature", not
#    "Drought": the act deliberately avoids the word "sécheresse", which the
#    same governments use explicitly whenever drought is what they mean.
HAZARD_TYPES = {
    # Flood
    "inondations": "Flood",
    "inondation": "Flood",
    "pluies abondantes et persistantes": "Flood",
    "pluies abondantes": "Flood",
    "pluies diluviennes": "Flood",
    "fortes pluies": "Flood",
    # Federal-era wording (royal decrees, 1978-2016). The regional governments
    # settled on "pluies abondantes"; the federal drafters used these instead,
    # and "pluies intenses" alone carries 13 acts between 1998 and 2007. Same
    # rule as above: heavy-rain terms compensate water damage, so they are Flood.
    "pluies intenses": "Flood",
    "pluies violentes": "Flood",
    "pluies orageuses": "Flood",
    # Matches "trombe d'eau" and "trombes d'eau" without depending on which
    # apostrophe the gazette used in a given year.
    "trombe": "Flood",
    # Storm
    "tornades": "Storm",
    "tornade": "Storm",
    # Thunderstorms, federal era. Deliberately not the bare singular "orage",
    # which would also match inside "orageuses" and steal "pluies orageuses".
    "violents orages": "Storm",
    "orages": "Storm",
    "tempêtes de grêle": "Storm",
    "chutes de grêlons": "Storm",
    "grêle": "Storm",
    "vents de tempête": "Storm",
    "vents violents à caractère local": "Storm",
    "vents violents": "Storm",
    "rafales à caractère local": "Storm",
    "rafales": "Storm",
    "tempête": "Storm",
    # Drought
    "grave sécheresse": "Drought",
    "sécheresse": "Drought",
    # Extreme temperature
    "période estivale exceptionnelle": "Extreme temperature",
    "période de gel": "Extreme temperature",
    "gelées": "Extreme temperature",
    "gel": "Extreme temperature",
    # Snow load, two 2011 decrees on December 2010. Filed with the other severe
    # winter conditions rather than under Storm, matching EM-DAT's placement.
    # Written singular so it also matches "fortes chutes de neiges".
    "chutes de neige": "Extreme temperature",
    # Landslide
    "affaissement et le glissement de terrain": "Landslide",
    "glissement de terrain": "Landslide",
    "chute de rocher": "Landslide",
    # Earthquake
    "tremblement de terre": "Earthquake",
}

# Python's alternation is leftmost-first, not leftmost-longest, so the longest
# terms must come first: otherwise "grêle" would shadow "tempêtes de grêle" and
# "vents violents" would shadow "vents violents à caractère local".
HAZARD_RE = re.compile(
    "|".join(re.escape(term) for term in sorted(HAZARD_TYPES, key=len, reverse=True)),
    re.IGNORECASE,
)


def extract_hazards(title: str) -> tuple[str, str]:
    """Extract hazards from a title as (verbatim_terms, normalized_types).

    Both are ';'-joined and deduplicated, since a single act often covers
    several hazards ("les pluies abondantes, les inondations et les chutes de
    grêlons"). Terms keep their order of appearance in the title; types are
    sorted alphabetically so that a given combination gets a single label
    whatever the order the act names them in. Returns empty strings for the
    purely administrative acts that name no hazard at all.
    """
    terms: list[str] = []
    types: list[str] = []
    for match in HAZARD_RE.finditer(title):
        term = match.group(0)
        key = term.lower()
        if key in (t.lower() for t in terms):
            continue
        terms.append(term)
        hazard_type = HAZARD_TYPES[key]
        if hazard_type not in types:
            types.append(hazard_type)
    return ";".join(terms), ";".join(sorted(types))


# ---------------------------------------------------------------------------
# What the act is, and under which regime
# ---------------------------------------------------------------------------

# The compensation regime the act places the event under. These are not
# synonyms: 'agricole' indemnifies crop and livestock loss to farmers,
# 'publique' indemnifies damage to private property, and the unqualified form
# is the Flemish regime that replaced the federal law in 2019 and dropped the
# qualifier. Ordered longest phrase first; the leftmost match in the title wins.
CALAMITY_TYPES = (
    (
        re.compile(r"calamités?\s+naturelles?\s+publiques?", re.IGNORECASE),
        "calamité naturelle publique",
    ),
    (re.compile(r"calamités?\s+agricoles?", re.IGNORECASE), "calamité agricole"),
    (re.compile(r"calamités?\s+publiques?", re.IGNORECASE), "calamité publique"),
    # Unqualified, but only where the act is actually placing an event under
    # it. A title that merely mentions "en matière de calamité naturelle, de
    # sécurité routière, de travaux publics" is naming a budget heading.
    (
        re.compile(
            r"(?:comme|en tant que)\s+calamités?\b"
            r"(?!\s+(?:naturelle|publique|agricole))",
            re.IGNORECASE,
        ),
        "calamité",
    ),
)


def extract_calamity_type(title: str) -> str:
    """Name the compensation regime an act places its event under."""
    best: tuple[int, str] | None = None
    for pattern, label in CALAMITY_TYPES:
        match = pattern.search(title)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), label)
    return best[1] if best else ""


# What the act does, read from the first verb in its title - which is always
# the act's own: "modifiant l'arrêté ... considérant comme une calamité
# publique ..." amends, it does not recognise.
#
# 'reconnaissant' and 'considérant' are collapsed: they are drafting-era
# vocabulary for the same operation, not a distinction. The categories that do
# matter are the follow-ups - an amendment and an extension both attach to an
# earlier act, so the rows carrying them are not separate events and must not
# be counted as such.
ACT_CATEGORIES = {
    "reconnaissant": "recognition",
    "considérant": "recognition",
    "assimilant": "recognition",
    "visant à reconnaître": "recognition",
    "étendant": "extension",
    # Federal-era wording of the same operation; longer than "portant", so the
    # alternation below tries it first.
    "portant élargissement": "extension",
    "modifiant": "amendment",
    "insérant": "amendment",
    "complétant": "amendment",
    "remplaçant": "amendment",
    "abrogeant": "amendment",
    "portant": "procedural",
    "relatif": "procedural",
    "réglant": "procedural",
    "dérogeant": "procedural",
    "instituant": "procedural",
    "fixant": "procedural",
    "octroyant": "procedural",
    "déterminant": "procedural",
}

# Longest first, so "visant à reconnaître" is not shadowed by a shorter verb.
ACT_CATEGORY_RE = re.compile(
    "|".join(re.escape(verb) for verb in sorted(ACT_CATEGORIES, key=len, reverse=True)),
    re.IGNORECASE,
)

# A decree issuing the official German translation of another decree quotes the
# source decree's title in full, verb included — so the verb search finds
# "considérant" and files a translation as a fresh recognition. Nine acts in the
# federal era do this, seven of them reading as recognitions, each one a
# duplicate of an event already counted. Checked before the verb search.
TRANSLATION_RE = re.compile(r"traduction officielle", re.IGNORECASE)


def extract_act_category(title: str) -> str:
    """Classify what an act does, from the first verb of its title."""
    if TRANSLATION_RE.search(title):
        return "translation"
    match = ACT_CATEGORY_RE.search(title)
    return ACT_CATEGORIES[match.group(0).lower()] if match else ""


def split_title(title: str) -> tuple[str, str]:
    """Split a list-item title into (promulgation_date, clean_title).

    The promulgation date is the date the act was signed, as opposed to the
    date the gazette issue was published. Returns an empty date and the title
    stripped of leading punctuation when no date prefix is present.
    """
    match = TITLE_DATE_RE.match(title)
    if not match:
        return "", title.lstrip(" .-–—")
    return match.group(1), title[match.end() :].lstrip(" .-–—")
