import json
import os
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from googleapiclient.errors import HttpError
import pandas as pd

import lambda_function as lf


class FakeResponse:
    def __init__(self, status, headers=None):
        self.status = status
        self.reason = f"HTTP {status}"
        self.headers = {key.lower(): value for key, value in (headers or {}).items()}

    def get(self, key, default=None):
        return self.headers.get(key.lower(), default)


def make_http_error(status, reasons=None, retry_after=None):
    body = {
        "error": {
            "message": f"HTTP {status}",
            "errors": [{"reason": reason} for reason in (reasons or [])],
        }
    }
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    return HttpError(
        FakeResponse(status, headers),
        json.dumps(body).encode("utf-8"),
        uri="https://example.invalid",
    )


class FakeRequest:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def execute(self):
        self.calls += 1
        if not self.outcomes:
            raise AssertionError("No fake outcome configured")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeTable:
    def __init__(self, owner, name):
        self.owner = owner
        self.name = name
        self.items = []

    def put_item(self, Item):
        self.items.append(dict(Item))
        if self.name == "reports":
            self.owner.existing_ids.add(Item["id"])


class FakeDynamoDB:
    def __init__(self, existing_ids=None):
        self.existing_ids = set(existing_ids or [])
        self.tables = {}
        self.batch_calls = []
        self.write_calls = []

    def Table(self, name):
        if name not in self.tables:
            self.tables[name] = FakeTable(self, name)
        return self.tables[name]

    def batch_get_item(self, RequestItems):
        keys = RequestItems["reports"]["Keys"]
        self.batch_calls.append(keys)
        return {
            "Responses": {
                "reports": [
                    {"id": key["id"]}
                    for key in keys
                    if key["id"] in self.existing_ids
                ]
            }
        }

    def batch_write_item(self, RequestItems):
        self.write_calls.append(RequestItems)
        for table_name, requests in RequestItems.items():
            for request in requests:
                self.Table(table_name).put_item(Item=request["PutRequest"]["Item"])
        return {"UnprocessedItems": {}}


class RecordingMetrics:
    def __init__(self):
        self.events = []

    def emit(self, metric_name, value, account, report_type_id=None):
        self.events.append(
            {
                "metric_name": metric_name,
                "value": value,
                "account": account,
                "report_type_id": report_type_id,
            }
        )


def make_report(report_id="report-1"):
    return {
        "id": report_id,
        "jobId": "job-1",
        "createTime": "2026-12-18T00:00:00Z",
        "downloadUrl": "https://example.invalid/report",
    }


def csv_download(content):
    def download(youtube_reporting, report_url, local_file, retrier):
        Path(local_file).write_text(content, encoding="utf-8")

    return download


def job_params(report_type_id):
    return {
        "report_type_id": report_type_id,
        "table_name": "data",
        "composite_key_cols": ["date", "channel_id", "video_id"],
        "decimal_cols": ["watch_time_minutes"],
    }


class RetryTests(unittest.TestCase):
    def test_transient_http_errors_use_bounded_backoff(self):
        sleeps = []
        request = FakeRequest(
            [make_http_error(500), make_http_error(429), {"ok": True}]
        )
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)

        result = retrier.call(request.execute, "test request")

        self.assertEqual(result, {"ok": True})
        self.assertEqual(request.calls, 3)
        self.assertEqual(sleeps, [1, 2])

    def test_permanent_http_error_is_not_retried(self):
        sleeps = []
        request = FakeRequest([make_http_error(400)])
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)

        with self.assertRaises(HttpError):
            retrier.call(request.execute, "test request")

        self.assertEqual(request.calls, 1)
        self.assertEqual(sleeps, [])

    def test_retry_attempts_are_bounded(self):
        sleeps = []
        request = FakeRequest(
            [make_http_error(500), make_http_error(500), make_http_error(500)]
        )
        retrier = lf.Retrier(
            max_attempts=2,
            sleep=sleeps.append,
            jitter=lambda delay: delay,
        )

        with self.assertRaises(HttpError):
            retrier.call(request.execute, "test request")

        self.assertEqual(request.calls, 2)
        self.assertEqual(sleeps, [1])

    def test_retry_after_header_is_respected(self):
        sleeps = []
        request = FakeRequest(
            [make_http_error(429, retry_after=5), {"ok": True}]
        )
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)

        retrier.call(request.execute, "test request")

        self.assertEqual(sleeps, [5])

    def test_rate_limited_403_is_retried(self):
        request = FakeRequest(
            [make_http_error(403, reasons=["rateLimitExceeded"]), {"ok": True}]
        )
        retrier = lf.Retrier(sleep=lambda _: None, jitter=lambda delay: delay)

        self.assertEqual(retrier.call(request.execute, "test request"), {"ok": True})
        self.assertEqual(request.calls, 2)

    def test_media_download_retries_next_chunk(self):
        sleeps = []
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)
        youtube = mock.Mock()
        request = mock.Mock()
        youtube.media.return_value.download.return_value = request
        downloader = mock.Mock()
        downloader.next_chunk.side_effect = [make_http_error(500), (None, True)]

        with tempfile.TemporaryDirectory() as temp_dir:
            local_file = os.path.join(temp_dir, "report.csv")
            with mock.patch.object(lf, "MediaIoBaseDownload", return_value=downloader):
                lf.download_report(
                    youtube,
                    "https://example.invalid/report",
                    local_file,
                    retrier,
                )

        self.assertEqual(downloader.next_chunk.call_count, 2)
        self.assertEqual(sleeps, [1])
        self.assertEqual(request.uri, "https://example.invalid/report")


