"""Resolve the place names of the Belgian acts to LAU 2024 municipalities.

The acts name places as they were called when the act was written: current
municipalities, the former municipalities merged in 1977 (now sub-municipalities
or "sections"), French exonyms of Flemish towns, a few typos, and, after
January 2025, the newly merged municipalities. Each name gets the first rule
that applies, recorded as ``match_method``:

- ``region``, ``province`` or ``country`` - a whole area ("la Région wallonne",
  "Hainaut"), kept at NUTS 1, NUTS 2 or country level;
- ``municipality`` - a 2024 municipality name, in French, Dutch or German;
- ``sub-municipality`` - a 2024 sub-municipality name that is unique in Belgium;
- ``sub-municipality-context`` - a sub-municipality name shared by several
  municipalities ("Strée"), settled by a neighboring name in the same act
  ("Beaumont (sections de Leugnies, Strée et Thirimont)");
- ``merged-2025`` - a municipality created on 1 January 2025, expanded to the
  2024 municipalities it absorbed;
- ``alias`` - a curated spelling, exonym, former commune or OCR slip
  (:data:`ALIASES`);
- ``heading`` - a province heading of a list ("In de provincie Limburg",
  "Dans la province de Brabant"), not a place; dropped by the build;
- ``ambiguous`` or ``unmatched`` - left without a code, never guessed.

Reference names come from the Statbel administrative units published on
OpenDataSoft, for the 2024 and 2025 vintages. They are downloaded once and
cached; they are not redistributed.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import pandas as pd

from mudcap_gazettes.common import http
from mudcap_gazettes.common.paths import CACHE_ROOT
from mudcap_gazettes.common.text import name_key

CACHE_DIR = CACHE_ROOT / "be_ref"
ODS = "https://public.opendatasoft.com/api/explore/v2.1/catalog/datasets"


def _export(dataset: str, select: str) -> str:
    """Build an OpenDataSoft CSV export URL for the 2024 and later vintages."""
    return (
        f"{ODS}/{dataset}/exports/csv?select={select}"
        "&where=year%3E%3Ddate%272024-01-01%27&limit=-1&delimiter=%2C"
    )


MUNICIPALITIES_URL = _export(
    "georef-belgium-municipality-millesime",
    "year,mun_code,mun_name_fr,mun_name_nl,mun_name_de,reg_code",
)
SUBMUNICIPALITIES_URL = _export(
    "georef-belgium-submunicipality-millesime",
    "year,smun_code,smun_name_fr,smun_name_nl,smun_name_de,mun_code",
)

# Curated aliases: source spelling -> a name the lookup already resolves. Each
# entry was checked against the act that uses it.
ALIASES = {
    # OCR slips and pre-1977 spellings in the scanned acts, each checked against
    # the arrondissement or municipality heading it is listed under.
    "Aiken": "Alken",
    "Alben": "Alken",
    "Amsel": "Amel",
    "Avenne": "Saint-Hubert",  # Awenne
    "Beaussain": "La Roche-en-Ardenne",  # Beausaint
    "Bernal": "Durbuy",  # Bomal
    "Bielvehe": "Bever",  # Biévène
    "Braine-l'Alleod": "Braine-l'Alleud",
    "Diksmude": "Diksmuide",
    "Grez-Dolceau": "Grez-Doiceau",
    "Hacy": "Arlon",  # Hachy
    "Hascht": "Haacht",
    "Herck-le-Ville": "Herk-de-Stad",
    "Herk-la-Ville": "Herk-de-Stad",
    "Hoeilaar": "Hoeilaart",
    "Horne": "Herne",
    "Masseik": "Maaseik",
    "Rijkeversel": "Rijkevorsel",
    "Spermalie": "Middelkerke",  # former commune, merged in 1977
    "Stabrock": "Stabroek",
    "Willebrock": "Willebroek",
    "Zarren-Werken": "Kortemark",  # former commune, merged in 1977
    # Spelling variants, older spellings and OCR slips in the acts.
    "Alveringen": "Alveringem",
    "Bütgenbach - Butgenbach": "Bütgenbach",
    "Butchenbach": "Bütgenbach",
    "Croix-les-Rouveroy": "Croix-lez-Rouveroy",
    "Ecaussines": "Écaussinnes",
    "Fauvilliers": "Fauvillers",
    "Frasnes-les-Anvaing": "Frasnes-lez-Anvaing",
    "Gerpinne": "Gerpinnes",
    "Kortemberg": "Kortenberg",
    "Morlanwez": "Morlanwelz",
    "Ottignies-Louvainla-Neuve": "Ottignies-Louvain-la-Neuve",
    "Ramilies": "Ramillies",
    "Saint-Ode": "Sainte-Ode",
    "VIeteren": "Vleteren",
    "Wasseige": "Wasseiges",
    "Watermael-Boitsort": "Watermael-Boitsfort",
    "Zwalin": "Zwalm",
    # French exonyms and short forms the reference names do not carry.
    "Audenaerde": "Oudenaarde",
    "Coq-sur-Mer": "De Haan",
    "Coxyde": "Koksijde",
    "Gammerages": "Galmaarden",
    "Haan": "De Haan",
    "Lierre": "Lier",
    "Looz": "Borgloon",
    "Montaigu": "Scherpenheuvel-Zichem",
    "Pinte": "De Pinte",
    "Termonde": "Dendermonde",
    "Tongres": "Tongeren",
    "Tongres-Looz": "Tongeren-Borgloon",
    # Former municipalities, merged in 2019, and a sub-municipality short form.
    "Meeuwen-Gruitrode": "Oudsbergen",
    "Nieuwkerken": "Nieuwkerken-Waas",
    # Bare stems the acts use for a longer name, or a village for its commune.
    "Chapelle": "Chapelle-lez-Herlaimont",
    "Melreux-Hotton": "Hotton",
    "Montigny": "Montigny-le-Tilleul",
    "Orp": "Orp-Jauche",
    "Péronnes-les-Antoing": "Antoing",
    "Saint-Georges": "Saint-Georges-sur-Meuse",
    "Silly-Centre": "Silly",
    # A hamlet, not a sub-municipality.
    "Cielle": "La Roche-en-Ardenne",
}

# Whole areas, as the acts name them -> (NUTS code, level).
AREAS = {
    "la Région flamande": ("BE2", "region"),
    "le territoire flamand": ("BE2", "region"),
    "l'entièreté du territoire flamand": ("BE2", "region"),
    "toutes les provinces flamandes": ("BE2", "region"),
    "Région wallonne": ("BE3", "region"),
    "le territoire wallon": ("BE3", "region"),
    "la forêt wallonne": ("BE3", "region"),
    "la Région de Bruxelles-Capitale": ("BE1", "region"),
    "l'entièreté du territoire belge": ("BE", "country"),
    # Provinces whose name is not also a municipality name; "Namur", "Liège",
    # "Limbourg" and "Antwerpen" are left to the municipality lookup.
    "Brabant flamand": ("BE24", "province"),
    "Flandre occidentale": ("BE25", "province"),
    "Flandre orientale": ("BE23", "province"),
    "Brabant wallon": ("BE31", "province"),
    "Hainaut": ("BE32", "province"),
    "Luxembourg": ("BE34", "province"),
}

_PARENS_RE = re.compile(r"\s*\([^)]*\)")
# A province heading kept in a list, in French or Dutch, including the
# pre-1995 province of Brabant: it groups the names after it, it is not one.
HEADING_RE = re.compile(
    r"^(?:(?:in|dans)\s+)?(?:(?:de|la|le)\s+)?provinc(?:ie|e|é)\b|^brabant$",
    re.IGNORECASE,
)
# "Lierre en province d'Anvers": the province only disambiguates.
_PROVINCE_SUFFIX_RE = re.compile(r"\s+en\s+province\s+d.*$", re.IGNORECASE)


def key(name: str) -> str:
    """Fold a Belgian place name into a comparison key.

    A parenthetical qualifier ("Tubize (Clabecq)") and a trailing "en province
    de ..." are dropped, then the shared
    :func:`~mudcap_gazettes.common.text.name_key` folding applies.

    Parameters
    ----------
    name
        A place name as printed in an act or a reference table.

    Returns
    -------
    str
        The comparison key, empty for a blank name.
    """
    name = _PROVINCE_SUFFIX_RE.sub("", _PARENS_RE.sub(" ", name))
    return name_key(name.replace("ß", "ss"))


_AREA_KEYS = {key(k): v for k, v in AREAS.items()}


def _download(url: str, name: str, refresh: bool) -> pd.DataFrame:
    """Download (once) and read an OpenDataSoft CSV export."""
    path = http.download(url, CACHE_DIR / name, refresh=refresh)
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


@dataclass
class Resolver:
    """Name -> LAU 2024 lookup, built from the reference tables.

    Attributes
    ----------
    lookup
        Key -> (LAU codes, method), for every name with a single meaning.
    ambiguous
        Sub-municipality key -> the LAU codes of every municipality using it.
    """

    lookup: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)
    ambiguous: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def build(cls, refresh: bool = False) -> "Resolver":
        """Download the reference names and build the lookup.

        Parameters
        ----------
        refresh
            Download the reference tables again.

        Returns
        -------
        Resolver
            The ready lookup.

        Raises
        ------
        RuntimeError
            When an alias points at a name the lookup cannot resolve.
        """
        mun = _download(MUNICIPALITIES_URL, "municipalities.csv", refresh)
        sub = _download(SUBMUNICIPALITIES_URL, "submunicipalities.csv", refresh)
        mun24 = mun[mun["year"].str.startswith("2024")]
        mun25 = mun[mun["year"].str.startswith("2025")]
        sub24 = sub[sub["year"].str.startswith("2024")]
        sub25 = sub[sub["year"].str.startswith("2025")]
        names = ("_name_fr", "_name_nl", "_name_de")

        resolver = cls()
        # Municipality names win over everything else.
        for row in mun24.itertuples(index=False):
            for suffix in names:
                if k := key(getattr(row, "mun" + suffix)):
                    code = str(row.mun_code)
                    resolver.lookup.setdefault(k, ((code,), "municipality"))

        # Sub-municipality names: unique ones resolve, shared ones wait for context.
        owners: dict[str, set[str]] = {}
        for row in sub24.itertuples(index=False):
            for suffix in names:
                if k := key(getattr(row, "smun" + suffix)):
                    owners.setdefault(k, set()).add(str(row.mun_code))
        for k, owner_codes in owners.items():
            if len(owner_codes) == 1:
                resolver.lookup.setdefault(k, (tuple(owner_codes), "sub-municipality"))
            elif k not in resolver.lookup:
                resolver.ambiguous[k] = owner_codes

        # Municipalities created in 2025, expanded to their 2024 parts through
        # the sub-municipalities, which did not change.
        parts = sub25.merge(sub24, on="smun_code", suffixes=("_25", "_24"))
        succession: dict[str, set[str]] = {}
        for new, old in zip(parts["mun_code_25"], parts["mun_code_24"], strict=True):
            succession.setdefault(str(new), set()).add(str(old))
        for row in mun25.itertuples(index=False):
            parents = tuple(sorted(succession.get(str(row.mun_code), set())))
            if len(parents) > 1:
                for suffix in names:
                    if k := key(getattr(row, "mun" + suffix)):
                        resolver.lookup.setdefault(k, (parents, "merged-2025"))

        # Aliases last, checked against the names they rely on.
        for source, target in ALIASES.items():
            if key(target) not in resolver.lookup:
                raise RuntimeError(f"alias target not resolvable: {target}")
            target_codes, _ = resolver.lookup[key(target)]
            resolver.lookup.setdefault(key(source), (target_codes, "alias"))
        return resolver

    def resolve(self, place: str) -> tuple[tuple[str, ...], str]:
        """Resolve one place name, without context.

        Parameters
        ----------
        place
            A name from an act's ``location_terms``.

        Returns
        -------
        tuple
            ``(codes, match_method)``. Codes are LAU codes, or a NUTS code for a
            whole area; an unresolved name gives ``((), "unmatched")`` or
            ``((), "ambiguous")``.
        """
        if HEADING_RE.match(place.strip()):
            return (), "heading"
        k = key(place)
        if k in _AREA_KEYS:
            code, level = _AREA_KEYS[k]
            return (code,), level
        if k in self.lookup:
            return self.lookup[k]
        if k in self.ambiguous:
            return (), "ambiguous"
        return (), "unmatched"

    def resolve_all(self, places: Sequence[str]) -> list[tuple[tuple[str, ...], str]]:
        """Resolve the place names of one act, using each other as context.

        A shared sub-municipality name is settled by the nearest name before it
        (or, failing that, after it) that resolved to one of its candidate
        municipalities: acts list a commune and then its sections.

        Parameters
        ----------
        places
            The act's place names, in their order in the act.

        Returns
        -------
        list of tuple
            One ``(codes, match_method)`` per place, as in :meth:`resolve`.
        """
        results = [self.resolve(p) for p in places]
        for i, (_, method) in enumerate(results):
            if method != "ambiguous":
                continue
            candidates = self.ambiguous[key(places[i])]
            neighbours = list(reversed(results[:i])) + results[i + 1 :]
            for other, other_method in neighbours:
                if (
                    len(other) == 1
                    and other[0] in candidates
                    and other_method != "ambiguous"
                ):
                    results[i] = (other, "sub-municipality-context")
                    break
        return results
