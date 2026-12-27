import unittest

import pandas as pd

from dashboard.display import (
    hover_fields,
    human_breakdown_table,
    metric_bar_chart,
    metric_country_map,
    metric_line_chart,
    selection_values,
    with_video_urls,
    youtube_video_url,
)


class DashboardDisplayTests(unittest.TestCase):
    def test_bar_categories_use_global_metric_order_not_colour_groups(self):
        frame = pd.DataFrame(
            {
                "country_name": ["Europe A", "Americas A", "Europe B", "Americas B"],
                "region": ["Europe", "Americas", "Europe", "Americas"],
                "views": [20, 100, 50, 10],
            }
        )

        figure = metric_bar_chart(
            frame,
            metric="views",
            label_column="country_name",
            color="region",
            label_name="Country",
        )

        self.assertEqual(
            list(figure.layout.yaxis.categoryarray),
            ["Americas B", "Europe A", "Europe B", "Americas A"],
        )
        hover = figure.data[0].hovertemplate
        self.assertIn("Country", hover)
        self.assertIn("Region", hover)
        self.assertIn("Views", hover)
        self.assertNotIn("country_code", hover)
        self.assertNotIn("channel_id", hover)

    def test_hover_fields_exclude_raw_ids_and_duplicate_titles(self):
        frame = pd.DataFrame(
            {
                "channel_id": ["channel-1"],
                "channel_name": ["Channel One"],
                "video_id": ["video-1"],
                "video_title": ["Video One"],
                "video_label": ["Video One"],
                "country_code": ["US"],
                "country_name": ["United States"],
                "region": ["Americas"],
            }
        )
        self.assertEqual(
            set(hover_fields(frame)),
            {"channel_name", "video_label", "country_name", "region"},
        )

    def test_video_table_has_only_human_labels_and_metric(self):
        frame = pd.DataFrame(
            {
                "channel_id": ["channel-1", "channel-2"],
                "channel_name": ["Channel One", "Channel Two"],
                "video_id": ["video-1", "video-2"],
                "video_title": ["Video One", "Video Two"],
                "video_label": ["Video One", "Video Two"],
                "views": [10, 30],
            }
        )
        table = human_breakdown_table(frame, "video_id", "video_label", "views")
        self.assertEqual(table.columns.tolist(), ["video_label", "channel_name", "views"])
        self.assertEqual(table["views"].tolist(), [30, 10])

    def test_line_hover_uses_human_labels(self):
        frame = pd.DataFrame(
            {
                "date": ["2026-01-01", "2026-01-02"],
                "channel_name": ["Channel One", "Channel One"],
                "video_label": ["Video One", "Video One"],
                "views": [10, 20],
            }
        )
        figure = metric_line_chart(frame, "date", "views")
        hover = figure.data[0].hovertemplate
        self.assertIn("Channel", hover)
        self.assertIn("Video", hover)
        self.assertNotIn("channel_id", hover)
        self.assertNotIn("video_id", hover)

    def test_video_urls_are_canonical_encoded_and_optional(self):
        self.assertEqual(
            youtube_video_url("abc 123"),
            "https://www.youtube.com/watch?v=abc%20123",
        )
        for missing in [None, "", "nan", "None", float("nan")]:
            self.assertIsNone(youtube_video_url(missing))

    def test_video_bar_has_dynamic_height_and_hover_link(self):
        frame = pd.DataFrame(
            {
                "video_id": [f"video-{index}" for index in range(20)],
                "video_label": [f"Video {index}" for index in range(20)],
                "channel_name": ["Channel One"] * 20,
                "views": list(range(20)),
            }
        )
        figure = metric_bar_chart(
            with_video_urls(frame),
            metric="views",
            label_column="video_label",
        )
        self.assertEqual(figure.layout.height, 940)
        self.assertTrue(figure.layout.yaxis.automargin)
        hover = figure.data[0].hovertemplate
        self.assertIn("<a href=", hover)
        self.assertIn("Open video", hover)
        self.assertIn("https://www.youtube.com/watch?v=video-0", str(figure.data[0].customdata))
        self.assertNotIn("video_id", hover)

    def test_small_video_bar_has_readable_minimum_height(self):
        frame = pd.DataFrame(
            {
                "video_id": ["video-1"],
                "video_label": ["Video One"],
                "views": [10],
            }
        )
        figure = metric_bar_chart(frame, "views", "video_label")
        self.assertEqual(figure.layout.height, 500)

    def test_video_table_can_expose_a_link_column_without_raw_ids(self):
        frame = with_video_urls(
            pd.DataFrame(
                {
                    "channel_id": ["channel-1"],
                    "channel_name": ["Channel One"],
                    "video_id": ["video-1"],
                    "video_label": ["Video One"],
                    "views": [10],
                }
            )
        )
        table = human_breakdown_table(frame, "video_id", "video_label", "views")
        self.assertEqual(
            table.columns.tolist(),
            ["video_label", "channel_name", "views", "video_url"],
        )
        self.assertNotIn("video_id", table.columns)
        self.assertEqual(
            table.iloc[0]["video_url"],
            "https://www.youtube.com/watch?v=video-1",
        )

    def test_country_map_uses_iso3_metric_colours_and_human_hover(self):
        frame = pd.DataFrame(
            {
                "country_iso3": ["USA", "DEU", ""],
                "country_code": ["US", "DE", "ZZ"],
                "country_name": ["United States", "Germany", "Unknown"],
                "region": ["Americas", "Europe", "Unknown / not disclosed"],
                "views": [100, 50, 25],
            }
        )

        figure = metric_country_map(
            frame,
            "views",
            title="Views by country",
            selection_column="country_code",
        )

        self.assertIsNotNone(figure)
        self.assertEqual(figure.data[0].type, "choropleth")
        self.assertEqual(figure.data[0].locationmode, "ISO-3")
        self.assertEqual(list(figure.data[0].locations), ["USA", "DEU"])
        self.assertEqual(list(figure.data[0].z), [100, 50])
        self.assertIn("US", str(figure.data[0].customdata))
        self.assertIn("DE", str(figure.data[0].customdata))
        self.assertEqual(figure.layout.height, 600)
        hover = figure.data[0].hovertemplate
        self.assertIn("Country", hover)
        self.assertIn("Region", hover)
        self.assertIn("Views", hover)
        self.assertNotIn("country_iso3", hover)
        self.assertNotIn("country_code", hover)

    def test_country_map_returns_none_when_no_country_is_mappable(self):
        frame = pd.DataFrame(
            {
                "country_iso3": ["", "ZZ", "not found"],
                "country_name": ["Unknown", "Unknown", "Unknown"],
                "views": [10, 20, 30],
            }
        )
        self.assertIsNone(metric_country_map(frame, "views"))

    def test_visible_colours_rebuild_axis_height_and_legend_behavior(self):
        frame = pd.DataFrame(
            {
                "country_code": [f"C{index}" for index in range(20)],
                "country_name": [f"Country {index}" for index in range(20)],
                "region": ["Europe"] * 10 + ["Americas"] * 10,
                "views": list(range(20)),
            }
        )
        full = metric_bar_chart(
            frame, "views", "country_name", color="region"
        )
        filtered = metric_bar_chart(
            frame,
            "views",
            "country_name",
            color="region",
            visible_colors=["Europe"],
            legend_clickable=False,
            selection_column="country_code",
        )

        self.assertEqual(full.layout.height, 940)
        self.assertEqual(filtered.layout.height, 560)
        self.assertEqual(len(filtered.layout.yaxis.categoryarray), 10)
        self.assertNotIn("Country 10", filtered.layout.yaxis.categoryarray)
        self.assertTrue(filtered.layout.yaxis.autorange)
        self.assertFalse(filtered.layout.legend.itemclick)
        self.assertFalse(filtered.layout.legend.itemdoubleclick)
        self.assertIn("C0", str(filtered.data[0].customdata))
        self.assertNotIn("country_code", filtered.data[0].hovertemplate)

    def test_selection_values_extracts_hidden_country_codes(self):
        event = {
            "selection": {
                "points": [
                    {"customdata": ["United States", "US"]},
                    {"customdata": ["Germany", "DE"]},
                    {"customdata": {"country_code": "FR"}},
                    {"customdata": []},
                    {"customdata": ["Unknown", None]},
                ]
            }
        }
        self.assertEqual(selection_values(event), ["DE", "FR", "US"])
        self.assertEqual(selection_values(None), [])


if __name__ == "__main__":
    unittest.main()
