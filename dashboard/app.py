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

CACHE_DIR = ROOT / ".dashboard_cache"
REPORT_LABELS = {
    "channel_basic_a2": "Basic",
    "channel_combined_a2": "Combined dimensions",
    "channel_demographics_a1": "Demographics",
    "channel_sharing_service_a1": "Sharing services",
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


def number(value) -> str:
    if value is None:
        return "n/a"
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def with_video_titles(frame: pd.DataFrame, titles: pd.DataFrame) -> pd.DataFrame:
    if (
        frame.empty
        or titles.empty
        or "video_id" not in frame.columns
        or "video_title" in frame.columns
    ):
        return frame
    return frame.merge(
        titles.drop_duplicates(subset="video_id"), on="video_id", how="left"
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


def render_filters(prepared):
    accounts = sorted(
        {
            str(value)
            for frame in prepared.values()
            if "account" in frame.columns
            for value in frame["account"].dropna().unique()
        }
    )
    selected_accounts = st.sidebar.multiselect(
        "Accounts", accounts, default=accounts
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
        if not selected_accounts:
            filtered[table_name] = frame.iloc[0:0].copy()
        else:
            filtered[table_name] = filter_rows(
                frame,
                accounts=selected_accounts,
                start_date=start_date,
                end_date=end_date,
            )
    return filtered, selected_accounts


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
    trend = group_sum(frame, trend_metric, ["date"]).sort_values("date")
    if not trend.empty:
        st.plotly_chart(
            px.line(trend, x="date", y=trend_metric, title=f"Daily {label(trend_metric)}"),
            width="stretch",
        )

    if "views" in frame.columns and "video_id" in frame.columns:
        videos = frame[frame["video_id"].fillna("").astype(str) != ""]
        top = group_sum(videos, "views", ["channel_id", "video_id"])
        if "video_title" in videos.columns:
            titles = videos[["video_id", "video_title"]].drop_duplicates("video_id")
            top = top.merge(titles, on="video_id", how="left")
            top["video_label"] = top["video_title"].fillna(top["video_id"])
        else:
            top["video_label"] = top["video_id"]
        top = top.sort_values("views", ascending=False).head(15)
        if not top.empty:
            st.plotly_chart(
                px.bar(
                    top.sort_values("views"),
                    x="views",
                    y="video_label",
                    orientation="h",
                    title="Top videos by views",
                ),
                width="stretch",
            )


def render_drilldown(filtered):
    st.header("Drill-down")
    table_name = st.selectbox(
        "Report", REPORT_TABLES, format_func=lambda value: REPORT_LABELS[value]
    )
    frame = filtered[table_name]
    if frame.empty:
        st.info("No rows match the current filters for this report.")
        return

    channels = sorted(frame.get("channel_id", pd.Series(dtype=str)).dropna().unique())
    channel = st.selectbox("Channel", ["All channels"] + channels)
    if channel != "All channels":
        frame = frame[frame["channel_id"].astype(str) == str(channel)]
    videos = sorted(frame.get("video_id", pd.Series(dtype=str)).dropna().unique())
    video = st.selectbox("Video", ["All videos"] + videos)
    if video != "All videos":
        frame = frame[frame["video_id"].astype(str) == str(video)]
    if frame.empty:
        st.info("No rows match this drill-down selection.")
        return

    available = available_additive_metrics(frame)
    if available:
        metric = st.selectbox(
            "Trend metric", available, format_func=label, key="drilldown_metric"
        )
        trend = group_sum(frame, metric, ["date"]).sort_values("date")
        if not trend.empty:
            st.plotly_chart(
                px.line(trend, x="date", y=metric, title=label(metric)),
                width="stretch",
            )

    preferred_columns = [
        "date",
        "account",
        "channel_id",
        "video_id",
        "video_title",
        "country_code",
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
    display_columns += [
        column for column in available if column not in display_columns
    ]
    st.subheader("Latest report rows")
    st.dataframe(
        frame[display_columns].sort_values("date", ascending=False),
        width="stretch",
        hide_index=True,
    )
    st.caption("Rows are deduplicated to the latest createTime per logical dimension key.")


def render_breakdowns(filtered, tables):
    st.header("Dimension breakdowns")
    table_name = st.selectbox(
        "Report",
        REPORT_TABLES,
        format_func=lambda value: REPORT_LABELS[value],
        key="breakdown_report",
    )
    frame = filtered[table_name]
    if frame.empty:
        st.info("No rows match the current filters for this report.")
        return
    dimensions = [
        column for column in DIMENSION_COLUMNS[table_name] if column in frame.columns
    ]
    metrics = available_additive_metrics(frame)
    if not dimensions or not metrics:
        st.info("This report has no available dimensions or additive metrics.")
        return
    dimension = st.selectbox("Dimension", dimensions, key="breakdown_dimension")
    metric = st.selectbox(
        "Metric", metrics, format_func=label, key="breakdown_metric"
    )
    grouped = group_sum(frame, metric, [dimension])
    mapping_name = MAPPING_FOR_DIMENSION.get(dimension)
    if mapping_name:
        grouped = decode_dimension(
            grouped, dimension, tables.get(mapping_name, pd.DataFrame())
        )
    label_column = f"{dimension}_label" if mapping_name else dimension
    grouped = grouped.sort_values(metric, ascending=False).head(30)
    if grouped.empty:
        st.info("No values are available for this breakdown.")
        return
    st.plotly_chart(
        px.bar(
            grouped.sort_values(metric),
            x=metric,
            y=label_column,
            orientation="h",
            title=f"{label(metric)} by {dimension}",
        ),
        width="stretch",
    )
    st.dataframe(grouped, width="stretch", hide_index=True)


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


def render_quality(tables, prepared, selected_accounts):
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

    st.subheader("Report processing")
    reports = tables.get("reports", pd.DataFrame())
    if selected_accounts and not reports.empty and "account" in reports.columns:
        reports = reports[reports["account"].isin(selected_accounts)]
    summary = report_status_summary(reports)
    if summary.empty:
        st.info("No report-processing metadata is cached.")
    else:
        st.dataframe(summary, width="stretch", hide_index=True)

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
    filtered, selected_accounts = render_filters(prepared)
    titles = load_video_titles(ROOT / "my_uploads.csv")
    filtered = {
        table_name: with_video_titles(frame, titles)
        for table_name, frame in filtered.items()
    }

    view = st.sidebar.radio(
        "View",
        ["Overview", "Drill-down", "Breakdowns", "Reconciliation", "Data quality"],
    )
    if view == "Overview":
        render_overview(filtered["channel_basic_a2"])
    elif view == "Drill-down":
        render_drilldown(filtered)
    elif view == "Breakdowns":
        render_breakdowns(filtered, tables)
    elif view == "Reconciliation":
        render_reconciliation(filtered)
    else:
        render_quality(tables, prepared, selected_accounts)


if __name__ == "__main__":
    main()
