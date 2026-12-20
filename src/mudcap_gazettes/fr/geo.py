"""Attach the GISCO LAU and NUTS identity to CatNat commune records.

Two kinds of record reach this module and they need different treatment:

* records derived from **GASPAR** carry the INSEE commune code, which *is* the
  French LAU code, so they join exactly;
* records parsed from a Journal Officiel **annexe** - every *refused* commune,
  and the recognised communes of acts GASPAR does not cover - carry only a name
  and a département, because the annexes print no codes at all.

Refusals are the distinctive part of this dataset, so leaving them unmapped
would defeat the point. They are resolved on a folded commune name within their
département, which is unambiguous almost everywhere: two communes of the same
name in one département are rare, and where it happens the record is left
unmapped rather than guessed at.

What cannot be resolved is a commune that no longer exists under the name or
code it had when the arrêté was signed - the corpus starts in 1982 and France
has merged communes steadily since (``Brantôme`` -> ``Brantôme en Périgord``,
``Voves`` -> ``Éole-en-Beauce``). Those records keep an empty ``gisco_match``
and are counted in the report rather than being force-fitted onto a neighbour.
Closing that gap needs INSEE's historical commune register, not GISCO.
"""

import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from mudcap_gazettes.common.gisco import load as load_gisco

from .departements import DEPARTEMENTS, departement_code

Row = dict[str, Any]

# The columns this module adds to a commune record.
GISCO_FIELDS = [
    "lau_id",
    "lau_name",
    "nuts3",
    "nuts3_name",
    "nuts2",
    "nuts1",
    "gisco_match",
]

# Annexe names put the movable article last ("Balme (La)"), GASPAR and GISCO put
# it first ("La Balme"); both are dropped before comparison.
_ARTICLE_RE = re.compile(
    r"\((?:la|le|les|l['’])\)|^(?:la|le|les|l['’])\b", re.IGNORECASE
)
_SAINT_RE = re.compile(r"\bst\b")
_SAINTE_RE = re.compile(r"\bste\b")
_LEADING_PARTICLE_RE = re.compile(r"^\s*(?:du|de\s+la|des|de|d')\s+")

# Département labels the annexes spell in ways the official name does not cover.
# "Calavados" and "Eure-et-Loire" are outright typos in the published text.
_DEPT_ALIASES = {
    "calavados": "14",
    "eureetloire": "28",
    "corsedusud": "2A",
    "hautecorse": "2B",
    "reunion": "974",
}


