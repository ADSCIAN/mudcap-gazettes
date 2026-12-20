"""Belgian title classifiers, scope reader, dates and name resolution.

The act texts are short constructed examples in the gazette's drafting style.
"""

from mudcap_gazettes.be import dates, resolve, scope, titles


def test_title_classifiers() -> None:
    title = (
        "Arrêté du Gouvernement wallon considérant comme une calamité naturelle "
        "publique les pluies abondantes et les inondations du 14 au 16 juillet 2021"
    )
    assert titles.extract_hazards(title) == ("pluies abondantes;inondations", "Flood")
    assert titles.extract_act_category(title) == "recognition"
    assert titles.extract_calamity_type(title) == "calamité naturelle publique"
    assert (
        titles.extract_act_category(
            "Arrêté royal établissant la traduction officielle en langue allemande de "
            "l'arrêté royal considérant comme une calamité publique ..."
        )
        == "translation"
    )


def test_split_title_and_iso_date() -> None:
    date, rest = titles.split_title("1er juillet 2022. - Arrêté royal portant ...")
    assert titles.to_iso_date(date) == "2022-07-01"
    assert rest == "Arrêté royal portant ..."


def test_event_dates_from_title() -> None:
    start, end, approximate = dates.extract_event_dates(
        "considérant comme une calamité publique les inondations des 6, 7 et 8 juin "
        "2016 délimitée par arrêté royal du 20 février 2017"
    )
    assert (start, end, approximate) == ("2016-06-06", "2016-06-08", False)


def test_enumerated_scope_is_verbatim() -> None:
    text = (
        "Article 1er. Les inondations du 14 juillet 2021 sont considérées comme une "
        "calamité publique.\n"
        "Art. 2. L'étendue géographique de cette calamité couvre les 3 communes "
        "suivantes : Chaudfontaine, Pepinster et Beaumont (sections de Leugnies, "
        "Strée et Thirimont)."
    )
    columns, rejects = scope.extract_locations(text)
    assert columns["location_scope"] == "enumerated"
    assert columns["location_terms"].split(";") == [
        "Chaudfontaine",
        "Pepinster",
        "Beaumont",
        "Leugnies",
        "Strée",
        "Thirimont",
    ]
    assert rejects == []


def test_whole_territory_and_amendment_scopes() -> None:
    whole = (
        "Article 1er. La grêle est reconnue comme calamité.\n"
        "Art. 2. L'étendue géographique de cette calamité couvre l'entièreté du "
        "territoire flamand."
    )
    assert scope.extract_locations(whole)[0]["location_scope"] == "whole-territory"
    amendment = (
        "Article 1er. Dans l'article 2 de l'arrêté du 3 mai 2016, les mots « X »"
    )
    assert scope.extract_locations(amendment)[0]["location_scope"] == "amendment"


def _resolver() -> resolve.Resolver:
    r = resolve.Resolver()
    r.lookup = {
        resolve.key("Beaumont"): (("56005",), "municipality"),
        resolve.key("Modave"): (("61041",), "municipality"),
        resolve.key("Oudenaarde"): (("45035",), "municipality"),
        resolve.key("Audenaerde"): (("45035",), "alias"),
    }
    r.ambiguous = {resolve.key("Strée"): {"56005", "61041"}}
    return r


def test_resolve_aliases_areas_and_context() -> None:
    r = _resolver()
    assert r.resolve("Audenaerde") == (("45035",), "alias")
    assert r.resolve("Lierre en province d'Anvers") == ((), "unmatched")
    assert r.resolve("Hainaut") == (("BE32",), "province")
    assert r.resolve("la Région flamande") == (("BE2",), "region")
    assert r.resolve("Strée") == ((), "ambiguous")
    assert r.resolve_all(["Beaumont", "Strée"])[1] == (
        ("56005",),
        "sub-municipality-context",
    )
    assert r.resolve_all(["Strée", "Modave"])[0] == (
        ("61041",),
        "sub-municipality-context",
    )


def test_key_drops_qualifiers() -> None:
    assert resolve.key("Tubize (Clabecq)") == resolve.key("Tubize")
    assert resolve.key("Lierre en province d'Anvers") == resolve.key("Lierre")


def test_province_headings_are_not_places() -> None:
    r = _resolver()
    for heading in (
        "In de provincie Limburg",
        "Dans la province de Brabant",
        "Brabant",
    ):
        assert r.resolve(heading) == ((), "heading"), heading
    assert r.resolve("Brabant wallon") == (("BE31",), "province")


def test_federal_extension_wording() -> None:
    title = (
        "Arrêté royal portant élargissement de l'étendue géographique de la "
        "calamité publique reconnue par l'arrêté royal du 3 mai 1984"
    )
    assert titles.extract_act_category(title) == "extension"
