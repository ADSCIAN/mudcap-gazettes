"""Polite HTTP access: an honest client name, retries, pauses and a disk cache."""

import hashlib
import time
from pathlib import Path

import requests

from mudcap_gazettes import __version__

USER_AGENT = (
    f"mudcap-gazettes/{__version__} (+https://github.com/ADSCIAN/mudcap-gazettes)"
)

SESSION = requests.Session()
# Both gazettes are French-first; the Belgian site picks its language from this.
SESSION.headers.update(
    {"User-Agent": USER_AGENT, "Accept-Language": "fr-BE,fr;q=0.9,en;q=0.5"}
)


def get(
    url: str,
    *,
    tries: int = 5,
    timeout: int = 120,
    encoding: str | None = None,
    raise_for_status: bool = True,
) -> requests.Response:
    """GET a URL, retrying with a growing pause on network errors.

    Parameters
    ----------
    url
        The URL to fetch.
    tries
        Number of attempts before giving up.
    timeout
        Per-attempt timeout in seconds.
    encoding
        Force the text encoding of the response (the Belgian gazette serves
        Latin-1 without saying so).
    raise_for_status
        Raise on HTTP error codes. The Belgian gazette serves document pages
        with a 404 status even when they carry the full text, so its callers
        turn this off.

    Returns
    -------
    requests.Response
        The response of the first successful attempt.

    Raises
    ------
    RuntimeError
        When every attempt failed with a network error.
    """
    last_error: Exception | None = None
    for attempt in range(tries):
        try:
            response = SESSION.get(url, timeout=timeout)
        except requests.RequestException as error:
            last_error = error
            time.sleep(4 * (attempt + 1))
            continue
        if encoding:
            response.encoding = encoding
        if raise_for_status:
            response.raise_for_status()
        return response
    raise RuntimeError(f"giving up on {url}") from last_error


def download(
    url: str, path: Path, *, refresh: bool = False, timeout: int = 600
) -> Path:
    """Download a file once and reuse the cached copy afterwards.

    Parameters
    ----------
    url
        The source URL.
    path
        Where to cache the payload.
    refresh
        Download again even when a cached copy exists.
    timeout
        Per-attempt timeout in seconds.

    Returns
    -------
    pathlib.Path
        The path of the cached file.
    """
    if path.exists() and not refresh:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    # Streamed to disk: the Journal officiel dump alone is over 1.5 GB.
    with SESSION.get(url, timeout=timeout, stream=True) as response:
        response.raise_for_status()
        with partial.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1 << 20):
                handle.write(chunk)
    partial.replace(path)
    return path


def cached_text(
    url: str, cache: Path, *, pause: float = 1.0, encoding: str | None = None
) -> str:
    """Fetch a page as text, reusing a copy cached under its URL hash.

    Parameters
    ----------
    url
        The page URL.
    cache
        The cache folder.
    pause
        Seconds to wait after a real request, to spare the server.
    encoding
        Forced text encoding, as in :func:`get`.

    Returns
    -------
    str
        The page text.
    """
    path = cache / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if path.exists():
        return path.read_text(encoding="utf-8")
    text = get(url, encoding=encoding, raise_for_status=False).text
    cache.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    time.sleep(pause)
    return text
