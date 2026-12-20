"""Build the Belgian act x municipality table from the scraped acts.

Each place named in an act's ``location_terms`` becomes one row per LAU 2024
municipality it resolves to (:mod:`.resolve`): one row for a municipality or a
section, several for a municipality merged in 2025. A whole region or province
gets one row at its NUTS level, with no LAU. Unresolved names are kept, without
codes, so that nothing the act says is silently dropped.
"""

import sys
from collections import Counter

import pandas as pd

from mudcap_gazettes.common import gisco
from mudcap_gazettes.common.paths import data_dir

from .resolve import Resolver
from .scrape import act_csv

LAU_CSV_NAME = "moniteur_belge_calamites_lau.csv"

# Act categories that grant recognition to the places they name. The others
# (amendments, translations, procedural acts) only mention places.
RECOGNISING = {"recognition", "extension"}

FIELDS = [
    "numac",
    "status",
    "place",
    "match_method",
    "lau_id",
    "lau_name",
    "nuts3",
    "nuts3_name",
    "nuts2",
    "nuts1",
]


def place_rows(
    acts: pd.DataFrame, resolver: Resolver, lau: pd.DataFrame
) -> pd.DataFrame:
    """Explode the acts' place names into act x municipality rows.

    Parameters
    ----------
    acts
        The scraped act table.
    resolver
        The name lookup.
    lau
        The Belgian GISCO LAU table (:func:`mudcap_gazettes.common.gisco.load`).

    Returns
    -------
    pandas.DataFrame
        One row per act, place and LAU, with the columns of :data:`FIELDS`.
    """
    by_code = lau.set_index("lau_code")
    rows: list[dict[str, str]] = []
    for act in acts.itertuples(index=False):
        places = [p.strip() for p in str(act.location_terms).split(";") if p.strip()]
        status = "recognised" if act.act_category in RECOGNISING else "mentioned"
        resolved = resolver.resolve_all(places)
        for place, (codes, method) in zip(places, resolved, strict=True):
            if method == "heading":
                continue
            base = {
                "numac": str(act.numac),
                "status": status,
                "place": place,
                "match_method": method,
            }
            if not codes:
                rows.append(base)
            elif method in {"region", "province", "country"}:
                code = codes[0]
                rows.append(
                    {
                        **base,
                        "nuts1": code[:3] if len(code) >= 3 else "",
                        "nuts2": code if len(code) == 4 else "",
                    }
                )
            else:
                for code in codes:
                    unit = {k: str(v) for k, v in by_code.loc[code].items()}
                    rows.append(
                        {
                            **base,
                            "lau_id": unit["lau_id"],
                            "lau_name": unit["lau_name_latin"] or unit["lau_name"],
                            "nuts3": unit["nuts3"],
                            "nuts3_name": unit["nuts3_name"],
                            "nuts2": unit["nuts2"],
                            "nuts1": unit["nuts1"],
                        }
                    )
    return pd.DataFrame(rows, columns=FIELDS).fillna("")


def run() -> pd.DataFrame:
    """Write the Belgian act x municipality table and print a match report.

    Returns
    -------
    pandas.DataFrame
        The table as written.
    """
    acts = pd.read_csv(act_csv(), dtype=str, keep_default_na=False)
    table = place_rows(acts, Resolver.build(), gisco.load("BE"))
    path = data_dir() / "be" / LAU_CSV_NAME
    table.to_csv(path, index=False, encoding="utf-8")

    out = sys.stderr
    print(
        f"{len(table):,} act x place rows from {table['numac'].nunique()} acts "
        f"-> {path}",
        file=out,
    )
    for method, count in Counter(table["match_method"]).most_common():
        print(f"  {method:>24}: {count:6,}", file=out)
    missed = table[table["match_method"].isin(["unmatched", "ambiguous"])]
    if len(missed):
        print(
            "Unresolved names (hamlets, quarters, or non-place fragments the "
            "scope reader kept):",
            file=out,
        )
        for place, count in Counter(missed["place"]).most_common(15):
            print(f"  x{count}  {place[:70]}", file=out)
    return table
