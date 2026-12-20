"""Join the Journal Officiel acts to GASPAR and write the CatNat CSVs.

This is the stage that turns the two caches - the arrêté texts from
:mod:`fetch_jorf` and the recognised-commune ground truth from
:mod:`fetch_gaspar` - into the deliverables:

- ``journal_officiel_catnat.csv``          - one row per arrêté, shaped like the
                                              Belgian ``moniteur_belge_calamites``
- ``journal_officiel_catnat_communes.csv`` - one row per commune x arrêté, the
                                              home of the refusals and the
                                              per-commune motivation text

GASPAR is authoritative for *which communes were recognised*; the arrêté annexe
is authoritative for *which were refused* and *why* (the motivation column). The
two are reconciled per act, and every disagreement is reported rather than hidden.

Run it through the command line: ``mudcap-gazettes fr build``.
"""

import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd
from bs4 import BeautifulSoup, Tag

from mudcap_gazettes.common.frdates import bounds
from mudcap_gazettes.common.paths import data_dir

from .departements import DEPARTEMENTS
from .gaspar import load as load_gaspar
from .geo import GISCO_FIELDS
from .geo import attach as attach_gisco
from .geo import print_report as print_gisco_report
from .jorf import ACTS_DIR

# An assembled act (as loaded from JSON, then annotated with _source/_text).
Act = dict[str, Any]
# One output row: a flat mapping of column name to string / count.
Row = dict[str, Any]

ACT_CSV_NAME = "journal_officiel_catnat.csv"
COMMUNE_CSV_NAME = "journal_officiel_catnat_communes.csv"

# ---------------------------------------------------------------------------
# Hazard vocabulary
#
# GASPAR's num_risque_jo is a closed 21-value code list, so the act-level hazard
# type is a plain lookup - no lexicon mining as in the Belgian scraper. Two codes
# are flagged: RAZ ("raz de marée") is used for both storm surge and tsunami, and
# DIV ("divers") says nothing, so both are surfaced for review rather than guessed.
# ---------------------------------------------------------------------------
HAZARD_TYPE_BY_CODE: dict[str, str] = {
    "ICB": "Flood",
    "IRN": "Flood",
    "SEC": "Drought",
    "MVT": "Landslide",
    "GLT": "Landslide",
    "ECB": "Landslide",
    "EFA": "Landslide",
    "LVT": "Landslide",
    # In the CatNat vocabulary a "coulée de boue" is the runoff mudflow paired
    # with flooding (ICB), not a wet mass movement, so it is filed with floods.
    "COB": "Flood",
    "GET": "Landslide",
    "GER": "Landslide",
    "AVA": "Landslide",
    "TMP": "Storm",
    "GRL": "Storm",
    "PDN": "Storm",
    "VCY": "Storm",
    "CMV": "Storm",
    "SEI": "Earthquake",
    "VOL": "Volcanic activity",
    "RAZ": "Storm surge",
    # "Divers": GASPAR's catch-all, used for one 1992 decree; left untyped.
    "DIV": "",
}

# Free-text "Phénomène naturel" of the annexes -> GASPAR code, so refused and
# GASPAR-less rows share the code list of the recognised ones. Most specific
# first; the first match wins ("mouvements de terrain ... sécheresse" is SEC).
PHENOMENE_CODES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"remont[ée]e de nappe", re.IGNORECASE), "IRN"),
    # "hors sécheresse géotechnique" excludes drought: those are MVT.
    (re.compile(r"(?<!hors )s[ée]cheresse|r[ée]hydratation", re.IGNORECASE), "SEC"),
    (re.compile(r"choc[s]? m[ée]canique|action des vagues", re.IGNORECASE), "CMV"),
    (re.compile(r"lave[s]? torrentielle", re.IGNORECASE), "LVT"),
    (re.compile(r"inondation|d[ée]bordement|submersion", re.IGNORECASE), "ICB"),
    (re.compile(r"coul[ée]e[s]? de boue", re.IGNORECASE), "COB"),
    (re.compile(r"avalanche", re.IGNORECASE), "AVA"),
    (re.compile(r"[ée]boulement|chute[s]? de blocs", re.IGNORECASE), "ECB"),
    (re.compile(r"effondrement|affaissement", re.IGNORECASE), "EFA"),
    (re.compile(r"glissement", re.IGNORECASE), "GLT"),
    (re.compile(r"mouvement[s]? de terrain", re.IGNORECASE), "MVT"),
    (re.compile(r"s[ée]isme|secousse|tremblement de terre", re.IGNORECASE), "SEI"),
    (re.compile(r"cyclon", re.IGNORECASE), "VCY"),
    (re.compile(r"poids de la neige|neige", re.IGNORECASE), "PDN"),
    (re.compile(r"gr[êe]le", re.IGNORECASE), "GRL"),
    (re.compile(r"temp[êe]te|vents?\b", re.IGNORECASE), "TMP"),
    (re.compile(r"raz[- ]de[- ]mar[ée]e", re.IGNORECASE), "RAZ"),
    (re.compile(r"[ée]ruption volcanique", re.IGNORECASE), "VOL"),
]


