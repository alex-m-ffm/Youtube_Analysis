import unittest
from datetime import date

import pandas as pd

from dashboard.analytics import (
    common_additive_metrics,
    decode_dimension,
    demographic_coverage,
    filter_rows,
    prepare_report_rows,
    reconcile_additive,
    weighted_average,
)
from dashboard.analytics import (
    DEFAULT_REPORT_TYPES,
    DIMENSION_COLUMNS,
    REPORT_KEY_COLUMNS,
    REPORT_TABLES,
)
from dashboard.data import REPORT_TABLES as DATA_REPORT_TABLES


def basic_row(**overrides):
    row = {
        "account": "AlexM",
        "report_type_id": "channel_basic_a3",
        "date": "2026-01-01T00:00:00Z",
        "channel_id": "channel-1",
        "video_id": "video-1",
        "live_or_on_demand": "",
        "subscribed_status": "",
        "country_code": "US",
        "createTime": "2026-01-02T00:00:00Z",
        "views": 10,
        "watch_time_minutes": 5.0,
    }
    row.update(overrides)
    return row


class DashboardAnalyticsTests(unittest.TestCase):
    def test_latest_revision_is_kept_per_account(self):
        frame = pd.DataFrame(
            [
                basic_row(createTime="2026-01-02T00:00:00Z", views=10),
                basic_row(createTime="2026-01-03T00:00:00Z", views=25),
                basic_row(account="FD", createTime="2026-01-02T00:00:00Z", views=7),
            ]
        )

        latest = prepare_report_rows(frame, "channel_basic_a2")

        self.assertEqual(len(latest), 2)
        alex = latest[latest["account"] == "AlexM"].iloc[0]
        fd = latest[latest["account"] == "FD"].iloc[0]
        self.assertEqual(alex["views"], 25)
        self.assertEqual(fd["views"], 7)

    def test_empty_account_selection_returns_no_rows(self):
        frame = pd.DataFrame([basic_row()])
        self.assertTrue(filter_rows(frame, accounts=[]).empty)

    def test_date_filter_is_inclusive(self):
        frame = pd.DataFrame(
            [
                basic_row(date="2026-01-01T00:00:00Z"),
                basic_row(date="2026-01-02T00:00:00Z", video_id="video-2"),
                basic_row(date="2026-01-03T00:00:00Z", video_id="video-3"),
            ]
        )
        filtered = filter_rows(
            frame, start_date=date(2026, 1, 2), end_date=date(2026, 1, 2)
        )
        self.assertEqual(filtered["video_id"].tolist(), ["video-2"])

    def test_country_filter_is_case_insensitive_and_empty_selection_is_empty(self):
        frame = pd.DataFrame(
            [
                basic_row(country_code="US", video_id="video-us"),
                basic_row(country_code="DE", video_id="video-de"),
                basic_row(country_code="US", video_id="video-us-2"),
            ]
        )

        filtered = filter_rows(frame, country_codes=["de"])

        self.assertEqual(filtered["video_id"].tolist(), ["video-de"])
        self.assertTrue(filter_rows(frame, country_codes=[]).empty)

    def test_reconciliation_uses_additive_metrics_and_calculates_difference(self):
        basic = pd.DataFrame(
            [{"views": 100, "watch_time_minutes": 10, "average_view_duration_seconds": 20}]
        )
        detail = pd.DataFrame(
            [
                {"views": 60, "watch_time_minutes": 4, "average_view_duration_seconds": 10},
                {"views": 30, "watch_time_minutes": 5, "average_view_duration_seconds": 30},
            ]
        )

        self.assertNotIn(
            "average_view_duration_seconds", common_additive_metrics(basic, detail)
        )
        result = reconcile_additive(basic, detail).set_index("metric")
        self.assertEqual(result.loc["views", "basic_total"], 100)
        self.assertEqual(result.loc["views", "detail_total"], 90)
        self.assertEqual(result.loc["views", "difference"], -10)
        self.assertEqual(result.loc["views", "difference_pct"], -10)
        self.assertEqual(result.loc["views", "basic_rows"], 1)
        self.assertEqual(result.loc["views", "detail_rows"], 2)

    def test_average_duration_is_weighted_by_views(self):
        frame = pd.DataFrame(
            [
                {"average_view_duration_seconds": 10, "views": 100},
                {"average_view_duration_seconds": 20, "views": 300},
            ]
        )
        self.assertEqual(
            weighted_average(frame, "average_view_duration_seconds"), 17.5
        )

    def test_demographic_coverage_flags_incomplete_groups(self):
        frame = pd.DataFrame(
            [
                basic_row(age_group="18-24", gender="female", views_percentage=60),
                basic_row(age_group="25-34", gender="male", views_percentage=40),
                basic_row(
                    date="2026-01-02T00:00:00Z",
                    age_group="18-24",
                    gender="female",
                    views_percentage=50,
                ),
            ]
        )
        coverage = demographic_coverage(frame).sort_values("date")
        self.assertEqual(coverage["views_percentage"].tolist(), [100, 50])
        self.assertEqual(coverage["within_99_101_pct"].tolist(), [True, False])

    def test_mapping_adds_readable_dimension_labels(self):
        frame = pd.DataFrame({"device_type": [101, 102, 999]})
        mapping = pd.DataFrame(
            {"id": [101, 102], "name": ["Computer", "TV"]}
        )
        decoded = decode_dimension(frame, "device_type", mapping)
        self.assertEqual(
            decoded["device_type_label"].tolist(), ["Computer", "TV", "999"]
        )

    def test_report_registry_is_consistent_across_modules(self):
        self.assertEqual(tuple(DATA_REPORT_TABLES), tuple(REPORT_TABLES))
        for table_name in REPORT_TABLES:
            self.assertIn(table_name, REPORT_KEY_COLUMNS)
            self.assertIn(table_name, DIMENSION_COLUMNS)
            self.assertIn(table_name, DEFAULT_REPORT_TYPES)
            self.assertIn("date", REPORT_KEY_COLUMNS[table_name])

    def test_prepare_report_rows_supports_reach_reports_without_country_dimensions(self):
        frame = pd.DataFrame(
            [
                {
                    "account": "AlexM",
                    "report_type_id": "channel_reach_basic_a1",
                    "date": "2026-01-01T00:00:00Z",
                    "channel_id": "channel-1",
                    "video_id": "video-1",
                    "createTime": "2026-01-02T00:00:00Z",
                    "video_thumbnail_impressions": 100,
                },
                {
                    "account": "AlexM",
                    "report_type_id": "channel_reach_basic_a1",
                    "date": "2026-01-01T00:00:00Z",
                    "channel_id": "channel-1",
                    "video_id": "video-1",
                    "createTime": "2026-01-03T00:00:00Z",
                    "video_thumbnail_impressions": 150,
                },
            ]
        )

        latest = prepare_report_rows(frame, "channel_reach_basic_a1")

        self.assertEqual(len(latest), 1)
        self.assertEqual(latest.iloc[0]["video_thumbnail_impressions"], 150)

    def test_prepare_report_rows_keeps_cards_with_distinct_card_ids(self):
        base = {
            "account": "AlexM",
            "report_type_id": "channel_cards_a1",
            "date": "2026-01-01T00:00:00Z",
            "channel_id": "channel-1",
            "video_id": "video-1",
            "live_or_on_demand": "",
            "subscribed_status": "",
            "country_code": "US",
            "card_type": "1",
            "createTime": "2026-01-02T00:00:00Z",
            "card_impressions": 10,
        }
        frame = pd.DataFrame(
            [
                {**base, "card_id": "card-a"},
                {**base, "card_id": "card-b"},
                {**base, "card_id": "card-a", "createTime": "2026-01-03T00:00:00Z", "card_impressions": 12},
            ]
        )

        latest = prepare_report_rows(frame, "channel_cards_a1")

        self.assertEqual(len(latest), 2)
        card_a = latest[latest["card_id"] == "card-a"].iloc[0]
        self.assertEqual(card_a["card_impressions"], 12)


if __name__ == "__main__":
    unittest.main()
