"""Authorize the YouTube Reporting API and print the token JSON for SSM."""

import argparse
import json
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow


SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--client-secrets",
        default="client_secrets.json",
        help="Path to the OAuth client secrets JSON file.",
    )
    parser.add_argument(
        "--output",
        default="youtube_token.json",
        help="Local output file for the authorized-user token JSON.",
    )
    args = parser.parse_args()

    flow = InstalledAppFlow.from_client_secrets_file(
        args.client_secrets,
        scopes=SCOPES,
    )
    credentials = flow.run_local_server(
        host="localhost",
        port=8080,
        access_type="offline",
        prompt="consent",
    )

    output_path = Path(args.output)
    output_path.write_text(credentials.to_json(), encoding="utf-8")
    print(f"Token written to {output_path.resolve()}")
    print("Copy the contents into the SSM SecureString parameter used by EventBridge.")


if __name__ == "__main__":
    main()