def hazard_type_from_code(code: str) -> str:
    """Map a GASPAR ``num_risque_jo`` code to an EM-DAT-style hazard type."""
    return HAZARD_TYPE_BY_CODE.get(code.upper(), "")


def hazard_code_from_phenomene(text: str) -> str:
    """Map an annexe's free-text 'Phénomène naturel' to a GASPAR code, or ``""``."""
    for pattern, code in PHENOMENE_CODES:
        if pattern.search(text):
            return code
    return ""


# ---------------------------------------------------------------------------
# What the act does, from the first verb of its title. Same idea as the Belgian
# ACT_CATEGORIES: an amendment or a modification attaches to an earlier arrêté
# and is not a fresh event.
# ---------------------------------------------------------------------------
ACT_CATEGORIES: dict[str, str] = {
    "reconnaissance": "recognition",
    "constatation": "recognition",
    "modifiant": "amendment",
    "modification": "amendment",
    "complétant": "amendment",
    "rectificatif": "amendment",
    "abrogeant": "amendment",
    "portant reconnaissance": "recognition",
    "portant constatation": "recognition",
}

ACT_CATEGORY_RE = re.compile(
    "|".join(re.escape(v) for v in sorted(ACT_CATEGORIES, key=len, reverse=True)),
    re.IGNORECASE,
)


def act_category(title: str) -> str:
    """Classify what an arrêté does, from the first known verb in its title."""
    match = ACT_CATEGORY_RE.search(title)
    return ACT_CATEGORIES[match.group(0).lower()] if match else ""


# The lead ministry that registered the arrêté, from the first three letters of
# its NOR. CatNat arrêtés are interministerial but filed under one ministry, the
# Intérieur throughout, under changing names as portfolios were reshuffled.
MINISTRY_BY_PREFIX: dict[str, str] = {
    "INT": "Ministère de l'Intérieur",
    "IOM": "Ministère de l'Intérieur et de l'Outre-mer",
    "IOC": "Ministère de l'Intérieur, de l'Outre-mer "
    "et des Collectivités territoriales",
    "MDI": "Ministère des Départements et Territoires d'Outre-mer",
    "BUD": "Ministère du Budget",
    "ECO": "Ministère de l'Économie et des Finances",
}


def authority_from_nor(nor: str) -> str:
    """Return the lead ministry of an arrêté from its NOR prefix, or ``""``."""
    return MINISTRY_BY_PREFIX.get(nor[:3].upper(), "")


# ---------------------------------------------------------------------------
# Text and table extraction from the article HTML
# ---------------------------------------------------------------------------
def html_to_text(html: str) -> str:
    """Flatten one HTML body to readable text, keeping line and cell breaks."""
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text("\n")
    text = text.replace(" ", " ")
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def act_full_text(act: Act) -> str:
    """Reassemble an act's complete verbatim text.

    Visas, then every article in document order (annexe tables flattened whole,
    not truncated), then the signatures. This is the archival full text - the
    whole act as published - so it deliberately keeps the annexe commune tables
    even though the same data is available structured in the commune CSV.
    """
    parts: list[str] = []
    if act.get("visas"):
        parts.append(html_to_text(act["visas"]))
    for article in act["articles"]:
        num = article["num"]
        head = f"Art. {num}." if num else (article["section"] or "")
        body = html_to_text(article["html"])
        parts.append(f"{head}\n{body}".strip() if head else body)
    if act.get("signataires"):
        parts.append(html_to_text(act["signataires"]))
    return "\n\n".join(p for p in parts if p)


# Header-cell substring (folded) -> canonical field. Matched by ``in`` so the
# multi-line wording of the real headers ("Date de début de la période de
# reconnaissance") still resolves.
HEADER_FIELDS: list[tuple[str, str]] = [
    ("departement", "departement"),
    ("commune", "commune"),
    ("phenomene", "phenomene"),
    ("date de debut", "date_debut"),
    ("date de fin", "date_fin"),
    ("nombre de reconnaissances", "n_prior"),
    ("motivations", "motivation"),
]


