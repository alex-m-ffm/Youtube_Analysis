"""Consistent metric ordering and human-readable chart/table presentation."""

from __future__ import annotations

from urllib.parse import quote

import pandas as pd
import plotly.express as px

HUMAN_LABELS = {
    "channel_name": "Channel",
    "video_label": "Video",
    "video_title": "Video",
    "country_name": "Country",
    "region": "Region",
    "date": "Date",
    "views": "Views",
    "watch_time_minutes": "Watch time (minutes)",
    "likes": "Likes",
    "shares": "Shares",
    "subscribers_gained": "Subscribers gained",
    "subscribers_lost": "Subscribers lost",
}
MISSING_VIDEO_IDS = {"", "nan", "none", "null", "n/a"}


def human_label(column: str) -> str:
    return HUMAN_LABELS.get(column, column.replace("_", " ").title())


def youtube_video_url(video_id) -> str | None:
    """Build the canonical watch URL without exposing the ID as hover text."""
    if video_id is None or pd.isna(video_id):
        return None
    value = str(video_id).strip()
    if value.lower() in MISSING_VIDEO_IDS:
        return None
    return f"https://www.youtube.com/watch?v={quote(value, safe='')}"


def with_video_urls(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    if "video_id" in result.columns:
        result["video_url"] = result["video_id"].map(youtube_video_url)
    elif "video_url" not in result.columns:
        result["video_url"] = None
    return result


def selection_values(event, column="country_code") -> list[str]:
    """Extract selection IDs from the final customdata item added by chart helpers."""
    if not event:
        return []
    selection = event.get("selection", {}) or {}
    points = selection.get("points", []) or []
    values = set()
    for point in points:
        custom = point.get("customdata")
        if hasattr(custom, "tolist"):
            custom = custom.tolist()
        value = None
        if isinstance(custom, dict):
            value = custom.get(column)
        elif isinstance(custom, (list, tuple)) and custom:
            value = custom[-1]
        if value is None:
            value = point.get(column)
        if value is None:
            continue
        text = str(value).strip()
        if text.lower() not in {"", "nan", "none", "null", "n/a", "<na>"}:
            values.add(text)
    return sorted(values)


def hover_fields(frame: pd.DataFrame) -> dict:
    """Return only human-readable hover fields, never raw ID duplicates."""
    fields = {}
    for column in ["channel_name", "video_label", "country_name", "region"]:
        if column in frame.columns:
            fields[column] = True
    if "video_label" not in fields and "video_title" in frame.columns:
        fields["video_title"] = True
    return fields


def _context_columns(frame: pd.DataFrame, exclude: set[str]) -> list[str]:
    columns = []
    for column in ["channel_name", "video_label", "country_name", "region"]:
        if column in frame.columns and column not in exclude:
            columns.append(column)
    if "video_label" not in columns and "video_title" in frame.columns and "video_title" not in exclude:
        columns.append("video_title")
    return columns


def _chart_labels(frame: pd.DataFrame, label_column: str, color) -> pd.Series:
    labels = frame[label_column].fillna("").astype(str)
    if labels.duplicated(keep=False).any() and color in frame.columns:
        labels = labels + " — " + frame[color].fillna("").astype(str)
    if labels.duplicated().any():
        occurrence = labels.groupby(labels).cumcount()
        labels = labels + occurrence.map(
            lambda value: f" ({value + 1})" if value else ""
        )
    return labels


def _hovertemplate(parts: list[str]) -> str:
    return "<br>".join(parts) + "<extra></extra>"


def _link_context(frame: pd.DataFrame, context: list[str]):
    if frame.empty or "video_url" not in frame.columns:
        return context, None
    if not frame["video_url"].notna().all():
        return context, None
    return context + ["video_url"], len(context)


def _bar_height(frame: pd.DataFrame) -> int:
    return max(500, min(1800, 180 + 38 * len(frame)))


def metric_bar_chart(
    frame: pd.DataFrame,
    metric: str,
    label_column: str,
    color=None,
    title="",
    label_name=None,
    height=None,
    visible_colors=None,
    legend_clickable=True,
    selection_column=None,
):
    """Horizontal bars in one global metric order, independent of colour traces."""
    work = with_video_urls(frame)
    if color and visible_colors is not None:
        work = work[work[color].isin(visible_colors)].copy()
    work["_chart_label"] = _chart_labels(work, label_column, color)
    context = _context_columns(work, {label_column, color})
    custom_data, link_index = _link_context(work, context)
    if selection_column and selection_column in work.columns:
        custom_data = list(custom_data or []) + [selection_column]
    ordered = work.sort_values(metric, ascending=True, kind="stable")
    figure = px.bar(
        ordered,
        x=metric,
        y="_chart_label",
        color=color,
        custom_data=custom_data,
        orientation="h",
        title=title,
    )
    # Plotly otherwise groups category order by colour trace.
    figure.update_yaxes(
        categoryorder="array",
        categoryarray=ordered["_chart_label"].astype(str).tolist(),
        automargin=True,
        autorange=True,
    )
    figure.update_xaxes(autorange=True)
    figure.update_layout(
        height=height or _bar_height(ordered),
        margin={"l": 220, "r": 40, "t": 80, "b": 60},
    )
    if not legend_clickable:
        figure.update_layout(
            legend={"itemclick": False, "itemdoubleclick": False}
        )
    parts = [
        f"{label_name or human_label(label_column)}: %{{y}}",
        f"{human_label(metric)}: %{{x}}",
    ]
    if color and color != label_column:
        parts.append(f"{human_label(color)}: %{{fullData.name}}")
    for index, column in enumerate(context):
        parts.append(f"{human_label(column)}: %{{customdata[{index}]}}")
    if link_index is not None:
        parts.append(
            f'<a href="%{{customdata[{link_index}]}}" target="_blank" '
            'rel="noopener noreferrer">Open video</a>'
        )
    figure.update_traces(hovertemplate=_hovertemplate(parts))
    return figure


def metric_line_chart(
    frame: pd.DataFrame,
    x: str,
    metric: str,
    color=None,
    title="",
):
    """Line chart with concise human-readable hover text."""
    work = with_video_urls(frame)
    context = _context_columns(work, {color})
    custom_data, link_index = _link_context(work, context)
    figure = px.line(
        work,
        x=x,
        y=metric,
        color=color,
        custom_data=custom_data,
        title=title,
    )
    parts = [
        f"{human_label(x)}: %{{x}}",
        f"{human_label(metric)}: %{{y}}",
    ]
    if color:
        parts.append(f"{human_label(color)}: %{{fullData.name}}")
    for index, column in enumerate(context):
        parts.append(f"{human_label(column)}: %{{customdata[{index}]}}")
    if link_index is not None:
        parts.append(
            f'<a href="%{{customdata[{link_index}]}}" target="_blank" '
            'rel="noopener noreferrer">Open video</a>'
        )
    figure.update_traces(hovertemplate=_hovertemplate(parts))
    return figure


def metric_country_map(
    frame: pd.DataFrame,
    metric: str,
    title="",
    selection_column=None,
):
    """Return a world choropleth, omitting unknown/unrecognised country codes."""
    if "country_iso3" not in frame.columns or metric not in frame.columns:
        return None
    work = frame.copy()
    codes = work["country_iso3"].fillna("").astype(str).str.strip().str.upper()
    valid = ~codes.isin({"", "NAN", "NONE", "NOT FOUND", "ZZ"})
    work = work.loc[valid].copy()
    work["country_iso3"] = codes.loc[valid]
    work = work[work[metric].notna()].copy()
    if work.empty:
        return None
    if "country_name" not in work.columns:
        work["country_name"] = work["country_iso3"]
    context = [
        column
        for column in ["country_name", "region", "channel_name", "video_label"]
        if column in work.columns
    ]
    custom_data = list(context)
    if selection_column and selection_column in work.columns:
        custom_data.append(selection_column)
    figure = px.choropleth(
        work,
        locations="country_iso3",
        locationmode="ISO-3",
        color=metric,
        custom_data=custom_data,
        color_continuous_scale="YlOrRd",
        title=title,
        labels={metric: human_label(metric)},
    )
    parts = [
        f"{human_label(column)}: %{{customdata[{index}]}}"
        for index, column in enumerate(context)
    ]
    parts.append(f"{human_label(metric)}: %{{z}}")
    figure.update_traces(hovertemplate=_hovertemplate(parts))
    figure.update_geos(
        showframe=False,
        showcoastlines=True,
        projection_type="natural earth",
    )
    figure.update_layout(
        height=600,
        margin={"l": 20, "r": 20, "t": 80, "b": 20},
        coloraxis_colorbar_title_text=human_label(metric),
    )
    return figure


def human_breakdown_table(
    frame: pd.DataFrame,
    dimension: str,
    label_column: str,
    metric: str,
) -> pd.DataFrame:
    """Select one label per dimension and the metric, sorted largest first."""
    if dimension == "video_id":
        preferred = ["video_label", "channel_name"]
    elif dimension == "country_code":
        preferred = ["country_name", "region"]
    elif dimension == "country_region":
        preferred = ["region"]
    elif dimension == "channel_id":
        preferred = ["channel_name"]
    else:
        preferred = [label_column]
        for column in ["video_label", "channel_name"]:
            if (
                column in frame.columns
                and column not in preferred
                and frame[column].nunique(dropna=False) == 1
            ):
                preferred.append(column)
    columns = [column for column in preferred if column in frame.columns]
    columns.append(metric)
    if dimension == "video_id" and "video_url" in frame.columns:
        columns.append("video_url")
    return frame[columns].sort_values(metric, ascending=False)
