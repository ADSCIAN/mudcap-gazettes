"""Assemble the data release: tables, act texts and a data README.

The release folder is what goes to Zenodo, and what reviewers receive before
that. It holds the combined tables, the country tables without their text
column, the act texts as a separate corpus, a README with the schema, sources
and licence, and a checksum per file. Run ``combine`` first.
"""

import datetime as dt
import gzip
import hashlib
import shutil
import sys
import zipfile
from importlib import resources
from pathlib import Path
from string import Template

import pandas as pd

from mudcap_gazettes import __version__
from mudcap_gazettes.be.build import LAU_CSV_NAME
from mudcap_gazettes.be.scrape import ACT_CSV_NAME as BE_ACT_CSV
from mudcap_gazettes.common.paths import data_dir
from mudcap_gazettes.fr.build import ACT_CSV_NAME as FR_ACT_CSV
from mudcap_gazettes.fr.build import COMMUNE_CSV_NAME as FR_COMMUNE_CSV

CORPUS_COLUMNS = [
    "country",
    "act_id",
    "title",
    "link",
    "publication_date",
    "text_source",
    "text",
]


def _read(path: Path) -> pd.DataFrame:
    """Read a table with every column as text."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _corpus(fr_acts: pd.DataFrame, be_acts: pd.DataFrame) -> pd.DataFrame:
    """Gather the act texts of both countries, one row per act with a text.

    Parameters
    ----------
    fr_acts, be_acts
        The country act tables, with their ``text`` column.

    Returns
    -------
    pandas.DataFrame
        The columns of :data:`CORPUS_COLUMNS`.
    """
    frames = [
        fr_acts.assign(country="FR", act_id=fr_acts["nor"]),
        be_acts.assign(country="BE", act_id=be_acts["numac"]),
    ]
    corpus = pd.concat([f[CORPUS_COLUMNS] for f in frames], ignore_index=True)
    return corpus[corpus["text"].str.strip() != ""].reset_index(drop=True)


def _checksums(folder: Path) -> None:
    """Write ``SHA256SUMS.txt`` for every file under a folder."""
    lines = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.relative_to(folder).as_posix()}")
    (folder / "SHA256SUMS.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
    )


def run(out: Path | None = None, archive: bool = True) -> Path:
    """Write the release folder and, optionally, its zip archive.

    Parameters
    ----------
    out
        Parent folder of the release; defaults to ``data/release``.
    archive
        Also write ``<release>.zip`` next to the folder.

    Returns
    -------
    pathlib.Path
        The release folder, ``mudcap-gazettes-data-<version>``.

    Raises
    ------
    FileNotFoundError
        When a country or combined table is missing.
    """
    source = data_dir()
    release = (out or source / "release") / f"mudcap-gazettes-data-{__version__}"
    if release.exists():
        shutil.rmtree(release)

    combined = release / "combined"
    combined.mkdir(parents=True)
    for name in ("acts", "act_municipalities"):
        for suffix in (".csv", ".parquet"):
            shutil.copy2(source / "combined" / f"{name}{suffix}", combined)

    fr_acts = _read(source / "fr" / FR_ACT_CSV)
    be_acts = _read(source / "be" / BE_ACT_CSV)
    tables = {
        release / "france" / FR_ACT_CSV: fr_acts.drop(columns="text"),
        release / "france" / FR_COMMUNE_CSV: _read(source / "fr" / FR_COMMUNE_CSV),
        release / "belgium" / BE_ACT_CSV: be_acts.drop(columns="text"),
        release / "belgium" / LAU_CSV_NAME: _read(source / "be" / LAU_CSV_NAME),
    }
    for path, table in tables.items():
        path.parent.mkdir(exist_ok=True)
        table.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")

    corpus = _corpus(fr_acts, be_acts)
    (release / "corpus").mkdir()
    corpus.to_parquet(release / "corpus" / "act_texts.parquet", index=False)
    with gzip.open(
        release / "corpus" / "act_texts.jsonl.gz", "wt", encoding="utf-8", newline="\n"
    ) as f:
        corpus.to_json(f, orient="records", lines=True, force_ascii=False)

    acts = pd.read_parquet(combined / "acts.parquet")
    places = pd.read_parquet(combined / "act_municipalities.parquet")
    template = Template(
        resources.files("mudcap_gazettes")
        .joinpath("release_readme.md")
        .read_text("utf-8")
    )
    readme = template.substitute(
        version=__version__,
        date=dt.date.today().isoformat(),
        n_acts=f"{len(acts):,}",
        n_places=f"{len(places):,}",
        n_fr_acts=f"{len(fr_acts):,}",
        n_fr_places=f"{len(tables[release / 'france' / FR_COMMUNE_CSV]):,}",
        n_be_acts=f"{len(be_acts):,}",
        n_be_places=f"{len(tables[release / 'belgium' / LAU_CSV_NAME]):,}",
        n_texts=f"{len(corpus):,}",
        n_ocr=f"{(be_acts['text_source'] == 'pdf-ocr').sum():,}",
    )
    (release / "README.md").write_text(readme, encoding="utf-8", newline="\n")
    (release / "LICENSE.txt").write_text(
        "Creative Commons Attribution 4.0 International (CC BY 4.0)\n"
        "https://creativecommons.org/licenses/by/4.0/legalcode\n\n"
        "Attribution: see README.md, Sources and licences.\n",
        encoding="utf-8",
        newline="\n",
    )
    _checksums(release)

    if archive:
        zip_path = release.parent / f"{release.name}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(p for p in release.rglob("*") if p.is_file()):
                zf.write(path, Path(release.name) / path.relative_to(release))
        print(f"release archive -> {zip_path}", file=sys.stderr)
    print(
        f"release {__version__}: {len(acts):,} acts, {len(places):,} act x place "
        f"rows, {len(corpus):,} texts -> {release}",
        file=sys.stderr,
    )
    return release
