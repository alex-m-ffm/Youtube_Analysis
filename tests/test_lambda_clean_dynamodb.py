import unittest
from unittest import mock

import lambda_clean_dynamodb as cleanup


def dynamodb_item(composite_key, create_time):
    return {
        "composite_key": {"S": composite_key},
        "createTime": {"S": create_time},
    }


class CleanupTests(unittest.TestCase):
    def test_scan_all_pages_follows_last_evaluated_key(self):
        dynamodb = mock.Mock()
        dynamodb.scan.side_effect = [
            {"Items": [{"id": 1}], "LastEvaluatedKey": {"id": 1}},
            {"Items": [{"id": 2}]},
        ]

        items = cleanup.scan_all_pages(
            dynamodb,
            "table",
            FilterExpression="test",
        )

        self.assertEqual(items, [{"id": 1}, {"id": 2}])
        self.assertEqual(dynamodb.scan.call_count, 2)
        self.assertEqual(
            dynamodb.scan.call_args_list[1].kwargs["ExclusiveStartKey"],
            {"id": 1},
        )

    def test_handler_deduplicates_items_found_on_later_pages(self):
        dynamodb = mock.Mock()
        dynamodb.scan.side_effect = [
            {
                "Items": [dynamodb_item("key-1", "2026-01-01T00:00:00Z")],
                "LastEvaluatedKey": {"composite_key": "key-1"},
            },
            {
                "Items": [
                    dynamodb_item("key-1", "2026-02-01T00:00:00Z"),
                    dynamodb_item("key-2", "2026-02-01T00:00:00Z"),
                ]
            },
        ]

        with mock.patch.object(cleanup.boto3, "client", return_value=dynamodb):
            result = cleanup.lambda_handler({"tables": ["table"]}, None)

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(dynamodb.scan.call_count, 2)
        dynamodb.delete_item.assert_called_once_with(
            TableName="table",
            Key={
                "composite_key": {"S": "key-1"},
                "createTime": {"S": "2026-01-01T00:00:00Z"},
            },
        )


if __name__ == "__main__":
    unittest.main()