def fold(text: str) -> str:
    """Lower-case, strip accents and collapse whitespace, for header matching."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", stripped).strip()


def _cell_text(cell: Tag) -> str:
    """Return the text of a table cell, collapsing its ``<br/>`` line breaks."""
    for br in cell.find_all("br"):
        br.replace_with(" ")
    return re.sub(r"\s+", " ", cell.get_text(" ")).replace(" ", " ").strip()


def _to_iso(date: str) -> str:
    """Convert a ``dd/mm/yyyy`` annexe date to ISO, or return it unchanged."""
    match = re.match(r"(\d{2})/(\d{2})/(\d{4})", date)
    return f"{match[3]}-{match[2]}-{match[1]}" if match else date


# "ANNEXE II" / "non reconnues" / "rejet" all mark the refused list; the
# recognised list is the default.
REFUSED_RE = re.compile(r"non\s+reconnue|rejet|non\s+retenue", re.IGNORECASE)


def nearest_heading(table: Tag) -> str:
    """Return the folded text between a table and its nearest ``ANNEXE`` heading.

    ``find_all_previous`` yields strings nearest-first, so they are prepended to
    rebuild document order and the walk stops at the first ``annexe`` marker. This
    is the table's *own* heading even when Annexe I and Annexe II share an article
    - the earlier, broken version read the farthest heading and mislabelled the
    refused table as recognised.
    """
    heading = ""
    for text in table.find_all_previous(string=True):
        heading = f"{text} {heading}"
        folded = fold(heading)
        if "annexe" in folded or len(heading) > 800:
            return folded
    return fold(heading)


def parse_annexe_tables(act: Act) -> list[Row]:
    """Parse the modern (≈2000+) annexe tables into commune rows.

    Each annexe article carries a heading ("ANNEXE I - Communes reconnues ...")
    followed by an HTML table. The heading decides recognised vs refused; the
    header row maps columns to fields, so a table that adds or drops a column
    (Annexe II has no "Nombre de reconnaissances") still parses.

    Returns
    -------
    list of dict
        ``{status, departement, commune, phenomene, event_start, event_end,
        motivation}`` per row; empty when the act has no parseable table.
    """
    rows: list[Row] = []
    for article in act["articles"]:
        if not article["section"] or "<table" not in article["html"].lower():
            continue
        soup = BeautifulSoup(article["html"], "html.parser")
        for table in soup.find_all("table"):
            refused = REFUSED_RE.search(nearest_heading(table))
            status = "refused" if refused else "recognised"
            trs = table.find_all("tr")
            if not trs:
                continue
            header_cells = [_cell_text(td) for td in trs[0].find_all(["td", "th"])]
            fields = _map_header(header_cells)
            if "commune" not in fields.values():
                continue
            for tr in trs[1:]:
                cells = [_cell_text(td) for td in tr.find_all(["td", "th"])]
                row = {fields.get(i, f"col{i}"): cells[i] for i in range(len(cells))}
                if not row.get("commune"):
                    continue
                rows.append(
                    {
                        "status": status,
                        "departement": row.get("departement", ""),
                        "commune": row.get("commune", ""),
                        "phenomene": row.get("phenomene", ""),
                        "event_start": _to_iso(row.get("date_debut", "")),
                        "event_end": _to_iso(row.get("date_fin", "")),
                        "motivation": row.get("motivation", ""),
                    }
                )
    return rows


def _map_header(cells: list[str]) -> dict[int, str]:
    """Map header-cell positions to canonical field names."""
    mapping: dict[int, str] = {}
    for index, cell in enumerate(cells):
        folded = fold(cell)
        for needle, field in HEADER_FIELDS:
            if needle in folded:
                mapping[index] = field
                break
    return mapping


# ---------------------------------------------------------------------------
# Prose annexes (pre-2000, and 2000-≈2022 before the tabular reform)
#
# These annexes are text, not tables, nested by administrative level:
#   ANNEXE I - Communes reconnues en état de catastrophe naturelle
#     DEPARTEMENT DE L'ALLIER
#       Mouvements de terrain ... du 1er avril 2011 au 30 juin 2011
#         Communes d'Abrest, Bayet (1), Bellerive-sur-Allier, ...
#   ANNEXE II - Communes non reconnues ...
# A state machine carries the current recognised/refused status, département and
# phénomène down to each "Communes de X, Y, Z" leaf. Names are slices of the
# source, so they stay verbatim; the "(1)" footnote markers are trimmed.
# ---------------------------------------------------------------------------
DEPT_LINE_RE = re.compile(
    r"d[ée]partement\s+(?:de\s+la\s+|de\s+l['’]|des?\s+|d['’]\s*)?(.+)", re.IGNORECASE
)
# Anchored at the start of the line: an amending act's article 1 quotes the
# entries it changes ("... en ce qui concerne la commune de X, sont remplacées
# par ..."), and that prose must not be read as a list.
# "Commune(s) de / d' / du / des X", or the bare "Commune X"; tolerates the
# "Commne" typo of some annexes. "de La Roche" keeps its article: only the
# preposition is consumed.
COMMUNE_RE = re.compile(
    r"^(?:[-–—•]\s*)?(?i:com+u?n+es?)\s+"
    r"(?:(?i:du|des|de)\b\s*|(?i:d['’])\s*|(?=[A-ZÉÈÀÂÎÔÛÇ]))(.+)"
)
# Lines that sit between a hazard line and its list in the older layouts, or
# close the annexe; never a list of communes.
ADMIN_LINE_RE = re.compile(
    r"^(?:(?:arrondissements?|cantons?|articles?|fait\s+[àa]|le\s+ministre|pour\s+le|"
    r"vu|consid[ée]rant|au\s+lieu\s+de)\b|art\.)",
    re.IGNORECASE,
)
# "Communes de Gornac et d'Arbis": the elided preposition stays on the item.
ITEM_PREPOSITION_RE = re.compile(r"^(?:d['’]|de\s+)(?=[A-ZÉÈÀÂÎÔÛÇ])")
# Split a "Communes de X, Y et Z" tail into names, on commas / semicolons and a
# *spaced* "et" only, so hyphenated names ("Saint-Just-et-Vacquières") stay whole.
COMMUNE_SPLIT_RE = re.compile(r"\s*[;,]\s*|\s+et\s+", re.IGNORECASE)
# Trailing "(1)" / "(2)" footnote markers on a commune name.
FOOTNOTE_RE = re.compile(r"\s*\(\d+\)\s*$")
PHENOMENE_LINE_RE = re.compile(
    r"(inondation|coul[ée]e|mouvement|glissement|[ée]boulement|affaissement|"
    r"s[ée]cheresse|s[ée]isme|avalanche|temp[êe]te|submersion|"
    r"effondrement|lave torrentielle|vents?\b|cyclon|gr[êe]le|neige|vagues|"
    r"nappe|chocs?\s+m[ée]caniques?)",
    re.IGNORECASE,
)
# "Communes non reconnues ... au titre des mouvements de terrain ...": a status
# heading that also names the hazard of the list below it.
HEADING_HAZARD_RE = re.compile(
    r"\bau\s+titre\s+(?:des?|du|de\s+la|d['’])\s*(.+)", re.IGNORECASE
)


def _despace(line: str) -> str:
    """Fold and drop every space, so "A N N E X E I I" reads as "annexeii".

    The prose headings are letter-spaced in the gazette; matching them any other
    way is fragile.
    """
    return re.sub(r"\s+", "", fold(line))


def annexe_text(act: Act) -> str:
    """Return the text of an act's annexe sections, or the whole act.

    The pre-2000 arrêtés keep the commune list in a numbered article rather than
    a titled section, so when there is no section the whole act text is scanned.
    """
    parts = [html_to_text(art["html"]) for art in act["articles"] if art["section"]]
    return "\n".join(parts) if parts else act_full_text(act)


def _reflow(lines: list[str]) -> list[str]:
    """Join lines a wrapped commune list was broken across.

    The old annexes wrap a "Communes de X, Y, Z" list over several lines, each
    inner line ending in a comma. A line whose predecessor ends in a comma is a
    continuation and is glued back on, so no commune past the first wrap is lost.
    """
    out: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if out and out[-1].endswith(","):
            out[-1] = f"{out[-1]} {line}"
        else:
            out.append(line)
    return out


def _prose_status(despaced: str) -> str | None:
    """Return 'recognised'/'refused' for an annexe heading line, else ``None``."""
    if "communesnonreconnues" in despaced or despaced.startswith("annexeii"):
        return "refused"
    if "communesreconnues" in despaced or despaced.startswith("annexei"):
        return "recognised"
    return None


def parse_annexe_prose(act: Act) -> list[Row]:
    """Parse a prose annexe into recognised *and* refused commune rows.

    Département names are normalised to the canonical spelling so they join with
    GASPAR-derived rows. The recognised/refused status follows the Annexe I / II
    headings; before the first heading nothing is emitted, so preamble prose
    cannot leak in as communes.
    """
    canonical = {fold(name): name for name in DEPARTEMENTS.values()}
    lines = _reflow(annexe_text(act).splitlines())
    # An act that splits into Annexe I / II is read gated (nothing before the
    # first heading); an old act that never splits lists only what it grants, so
    # its communes are recognised from the start.
    has_split = any(_prose_status(_despace(line)) for line in lines)
    rows: list[Row] = []
    status: str | None = None if has_split else "recognised"
    departement = phenomene = ""
    # A hazard line can wrap ("... consécutifs à la sécheresse" / "et à la
    # réhydratation des sols de janvier à décembre 2004"); the second half holds
    # the dates, so a lower-case line right after a hazard line is glued back on.
    after_phenomene = False
    for raw in lines:
        line = raw.strip(" .;:")
        if not line:
            continue
        if after_phenomene and line[0].islower() and not COMMUNE_RE.match(line):
            phenomene = f"{phenomene} {line}"
            continue
        # The 2019-2022 annexes drop the "Communes de" prefix: the list is the
        # capitalised line right after the hazard line.
        bare_list = (
            after_phenomene
            and status is not None
            and line[0].isupper()
            and not COMMUNE_RE.match(line)
            and not DEPT_LINE_RE.match(line)
            and not ADMIN_LINE_RE.match(line)
            and _prose_status(_despace(line)) is None
        )
        after_phenomene = False
        new_status = _prose_status(_despace(line))
        if new_status is not None:
            status = new_status
            hazard = HEADING_HAZARD_RE.search(line)
            phenomene = hazard.group(1).strip() if hazard else ""
            continue
        if status is None:
            continue
        dept = DEPT_LINE_RE.match(line)
        if dept and "commune" not in line.lower():
            departement = canonical.get(fold(dept.group(1)), dept.group(1).title())
            continue
        if (
            PHENOMENE_LINE_RE.search(line)
            and "commune" not in line.lower()
            and not ADMIN_LINE_RE.match(line)
        ):
            phenomene = line
            after_phenomene = True
            continue
        match = COMMUNE_RE.match(line)
        if not (match or bare_list):
            continue
        for raw_name in COMMUNE_SPLIT_RE.split(match.group(1) if match else line):
            name = ITEM_PREPOSITION_RE.sub(
                "", FOOTNOTE_RE.sub("", raw_name).strip(" .;:")
            )
            if name:
                rows.append(
                    {
                        "status": status,
                        "departement": departement,
                        "commune": name,
                        "phenomene": phenomene,
                        "event_start": "",
                        "event_end": "",
                        "motivation": "",
                    }
                )
    return rows


def parse_annexes(act: Act) -> tuple[list[Row], str]:
    """Parse an act's annexes, choosing the regime, returning ``(rows, source)``."""
    has_table = any(
        art["section"] and "<table" in art["html"].lower() for art in act["articles"]
    )
    if has_table:
        return parse_annexe_tables(act), "annex-table"
    rows = parse_annexe_prose(act)
    return rows, "annex-prose" if rows else "unparsed"


