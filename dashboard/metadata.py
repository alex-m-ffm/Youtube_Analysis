"""Optional public YouTube Data API metadata for dashboard labels.

Credentials are used only in memory. This module never writes OAuth tokens;
only the resulting public channel/video metadata is cached.
"""

from __future__ import annotations

import json
import pickle
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pandas as pd
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

DATA_API_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
METADATA_FILENAME = "youtube_metadata.json"
CHANNEL_COLUMNS = ["channel_id", "channel_name", "channel_handle"]
VIDEO_COLUMNS = ["video_id", "video_title", "channel_id", "channel_name"]
MISSING_ID_VALUES = {"", "nan", "none", "null", "n/a"}


class MetadataAuthorizationError(RuntimeError):
    pass


def _clean_ids(values: Iterable) -> list[str]:
    cleaned = []
    seen = set()
    for value in values:
        if value is None or pd.isna(value):
            continue
        text = str(value).strip()
        if text.lower() in MISSING_ID_VALUES or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _batches(values: list[str], size=50):
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def _empty_channels() -> pd.DataFrame:
    return pd.DataFrame(columns=CHANNEL_COLUMNS)


def _empty_videos() -> pd.DataFrame:
    return pd.DataFrame(columns=VIDEO_COLUMNS)


def _pickle_credentials(path) -> object:
    with Path(path).open("rb") as handle:
        credentials = pickle.load(handle)
    scopes = set(getattr(credentials, "scopes", []) or [])
    if DATA_API_SCOPE not in scopes:
        raise MetadataAuthorizationError(
            "The local credential lacks youtube.readonly; browser authorization is required."
        )
    if not getattr(credentials, "valid", False):
        # Refresh only in memory. Never pickle or JSON-serialize the result.
        credentials.refresh(Request())
    return credentials


def _browser_credentials(client_secrets_path) -> object:
    flow = InstalledAppFlow.from_client_secrets_file(
        str(client_secrets_path), scopes=[DATA_API_SCOPE]
    )
    # The resulting credential, including any refresh token, stays in memory.
    return flow.run_local_server(
        host="localhost",
        port=8080,
        access_type="offline",
        prompt="consent",
    )


def fetch_youtube_metadata(
    channel_ids: Iterable,
    video_ids: Iterable,
    credential_path=None,
    client_secrets_path=None,
    interactive=False,
    service=None,
):
    """Fetch public names/titles in batches of at most 50 IDs."""
    channel_ids = _clean_ids(channel_ids)
    video_ids = _clean_ids(video_ids)
    if service is None:
        try:
            if interactive and credential_path is None:
                raise MetadataAuthorizationError("Browser authorization requested")
            if credential_path is None:
                raise MetadataAuthorizationError("No local credential configured")
            credentials = _pickle_credentials(credential_path)
        except (OSError, pickle.UnpicklingError, RefreshError, MetadataAuthorizationError) as error:
            if not interactive:
                raise MetadataAuthorizationError(
                    "YouTube metadata authorization failed. Use the browser authorization button; "
                    "the existing credential may be expired or revoked."
                ) from error
            if client_secrets_path is None:
                raise MetadataAuthorizationError(
                    "client_secrets.json is required for browser authorization."
                ) from error
            credentials = _browser_credentials(client_secrets_path)
        service = build("youtube", "v3", credentials=credentials, cache_discovery=False)

    channel_records = []
    for batch in _batches(channel_ids):
        response = service.channels().list(
            part="snippet", id=",".join(batch), maxResults=50
        ).execute()
        for item in response.get("items", []):
            snippet = item.get("snippet", {})
            channel_records.append(
                {
                    "channel_id": item.get("id", ""),
                    "channel_name": snippet.get("title") or item.get("id", ""),
                    "channel_handle": snippet.get("customUrl", ""),
                }
            )

    video_records = []
    for batch in _batches(video_ids):
        response = service.videos().list(
            part="snippet", id=",".join(batch), maxResults=50
        ).execute()
        for item in response.get("items", []):
            snippet = item.get("snippet", {})
            video_records.append(
                {
                    "video_id": item.get("id", ""),
                    "video_title": snippet.get("title") or "",
                    "channel_id": snippet.get("channelId", ""),
                    "channel_name": snippet.get("channelTitle", ""),
                }
            )

    channels = pd.DataFrame(channel_records, columns=CHANNEL_COLUMNS)
    videos = pd.DataFrame(video_records, columns=VIDEO_COLUMNS)
    return channels, videos