class RateLimiterTests(unittest.TestCase):
    def test_fixed_window_waits_and_resets(self):
        now = [0.0]
        sleeps = []

        def clock():
            return now[0]

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        limiter = lf.FixedWindowRateLimiter(2, clock=clock, sleep=sleep)
        limiter.wait()
        now[0] = 1
        limiter.wait()
        now[0] = 2
        limiter.wait()

        self.assertEqual(sleeps, [58])
        self.assertEqual(limiter.window_started, 60)
        self.assertEqual(limiter.request_count, 1)


class PaginationAndBatchingTests(unittest.TestCase):
    def test_get_current_jobs_paginates(self):
        youtube = mock.Mock()
        youtube.jobs.return_value.list.side_effect = [
            FakeRequest([{"jobs": [{"id": "job-1"}], "nextPageToken": "next"}]),
            FakeRequest([{"jobs": [{"id": "job-2"}]}]),
        ]

        jobs = lf.get_current_jobs(youtube, lf.Retrier())

        self.assertEqual([job["id"] for job in jobs], ["job-1", "job-2"])
        self.assertEqual(
            youtube.jobs.return_value.list.call_args_list,
            [mock.call(pageToken=None), mock.call(pageToken="next")],
        )

    def test_list_reports_paginates(self):
        youtube = mock.Mock()
        reports_resource = youtube.jobs.return_value.reports.return_value
        reports_resource.list.side_effect = [
            FakeRequest([{"reports": [{"id": "report-1"}], "nextPageToken": "next"}]),
            FakeRequest([{"reports": [{"id": "report-2"}]}]),
        ]

        reports = lf.list_reports(youtube, "job-1", lf.Retrier())

        self.assertEqual([report["id"] for report in reports], ["report-1", "report-2"])
        self.assertEqual(
            reports_resource.list.call_args_list,
            [
                mock.call(jobId="job-1", pageToken=None),
                mock.call(jobId="job-1", pageToken="next"),
            ],
        )

    def test_batch_get_chunks_requests_by_100(self):
        dynamodb = FakeDynamoDB()
        report_ids = [f"report-{index}" for index in range(205)]

        existing = lf.get_existing_report_ids(dynamodb, report_ids, lf.Retrier())

        self.assertEqual(existing, set())
        self.assertEqual([len(keys) for keys in dynamodb.batch_calls], [100, 100, 5])

    def test_unprocessed_keys_are_retried(self):
        sleeps = []
        dynamodb = mock.Mock()
        dynamodb.batch_get_item.side_effect = [
            {
                "Responses": {"reports": [{"id": "report-1"}]},
                "UnprocessedKeys": {
                    "reports": {"Keys": [{"id": "report-2"}]}
                },
            },
            {"Responses": {"reports": [{"id": "report-2"}]}},
        ]
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)

        existing = lf.get_existing_report_ids(
            dynamodb,
            ["report-1", "report-2"],
            retrier,
        )

        self.assertEqual(existing, {"report-1", "report-2"})
        self.assertEqual(dynamodb.batch_get_item.call_count, 2)
        self.assertEqual(sleeps, [1])

    def test_unprocessed_keys_eventually_fail(self):
        dynamodb = mock.Mock()
        response = {
            "Responses": {"reports": []},
            "UnprocessedKeys": {"reports": {"Keys": [{"id": "report-1"}]}},
        }
        dynamodb.batch_get_item.side_effect = [response, response]
        retrier = lf.Retrier(
            max_attempts=2,
            sleep=lambda _: None,
            jitter=lambda delay: delay,
        )

        with self.assertRaisesRegex(RuntimeError, "unprocessed"):
            lf.get_existing_report_ids(dynamodb, ["report-1"], retrier)

        self.assertEqual(dynamodb.batch_get_item.call_count, 2)


