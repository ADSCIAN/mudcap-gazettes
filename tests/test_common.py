import pandas as pd

from mudcap_gazettes.common import gisco
from mudcap_gazettes.common.frdates import bounds
from mudcap_gazettes.common.text import fold, name_key


def test_fold_strips_accents_and_case() -> None:
    assert fold("Éperlecques") == "eperlecques"


def test_name_key_reconciles_article_and_saint_spellings() -> None:
    assert name_key("Balme (La)") == name_key("La Balme")
    assert name_key("St-Jean-d'Eyraud") == name_key("Saint-Jean-d’Eyraud")
    assert name_key("Ste-Marie") == name_key("Sainte-Marie")


def test_bounds_reads_day_ranges_sharing_month_and_year() -> None:
    assert bounds("du 5 au 6 novembre 2000") == ("2000-11-05", "2000-11-06", "day")
    assert bounds("des 24 et 25 septembre 1999") == ("1999-09-24", "1999-09-25", "day")
    assert bounds("du 1er janvier 2019 au 31 décembre 2019") == (
        "2019-01-01",
        "2019-12-31",
        "day",
    )


def test_bounds_widens_month_periods() -> None:
    assert bounds("de janvier à septembre 2002") == (
        "2002-01-01",
        "2002-09-30",
        "period",
    )


def test_bounds_without_date() -> None:
    assert bounds("Inondations et coulées de boue") == ("", "", "")


def test_gisco_normalise_expands_nuts_and_converts_area() -> None:
    raw = pd.DataFrame(
        {
            "nuts3": ["BE100"],
            "lau_code": ["21001"],
            "lau_id": ["BE_21001"],
            "lau_name": ["Anderlecht"],
            "lau_name_latin": ["Anderlecht"],
            "population": [126581],
            "area_m2": [17_914_000],
            "degurba": [1],
            "coastal": [None],
            "city_id": ["BE001C"],
            "fua_id": ["BE001F"],
        }
    )
    names = {"BE100": "Arr. Bruxelles", "BE10": "Bruxelles", "BE1": "Région"}
    out = gisco.normalise(raw, names, "BE")
    row = out.iloc[0]
    assert (row["nuts2"], row["nuts1"]) == ("BE10", "BE1")
    assert row["nuts1_name"] == "Région"
    assert abs(row["area_km2"] - 17.914) < 1e-9
