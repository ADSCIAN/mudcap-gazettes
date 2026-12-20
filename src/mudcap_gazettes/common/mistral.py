"""Access to the Mistral API, used only by the optional Belgian fallbacks.

The key is read from ``MISTRAL_API_KEY``, or from a ``.env`` file in the working
directory. The client library is an optional extra (``pip install
mudcap-gazettes[llm]``); without it, or without a key, the callers skip their
fallback and flag the affected records instead of failing.
"""

import os
import sys
from pathlib import Path
from typing import Any


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load ``KEY=VALUE`` lines from a ``.env`` file into the environment.

    The file wins over an already exported variable of the same name: a stale
    key left in the shell would otherwise silently shadow the one in ``.env``.

    Parameters
    ----------
    path
        The file to read; nothing happens when it does not exist.
    """
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ[key.strip()] = value.strip().strip("\"'")


def client() -> Any | None:
    """Return a Mistral client, or ``None`` when no key or library is available.

    Returns
    -------
    mistralai.client.Mistral or None
        A client ready for ``ocr.process`` and ``chat.parse`` calls.
    """
    load_dotenv()
    api_key = os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        return None
    try:
        from mistralai.client import Mistral
    except ImportError:
        print(
            "MISTRAL_API_KEY is set but mistralai>=3 is not installed "
            "(install the 'llm' extra); OCR and the scope fallback are skipped",
            file=sys.stderr,
        )
        return None
    return Mistral(api_key=api_key)
