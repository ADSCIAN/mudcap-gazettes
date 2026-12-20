"""
Scrape "calamité" (calamity) publications from the Moniteur Belge / Belgisch Staatsblad
official gazette search results (ejustice.just.fgov.be) and export to CSV.

Usage:
    python scrape_moniteur.py [output.csv]
"""

import calendar
import csv
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urljoin

import requests
from bs4 import BeautifulSoup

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

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fr-BE,fr;q=0.9",
}

ELI_BASEURL = "https://www.ejustice.just.fgov.be/eli/arrete/"
SITE_ROOT = "https://www.ejustice.just.fgov.be"

# The gazette server is slow and drops connections regularly, and a full run
# makes one request per record, so responses are cached on disk and every
# request is retried with a growing pause.
CACHE_DIR = Path(".cache")
REQUEST_PAUSE = 1.0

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

# Texts published before this date exist only as scanned PDF images.
ELECTRONIC_SINCE = (1997, 6, 1)


def load_dotenv(path: str = ".env") -> None:
    """Load KEY=VALUE lines from a .env file into the environment.

    Kept dependency-free on purpose. The file wins over an already-exported
    variable of the same name: a stale MISTRAL_API_KEY left in the shell would
    otherwise silently shadow the one written to .env.
    """
    env_file = Path(path)
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ[key.strip()] = value.strip().strip("\"'")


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


SESSION = requests.Session()


def http_get(url: str, tries: int = 5, timeout: int = 60) -> requests.Response:
    """GET with retries and a growing pause between attempts.

    Note: document pages are served with a 404 status even when they carry the
    full text, so the status code is deliberately not raised on.
    """
    last_error: Exception | None = None
    for attempt in range(tries):
        try:
            response = SESSION.get(url, headers=HEADERS, timeout=timeout)
            response.encoding = "iso-8859-1"
            return response
        except requests.RequestException as error:
            last_error = error
            time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"giving up on {url}") from last_error


def cached_get(url: str) -> str:
    """Fetch a page, reusing a previously cached copy when there is one."""
    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if path.exists():
        return path.read_text(encoding="utf-8")
    text = http_get(url).text
    path.write_text(text, encoding="utf-8")
    time.sleep(REQUEST_PAUSE)
    return text


def build_query_url(baseurl: str = BASEURL, page: int = 1, params: dict = PARAMS) -> str:
    """URL-encode params and build the query url for a given page.

    Note: this site expects non-ASCII query values encoded as Latin-1 (ISO-8859-1)
    percent-escapes rather than UTF-8, e.g. 'é' -> %E9 instead of %C3%A9.
    Using the wrong encoding silently returns zero results instead of an error.
    """
    full_params = dict(params)
    full_params["page"] = page
    query = urlencode(full_params, encoding="latin-1")
    return baseurl + query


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
# Geographic scope
#
# The scope of a calamity is never in the title: it is the object of a single
# enacting sentence whose wording has been stable across four decades of acts.
# Extraction is therefore two rule-based stages - locate the clause, then split
# it - and both stages return slices of the source string, so the names are
# verbatim by construction rather than by promise. That matters because the
# longest list in the corpus holds 251 communes: a silently dropped item would
# be invisible. A model is used only for clauses the rules cannot parse, and
# even then every name it returns is checked back against the act.
# ---------------------------------------------------------------------------

ORDINAL_FIX_RE = re.compile(r"(\d)\s*\n\s*(er|re|ère|ere)\b")


