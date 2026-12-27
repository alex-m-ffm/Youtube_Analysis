import unittest
from unittest import mock

from botocore.exceptions import ClientError

import create_tables


class FakeDynamoDB:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.created = []

    def describe_table(self, TableName):
        if TableName not in self.existing:
            raise ClientError(
                {"Error": {"Code": "ResourceNotFoundException", "Message": "not found"}},
                "DescribeTable",
            )
        return {"Table": {"TableName": TableName}}

    def create_table(self, **spec):
        self.created.append(spec)
        return {"TableDescription": {"TableName": spec["TableName"], "TableStatus": "CREATING"}}


class CreateTablesTests(unittest.TestCase):
    def test_creates_missing_tables_with_report_table_schema(self):
        dynamodb = FakeDynamoDB()

        created, skipped = create_tables.ensure_tables(dynamodb)

        self.assertEqual(created, create_tables.REPORT_TABLES)
        self.assertEqual(skipped, [])
        self.assertEqual(len(dynamodb.created), 6)
        for spec in dynamodb.created:
            self.assertEqual(spec["BillingMode"], "PAY_PER_REQUEST")
            self.assertEqual(
                spec["KeySchema"],
                [
                    {"AttributeName": "composite_key", "KeyType": "HASH"},
                    {"AttributeName": "createTime", "KeyType": "RANGE"},
                ],
            )
            self.assertEqual(
                spec["AttributeDefinitions"],
                [
                    {"AttributeName": "composite_key", "AttributeType": "S"},
                    {"AttributeName": "createTime", "AttributeType": "S"},
                ],
            )

    def test_existing_tables_are_skipped(self):
        existing = {"channel_cards_a1", "channel_province_a3"}
        dynamodb = FakeDynamoDB(existing=existing)

        created, skipped = create_tables.ensure_tables(dynamodb)

        self.assertEqual(set(skipped), existing)
        self.assertEqual(len(created), 4)
        self.assertNotIn("channel_cards_a1", [s["TableName"] for s in dynamodb.created])
        self.assertNotIn("channel_province_a3", [s["TableName"] for s in dynamodb.created])

    def test_unexpected_describe_error_is_raised(self):
        class BrokenDynamoDB(FakeDynamoDB):
            def describe_table(self, TableName):
                raise ClientError(
                    {"Error": {"Code": "AccessDeniedException", "Message": "denied"}},
                    "DescribeTable",
                )

        with self.assertRaises(ClientError):
            create_tables.ensure_tables(BrokenDynamoDB())

    def test_dry_run_makes_no_aws_calls(self):
        with mock.patch("boto3.client") as client_factory:
            with mock.patch("sys.argv", ["create_tables.py", "--dry-run"]):
                create_tables.main()
        client_factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
