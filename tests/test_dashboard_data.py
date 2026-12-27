import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from dashboard.data import export_cache, load_cache, scan_table


class FakeTable:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def scan(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages[len(self.calls) - 1]


class FakeDynamoDB:
    def __init__(self, tables):
        self.tables = tables

    def Table(self, name):
        return self.tables[name]


class DashboardDataTests(unittest.TestCase):
    def test_scan_table_follows_pagination(self):
        table = FakeTable(
            [
                {"Items": [{"id": "one"}], "LastEvaluatedKey": {"id": "one"}},
                {"Items": [{"id": "two"}]},
            ]
        )
        dynamodb = FakeDynamoDB({"reports": table})

        items = scan_table("reports", dynamodb=dynamodb)

        self.assertEqual([item["id"] for item in items], ["one", "two"])
        self.assertEqual(table.calls[1]["ExclusiveStartKey"], {"id": "one"})

    def test_cache_round_trip_converts_decimals_and_drops_download_urls(self):
        basic = FakeTable(
            [
                {
                    "Items": [
                        {
                            "composite_key": "key",
                            "createTime": "2026-01-02T00:00:00Z",
                            "views": Decimal("10"),
                            "watch_time_minutes": Decimal("1.25"),
                        }
                    ]
                }
            ]
        )
        reports = FakeTable(
            [
                {
                    "Items": [
                        {
                            "id": "report-1",
                            "status": "loaded",
                            "downloadUrl": "https://example.invalid/signed",
                        }
                    ]
                }
            ]
        )
        dynamodb = FakeDynamoDB(
            {"channel_basic_a2": basic, "reports": reports}
        )
        table_names = ("channel_basic_a2", "reports")

        with tempfile.TemporaryDirectory() as temp_dir:
            metadata = export_cache(
                temp_dir, dynamodb=dynamodb, table_names=table_names
            )
            tables, loaded_metadata = load_cache(temp_dir, table_names)

            self.assertEqual(metadata["tables"]["channel_basic_a2"]["rows"], 1)
            self.assertEqual(loaded_metadata["region"], "eu-central-1")
            self.assertEqual(tables["channel_basic_a2"].loc[0, "views"], 10)
            self.assertEqual(
                tables["channel_basic_a2"].loc[0, "watch_time_minutes"], 1.25
            )
            self.assertNotIn("downloadUrl", tables["reports"].columns)
            self.assertTrue((Path(temp_dir) / "metadata.json").exists())

    def test_empty_table_can_be_cached_and_loaded(self):
        table = FakeTable([{"Items": []}])
        dynamodb = FakeDynamoDB({"reports": table})
        with tempfile.TemporaryDirectory() as temp_dir:
            export_cache(temp_dir, dynamodb=dynamodb, table_names=("reports",))
            tables, _ = load_cache(temp_dir, ("reports",))
            self.assertTrue(tables["reports"].empty)

    def test_missing_cache_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(FileNotFoundError, "Refresh from DynamoDB"):
                load_cache(temp_dir, ("reports",))


if __name__ == "__main__":
    unittest.main()
