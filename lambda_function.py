import boto3
from botocore.exceptions import BotoCoreError, ClientError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload
from io import FileIO
from itertools import islice
from datetime import datetime, timezone
from decimal import Decimal
import httplib2
import json
import logging
import math
import os
import pandas as pd
import random
import tempfile
import time


logger = logging.getLogger()
logger.setLevel(logging.INFO)

METRIC_NAMESPACE = "YoutubeAnalysis"
DEFAULT_API_REQUESTS_PER_MINUTE = 20
RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
RETRYABLE_403_REASONS = {"quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded"}


class ReportSchemaError(RuntimeError):
    pass


class AccountProcessingError(RuntimeError):
    def __init__(self, result):
        self.result = result
        super().__init__(json.dumps(result, sort_keys=True))


class FixedWindowRateLimiter:
    def __init__(self, max_requests, window_seconds=60, clock=time.monotonic, sleep=time.sleep):
        if max_requests < 1:
            raise ValueError("max_requests must be at least 1")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.clock = clock
        self.sleep = sleep
        self.window_started = None
        self.request_count = 0

    def wait(self):
        while True:
            now = self.clock()
            if self.window_started is None or now - self.window_started >= self.window_seconds:
                self.window_started = now
                self.request_count = 0

            if self.request_count < self.max_requests:
                self.request_count += 1
                return

            remaining = self.window_seconds - (now - self.window_started)
            logger.info("YouTube API rate limit reached; waiting %.1f seconds", remaining)
            self.sleep(remaining)


class Retrier:
    def __init__(
        self,
        max_attempts=4,
        initial_backoff_seconds=1,
        max_backoff_seconds=30,
        sleep=time.sleep,
        jitter=None,
        rate_limiter=None,
    ):
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.max_attempts = max_attempts
        self.initial_backoff_seconds = initial_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self.sleep = sleep
        self.jitter = jitter or (lambda delay: random.uniform(0, delay))
        self.rate_limiter = rate_limiter

    @staticmethod
    def _is_retryable(error):
        if isinstance(error, (httplib2.HttpLib2Error, TimeoutError)):
            return True
        if not isinstance(error, HttpError):
            return False
        if error.resp.status in RETRYABLE_HTTP_STATUSES:
            return True
        if error.resp.status == 403 and isinstance(error.error_details, list):
            return any(
                isinstance(detail, dict) and detail.get("reason") in RETRYABLE_403_REASONS
                for detail in error.error_details
            )
        return False

    @staticmethod
    def _retry_after_seconds(error):
        if not isinstance(error, HttpError) or not hasattr(error.resp, "get"):
            return None
        value = error.resp.get("retry-after")
        if value is None:
            return None
        try:
            return max(0, float(value))
        except (TypeError, ValueError):
            return None

    def wait_before_retry(self, attempt, description="request", error=None):
        delay = min(
            self.max_backoff_seconds,
            self.initial_backoff_seconds * (2 ** (attempt - 1)),
        )
        delay = self.jitter(delay)
        retry_after = self._retry_after_seconds(error)
        if retry_after is not None:
            delay = max(delay, min(retry_after, self.max_backoff_seconds))
        logger.warning(
            "%s failed transiently; attempt %d/%d will start in %.2f seconds",
            description,
            attempt + 1,
            self.max_attempts,
            delay,
        )
        self.sleep(delay)

    def call(self, operation, description):
        for attempt in range(1, self.max_attempts + 1):
            if self.rate_limiter is not None:
                self.rate_limiter.wait()
            try:
                return operation()
            except (HttpError, httplib2.HttpLib2Error, TimeoutError) as error:
                if attempt == self.max_attempts or not self._is_retryable(error):
                    raise
                self.wait_before_retry(attempt, description, error)


