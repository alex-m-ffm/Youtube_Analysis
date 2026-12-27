"""Run with: streamlit run dashboard/app.py"""

from __future__ import annotations

import sys
from functools import partial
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
    normalize_video_id,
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
from dashboard.display import (  # noqa: E402
    human_breakdown_table,
    metric_bar_chart,
    metric_country_map,
    metric_line_chart,
    selection_values,
    with_video_urls,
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
    "channel_reach_basic_a1": "Reach basic (thumbnail impressions)",
    "channel_reach_combined_a1": "Reach combined",
    "channel_cards_a1": "Cards",
    "channel_end_screens_a1": "End screens",
    "channel_province_a3": "Province (US states)",
    "channel_subtitles_a3": "Subtitles",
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
    "traffic_source_detail": "Traffic source detail",
    "device_type": "Device type",
    "operating_system": "Operating system",
    "age_group": "Age group",
    "gender": "Gender",
    "sharing_service": "Sharing service",
    "card_type": "Card type",
    "card_id": "Card ID",
    "end_screen_element_type": "End screen element type",
    "end_screen_element_id": "End screen element ID",
    "province_code": "Province",
    "subtitle_language": "Subtitle language",
    "subtitle_language_autotranslated": "Subtitle auto-translated",
}
METRIC_LABELS = {
    "views": "Views",
    "engaged_views": "Engaged views",
    "watch_time_minutes": "Watch time (minutes)",
    "likes": "Likes",
    "comments": "Comments",
    "shares": "Shares",
    "subscribers_gained": "Subscribers gained",
    "subscribers_lost": "Subscribers lost",
    "red_views": "Red views",
    "red_watch_time_minutes": "Red watch time (minutes)",
    "average_view_duration_seconds": "Avg. view duration (seconds)",
    "average_view_duration_percentage": "Avg. view duration (%)",
    "video_thumbnail_impressions": "Thumbnail impressions",
    "video_thumbnail_impressions_ctr": "Thumbnail impressions CTR",
    "card_impressions": "Card impressions",
    "card_teaser_impressions": "Card teaser impressions",
    "card_clicks": "Card clicks",
    "card_teaser_clicks": "Card teaser clicks",
    "card_click_rate": "Card click rate",
    "card_teaser_click_rate": "Card teaser click rate",
    "end_screen_element_impressions": "End screen impressions",
    "end_screen_element_clicks": "End screen clicks",
    "end_screen_element_click_rate": "End screen click rate",
    "videos_added_to_playlists": "Videos added to playlists",
    "videos_removed_from_playlists": "Videos removed from playlists",
}
ALL_CHANNELS = "All channels"
ALL_VIDEOS = "All videos"
COUNTRY_FILTER_KEY = "breakdown_country_filter"
COUNTRY_BAR_KEY = "breakdown_country_bar"
COUNTRY_MAP_KEY = "breakdown_country_map"
VIDEO_CHANNEL_FILTER_KEY = "breakdown_video_channel_filter"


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
            "video_label",
        ]
        if column in frame.columns
    ]
    return columns or ["video_id"]


def video_groups(frame: pd.DataFrame, metric: str) -> pd.DataFrame:
    grouped = group_sum(frame, metric, video_group_columns(frame))
    if "video_label" not in grouped.columns and "video_id" in grouped.columns:
        grouped["video_label"] = grouped["video_id"]
    return with_video_urls(grouped)


def country_filter_options(frame: pd.DataFrame) -> tuple[list[str], dict[str, str]]:
    if "country_code" not in frame.columns:
        return [], {}
    columns = [
        column for column in ["country_code", "country_name"] if column in frame.columns
    ]
    codes = set()
    names = {}
    for row in frame[columns].itertuples(index=False):
        raw_code = getattr(row, "country_code", None)
        if raw_code is None or pd.isna(raw_code):
            continue
        code = str(raw_code).strip().upper()
        if code.lower() in {"", "nan", "none", "null", "n/a"}:
            continue
        codes.add(code)
        raw_name = getattr(row, "country_name", None)
        if raw_name is not None and pd.notna(raw_name):
            names[code] = str(raw_name)
    return sorted(codes), names


def sanitize_country_filter(frame: pd.DataFrame):
    options, _ = country_filter_options(frame)
    current = st.session_state.get(COUNTRY_FILTER_KEY, []) or []
    if not isinstance(current, (list, tuple, set)):
        current = []
    current = sorted({str(code).strip().upper() for code in current})
    st.session_state[COUNTRY_FILTER_KEY] = [
        code for code in current if code in options
    ]


