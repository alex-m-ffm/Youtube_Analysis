"""Run with: streamlit run dashboard/app.py"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.analytics import (  # noqa: E402
    DIMENSION_COLUMNS,
    MAPPING_FOR_DIMENSION,
    REPORT_TABLES,
    available_additive_metrics,
    common_additive_metrics,
    decode_dimension,
    demographic_coverage,
    filter_rows,
    group_sum,
    metric_total,
    prepare_report_rows,
    reconcile_additive,
    report_status_summary,
    revision_count,
    weighted_average,
)
from dashboard.data import (  # noqa: E402
    CACHE_TABLES,
    DEFAULT_REGION,
    export_cache,
    load_cache,
    load_video_titles,
)
from dashboard.geography import add_country_fields, region_options  # noqa: E402
from dashboard.metadata import (  # noqa: E402
    MetadataAuthorizationError,
    enrich_frame,
    fetch_youtube_metadata,
    load_youtube_metadata,
    save_youtube_metadata,
)

CACHE_DIR = ROOT / ".dashboard_cache"
REPORT_LABELS = {
    "channel_basic_a2": "Basic",
    "channel_combined_a2": "Combined dimensions",
    "channel_demographics_a1": "Demographics",
    "channel_sharing_service_a1": "Sharing services",
}
DIMENSION_LABELS = {
    "channel_id": "Channel",
    "video_id": "Video",
    "country_code": "Country",
    "country_region": "Country region",
    "live_or_on_demand": "Live or on demand",
    "subscribed_status": "Subscribed status",
    "playback_location_type": "Playback location",
    "traffic_source_type": "Traffic source",
    "device_type": "Device type",
    "operating_system": "Operating system",
    "age_group": "Age group",
    "gender": "Gender",
    "sharing_service": "Sharing service",
}
METRIC_LABELS = {
    "views": "Views",
    "watch_time_minutes": "Watch time (minutes)",
    "likes": "Likes",
    "shares": "Shares",
    "subscribers_gained": "Subscribers gained",
    "subscribers_lost": "Subscribers lost",
    "average_view_duration_seconds": "Avg. view duration (seconds)",
}
ALL_CHANNELS = "All channels"
ALL_VIDEOS = "All videos"


@st.cache_data(show_spinner=False)
def load_cached(cache_dir: str, signature: int):
    # The signature changes whenever a manual export replaces metadata.json.
    return load_cache(cache_dir, CACHE_TABLES)


def cache_signature(cache_dir: str) -> int:
    try:
        return (Path(cache_dir) / "metadata.json").stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def label(metric: str) -> str:
    return METRIC_LABELS.get(metric, metric.replace("_", " ").title())


def dimension_label(dimension: str) -> str:
    return DIMENSION_LABELS.get(dimension, dimension.replace("_", " ").title())


def number(value) -> str:
    if value is None:
        return "n/a"
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def channel_map(channels: pd.DataFrame) -> dict[str, str]:
    if channels.empty or "channel_id" not in channels.columns:
        return {}
    return {
        str(row.channel_id): str(row.channel_name)
        for row in channels.itertuples(index=False)
        if pd.notna(row.channel_id) and pd.notna(row.channel_name)
    }


def channel_text(channel_id, names: dict[str, str]) -> str:
    value = str(channel_id)
    return names.get(value, value)


def video_text(frame: pd.DataFrame, video_id) -> str:
    rows = frame[frame["video_id"].astype(str) == str(video_id)]
    if rows.empty:
        return str(video_id)
    row = rows.iloc[0]
    title = row.get("video_label", row.get("video_title", video_id))
    channel = row.get("channel_name", row.get("channel_id", ""))
    return f"{title} — {channel}" if channel else str(title)


def hover_fields(frame: pd.DataFrame) -> dict:
    columns = [
        "channel_name",
        "channel_id",
        "video_label",
        "video_title",
        "video_id",
        "country_name",
        "country_code",
        "region",
    ]
    return {column: True for column in columns if column in frame.columns}


def channel_colour(frame: pd.DataFrame):
    if "channel_id" not in frame.columns or "channel_name" not in frame.columns:
        return None
    if frame["channel_id"].nunique(dropna=True) > 1:
        return "channel_name"
    return None


def video_group_columns(frame: pd.DataFrame) -> list[str]:
    columns = [
        column
        for column in [
            "channel_id",
            "video_id",
            "channel_name",
            "video_title",
            "video_label",
        ]
        if column in frame.columns
    ]
    return columns or ["video_id"]


def video_groups(frame: pd.DataFrame, metric: str) -> pd.DataFrame:
    grouped = group_sum(frame, metric, video_group_columns(frame))
    if "video_label" not in grouped.columns and "video_id" in grouped.columns:
        grouped["video_label"] = grouped["video_id"]
    return grouped


def add_single_value_context(grouped: pd.DataFrame, frame: pd.DataFrame) -> pd.DataFrame:
    """Retain video/channel hover context when a breakdown is filtered to one value."""
    result = grouped.copy()
    if frame.empty:
        return result
    for column in ["channel_name", "channel_id", "video_title", "video_label", "video_id"]:
        if column in result.columns or column not in frame.columns:
            continue
        values = frame[column].dropna().unique()
        if len(values) == 1:
            result[column] = values[0]
    return result


def date_filter_values(prepared):
    dates = []
    for frame in prepared.values():
        if "date" in frame.columns:
            dates.append(frame["date"])
    if not dates:
        return None, None
    values = pd.to_datetime(pd.concat(dates, ignore_index=True), errors="coerce", utc=True)
    values = values.dt.date.dropna()
    if values.empty:
        return None, None
    return min(values), max(values)


def render_filters(prepared, channels: pd.DataFrame):
    names = channel_map(channels)
    channel_ids = sorted(
        {
            str(value)
            for frame in prepared.values()
            if "channel_id" in frame.columns
            for value in frame["channel_id"].dropna().unique()
            if str(value)
        }
    )
    selected_channels = st.sidebar.multiselect(
        "Channels",
        channel_ids,
        default=channel_ids,
        format_func=lambda value: channel_text(value, names),
    )
    minimum, maximum = date_filter_values(prepared)
    start_date = end_date = None
    if minimum is not None:
        selected_dates = st.sidebar.date_input(
            "Report date range",
            value=(minimum, maximum),
            min_value=minimum,
            max_value=maximum,
        )
        if isinstance(selected_dates, (tuple, list)):
            start_date = selected_dates[0]
            end_date = selected_dates[1] if len(selected_dates) > 1 else selected_dates[0]
        else:
            start_date = end_date = selected_dates
    filtered = {}
    for table_name, frame in prepared.items():
        if not selected_channels:
            filtered[table_name] = frame.iloc[0:0].copy()
        else:
            filtered[table_name] = filter_rows(
                frame,
                channel_ids=selected_channels,
                start_date=start_date,
                end_date=end_date,
            )
    return filtered, selected_channels


def render_overview(frame: pd.DataFrame):
    st.header("Overview")
    if frame.empty:
        st.info("No basic-report rows match the current filters.")
        return

    metrics = ["views", "watch_time_minutes", "likes", "shares", "subscribers_gained"]
    columns = st.columns(len(metrics))
    for column, metric in zip(columns, metrics):
        column.metric(label(metric), number(metric_total(frame, metric)))

    average_duration = weighted_average(frame, "average_view_duration_seconds")
    st.caption(f"View-weighted average view duration: {number(average_duration)} seconds")

    available = available_additive_metrics(frame)
    if not available:
        st.info("No additive metrics are available in the filtered rows.")
        return
    trend_metric = st.selectbox(
        "Trend metric", available, format_func=label, key="overview_trend_metric"
    )
    trend_columns = ["date"]
    if channel_colour(frame):
        trend_columns += ["channel_id", "channel_name"]
    trend = group_sum(frame, trend_metric, trend_columns).sort_values("date")
    if not trend.empty:
        st.plotly_chart(
            px.line(
                trend,
                x="date",
                y=trend_metric,
                color=channel_colour(trend),
                hover_data=hover_fields(trend),
                title=f"Daily {label(trend_metric)}",
            ),
            width="stretch",
        )

    if "views" in frame.columns and "video_id" in frame.columns:
        videos = frame[frame["video_id"].fillna("").astype(str) != ""]
        colour = channel_colour(videos)
        top = video_groups(videos, "views").sort_values("views", ascending=False).head(15)
        if not top.empty:
            st.plotly_chart(
                px.bar(
                    top.sort_values("views"),
                    x="views",
                    y="video_label",
                    color=colour,
                    hover_data=hover_fields(top),
                    orientation="h",
                    title="Top videos by views",
                ),
                width="stretch",
            )


def render_drilldown(filtered, channels: pd.DataFrame):
    st.header("Drill-down")
    names = channel_map(channels)
    table_name = st.selectbox(
        "Report", REPORT_TABLES, format_func=lambda value: REPORT_LABELS[value]
    )
    frame = filtered[table_name]
    if frame.empty:
        st.info("No rows match the current filters for this report.")
        return

    channel_ids = sorted(frame.get("channel_id", pd.Series(dtype=str)).dropna().unique())
    channel = st.selectbox(
        "Channel",
        [ALL_CHANNELS] + channel_ids,
        format_func=lambda value: ALL_CHANNELS if value == ALL_CHANNELS else channel_text(value, names),
    )
    if channel != ALL_CHANNELS:
        frame = frame[frame["channel_id"].astype(str) == str(channel)]
    video_ids = sorted(
        value
        for value in frame.get("video_id", pd.Series(dtype=str)).dropna().unique()
        if str(value)
    )
    video = st.selectbox(
        "Video",
        [ALL_VIDEOS] + video_ids,
        format_func=lambda value: ALL_VIDEOS if value == ALL_VIDEOS else video_text(frame, value),
    )
    if video != ALL_VIDEOS:
        frame = frame[frame["video_id"].astype(str) == str(video)]
    if frame.empty:
        st.info("No rows match this drill-down selection.")
        return

    available = available_additive_metrics(frame)
    if available:
        metric = st.selectbox(
            "Trend metric", available, format_func=label, key="drilldown_metric"
        )
        if video == ALL_VIDEOS:
            trend_columns = ["date", "channel_id", "channel_name"]
            trend_columns = [column for column in trend_columns if column in frame.columns]
            trend = group_sum(frame, metric, trend_columns).sort_values("date")
            st.plotly_chart(
                px.line(
                    trend,
                    x="date",
                    y=metric,
                    color=channel_colour(trend),
                    hover_data=hover_fields(trend),
                    title=f"Daily {label(metric)} by channel",
                ),
                width="stretch",
            )
            colour = channel_colour(frame)
            totals = video_groups(frame, metric).sort_values(metric, ascending=False).head(20)
            if not totals.empty:
                st.plotly_chart(
                    px.bar(
                        totals.sort_values(metric),
                        x=metric,
                        y="video_label",
                        color=colour,
                        hover_data=hover_fields(totals),
                        orientation="h",
                        title=f"Top videos by {label(metric)}",
                    ),
                    width="stretch",
                )
        else:
            trend_columns = ["date"] + video_group_columns(frame)
            trend = group_sum(frame, metric, trend_columns).sort_values("date")
            st.plotly_chart(
                px.line(
                    trend,
                    x="date",
                    y=metric,
                    color=channel_colour(trend),
                    hover_data=hover_fields(trend),
                    title=f"{label(metric)} — {video_text(frame, video)}",
                ),
                width="stretch",
            )

    preferred_columns = [
        "date",
        "channel_name",
        "channel_id",
        "video_label",
        "video_id",
        "video_title",
        "country_name",
        "country_code",
        "region",
        "live_or_on_demand",
        "subscribed_status",
        "playback_location_type",
        "traffic_source_type",
        "device_type",
        "operating_system",
        "age_group",
        "gender",
        "sharing_service",
        "report_id",
        "createTime",
    ]
    display_columns = [column for column in preferred_columns if column in frame.columns]
    display_columns += [column for column in available if column not in display_columns]
    st.subheader("Latest report rows")
    st.dataframe(
        frame[display_columns].sort_values("date", ascending=False),
        width="stretch",
        hide_index=True,
    )
    st.caption(
        "Rows are deduplicated to the latest createTime per logical dimension key. "
        "Titles come from YouTube Data API metadata, then the local CSV fallback; "
        "‘title unavailable’ means no metadata match, not automated translation."
    )


def render_breakdowns(filtered, tables):
    st.header("Dimension breakdowns")
    table_name = st.selectbox(
        "Report",
        REPORT_TABLES,
        format_func=lambda value: REPORT_LABELS[value],
        key="breakdown_report",
    )
    frame = add_country_fields(filtered[table_name])
    if frame.empty:
        st.info("No rows match the current filters for this report.")
        return
    dimensions = []
    for column in DIMENSION_COLUMNS[table_name]:
        if column not in frame.columns:
            continue
        if column == "country_code":
            dimensions.extend(["country_region", "country_code"])
        else:
            dimensions.append(column)
    metrics = available_additive_metrics(frame)
    if not dimensions or not metrics:
        st.info("This report has no available dimensions or additive metrics.")
        return
    dimension = st.selectbox(
        "Dimension",
        dimensions,
        format_func=dimension_label,
        key="breakdown_dimension",
    )
    metric = st.selectbox(
        "Metric", metrics, format_func=label, key="breakdown_metric"
    )

    if dimension in {"country_region", "country_code"}:
        regions = region_options(frame)
        selected_regions = st.multiselect(
            "Regions", regions, default=regions, key="breakdown_regions"
        )
        frame = frame[frame["region"].isin(selected_regions)]
        if frame.empty:
            st.info("No rows match the selected regions.")
            return

    color = None
    if dimension == "video_id":
        grouped = video_groups(frame, metric)
        label_column = "video_label"
        color = channel_colour(grouped)
    elif dimension == "country_code":
        grouped = group_sum(frame, metric, ["country_code", "country_name", "region"])
        label_column = "country_name"
        color = "region"
    elif dimension == "country_region":
        grouped = group_sum(frame, metric, ["region"])
        label_column = "region"
        color = "region"
    elif dimension == "channel_id":
        grouped = group_sum(frame, metric, ["channel_id", "channel_name"])
        label_column = "channel_name"
    else:
        grouped = group_sum(frame, metric, [dimension])
        mapping_name = MAPPING_FOR_DIMENSION.get(dimension)
        if mapping_name:
            grouped = decode_dimension(
                grouped, dimension, tables.get(mapping_name, pd.DataFrame())
            )
            label_column = f"{dimension}_label"
        else:
            label_column = dimension

    grouped = add_single_value_context(grouped, frame)
    grouped = grouped.sort_values(metric, ascending=False).head(30)
    if grouped.empty:
        st.info("No values are available for this breakdown.")
        return
    st.plotly_chart(
        px.bar(
            grouped.sort_values(metric),
            x=metric,
            y=label_column,
            color=color,
            hover_data=hover_fields(grouped),
            orientation="h",
            title=f"{label(metric)} by {dimension_label(dimension)}",
        ),
        width="stretch",
    )
    st.dataframe(grouped, width="stretch", hide_index=True)
    if dimension in {"country_region", "country_code"}:
        st.caption(
            "Regions use broad continents; Americas combines North and South America. "
            "ZZ means YouTube could not identify the country. UZ is Uzbekistan, not unknown."
        )


def render_reconciliation(filtered):
    st.header("Aggregate vs. detail reconciliation")
    basic = filtered["channel_basic_a2"]
    detail_table = st.radio(
        "Detailed report",
        [
            "channel_combined_a2",
            "channel_sharing_service_a1",
            "channel_demographics_a1",
        ],
        format_func=lambda value: REPORT_LABELS[value],
        horizontal=True,
    )
    detail = filtered[detail_table]
    if basic.empty or detail.empty:
        st.info("Both basic and detailed rows are required for reconciliation.")
        return

    if detail_table == "channel_demographics_a1":
        coverage = demographic_coverage(detail)
        if coverage.empty:
            st.info("No demographic percentages are available.")
            return
        outside = coverage[~coverage["within_99_101_pct"]]
        st.metric("Dimension groups outside 99–101%", len(outside))
        st.dataframe(coverage.head(250), width="stretch", hide_index=True)
        st.caption(
            "Demographics contain views_percentage, not absolute views. "
            "Coverage is grouped by the non-demographic dimensions; thresholding "
            "and rounding can prevent an exact 100% total."
        )
        return

    metrics = common_additive_metrics(basic, detail)
    if not metrics:
        st.info("The selected reports have no common additive metrics.")
        return
    selected_metrics = st.multiselect(
        "Metrics to compare", metrics, default=metrics, format_func=label
    )
    result = reconcile_additive(basic, detail, selected_metrics)
    if result.empty:
        st.info("No numeric totals are available for the selected metrics.")
        return
    display = result.copy()
    for column in ["basic_total", "detail_total", "difference", "difference_pct"]:
        display[column] = display[column].round(4)
    st.dataframe(display, width="stretch", hide_index=True)
    st.plotly_chart(
        px.bar(
            result,
            x="metric",
            y=["basic_total", "detail_total"],
            barmode="group",
            title="Basic and detailed totals",
        ),
        width="stretch",
    )
    st.caption(
        "Difference = detailed total minus basic total. Differences can be expected "
        "from YouTube thresholding, rounding, report coverage, and revision timing. "
        "Use the drill-down view and report IDs to investigate; averages and "
        "percentages are deliberately not summed."
    )


def render_quality(tables, prepared, metadata_info):
    st.header("Data quality and freshness")
    metadata = tables["_metadata"]
    st.subheader("Local cache")
    st.write(f"Exported at: `{metadata.get('exported_at', 'unknown')}`")
    st.write(f"AWS region: `{metadata.get('region', 'unknown')}`")
    cache_rows = [
        {"table": table, "rows": values.get("rows", 0)}
        for table, values in metadata.get("tables", {}).items()
    ]
    st.dataframe(pd.DataFrame(cache_rows), width="stretch", hide_index=True)

    st.subheader("YouTube name/title metadata")
    st.write(f"Fetched at: `{metadata_info.get('fetched_at', 'not fetched')}`")
    st.write(
        f"Cached public metadata: {len(metadata_info.get('channels', []))} channels, "
        f"{len(metadata_info.get('videos', []))} videos. No OAuth tokens are stored here."
    )

    st.subheader("Report processing")
    reports = tables.get("reports", pd.DataFrame())
    summary = report_status_summary(reports)
    if summary.empty:
        st.info("No report-processing metadata is cached.")
    else:
        st.dataframe(summary, width="stretch", hide_index=True)
        st.caption("Report-processing metadata is job/account-level, not channel-filtered.")

    st.subheader("Report revisions")
    revision_rows = []
    for table_name in REPORT_TABLES:
        raw = tables.get(table_name, pd.DataFrame())
        latest = prepared[table_name]
        revision_rows.append(
            {
                "table": table_name,
                "raw_rows": len(raw),
                "latest_logical_rows": len(latest),
                "older_versions": revision_count(raw, latest),
            }
        )
    st.dataframe(pd.DataFrame(revision_rows), width="stretch", hide_index=True)
    st.caption(
        "Older versions are retained in DynamoDB but excluded from dashboard totals. "
        "The reports table is aggregated here; signed download URLs are not cached."
    )


def metadata_ids(prepared):
    channel_ids = set()
    video_ids = set()
    for frame in prepared.values():
        if "channel_id" in frame.columns:
            channel_ids.update(frame["channel_id"].dropna().astype(str))
        if "video_id" in frame.columns:
            video_ids.update(
                value
                for value in frame["video_id"].dropna().astype(str)
                if value.strip()
            )
    return sorted(channel_ids), sorted(video_ids)


def refresh_names(cache_dir, prepared, interactive=False):
    channel_ids, video_ids = metadata_ids(prepared)
    channels, videos = fetch_youtube_metadata(
        channel_ids,
        video_ids,
        credential_path=None if interactive else ROOT / "token.pickle",
        client_secrets_path=ROOT / "client_secrets.json",
        interactive=interactive,
    )
    payload = save_youtube_metadata(cache_dir, channels, videos)
    return payload


def main():
    st.set_page_config(page_title="YouTube Analysis", layout="wide")
    st.title("YouTube Analysis Dashboard")
    st.caption("Local, read-only analysis of the DynamoDB report store")

    st.sidebar.header("Data source")
    region = st.sidebar.text_input("AWS region", value=DEFAULT_REGION)
    cache_dir = st.sidebar.text_input("Local cache directory", value=str(CACHE_DIR))
    if st.sidebar.button("Refresh from DynamoDB", type="primary"):
        try:
            with st.spinner("Reading DynamoDB tables; this can take a while"):
                metadata = export_cache(cache_dir, region_name=region)
            st.cache_data.clear()
            st.sidebar.success(
                f"Cached {sum(v['rows'] for v in metadata['tables'].values())} rows"
            )
            st.rerun()
        except Exception as error:
            st.sidebar.error(f"Refresh failed: {error}")

    if not (Path(cache_dir) / "metadata.json").exists():
        st.info("Create the local cache with **Refresh from DynamoDB** in the sidebar.")
        st.stop()
    try:
        tables, metadata = load_cached(cache_dir, cache_signature(cache_dir))
    except Exception as error:
        st.error(f"Could not load the local cache: {error}")
        st.stop()
    tables["_metadata"] = metadata
    prepared = {
        table_name: prepare_report_rows(tables.get(table_name, pd.DataFrame()), table_name)
        for table_name in REPORT_TABLES
    }

    st.sidebar.header("YouTube names and titles")
    if st.sidebar.button("Refresh names from YouTube"):
        try:
            with st.spinner("Fetching public channel/video metadata"):
                payload = refresh_names(cache_dir, prepared, interactive=False)
            st.sidebar.success(
                f"Saved {len(payload['channels'])} channels and {len(payload['videos'])} videos"
            )
            st.rerun()
        except MetadataAuthorizationError as error:
            st.sidebar.error(str(error))
        except Exception as error:
            st.sidebar.error(f"Metadata refresh failed ({type(error).__name__}).")
    if st.sidebar.button("Authorize & refresh names"):
        try:
            with st.spinner("Complete the Google consent in your browser; tokens are not saved"):
                payload = refresh_names(cache_dir, prepared, interactive=True)
            st.sidebar.success(
                f"Saved {len(payload['channels'])} channels and {len(payload['videos'])} videos"
            )
            st.rerun()
        except MetadataAuthorizationError as error:
            st.sidebar.error(str(error))
        except Exception as error:
            st.sidebar.error(f"Metadata authorization failed ({type(error).__name__}).")

    channels, videos, metadata_info = load_youtube_metadata(cache_dir)
    filtered, _ = render_filters(prepared, channels)
    local_titles = load_video_titles(ROOT / "my_uploads.csv")
    filtered = {
        table_name: enrich_frame(frame, channels, videos, local_titles)
        for table_name, frame in filtered.items()
    }

    view = st.sidebar.radio(
        "View",
        ["Overview", "Drill-down", "Breakdowns", "Reconciliation", "Data quality"],
    )
    if view == "Overview":
        render_overview(filtered["channel_basic_a2"])
    elif view == "Drill-down":
        render_drilldown(filtered, channels)
    elif view == "Breakdowns":
        render_breakdowns(filtered, tables)
    elif view == "Reconciliation":
        render_reconciliation(filtered)
    else:
        render_quality(tables, prepared, metadata_info)


if __name__ == "__main__":
    main()