class CloudWatchMetrics:
    def __init__(self, region_name=None, client=None, namespace=METRIC_NAMESPACE):
        self.client = client or boto3.client("cloudwatch", region_name=region_name)
        self.namespace = namespace

    def emit(self, metric_name, value, account, report_type_id=None):
        dimensions = [{"Name": "Account", "Value": account}]
        if report_type_id:
            dimensions.append({"Name": "ReportType", "Value": report_type_id})
        try:
            self.client.put_metric_data(
                Namespace=self.namespace,
                MetricData=[
                    {
                        "MetricName": metric_name,
                        "Dimensions": dimensions,
                        "Value": value,
                        "Unit": "Count",
                    }
                ],
            )
        except (BotoCoreError, ClientError) as error:
            logger.warning("Could not emit metric %s for account %s: %s", metric_name, account, error)


def download_report(youtube_reporting, report_url, local_file, retrier=None):
    retrier = retrier or Retrier()
    request = youtube_reporting.media().download(resourceName="")
    request.uri = report_url
    with FileIO(local_file, mode="wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=-1)
        done = False
        while not done:
            _, done = retrier.call(
                lambda: downloader.next_chunk(),
                f"Download of {os.path.basename(local_file)}",
            )


def convert_date(date_series):
    date_strings = date_series.astype(str)
    return pd.to_datetime(date_strings, format="%Y%m%d").dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_null(value):
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, Decimal):
        return not value.is_finite()
    return False


def convert_float_to_decimal(value):
    if _is_null(value):
        return None
    decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
    if not decimal_value.is_finite():
        return None
    return decimal_value.quantize(Decimal("0.01"))


def dataframe_row_to_item(row):
    item = {}
    for key, value in row.to_dict().items():
        if hasattr(value, "item") and not isinstance(value, (str, bytes, Decimal)):
            value = value.item()
        if _is_null(value):
            continue
        if isinstance(value, float):
            value = Decimal(str(value))
        item[key] = value
    return item


def upload_to_table(df, table_name, dynamodb=None, retrier=None):
    dynamodb = dynamodb or boto3.resource("dynamodb")
    retrier = retrier or Retrier()
    items = (dataframe_row_to_item(row) for _, row in df.iterrows())

    while True:
        chunk = list(islice(items, 25))
        if not chunk:
            return
        write_requests = [{"PutRequest": {"Item": item}} for item in chunk]
        for attempt in range(1, retrier.max_attempts + 1):
            response = dynamodb.batch_write_item(
                RequestItems={table_name: write_requests}
            )
            write_requests = response.get("UnprocessedItems", {}).get(table_name, [])
            if not write_requests:
                break
            if attempt == retrier.max_attempts:
                raise RuntimeError(
                    f"DynamoDB left {len(write_requests)} items unprocessed for "
                    f"table {table_name} after {retrier.max_attempts} attempts."
                )
            retrier.wait_before_retry(
                attempt,
                f"DynamoDB batch_write_item for {table_name}",
            )


def get_oauth_token(parameter_name, region_name):
    client = boto3.client("ssm", region_name=region_name)
    response = client.get_parameter(Name=parameter_name, WithDecryption=True)
    return json.loads(response["Parameter"]["Value"])


def authenticate_youtube_reporting(parameter_name, region_name):
    credentials = Credentials.from_authorized_user_info(
        get_oauth_token(parameter_name, region_name)
    )

    if credentials.expired:
        credentials.refresh(Request())
        client = boto3.client("ssm", region_name=region_name)
        client.put_parameter(
            Name=parameter_name,
            Value=credentials.to_json(),
            Type="SecureString",
            Overwrite=True,
        )

    return build("youtubereporting", "v1", credentials=credentials)


