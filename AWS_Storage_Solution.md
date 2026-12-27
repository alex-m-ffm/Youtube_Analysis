## An automated storage solution for YouTube Reporting data on the cheap

In this tutorial, we'll walk through the steps to set up an AWS Lambda function to retrieve and process YouTube reports using the YouTube Reporting API. We'll then store the processed data in DynamoDB and perform local analysis.

## Prerequisites
Before we begin, make sure you have the following:

- An AWS account with appropriate permissions to create Lambda functions and DynamoDB tables.
- You need to have the AWS CLI installed.
- Python installed on your local machine.
- Basic knowledge of AWS Lambda, DynamoDB, and Python programming.
- A [Google Cloud](https://console.cloud.google.com/) Project with enabled YouTube Reporting API and OAuth Credentials for that project.

## Step 1: Set up the DynamoDB Tables
In the notebook [setup_dynamodb.ipynb](setup_dynamodb.ipynb) I am creating four tables which correspond to tables from the YouTube Reporting API I am interested in, a table named `reports` which logs which reports have been processed, as well as some mapping tables which correspond to all [categorical dimensions which are expressed as numbers](https://developers.google.com/youtube/reporting/v1/reports/dimensions) in the YouTube Reporting API.
For the six additional report tables (reach basic/combined, cards, end screens, province, subtitles), run `python create_tables.py` from the repository root. It creates only the tables that do not exist yet, using the same key schema (`composite_key` hash key, `createTime` range key, on-demand billing), and skips existing tables, so it is safe to re-run. Use `--dry-run` to preview without calling AWS.
Feel free to adjust the code to your needs.

## Step 2: Set Up the Lambda Function
1. In [IAM](https://us-east-1.console.aws.amazon.com/iam/home?region=us-east-1), create a new Service Role for your Lambda function, containing the policies `AWSLambdaBasicExecutionRole`, `AmazonDynamoDBFullAccess`, and permission to call `ssm:GetParameter` and `ssm:PutParameter` on the OAuth token parameter. If the parameter uses a customer-managed KMS key, also grant `kms:Decrypt` and `kms:Encrypt` for that key.
2. Create a new [Lambda](https://us-east-1.console.aws.amazon.com/lambda/home?region=us-east-1) function in the AWS Management Console and assign this IAM role to it.
3. Configure the function to use the appropriate runtime, which is Python 3.12.
4. In order for the function to work you will need to package [lambda_function.py](lambda_function.py) along with its dependencies in a .zip file. These dependencies need to be provided for the Linux runtime used by AWS Lambda.
    1. Create a new subfolder for the dependencies.
    2. In a terminal, activate the current virtual environment to make sure you are using Python 3.12. `conda activate ./venv`
    3. Now install the requirements for the Lambda file using pip with additional parameters to specify the Linux platform and put them in the newly created target subfolder. `pip install -r requirements_lambda.txt --platform manylinux2014_x86_64 --target /path/to/target/directory --upgrade --only-binary=:all:`.
    4. Copy [lambda_function.py](lambda_function.py) in the target directory, navigate there and create a zip file with all the contents.
    5. Since the Google packages are large, the zip file will be larger than what is allowed for upload in the console. What worked for me is the upload to an [S3](https://s3.console.aws.amazon.com/s3/home?region=us-east-1) bucket and then upload the code from there, but maybe the CLI method could work for you. For more information see the [AWS documentation](https://docs.aws.amazon.com/lambda/latest/dg/python-package.html#python-package-create-update).
5. Since the authentication to the YouTube Reporting API requires OAuth, store the JSON returned by `credentials.to_json()` in an [SSM Parameter Store](https://docs.aws.amazon.com/systems-manager/latest/userguide/systems-manager-parameter-store.html) parameter of type `SecureString`. The EventBridge payload must contain the parameter name as `secret_name` and the AWS region as `aws_region`, for example `AM_Token` and `eu-central-1`. The Lambda reads the parameter with decryption enabled and writes refreshed OAuth credentials back to the same parameter. **Note: If you want to retrieve data for multiple channels under your Gmail account, then you need to authenticate for all of them and use a separate token parameter for each account.**
    To create a fresh token locally, install the Lambda dependencies and run [authorize_youtube.py](authorize_youtube.py) with the Google account that owns the channel:
    `python authorize_youtube.py`
    This opens the OAuth consent page and writes `youtube_token.json`. Copy its complete contents into the `AM_Token` SSM parameter as a `SecureString`; do not commit or log this file. The authorization script requests `https://www.googleapis.com/auth/yt-analytics.readonly`, which is the scope required by the YouTube Reporting API.
    To monitor Google changes, run `python check_youtube_report_types.py`. The first run creates `youtube_report_types.json`; later runs report added, removed, and changed report types before updating the snapshot. Use `python check_youtube_report_types.py --check` to inspect changes without overwriting the previous snapshot.
6. Adjust the timeout and memory settings of the Lambda function as needed. Especially in the beginning with historical reports created you might want to give the function some time. I currently have it set to 10 minutes. The default 3 seconds are definitely too short, especially taking into account that the function might wait some times if it gets too close to the default quota limit of 60 requests per minute.
7. Test the function.
8. If it works, set up a daily rule under [Amazon EventBridge](https://eu-central-1.console.aws.amazon.com/events/home?region=eu-central-1). Note that the day in the reports is defined as a 24-hour period in US Pacific Time (PT), so set the time zone accordingly and schedule the event maybe for 1-2am in the morning to trigger the Lambda function. The scheduler input must contain the SSM parameter and all report destinations. The job IDs are only used as hints; the Lambda resolves them against the current YouTube account and recreates missing jobs.

Use this as the scheduler input, replacing the job IDs when YouTube has recreated them:

```json
{
    "aws_region": "eu-central-1",
    "secret_name": "AM_Token",
    "jobs": {
        "a7f41b3e-2b81-488d-8ed0-1f8c236e1a54": {
            "report_type_id": "channel_basic_a3",
            "table_name": "channel_basic_a2",
            "composite_key_cols": ["date", "channel_id", "video_id", "live_or_on_demand", "subscribed_status", "country_code"],
            "decimal_cols": ["watch_time_minutes", "average_view_duration_seconds", "average_view_duration_percentage", "red_watch_time_minutes"]
        }
    }
}
```

Add the remaining report jobs to the same `jobs` object as needed. Always provide the current YouTube `report_type_id` separately from the DynamoDB `table_name`. The current report type IDs for the other tables are `channel_demographics_a1`, `channel_sharing_service_a1`, and `channel_combined_a3` (verify with `reportTypes.list`; the documentation can be ahead of the IDs an account actually serves). The complete payload for both accounts, including the reach, cards, end screens, province, and subtitles reports, is maintained in [jobs.txt](jobs.txt). The `table_name`, `composite_key_cols`, and `decimal_cols` values must match each report's DynamoDB schema.

## Step 3: Analyze locally
Use the boto3 package to retrieve your stored data for your YouTube channels into Python and analyze on your computer.
An example can be found in [analyze_dynamodb.ipynb](analyze_dynamodb.ipynb).

## Conclusion
Congratulations! You've successfully set up an AWS Lambda function to process YouTube reports, stored the data in DynamoDB, and performed local analysis. You can now automate this process further, integrate with other AWS services, or scale your solution as needed.

## Outlook
One could further enhance the process by regularly exporting data from DynamoDB to S3 in order to query the data using SQL with Amazon Athena. But given that the amount of data will increase only slowly this should be enough for now.