# ---------------------------------------------------------------------------
# Loading and joining
# ---------------------------------------------------------------------------
def load_acts() -> dict[str, Act]:
    """Load every act JSON produced by :mod:`fetch_jorf`, keyed by NOR (or CID)."""
    acts: dict[str, Act] = {}
    for path in ACTS_DIR.glob("*.json"):
        act = json.loads(path.read_text(encoding="utf-8"))
        acts[act.get("nor") or act["cid"]] = act
    return acts


# The annexes write a leading article in a trailing parenthesis ("Balme (La)"),
# GASPAR keeps it in front ("La Balme"). Both are stripped before comparison so
# the two spellings of one commune reconcile. Used only for matching, never for
# the verbatim output names.
_ARTICLE_RE = re.compile(
    r"\((?:la|le|les|l['’])\)|^(?:la|le|les|l['’])\b", re.IGNORECASE
)


def _norm_name(name: str) -> str:
    """Fold a commune name for set comparison against GASPAR.

    Removes the movable leading/trailing article and every non-alphanumeric
    character, so "La Forêt-sur-Sèvre" and "Forêt-sur-Sèvre (La)" collapse to
    the same key.
    """
    folded = _ARTICLE_RE.sub(" ", fold(name))
    return re.sub(r"[^a-z0-9]+", "", folded)