def _fold(text: str) -> str:
    """Strip accents and lowercase, leaving the letters comparable."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def name_key(name: str) -> str:
    """Fold a commune name into a comparison key.

    Drops the movable article, expands the ``St``/``Ste`` abbreviations the
    older annexes use, and removes every non-alphanumeric character, so
    "St-Jean-d'Eyraud" and "Saint-Jean-d’Eyraud" collapse to one key.

    Parameters
    ----------
    name
        A commune name as printed in an annexe or in GISCO.

    Returns
    -------
    str
        The comparison key.
    """
    folded = _ARTICLE_RE.sub(" ", _fold(name))
    folded = _SAINTE_RE.sub("sainte", _SAINT_RE.sub("saint", folded))
    return re.sub(r"[^a-z0-9]+", "", folded)


def dept_key(name: str) -> str:
    """Fold a département label into a comparison key.

    The annexes head their commune lists with free text ("DÉPARTEMENT DU
    CALVADOS"), which reaches this module as "Du Calvados"; the leading particle
    is dropped so it meets the official name.

    Parameters
    ----------
    name
        A département label.

    Returns
    -------
    str
        The comparison key.
    """
    folded = _LEADING_PARTICLE_RE.sub(" ", _fold(name))
    return re.sub(r"[^a-z0-9]+", "", folded)


_DEPT_BY_KEY: dict[str, str] = {
    dept_key(label): code for code, label in DEPARTEMENTS.items()
} | _DEPT_ALIASES


class Index:
    """Lookup tables from an INSEE code, or a name and département, to a LAU."""

    def __init__(self, gisco: pd.DataFrame) -> None:
        self.by_code: dict[str, Row] = {}
        self.nuts_by_dept: dict[str, Row] = {}
        by_dept_name: dict[tuple[str, str], list[Row]] = defaultdict(list)
        by_name: dict[str, list[Row]] = defaultdict(list)

        for record in gisco.to_dict("records"):
            # For France the LAU code is the INSEE commune code.
            record["code_insee"] = record["lau_code"]
            record["departement_code"] = departement_code(record["lau_code"])
            nuts = {
                "nuts3": record["nuts3"],
                "nuts3_name": record["nuts3_name"],
                "nuts2": record["nuts2"],
                "nuts1": record["nuts1"],
            }
            entry = {"lau_id": record["lau_id"], "lau_name": record["lau_name"]} | nuts
            self.by_code[record["code_insee"]] = entry
            key = name_key(record["lau_name"])
            by_dept_name[(record["departement_code"], key)].append(entry)
            by_name[key].append(entry)
            # In France a NUTS 3 is exactly a département, so the département
            # alone fixes the whole NUTS branch even when the commune does not
            # resolve. (Saint-Martin is the one exception Eurostat folds into
            # Guadeloupe; it is still a function, so the map stays well defined.)
            self.nuts_by_dept[record["departement_code"]] = nuts

        # Only unambiguous keys are kept: a name that maps to two communes is
        # not a match, it is a question, and this module does not guess.
        self.by_dept_name = {k: v[0] for k, v in by_dept_name.items() if len(v) == 1}
        self.by_name = {k: v[0] for k, v in by_name.items() if len(v) == 1}


def _blank() -> Row:
    """An empty GISCO block, for a record that could not be resolved."""
    return dict.fromkeys(GISCO_FIELDS, "")


def lookup(index: Index, code_insee: str, commune: str, departement: str) -> Row:
    """Resolve one commune record to its LAU and NUTS identity.

    Parameters
    ----------
    index
        The lookup tables built from the GISCO reference table.
    code_insee
        The INSEE code, or ``""`` for an annexe-derived record.
    commune
        The commune name as published.
    departement
        The département label as published.

    Returns
    -------
    dict
        The :data:`GISCO_FIELDS` block. ``gisco_match`` records how it was
        resolved - ``insee`` (exact code join), ``name`` (name within its
        département), ``name-national`` (no usable département, but the name is
        unique in France), ``dept`` (the commune does not resolve, so only the
        NUTS branch is filled) - and is empty when nothing matched at all.
    """
    entry = index.by_code.get(code_insee) if code_insee else None
    if entry is not None:
        return entry | {"gisco_match": "insee"}

    # An INSEE code is a surer département than the annexe's free-text label,
    # even when the code itself is too old for GISCO to know the commune.
    dept_code = (
        departement_code(code_insee)
        if code_insee
        else _DEPT_BY_KEY.get(dept_key(departement), "")
    )
    key = name_key(commune)

    if dept_code:
        entry = index.by_dept_name.get((dept_code, key))
        if entry is not None:
            return entry | {"gisco_match": "name"}
    else:
        # No usable département: accept the name only when it is unique nationally.
        entry = index.by_name.get(key)
        if entry is not None:
            return entry | {"gisco_match": "name-national"}

    # The commune is gone (merged or renamed) but its département still pins the
    # NUTS branch, which is what regional analysis actually needs.
    nuts = index.nuts_by_dept.get(dept_code)
    if nuts is not None:
        return _blank() | nuts | {"gisco_match": "dept"}
    return _blank()


def attach(rows: list[Row], gisco: pd.DataFrame | None = None) -> dict[str, Any]:
    """Add the GISCO block to every commune record, in place.

    Parameters
    ----------
    rows
        The per-commune records, each with ``code_insee``, ``commune`` and
        ``departement``.
    gisco
        The GISCO reference table; loaded from the cache when omitted.

    Returns
    -------
    dict
        A report: the count per match method, the INSEE codes GISCO does not
        know (merged or abolished communes), and a sample of the unresolved
        commune/département pairs.
    """
    index = Index(load_gisco("FR") if gisco is None else gisco)
    methods: Counter[str] = Counter()
    obsolete_codes: Counter[str] = Counter()
    unresolved: Counter[tuple[str, str]] = Counter()

    for row in rows:
        code = row.get("code_insee", "")
        block = lookup(index, code, row.get("commune", ""), row.get("departement", ""))
        row.update(block)
        methods[block["gisco_match"] or "unmatched"] += 1
        if code and code not in index.by_code:
            obsolete_codes[code] += 1
        if not block["lau_id"]:
            unresolved[(row.get("commune", ""), row.get("departement", ""))] += 1

    return {
        "methods": methods,
        "total": len(rows),
        "obsolete_codes": obsolete_codes,
        "unresolved": unresolved,
    }


def print_report(report: dict[str, Any], stream: Any = sys.stderr) -> None:
    """Print the GISCO mapping coverage and what it could not resolve."""
    total = report["total"] or 1
    methods = report["methods"]
    lau = sum(methods[m] for m in ("insee", "name", "name-national"))
    nuts = lau + methods["dept"]
    print(
        f"\nGISCO mapping over {total:,} commune rows: "
        f"LAU {lau:,} ({lau / total * 100:.2f}%), "
        f"NUTS {nuts:,} ({nuts / total * 100:.2f}%)",
        file=stream,
    )
    for method in ("insee", "name", "name-national", "dept", "unmatched"):
        if methods.get(method):
            print(f"  {method:>14}: {methods[method]:>7,}", file=stream)
    if report["obsolete_codes"]:
        codes = report["obsolete_codes"]
        print(
            f"{len(codes)} INSEE code(s) GISCO does not know - communes merged or "
            f"abolished since the arrêté ({sum(codes.values()):,} rows): "
            f"{sorted(codes)[:10]}",
            file=stream,
        )
    if report["unresolved"]:
        pairs = report["unresolved"]
        print(
            f"{len(pairs)} commune/département pair(s) with no LAU - almost all are "
            f"pre-merger names retired since the arrêté (they keep their NUTS); "
            f"closing this needs INSEE's historical commune register, not GISCO:",
            file=stream,
        )
        for (commune, dept), count in pairs.most_common(8):
            print(f"  {commune} ({dept}) x{count}", file=stream)
