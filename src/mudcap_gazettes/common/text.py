"""Text folding and name keys used to compare place names across sources."""

import re
import unicodedata

# A movable article, written last in the French annexes ("Balme (La)") and first
# elsewhere ("La Balme"). Dropped from comparison keys only, never from output.
_ARTICLE_RE = re.compile(
    r"\((?:la|le|les|l['’])\)|^(?:la|le|les|l['’])\b", re.IGNORECASE
)
_SAINT_RE = re.compile(r"\bst\b")
_SAINTE_RE = re.compile(r"\bste\b")


def fold(text: str) -> str:
    """Lower-case a string and strip its accents.

    Parameters
    ----------
    text
        Any text.

    Returns
    -------
    str
        The folded text, e.g. ``"Éperlecques"`` -> ``"eperlecques"``. The
        ligatures œ and æ, which have no decomposition, become ``oe`` and ``ae``.
    """
    text = text.lower().replace("œ", "oe").replace("æ", "ae")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def fold_spaces(text: str) -> str:
    """Fold a string and collapse its whitespace, for heading matching.

    Parameters
    ----------
    text
        Any text.

    Returns
    -------
    str
        The folded text with single spaces and no outer whitespace.
    """
    return re.sub(r"\s+", " ", fold(text)).strip()


def name_key(name: str, *, expand_saints: bool = True) -> str:
    """Fold a place name into a key for exact comparison.

    The movable article is dropped, the ``St``/``Ste`` abbreviations of older
    texts are expanded, and every non-alphanumeric character is removed, so
    "St-Jean-d'Eyraud" and "Saint-Jean-d’Eyraud" give the same key.

    Parameters
    ----------
    name
        A place name as printed.
    expand_saints
        Expand ``St``/``Ste`` to ``saint``/``sainte``.

    Returns
    -------
    str
        The comparison key.
    """
    folded = _ARTICLE_RE.sub(" ", fold(name))
    if expand_saints:
        folded = _SAINTE_RE.sub("sainte", _SAINT_RE.sub("saint", folded))
    return re.sub(r"[^a-z0-9]+", "", folded)
