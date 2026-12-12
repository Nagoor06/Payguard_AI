import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import boto3
from moto import mock_aws

import cloud
from database import Conflict, Store
from transfers import from_csv

ROOT = Path(__file__).resolve().parents[1]
BUCKET = "payoutlens-test-only"


class CloudTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name)
        self.store = Store(self.dir / "main.db")
        self.raw = (ROOT / "examples/studio.csv").read_bytes()
        self.model = from_csv(self.raw)
        self.key = self.model.payout_id
        self.store.save(self.model, "csv", self.raw)
        env = patch.dict(
            os.environ,
            {
                "AWS_DEFAULT_REGION": "us-east-1",
                "PAYOUT_S3_BUCKET": BUCKET,
                "PAYOUT_S3_PREFIX": "payoutlens",
                "AWS_ACCESS_KEY_ID": "test",
                "AWS_SECRET_ACCESS_KEY": "test",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        mock = mock_aws()
        mock.start()
        self.addCleanup(mock.stop)
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.s3.create_bucket(Bucket=BUCKET)
        self.s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})

    def sync(self):
        return cloud.sync(self.store, s3=self.s3)

    def test_unconfigured_keeps_only_local_copy(self):
        with patch.dict(os.environ, {"PAYOUT_S3_BUCKET": ""}):
            self.assertFalse(self.sync()["configured"])
        self.assertEqual(cloud.catalog(self.s3), [])
        self.assertEqual(self.store.original(self.key)[0], self.raw)

    def test_versioned_bucket_excludes_examples(self):
        self.assertEqual(self.sync()["synced"], 1)
        self.assertEqual(len(cloud.catalog(self.s3)), 1)
        key = cloud.catalog(self.s3)[0][2]
        head = self.s3.head_object(Bucket=BUCKET, Key=key)
        self.assertEqual(head["ServerSideEncryption"], "AES256")
        self.assertIn("VersionId", head)
        self.assertEqual(self.sync()["pending"], 0)

    def test_retry_after_restart(self):
        unavailable = Mock()
        unavailable.put_object.side_effect = TimeoutError("sensitive internal detail")
        state = cloud.sync(self.store, s3=unavailable)
        self.assertEqual(
            (state["failed"], state["pending"], state["error"]), (1, 1, "TimeoutError")
        )
        self.store = Store(self.dir / "main.db")
        self.assertEqual(cloud.status(self.store)["pending"], 1)
        self.assertEqual(self.sync()["failed"], 1)
        state = cloud.sync(self.store, s3=self.s3, force=True)
        self.assertEqual((state["synced"], state["failed"]), (1, 0))

    def test_lost_response_retries_without_duplicate_version(self):
        class Lost:
            def put_object(_, **kwargs):
                self.s3.put_object(**kwargs)
                raise TimeoutError()

        self.assertEqual(cloud.sync(self.store, s3=Lost())["failed"], 1)
        self.assertEqual(cloud.sync(self.store, force=True, s3=self.s3)["synced"], 1)
        self.assertEqual(len(self.s3.list_object_versions(Bucket=BUCKET)["Versions"]), 1)

    def test_restore_contains_original_review_and_no_overwrite(self):
        self.sync()
        self.store.review(self.key, "follow_up", "Proof needed", 0)
        self.assertEqual(cloud.status(self.store)["pending"], 1)
        self.sync()
        self.assertEqual(len(cloud.catalog(self.s3)), 2)
        other = Store(self.dir / "restore.db")
        cloud.restore(other, self.key, self.s3)
        self.assertEqual(other.original(self.key), (self.raw, "csv"))
        self.assertEqual(other.get(self.key), self.store.get(self.key))
        with self.assertRaises(Conflict):
            cloud.restore(other, self.key, self.s3)

    def test_corrupt_download_is_rejected(self):
        self.sync()
        key = cloud.catalog(self.s3)[0][2]
        self.s3.put_object(Bucket=BUCKET, Key=key, Body=b"invalid")
        with self.assertRaisesRegex(ValueError, "integrity"):
            cloud.restore(Store(self.dir / "restore.db"), self.key, self.s3)

    def test_review_during_upload_stays_pending(self):
        class SlowWrite:
            def put_object(_, **kwargs):
                self.store.review(self.key, "reviewed", "Reviewed during upload", 0)
                return self.s3.put_object(**kwargs)

        self.assertEqual(cloud.sync(self.store, s3=SlowWrite())["pending"], 1)
        self.assertEqual(self.sync()["pending"], 0)
        self.assertEqual([r[1] for r in cloud.catalog(self.s3)], [0, 1])

    def test_changed_prefix_gets_its_own_backup(self):
        self.sync()
        with patch.dict(os.environ, {"PAYOUT_S3_PREFIX": "new"}):
            self.assertEqual(cloud.status(self.store)["pending"], 1)
            self.assertEqual(self.sync()["synced"], 1)
            self.assertTrue(cloud.catalog(self.s3)[0][2].startswith("new/"))
