"""Eurostat/GISCO LAU and NUTS reference tables, shared by both countries.

Two tables give the statistical geography the outputs are keyed to:

* the **LAU-NUTS correspondence workbook** (one sheet per country), which says
  which NUTS 3 each Local Administrative Unit (commune, gemeente) belongs to and
  carries its population and area. The LAU geometry files carry no NUTS code,
  so this workbook is the authoritative link;
* the **NUTS attribute table**, for the region names.

Both countries use the same vintage, LAU 2024 and NUTS 2024. For France the LAU
code is the INSEE commune code; for Belgium it is the NIS/INS code, so in both
cases national records join on the code itself. Only codes and names are kept:
the boundary geometries, which carry an EuroGeographics licence condition, are
not stored or redistributed by this package.
"""

import sys
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd

from mudcap_gazettes.common import http
from mudcap_gazettes.common.paths import CACHE_ROOT

# LAU 2024 is keyed to NUTS 2024; they must move together.
LAU_YEAR = 2024
NUTS_YEAR = 2024

LAU_NUTS_URL = (
    "https://ec.europa.eu/eurostat/documents/345175/501971/"
    f"EU-27-LAU-{LAU_YEAR}-NUTS-{NUTS_YEAR}.xlsx"
)
NUTS_URL = (
    "https://gisco-services.ec.europa.eu/distribution/v2/nuts/csv/"
    f"NUTS_AT_{NUTS_YEAR}.csv"
)

CACHE_DIR = CACHE_ROOT / "gisco"
LAU_NUTS_XLSX = CACHE_DIR / f"lau_nuts_{LAU_YEAR}.xlsx"
NUTS_CSV = CACHE_DIR / f"nuts_{NUTS_YEAR}.csv"

# Correspondence sheet header -> name used downstream.
COLUMN_MAP = {
    "NUTS3": "nuts3",
    "LAU CODE": "lau_code",
    "EU LAU CODE": "lau_id",
    "LAU NAME NATIONAL": "lau_name",
    "LAU NAME LATIN": "lau_name_latin",
    "POPULATION": "population",
    "TOTAL AREA (m2)": "area_m2",
    "DEGURBA": "degurba",
    "COASTAL AREA": "coastal",
    "CITY ID": "city_id",
    "FUA ID": "fua_id",
}
# Columns that some sheets lack; filled with blanks instead of failing.
OPTIONAL_COLUMNS = {"LAU NAME LATIN", "COASTAL AREA", "CITY ID", "FUA ID"}

COLUMNS = [
    "country",
    "lau_code",
    "lau_id",
    "lau_name",
    "lau_name_latin",
    "nuts3",
    "nuts3_name",
    "nuts2",
    "nuts2_name",
    "nuts1",
    "nuts1_name",
    "population",
    "area_km2",
    "degurba",
    "city_id",
    "fua_id",
]


def parquet_path(country: str) -> Path:
    """Return the cache path of one country's reference table.

    Parameters
    ----------
    country
        ISO 3166-1 alpha-2 code, ``"FR"`` or ``"BE"``.

    Returns
    -------
    pathlib.Path
        The Parquet file the table is cached in.
    """
    return CACHE_DIR / f"lau_{country.lower()}_{LAU_YEAR}.parquet"


def read_correspondence(path: Path, country: str) -> pd.DataFrame:
    """Read one country sheet of the LAU-NUTS correspondence workbook.

    Parameters
    ----------
    path
        The cached workbook.
    country
        The sheet name, which is the country code.

    Returns
    -------
    pandas.DataFrame
        One row per LAU, columns renamed per :data:`COLUMN_MAP`.

    Raises
    ------
    RuntimeError
        When a required column is missing from the sheet.
    """
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook[country].iter_rows(values_only=True)
        header = [str(c).strip() if c is not None else "" for c in next(rows)]
        missing = set(COLUMN_MAP) - set(header) - OPTIONAL_COLUMNS
        if missing:
            raise RuntimeError(f"{path.name} sheet {country}: missing {missing}")
        index = {name: header.index(name) for name in COLUMN_MAP if name in header}
        records: list[dict[str, Any]] = [
            {
                out: row[index[src]] if src in index else None
                for src, out in COLUMN_MAP.items()
            }
            for row in rows
            # Trailing blank rows carry no LAU code.
            if row[index["LAU CODE"]]
        ]
    finally:
        workbook.close()
    return pd.DataFrame.from_records(records)