def normalise(text: str) -> str:
    """Tidy an act for clause matching, keeping its line structure intact.

    Line breaks are load-bearing here: several acts separate the communes of a
    list by nothing else ("Province de Brabant wallon :\\nBraine-le-Château\\n
    Grez-Doiceau"), so only horizontal whitespace is collapsed. Ordinals split
    across lines by the site ("Article 1\\ner\\n.") are rejoined, since every
    pattern below is anchored on an article number. Only this working copy is
    normalised; the text column keeps the act exactly as published.
    """
    text = re.sub(r"[^\S\n]+", " ", text)
    text = ORDINAL_FIX_RE.sub(r"\1\2", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


# Enacting markers are capitalised in the gazette ("Art. 2.", "Article 1er"),
# while cross-references to other acts are not ("conformément à l'article 3"),
# so this split is deliberately case-sensitive. No word boundary after the
# number: it would fail on "Article 1er", which is how every act opens.
ARTICLE_SPLIT_RE = re.compile(r"(?=\b(?:Article\s+\d+|Art\.\s*\d+|Annexe\b))")


def split_articles(text: str) -> list[str]:
    """Split an act into its numbered articles and its annexes.

    The first chunk is whatever precedes Article 1: the preamble, whose
    "Considérant que ... sur le territoire des communes de ..." recitals name
    places the act does not necessarily go on to recognise.
    """
    return [part.strip() for part in ARTICLE_SPLIT_RE.split(text) if part.strip()]


ENACTING_RE = re.compile(r"^(?:Article\s+\d|Art\.\s*\d|Annexe\b)")


# Frames that introduce the geographic scope, most specific first. The
# delimitation frame is the operative one and wins whenever it is present:
# Flemish acts open by naming the whole region ("sur le territoire de la Région
# flamande") before narrowing to a commune list two articles further down.
SCOPE_FRAMES = (
    (
        "delimitation",
        re.compile(
            # "L'étendue temporelle et géographique de cette calamité ..."
            r"(?:étendue|zone)\s+(?:\w+\s+et\s+)?géographique\b[^:.]{0,200}?"
            r"\b(?:couvre|limitée?s?|étendues?|comprend|s['’]étend)\b",
            re.I,
        ),
    ),
    ("territory", re.compile(r"\bsur\s+le\s+territoire\b", re.I)),
    # Last resort: the article that recognises the event names the places it
    # struck without a separate delimitation article. It describes the event
    # rather than the recognised scope, so it only counts when nothing else does.
    (
        "touched",
        re.compile(
            r"\bayant\s+touché\b(?:\s+(?:partiellement|totalement|ou|et))*", re.I
        ),
    ),
    # Smaller acts name the single place inline, with no noun to anchor on:
    # "Les pluies ... qui ont eu lieu le 27 juillet 2018 à Alveringem sont
    # considérées comme une calamité publique."
    (
        "located",
        re.compile(
            r"\b(?:ont\s+eu\s+lieu|se\s+sont\s+produites?|survenues?)\b"
            r"[^.]{0,80}?\sà\s",
            re.I,
        ),
    ),
)

# Some acts hold their commune list in an annex instead of in the article.
ANNEX_REF_RE = re.compile(
    r"liste des communes[^.]{0,120}?(?:en|à l['’])\s*annexe", re.I
)

# Acts that only edit another act's commune list ("les mots « X » sont
# remplacés par ..."). They carry geographic language but no scope of their own,
# and reading one standalone would be meaningless.
AMENDMENT_RE = re.compile(
    # The marker sits just after "Article 1er.", not at the head of the act.
    r"Article\s+\d+\w*\s*\.?\s*(?:Dans|A|À)\s+l['’]article\b|"
    r"sont apportées les modifications suivantes|"
    r"il est inséré un article|"
    r"les mots\s+«",
    re.I,
)
# An annex bullets its list as often as it numbers it.
ANNEX_LIST_RE = re.compile(r"^Annexe\b.{0,400}?(?:\d{1,3}\.|[-–—])\s*[A-ZÉÈÀÂÜ]", re.S)

# Strong signals that an act delimits a territory at all. Used to tell "this act
# has no geography" apart from "this act has geography we failed to read", which
# must never look the same in the output.
GEO_HINT_RE = re.compile(
    r"(?:étendue|zone)\s+géographique|liste des communes|"
    r"territoire\s+(?:de\s+la|des)\s+(?:commune|ville)",
    re.I,
)


def find_scopes(text: str) -> tuple[list[str], str]:
    """Return (scope_clauses, frame_name), or ([], '') when the act names none.

    Only enacting articles are searched: the preamble recites places that were
    merely claimed, and an act routinely refuses part of what it recites. Every
    article matching the winning frame is returned, because a single act can
    delimit several events one article apart ("Art. 2 ... la calamité du 3
    septembre ... Art. 4 ... la calamité du 13 septembre").
    """
    articles = [a for a in split_articles(text) if ENACTING_RE.match(a)]
    if ANNEX_REF_RE.search(text):
        annexes = [a for a in articles if ANNEX_LIST_RE.match(a)]
        if annexes:
            return annexes, "annex"
    for frame, pattern in SCOPE_FRAMES:
        clauses = []
        for article in articles:
            match = pattern.search(article)
            if match:
                clauses.append(cut_sentence(article[match.end():]))
        if clauses:
            return clauses, frame
    return [], ""


# A clause laid out as prose holds a single sentence. Recent Walloon acts name
# the recognised communes and then, in the very next sentence of the same
# article, the ones whose claim was refused ("Sur le territoire d'X et Y, les
# demandes ne sont pas accueillies"), so the clause has to stop at the full stop.
SENTENCE_END_RE = re.compile(r"(?<=[a-zéèêà])\.\s+(?=[A-ZÉÈ])")


def cut_sentence(clause: str) -> str:
    """Keep the first sentence of a clause that is laid out as prose.

    Anything that looks like a list is left whole: a list numbers its items,
    separates them with semicolons, or puts them on their own lines, and each
    of those shapes carries full stops that end no sentence.
    """
    if ORDINAL_ITEM_RE.search(clause) or ";" in clause or clause.count("\n") >= 2:
        return clause
    match = SENTENCE_END_RE.search(clause)
    return clause[: match.start()] if match else clause


# A scope that covers a whole entity without enumerating anything inside it.
WHOLE_TERRITORY_RE = re.compile(
    r"l['’]entièreté du territoire \w+|tout(?:es)? les provinces \w+|"
    r"(?:la )?R(?:é|e)gion (?:flamande|wallonne|de Bruxelles-Capitale)|"
    r"(?:le )?territoire (?:flamand|wallon)|la forêt wallonne",
    re.I,
)

# Acts that delimit by pointing at a list held by another authority rather than
# by naming communes. That is not the same as naming none: read as "no location"
# it would look like a nationwide event.
BY_REFERENCE_RE = re.compile(
    r"reconnues?\s+comme\s+sinistrées?|déterminées?\s+par\s+le\s+Ministre", re.I
)

# The three list shapes the gazette uses, plus the signature block that follows
# an annex and would otherwise be swallowed as a final list item.
ORDINAL_ITEM_RE = re.compile(r"\d{1,3}°\s*")
NUMBERED_ITEM_RE = re.compile(r"(?:(?<=\s)|^)\d{1,3}\.\s+")
SUB_COMMUNE_RE = re.compile(r"\s+de\s+la\s+(?:commune|ville)\s+d[eu’']\s*", re.I)
CLAUSE_TAIL_RE = re.compile(
    r"\s(?:Vu pour être annex|Le Ministre|Le Vice-Président|tels? que défini|"
    r"(?:sont|est|ont\s+été)\s+(?:considéré|reconnu|assimilé)|"
    r"(?:Namur|Bruxelles|Liège|Jambes), le\b).*\Z",
    re.S,
)

# Connectives and nouns sitting between the frame and the first name
# ("... est limitée au territoire des communes de X"). Stripped only from the
# head of the clause, never from an item: "Le Roeulx" and "La Louvière" are
# commune names in their own right.
LEAD_WORDS = {
    "a", "annexe", "au", "aux", "ce", "cette", "ci-apres", "ci-après", "commune",
    "communes", "comprend", "couvre", "d", "dans", "de", "des", "dont", "du",
    "en", "est", "et", "figure", "figurent", "impactees", "impactées", "l", "la",
    "le", "les", "limite", "limitee", "limitees", "limité", "limitée", "limitées",
    "liste", "nom", "noms", "par", "province", "provinces", "quartier",
    "quartiers", "qui", "region", "regions", "région", "régions", "section",
    "sections", "sont", "sur", "suivant", "suivante", "suivantes", "suivants",
    "territoire", "territoires", "ville", "villes", "à",
}

# Articles that are also the first word of a commune name: "La Louvière",
# "Le Roeulx", "La Panne", "Les Bons Villers".
LEAD_ARTICLES = {"l", "la", "le", "les"}

LEAD_TOKEN_RE = re.compile(r"^[^\S\n]*(\S+)")


def strip_lead(line: str) -> str:
    """Drop the run of connectives that precedes the first name on a line."""
    while True:
        match = LEAD_TOKEN_RE.match(line)
        if not match:
            return line.strip()
        token = match.group(1)
        bare = token.strip(".,:;'’").lower()
        if not (token.isdigit() or bare in LEAD_WORDS):
            return line.strip()
        # "de la commune de X" is a frame, "de La Louvière" is a name: an
        # article followed by a capital belongs to the name that follows it.
        rest = line[match.end():]
        if bare in LEAD_ARTICLES and re.match(r"\s*[A-ZÉÈÀÂÎÔÛÜÇ]", rest):
            return line.strip()
        line = rest


# Elided articles in front of a single item ("Forest et d'Uccle"). Deliberately
# narrow: it must not touch "La Louvière" or "Le Roeulx".
ITEM_LEAD_RE = re.compile(
    r"^\s*[-–—]?\s*(?:et\s+)?(?:d['’]|de\s+la\s+|de\s+|du\s+|des\s+)", re.I
)


def clean_item(item: str) -> str:
    """Trim one split item down to the bare name."""
    item = strip_lead(item).strip(" «» ")
    return ITEM_LEAD_RE.sub("", item).strip(" .,;:-–—«» ").strip()


# Sub-headings that group a list by province or arrondissement. They are not
# places the act recognises, they are the shelves the communes are filed on.
# Tested on the raw item, before any trimming: "Province de Hainaut" survives
# trimming as "Hainaut", which is indistinguishable from a name.
HEADER_RE = re.compile(
    r"^[\s\-–—]*(?:provinces?|arrondissements?|r(?:é|e)gions?)\b", re.I
)


def cut_head(clause: str) -> str:
    """Drop what introduces a list, keeping what the list holds.

    Only the first line is stripped. What follows is left byte for byte,
    because in a province-grouped list the line breaks are the only thing
    separating one commune from the next.
    """
    if ":" in clause:
        clause = clause.split(":", 1)[1]
    head, newline, rest = clause.partition("\n")
    return strip_lead(head) + newline + rest


def split_names(clause: str) -> list[str]:
    """Split a scope clause into the individual place names it enumerates.

    Top level first: acts number their groups either "1°" or, in an annex,
    "1.". Each group is then split on its own separator, because a group can
    carry its own heading and its own shape - Flemish acts write
    "1° le 1er août 2024 : Bertem, Boutersem, ..." and Walloon ones
    "1° province de Namur : - Anhée ; - Dinant ;".
    """
    clause = cut_head(CLAUSE_TAIL_RE.sub("", clause))
    if ORDINAL_ITEM_RE.search(clause):
        groups = ORDINAL_ITEM_RE.split(clause)[1:]
    elif NUMBERED_ITEM_RE.search(clause):
        groups = NUMBERED_ITEM_RE.split(clause)[1:]
    else:
        groups = [clause]

    names = []
    for group in groups:
        names.extend(split_group(group))
    return names


def split_outside_parens(chunk: str) -> list[str]:
    """Split on commas and 'et', but never inside parentheses.

    Acts list a commune together with its sections in a parenthetical
    ("Beaumont (sections de Leugnies, Strée et Thirimont)"); splitting inside it
    would leave unbalanced fragments that read as places but are not.
    """
    parts: list[str] = []
    current: list[str] = []
    depth = index = 0
    while index < len(chunk):
        char = chunk[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if depth == 0:
            if char == ",":
                parts.append("".join(current))
                current = []
                index += 1
                continue
            # 'et' is matched lowercase only, so it cannot cut
            # "Court-Saint-Etienne" in two.
            if chunk.startswith("et", index) and not (
                index and chunk[index - 1].isalpha()
            ) and not chunk[index + 2: index + 3].isalpha():
                parts.append("".join(current))
                current = []
                index += 2
                continue
        current.append(char)
        index += 1
    parts.append("".join(current))
    return parts


# "Beaumont (sections de Leugnies, Strée et Thirimont)" names a commune and the
# three sections of it that the act recognises. "Tubize (Clabecq)" and "Amel
# (Amblève)" are not that: they are the commune's own disambiguating suffix, and
# they have to stay whole.
SECTIONS_OF_RE = re.compile(
    r"\s*([^()]+?)\s*\(\s*sections?\s+d[eu'’]\s*(.+?)\)?\s*$", re.I
)


def split_parenthetical(item: str) -> list[str]:
    """Separate a commune from the sections of it listed in parentheses."""
    match = SECTIONS_OF_RE.match(item)
    if not match:
        return [item]
    return [match.group(1)] + split_outside_parens(match.group(2))


def split_group(group: str) -> list[str]:
    """Split one group of a scope clause into names.

    Separators are applied from coarsest to finest - line, semicolon, comma -
    rather than picked, because they nest: a province-grouped list puts one
    name per line, a flat list wraps several comma-separated names onto the
    same line, and both occur in the corpus.
    """
    names = []
    for line in group.split("\n"):
        for chunk in line.split(";"):
            if ":" in chunk:
                # "Ath : toutes les sections de la commune" names Ath, and
                # "- Beauvechain : 29 et 30 juin 2021" names Beauvechain; but
                # "Province de Hainaut :" and "1° le 2 août 2024 : Deinze" name
                # what follows. Whichever side is a place decides.
                before, _, after = chunk.partition(":")
                labelled = "" if HEADER_RE.match(before) else clean_item(before)
                chunk = labelled if is_place_name(labelled) else after
            for item in split_outside_parens(chunk):
                if HEADER_RE.match(item):
                    continue
                for piece in split_parenthetical(item):
                    # "la section de Corenne de la commune de Florennes" names
                    # two places, at two different levels.
                    for part in SUB_COMMUNE_RE.split(piece):
                        name = clean_item(part)
                        if name:
                            names.append(name)
    return names


# A place name starts with a capital and carries no digits. Commune names in
# this corpus include "Braine-l'Alleud", "Ham-sur-Heure-Nalinnes" and
# "Büllingen (Bullange)", so punctuation and parentheses have to survive.
NAME_RE = re.compile(r"^[A-ZÉÈÊÀÂÎÔÛÜÇ][^\d]{1,59}$")
NAME_STOPWORDS = (
    "arrêté", "arrete", "décret", "decret", "ministre", "article", "calamité",
    "calamite", "dommage", "gouvernement", "présent", "present", "conformément",
    "annexé", "annexe", "loi du", "règlement", "reglement",
    # Legislative furniture that reads like a proper noun once trimmed
    # ("Code de droit économique", "Sous le titre « Province de Limbourg").
    "code de", "titre", "alinéa", "alinea", "paragraphe", "phrase", "membre de",
    # A finite verb means the split landed inside a sentence, not on a name.
    " est ", " sont ", " a été", " ont ",
)


def is_place_name(name: str) -> bool:
    """Reject prose that survived the split, so junk cannot enter the column."""
    if not NAME_RE.match(name):
        return False
    lowered = name.lower()
    return not any(word in lowered for word in NAME_STOPWORDS)


def classify_level(clauses: list[str]) -> str:
    """Name the finest administrative level the act delimits on.

    Read from what introduces the names, with the closing prose cut off first:
    an act that goes on to invoke "le décret ... en Région flamande" is not
    thereby delimiting a region. Stays empty when nothing says.
    """
    head = " ".join(CLAUSE_TAIL_RE.sub("", c)[:200] for c in clauses).lower()
    if "quartier" in head:
        return "quartier"
    if "section" in head:
        return "section"
    if "commune" in head or "ville" in head:
        return "commune"
    if "province" in head:
        return "province"
    if "région" in head or "region" in head or "territoire" in head:
        return "region"
    return ""


LOCATION_COLUMNS = (
    "location_terms",
    "location_level",
    "location_scope",
    "location_method",
)


def extract_locations(text: str) -> tuple[dict[str, str], list[str]]:
    """Extract the geographic scope of one act.

    Returns the location columns plus the fragments that were split out of the
    clause but rejected as prose. Those rejects are the drift signal: they are
    what a new drafting style looks like before anyone notices it.

    ``location_scope`` is never blank. 'unparsed' is the safety valve - the act
    delimits a territory but the frames did not read it - and it is what the
    model fallback and the end-of-run report both key on.
    """
    empty = dict.fromkeys(LOCATION_COLUMNS, "")
    empty["location_scope"] = "none"
    if not text.strip():
        return empty, []

    clean = normalise(text)
    # Checked before the frames, not after: an act that edits another act's
    # commune list quotes enough of it to match a frame, and what it quotes is
    # an addition or a deletion, not a scope. Its geography is only meaningful
    # against the act it amends.
    if AMENDMENT_RE.search(clean):
        return {**empty, "location_scope": "amendment"}, []

    clauses, frame = find_scopes(clean)
    if not clauses:
        if GEO_HINT_RE.search(clean):
            return {**empty, "location_scope": "unparsed"}, []
        return empty, []

    level = classify_level(clauses)
    columns = {"location_level": level, "location_method": frame}

    names, rejects = [], []
    for clause in clauses:
        # A clause delimited by reference to another authority's list names no
        # place of its own; splitting it would only yield its region.
        if BY_REFERENCE_RE.search(clause):
            continue
        for candidate in split_names(clause):
            (names if is_place_name(candidate) else rejects).append(candidate)

    seen: set[str] = set()
    unique = [n for n in names if not (n.lower() in seen or seen.add(n.lower()))]
    if unique:
        return {
            **columns,
            "location_terms": ";".join(unique),
            "location_scope": "enumerated",
        }, rejects

    # Order matters below: an act delimited by reference also names its region,
    # and would otherwise read as region-wide.
    if any(BY_REFERENCE_RE.search(clause) for clause in clauses):
        return {**columns, "location_terms": "", "location_scope": "by-reference"}, []

    for clause in clauses:
        whole = WHOLE_TERRITORY_RE.search(clause[:120])
        if whole:
            return {
                **columns,
                "location_terms": whole.group(0).strip(),
                "location_level": level or "region",
                "location_scope": "whole-territory",
            }, []
    return {**columns, "location_terms": "", "location_scope": "unparsed"}, rejects


# ---------------------------------------------------------------------------
# Model fallback, for clauses the frames above do not cover
# ---------------------------------------------------------------------------

LLM_MODEL = "mistral-small-latest"
LLM_PAUSE = 1.2  # the free tier allows roughly one request per second

LOCATION_PROMPT = (
    "Tu extrais la portée géographique d'un arrêté belge relatif à une calamité.\n"
    "Recopie chaque nom de lieu EXACTEMENT tel qu'il apparaît dans le texte : "
    "sans corriger l'orthographe, sans traduire, sans en omettre aucun.\n"
    "scope : 'enumerated' si le texte nomme des lieux ; 'whole-territory' s'il "
    "vise un territoire entier sans le détailler ; 'by-reference' s'il renvoie à "
    "une liste établie ailleurs ; 'none' s'il ne délimite aucune zone.\n"
    "level : le niveau administratif visé (commune, section, province, region).\n\n"
    "Texte :\n"
)


def _location_schema():
    """Build the response model, or None when pydantic is not installed."""
    try:
        from typing import Literal

        from pydantic import BaseModel
    except ImportError:
        return None

    class ActLocations(BaseModel):
        scope: Literal["enumerated", "whole-territory", "by-reference", "none"]
        level: Literal["commune", "section", "province", "region", ""]
        names: list[str]

    return ActLocations


def llm_locations(text: str) -> dict[str, str] | None:
    """Read the scope of an act the rules could not parse.

    Only the articles carrying geographic language are sent, never the whole
    act. Every name that comes back must appear verbatim in the act or it is
    dropped: the schema constrains the shape of the answer, not its fidelity to
    the source, and a model asked for a long list will quietly normalise or skip
    entries. Returns None when the fallback is unavailable or the call fails,
    which leaves the record flagged 'unparsed' rather than silently empty.
    """
    schema = _location_schema()
    if schema is None:
        return None

    load_dotenv()
    api_key = os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        return None

    clean = normalise(text)
    excerpt = "\n".join(
        article
        for article in split_articles(clean)
        if ENACTING_RE.match(article)
        and re.search(
            r"\bcommunes?\b|\bvilles?\b|\bprovinces?\b|\bterritoire\b", article, re.I
        )
    )[:12000]
    if not excerpt:
        return None

    CACHE_DIR.mkdir(exist_ok=True)
    cache_file = CACHE_DIR / f"loc_{hashlib.sha1(excerpt.encode()).hexdigest()}.json"
    if cache_file.exists():
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    else:
        try:
            from mistralai.client import Mistral

            response = Mistral(api_key=api_key).chat.parse(
                model=LLM_MODEL,
                messages=[{"role": "user", "content": LOCATION_PROMPT + excerpt}],
                response_format=schema,
                temperature=0,
            )
            data = response.choices[0].message.parsed.model_dump()
        except Exception as error:  # network, auth, quota or schema problems
            print(f"  location fallback failed: {error}", file=sys.stderr)
            return None
        cache_file.write_text(json.dumps(data), encoding="utf-8")
        time.sleep(LLM_PAUSE)

    # The verbatim guarantee is enforced here, not by the schema.
    names = [n for n in data.get("names", []) if n and n in clean]
    scope = data.get("scope", "none")
    if scope == "enumerated" and not names:
        return None
    level = data.get("level", "")
    # A model asked to enumerate will answer with the region when the act names
    # nothing smaller, and label it whatever level was asked about. Naming one
    # whole entity is not an enumeration.
    if names and all(WHOLE_TERRITORY_RE.fullmatch(n.strip()) for n in names):
        scope, level = "whole-territory", "region"
    return {
        "location_terms": ";".join(names),
        "location_level": level,
        "location_scope": scope,
        "location_method": "llm",
    }


# Most acts open their list with the number of communes it holds ("couvre les
# 18 communes suivantes", "limitée aux 251 villes et communes suivantes").
DECLARED_COUNT_RE = re.compile(
    r"\b(?:les|aux)\s+(\d{1,3})\s+(?:villes?\b[^.]{0,20}?)?communes?\b", re.I
)


def declared_count(text: str) -> int | None:
    """Read the number of communes an act says it covers, when it says so.

    This is a free check on the split, and the only one that does not need a
    reference list of Belgian communes: if the drafter counted 18 and the
    parser found 17, the list was not read the way it was written.

    Only the head of each scope clause is read. A preamble recital counting
    something else ("la liste précitée est complétée par les 4 communes qui
    avaient introduit une demande") is not a claim about this act's list. The
    count is returned only when every clause states one, so that an act
    delimiting two events cannot be compared against half a total.
    """
    clauses, _ = find_scopes(normalise(text))
    counts = [
        int(match.group(1))
        for clause in clauses
        if (match := DECLARED_COUNT_RE.search(clause[:200]))
    ]
    return sum(counts) if counts and len(counts) == len(clauses) else None


def add_locations(records: list[dict], use_llm: bool = True) -> dict:
    """Fill the location column of every record in place.

    Only the verbatim names reach the dataset. How each one was found - which
    frame matched, at which administrative level, whether the act delimits by
    reference to another list or covers a whole region without naming anything
    inside it - is diagnostic rather than data, so it is returned here and
    reported at the end of the run instead of becoming columns.
    """
    report: dict = {
        "scopes": Counter(),
        "rejects": Counter(),
        "miscounts": [],
        "unreadable": [],
    }
    for record in records:
        text = record.get("text", "")
        columns, dropped = extract_locations(text)
        if columns["location_scope"] == "unparsed" and use_llm:
            fallback = llm_locations(text)
            if fallback:
                columns = fallback

        record["location_terms"] = columns["location_terms"]
        report["scopes"][columns["location_scope"]] += 1
        report["rejects"].update(dropped)
        if columns["location_scope"] == "unparsed":
            report["unreadable"].append(record)

        declared = declared_count(text)
        if declared is not None and columns["location_scope"] == "enumerated":
            found = len(columns["location_terms"].split(";"))
            if found != declared:
                report["miscounts"].append((record["numac"], declared, found))
    return report


# ---------------------------------------------------------------------------
# When the hazard happened
#
# The event dates sit right after the hazard term, in the title far more often
# than in the body. The difficulty is not reading a date, it is knowing which
# dates are the event's: a title carries the dates of the acts it cites as
# readily as the dates of the calamity, and "délimitée par arrêté royal du 20
# février 1984" is not when the storm blew. So the window is opened at the
# hazard term and closed at the first legal reference.
# ---------------------------------------------------------------------------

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
    atoms = []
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
    month = year = None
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
    starts, ends = [], []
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


def add_event_dates(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Fill the event date columns in place.

    Returns the records whose bounds are a widened period and those left with
    no date at all.
    """
    approximate, undated = [], []
    for record in records:
        start, end, is_approximate = extract_event_dates(
            record["title"], record.get("text", "")
        )
        record["event_start_date"] = start
        record["event_end_date"] = end
        if is_approximate:
            approximate.append(record)
        elif not start and record["hazard_terms"]:
            undated.append(record)
    return approximate, undated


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
        re.compile(r"calamités?\s+naturelles?\s+publiques?", re.I),
        "calamité naturelle publique",
    ),
    (re.compile(r"calamités?\s+agricoles?", re.I), "calamité agricole"),
    (re.compile(r"calamités?\s+publiques?", re.I), "calamité publique"),
    # Unqualified, but only where the act is actually placing an event under
    # it. A title that merely mentions "en matière de calamité naturelle, de
    # sécurité routière, de travaux publics" is naming a budget heading.
    (
        re.compile(
            r"(?:comme|en tant que)\s+calamités?\b"
            r"(?!\s+(?:naturelle|publique|agricole))",
            re.I,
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
}

# Longest first, so "visant à reconnaître" is not shadowed by a shorter verb.
ACT_CATEGORY_RE = re.compile(
    "|".join(re.escape(verb) for verb in sorted(ACT_CATEGORIES, key=len, reverse=True)),
    re.I,
)

# A decree issuing the official German translation of another decree quotes the
# source decree's title in full, verb included — so the verb search finds
# "considérant" and files a translation as a fresh recognition. Nine acts in the
# federal era do this, seven of them reading as recognitions, each one a
# duplicate of an event already counted. Checked before the verb search.
TRANSLATION_RE = re.compile(r"traduction officielle", re.I)


def extract_act_category(title: str) -> str:
    """Classify what an act does, from the first verb of its title."""
    if TRANSLATION_RE.search(title):
        return "translation"
    match = ACT_CATEGORY_RE.search(title)
    return ACT_CATEGORIES[match.group(0).lower()] if match else ""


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
SECTION_MARKER_RE = re.compile(r"^#*\s*[FN]\.\s*\d{2}\s*[-—–]\s*\d+\s*$", re.M)


def _normalise(text: str) -> str:
    """Lowercase, strip accents and collapse whitespace, for fuzzy matching."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def trim_to_act(markdown: str, title: str) -> str:
    """Keep only the section of a scanned gazette page that holds our act.

    A page image may carry several acts one after another, plus the running
    header of the issue. Sections are cut on their sequence markers, and the
    one whose wording overlaps the known title the most is kept.
    """
    starts = [m.start() for m in SECTION_MARKER_RE.finditer(markdown)]
    if not starts:
        return markdown.strip()

    bounds = list(zip(starts, starts[1:] + [len(markdown)]))
    words = set(_normalise(title).split()) - {"de", "du", "des", "la", "le", "les"}
    if not words:
        return markdown[starts[0]:].strip()

    def overlap(bound: tuple[int, int]) -> float:
        section = set(_normalise(markdown[bound[0]:bound[1]]).split())
        return len(words & section) / len(words)

    best = max(bounds, key=overlap)
    return strip_trailing_headings(markdown[best[0]:best[1]].strip())


# Headings that introduce the next item and are left dangling, without a body,
# once the act above them has been cut out.
TRAILING_HEADING_RE = re.compile(
    r"(?:^#*\s*(?:VERTALING|TRADUCTION|(?:U|Ü)BERSETZUNG|MINISTERIE\b.*|"
    r"MINIST(?:E|È)RE\b.*|MINISTERIUM\b.*)\s*$\s*)+\Z",
    re.M | re.I,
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
    re.M | re.I,
)

# An act rarely fits on one page; this caps how far a continuation is followed.
MAX_OCR_PAGES = 4


def ocr_pdf_page(pdf_url: str, pdf_page: int) -> str:
    """OCR a single page (1-based) of a scanned gazette issue.

    Results are cached on disk: OCR calls are billed, so a re-run must not pay
    for the same page twice. Requires MISTRAL_API_KEY; returns an empty string
    when it is missing or rejected.
    """
    load_dotenv()
    api_key = os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        return ""

    cache_key = hashlib.sha1(f"{pdf_url}#{pdf_page}".encode()).hexdigest()
    cache_file = CACHE_DIR / f"ocr_{cache_key}.md"
    if cache_file.exists():
        return cache_file.read_text(encoding="utf-8")

    try:
        from mistralai.client import Mistral
    except ImportError:
        print("  mistralai not installed - skipping OCR", file=sys.stderr)
        return ""

    try:
        client = Mistral(api_key=api_key)
        result = client.ocr.process(
            model="mistral-ocr-latest",
            document={"type": "document_url", "document_url": pdf_url},
            pages=[pdf_page - 1],
            include_image_base64=False,
        )
    except Exception as error:  # network, auth or quota problems
        print(f"  OCR failed for {pdf_url} p{pdf_page}: {error}", file=sys.stderr)
        return ""

    markdown = "\n\n".join(page.markdown for page in result.pages).strip()
    CACHE_DIR.mkdir(exist_ok=True)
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


def fetch_full_text(link: str, title: str = "", use_ocr: bool = True) -> tuple[str, str, str]:
    """Retrieve the text of one act as (text, text_source, pdf_url)."""
    html = cached_get(link)
    if "Aide ELI" in html:
        return "", "eli-not-resolved", ""

    text, pdf_base_url, pdf_page = extract_article_text(html)
    # Keep the anchor on every row: it points at the exact page of the official
    # scan, the authoritative version of the act. The unanchored url is what
    # the OCR API needs, so the two are kept apart.
    pdf_url = f"{pdf_base_url}#page={pdf_page}" if pdf_base_url and pdf_page else pdf_base_url

    if text:
        return text, "html", pdf_url
    if pdf_base_url and pdf_page:
        if use_ocr:
            text = ocr_act(pdf_base_url, pdf_page)
            if text:
                return trim_to_act(text, title), "pdf-ocr", pdf_url
        return "", "pdf-pending-ocr", pdf_url
    return "", "not-found", pdf_url


def split_title(title: str) -> tuple[str, str]:
    """Split a list-item title into (promulgation_date, clean_title).

    The promulgation date is the date the act was signed, as opposed to the
    date the gazette issue was published. Returns an empty date and the title
    stripped of leading punctuation when no date prefix is present.
    """
    match = TITLE_DATE_RE.match(title)
    if not match:
        return "", title.lstrip(" .-–—")
    return match.group(1), title[match.end():].lstrip(" .-–—")


def fetch_page(page: int, doc_type: str = PARAMS["dt"]) -> list[dict]:
    """Fetch a single results page and parse its list items. Returns [] if the
    page has no results (used as the loop-termination signal by the caller)."""
    url = build_query_url(page=page, params={**PARAMS, "dt": doc_type})
    # The server serves Latin-1 encoded HTML; http_get decodes it correctly.
    resp = http_get(url)
    resp.raise_for_status()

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
        article_url = urljoin(url, title_tag.get("href", ""))
        link = build_eli_url(promulgation_date, numac, article_url)

        hazard_terms, hazard_type = extract_hazards(title)

        records.append({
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
        })
    return records


def scrape_all(doc_types: tuple[str, ...] = DOC_TYPES) -> list[dict]:
    """Loop through result pages of every document type until each runs out.

    Deduplicated on numac: the types are disjoint today, but a single act
    reappearing under both would otherwise be fetched and counted twice.
    """
    all_records: dict[str, dict] = {}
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
        print(f"  dt={doc_type!r}: {len(all_records) - before} new act(s)",
              file=sys.stderr)
    return list(all_records.values())


def add_full_texts(records: list[dict], use_ocr: bool = True) -> None:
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


def write_csv(records: list[dict], filename: str = "moniteur_belge_calamites.csv") -> None:
    fieldnames = [
        "author",
        "title",
        "link",
        "numac",
        "promulgation_date",
        "publication_date",
        "event_start_date",
        "event_end_date",
        "act_category",
        "calamity_type",
        "hazard_terms",
        "hazard_type",
        "location_terms",
        "text_source",
        "pdf_url",
        "text",
    ]
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    output_file = args[0] if args else "moniteur_belge_calamites.csv"

    records = scrape_all()
    locations: dict = {}
    if "--no-text" not in flags:
        add_full_texts(records, use_ocr="--no-ocr" not in flags)
        locations = add_locations(records, use_llm="--no-llm" not in flags)
    approximate, undated = add_event_dates(records)
    write_csv(records, output_file)
    print(f"Scraped {len(records)} records -> {output_file}")

    # Surfaces lexicon drift: new titles may use hazard wording not yet in
    # HAZARD_TYPES, and they would silently come out with empty hazard columns.
    unmatched = [r for r in records if not r["hazard_terms"]]
    if unmatched:
        print(f"{len(unmatched)} record(s) without a hazard term - check the lexicon:")
        for record in unmatched:
            print(f"  {record['numac']}  {record['title'][:90]}")

    # Same drift check for the two closed vocabularies. An unrecognised verb is
    # a drafting style ACT_CATEGORIES has not seen; an unrecognised regime is
    # either a new one or an act that is not about a calamity at all.
    for column, label in (("act_category", "verb"), ("calamity_type", "regime")):
        blank = [r for r in records if not r[column]]
        if blank:
            print(f"{len(blank)} record(s) with no {label} recognised:")
            for record in blank:
                print(f"  {record['numac']}  {record['title'][:90]}")

    for column in ("act_category", "calamity_type"):
        for value, count in Counter(r[column] for r in records).most_common():
            if value:
                print(f"{count:4d} {value}")

    # Rows whose event dates are the boundary of a period the act named rather
    # than days it named. They read like any other row, so they are called out
    # here: nothing in the CSV distinguishes them.
    if approximate:
        print(f"{len(approximate)} record(s) with widened, not stated, event dates:")
        for record in approximate:
            print(
                f"  {record['numac']}  {record['event_start_date']}"
                f"..{record['event_end_date']}  {record['title'][:60]}"
            )
    # An act naming a hazard but no date at all. Likely a new phrasing.
    if undated:
        print(f"{len(undated)} record(s) with a hazard but no date:")
        for record in undated:
            print(f"  {record['numac']}  {record['title'][:90]}")

    sources = Counter(r.get("text_source", "") for r in records)
    for source, count in sources.most_common():
        if source:
            print(f"{count:4d} {source}")

    for scope, count in locations.get("scopes", Counter()).most_common():
        print(f"{count:4d} location {scope}")

    # The three drift signals for the geographic frames. An 'unreadable' record
    # delimits a territory the frames could not read and the model could not
    # rescue; a miscount means the act states a number the split disagrees with;
    # a rejected fragment split like a list item but did not look like a place.
    # Any of them is a new drafting style showing up.
    stale = locations.get("unreadable", [])
    if stale:
        print(f"{len(stale)} record(s) with an unreadable scope - check the frames:")
        for record in stale:
            print(f"  {record['numac']}  {record['title'][:90]}")
    miscounts = locations.get("miscounts", [])
    if miscounts:
        print(f"{len(miscounts)} record(s) where the act's own count disagrees:")
        for numac, declared, found in miscounts:
            print(f"  {numac}  act says {declared}, extracted {found}")
    rejects = locations.get("rejects", Counter())
    if rejects:
        print(f"{sum(rejects.values())} fragment(s) dropped as prose, most common:")
        for fragment, count in rejects.most_common(5):
            print(f"  x{count}  {fragment[:88]}")


if __name__ == "__main__":
    main()