def legend_multiselect(label: str, options: list[str], key: str):
    """Keep a legend filter valid when the available rows change."""
    options = list(options)
    if key not in st.session_state:
        st.session_state[key] = options
    else:
        current = st.session_state[key] or []
        st.session_state[key] = [value for value in current if value in options]
    return st.multiselect(label, options, key=key)


def _sync_country_selection(chart_key: str):
    """Add chart-selected countries; the multiselect remains the removal control."""
    codes = selection_values(st.session_state.get(chart_key), "country_code")
    if not codes:
        return
    current = st.session_state.get(COUNTRY_FILTER_KEY, []) or []
    if not isinstance(current, (list, tuple, set)):
        current = []
    current = {str(code).strip().upper() for code in current}
    st.session_state[COUNTRY_FILTER_KEY] = sorted(current.union(codes))


def _clear_country_selection():
    st.session_state[COUNTRY_FILTER_KEY] = []


def top_video_groups(frame: pd.DataFrame, metric: str, country_codes=None, limit=10):
    selected = filter_rows(frame, country_codes=country_codes or None)
    if selected.empty or "video_id" not in selected.columns:
        return pd.DataFrame()
    selected = selected[selected["video_id"].map(normalize_video_id).ne("")]
    if selected.empty:
        return pd.DataFrame()
    grouped = video_groups(selected, metric)
    if grouped.empty or metric not in grouped.columns:
        return grouped
    return grouped.sort_values(metric, ascending=False).head(limit)


def add_single_value_context(grouped: pd.DataFrame, frame: pd.DataFrame) -> pd.DataFrame:
    """Retain video/channel hover context when a breakdown is filtered to one value."""
    result = grouped.copy()
    if frame.empty:
        return with_video_urls(result)
    for column in [
        "channel_id",
        "channel_name",
        "video_id",
        "video_label",
        "country_name",
        "region",
    ]:
        if column in result.columns or column not in frame.columns:
            continue
        values = frame[column].dropna().unique()
        if len(values) == 1:
            result[column] = values[0]
    return with_video_urls(result)


def render_video_links(frame: pd.DataFrame):
    """Provide reliable links outside Plotly's transient hover labels."""
    if frame.empty or "video_url" not in frame.columns or "video_label" not in frame.columns:
        return
    links = frame[["video_label", "video_url"]].dropna(subset=["video_url"])
    links = links[links["video_url"].astype(str) != ""].drop_duplicates()
    if links.empty:
        return
    with st.expander("Open video links"):
        for row in links.itertuples(index=False):
            st.link_button(f"Open: {row.video_label}", str(row.video_url))