def get_current_jobs(youtube_reporting, retrier=None):
    """Return all reporting jobs visible to the OAuth account."""
    retrier = retrier or Retrier()
    current_jobs = []
    page_token = None
    while True:
        request = youtube_reporting.jobs().list(pageToken=page_token)
        try:
            response = retrier.call(
                lambda: request.execute(),
                f"YouTube jobs.list page {page_token or 'first'}",
            )
        except HttpError as error:
            if error.resp.status == 404:
                raise RuntimeError(
                    "YouTube Reporting API returned 404 for jobs.list. The OAuth token "
                    "does not have a reporting account/channel available, or it belongs "
                    "to a different Google account. Re-authorize the intended YouTube "
                    "account with the yt-analytics.readonly scope."
                ) from error
            raise
        current_jobs.extend(response.get("jobs", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            return current_jobs


def resolve_job(youtube_reporting, current_jobs, configured_job_id, params, retrier=None):
    """Resolve one configured job and verify its actual report type."""
    retrier = retrier or Retrier()
    report_type_id = params.get("report_type_id")
    if not report_type_id:
        raise ValueError(
            f"Job {configured_job_id} must define the current YouTube "
            "'report_type_id'; table_name is not a report type ID."
        )

    jobs_by_id = {job["id"]: job for job in current_jobs}
    configured_job = jobs_by_id.get(configured_job_id)
    job = None
    if configured_job is not None and configured_job.get("reportTypeId") == report_type_id:
        job = configured_job
    else:
        if configured_job is not None:
            logger.warning(
                "Configured job %s has report type %s; expected %s",
                configured_job_id,
                configured_job.get("reportTypeId"),
                report_type_id,
            )
        matching_jobs = [
            candidate
            for candidate in current_jobs
            if candidate.get("reportTypeId") == report_type_id
        ]
        if len(matching_jobs) > 1:
            raise RuntimeError(
                f"Multiple YouTube jobs found for report type {report_type_id}; "
                "configure the intended job ID explicitly."
            )
        if matching_jobs:
            job = matching_jobs[0]

    if job is None:
        logger.info("Creating missing YouTube Reporting job for %s", report_type_id)
        request = youtube_reporting.jobs().create(
            body={
                "name": params.get("job_name", report_type_id),
                "reportTypeId": report_type_id,
            }
        )
        try:
            job = retrier.call(
                lambda: request.execute(),
                f"YouTube jobs.create for {report_type_id}",
            )
        except HttpError as error:
            if error.resp.status == 404:
                raise RuntimeError(
                    f"YouTube could not create report type {report_type_id}. "
                    "The OAuth token may belong to an account without YouTube "
                    "Reporting access, or the report type is unavailable."
                ) from error
            raise
        current_jobs.append(job)

    actual_report_type = job.get("reportTypeId")
    if actual_report_type != report_type_id:
        raise RuntimeError(
            f"YouTube job {job.get('id')} has report type {actual_report_type}; "
            f"expected {report_type_id}."
        )
    logger.info(
        "Using YouTube Reporting job %s for %s (configured job %s)",
        job["id"],
        actual_report_type,
        configured_job_id,
    )
    return job


def list_reports(youtube_reporting, job_id, retrier=None):
    retrier = retrier or Retrier()
    reports = []
    page_token = None
    while True:
        request = youtube_reporting.jobs().reports().list(
            jobId=job_id,
            pageToken=page_token,
        )
        try:
            response = retrier.call(
                lambda: request.execute(),
                f"YouTube reports.list for job {job_id}",
            )
        except HttpError as error:
            if error.resp.status == 404:
                raise RuntimeError(
                    f"YouTube Reporting job {job_id} does not exist for the OAuth account. "
                    "Run the Lambda again to resolve or recreate the job."
                ) from error
            raise
        reports.extend(response.get("reports", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            return reports


def get_existing_report_ids(dynamodb, report_ids, retrier=None):
    retrier = retrier or Retrier()
    existing_reports = set()
    unique_ids = list(dict.fromkeys(report_ids))

    for offset in range(0, len(unique_ids), 100):
        keys = [{"id": report_id} for report_id in unique_ids[offset:offset + 100]]
        for attempt in range(1, retrier.max_attempts + 1):
            response = dynamodb.batch_get_item(
                RequestItems={"reports": {"Keys": keys}}
            )
            existing_reports.update(
                item["id"]
                for item in response.get("Responses", {}).get("reports", [])
            )
            keys = response.get("UnprocessedKeys", {}).get("reports", {}).get("Keys", [])
            if not keys:
                break
            if attempt == retrier.max_attempts:
                raise RuntimeError(
                    f"DynamoDB left {len(keys)} report keys unprocessed after "
                    f"{retrier.max_attempts} attempts."
                )
            retrier.wait_before_retry(attempt, "DynamoDB batch_get_item")

    return existing_reports


def mark_report_processed(
    dynamodb,
    report,
    job_id,
    account,
    report_type_id,
    status,
    row_count,
):
    item = dict(report)
    item.update(
        {
            "job_id": job_id,
            "account": account,
            "report_type_id": report_type_id,
            "status": status,
            "row_count": row_count,
            "processed_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    dynamodb.Table("reports").put_item(Item=item)


def process_reports(
    youtube_reporting,
    job_id,
    table_name,
    composite_key_cols,
    decimal_cols,
    dynamodb=None,
    retrier=None,
    account="unknown",
    report_type_id=None,
    temp_dir="/tmp",
):
    dynamodb = dynamodb or boto3.resource("dynamodb")
    retrier = retrier or Retrier()
    report_type_id = report_type_id or "unknown"
    reports = list_reports(youtube_reporting, job_id, retrier)
    stats = {
        "reports_available": len(reports),
        "reports_loaded": 0,
        "reports_empty": 0,
        "reports_skipped": 0,
        "rows_loaded": 0,
    }
    if not reports:
        logger.info("No reports are available yet for YouTube job %s.", job_id)
        return stats

    report_ids = [report["id"] for report in reports]
    existing_reports = get_existing_report_ids(dynamodb, report_ids, retrier)
    required_columns = set(composite_key_cols) | set(decimal_cols) | {"date"}

    for report in reports:
        if report["id"] in existing_reports:
            stats["reports_skipped"] += 1
            continue

        fd, local_file = tempfile.mkstemp(
            prefix="youtube-report-",
            suffix=".csv",
            dir=temp_dir,
        )
        os.close(fd)
        try:
            download_report(
                youtube_reporting,
                report["downloadUrl"],
                local_file,
                retrier,
            )
            df = pd.read_csv(local_file)
            missing_columns = sorted(required_columns.difference(df.columns))
            if missing_columns:
                raise ReportSchemaError(
                    f"Report {report['id']} is missing required columns: "
                    + ", ".join(missing_columns)
                )

            if df.empty:
                mark_report_processed(
                    dynamodb,
                    report,
                    job_id,
                    account,
                    report_type_id,
                    "empty",
                    0,
                )
                stats["reports_empty"] += 1
                logger.info(
                    "Report %s for account %s was empty and has been checkpointed.",
                    report["id"],
                    account,
                )
                continue

            df["createTime"] = report["createTime"]
            df["date"] = convert_date(df["date"])
            if "video_id" in df.columns:
                df["video_id"] = df["video_id"].apply(
                    lambda value: "" if _is_null(value) else str(value)
                )
            for column in composite_key_cols:
                df[column] = df[column].apply(
                    lambda value: "" if _is_null(value) else str(value)
                )
            df["composite_key"] = df[composite_key_cols].agg("_".join, axis=1)
            for column in decimal_cols:
                df[column] = df[column].apply(convert_float_to_decimal)

            df["report_id"] = report["id"]
            df["job_id"] = job_id
            df["account"] = account
            df["report_type_id"] = report_type_id
            upload_to_table(df, table_name, dynamodb, retrier)
            mark_report_processed(
                dynamodb,
                report,
                job_id,
                account,
                report_type_id,
                "loaded",
                len(df),
            )
            stats["reports_loaded"] += 1
            stats["rows_loaded"] += len(df)
            logger.info(
                "Report %s for account %s loaded %d rows into %s.",
                report["id"],
                account,
                len(df),
                table_name,
            )
        finally:
            if os.path.exists(local_file):
                os.remove(local_file)

    logger.info("Processing of reports for %s completed: %s", table_name, stats)
    return stats


def process_account(event, context, retrier, metrics, dynamodb=None):
    parameter_name = event.get("secret_name")
    account = event.get("account") or parameter_name or "unknown"
    result = {"account": account, "succeeded": [], "failures": []}

    try:
        region_name = event.get("aws_region", os.environ.get("AWS_REGION", "eu-central-1"))
        if not parameter_name:
            raise ValueError("Event must contain 'secret_name' with the SSM parameter name")
        configured_jobs = event.get("jobs")
        if not isinstance(configured_jobs, dict) or not configured_jobs:
            raise ValueError("Event must contain a non-empty 'jobs' object")

        dynamodb = dynamodb or boto3.resource("dynamodb", region_name=region_name)
        youtube_reporting = authenticate_youtube_reporting(parameter_name, region_name)
        current_jobs = get_current_jobs(youtube_reporting, retrier)

        for configured_job_id, params in configured_jobs.items():
            report_type_id = "unknown"
            try:
                report_type_id = params.get("report_type_id", "unknown")
                job = resolve_job(
                    youtube_reporting,
                    current_jobs,
                    configured_job_id,
                    params,
                    retrier,
                )
                actual_report_type = job["reportTypeId"]
                stats = process_reports(
                    youtube_reporting,
                    job["id"],
                    params["table_name"],
                    params["composite_key_cols"],
                    params["decimal_cols"],
                    dynamodb=dynamodb,
                    retrier=retrier,
                    account=account,
                    report_type_id=actual_report_type,
                )
                metrics.emit("JobsSucceeded", 1, account, actual_report_type)
                metrics.emit("RowsLoaded", stats["rows_loaded"], account, actual_report_type)
                metrics.emit("ReportsEmpty", stats["reports_empty"], account, actual_report_type)
                result["succeeded"].append(
                    {
                        "job_id": job["id"],
                        "report_type_id": actual_report_type,
                        **stats,
                    }
                )
            except Exception as error:
                logger.exception(
                    "Account %s job %s report type %s failed",
                    account,
                    configured_job_id,
                    report_type_id,
                )
                result["failures"].append(
                    {
                        "job_id": configured_job_id,
                        "report_type_id": report_type_id,
                        "error_type": type(error).__name__,
                        "error": str(error),
                    }
                )
                metrics.emit("JobsFailed", 1, account, report_type_id)
    except Exception as error:
        logger.exception("Account %s processing failed", account)
        result["failures"].append(
            {
                "job_id": None,
                "report_type_id": None,
                "error_type": type(error).__name__,
                "error": str(error),
            }
        )

    if result["failures"]:
        metrics.emit("AccountRunsFailed", 1, account)
        raise AccountProcessingError(result)

    metrics.emit("AccountRunsSucceeded", 1, account)
    return result


def lambda_handler(event, context):
    if not isinstance(event, dict):
        raise ValueError("Event must be a JSON object")
    account_events = event["accounts"] if "accounts" in event else [event]
    if not isinstance(account_events, list) or not account_events:
        raise ValueError("Event 'accounts' must be a non-empty array")
    if not all(isinstance(account_event, dict) for account_event in account_events):
        raise ValueError("Every entry in 'accounts' must be a JSON object")

    region_name = event.get("aws_region", os.environ.get("AWS_REGION", "eu-central-1"))
    rate_limiter = FixedWindowRateLimiter(
        event.get("api_requests_per_minute", DEFAULT_API_REQUESTS_PER_MINUTE)
    )
    retrier = Retrier(rate_limiter=rate_limiter)
    metrics = CloudWatchMetrics(region_name=region_name)
    results = []
    failures = []

    for account_event in account_events:
        account_event = dict(account_event)
        account_event.setdefault("aws_region", region_name)
        account = account_event.get("account") or account_event.get("secret_name") or "unknown"
        try:
            results.append(process_account(account_event, context, retrier, metrics))
        except AccountProcessingError as error:
            failures.append(error.result)
        except Exception as error:
            logger.exception("Account %s failed unexpectedly", account)
            metrics.emit("AccountRunsFailed", 1, account)
            failures.append(
                {
                    "account": account,
                    "succeeded": [],
                    "failures": [{"error_type": type(error).__name__, "error": str(error)}],
                }
            )

    if failures:
        raise RuntimeError(
            json.dumps({"accounts": results, "failures": failures}, sort_keys=True)
        )

    return {
        "message": "Reports retrieved and new ones loaded to DynamoDB.",
        "accounts": results,
    }
