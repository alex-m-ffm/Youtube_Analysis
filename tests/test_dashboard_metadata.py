import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from dashboard.analytics import prepare_report_rows
from dashboard.metadata import (
    enrich_frame,
    fetch_youtube_metadata,
    load_youtube_metadata,
    save_youtube_metadata,
)


class FakeRequest:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return self.response


class FakeResource:
    def __init__(self, kind):
        self.kind = kind
        self.calls = []

    def list(self, **kwargs):
        self.calls.append(kwargs)
        ids = kwargs["id"].split(",")
        if self.kind == "channels":
            items = [
                {
                    "id": value,
                    "snippet": {
                        "title": f"Channel {value}",
                        "customUrl": f"@{value}",
                    },
                }
                for value in ids
            ]
        else:
            items = [
                {
                    "id": value,
                    "snippet": {
                        "title": f"Video {value}",
                        "channelId": "channel-1",
                        "channelTitle": "Channel One",
                    },
                }
                for value in ids
            ]
        return FakeRequest({"items": items})


class FakeService:
    def __init__(self):
        self.channel_resource = FakeResource("channels")
        self.video_resource = FakeResource("videos")

    def channels(self):
        return self.channel_resource

    def videos(self):
        return self.video_resource


class DashboardMetadataTests(unittest.TestCase):
    def test_fetch_batches_ids_and_returns_public_metadata(self):
        service = FakeService()
        channel_ids = [f"channel-{index}" for index in range(51)]
        channels, videos = fetch_youtube_metadata(
            channel_ids, ["video-1"], service=service
        )

        self.assertEqual(len(service.channel_resource.calls), 2)
        self.assertEqual(len(channels), 51)
        self.assertEqual(videos.loc[0, "video_title"], "Video video-1")
        self.assertLessEqual(
            max(len(call["id"].split(",")) for call in service.channel_resource.calls),
            50,
        )

    def test_enrichment_uses_api_then_local_fallback_and_labels_missing_ids(self):
        frame = pd.DataFrame(
            {
                "channel_id": ["channel-1", "channel-1", "channel-2", "channel-3", "channel-3"],
                "video_id": ["video-1", "video-2", "nan", "video-4", "video-5"],
            }
        )
        channels = pd.DataFrame(
            [
                {"channel_id": "channel-1", "channel_name": "Channel One", "channel_handle": "@one"},
                {"channel_id": "channel-2", "channel_name": "Channel Two", "channel_handle": "@two"},
            ]
        )
        videos = pd.DataFrame(
            [
                {
                    "video_id": "video-1",
                    "video_title": "API title",
                    "channel_id": "channel-1",
                    "channel_name": "Channel One",
                }
            ]
        )
        local = pd.DataFrame(
            {
                "video_id": ["video-2", "video-4"],
                "video_title": ["Local title", "Local four"],
            }
        )

        result = enrich_frame(frame, channels, videos, local).set_index("video_id")

        self.assertEqual(result.loc["video-1", "video_title"], "API title")
        self.assertEqual(result.loc["video-2", "video_title"], "Local title")
        self.assertEqual(result.loc["video-4", "video_title"], "Local four")
        self.assertEqual(result.loc["video-5", "video_title"], "(title unavailable)")
        self.assertEqual(result.loc["nan", "video_title"], "(no video ID)")
        self.assertEqual(result.loc["video-5", "channel_name"], "channel-3")

    def test_metadata_cache_contains_only_public_fields(self):
        channels = pd.DataFrame(
            [{"channel_id": "channel-1", "channel_name": "Channel One", "channel_handle": "@one"}]
        )
        videos = pd.DataFrame(
            [
                {
                    "video_id": "video-1",
                    "video_title": "Video One",
                    "channel_id": "channel-1",
                    "channel_name": "Channel One",
                }
            ]
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            save_youtube_metadata(temp_dir, channels, videos)
            loaded_channels, loaded_videos, payload = load_youtube_metadata(temp_dir)
            raw = json.loads((Path(temp_dir) / "youtube_metadata.json").read_text())

            self.assertEqual(loaded_channels.loc[0, "channel_name"], "Channel One")
            self.assertEqual(loaded_videos.loc[0, "video_title"], "Video One")
            self.assertIn("fetched_at", payload)
            self.assertNotIn("token", raw)
            self.assertNotIn("refresh_token", raw)
            self.assertNotIn("client_secret", raw)

    def test_legacy_nan_video_id_is_normalized_before_deduplication(self):
        frame = pd.DataFrame(
            [
                {"video_id": "nan", "createTime": "2026-01-01T00:00:00Z"},
                {"video_id": "real-video", "createTime": "2026-01-01T00:00:00Z"},
            ]
        )
        result = prepare_report_rows(frame, "channel_basic_a2")
        self.assertEqual(set(result["video_id"]), {"", "real-video"})


if __name__ == "__main__":
    unittest.main()
