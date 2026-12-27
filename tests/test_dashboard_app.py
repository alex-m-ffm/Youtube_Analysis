import unittest

import pandas as pd

from dashboard.analytics import DIMENSION_COLUMNS, REPORT_TABLES
from dashboard.app import DIMENSION_LABELS, REPORT_LABELS, top_video_groups


class DashboardAppTests(unittest.TestCase):
    def test_top_videos_filters_one_or_multiple_countries_and_limits_results(self):
        rows = []
        for index in range(12):
            rows.append(
                {
                    "channel_id": "channel-us",
                    "channel_name": "US Channel",
                    "video_id": f"us-{index}",
                    "video_label": f"US Video {index}",
                    "country_code": "US",
                    "views": index + 1,
                }
            )
        for index in range(2):
            rows.append(
                {
                    "channel_id": "channel-de",
                    "channel_name": "German Channel",
                    "video_id": f"de-{index}",
                    "video_label": f"German Video {index}",
                    "country_code": "DE",
                    "views": 100 + index,
                }
            )
        rows.append(
            {
                "channel_id": "channel-us",
                "channel_name": "US Channel",
                "video_id": "",
                "video_label": "(no video ID)",
                "country_code": "US",
                "views": 999,
            }
        )
        frame = pd.DataFrame(rows)

        us_only = top_video_groups(frame, "views", ["US"])
        combined = top_video_groups(frame, "views", ["US", "DE"])

        self.assertEqual(len(us_only), 10)
        self.assertTrue(us_only["video_id"].str.startswith("us-").all())
        self.assertNotIn("", set(us_only["video_id"]))
        self.assertEqual(us_only["views"].tolist(), list(range(12, 2, -1)))
        self.assertEqual(len(combined), 10)
        self.assertEqual(set(combined["video_id"].head(2)), {"de-0", "de-1"})

    def test_labels_cover_all_registered_reports_and_dimensions(self):
        for table_name in REPORT_TABLES:
            self.assertIn(table_name, REPORT_LABELS)
        for columns in DIMENSION_COLUMNS.values():
            for column in columns:
                self.assertIn(column, DIMENSION_LABELS)


if __name__ == "__main__":
    unittest.main()