def save_youtube_metadata(cache_dir, channels: pd.DataFrame, videos: pd.DataFrame):
    """Save public metadata only, never credentials or API responses with tokens."""
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "channels": channels.reindex(columns=CHANNEL_COLUMNS)
        .where(lambda frame: frame.notna(), None)
        .to_dict("records"),
        "videos": videos.reindex(columns=VIDEO_COLUMNS)
        .where(lambda frame: frame.notna(), None)
        .to_dict("records"),
    }
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=cache_path, delete=False
    ) as handle:
        json.dump(payload, handle, indent=2)
        temporary_path = Path(handle.name)
    temporary_path.replace(cache_path / METADATA_FILENAME)
    return payload


def load_youtube_metadata(cache_dir):
    path = Path(cache_dir) / METADATA_FILENAME
    if not path.exists():
        return _empty_channels(), _empty_videos(), {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    channels = pd.DataFrame(payload.get("channels", []), columns=CHANNEL_COLUMNS)
    videos = pd.DataFrame(payload.get("videos", []), columns=VIDEO_COLUMNS)
    return channels, videos, payload


def enrich_frame(
    frame: pd.DataFrame,
    channels: pd.DataFrame,
    videos: pd.DataFrame,
    local_titles: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Add display labels without changing the cached raw report rows."""
    work = frame.copy()
    for column in [
        "channel_name",
        "channel_handle",
        "video_title",
        "video_label",
        "video_channel_id",
        "video_channel_name",
    ]:
        if column in work.columns:
            work = work.drop(columns=column)
    if "channel_id" not in work.columns:
        work["channel_id"] = ""
    if "video_id" not in work.columns:
        work["video_id"] = ""

    if channels.empty and not videos.empty:
        channels = videos[["channel_id", "channel_name"]].drop_duplicates("channel_id")
        channels["channel_handle"] = ""
    if not channels.empty:
        channel_metadata = channels.reindex(columns=CHANNEL_COLUMNS).drop_duplicates(
            "channel_id"
        )
        work = work.merge(channel_metadata, on="channel_id", how="left")
    else:
        work["channel_name"] = pd.NA
        work["channel_handle"] = ""

    if not videos.empty:
        video_metadata = videos.reindex(columns=VIDEO_COLUMNS).rename(
            columns={"channel_id": "video_channel_id", "channel_name": "video_channel_name"}
        )
        work = work.merge(
            video_metadata.drop_duplicates("video_id"), on="video_id", how="left"
        )
    else:
        work["video_title"] = pd.NA
        work["video_channel_id"] = pd.NA
        work["video_channel_name"] = pd.NA

    if local_titles is not None and not local_titles.empty:
        local = local_titles.rename(columns={"video_title": "video_title_local"})
        work = work.merge(
            local[["video_id", "video_title_local"]].drop_duplicates("video_id"),
            on="video_id",
            how="left",
        )
        work["video_title"] = work["video_title"].combine_first(
            work["video_title_local"]
        )
        work = work.drop(columns="video_title_local")

    work["channel_name"] = work["channel_name"].fillna(work["channel_id"])
    work.loc[work["channel_name"].astype(str).str.strip() == "", "channel_name"] = (
        work.loc[work["channel_name"].astype(str).str.strip() == "", "channel_id"]
    )
    missing_video = work["video_id"].isna() | work["video_id"].astype(str).str.strip().str.lower().isin(
        MISSING_ID_VALUES
    )
    work["video_title"] = work["video_title"].fillna("")
    work.loc[missing_video, "video_title"] = "(no video ID)"
    work.loc[~missing_video & (work["video_title"] == ""), "video_title"] = (
        "(title unavailable)"
    )
    work["video_label"] = work["video_title"]
    work.loc[work["video_title"] == "(title unavailable)", "video_label"] = (
        work.loc[work["video_title"] == "(title unavailable)", "video_id"]
        + " (title unavailable)"
    )
    return work
