"""Merge both countries into two harmonized tables.

``acts`` has one row per act, ``act_municipalities`` one row per act and place.
The country tables keep every source-specific column (and the act text); the
combined tables keep the columns both countries can fill with the same meaning,
so they can be stacked, filtered and mapped together. Both are written as CSV
and Parquet under ``data/combined/``.
"""

import sys

import pandas as pd

from mudcap_gazettes.be.build import LAU_CSV_NAME
from mudcap_gazettes.be.scrape import ACT_CSV_NAME as BE_ACT_CSV
from mudcap_gazettes.common import gisco
from mudcap_gazettes.common.paths import data_dir
from mudcap_gazettes.fr.build import ACT_CSV_NAME as FR_ACT_CSV
from mudcap_gazettes.fr.build import COMMUNE_CSV_NAME as FR_COMMUNE_CSV

ACT_COLUMNS = [
    "country",
    "act_id",
    "authority",
    "title",
    "link",
    "act_category",
    "regime",
    "hazard_terms",
    "hazard_type",
    "event_start",
    "event_end",
    "event_date_precision",
    "signature_date",
    "publication_date",
    "location_scope",
    "n_lau_recognised",
    "n_lau_refused",
    "text_source",
]

PLACE_COLUMNS = [
    "country",
    "act_id",
    "status",
    "place",
    "match_method",
    "lau_id",
    "lau_name",
    "nuts3",
    "nuts3_name",
    "nuts2",
    "nuts2_name",
    "nuts1",
    "nuts1_name",
    "hazard_code",
    "hazard_label",
    "hazard_type",
    "event_start",
    "event_end",
    "event_date_precision",
    "motivation",
]


def _read(path: str) -> pd.DataFrame:
    """Read one country table with every column as text."""
    return pd.read_csv(data_dir() / path, dtype=str, keep_default_na=False)


def _count_lau(places: pd.DataFrame, status: str) -> pd.Series:
    """Count the distinct LAU each act gives a status to."""
    subset = places[(places["status"] == status) & (places["lau_id"] != "")]
    return subset.groupby("act_id")["lau_id"].nunique()


def french() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Map the French tables onto the combined columns.

    Returns
    -------
    tuple of pandas.DataFrame
        ``(acts, act_municipalities)`` for France.
    """
    acts = _read(f"fr/{FR_ACT_CSV}")
    communes = _read(f"fr/{FR_COMMUNE_CSV}")
    places = pd.DataFrame(
        {
            "country": "FR",
            "act_id": communes["nor"],
            "status": communes["status"],
            "place": communes["commune"],
            "match_method": communes["gisco_match"].replace({"": "unmatched"}),
            "lau_id": communes["lau_id"],
            "lau_name": communes["lau_name"],
            "nuts3": communes["nuts3"],
            "nuts2": communes["nuts2"],
            "nuts1": communes["nuts1"],
            "hazard_code": communes["hazard_code"],
            "hazard_label": communes["phenomene"],
            "hazard_type": communes["hazard_type"],
            "event_start": communes["event_start"],
            "event_end": communes["event_end"],
            "event_date_precision": communes["event_date_precision"],
            "motivation": communes["motivation"],
        }
    )
    has_places = (
        acts["n_communes"].replace("", "0").astype(int)
        + acts["n_communes_refused"].replace("", "0").astype(int)
    ) > 0
    out = pd.DataFrame(
        {
            "country": "FR",
            "act_id": acts["nor"],
            "authority": acts["authority"],
            "title": acts["title"],
            "link": acts["link"],
            "act_category": acts["act_category"],
            "regime": "catastrophe naturelle",
            "hazard_terms": acts["hazard_terms"],
            "hazard_type": acts["hazard_type"],
            "event_start": acts["event_start_date"],
            "event_end": acts["event_end_date"],
            "event_date_precision": acts["event_date_precision"],
            "signature_date": acts["signature_date"],
            "publication_date": acts["publication_date"],
            "location_scope": has_places.map({True: "enumerated", False: "none"}),
            "text_source": acts["text_source"],
        }
    )
    return out, places


def belgian() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Map the Belgian tables onto the combined columns.

    Returns
    -------
    tuple of pandas.DataFrame
        ``(acts, act_municipalities)`` for Belgium.
    """
    acts = _read(f"be/{BE_ACT_CSV}")
    lau = _read(f"be/{LAU_CSV_NAME}")
    by_act = acts.set_index("numac")
    places = pd.DataFrame(
        {
            "country": "BE",
            "act_id": lau["numac"],
            "status": lau["status"],
            "place": lau["place"],
            "match_method": lau["match_method"],
            "lau_id": lau["lau_id"],
            "lau_name": lau["lau_name"],
            "nuts3": lau["nuts3"],
            "nuts2": lau["nuts2"],
            "nuts1": lau["nuts1"],
            # Belgian acts state hazards and dates for the whole act.
            "hazard_label": lau["numac"].map(by_act["hazard_terms"]),
            "hazard_type": lau["numac"].map(by_act["hazard_type"]),
            "event_start": lau["numac"].map(by_act["event_start_date"]),
            "event_end": lau["numac"].map(by_act["event_end_date"]),
            "event_date_precision": lau["numac"].map(by_act["event_date_precision"]),
        }
    )
    out = pd.DataFrame(
        {
            "country": "BE",
            "act_id": acts["numac"],
            "authority": acts["author"],
            "title": acts["title"],
            "link": acts["link"],
            "act_category": acts["act_category"],
            "regime": acts["calamity_type"],
            "hazard_terms": acts["hazard_terms"],
            "hazard_type": acts["hazard_type"],
            "event_start": acts["event_start_date"],
            "event_end": acts["event_end_date"],
            "event_date_precision": acts["event_date_precision"],
            "signature_date": acts["promulgation_date"],
            "publication_date": acts["publication_date"],
            "location_scope": acts["location_scope"],
            "text_source": acts["text_source"],
        }
    )
    return out, places


def run() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Write the combined tables.

    Returns
    -------
    tuple of pandas.DataFrame
        ``(acts, act_municipalities)``.
    """
    fr_acts, fr_places = french()
    be_acts, be_places = belgian()
    places = pd.concat([fr_places, be_places], ignore_index=True)

    names: dict[str, str] = {}
    for country in ("FR", "BE"):
        ref = gisco.load(country)
        for level in ("nuts3", "nuts2", "nuts1"):
            names.update(zip(ref[level], ref[f"{level}_name"], strict=True))
    for level in ("nuts3", "nuts2", "nuts1"):
        places[f"{level}_name"] = places[level].map(lambda v: names.get(v, ""))
    places = places.reindex(columns=PLACE_COLUMNS).fillna("")

    acts = pd.concat([fr_acts, be_acts], ignore_index=True)
    acts["n_lau_recognised"] = acts["act_id"].map(_count_lau(places, "recognised"))
    acts["n_lau_refused"] = acts["act_id"].map(_count_lau(places, "refused"))
    for column in ("n_lau_recognised", "n_lau_refused"):
        acts[column] = acts[column].fillna(0).astype(int)
    acts = acts.reindex(columns=ACT_COLUMNS).fillna("")

    out = data_dir() / "combined"
    out.mkdir(parents=True, exist_ok=True)
    for name, table in (("acts", acts), ("act_municipalities", places)):
        table.to_csv(
            out / f"{name}.csv", index=False, encoding="utf-8", lineterminator="\n"
        )
        table.to_parquet(out / f"{name}.parquet", index=False)
    print(
        f"combined: {len(acts):,} acts, {len(places):,} act x place rows -> {out}",
        file=sys.stderr,
    )
    return acts, places
