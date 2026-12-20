"""GISCO boundaries for maps, downloaded at run time and never redistributed.

The tables of this package carry LAU and NUTS codes only. To draw them, the
notebook fetches the matching GISCO boundaries once into the cache. GISCO
boundaries are © EuroGeographics for the administrative boundaries; see the
GISCO terms of use. Requires the ``geo`` extra (geopandas).
"""

from typing import Any

from mudcap_gazettes.common import http
from mudcap_gazettes.common.gisco import CACHE_DIR, LAU_YEAR, NUTS_YEAR

GISCO = "https://gisco-services.ec.europa.eu/distribution/v2"
# Lambert azimuthal equal-area: areas on the map are true areas.
CRS = 3035


def lau_boundaries(countries: tuple[str, ...] = ("FR", "BE")) -> Any:
    """Return LAU polygons for some countries.

    The EU-wide GeoPackage (about 80 MB) is downloaded once and filtered on read.

    Parameters
    ----------
    countries
        ISO 3166-1 alpha-2 codes.

    Returns
    -------
    geopandas.GeoDataFrame
        Columns ``lau_id``, ``country`` and the geometry, in EPSG:3035.
    """
    import geopandas as gpd

    name = f"LAU_RG_01M_{LAU_YEAR}_{CRS}.gpkg"
    path = http.download(f"{GISCO}/lau/gpkg/{name}", CACHE_DIR / name, timeout=900)
    listed = ", ".join(f"'{c}'" for c in countries)
    frame = gpd.read_file(path, where=f"CNTR_CODE IN ({listed})")
    frame = frame.rename(columns={"GISCO_ID": "lau_id", "CNTR_CODE": "country"})
    return frame[["lau_id", "country", "geometry"]]


def nuts_boundaries(level: int = 3, countries: tuple[str, ...] = ("FR", "BE")) -> Any:
    """Return NUTS polygons at one level, at the 1:10 million scale.

    Parameters
    ----------
    level
        NUTS level, 0 to 3.
    countries
        ISO 3166-1 alpha-2 codes.

    Returns
    -------
    geopandas.GeoDataFrame
        Columns ``nuts_id``, ``country``, ``name`` and the geometry, in EPSG:3035.
    """
    import geopandas as gpd

    name = f"NUTS_RG_10M_{NUTS_YEAR}_{CRS}_LEVL_{level}.geojson"
    path = http.download(f"{GISCO}/nuts/geojson/{name}", CACHE_DIR / name)
    frame = gpd.read_file(path)
    frame = frame[frame["CNTR_CODE"].isin(countries)]
    frame = frame.rename(
        columns={"NUTS_ID": "nuts_id", "CNTR_CODE": "country", "NAME_LATN": "name"}
    )
    return frame[["nuts_id", "country", "name", "geometry"]]