class BatchWriteTests(unittest.TestCase):
    def test_upload_chunks_items_by_25(self):
        dynamodb = mock.Mock()
        dynamodb.batch_write_item.return_value = {"UnprocessedItems": {}}
        df = pd.DataFrame({"value": range(52)})

        lf.upload_to_table(df, "data", dynamodb, lf.Retrier())

        sizes = [
            len(call.kwargs["RequestItems"]["data"])
            for call in dynamodb.batch_write_item.call_args_list
        ]
        self.assertEqual(sizes, [25, 25, 2])

    def test_upload_retries_unprocessed_items(self):
        sleeps = []
        calls = []
        dynamodb = mock.Mock()

        def respond(RequestItems):
            calls.append(RequestItems)
            if len(calls) == 1:
                return {"UnprocessedItems": RequestItems}
            return {"UnprocessedItems": {}}

        dynamodb.batch_write_item.side_effect = respond
        retrier = lf.Retrier(sleep=sleeps.append, jitter=lambda delay: delay)
        df = pd.DataFrame([{"value": 1.5}])

        lf.upload_to_table(df, "data", dynamodb, retrier)

        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [1])

    def test_upload_unprocessed_items_are_bounded(self):
        sleeps = []
        dynamodb = mock.Mock()
        dynamodb.batch_write_item.side_effect = lambda RequestItems: {
            "UnprocessedItems": RequestItems
        }
        retrier = lf.Retrier(
            max_attempts=2,
            sleep=sleeps.append,
            jitter=lambda delay: delay,
        )
        df = pd.DataFrame([{"value": 1.5}])

        with self.assertRaisesRegex(RuntimeError, "unprocessed"):
            lf.upload_to_table(df, "data", dynamodb, retrier)

        self.assertEqual(dynamodb.batch_write_item.call_count, 2)
        self.assertEqual(sleeps, [1])


