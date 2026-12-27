"""Create the six additional DynamoDB report tables, skipping any that exist.

Run from the repo root with AWS credentials configured:

    python create_tables.py            # create missing tables
    python create_tables.py --dry-run  # print planned tables, no AWS calls

Schema matches the existing report tables (verified via DescribeTable):
composite_key (S) as hash key, createTime (S) as range key, on-demand billing.
The Lambda role already grants AmazonDynamoDBFullAccess, so no IAM change is
needed. Safe to re-run: existing tables are skipped.
"""

import argparse

import boto3
from botocore.exceptions import ClientError

DEFAULT_REGION = "eu-central-1"

REPORT_TABLES = [
    "channel_reach_basic_a1",
    "channel_reach_combined_a1",
    "channel_cards_a1",
    "channel_end_screens_a1",
    "channel_province_a3",
    "channel_subtitles_a3",
]


def table_spec(name):
    return {
        "TableName": name,
        "KeySchema": [
            {"AttributeName": "composite_key", "KeyType": "HASH"},
            {"AttributeName": "createTime", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "composite_key", "AttributeType": "S"},
            {"AttributeName": "createTime", "AttributeType": "S"},
        ],
        "BillingMode": "PAY_PER_REQUEST",
    }


def ensure_tables(dynamodb, table_names=REPORT_TABLES):
    """Create each missing table; return (created, skipped) name lists."""
    created, skipped = [], []
    for name in table_names:
        try:
            dynamodb.describe_table(TableName=name)
            skipped.append(name)
            continue
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
        dynamodb.create_table(**table_spec(name))
        created.append(name)
    return created, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", default=DEFAULT_REGION)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the planned tables without calling AWS",
    )
    args = parser.parse_args()

    if args.dry_run:
        for name in REPORT_TABLES:
            print(f"would create {name} in {args.region}")
        return

    dynamodb = boto3.client("dynamodb", region_name=args.region)
    created, skipped = ensure_tables(dynamodb)
    for name in created:
        print(f"{name}: created")
    for name in skipped:
        print(f"{name}: already exists, skipped")
    if not created:
        print("All report tables already exist; nothing to do.")


if __name__ == "__main__":
    main()