def render_top_videos(frame, video_frame, metric, legend_clickable=True):
    if "video_id" not in frame.columns and "video_id" not in video_frame.columns:
        return
    st.subheader("Top 10 videos")
    options, names = country_filter_options(frame)
    st.session_state.setdefault(COUNTRY_FILTER_KEY, [])
    sanitize_country_filter(frame)
    selected_countries = []
    if options:
        selected_countries = st.multiselect(
            "Countries for Top 10 (empty = all)",
            options,
            format_func=lambda code: names.get(code, code),
            key=COUNTRY_FILTER_KEY,
        )
        st.button(
            "Clear country filter",
            key="breakdown_clear_country_filter",
            on_click=_clear_country_selection,
        )
        st.caption(
            "Click country bars or map areas to add countries. Use the multiselect "
            "to remove them; an empty multiselect shows all countries."
        )
    top = top_video_groups(video_frame, metric, selected_countries)
    if top.empty:
        st.info("No videos match the current country and channel filters.")
        return
    colour = channel_colour(top)
    st.plotly_chart(
        metric_bar_chart(
            top,
            metric=metric,
            label_column="video_label",
            color=colour,
            title=f"Top 10 videos by {label(metric)}",
            label_name="Video",
            legend_clickable=legend_clickable,
        ),
        width="stretch",
    )
    render_video_links(top)
    table = human_breakdown_table(top, "video_id", "video_label", metric)
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config=(
            {
                "video_url": st.column_config.LinkColumn(
                    "Video link", display_text="Open video"
                )
            }
            if "video_url" in table.columns
            else {}
        ),
    )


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
            metric_line_chart(
                trend,
                x="date",
                metric=trend_metric,
                color=channel_colour(trend),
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
                metric_bar_chart(
                    top,
                    metric="views",
                    label_column="video_label",
                    color=colour,
                    title="Top videos by views",
                    label_name="Video",
                ),
                width="stretch",
            )
            render_video_links(top)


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
                metric_line_chart(
                    trend,
                    x="date",
                    metric=metric,
                    color=channel_colour(trend),
                    title=f"Daily {label(metric)} by channel",
                ),
                width="stretch",
            )
            colour = channel_colour(frame)
            totals = video_groups(frame, metric).sort_values(metric, ascending=False).head(20)
            if not totals.empty:
                st.plotly_chart(
                    metric_bar_chart(
                        totals,
                        metric=metric,
                        label_column="video_label",
                        color=colour,
                        title=f"Top videos by {label(metric)}",
                        label_name="Video",
                    ),
                    width="stretch",
                )
                render_video_links(totals)
        else:
            trend_columns = ["date"] + video_group_columns(frame)
            trend = group_sum(frame, metric, trend_columns).sort_values("date")
            st.plotly_chart(
                metric_line_chart(
                    trend,
                    x="date",
                    metric=metric,
                    color=channel_colour(trend),
                    title=f"{label(metric)} — {video_text(frame, video)}",
                ),
                width="stretch",
            )
            render_video_links(frame)

    preferred_columns = [
        "date",
        "channel_name",
        "video_label",
        "video_url",
        "country_name",
        "region",
        "live_or_on_demand",
        "subscribed_status",
        "playback_location_type_label",
        "traffic_source_type_label",
        "device_type_label",
        "operating_system_label",
        "age_group",
        "gender",
        "sharing_service_label",
        "traffic_source_detail",
        "card_type",
        "card_id",
        "end_screen_element_type",
        "end_screen_element_id",
        "province_code",
        "subtitle_language",
        "subtitle_language_autotranslated",
        "report_id",
        "createTime",
    ]
    display_columns = [column for column in preferred_columns if column in frame.columns]
    default_table_metrics = [
        metric
        for metric in ["views", "watch_time_minutes", "likes", "shares"]
        if metric in available
    ]
    table_metrics = st.multiselect(
        "Table metrics",
        available,
        default=default_table_metrics,
        format_func=label,
        key="drilldown_table_metrics",
    )
    display_columns += [
        column for column in table_metrics if column not in display_columns
    ]
    st.subheader("Latest report rows")
    st.dataframe(
        frame[display_columns].sort_values("date", ascending=False),
        width="stretch",
        hide_index=True,
        column_config=(
            {
                "video_url": st.column_config.LinkColumn(
                    "Video link", display_text="Open video"
                )
            }
            if "video_url" in display_columns
            else {}
        ),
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

    selected_regions = None
    if dimension in {"country_region", "country_code"}:
        regions = region_options(frame)
        selected_regions = legend_multiselect(
            "Regions shown (legend filter)", regions, "breakdown_regions"
        )
        frame = frame[frame["region"].isin(selected_regions)]
        if frame.empty:
            st.info("No rows match the selected regions.")
            return
        st.caption(
            "Use this filter instead of the plot legend: hidden regions are removed "
            "from the category axis and the chart height is recalculated."
        )

    video_frame = frame
    selected_video_channels = None
    video_channel_filter_active = False
    if "video_id" in frame.columns and "channel_name" in frame.columns:
        channel_options = sorted(frame["channel_name"].dropna().astype(str).unique())
        if len(channel_options) > 1:
            selected_video_channels = legend_multiselect(
                "Channels shown in video charts (legend filter)",
                channel_options,
                VIDEO_CHANNEL_FILTER_KEY,
            )
            video_frame = frame[
                frame["channel_name"].astype(str).isin(selected_video_channels)
            ]
            video_channel_filter_active = True
            st.caption(
                "Use this filter instead of the plot legend: video chart axes and "
                "heights rebuild from these channels. The country chart remains "
                "unfiltered by this control."
            )

    source_frame = video_frame if dimension == "video_id" else frame
    color = None
    if dimension == "video_id":
        grouped = video_groups(source_frame, metric)
        label_column = "video_label"
        color = channel_colour(grouped)
    elif dimension == "country_code":
        grouped = group_sum(
            frame,
            metric,
            ["country_code", "country_iso3", "country_name", "region"],
        )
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

    grouped = add_single_value_context(grouped, source_frame)
    grouped = grouped.sort_values(metric, ascending=False)
    country_view = "Bar chart"
    display_grouped = grouped.head(30)
    if display_grouped.empty:
        st.info("No values are available for this breakdown with the current filters.")
    else:
        if dimension == "country_code":
            country_view = st.radio(
                "Country visualisation",
                ["Bar chart", "Map"],
                horizontal=True,
                key="breakdown_country_visualisation",
            )
        bar_legend_clickable = not (
            dimension in {"country_region", "country_code"}
            or (dimension == "video_id" and video_channel_filter_active)
        )
        visible_colors = None
        if dimension in {"country_region", "country_code"}:
            visible_colors = selected_regions
        elif dimension == "video_id":
            visible_colors = selected_video_channels
        if country_view == "Map":
            map_figure = metric_country_map(
                grouped,
                metric=metric,
                title=f"{label(metric)} by country",
                selection_column="country_code",
            )
            if map_figure is None:
                st.info("No mappable countries match the current filters.")
            else:
                st.plotly_chart(
                    map_figure,
                    width="stretch",
                    key=COUNTRY_MAP_KEY,
                    on_select=partial(_sync_country_selection, COUNTRY_MAP_KEY),
                    selection_mode="points",
                )
                st.caption(
                    "Colour intensity represents the selected metric. Unknown or "
                    "unrecognised country codes (including ZZ) are omitted from the map."
                )
        else:
            chart_selection = {}
            if dimension == "country_code":
                chart_selection = {
                    "key": COUNTRY_BAR_KEY,
                    "on_select": partial(_sync_country_selection, COUNTRY_BAR_KEY),
                    "selection_mode": ("points", "box", "lasso"),
                }
            st.plotly_chart(
                metric_bar_chart(
                    display_grouped,
                    metric=metric,
                    label_column=label_column,
                    color=color,
                    title=f"{label(metric)} by {dimension_label(dimension)}",
                    label_name=dimension_label(dimension),
                    visible_colors=visible_colors,
                    legend_clickable=bar_legend_clickable,
                    selection_column=(
                        "country_code" if dimension == "country_code" else None
                    ),
                ),
                width="stretch",
                **chart_selection,
            )
        render_video_links(display_grouped)
        table = human_breakdown_table(display_grouped, dimension, label_column, metric)
        st.dataframe(
            table,
            width="stretch",
            hide_index=True,
            column_config=(
                {
                    "video_url": st.column_config.LinkColumn(
                        "Video link", display_text="Open video"
                    )
                }
                if "video_url" in table.columns
                else {}
            ),
        )
    if dimension in {"country_region", "country_code"}:
        st.caption(
            "Regions use broad continents; Americas combines North and South America. "
            "ZZ means YouTube could not identify the country. UZ is Uzbekistan, not unknown."
        )
    render_top_videos(
        frame,
        video_frame,
        metric,
        legend_clickable=not video_channel_filter_active,
    )


def human_coverage_table(coverage: pd.DataFrame, detail: pd.DataFrame) -> pd.DataFrame:
    result = coverage.copy()
    for raw_column, display_column in [
        ("channel_id", "channel_name"),
        ("video_id", "video_label"),
        ("country_code", "country_name"),
        ("country_code", "region"),
    ]:
        if (
            raw_column in result.columns
            and display_column in detail.columns
            and raw_column in detail.columns
        ):
            mapping = detail[[raw_column, display_column]].drop_duplicates(raw_column)
            result[display_column] = result[raw_column].map(
                mapping.set_index(raw_column)[display_column]
            )
    preferred = [
        "date",
        "channel_name",
        "video_label",
        "country_name",
        "region",
        "live_or_on_demand",
        "subscribed_status",
        "views_percentage",
        "within_99_101_pct",
    ]
    return result[[column for column in preferred if column in result.columns]]


def render_reconciliation(filtered):
    st.header("Aggregate vs. detail reconciliation")
    basic = filtered["channel_basic_a2"]
    detail_table = st.radio(
        "Detailed report",
        [
            "channel_combined_a2",
            "channel_sharing_service_a1",
            "channel_demographics_a1",
            "channel_cards_a1",
            "channel_province_a3",
            "channel_subtitles_a3",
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
        st.dataframe(
            human_coverage_table(coverage, detail).head(250),
            width="stretch",
            hide_index=True,
        )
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


def enrich_display_frame(frame, channels, videos, local_titles, tables):
    result = add_country_fields(
        enrich_frame(frame, channels, videos, local_titles)
    )
    for dimension, mapping_name in MAPPING_FOR_DIMENSION.items():
        if dimension in result.columns:
            result = decode_dimension(
                result, dimension, tables.get(mapping_name, pd.DataFrame())
            )
    return with_video_urls(result)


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
        table_name: enrich_display_frame(
            frame, channels, videos, local_titles, tables
        )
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