def read_nuts_names(path: Path) -> dict[str, str]:
    """Map every NUTS id to its Latin-script name.

    Parameters
    ----------
    path
        The cached GISCO NUTS attribute CSV.

    Returns
    -------
    dict
        ``{"FRK21": "Ain", ...}`` for every level and country.
    """
    frame = pd.read_csv(path, dtype=str, encoding="utf-8", keep_default_na=False)
    # Many GISCO names carry a trailing space.
    names = frame["NAME_LATN"].str.strip()
    return dict(zip(frame["NUTS_ID"], names, strict=True))


def normalise(
    raw: pd.DataFrame, nuts_names: dict[str, str], country: str
) -> pd.DataFrame:
    """Type the correspondence table and expand the NUTS hierarchy.

    NUTS codes are positional, so NUTS 2 and NUTS 1 are the first four and
    three characters of the NUTS 3 code.

    Parameters
    ----------
    raw
        The table read by :func:`read_correspondence`.
    nuts_names
        NUTS id -> name, from :func:`read_nuts_names`.
    country
        The country code, stored in its own column.

    Returns
    -------
    pandas.DataFrame
        One row per LAU with the columns of :data:`COLUMNS`.
    """
    frame = raw.copy()
    for column in (
        "nuts3",
        "lau_code",
        "lau_id",
        "lau_name",
        "lau_name_latin",
        "city_id",
        "fua_id",
    ):
        frame[column] = frame[column].fillna("").astype(str).str.strip()
    frame["country"] = country
    frame["nuts2"] = frame["nuts3"].str.slice(0, 4)
    frame["nuts1"] = frame["nuts3"].str.slice(0, 3)
    for level in ("nuts3", "nuts2", "nuts1"):
        frame[f"{level}_name"] = frame[level].map(lambda v: nuts_names.get(v, ""))
    frame["population"] = pd.to_numeric(frame["population"], errors="coerce")
    frame["area_km2"] = pd.to_numeric(frame["area_m2"], errors="coerce") / 1e6
    frame["degurba"] = pd.to_numeric(frame["degurba"], errors="coerce").astype("Int64")
    return frame[COLUMNS]


def build(country: str, refresh: bool = False) -> pd.DataFrame:
    """Download the GISCO tables, normalize one country and cache it.

    Parameters
    ----------
    country
        ``"FR"`` or ``"BE"``.
    refresh
        Download the sources again before rebuilding.

    Returns
    -------
    pandas.DataFrame
        The country's LAU/NUTS reference table.
    """
    workbook = http.download(LAU_NUTS_URL, LAU_NUTS_XLSX, refresh=refresh)
    names = read_nuts_names(http.download(NUTS_URL, NUTS_CSV, refresh=refresh))
    frame = normalise(read_correspondence(workbook, country), names, country)
    path = parquet_path(country)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
    return frame


def load(country: str) -> pd.DataFrame:
    """Load one country's cached reference table, building it if missing.

    Parameters
    ----------
    country
        ``"FR"`` or ``"BE"``.

    Returns
    -------
    pandas.DataFrame
        The country's LAU/NUTS reference table.
    """
    path = parquet_path(country)
    return pd.read_parquet(path) if path.exists() else build(country)


def run(refresh: bool = False) -> None:
    """Build both countries' tables and print a short summary.

    Parameters
    ----------
    refresh
        Download the sources again before rebuilding.
    """
    for country in ("FR", "BE"):
        frame = build(country, refresh=refresh)
        print(
            f"GISCO LAU {LAU_YEAR} / NUTS {NUTS_YEAR} ({country}): {len(frame):,} LAU, "
            f"{frame['nuts3'].nunique()} NUTS 3, {frame['nuts2'].nunique()} NUTS 2, "
            f"{frame['nuts1'].nunique()} NUTS 1",
            file=sys.stderr,
        )
        unnamed = frame.loc[frame["nuts3_name"] == "", "nuts3"].unique()
        if len(unnamed):
            print(f"  NUTS 3 without a name: {unnamed[:10]}", file=sys.stderr)
