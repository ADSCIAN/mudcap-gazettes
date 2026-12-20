"""The combined schema, built end to end from one tiny table per country."""

from pathlib import Path

import pandas as pd
import pytest

from mudcap_gazettes import combine


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


@pytest.fixture
def tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    date = {"event_start_date": "2021-07-14", "event_end_date": "2021-07-16"}
    _write(
        tmp_path / "fr" / combine.FR_ACT_CSV,
        [
            {
                "nor": "INTE2100001A",
                "authority": "Ministère de l'Intérieur",
                "title": "Arrêté portant reconnaissance de l'état de catastrophe naturelle",
                "link": "https://www.legifrance.gouv.fr/jorf/id/X",
                "act_category": "recognition",
                "hazard_terms": "Inondations et coulées de boue",
                "hazard_type": "Flood",
                **date,
                "event_date_precision": "day",
                "signature_date": "2021-08-01",
                "publication_date": "2021-08-05",
                "text_source": "annex-table",
                "n_communes": "1",
                "n_communes_refused": "1",
            }
        ],
    )
    commune = {
        "nor": "INTE2100001A",
        "hazard_code": "ICB",
        "hazard_type": "Flood",
        "phenomene": "Inondations et coulées de boue",
        "event_start": "2021-07-14",
        "event_end": "2021-07-16",
        "event_date_precision": "day",
        "nuts3": "FRE11",
        "nuts2": "FRE1",
        "nuts1": "FRE",
        "gisco_match": "insee",
    }
    _write(
        tmp_path / "fr" / combine.FR_COMMUNE_CSV,
        [
            {
                **commune,
                "commune": "Lille",
                "status": "recognised",
                "lau_id": "FR_59350",
                "lau_name": "Lille",
                "motivation": "",
            },
            {
                **commune,
                "commune": "Roubaix",
                "status": "refused",
                "lau_id": "FR_59512",
                "lau_name": "Roubaix",
                "motivation": "Pluie modérée",
            },
        ],
    )
    _write(
        tmp_path / "be" / combine.BE_ACT_CSV,
        [
            {
                "numac": "2021000001",
                "author": "Service public de Wallonie",
                "title": "Arrêté reconnaissant comme calamité naturelle publique les inondations",
                "link": "https://www.ejustice.just.fgov.be/eli/X",
                "act_category": "recognition",
                "calamity_type": "calamité naturelle publique",
                "hazard_terms": "inondations",
                "hazard_type": "Flood",
                **date,
                "event_date_precision": "day",
                "promulgation_date": "2021-07-22",
                "publication_date": "2021-07-23",
                "location_scope": "enumerated",
                "text_source": "html",
            }
        ],
    )
    _write(
        tmp_path / "be" / combine.LAU_CSV_NAME,
        [
            {
                "numac": "2021000001",
                "status": "recognised",
                "place": "Pepinster",
                "match_method": "municipality",
                "lau_id": "BE_63058",
                "lau_name": "Pepinster",
                "nuts3": "BE335",
                "nuts2": "BE33",
                "nuts1": "BE3",
            },
            {
                "numac": "2021000001",
                "status": "recognised",
                "place": "la Région wallonne",
                "match_method": "region",
                "lau_id": "",
                "lau_name": "",
                "nuts3": "",
                "nuts2": "",
                "nuts1": "BE3",
            },
        ],
    )
    reference = {
        "FR": pd.DataFrame(
            {
                "nuts3": ["FRE11"],
                "nuts3_name": ["Nord"],
                "nuts2": ["FRE1"],
                "nuts2_name": ["Nord-Pas de Calais"],
                "nuts1": ["FRE"],
                "nuts1_name": ["Hauts-de-France"],
            }
        ),
        "BE": pd.DataFrame(
            {
                "nuts3": ["BE335"],
                "nuts3_name": ["Arr. Verviers"],
                "nuts2": ["BE33"],
                "nuts2_name": ["Prov. Liège"],
                "nuts1": ["BE3"],
                "nuts1_name": ["Région wallonne"],
            }
        ),
    }
    monkeypatch.setattr(combine, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(combine.gisco, "load", lambda country: reference[country])
    return tmp_path


def test_combined_schema(tables: Path) -> None:
    acts, places = combine.run()
    assert list(acts.columns) == combine.ACT_COLUMNS
    assert list(places.columns) == combine.PLACE_COLUMNS
    assert set(acts["country"]) == {"FR", "BE"}
    for name in ("acts", "act_municipalities"):
        assert (tables / "combined" / f"{name}.csv").exists()
        assert (tables / "combined" / f"{name}.parquet").exists()


def test_combined_counts_and_names(tables: Path) -> None:
    acts, places = combine.run()
    fr = acts.set_index("act_id").loc["INTE2100001A"]
    assert (fr["n_lau_recognised"], fr["n_lau_refused"]) == (1, 1)
    assert fr["regime"] == "catastrophe naturelle"
    be = acts.set_index("act_id").loc["2021000001"]
    # The region row has no LAU, so only Pepinster is counted.
    assert be["n_lau_recognised"] == 1
    assert be["signature_date"] == "2021-07-22"
    roubaix = places.set_index("place").loc["Roubaix"]
    assert (roubaix["status"], roubaix["motivation"]) == ("refused", "Pluie modérée")
    assert places.set_index("place").loc["Pepinster", "nuts2_name"] == "Prov. Liège"
    # Belgian acts carry their hazard and dates down to every place.
    assert places.set_index("place").loc["Pepinster", "hazard_type"] == "Flood"
    assert set(places["event_start"]) == {"2021-07-14"}


def test_export_release(tables: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mudcap_gazettes import export

    monkeypatch.setattr(export, "data_dir", lambda: tables)
    combine.run()
    # The fixture country tables need a text column, as the real ones have.
    for path, text in (
        (tables / "fr" / combine.FR_ACT_CSV, "Article 1er. ..."),
        (tables / "be" / combine.BE_ACT_CSV, ""),
    ):
        pd.read_csv(path, dtype=str).assign(text=text, text_source="html").to_csv(
            path, index=False
        )
    release = export.run()
    assert (release / "README.md").read_text(encoding="utf-8").count("$") == 0
    corpus = pd.read_parquet(release / "corpus" / "act_texts.parquet")
    assert list(corpus["act_id"]) == [
        "INTE2100001A"
    ]  # the empty Belgian text is left out
    france = pd.read_csv(release / "france" / combine.FR_ACT_CSV)
    assert "text" not in france.columns
    sums = (release / "SHA256SUMS.txt").read_text(encoding="utf-8")
    assert "corpus/act_texts.jsonl.gz" in sums
    assert (release.parent / f"{release.name}.zip").exists()
    # Plain LF everywhere, so checksums match whichever OS built the release.
    for path in release.rglob("*"):
        if path.suffix in {".csv", ".md", ".txt"}:
            assert b"\r\n" not in path.read_bytes(), path.name