class ReportProcessingTests(unittest.TestCase):
    def setUp(self):
        self.composite_key_cols = ["date", "channel_id", "video_id"]
        self.decimal_cols = ["watch_time_minutes"]
        self.retrier = lf.Retrier(sleep=lambda _: None, jitter=lambda delay: delay)

    def process(self, dynamodb, temp_dir):
        return lf.process_reports(
            mock.Mock(),
            "job-1",
            "data",
            self.composite_key_cols,
            self.decimal_cols,
            dynamodb=dynamodb,
            retrier=self.retrier,
            account="AM",
            report_type_id="channel_basic_a3",
            temp_dir=temp_dir,
        )

    def test_empty_report_is_checkpointed_and_not_downloaded_twice(self):
        report = make_report()
        content = "date,channel_id,video_id,watch_time_minutes\n"
        dynamodb = FakeDynamoDB()

        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(lf, "list_reports", return_value=[report]), mock.patch.object(
                lf, "download_report", side_effect=csv_download(content)
            ) as download:
                stats = self.process(dynamodb, temp_dir)

            self.assertEqual(stats["reports_empty"], 1)
            self.assertEqual(stats["rows_loaded"], 0)
            self.assertEqual(download.call_count, 1)
            ledger_item = dynamodb.Table("reports").items[-1]
            self.assertEqual(ledger_item["status"], "empty")
            self.assertEqual(ledger_item["row_count"], 0)
            self.assertEqual(ledger_item["account"], "AM")
            self.assertEqual(ledger_item["report_type_id"], "channel_basic_a3")
            self.assertEqual(os.listdir(temp_dir), [])

            with mock.patch.object(lf, "list_reports", return_value=[report]), mock.patch.object(
                lf, "download_report"
            ) as second_download:
                second_stats = self.process(dynamodb, temp_dir)

            self.assertEqual(second_stats["reports_skipped"], 1)
            second_download.assert_not_called()

    def test_loaded_report_has_lineage_and_clean_dynamodb_types(self):
        report = make_report()
        content = (
            "date,channel_id,video_id,watch_time_minutes,optional_float,empty_metric\n"
            "20261217,channel-1,video-1,1.235,2.5,\n"
        )
        dynamodb = FakeDynamoDB()

        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(lf, "list_reports", return_value=[report]), mock.patch.object(
                lf, "download_report", side_effect=csv_download(content)
            ):
                stats = self.process(dynamodb, temp_dir)

            self.assertEqual(os.listdir(temp_dir), [])

        self.assertEqual(stats["reports_loaded"], 1)
        self.assertEqual(stats["rows_loaded"], 1)
        item = dynamodb.Table("data").items[-1]
        self.assertEqual(item["composite_key"], "2026-12-17T00:00:00Z_channel-1_video-1")
        self.assertEqual(item["watch_time_minutes"], Decimal("1.24"))
        self.assertEqual(item["optional_float"], Decimal("2.5"))
        self.assertNotIn("empty_metric", item)
        self.assertEqual(item["report_id"], "report-1")
        self.assertEqual(item["job_id"], "job-1")
        self.assertEqual(item["account"], "AM")
        self.assertEqual(item["report_type_id"], "channel_basic_a3")
        ledger_item = dynamodb.Table("reports").items[-1]
        self.assertEqual(ledger_item["status"], "loaded")
        self.assertEqual(ledger_item["row_count"], 1)

    def test_schema_change_fails_without_checkpoint_and_cleans_temp_file(self):
        report = make_report()
        content = "date,channel_id,video_id\n"
        dynamodb = FakeDynamoDB()

        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(lf, "list_reports", return_value=[report]), mock.patch.object(
                lf, "download_report", side_effect=csv_download(content)
            ):
                with self.assertRaisesRegex(lf.ReportSchemaError, "watch_time_minutes"):
                    self.process(dynamodb, temp_dir)

            self.assertEqual(os.listdir(temp_dir), [])

        self.assertEqual(dynamodb.Table("reports").items, [])
        self.assertEqual(dynamodb.Table("data").items, [])

    def test_non_finite_values_are_omitted(self):
        row = pd.DataFrame(
            [{"finite": 1.5, "nan": float("nan"), "infinite": float("inf"), "count": 3}]
        ).iloc[0]

        item = lf.dataframe_row_to_item(row)

        self.assertEqual(item["finite"], Decimal("1.5"))
        self.assertEqual(item["count"], 3)
        self.assertNotIn("nan", item)
        self.assertNotIn("infinite", item)


