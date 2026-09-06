"""Compare the current YouTube Reporting API report types with a local snapshot."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build


SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly"]


def load_report_types(credentials):
    youtube_reporting = build("youtubereporting", "v1", credentials=credentials)
    response = youtube_reporting.reportTypes().list().execute()
    return {
        report_type["id"]: report_type
        for report_type in response.get("reportTypes", [])
    }


def load_snapshot(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("report_types", {})


def compare_report_types(previous, current):
    previous_ids = set(previous)
    current_ids = set(current)
    added = sorted(current_ids - previous_ids)
    removed = sorted(previous_ids - current_ids)
    changed = sorted(
        report_type_id
        for report_type_id in previous_ids & current_ids
        if previous[report_type_id] != current[report_type_id]
    )
    return added, removed, changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", default="youtube_token.json")
    parser.add_argument("--snapshot", default="youtube_report_types.json")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report changes without updating the snapshot.",
    )
    args = parser.parse_args()

    token_path = Path(args.token)
    snapshot_path = Path(args.snapshot)
    credentials = Credentials.from_authorized_user_file(token_path, SCOPES)
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        token_path.write_text(credentials.to_json(), encoding="utf-8")

    current = load_report_types(credentials)
    previous = load_snapshot(snapshot_path)
    added, removed, changed = compare_report_types(previous, current)

    if not previous:
        print(f"No previous snapshot found. Found {len(current)} report types.")
    else:
        print(f"Added: {len(added)}")
        for report_type_id in added:
            print(f"  + {report_type_id}")
        print(f"Removed: {len(removed)}")
        for report_type_id in removed:
            print(f"  - {report_type_id}")
        print(f"Changed: {len(changed)}")
        for report_type_id in changed:
            print(f"  * {report_type_id}")

    if not args.check:
        snapshot = {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "report_types": current,
        }
        snapshot_path.write_text(
            json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Snapshot written to {snapshot_path.resolve()}")


if __name__ == "__main__":
    main()