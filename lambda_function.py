import boto3
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload
from io import FileIO
import os
import json
import pandas as pd
from decimal import Decimal
import time
import logging

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Global variables to track the last request time and the number of requests made in the last minute
last_request_time = 0
requests_in_last_minute = 0

# Function to track API requests and wait if approaching quota limit
def track_and_wait():
    global last_request_time, requests_in_last_minute
    current_time = time.time()
    if current_time - last_request_time < 60:
        requests_in_last_minute += 1
        if requests_in_last_minute >= 60:
            time_to_wait = 75 - round(current_time - last_request_time)  # Calculate remaining time plus buffer
            print(f"Quota limit reached. Waiting for {time_to_wait} seconds...")
            time.sleep(time_to_wait)
            last_request_time = current_time + time_to_wait  # Update last request time
            requests_in_last_minute = 0
            print("Resuming...")
        else:
            last_request_time = current_time
    else:
        last_request_time = current_time
        requests_in_last_minute = 0

# Function to download report from YouTube Reporting API
def download_report(youtube_reporting, report_url, local_file):
    track_and_wait()
    request = youtube_reporting.media().download(resourceName='')
    request.uri = report_url
    with FileIO(local_file, mode='wb') as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=-1)
        done = False
        while done is False:
            status, done = downloader.next_chunk()

# Function to convert date from YYYYMMDD format to ISO 8601 format
def convert_date(date_series):
    return pd.to_datetime(date_series, format='%Y%m%d').dt.strftime('%Y-%m-%dT%H:%M:%SZ')

# Function to convert float columns to Decimal and quantize to two decimal places
def convert_float_to_decimal(value):
    if isinstance(value, float):
        return Decimal(value).quantize(Decimal('0.01'))
    else:
        return value

# Function to upload data to DynamoDB
def upload_to_table(df, table_name):
    dynamodb = boto3.resource('dynamodb')
    table = dynamodb.Table(table_name)
    with table.batch_writer() as batch:
        for _, row in df.iterrows():
            item = row.to_dict()
            batch.put_item(Item=item)

# Function to retrieve OAuth credentials from an SSM SecureString
def get_oauth_token(parameter_name, region_name):
    client = boto3.client('ssm', region_name=region_name)
    response = client.get_parameter(Name=parameter_name, WithDecryption=True)
    return json.loads(response['Parameter']['Value'])


# Function to authenticate with YouTube Reporting API using an SSM SecureString
def authenticate_youtube_reporting(parameter_name, region_name):
    credentials = Credentials.from_authorized_user_info(
        get_oauth_token(parameter_name, region_name)
    )

    if credentials.expired:
        credentials.refresh(Request())
        client = boto3.client('ssm', region_name=region_name)
        client.put_parameter(
            Name=parameter_name,
            Value=credentials.to_json(),
            Type='SecureString',
            Overwrite=True
        )

    return build('youtubereporting', 'v1', credentials=credentials)

# Main function to process reports
def get_current_jobs(youtube_reporting):
    """Return all reporting jobs visible to the OAuth account."""
    current_jobs = []
    page_token = None
    while True:
        request = youtube_reporting.jobs().list(pageToken=page_token)
        try:
            response = request.execute()
        except HttpError as error:
            if error.resp.status == 404:
                raise RuntimeError(
                    "YouTube Reporting API returned 404 for jobs.list. The OAuth token "
                    "does not have a reporting account/channel available, or it belongs "
                    "to a different Google account. Re-authorize the intended YouTube "
                    "account with the yt-analytics.readonly scope."
                ) from error
            raise
        current_jobs.extend(response.get('jobs', []))
        page_token = response.get('nextPageToken')
        if not page_token:
            return current_jobs


def resolve_jobs(youtube_reporting, configured_jobs):
    """Resolve stale job IDs and create missing report schedules."""
    current_jobs = get_current_jobs(youtube_reporting)
    jobs_by_id = {job['id']: job for job in current_jobs}
    jobs_by_report_type = {job['reportTypeId']: job for job in current_jobs}
    resolved_jobs = {}

    for configured_job_id, params in configured_jobs.items():
        report_type_id = params.get('report_type_id')
        if not report_type_id:
            raise ValueError(
                f"Job {configured_job_id} must define the current YouTube "
                "'report_type_id'; table_name is not a report type ID."
            )
        job = jobs_by_id.get(configured_job_id) or jobs_by_report_type.get(report_type_id)

        if job is None:
            logger.info("Creating missing YouTube Reporting job for %s", report_type_id)
            try:
                job = youtube_reporting.jobs().create(body={
                    'name': params.get('job_name', report_type_id),
                    'reportTypeId': report_type_id
                }).execute()
            except HttpError as error:
                if error.resp.status == 404:
                    raise RuntimeError(
                        f"YouTube could not create report type {report_type_id}. "
                        "The OAuth token may belong to an account without YouTube "
                        "Reporting access, or the report type is unavailable."
                    ) from error
                raise

        resolved_jobs[job['id']] = params
        logger.info("Using YouTube Reporting job %s for %s", job['id'], report_type_id)

    return resolved_jobs