class AccountProcessingTests(unittest.TestCase):
    def test_resolve_job_uses_job_with_expected_report_type(self):
        current_jobs = [
            {"id": "old-job", "reportTypeId": "old_type"},
            {"id": "new-job", "reportTypeId": "expected_type"},
        ]
        youtube = mock.Mock()

        job = lf.resolve_job(
            youtube,
            current_jobs,
            "old-job",
            {"report_type_id": "expected_type"},
            lf.Retrier(),
        )

        self.assertEqual(job["id"], "new-job")
        youtube.jobs.return_value.create.assert_not_called()

    def test_job_failure_does_not_stop_later_jobs(self):
        event = {
            "secret_name": "token",
            "account": "AM",
            "jobs": {
                "configured-1": job_params("type-1"),
                "configured-2": job_params("type-2"),
            },
        }
        metrics = RecordingMetrics()
        good_stats = {
            "reports_available": 1,
            "reports_loaded": 1,
            "reports_empty": 0,
            "reports_skipped": 0,
            "rows_loaded": 2,
        }

        with mock.patch.object(lf, "authenticate_youtube_reporting", return_value=mock.Mock()), mock.patch.object(
            lf, "get_current_jobs", return_value=[]
        ), mock.patch.object(
            lf,
            "resolve_job",
            side_effect=[
                {"id": "actual-1", "reportTypeId": "type-1"},
                {"id": "actual-2", "reportTypeId": "type-2"},
            ],
        ), mock.patch.object(
            lf,
            "process_reports",
            side_effect=[RuntimeError("boom"), good_stats],
        ) as process_reports:
            with self.assertRaises(lf.AccountProcessingError) as raised:
                lf.process_account(
                    event,
                    None,
                    lf.Retrier(),
                    metrics,
                    dynamodb=mock.Mock(),
                )

        self.assertEqual(process_reports.call_count, 2)
        self.assertEqual(len(raised.exception.result["succeeded"]), 1)
        self.assertEqual(len(raised.exception.result["failures"]), 1)
        metric_names = [event["metric_name"] for event in metrics.events]
        self.assertIn("JobsFailed", metric_names)
        self.assertIn("JobsSucceeded", metric_names)
        self.assertIn("AccountRunsFailed", metric_names)

    def test_malformed_job_does_not_stop_later_jobs(self):
        event = {
            "secret_name": "token",
            "jobs": {
                "bad": "not-an-object",
                "good": job_params("type-2"),
            },
        }
        metrics = RecordingMetrics()
        good_stats = {
            "reports_available": 1,
            "reports_loaded": 1,
            "reports_empty": 0,
            "reports_skipped": 0,
            "rows_loaded": 2,
        }

        with mock.patch.object(lf, "authenticate_youtube_reporting", return_value=mock.Mock()), mock.patch.object(
            lf, "get_current_jobs", return_value=[]
        ), mock.patch.object(
            lf,
            "resolve_job",
            return_value={"id": "actual-2", "reportTypeId": "type-2"},
        ), mock.patch.object(
            lf, "process_reports", return_value=good_stats
        ) as process_reports:
            with self.assertRaises(lf.AccountProcessingError) as raised:
                lf.process_account(
                    event,
                    None,
                    lf.Retrier(),
                    metrics,
                    dynamodb=mock.Mock(),
                )

        self.assertEqual(process_reports.call_count, 1)
        self.assertEqual(raised.exception.result["account"], "token")
        self.assertEqual(raised.exception.result["failures"][0]["job_id"], "bad")
        self.assertEqual(
            raised.exception.result["succeeded"][0]["job_id"],
            "actual-2",
        )

    def test_existing_single_account_event_succeeds(self):
        event = {
            "aws_region": "eu-central-1",
            "secret_name": "AM_Token",
            "jobs": {"configured": job_params("type-1")},
        }
        metrics = RecordingMetrics()
        good_stats = {
            "reports_available": 1,
            "reports_loaded": 1,
            "reports_empty": 0,
            "reports_skipped": 0,
            "rows_loaded": 2,
        }

        with mock.patch.object(lf, "CloudWatchMetrics", return_value=metrics), mock.patch.object(
            lf.boto3, "resource", return_value=mock.Mock()
        ), mock.patch.object(
            lf, "authenticate_youtube_reporting", return_value=mock.Mock()
        ), mock.patch.object(
            lf, "get_current_jobs", return_value=[]
        ), mock.patch.object(
            lf,
            "resolve_job",
            return_value={"id": "actual-1", "reportTypeId": "type-1"},
        ), mock.patch.object(
            lf, "process_reports", return_value=good_stats
        ):
            result = lf.lambda_handler(event, None)

        self.assertEqual(result["accounts"][0]["account"], "AM_Token")
        self.assertEqual(result["accounts"][0]["failures"], [])
        self.assertIn(
            "AccountRunsSucceeded",
            [event["metric_name"] for event in metrics.events],
        )

    def test_handler_continues_accounts_and_shares_retrier(self):
        metrics = RecordingMetrics()
        failure = lf.AccountProcessingError(
            {"account": "A", "succeeded": [], "failures": [{"error": "boom"}]}
        )
        success = {"account": "B", "succeeded": [], "failures": []}

        with mock.patch.object(lf, "CloudWatchMetrics", return_value=metrics), mock.patch.object(
            lf, "process_account", side_effect=[failure, success]
        ) as process_account:
            with self.assertRaises(RuntimeError):
                lf.lambda_handler(
                    {"accounts": [{"secret_name": "A"}, {"secret_name": "B"}]},
                    None,
                )

        self.assertEqual(process_account.call_count, 2)
        first_call, second_call = process_account.call_args_list
        self.assertIs(first_call.args[2], second_call.args[2])
        self.assertIs(first_call.args[3], second_call.args[3])


if __name__ == "__main__":
    unittest.main()