def join(
    acts: dict[str, Act], gaspar: pd.DataFrame
) -> tuple[list[Row], dict[str, Any]]:
    """Join GASPAR groups to JORF acts and assemble the two output tables.

    GASPAR is the spine (its 797 arrêtés are the population). An act is matched
    on NOR, and for the pre-1988 arrêtés whose GASPAR NOR is a date placeholder,
    on the signature date - refusing an ambiguous date match rather than guessing.
    JORF acts with no GASPAR row (very recent or amendment-only) are appended.

    Returns
    -------
    tuple
        The per-commune rows and a report dict of drift counters.
    """
    report: dict[str, Any] = {
        "gaspar_acts": gaspar["nor"].nunique(),
        "matched": 0,
        "gaspar_only": [],
        "jorf_only": [],
        "ambiguous": [],
        "recon_buckets": Counter(),
        "recon_diff": [],
        "unmapped_hazard": set(),
    }
    acts_by_date: dict[str, list[str]] = defaultdict(list)
    for act_nor, act_record in acts.items():
        acts_by_date[act_record["date_texte"]].append(act_nor)

    commune_rows: list[Row] = []
    used: set[str] = set()

    for raw_nor, group in gaspar.groupby("nor", sort=False):
        nor = str(raw_nor)
        act: Act | None = acts.get(nor)
        if act is not None:
            used.add(nor)
        elif nor.startswith("NOR"):  # placeholder NOR -> match on signature date
            signature = group["signature_date"].iloc[0]
            candidates = [n for n in acts_by_date.get(signature, []) if n not in used]
            if len(candidates) == 1:
                act = acts[candidates[0]]
                used.add(candidates[0])
            elif candidates:
                report["ambiguous"].append((nor, signature, candidates))
        commune_rows.extend(_rows_for(nor, group, act, report))
        report["matched"] += act is not None
        if act is None:
            report["gaspar_only"].append(nor)

    for nor, act in acts.items():
        if nor not in used:
            commune_rows.extend(_rows_for(nor, None, act, report))
            report["jorf_only"].append(nor)

    return commune_rows, report


