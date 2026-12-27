"""Read-only DynamoDB export and local Parquet cache for the dashboard."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterable

import boto3
import duckdb
import pandas as pd

DEFAULT_REGION = os.environ.get("AWS_REGION", "eu-central-1")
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
MAPPING_TABLES = (
    "annotations_type",
    "device_type",
    "operating_system",
    "playback_location_type",
    "sharing_service",
    "traffic_source_detail",
    "traffic_source_type",
)
CACHE_TABLES = REPORT_TABLES + ("reports",) + MAPPING_TABLES
DROP_COLUMNS = {"reports": {"downloadUrl"}}


def _python_value(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {key: _python_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_python_value(item) for item in value]
    return value


def scan_table(table_name, dynamodb=None, region_name=None):
    """Scan every page of one table without modifying it."""
    dynamodb = dynamodb or boto3.resource(
        "dynamodb", region_name=region_name or DEFAULT_REGION
    )
    table = dynamodb.Table(table_name)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return items
        scan_kwargs["ExclusiveStartKey"] = last_key


def items_to_dataframe(items: Iterable[dict], table_name: str) -> pd.DataFrame:
    """Convert DynamoDB values to pandas values and remove unused secrets."""
    dropped = DROP_COLUMNS.get(table_name, set())
    rows = []
    for item in items:
        row = {
            key: _python_value(value)
            for key, value in item.items()
            if key not in dropped
        }
        rows.append(row)
    frame = pd.DataFrame(rows)
    frame["source_table"] = table_name
    return frame


def export_cache(
    cache_dir,
    dynamodb=None,
    region_name=None,
    table_names: Iterable[str] = CACHE_TABLES,
):
    """Export a consistent set of tables to a local, gitignored cache."""
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    table_names = tuple(table_names)
    metadata = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "region": region_name or DEFAULT_REGION,
        "tables": {},
    }

    with tempfile.TemporaryDirectory(prefix=".export-", dir=cache_path) as temp_name:
        staging = Path(temp_name)
        for table_name in table_names:
            items = scan_table(table_name, dynamodb=dynamodb, region_name=region_name)
            frame = items_to_dataframe(items, table_name)
            frame.to_parquet(staging / f"{table_name}.parquet", index=False)
            metadata["tables"][table_name] = {
                "rows": len(frame),
                "columns": list(frame.columns),
            }

        metadata_file = staging / "metadata.json"
        metadata_file.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        for source in staging.iterdir():
            source.replace(cache_path / source.name)

    return metadata


def load_cache(cache_dir, table_names: Iterable[str] = CACHE_TABLES):
    """Load cached tables through DuckDB and return them with export metadata."""
    cache_path = Path(cache_dir)
    metadata_file = cache_path / "metadata.json"
    if not metadata_file.exists():
        raise FileNotFoundError(
            f"No dashboard cache found at {cache_path}. Use Refresh from DynamoDB first."
        )
    metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    tables = {}
    connection = duckdb.connect()
    try:
        for table_name in table_names:
            parquet_file = cache_path / f"{table_name}.parquet"
            if parquet_file.exists():
                tables[table_name] = connection.execute(
                    "SELECT * FROM read_parquet(?)", [str(parquet_file)]
                ).fetchdf()
            else:
                tables[table_name] = pd.DataFrame()
    finally:
        connection.close()
    return tables, metadata


def load_video_titles(path) -> pd.DataFrame:
    """Optionally load the existing local videoId/title CSV for display labels."""
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=["video_id", "video_title"])
    try:
        frame = pd.read_csv(path)
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
        return pd.DataFrame(columns=["video_id", "video_title"])
    if not {"videoId", "title"}.issubset(frame.columns):
        return pd.DataFrame(columns=["video_id", "video_title"])
    return frame[["videoId", "title"]].rename(
        columns={"videoId": "video_id", "title": "video_title"}
    )
