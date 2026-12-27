"""Pure analytics and reconciliation helpers used by the Streamlit app."""

from __future__ import annotations

import pandas as pd

REPORT_TABLES = (
    "channel_basic_a2",
    "channel_combined_a2",
    "channel_demographics_a1",
    "channel_sharing_service_a1",
    "channel_reach_basic_a1",
    "channel_reach_combined_a1",
    "channel_cards_a1",
    "channel_end_screens_a1",
    "channel_province_a3",
    "channel_subtitles_a3",
)
DEFAULT_REPORT_TYPES = {
    "channel_basic_a2": "channel_basic_a3",
    "channel_combined_a2": "channel_combined_a3",
    "channel_demographics_a1": "channel_demographics_a1",
    "channel_sharing_service_a1": "channel_sharing_service_a1",
    "channel_reach_basic_a1": "channel_reach_basic_a1",
    "channel_reach_combined_a1": "channel_reach_combined_a1",
    "channel_cards_a1": "channel_cards_a1",
    "channel_end_screens_a1": "channel_end_screens_a1",
    "channel_province_a3": "channel_province_a3",
    "channel_subtitles_a3": "channel_subtitles_a3",
}
BASE_KEY_COLUMNS = [
    "account",
    "report_type_id",
    "date",
    "channel_id",
    "video_id",
    "live_or_on_demand",
    "subscribed_status",
    "country_code",
]
REPORT_KEY_COLUMNS = {
    "channel_basic_a2": BASE_KEY_COLUMNS,
    "channel_combined_a2": BASE_KEY_COLUMNS
    + ["playback_location_type", "traffic_source_type", "device_type", "operating_system"],
    "channel_demographics_a1": BASE_KEY_COLUMNS + ["age_group", "gender"],
    "channel_sharing_service_a1": BASE_KEY_COLUMNS + ["sharing_service"],
    "channel_reach_basic_a1": [
        "account",
        "report_type_id",
        "date",
        "channel_id",
        "video_id",
    ],
    "channel_reach_combined_a1": [
        "account",
        "report_type_id",
        "date",
        "channel_id",
        "video_id",
        "traffic_source_type",
        "traffic_source_detail",
        "operating_system",
        "device_type",
    ],
    "channel_cards_a1": BASE_KEY_COLUMNS + ["card_type", "card_id"],
    "channel_end_screens_a1": BASE_KEY_COLUMNS
    + ["end_screen_element_type", "end_screen_element_id"],
    "channel_province_a3": BASE_KEY_COLUMNS + ["province_code"],
    "channel_subtitles_a3": BASE_KEY_COLUMNS
    + ["subtitle_language", "subtitle_language_autotranslated"],
}
DIMENSION_COLUMNS = {
    "channel_basic_a2": [
        "channel_id",
        "video_id",
        "country_code",
        "live_or_on_demand",
        "subscribed_status",
    ],
    "channel_combined_a2": [
        "channel_id",
        "video_id",
        "country_code",
        "playback_location_type",
        "traffic_source_type",
        "device_type",
        "operating_system",
    ],
    "channel_demographics_a1": [
        "channel_id",
        "video_id",
        "country_code",
        "age_group",
        "gender",
    ],
    "channel_sharing_service_a1": [
        "channel_id",
        "video_id",
        "country_code",
        "sharing_service",
    ],
    "channel_reach_basic_a1": [
        "channel_id",
        "video_id",
    ],
    "channel_reach_combined_a1": [
        "channel_id",
        "video_id",
        "traffic_source_type",
        "traffic_source_detail",
        "device_type",
        "operating_system",
    ],
    "channel_cards_a1": [
        "channel_id",
        "video_id",
        "country_code",
        "live_or_on_demand",
        "subscribed_status",
        "card_type",
        "card_id",
    ],
    "channel_end_screens_a1": [
        "channel_id",
        "video_id",
        "country_code",
        "live_or_on_demand",
        "subscribed_status",
        "end_screen_element_type",
        "end_screen_element_id",
    ],
    "channel_province_a3": [
        "channel_id",
        "video_id",
        "country_code",
        "province_code",
        "live_or_on_demand",
        "subscribed_status",
    ],
    "channel_subtitles_a3": [
        "channel_id",
        "video_id",
        "country_code",
        "live_or_on_demand",
        "subscribed_status",
        "subtitle_language",
        "subtitle_language_autotranslated",
    ],
}
MAPPING_FOR_DIMENSION = {
    "annotations_type": "annotations_type",
    "device_type": "device_type",
    "operating_system": "operating_system",
    "playback_location_type": "playback_location_type",
    "sharing_service": "sharing_service",
    "traffic_source_detail": "traffic_source_detail",
    "traffic_source_type": "traffic_source_type",
}
ADDITIVE_METRIC_ORDER = (
    "views",
    "engaged_views",
    "watch_time_minutes",
    "likes",
    "comments",
    "shares",
    "subscribers_gained",
    "subscribers_lost",
    "red_views",
    "red_watch_time_minutes",
    "videos_added_to_playlists",
    "videos_removed_from_playlists",
    "video_thumbnail_impressions",
    "annotation_impressions",
    "annotation_clickable_impressions",
    "annotation_closable_impressions",
    "annotation_clicks",
    "annotation_closes",
    "card_impressions",
    "card_teaser_impressions",
    "card_clicks",
    "card_teaser_clicks",
    "end_screen_element_impressions",
    "end_screen_element_clicks",
    "dislikes",
)
ADDITIVE_METRICS = frozenset(ADDITIVE_METRIC_ORDER)
DEMOGRAPHIC_BASE_COLUMNS = [
    "account",
    "date",
    "channel_id",
    "video_id",
    "live_or_on_demand",
    "subscribed_status",
    "country_code",
]
MISSING_VIDEO_VALUES = {"", "nan", "none", "null", "n/a"}