def _rows_for(
    nor: str, group: pd.DataFrame | None, act: Act | None, report: dict[str, Any]
) -> list[Row]:
    """Build the commune rows of one arrêté, reconciling GASPAR and the annexe.

    Recognised communes come from GASPAR when present (authoritative), else from
    the annexe. Refused communes and motivations come only from the annexe. The
    recognised sets from both sources are compared and the diff is reported.
    """
    # Reuse the annexe parse cached in main(); parsing a 500 kB table is costly.
    annexe_rows = act.get("_annexe_rows", []) if act else []
    annexe_by_status: dict[str, list[Row]] = defaultdict(list)
    for row in annexe_rows:
        annexe_by_status[row["status"]].append(row)

    rows: list[Row] = []
    recognised_names: set[str] = set()

    if group is not None:
        motivation = {
            _norm_name(r["commune"]): r["motivation"]
            for r in annexe_by_status["recognised"]
        }
        for _, g in group.iterrows():
            recognised_names.add(_norm_name(g["commune"]))
            code = g["hazard_code"]
            if code not in HAZARD_TYPE_BY_CODE:
                report["unmapped_hazard"].add(code)
            rows.append(
                {
                    "nor": nor,
                    "code_insee": g["code_insee"],
                    "commune": g["commune"],
                    "departement": g["departement"],
                    "status": "recognised",
                    "hazard_code": code,
                    "hazard_type": hazard_type_from_code(code),
                    "phenomene": g["hazard_label"],
                    "event_start": g["event_start"],
                    "event_end": g["event_end"],
                    "event_date_precision": "day" if g["event_start"] else "",
                    "motivation": motivation.get(_norm_name(g["commune"]), ""),
                }
            )
    else:
        for row in annexe_by_status["recognised"]:
            recognised_names.add(_norm_name(row["commune"]))
            rows.append(_annexe_commune_row(nor, row))

    for row in annexe_by_status["refused"]:
        rows.append(_annexe_commune_row(nor, row))

    # Reconcile: what the annexe recognised but GASPAR did not, and vice versa.
    # A large only_gaspar means the JORF annexe text is incomplete (old scanned
    # acts are only partly digitised), not that GASPAR is wrong - so it is bucketed
    # as a quality signal and the worst offenders are listed.
    if group is not None and annexe_by_status["recognised"]:
        annexe_names = {
            _norm_name(r["commune"]) for r in annexe_by_status["recognised"]
        }
        only_gaspar = len(recognised_names - annexe_names)
        only_annexe = len(annexe_names - recognised_names)
        diff = only_gaspar + only_annexe
        bucket = (
            "exact"
            if diff == 0
            else "<=5"
            if diff <= 5
            else "6-20"
            if diff <= 20
            else ">20"
        )
        report["recon_buckets"][bucket] += 1
        if diff > 20:
            report["recon_diff"].append(
                (
                    nor,
                    len(recognised_names),
                    len(annexe_names),
                    only_gaspar,
                    only_annexe,
                )
            )
    return rows


