"""Read the geographic scope of an act: which places it recognizes.

The scope of a calamity is never in the title: it is the object of a single
enacting sentence whose wording has been stable across four decades of acts.
Extraction is therefore two rule-based stages, locate the clause and then split
it, and both stages return slices of the source string, so the names are
verbatim by construction rather than by promise. That matters because the
longest list in the corpus holds 251 communes: a silently dropped item would be
invisible. A model is used only for clauses the rules cannot parse, and even
then every name it returns is checked back against the act.
"""

import hashlib
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from mudcap_gazettes.common import mistral
from mudcap_gazettes.common.paths import CACHE_ROOT

Record = dict[str, str]

CACHE_DIR = CACHE_ROOT / "be"

ORDINAL_FIX_RE = re.compile(r"(\d)\s*\n\s*(er|re|ère|ere)\b")


def normalise(text: str) -> str:
    r"""Tidy an act for clause matching, keeping its line structure intact.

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
            re.IGNORECASE,
        ),
    ),
    ("territory", re.compile(r"\bsur\s+le\s+territoire\b", re.IGNORECASE)),
    # Last resort: the article that recognises the event names the places it
    # struck without a separate delimitation article. It describes the event
    # rather than the recognised scope, so it only counts when nothing else does.
    (
        "touched",
        re.compile(
            r"\bayant\s+touché\b(?:\s+(?:partiellement|totalement|ou|et))*",
            re.IGNORECASE,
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
            re.IGNORECASE,
        ),
    ),
)

# Some acts hold their commune list in an annex instead of in the article.
ANNEX_REF_RE = re.compile(
    r"liste des communes[^.]{0,120}?(?:en|à l['’])\s*annexe", re.IGNORECASE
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
    re.IGNORECASE,
)
# An annex bullets its list as often as it numbers it.
ANNEX_LIST_RE = re.compile(
    r"^Annexe\b.{0,400}?(?:\d{1,3}\.|[-–—])\s*[A-ZÉÈÀÂÜ]", re.DOTALL
)

# Strong signals that an act delimits a territory at all. Used to tell "this act
# has no geography" apart from "this act has geography we failed to read", which
# must never look the same in the output.
GEO_HINT_RE = re.compile(
    r"(?:étendue|zone)\s+géographique|liste des communes|"
    r"territoire\s+(?:de\s+la|des)\s+(?:commune|ville)",
    re.IGNORECASE,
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
                clauses.append(cut_sentence(article[match.end() :]))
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
    re.IGNORECASE,
)

# Acts that delimit by pointing at a list held by another authority rather than
# by naming communes. That is not the same as naming none: read as "no location"
# it would look like a nationwide event.
BY_REFERENCE_RE = re.compile(
    r"reconnues?\s+comme\s+sinistrées?|déterminées?\s+par\s+le\s+Ministre",
    re.IGNORECASE,
)

# The three list shapes the gazette uses, plus the signature block that follows
# an annex and would otherwise be swallowed as a final list item.
ORDINAL_ITEM_RE = re.compile(r"\d{1,3}°\s*")
NUMBERED_ITEM_RE = re.compile(r"(?:(?<=\s)|^)\d{1,3}\.\s+")
SUB_COMMUNE_RE = re.compile(
    r"\s+de\s+la\s+(?:commune|ville)\s+d[eu’']\s*", re.IGNORECASE
)
CLAUSE_TAIL_RE = re.compile(
    r"\s(?:Vu pour être annex|Le Ministre|Le Vice-Président|tels? que défini|"
    r"(?:sont|est|ont\s+été)\s+(?:considéré|reconnu|assimilé)|"
    r"(?:Namur|Bruxelles|Liège|Jambes), le\b).*\Z",
    re.DOTALL,
)

# Connectives and nouns sitting between the frame and the first name
# ("... est limitée au territoire des communes de X"). Stripped only from the
# head of the clause, never from an item: "Le Roeulx" and "La Louvière" are
# commune names in their own right.
LEAD_WORDS = {
    "a",
    "annexe",
    "au",
    "aux",
    "ce",
    "cette",
    "ci-apres",
    "ci-après",
    "commune",
    "communes",
    "comprend",
    "couvre",
    "d",
    "dans",
    "de",
    "des",
    "dont",
    "du",
    "en",
    "est",
    "et",
    "figure",
    "figurent",
    "impactees",
    "impactées",
    "l",
    "la",
    "le",
    "les",
    "limite",
    "limitee",
    "limitees",
    "limité",
    "limitée",
    "limitées",
    "liste",
    "nom",
    "noms",
    "par",
    "province",
    "provinces",
    "quartier",
    "quartiers",
    "qui",
    "region",
    "regions",
    "région",
    "régions",
    "section",
    "sections",
    "sont",
    "sur",
    "suivant",
    "suivante",
    "suivantes",
    "suivants",
    "territoire",
    "territoires",
    "ville",
    "villes",
    "à",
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
        rest = line[match.end() :]
        if bare in LEAD_ARTICLES and re.match(r"\s*[A-ZÉÈÀÂÎÔÛÜÇ]", rest):
            return line.strip()
        line = rest


# Elided articles in front of a single item ("Forest et d'Uccle"). Deliberately
# narrow: it must not touch "La Louvière" or "Le Roeulx".
ITEM_LEAD_RE = re.compile(
    r"^\s*[-–—]?\s*(?:et\s+)?(?:d['’]|de\s+la\s+|de\s+|du\s+|des\s+)", re.IGNORECASE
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
    r"^[\s\-–—]*(?:provinces?|arrondissements?|r(?:é|e)gions?)\b", re.IGNORECASE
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

    names: list[str] = []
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
            if (
                chunk.startswith("et", index)
                and not (index and chunk[index - 1].isalpha())
                and not chunk[index + 2 : index + 3].isalpha()
            ):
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
    r"\s*([^()]+?)\s*\(\s*sections?\s+d[eu'’]\s*(.+?)\)?[\s.,;]*$", re.IGNORECASE
)


def split_parenthetical(item: str) -> list[str]:
    """Separate a commune from the sections of it listed in parentheses."""
    match = SECTIONS_OF_RE.match(item)
    if not match:
        return [item]
    return [match.group(1), *split_outside_parens(match.group(2))]


def split_group(group: str) -> list[str]:
    """Split one group of a scope clause into names.

    Separators are applied from coarsest to finest - line, semicolon, comma -
    rather than picked, because they nest: a province-grouped list puts one
    name per line, a flat list wraps several comma-separated names onto the
    same line, and both occur in the corpus.
    """
    names: list[str] = []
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
    "arrêté",
    "arrete",
    "décret",
    "decret",
    "ministre",
    "article",
    "calamité",
    "calamite",
    "dommage",
    "gouvernement",
    "présent",
    "present",
    "conformément",
    "annexé",
    "annexe",
    "loi du",
    "règlement",
    "reglement",
    # Legislative furniture that reads like a proper noun once trimmed
    # ("Code de droit économique", "Sous le titre « Province de Limbourg").
    "code de",
    "titre",
    "alinéa",
    "alinea",
    "paragraphe",
    "phrase",
    "membre de",
    # A finite verb means the split landed inside a sentence, not on a name.
    " est ",
    " sont ",
    " a été",
    " ont ",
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

    names: list[str] = []
    rejects: list[str] = []
    for clause in clauses:
        # A clause delimited by reference to another authority's list names no
        # place of its own; splitting it would only yield its region.
        if BY_REFERENCE_RE.search(clause):
            continue
        for candidate in split_names(clause):
            (names if is_place_name(candidate) else rejects).append(candidate)

    # Deduplicate case-insensitively, keeping the first spelling and the order.
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        if name.lower() not in seen:
            seen.add(name.lower())
            unique.append(name)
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


def _location_schema() -> Any | None:
    """Build the response model, or None when pydantic is not installed."""
    try:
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

    clean = normalise(text)
    excerpt = "\n".join(
        article
        for article in split_articles(clean)
        if ENACTING_RE.match(article)
        and re.search(
            r"\bcommunes?\b|\bvilles?\b|\bprovinces?\b|\bterritoire\b",
            article,
            re.IGNORECASE,
        )
    )[:12000]
    if not excerpt:
        return None

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"loc_{hashlib.sha1(excerpt.encode()).hexdigest()}.json"
    if cache_file.exists():
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    else:
        client = mistral.client()
        if client is None:
            return None
        try:
            response = client.chat.parse(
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
    r"\b(?:les|aux)\s+(\d{1,3})\s+(?:villes?\b[^.]{0,20}?)?communes?\b", re.IGNORECASE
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


@dataclass
class LocationReport:
    """What the scope reader saw over a run, for the drift report.

    Attributes
    ----------
    scopes
        Number of acts per ``location_scope`` value.
    rejects
        Fragments split out of a clause but rejected as prose.
    miscounts
        ``(numac, declared, found)`` where the act's own count disagrees.
    unreadable
        Acts that delimit a territory the rules and the model could not read.
    """

    scopes: Counter[str] = field(default_factory=Counter)
    rejects: Counter[str] = field(default_factory=Counter)
    miscounts: list[tuple[str, int, int]] = field(default_factory=list)
    unreadable: list[Record] = field(default_factory=list)


def add_locations(records: list[Record], use_llm: bool = True) -> LocationReport:
    """Fill the location columns of every record in place.

    Parameters
    ----------
    records
        Act records with their ``text``.
    use_llm
        Send acts whose scope the rules cannot read to the model fallback.

    Returns
    -------
    LocationReport
        Counts and examples for the drift report.
    """
    report = LocationReport()
    for record in records:
        text = record.get("text", "")
        columns, dropped = extract_locations(text)
        if columns["location_scope"] == "unparsed" and use_llm:
            fallback = llm_locations(text)
            if fallback:
                columns = fallback

        for column in LOCATION_COLUMNS:
            record[column] = columns[column]
        report.scopes[columns["location_scope"]] += 1
        report.rejects.update(dropped)
        if columns["location_scope"] == "unparsed":
            report.unreadable.append(record)

        declared = declared_count(text)
        if declared is not None and columns["location_scope"] == "enumerated":
            found = len(columns["location_terms"].split(";"))
            if found != declared:
                report.miscounts.append((record["numac"], declared, found))
    return report