def normalize_video_id(value) -> str:
    if value is None or pd.isna(value):
        return ""
    value = str(value).strip()
    return "" if value.lower() in MISSING_VIDEO_VALUES else value


def prepare_report_rows(frame: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Keep the newest createTime for each logical report row.

    DynamoDB retains multiple createTime versions. Account and report type are
    included in the logical key so identical channel dimensions from separate
    accounts cannot deduplicate one another.
    """
    if frame.empty:
        return frame.copy()
    work = frame.copy()
    key_columns = REPORT_KEY_COLUMNS[table_name]
    for column in key_columns:
        if column not in work.columns:
            if column == "report_type_id":
                work[column] = DEFAULT_REPORT_TYPES[table_name]
            elif column == "account":
                work[column] = "unknown"
            else:
                work[column] = ""
        if column == "video_id":
            work[column] = work[column].map(normalize_video_id)
        else:
            work[column] = work[column].fillna("").astype(str)
    if "createTime" not in work.columns:
        work["createTime"] = ""
    work["_create_time"] = pd.to_datetime(
        work["createTime"], utc=True, errors="coerce"
    )
    work = work.sort_values(
        "_create_time", kind="stable", na_position="first"
    )
    latest = work.drop_duplicates(subset=key_columns, keep="last")
    return latest.drop(columns="_create_time").reset_index(drop=True)


def revision_count(raw: pd.DataFrame, latest: pd.DataFrame) -> int:
    return max(len(raw) - len(latest), 0)


def filter_rows(
    frame: pd.DataFrame,
    accounts=None,
    start_date=None,
    end_date=None,
    channel_ids=None,
    video_ids=None,
    country_codes=None,
) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    work = frame
    if accounts is not None:
        work = work[work.get("account", pd.Series("", index=work.index)).isin(accounts)]
    if channel_ids is not None:
        work = work[work.get("channel_id", pd.Series("", index=work.index)).isin(channel_ids)]
    if video_ids is not None:
        work = work[work.get("video_id", pd.Series("", index=work.index)).isin(video_ids)]
    if country_codes is not None:
        codes = {str(code).strip().upper() for code in country_codes}
        countries = work.get("country_code", pd.Series("", index=work.index))
        work = work[countries.astype(str).str.strip().str.upper().isin(codes)]
    if start_date is not None or end_date is not None:
        if "date" not in work.columns:
            return work.iloc[0:0].copy()
        dates = pd.to_datetime(work["date"], errors="coerce", utc=True).dt.date
        if start_date is not None:
            work = work[dates >= start_date]
            dates = dates.loc[work.index]
        if end_date is not None:
            work = work[dates <= end_date]
    return work.copy()


def metric_total(frame: pd.DataFrame, metric: str):
    if frame.empty or metric not in frame.columns:
        return None
    values = pd.to_numeric(frame[metric], errors="coerce")
    if not values.notna().any():
        return None
    return float(values.sum())


def weighted_average(frame: pd.DataFrame, value_column: str, weight_column="views"):
    """Aggregate an average using views as weights, never by summing averages."""
    if frame.empty or value_column not in frame or weight_column not in frame:
        return None
    values = pd.to_numeric(frame[value_column], errors="coerce")
    weights = pd.to_numeric(frame[weight_column], errors="coerce")
    valid = values.notna() & weights.notna() & (weights > 0)
    if not valid.any():
        return None
    return float((values[valid] * weights[valid]).sum() / weights[valid].sum())


def group_sum(frame: pd.DataFrame, metric: str, group_columns) -> pd.DataFrame:
    group_columns = list(group_columns)
    if frame.empty or metric not in frame.columns or any(
        column not in frame.columns for column in group_columns
    ):
        return pd.DataFrame(columns=group_columns + [metric])
    work = frame.copy()
    work[metric] = pd.to_numeric(work[metric], errors="coerce")
    work = work.dropna(subset=[metric])
    return work.groupby(group_columns, dropna=False, as_index=False)[metric].sum()


def available_additive_metrics(frame: pd.DataFrame):
    return [metric for metric in ADDITIVE_METRIC_ORDER if metric in frame.columns]


def common_additive_metrics(basic: pd.DataFrame, detail: pd.DataFrame):
    return [
        metric
        for metric in ADDITIVE_METRIC_ORDER
        if metric in basic.columns and metric in detail.columns
    ]


def reconcile_additive(
    basic: pd.DataFrame,
    detail: pd.DataFrame,
    metrics=None,
) -> pd.DataFrame:
    """Compare additive totals while retaining row counts for investigation."""
    metrics = list(
        common_additive_metrics(basic, detail) if metrics is None else metrics
    )
    rows = []
    for metric in metrics:
        basic_total = metric_total(basic, metric)
        detail_total = metric_total(detail, metric)
        if basic_total is None or detail_total is None:
            continue
        difference = detail_total - basic_total
        rows.append(
            {
                "metric": metric,
                "basic_total": basic_total,
                "detail_total": detail_total,
                "difference": difference,
                "difference_pct": (
                    difference / basic_total * 100 if basic_total else None
                ),
                "basic_rows": len(basic),
                "detail_rows": len(detail),
            }
        )
    return pd.DataFrame(rows)


def demographic_coverage(frame: pd.DataFrame) -> pd.DataFrame:
    """Sum demographic percentages within each non-demographic dimension group."""
    columns = ["views_percentage"]
    if frame.empty or "views_percentage" not in frame.columns:
        return pd.DataFrame()
    group_columns = [
        column for column in DEMOGRAPHIC_BASE_COLUMNS if column in frame.columns
    ]
    if not group_columns:
        return pd.DataFrame()
    work = frame.copy()
    work["views_percentage"] = pd.to_numeric(
        work["views_percentage"], errors="coerce"
    )
    work = work.dropna(subset=columns)
    coverage = work.groupby(group_columns, dropna=False, as_index=False)[
        "views_percentage"
    ].sum()
    coverage["within_99_101_pct"] = coverage["views_percentage"].between(99, 101)
    return coverage


def _id_key(value) -> str:
    if pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def decode_dimension(
    frame: pd.DataFrame, column: str, mapping: pd.DataFrame
) -> pd.DataFrame:
    """Add a readable label column using a DynamoDB mapping table."""
    work = frame.copy()
    if work.empty or column not in work.columns:
        return work
    label_column = f"{column}_label"
    if mapping.empty or not {"id", "name"}.issubset(mapping.columns):
        work[label_column] = work[column].fillna("").astype(str)
        return work
    labels = {
        _id_key(row.id): str(row.name)
        for row in mapping[["id", "name"]].itertuples(index=False)
    }
    work[label_column] = work[column].map(
        lambda value: labels.get(_id_key(value), _id_key(value))
    )
    return work


def report_status_summary(reports: pd.DataFrame) -> pd.DataFrame:
    if reports.empty:
        return pd.DataFrame()
    work = reports.copy()
    for column, default in [
        ("account", "unknown"),
        ("report_type_id", "unknown"),
        ("status", "unknown"),
        ("row_count", 0),
        ("processed_at", ""),
    ]:
        if column not in work.columns:
            work[column] = default
    work["row_count"] = pd.to_numeric(work["row_count"], errors="coerce").fillna(0)
    group_columns = ["account", "report_type_id", "status"]
    if "id" not in work.columns:
        work["id"] = ""
    return work.groupby(group_columns, dropna=False).agg(
        reports=("id", "count"),
        rows_loaded=("row_count", "sum"),
        last_processed=("processed_at", "max"),
    ).reset_index()
