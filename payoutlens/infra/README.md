# Private Amazon S3 backup and restore

PayoutLens runs locally. Setting **PAYOUT_S3_BUCKET** opts the workspace into off-device backups. It sends all existing and future non-example payouts, imported files and review notes across local companies to the configured destination, each with a separate prefix. Remove this setting and restart to pause cloud transfers. The six sample cases always stay local.

The app never needs a public bucket. Use a dedicated test account or private bucket, your own AWS profile or an IAM role. Do not paste access keys into the app, source code or repository. The included template creates billable AWS resources if you deploy it. Check [S3 pricing](https://aws.amazon.com/s3/pricing/) first. No AWS resources are provisioned when you run the local app.

## 1. Choose a bucket

You may use a private bucket with versioning, blocked public access, TLS and SSE-S3. Alternatively, deploy **storage.yaml** using your provisioning profile from the project directory. Replace the profile and region if needed. This template creates an S3 bucket and HTTPS-only bucket policy. It does not create users or access keys.

```powershell
aws cloudformation deploy --template-file infra/storage.yaml --stack-name payoutlens-backups --region ap-south-1 --profile provisioning
aws cloudformation describe-stacks --stack-name payoutlens-backups --region ap-south-1 --profile provisioning --query "Stacks[0].Outputs" --output table
```

Copy the **BackupBucket** output. The example region is Mumbai. The bucket has public access blocked, bucket-owner-enforced ownership, AES256 server-side encryption, versioning and a retain policy. Removing the stack leaves that bucket and its data behind. The template sets no automatic expiration. Plan retention and any eventual cleanup for current and older versions.

## 2. Limit access

In **client-policy.json**, replace both occurrences of YOUR_BUCKET with the bucket name. Attach the resulting policy to a dedicated runtime role or permission set using your AWS administrator workflow. It allows listing just the default prefix and reading or putting files there. It grants no delete or bucket administration rights. If you change PAYOUT_S3_PREFIX, update both policy paths too. Use a separate prefix per independent workspace. A shared prefix could mix two histories with the same payout ID.

Use [AWS CLI sign-in](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) or another [Boto3 credential source](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html). Short-lived credentials are preferred. In the following example the runtime profile is called payoutlens. If using an instance role, omit AWS_PROFILE.

## 3. Start from the project directory

Stop any earlier instance first. In the same PowerShell window, set your environment values, substituting the real bucket name and region.

```powershell
$env:AWS_PROFILE = "payoutlens"
$env:AWS_DEFAULT_REGION = "ap-south-1"
$env:PAYOUT_S3_BUCKET = "YOUR_BUCKET"
$env:PAYOUT_S3_PREFIX = "payoutlens"
.\Start-Windows.bat
```

On macOS or Linux use the corresponding export commands before running python3 run.py. For a repeatable Windows launch you can store non-secret settings in a private settings.local.bat next to the launcher. Only use a file you wrote or reviewed. The launcher executes it. No credentials file is supplied.

## 4. Verify a backup

Create a payout via **New payout → Enter records → Fill example → Analyze & save**. Select the storage indicator at the bottom of the navigation menu. Choose **Sync now**, or wait for the background worker. An S3 configuration is only confirmed working once a real payout shows as backed up. For separate verification, open a second terminal with the same environment settings.

```powershell
.\.venv\Scripts\python.exe cloud.py status
.\.venv\Scripts\python.exe cloud.py list
```

Each archive contains the byte-for-byte original CSV or JSON for file imports, a normalized snapshot with review history, and a report. Manual and sandbox inputs get a normalized JSON original. An object key includes the prefix, payout ID, revision and SHA-256 digest. Avoid confidential data in payout IDs. A sample layout is `payoutlens/po_701/r0000000001-<digest>.zip`.

## 5. Recover safely

Stop the app and select an empty database path. Use the same bucket, prefix, region and credentials as before. Substitute the payout ID listed by the catalog.

```powershell
$env:PAYOUT_DB = "$HOME\.payoutlens\recovered.db"
.\.venv\Scripts\python.exe cloud.py list
.\.venv\Scripts\python.exe cloud.py restore po_studio_1
.\.venv\Scripts\python.exe run.py
```

The restore procedure verifies the hash and validates the source, revision and event history. It rejects ambiguous histories and never overwrites an existing payout. Repeat restore for each desired payout. Remove PAYOUT_DB to return to the default workspace. If the latest backup is missing or corrupt, inspect the S3 object versions with a separate administrative role before attempting recovery.

## Failure handling

- A SQLite transaction commits source records and their backup work together. No AWS call is required for the save to succeed.
- A worker checks every 12 seconds while the app runs. It handles at most 12 jobs per pass. Failures retry with exponential backoff capped at 15 minutes. The tab shows failed and pending counts. **Sync now** bypasses the wait for one batch.
- Every completed archive contains the full review history up to its revision. Multiple queued revisions may collapse into the latest complete snapshot. A new review during an upload stays pending.
- Uploads use [conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html), an S3 checksum and an archive digest. If a success response is lost, a retry checks that the existing object has the expected content. Different payouts and revisions have separate keys.
- The status is based on the last upload acknowledgment. It does not continuously recheck the bucket for deletes. Work saved since the last successful backup is only on the local computer. Backups are limited to 40 MiB each. For a persistent failure, check the region, profile, prefix and permissions, then retry.
- This is a set of recovery points for each company. Local files are stored under your OS user account. Protect the local drive. Use synthetic data for practice. Customer deployment would need independent access reviews, key rotation, monitoring and an explicit retention policy.

[Bucket configuration reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-s3-bucket.html) · [Versioning](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Versioning.html) · [Public access controls](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html)
## 6. Back up and recover the business ledger

The navigation storage status counts payout archives only. For a separate business recovery point, switch from Northstar Studio to **My workspace**, then choose **Business settings → Back up to S3 → Upload snapshot**. This action is manual. Any later changes need another snapshot. The demo ledger never goes to S3.

Each snapshot captures the business profile, invoices, expenses, payments, linked payout references, corrections, normalized receipt images, imported bank statement lines, bank matches, bill schedules, activity and saved scenarios in a single consistent database read. It uploads a private ZIP under the configured finance/ prefix. The API verifies the archive by reading it back and checking its SHA-256 digest. The configured bucket should be versioned and accessible only to trusted roles. An integrity digest alone cannot prove who wrote an object. Use a distinct prefix for every independent installation.

Use the same environment settings and Python environment as above. To take a snapshot at the command line or list available keys, run the following in PowerShell.

    .\.venv\Scripts\python.exe book_backup.py --backup
    .\.venv\Scripts\python.exe book_backup.py --list

For recovery, stop the app first. Choose an exact key from that list. Replace YOUR_EXACT_KEY with it. Choose a new path for the database and restore the ledger first.

    $env:PAYOUT_DB = "$HOME\.payoutlens\recovered-business.db"
    .\.venv\Scripts\python.exe book_backup.py --restore "YOUR_EXACT_KEY" --destination "$env:PAYOUT_DB"
    .\.venv\Scripts\python.exe cloud.py list
    .\.venv\Scripts\python.exe run.py

If you also need underlying payout evidence, run cloud.py restore for each desired ID before launching, using the same PAYOUT_DB. Verify totals, activity and sample attachments. The CLI rejects existing destination paths. The archive holds ledger data only. No passwords, API keys, demo history or provider documents are needed in it. Use the original environment again by removing the PAYOUT_DB override.

## Additional companies

The primary business retains the original S3 prefix. Additional companies append `companies/<company-id>`. To list or back up another company, append `--company COMPANY_ID` to the commands for cloud.py or book_backup.py. The owner can get the ID from GET /api/access/session while signed in. Use the same option when selecting a snapshot to restore into a new database. The CLI runs with the OS user's access. Keep the original account catalog, workspace files and OS backups protected. Account settings and password hashes are excluded from business snapshots.
