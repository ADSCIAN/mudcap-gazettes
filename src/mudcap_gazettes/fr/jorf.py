"""Extract the CatNat arrêtés from the DILA Journal Officiel open-data dump.

The dump (``Freemium_jorf_global_*.tar.gz``, ~1.6 GB, no authentication) holds
the whole JORF as small XML files in four trees that must be joined to
reconstruct one act:

- ``texte/version/**/JORFTEXT<cid>.xml`` - metadata, title, visas, signataires
- ``texte/struct/**/JORFTEXT<cid>.xml``  - the ordered articles *and sections*
- ``section_ta/**/JORFSCTA<id>.xml``     - a section (e.g. "Annexe") and its
                                           own ordered articles / sub-sections
- ``article/**/JORFARTI<id>.xml``        - each article's body, tables and all

The commune lists are the crux: they are not numbered articles but sit in
``Annexe`` *sections*, so an act that ignores the section tree loses every
commune. Article 5 boilerplate references "l'annexe I"; the annexe itself is a
section whose article holds the table.

A single streaming pass cannot assemble an act, because the trees are emitted in
``section_ta, struct, version, article`` order and a match is only known once
the version file is read. So the archive is streamed pass by pass, each filtering
tar members by filename so that only the ~800 matching texts and their parts are
ever parsed:

1. version    -> which CIDs are CatNat arrêtés, plus their metadata
2. struct     -> the articles and sections each matched CID is built from
3. section_ta -> resolve each section to its articles (repeated for nesting)
4. article    -> the bodies of exactly those article ids

The result is one JSON per act under ``.cache/acts/<NOR>.json``.

Run it through the command line: ``mudcap-gazettes fr jorf`` (full build from
the bulk dump), ``mudcap-gazettes fr jorf --dry-run`` (pass 1 only) and
``mudcap-gazettes fr update`` (fold in the DILA daily archives).
"""

import json
import re
import sys
import tarfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from mudcap_gazettes.common import http
from mudcap_gazettes.common.paths import CACHE_ROOT

# One assembled act, or a section: a heterogeneous, JSON-shaped record (strings,
# lists, nested records) that is also mutated as it is built, so an explicit Any
# is the honest value type.
Record = dict[str, Any]
# One (kind, id, titre) child of a struct or section, in document order.
Item = tuple[str, str, str]

CACHE_DIR = CACHE_ROOT / "fr"
ARCHIVE_GLOB = "Freemium_jorf_global_*.tar.gz"
ACTS_DIR = CACHE_DIR / "acts"

# Incremental updates from the DILA daily archives (same host as the bulk dump,
# no auth, no Cloudflare). A manifest records which dailies have been folded in,
# so an update is resumable and never reprocesses one.
DILA_INDEX = "https://echanges.dila.gouv.fr/OPENDATA/JORF/"
DAILY_RE = re.compile(r"JORF_\d{8}-\d{6}\.tar\.gz")
DAILIES_DIR = CACHE_DIR / "dailies"
MANIFEST_PATH = CACHE_DIR / "processed_dailies.json"
# DILA regenerates the bulk Freemium dump a few times a year and keeps only a
# rolling window of dailies on its index, so an update always starts from the
# latest dump and folds in the dailies published since its date.
DUMP_RE = re.compile(r"Freemium_jorf_global_(\d{8})-\d{6}\.tar\.gz")

# The act must recognise (modern wording) or constate (pre-2000 wording) a state
# of natural catastrophe. Matched against TITREFULL, accents folded away first.
TITLE_RE = re.compile(
    r"(?:constatation|reconnaissance)\b.{0,60}?catastrophe naturelle", re.IGNORECASE
)
# A cheap byte prefilter so the strict regex and the XML parse only run on the
# handful of texts that could possibly match.
PREFILTER = b"catastrophe naturelle"

# CatNat acts are interministerial arrêtés; a decree would be a surprise worth
# seeing, so both are accepted and the breakdown is reported.
KEPT_NATURES = {"ARRETE", "DECRET"}

VERSION_MARK = "/texte/version/"
STRUCT_MARK = "/texte/struct/"
SECTION_MARK = "/section_ta/"
ARTICLE_MARK = "/article/"


