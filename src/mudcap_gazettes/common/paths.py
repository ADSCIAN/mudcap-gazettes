"""Where the pipelines keep their caches and write their outputs.

Both roots are relative to the working directory by default and can be moved
with environment variables, so the package also runs from outside the repository.
"""

import os
from pathlib import Path

CACHE_ROOT = Path(os.environ.get("MUDCAP_GAZETTES_CACHE", ".cache"))
DATA_ROOT = Path(os.environ.get("MUDCAP_GAZETTES_DATA", "data"))


def cache_dir(name: str) -> Path:
    """Return (and create) the cache folder of one pipeline or source.

    Parameters
    ----------
    name
        Sub-folder name, e.g. ``"fr"``, ``"be"`` or ``"gisco"``.

    Returns
    -------
    pathlib.Path
        The cache folder.
    """
    path = CACHE_ROOT / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    """Return (and create) the output folder.

    Returns
    -------
    pathlib.Path
        The folder the CSV and Parquet outputs are written to.
    """
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    return DATA_ROOT
