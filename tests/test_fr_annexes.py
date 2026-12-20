"""French annex parsing, on small constructed decrees in the gazette's layouts."""

from typing import Any

from mudcap_gazettes.fr import build


def _act(annex: str, article: str = "Le présent arrêté sera publié.") -> dict[str, Any]:
    html = "<br/>".join(annex.strip().splitlines())
    return {
        "visas": "",
        "signataires": "",
        "articles": [
            {"num": "1", "section": "", "html": article},
            {"num": "", "section": "Annexe", "html": html},
        ],
    }


def test_prose_annex_with_split_headings_and_wrapped_hazard() -> None:
    act = _act(
        """
        ANNEXE I
        Communes reconnues en état de catastrophe naturelle
        DÉPARTEMENT DE L'ALLIER
        Mouvements de terrain différentiels consécutifs à la sécheresse
        et à la réhydratation des sols de janvier à décembre 2004
        Communes d'Abrest, Bayet (1) et Saint-Pourçain-sur-Sioule.
        ANNEXE II
        Communes non reconnues en état de catastrophe naturelle
        DÉPARTEMENT DE L'ALLIER
        Inondations et coulées de boue du 5 au 6 novembre 2000
        Commune du Vernet (Le).
        """
    )
    rows = build.parse_annexe_prose(act)
    assert [(r["status"], r["commune"]) for r in rows] == [
        ("recognised", "Abrest"),
        ("recognised", "Bayet"),
        ("recognised", "Saint-Pourçain-sur-Sioule"),
        ("refused", "Vernet (Le)"),
    ]
    assert rows[0]["departement"] == "Allier"
    assert rows[0]["phenomene"].endswith("de janvier à décembre 2004")

    shaped = build._annexe_commune_row("NOR", rows[0])
    assert shaped["hazard_code"] == "SEC"
    assert (shaped["event_start"], shaped["event_end"]) == ("2004-01-01", "2004-12-31")
    assert shaped["event_date_precision"] == "period"
    refused = build._annexe_commune_row("NOR", rows[3])
    assert (refused["hazard_code"], refused["hazard_type"]) == ("ICB", "Flood")
    assert refused["event_start"] == "2000-11-05"


def test_hazard_carried_by_status_heading() -> None:
    act = _act(
        """
        A N N E X E
        Communes non reconnues en état de catastrophe naturelle au titre des mouvements de terrains différentiels consécutifs à la sécheresse
        DÉPARTEMENT DE L'AISNE
        Communes de Danizy, Fresnes.
        """
    )
    rows = build.parse_annexe_prose(act)
    assert {r["status"] for r in rows} == {"refused"}
    assert rows[0]["phenomene"].startswith("mouvements de terrains")
    assert build.hazard_code_from_phenomene(rows[0]["phenomene"]) == "SEC"


def test_bare_list_after_hazard_line() -> None:
    act = _act(
        """
        ANNEXE I
        COMMUNES RECONNUES EN ÉTAT DE CATASTROPHE NATURELLE
        DÉPARTEMENT DES LANDES
        Inondations et coulées de boue du 9 décembre 2021 au 12 décembre 2021
        Cauneille (4), Hastingues, Peyrehorade.
        """
    )
    names = [r["commune"] for r in build.parse_annexe_prose(act)]
    assert names == ["Cauneille", "Hastingues", "Peyrehorade"]


def test_amending_article_prose_is_not_a_list() -> None:
    article = (
        "Art. 1er. - Les dispositions de l'annexe, en ce qui concerne la commune "
        "de Trévières, inondations et coulées de boue, sont remplacées par les "
        "dispositions prévues à l'annexe suivante."
    )
    act = _act(
        """
        A N N E X E
        DÉPARTEMENT DU CALVADOS
        Inondations et coulées de boue du 5 janvier 2001
        Communes de Gornac et d'Arbis.
        """,
        article=article,
    )
    names = [r["commune"] for r in build.parse_annexe_prose(act)]
    assert names == ["Gornac", "Arbis"]


def test_commune_line_keeps_leading_article() -> None:
    match = build.COMMUNE_RE.match("Commune de La Roche-sur-Yon")
    assert match is not None and match.group(1) == "La Roche-sur-Yon"
    match = build.COMMUNE_RE.match("Communes des Essards (Les), Larroque")
    assert match is not None and match.group(1) == "Essards (Les), Larroque"


def test_annex_table_status_from_its_own_heading() -> None:
    table = (
        "<p>ANNEXE II</p><p>Communes non reconnues</p><table>"
        "<tr><td>Département</td><td>Commune</td><td>Phénomène</td>"
        "<td>Date de début</td><td>Date de fin</td><td>Motivations</td></tr>"
        "<tr><td>Ain</td><td>Belley</td><td>Inondations</td>"
        "<td>01/02/2021</td><td>03/02/2021</td><td>Pluie modérée</td></tr></table>"
    )
    act = {
        "articles": [{"num": "", "section": "Annexe", "html": table}],
        "visas": "",
        "signataires": "",
    }
    (row,) = build.parse_annexe_tables(act)
    assert row["status"] == "refused"
    assert (row["event_start"], row["event_end"]) == ("2021-02-01", "2021-02-03")
    assert row["motivation"] == "Pluie modérée"


def test_hazard_codes_from_phenomene() -> None:
    cases = {
        "Inondations par remontée de nappe phréatique": "IRN",
        "Inondations et coulées de boue": "ICB",
        "Chocs mécaniques liés à l'action des vagues": "CMV",
        "Vents cycloniques du 19 septembre 2017": "VCY",
        "Séisme du 23 février 2004": "SEI",
        "Mouvements de terrains (hors sécheresse géotechnique)": "MVT",
        "Mouvements de terrain différentiels consécutifs à la sécheresse": "SEC",
    }
    for text, code in cases.items():
        assert build.hazard_code_from_phenomene(text) == code, text