def fold(text: str) -> str:
    """Lower-case and strip accents, for accent-insensitive title matching."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _text(element: ET.Element | None) -> str:
    """Return the stripped text of an element, or ``""`` when it is absent."""
    return (element.text or "").strip() if element is not None else ""


def _inner_xml(element: ET.Element | None) -> str:
    """Serialise the children of an element to a string, keeping HTML tags.

    The article and visa bodies are HTML (``<br/>``, ``<table>`` ...) wrapped in
    a ``<CONTENU>`` element. Downstream parsing needs that markup - the modern
    commune annexes are real tables - so it is preserved verbatim rather than
    flattened to text here.
    """
    if element is None:
        return ""
    parts = [element.text or ""]
    for child in element:
        parts.append(ET.tostring(child, encoding="unicode"))
    return "".join(parts).strip()


def parse_version(data: bytes) -> Record | None:
    """Parse a ``texte/version`` file, returning a record or ``None``.

    ``None`` means the text is not a CatNat arrêté (wrong nature or title), which
    is the common case and is skipped silently.

    Parameters
    ----------
    data
        The raw bytes of the version XML file.

    Returns
    -------
    dict or None
        ``cid``, ``nor``, ``nature``, ``titre_full``, ``date_texte``,
        ``date_publi``, ``origine_publi``, ``page_deb_publi``, ``visas`` and
        ``signataires``; or ``None`` if the text is not kept.
    """
    root = ET.fromstring(data)
    nature = _text(root.find(".//META_COMMUN/NATURE"))
    if nature not in KEPT_NATURES:
        return None
    titre_full = _text(root.find(".//META_TEXTE_VERSION/TITREFULL"))
    if not TITLE_RE.search(fold(titre_full)):
        return None
    chronicle = root.find(".//META_TEXTE_CHRONICLE")
    if chronicle is None:
        return None
    return {
        "cid": _text(chronicle.find("CID")),
        "nor": _text(chronicle.find("NOR")),
        "nature": nature,
        "titre_full": titre_full,
        "date_texte": _text(chronicle.find("DATE_TEXTE")),
        "date_publi": _text(chronicle.find("DATE_PUBLI")),
        "origine_publi": _text(chronicle.find("ORIGINE_PUBLI")),
        "page_deb_publi": _text(chronicle.find("PAGE_DEB_PUBLI")),
        "visas": _inner_xml(root.find(".//VISAS/CONTENU")),
        "signataires": _inner_xml(root.find(".//SIGNATAIRES/CONTENU")),
    }


def _ordered_items(container: ET.Element | None) -> list[Item]:
    """Return the ordered ``(kind, id, titre)`` children of a structure node.

    ``kind`` is ``"art"`` for a ``LIEN_ART`` and ``"sct"`` for a
    ``LIEN_SECTION_TA``; ``titre`` is the section label ("Annexe") for a section
    and ``""`` for an article. Document order is preserved, which is the order
    the act reads in and which puts the annexes after the enacting articles.
    """
    if container is None:
        return []
    items: list[Item] = []
    for child in container:
        ident = child.attrib.get("id", "")
        if child.tag == "LIEN_ART" and ident.startswith("JORFARTI"):
            items.append(("art", ident, ""))
        elif child.tag == "LIEN_SECTION_TA" and ident.startswith("JORFSCTA"):
            items.append(("sct", ident, (child.text or "").strip()))
    return items


def parse_struct(data: bytes) -> list[Item]:
    """Return the ordered articles and sections of a ``texte/struct`` file."""
    return _ordered_items(ET.fromstring(data).find(".//STRUCT"))


def parse_section(data: bytes) -> Record:
    """Parse a ``section_ta`` file into its title and ordered children.

    Returns
    -------
    dict
        ``titre`` (the section heading, e.g. "Annexe") and ``items``, the same
        ``(kind, id, titre)`` list as :func:`parse_struct` - a section can hold
        both articles and further sub-sections.
    """
    root = ET.fromstring(data)
    return {
        "titre": _text(root.find(".//TITRE_TA")),
        "items": _ordered_items(root.find(".//STRUCTURE_TA")),
    }


def parse_article(data: bytes) -> dict[str, str]:
    """Return ``{"num", "html"}`` for one ``article`` file.

    ``num`` is the article number ("1", "2", "Annexe" ...) or ``""``; ``html``
    is the body markup, tables and all.
    """
    root = ET.fromstring(data)
    return {
        "num": _text(root.find(".//META_ARTICLE/NUM")),
        "html": _inner_xml(root.find(".//BLOC_TEXTUEL/CONTENU")),
    }


def _stem(name: str) -> str:
    """Return the bare id of a tar member path, e.g. ``JORFTEXT000...``."""
    return name.rsplit("/", 1)[-1].removesuffix(".xml")


def find_acts(archive: Path) -> dict[str, Record]:
    """Pass 1: stream the archive and match the CatNat version files.

    Parameters
    ----------
    archive
        Path to the JORF ``tar.gz``.

    Returns
    -------
    dict
        ``cid -> version record`` for every matched act.
    """
    matched: dict[str, Record] = {}
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            if VERSION_MARK not in member.name or not member.name.endswith(".xml"):
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            data = handle.read()
            if PREFILTER not in data.lower():
                continue
            record = parse_version(data)
            if record and record["cid"]:
                matched[record["cid"]] = record
    return matched


def find_structs(archive: Path, cids: set[str]) -> dict[str, list[Item]]:
    """Pass 2: collect the ordered articles and sections of each matched CID."""
    structs: dict[str, list[Item]] = {}
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            if STRUCT_MARK not in member.name or _stem(member.name) not in cids:
                continue
            handle = tar.extractfile(member)
            if handle is not None:
                structs[_stem(member.name)] = parse_struct(handle.read())
    return structs


def find_sections(archive: Path, sctids: set[str]) -> dict[str, Record]:
    """Pass 3: resolve a set of section ids to their titles and children.

    One tar pass resolves one level of nesting. Sections may contain
    sub-sections, so the caller repeats this until the section set is closed;
    in the CatNat corpus that is a single level (an "Annexe" holding one table).
    """
    sections: dict[str, Record] = {}
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            if SECTION_MARK not in member.name or _stem(member.name) not in sctids:
                continue
            handle = tar.extractfile(member)
            if handle is not None:
                sections[_stem(member.name)] = parse_section(handle.read())
    return sections


def resolve_sections(archive: Path, sctids: set[str]) -> dict[str, Record]:
    """Resolve every section reachable from ``sctids``, following nesting."""
    resolved: dict[str, Record] = {}
    pending = set(sctids)
    while pending:
        found = find_sections(archive, pending)
        resolved.update(found)
        children = {
            ident
            for section in found.values()
            for kind, ident, _ in section["items"]
            if kind == "sct"
        }
        pending = children - resolved.keys()
    return resolved


def flatten(
    items: list[Item],
    sections: dict[str, Record],
    section_title: str = "",
) -> list[tuple[str, str]]:
    """Walk a struct/section tree into an ordered ``(article_id, section)`` list.

    Articles keep the title of the innermost section that contains them, so an
    annexe table can later be told apart from an enacting article by whether its
    ``section`` is non-empty. Order follows the document.
    """
    flat: list[tuple[str, str]] = []
    for kind, ident, titre in items:
        if kind == "art":
            flat.append((ident, section_title))
        elif ident in sections:
            child = sections[ident]
            label = child["titre"] or titre or section_title
            flat.extend(flatten(child["items"], sections, label))
    return flat


def find_articles(archive: Path, artids: set[str]) -> dict[str, dict[str, str]]:
    """Pass 4: collect the bodies of exactly the needed article ids."""
    articles: dict[str, dict[str, str]] = {}
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            if ARTICLE_MARK not in member.name or _stem(member.name) not in artids:
                continue
            handle = tar.extractfile(member)
            if handle is not None:
                articles[_stem(member.name)] = parse_article(handle.read())
    return articles


def assemble(archive: Path, verbose: bool = False) -> dict[str, Record]:
    """Assemble every matched CatNat act in one archive, keyed by NOR (or CID).

    Runs the four filename-filtered passes and attaches each act's ordered
    articles. Nothing is written; :func:`write_acts` persists the result. The
    same routine serves the one-off full build and the incremental update, so a
    daily archive is processed exactly as the bulk dump is.

    Parameters
    ----------
    archive
        Path to a JORF ``tar.gz`` (the Freemium dump or a daily).
    verbose
        Print per-pass progress (used by the full build, silent on updates).

    Returns
    -------
    dict
        ``name -> record`` where ``name`` is the act's NOR, or its CID when it
        carries no NOR, so an act is never dropped for want of a filename.
    """

    def log(message: str) -> None:
        if verbose:
            print(message, file=sys.stderr)

    log("pass 1/4: scanning version files for CatNat titles ...")
    acts = find_acts(archive)
    log(f"  {len(acts)} act(s) matched")
    if not acts:
        return {}

    log("pass 2/4: reading article structure ...")
    structs = find_structs(archive, set(acts))
    section_ids = {
        ident for items in structs.values() for kind, ident, _ in items if kind == "sct"
    }

    log(f"pass 3/4: resolving {len(section_ids)} annexe section(s) ...")
    sections = resolve_sections(archive, section_ids)

    layout = {cid: flatten(items, sections) for cid, items in structs.items()}
    needed = {artid for flat in layout.values() for artid, _ in flat}
    log(f"  {len(needed)} article(s) referenced")

    log("pass 4/4: reading article bodies ...")
    articles = find_articles(archive, needed)

    assembled: dict[str, Record] = {}
    for cid, record in acts.items():
        record["articles"] = [
            {"id": artid, "section": section, **articles[artid]}
            for artid, section in layout.get(cid, [])
            if artid in articles
        ]
        assembled[record["nor"] or cid] = record
    return assembled


def write_acts(assembled: dict[str, Record]) -> int:
    """Write each assembled act to ``.cache/acts/<name>.json`` (newer overwrites)."""
    ACTS_DIR.mkdir(parents=True, exist_ok=True)
    for name, record in assembled.items():
        (ACTS_DIR / f"{name}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return len(assembled)


def build(archive: Path) -> int:
    """Assemble every matched act in ``archive`` into ``.cache/acts/<NOR>.json``."""
    return write_acts(assemble(archive, verbose=True))


def latest_dump(download: bool = True) -> Path:
    """Return the latest bulk dump, downloading it when it is not cached.

    Parameters
    ----------
    download
        Download the latest dump listed on the DILA index; otherwise return the
        newest dump already in the cache.

    Returns
    -------
    pathlib.Path
        The cached ``Freemium_jorf_global_*.tar.gz``.

    Raises
    ------
    RuntimeError
        When no dump is listed (or cached, without ``download``).
    """
    if download:
        index = http.get(DILA_INDEX, timeout=120).text
        listed = sorted(m.group(0) for m in DUMP_RE.finditer(index))
        if not listed:
            raise RuntimeError(f"no bulk dump listed on {DILA_INDEX}")
        name = listed[-1]
        return http.download(DILA_INDEX + name, CACHE_DIR / name, timeout=3600)
    cached = sorted(CACHE_DIR.glob(ARCHIVE_GLOB))
    if not cached:
        raise RuntimeError(
            f"no bulk dump in {CACHE_DIR}; run `mudcap-gazettes fr dump`"
        )
    return cached[-1]


def dump_date(archive: Path) -> str:
    """Return the ``YYYYMMDD`` date of a bulk dump, from its file name.

    Parameters
    ----------
    archive
        A ``Freemium_jorf_global_YYYYMMDD-HHMMSS.tar.gz`` path.

    Returns
    -------
    str
        The dump date.
    """
    match = DUMP_RE.fullmatch(archive.name)
    if match is None:
        raise ValueError(f"not a bulk dump name: {archive.name}")
    return match.group(1)


def list_dailies() -> list[str]:
    """Return every daily archive filename on the DILA index, oldest first."""
    response = http.get(DILA_INDEX, timeout=120)
    return sorted(set(DAILY_RE.findall(response.text)))


def load_manifest() -> set[str]:
    """Return the set of daily archives already folded into the cache."""
    if MANIFEST_PATH.exists():
        return set(json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    return set()


def save_manifest(processed: set[str]) -> None:
    """Persist the set of processed daily archives."""
    MANIFEST_PATH.write_text(json.dumps(sorted(processed), indent=0), encoding="utf-8")


def download_daily(name: str) -> Path:
    """Download one daily archive to the cache and return its path."""
    DAILIES_DIR.mkdir(parents=True, exist_ok=True)
    path = DAILIES_DIR / name
    return http.download(DILA_INDEX + name, path, timeout=300)


def update(since: str | None = None, keep: bool = False) -> None:
    """Fold every not-yet-processed DILA daily since ``since`` into the cache.

    Each new daily is downloaded, scanned for CatNat acts, and its matches merged
    into ``.cache/acts`` (a later daily's version of an act wins, which is the
    DILA convention). The manifest is written after every daily, so an
    interrupted run resumes where it stopped and no daily is fetched twice.

    Parameters
    ----------
    since
        Earliest daily to consider, as ``YYYYMMDD``; defaults to the date of
        the latest cached bulk dump.
    keep
        Keep the downloaded daily archives instead of deleting them once folded
        in (they are only intermediate, so they are removed by default).
    """
    since = since or dump_date(latest_dump(download=False))
    processed = load_manifest()
    cutoff = f"JORF_{since}"
    todo = [name for name in list_dailies() if name >= cutoff and name not in processed]
    print(f"{len(todo)} new daily archive(s) to process since {since}", file=sys.stderr)

    total_new = 0
    for index, name in enumerate(todo, start=1):
        try:
            path = download_daily(name)
        except (RuntimeError, OSError) as error:
            print(
                f"  [{index}/{len(todo)}] {name}: download failed ({error}), "
                f"will retry next run",
                file=sys.stderr,
            )
            continue
        assembled = assemble(path)
        if assembled:
            written = write_acts(assembled)
            total_new += written
            print(
                f"  [{index}/{len(todo)}] {name}: +{written} act(s) "
                f"[{', '.join(sorted(assembled))}]",
                file=sys.stderr,
            )
        if not keep:
            path.unlink(missing_ok=True)
        processed.add(name)
        save_manifest(processed)
    held = len(list(ACTS_DIR.glob("*.json")))
    print(
        f"folded {total_new} act version(s) from {len(todo)} daily archive(s); "
        f"cache now holds {held} act(s)",
        file=sys.stderr,
    )


def dry_run(archive: Path) -> None:
    """Report how many acts pass 1 matches, without building anything.

    This is the critical coverage check: the count should land near the 797
    arrêtés GASPAR knows, and a large shortfall points at the title regex or at
    the dump not reaching as far back as expected.
    """
    acts = find_acts(archive)
    by_nature: dict[str, int] = {}
    by_decade: dict[str, int] = {}
    no_nor = 0
    for record in acts.values():
        by_nature[record["nature"]] = by_nature.get(record["nature"], 0) + 1
        decade = (record["date_texte"][:3] or "????") + "0s"
        by_decade[decade] = by_decade.get(decade, 0) + 1
        no_nor += not record["nor"]
    print(f"{len(acts)} CatNat act(s) matched", file=sys.stderr)
    print(f"  by nature: {by_nature}", file=sys.stderr)
    print(f"  by decade: {dict(sorted(by_decade.items()))}", file=sys.stderr)
    print(f"  without a NOR: {no_nor}", file=sys.stderr)


def run(archive: Path | None = None, dry: bool = False) -> None:
    """Build the act cache from a JORF archive, or only count its matches.

    Parameters
    ----------
    archive
        The JORF ``tar.gz``; defaults to the bulk dump in the cache.
    dry
        Run pass 1 only and report the count (see :func:`dry_run`).

    Raises
    ------
    SystemExit
        When the archive does not exist.
    """
    archive = archive or latest_dump(download=False)
    if not archive.exists():
        raise SystemExit(
            f"archive not found: {archive}\nrun `mudcap-gazettes fr dump` first"
        )
    if dry:
        dry_run(archive)
    else:
        written = build(archive)
        print(f"wrote {written} act(s) -> {ACTS_DIR}", file=sys.stderr)
