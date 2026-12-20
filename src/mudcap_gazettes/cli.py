"""Command line: ``mudcap-gazettes <country> <step>``.

French pipeline::

    mudcap-gazettes fr gaspar [--refresh]          # GASPAR register -> cache
    mudcap-gazettes fr dump                        # latest JORF bulk dump
    mudcap-gazettes fr jorf [--archive PATH] [--dry-run]
    mudcap-gazettes fr update [--since YYYYMMDD] [--keep]
    mudcap-gazettes fr build                       # -> data/fr/*.csv

Belgian pipeline::

    mudcap-gazettes be scrape [--no-text] [--no-ocr] [--no-llm]
    mudcap-gazettes be build                       # -> data/be/*.csv

Shared::

    mudcap-gazettes gisco [--refresh]              # LAU/NUTS reference tables
    mudcap-gazettes combine                        # -> data/combined/*.csv
    mudcap-gazettes export [--out DIR] [--no-zip]  # -> data/release/ (Zenodo)
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from mudcap_gazettes import __version__


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns
    -------
    argparse.ArgumentParser
        The parser with one sub-command per pipeline step.
    """
    parser = argparse.ArgumentParser(
        prog="mudcap-gazettes",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=__version__)
    countries = parser.add_subparsers(dest="group", required=True)

    fr = countries.add_parser("fr", help="French CatNat decrees")
    fr_steps = fr.add_subparsers(dest="step", required=True)
    gaspar = fr_steps.add_parser("gaspar", help="download and cache GASPAR")
    gaspar.add_argument("--refresh", action="store_true")
    fr_steps.add_parser("dump", help="download the latest JORF bulk dump")
    jorf = fr_steps.add_parser("jorf", help="extract decrees from the JORF dump")
    jorf.add_argument("--archive", type=Path, default=None)
    jorf.add_argument("--dry-run", action="store_true")
    update = fr_steps.add_parser("update", help="fold in the DILA daily archives")
    update.add_argument("--since", default=None, help="earliest daily, YYYYMMDD")
    update.add_argument("--keep", action="store_true", help="keep the dailies")
    fr_steps.add_parser("build", help="write the French tables")

    be = countries.add_parser("be", help="Belgian calamity acts")
    be_steps = be.add_subparsers(dest="step", required=True)
    scrape = be_steps.add_parser("scrape", help="search, fetch and parse the acts")
    scrape.add_argument("--no-text", action="store_true", help="skip act pages")
    scrape.add_argument("--no-ocr", action="store_true", help="skip OCR of scans")
    scrape.add_argument("--no-llm", action="store_true", help="skip scope fallback")
    be_steps.add_parser("build", help="write the Belgian tables")

    gisco = countries.add_parser("gisco", help="LAU/NUTS reference tables")
    gisco.add_argument("--refresh", action="store_true")
    countries.add_parser("combine", help="merge both countries' tables")
    export = countries.add_parser("export", help="assemble the data release")
    export.add_argument("--out", type=Path, help="parent folder (default data/release)")
    export.add_argument("--no-zip", action="store_true", help="skip the zip archive")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run one pipeline step.

    Parameters
    ----------
    argv
        Arguments, defaulting to ``sys.argv[1:]``.
    """
    args = _parser().parse_args(argv)
    if args.group == "fr":
        _run_fr(args)
    elif args.group == "be":
        _run_be(args)
    elif args.group == "gisco":
        from mudcap_gazettes.common import gisco

        gisco.run(refresh=args.refresh)
    elif args.group == "combine":
        from mudcap_gazettes import combine

        combine.run()
    elif args.group == "export":
        from mudcap_gazettes import export

        export.run(out=args.out, archive=not args.no_zip)


def _run_fr(args: argparse.Namespace) -> None:
    """Dispatch a French step.

    Parameters
    ----------
    args
        Parsed arguments.
    """
    from mudcap_gazettes.fr import build, gaspar, jorf

    if args.step == "gaspar":
        gaspar.run(refresh=args.refresh)
    elif args.step == "dump":
        print(jorf.latest_dump(download=True))
    elif args.step == "jorf":
        jorf.run(archive=args.archive, dry=args.dry_run)
    elif args.step == "update":
        jorf.update(since=args.since, keep=args.keep)
    elif args.step == "build":
        build.run()


def _run_be(args: argparse.Namespace) -> None:
    """Dispatch a Belgian step.

    Parameters
    ----------
    args
        Parsed arguments.
    """
    from mudcap_gazettes.be import build, scrape

    if args.step == "scrape":
        scrape.run(text=not args.no_text, ocr=not args.no_ocr, llm=not args.no_llm)
    elif args.step == "build":
        build.run()


if __name__ == "__main__":
    main()