def _annexe_commune_row(nor: str, row: Row) -> Row:
    """Shape one annexe-derived commune row (refused, or GASPAR-less).

    The hazard code is read from the phénomène text. A prose annexe writes the
    event dates into that text ("Inondations et coulées de boue du 5 au 6
    novembre 2000"); they are read from it when the row has none of its own.
    """
    code = hazard_code_from_phenomene(row["phenomene"])
    start, end = row["event_start"], row["event_end"]
    precision = "day" if start else ""
    if not start:
        start, end, precision = bounds(row["phenomene"])
    return {
        "nor": nor,
        "code_insee": "",
        "commune": row["commune"],
        "departement": row["departement"],
        "status": row["status"],
        "hazard_code": code,
        "hazard_type": hazard_type_from_code(code),
        "phenomene": row["phenomene"],
        "event_start": start,
        "event_end": end,
        "event_date_precision": precision,
        "motivation": row["motivation"],
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _join_unique(values: list[str]) -> str:
    """Semicolon-join, dropping blanks and duplicates but keeping order."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return ";".join(out)


def act_rows_from_communes(
    commune_rows: list[Row],
    acts: dict[str, Act],
    gaspar_dates: dict[str, tuple[str, str]] | None = None,
) -> list[Row]:
    """Aggregate the per-commune rows up to one row per arrêté.

    Parameters
    ----------
    commune_rows
        The per-commune rows, with their GISCO fields attached.
    acts
        The JORF acts, keyed by NOR.
    gaspar_dates
        NOR -> (signature, publication) dates from GASPAR, used for the decrees
        absent from the JORF dump (mostly 1982-1999).

    Returns
    -------
    list of dict
        One row per arrêté, with the columns of :data:`ACT_FIELDS`.
    """
    gaspar_dates = gaspar_dates or {}
    by_nor: dict[str, list[Row]] = defaultdict(list)
    for row in commune_rows:
        by_nor[row["nor"]].append(row)

    # Every act is kept, also one whose annexe yielded no commune (a pure
    # rectification), so the act table is the full list of decrees.
    for nor in acts:
        by_nor.setdefault(nor, [])
    out: list[Row] = []
    for nor, rows in by_nor.items():
        act = acts.get(nor, {})
        recognised = [r for r in rows if r["status"] == "recognised"]
        refused = [r for r in rows if r["status"] == "refused"]
        # A refusal-only act still dates the event it examined.
        dated = recognised or refused
        starts = [r["event_start"] for r in dated if r["event_start"]]
        ends = [r["event_end"] for r in dated if r["event_end"]]
        precisions = {
            r.get("event_date_precision", "") for r in dated if r["event_start"]
        }
        signature, publication = gaspar_dates.get(nor, ("", ""))
        hazard_types = sorted(
            {r["hazard_type"] for r in recognised if r["hazard_type"]}
        )
        # The NUTS 3 regions the arrêté touches, for regional aggregation
        # without having to re-join the per-commune table.
        nuts3 = sorted({r.get("nuts3", "") for r in recognised} - {""})
        title = act.get("titre_full", "")
        out.append(
            {
                "authority": authority_from_nor(nor),
                "title": title,
                "link": f"https://www.legifrance.gouv.fr/jorf/id/{act.get('cid', '')}"
                if act.get("cid")
                else "",
                "nor": nor,
                "signature_date": act.get("date_texte", "") or signature,
                "publication_date": act.get("date_publi", "") or publication,
                "event_start_date": min(starts) if starts else "",
                "event_end_date": max(ends) if ends else "",
                "event_date_precision": "period"
                if "period" in precisions
                else "day"
                if starts
                else "",
                # GASPAR lists only recognitions, so a decree known from GASPAR
                # alone is one.
                "act_category": act_category(title)
                or ("recognition" if not act else ""),
                "hazard_terms": _join_unique([r["phenomene"] for r in recognised]),
                "hazard_type": ";".join(hazard_types),
                "commune_terms": _join_unique([r["commune"] for r in recognised]),
                "commune_insee": _join_unique([r["code_insee"] for r in recognised]),
                "departement_terms": _join_unique(
                    [r["departement"] for r in recognised]
                ),
                "nuts3_terms": ";".join(nuts3),
                "n_nuts3": len(nuts3),
                "n_communes": len(recognised),
                "communes_refused": _join_unique([r["commune"] for r in refused]),
                "n_communes_refused": len(refused),
                "text_source": act.get("_source", "gaspar-only"),
                "origine_publi": act.get("origine_publi", ""),
                "text": act.get("_text", ""),
            }
        )
    return out


ACT_FIELDS = [
    "authority",
    "title",
    "link",
    "nor",
    "signature_date",
    "publication_date",
    "event_start_date",
    "event_end_date",
    "event_date_precision",
    "act_category",
    "hazard_terms",
    "hazard_type",
    "commune_terms",
    "commune_insee",
    "departement_terms",
    "nuts3_terms",
    "n_nuts3",
    "n_communes",
    "communes_refused",
    "n_communes_refused",
    "text_source",
    "origine_publi",
    "text",
]
COMMUNE_FIELDS = [
    "nor",
    "code_insee",
    "commune",
    "departement",
    "status",
    "hazard_code",
    "hazard_type",
    "phenomene",
    "event_start",
    "event_end",
    "event_date_precision",
    "motivation",
    *GISCO_FIELDS,
]


def write_csv(rows: list[Row], fields: list[str], path: Path) -> None:
    """Write ``rows`` to ``path`` as UTF-8 CSV with the given column order."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


def run() -> None:
    """Build both CSVs and print the drift report."""
    acts = load_acts()
    # Parse each act's annexes and text once, caching on the act, so neither the
    # join nor the aggregation re-parses a half-megabyte table.
    for act in acts.values():
        annexe_rows, source = parse_annexes(act)
        act["_annexe_rows"] = annexe_rows
        act["_text"] = act_full_text(act)
        # Many 1982-1993 decrees are in the dump by title only: say so, rather
        # than calling them unparsed.
        act["_source"] = source if act["_text"].strip() else "title-only"

    gaspar = load_gaspar()
    commune_rows, report = join(acts, gaspar)
    # Attach the GISCO geography before aggregating, so the act rows can carry
    # the NUTS 3 regions their communes fall in.
    gisco_report = attach_gisco(commune_rows)
    dates = gaspar.groupby("nor")[["signature_date", "publication_date"]].first()
    gaspar_dates = {
        str(nor): (r.signature_date, r.publication_date) for nor, r in dates.iterrows()
    }
    act_rows = act_rows_from_communes(commune_rows, acts, gaspar_dates)

    out = data_dir() / "fr"
    out.mkdir(parents=True, exist_ok=True)
    ACT_CSV, COMMUNE_CSV = out / ACT_CSV_NAME, out / COMMUNE_CSV_NAME
    write_csv(act_rows, ACT_FIELDS, ACT_CSV)
    write_csv(commune_rows, COMMUNE_FIELDS, COMMUNE_CSV)

    n_recognised = sum(r["status"] == "recognised" for r in commune_rows)
    n_refused = sum(r["status"] == "refused" for r in commune_rows)
    print(f"{len(act_rows)} arrêté(s) -> {ACT_CSV}", file=sys.stderr)
    print(
        f"{len(commune_rows):,} commune rows ({n_recognised:,} recognised, "
        f"{n_refused:,} refused) -> {COMMUNE_CSV}",
        file=sys.stderr,
    )
    _print_report(report)
    print_gisco_report(gisco_report)


def _print_report(report: dict[str, Any]) -> None:
    """Print the drift signals: matches, gaps, and GASPAR/annexe disagreements."""
    print(
        f"\nGASPAR arrêtés: {report['gaspar_acts']}  |  matched to JORF text: "
        f"{report['matched']}",
        file=sys.stderr,
    )
    if report["gaspar_only"]:
        print(
            f"{len(report['gaspar_only'])} GASPAR arrêté(s) with no JORF text "
            f"(no annexe/refusals): {report['gaspar_only'][:8]}",
            file=sys.stderr,
        )
    if report["jorf_only"]:
        print(
            f"{len(report['jorf_only'])} JORF act(s) with no GASPAR row: "
            f"{report['jorf_only'][:8]}",
            file=sys.stderr,
        )
    if report["ambiguous"]:
        print(
            f"{len(report['ambiguous'])} placeholder-NOR arrêté(s) with an "
            f"ambiguous date match:",
            file=sys.stderr,
        )
        for nor, date, cands in report["ambiguous"][:8]:
            print(f"  {nor} @ {date} -> {cands}", file=sys.stderr)
    buckets = report["recon_buckets"]
    if buckets:
        total = sum(buckets.values())
        print(
            f"\nGASPAR/annexe recognised-set agreement over {total} acts with a "
            f"readable annexe:",
            file=sys.stderr,
        )
        for label in ("exact", "<=5", "6-20", ">20"):
            print(f"  {label:>5} diff: {buckets[label]}", file=sys.stderr)
    if report["recon_diff"]:
        print(
            f"{len(report['recon_diff'])} act(s) with a >20 diff - almost all are "
            f"old scanned acts whose JORF annexe is only partly digitised, so "
            f"GASPAR (used for the recognised communes) is the complete source "
            f"(nor, n_gaspar, n_annexe, only_gaspar, only_annexe):",
            file=sys.stderr,
        )
        for entry in sorted(report["recon_diff"], key=lambda e: -e[3])[:12]:
            print(f"  {entry}", file=sys.stderr)
    if report["unmapped_hazard"]:
        print(
            f"unmapped hazard code(s): {sorted(report['unmapped_hazard'])}",
            file=sys.stderr,
        )
