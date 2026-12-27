"""ISO country names and broad continent groupings for dashboard charts."""

from __future__ import annotations

import logging

import country_converter as coco
import pandas as pd

UNKNOWN_REGION = "Unknown / not disclosed"
REGION_ORDER = ["Americas", "Europe", "Asia", "Africa", "Oceania", "Antarctica", UNKNOWN_REGION]
MISSING_COUNTRY_VALUES = {"", "nan", "none", "null", "n/a", "zz"}


def _code(value) -> str:
    if value is None or pd.isna(value):
        return "ZZ"
    value = str(value).strip().upper()
    return "ZZ" if value.lower() in MISSING_COUNTRY_VALUES else value


def _conversion(codes: list[str]):
    # Avoid converter warnings for YouTube's explicit unknown code and blanks.
    valid = sorted(code for code in set(codes) if code != "ZZ")
    if not valid:
        return {}, {}
    logger = logging.getLogger("country_converter")
    previous_level = logger.level
    logger.setLevel(logging.CRITICAL)
    try:
        names = coco.convert(names=valid, to="name_short")
        continents = coco.convert(names=valid, to="continent")
    finally:
        logger.setLevel(previous_level)
    name_map = dict(zip(valid, names))
    region_map = dict(zip(valid, continents))
    return name_map, region_map


def add_country_fields(frame: pd.DataFrame, code_column="country_code") -> pd.DataFrame:
    work = frame.copy()
    if code_column not in work.columns:
        work[code_column] = "ZZ"
    codes = work[code_column].map(_code)
    name_map, region_map = _conversion(codes.tolist())
    work[code_column] = codes
    work["country_name"] = codes.map(
        lambda code: (
            UNKNOWN_REGION
            if code == "ZZ"
            else name_map.get(code, "not found")
        )
    )
    work.loc[work["country_name"] == "not found", "country_name"] = work.loc[
        work["country_name"] == "not found", code_column
    ]
    work["region"] = codes.map(
        lambda code: (
            UNKNOWN_REGION
            if code == "ZZ"
            else region_map.get(code, "not found")
        )
    )
    work["region"] = work["region"].replace(
        {"America": "Americas", "not found": UNKNOWN_REGION}
    ).fillna(UNKNOWN_REGION)
    return work


def region_options(frame: pd.DataFrame) -> list[str]:
    if "region" not in frame.columns:
        return []
    present = set(frame["region"].dropna().unique())
    return [region for region in REGION_ORDER if region in present] + sorted(
        present.difference(REGION_ORDER)
    )
