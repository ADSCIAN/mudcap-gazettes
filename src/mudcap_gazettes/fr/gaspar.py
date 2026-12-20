"""Download and normalize the GASPAR CatNat register.

GASPAR (Gestion ASsistée des Procédures Administratives relatives aux Risques)
is the ministry's own register of the communes recognized in a state of natural
disaster. Its national export is published on data.gouv.fr as a zip of CSVs;
only ``catnat_gaspar_*.csv`` is used here.

GASPAR is the reference for which communes each decree *recognized*, under which
hazard and for which event dates. It carries neither the decree text nor the
*refused* communes, which come from the Journal officiel (:mod:`.jorf`).
"""

import sys
import zipfile
from pathlib import Path

import pandas as pd

from mudcap_gazettes.common import http
from mudcap_gazettes.common.paths import CACHE_ROOT

from .departements import departement_code, departement_name

# The "Base nationale GASPAR" resource on data.gouv.fr. The stable resource id
# always points at the latest national export.
GASPAR_URL = (
    "https://www.data.gouv.fr/api/1/datasets/r/d6fb9e18-b66b-499c-8284-46a3595579cc"
)

CACHE_DIR = CACHE_ROOT / "fr"
ZIP_PATH = CACHE_DIR / "gaspar.zip"
PARQUET_PATH = CACHE_DIR / "catnat.parquet"

# The export is UTF-8 and semicolon-separated, with datetimes at noon. (Read as
# Latin-1 it never errors but silently double-encodes: "Coulées" -> "CoulÃ©es".)
CSV_ENCODING = "utf-8"
CSV_SEP = ";"

# GASPAR export column -> name used downstream. The other columns are dropped.
COLUMN_MAP = {
    "id_gaspar": "nor",
    "code_commune": "code_insee",
    "libelle_commune": "commune",
    "num_risque_jo": "hazard_code",
    "lib_risque_jo": "hazard_label",
    "date_debut": "event_start",
    "date_fin": "event_end",
    "date_signature_arrete": "signature_date",
    "date_publication_jo": "publication_date",
}


def download_zip(refresh: bool = False) -> Path:
    """Download the GASPAR national zip, reusing the cached copy by default.

    Parameters
    ----------
    refresh
        Download again even when a cached zip is present.

    Returns
    -------
    pathlib.Path
        The path to the cached zip.
    """
    return http.download(GASPAR_URL, ZIP_PATH, refresh=refresh, timeout=300)


def read_catnat_csv(zip_path: Path) -> pd.DataFrame:
    """Read the ``catnat_gaspar_*.csv`` member of the GASPAR zip.

    Parameters
    ----------
    zip_path
        The path to the GASPAR national zip.

    Returns
    -------
    pandas.DataFrame
        The raw CatNat table, every column read as a string.

    Raises
    ------
    RuntimeError
        When the zip holds no CatNat CSV.
    """
    with zipfile.ZipFile(zip_path) as archive:
        members = [n for n in archive.namelist() if n.startswith("catnat_gaspar")]
        if not members:
            raise RuntimeError(f"no catnat_gaspar CSV in {zip_path}")
        with archive.open(members[0]) as handle:
            return pd.read_csv(
                handle,
                sep=CSV_SEP,
                encoding=CSV_ENCODING,
                dtype=str,
                keep_default_na=False,
            )


def fix_mojibake(text: str) -> str:
    """Repair a doubly encoded string, e.g. ``"Ã‰perlecques"`` -> ``"Éperlecques"``.

    Most names in the export are clean UTF-8, but some were encoded twice. Such
    a string is repaired by encoding it back to the CP1252 bytes it was misread
    from and decoding those as UTF-8. A repair that fails is abandoned, so a
    genuine name is never corrupted.

    Parameters
    ----------
    text
        A commune or hazard label from the export.

    Returns
    -------
    str
        The repaired text, or the original when it is already clean.
    """
    if "Ã" not in text and "Â" not in text:
        return text
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return text


def normalise(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename, type and enrich the raw CatNat table.

    Datetimes are cut to ISO dates (the noon time carries no information), and
    the département is derived from the INSEE code, so GASPAR rows and annex
    rows share one vocabulary.

    Parameters
    ----------
    raw
        The table as read from the CSV.

    Returns
    -------
    pandas.DataFrame
        One row per commune and decree.
    """
    frame = raw.rename(columns=COLUMN_MAP)[list(COLUMN_MAP.values())].copy()
    for column in ("event_start", "event_end", "signature_date", "publication_date"):
        frame[column] = frame[column].str.slice(0, 10)
    for column in ("commune", "hazard_label"):
        frame[column] = frame[column].map(fix_mojibake)
    frame["departement_code"] = frame["code_insee"].map(departement_code)
    frame["departement"] = frame["code_insee"].map(departement_name)
    return frame


def build(refresh: bool = False) -> pd.DataFrame:
    """Download, normalize and cache the CatNat table as Parquet.

    Parameters
    ----------
    refresh
        Download the source zip again before rebuilding.

    Returns
    -------
    pandas.DataFrame
        The normalized per-commune CatNat table.
    """
    frame = normalise(read_catnat_csv(download_zip(refresh)))
    PARQUET_PATH.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(PARQUET_PATH, index=False)
    return frame


def load() -> pd.DataFrame:
    """Load the cached CatNat table, building it first if it is missing.

    Returns
    -------
    pandas.DataFrame
        The normalized per-commune CatNat table.
    """
    return pd.read_parquet(PARQUET_PATH) if PARQUET_PATH.exists() else build()


def run(refresh: bool = False) -> None:
    """Build the cached table and print a short coverage report.

    Parameters
    ----------
    refresh
        Download the source zip again before rebuilding.
    """
    frame = build(refresh=refresh)
    years = frame["publication_date"].str.slice(0, 4)
    print(
        f"GASPAR: {len(frame):,} rows, {frame['nor'].nunique():,} decrees, "
        f"{years.min()}..{years.max()} -> {PARQUET_PATH}",
        file=sys.stderr,
    )
    unknown = frame.loc[frame["departement"] == "", "code_insee"].unique()
    if len(unknown):
        print(
            f"  {len(unknown)} INSEE code(s) with no département: {unknown[:10]}",
            file=sys.stderr,
        )