def process_reports(youtube_reporting, job_id, table_name, composite_key_cols, decimal_cols):
    track_and_wait()
    try:
        reports_result = youtube_reporting.jobs().reports().list(jobId=job_id).execute()
    except HttpError as error:
        if error.resp.status == 404:
            raise RuntimeError(
                f"YouTube Reporting job {job_id} does not exist for the OAuth account. "
                "Run the Lambda again to resolve or recreate the job."
            ) from error
        raise
    dynamodb = boto3.resource('dynamodb')

    available_report_ids = [report['id'] for report in reports_result.get('reports', [])]
    if not available_report_ids:
        logger.info("No reports are available yet for YouTube job %s.", job_id)
        return

    ids_to_retrieve = [{'id': key} for key in available_report_ids]

    new_rows = 0

    response = dynamodb.batch_get_item(
    RequestItems={
        'reports': {
            'Keys': ids_to_retrieve
            }
            }
    )

    # Check if any items are returned
    if 'Responses' in response:
        items = response['Responses']['reports']
        existing_reports = [item['id'] for item in items]
    else:
        logger.info("No items returned for the specified keys.")
        existing_reports = []
    
    new_reports = [report['id'] for report in reports_result.get('reports', []) if report['id'] not in existing_reports]
    
    for report in reports_result.get('reports', []):
        if report['id'] in new_reports:
            local_file = f"/tmp/{report['id']}.csv"
            download_report(youtube_reporting, report['downloadUrl'], local_file)
            #logger.info(f"Report {report['id']} downloaded successfully.")
            df = pd.read_csv(local_file)
            if not df.empty:
                #logger.info(f"Processing DataFrame for report {report['id']}...")
                new_rows += len(df)
                df['createTime'] = report['createTime']
                df['date'] = convert_date(df['date'])
                df['video_id'] = df['video_id'].astype(str)
                df['composite_key'] = df[composite_key_cols].astype(str).agg('_'.join, axis=1)
                for col in decimal_cols:
                    df[col] = df[col].apply(convert_float_to_decimal)

                #logger.info(f"Preprocessing DataFrame for report {report['id']} done.")
                upload_to_table(df, table_name)
                #logger.info(f"Report {report['id']} uploaded to DynamoDB table {table_name}.")

                #when finished upload report to reports table
                table = dynamodb.Table('reports')
                with table.batch_writer() as batch:
                    batch.put_item(Item=report)
                logger.info(f"Report {report['id']} processed and uploaded successfully.")
            #else:
                #logger.info(f"No data found in report {report['id']}. Skipping processing.")
            # Remove the file after processing
            os.remove(local_file)
            #logger.info(f"Temporary file {local_file} removed.")
    logger.info(f"Processing of reports for {table_name} completed. {new_rows} new entries added.")

def lambda_handler(event, context):
    # Access the jobs dictionary from the event payload
    jobs = event.get('jobs', {})
    secret_name = event.get('secret_name', '')
    aws_region = event.get('aws_region', '')

    logger.info('Hello! I will now retrieve and process your YouTube reports!')

    region_name = event.get('aws_region', os.environ.get('AWS_REGION', 'eu-central-1'))
    parameter_name = event.get('secret_name')
    if not parameter_name:
        raise ValueError("Event must contain 'secret_name' with the SSM parameter name")
    configured_jobs = event.get('jobs')
    if not isinstance(configured_jobs, dict) or not configured_jobs:
        raise ValueError("Event must contain a non-empty 'jobs' object")

    youtube_reporting = authenticate_youtube_reporting(parameter_name, region_name)
    resolved_jobs = resolve_jobs(youtube_reporting, configured_jobs)

    # Process reports for each job
    for job_id, params in resolved_jobs.items():
        try:
            # Your code logic here
            process_reports(youtube_reporting, job_id, params['table_name'], params['composite_key_cols'], params['decimal_cols'])

        except Exception as e:
            logger.exception('An error occurred:')
            raise  # Re-raise the exception to ensure Lambda handles it

    return { 
        'message' : 'Reports retrieved and new ones loaded to DynamoDB.'
    }
