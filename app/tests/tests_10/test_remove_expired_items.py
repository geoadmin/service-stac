import time
import tracemalloc
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from stac_api.management.commands.remove_expired_items import SafetyAbort
from stac_api.models.collection import Collection
from stac_api.models.item import Asset
from stac_api.models.item import AssetUpload
from stac_api.models.item import Item

from tests.tests_10.data_factory import Factory
from tests.utils import MockS3PerTestMixin


class RemoveExpiredItemsBase(MockS3PerTestMixin, TestCase):
    expiring_items_count = 1
    remaining_items_count = 1
    expiring_deadline_hours = 1
    expected_default_min_age_hours = 24

    @classmethod
    def setUpTestData(cls):
        cls.factory = Factory()
        cls.collection = cls.factory.create_collection_sample().model

    def _call_command(self, *args, **kwargs):
        return call_command(
            "remove_expired_items",
            *args,
            **kwargs,
        )

    def make_items(self, count, expiration=None, name_offset=0):
        items = []
        for i in range(count):
            items.append(
                Item(
                    collection=self.collection,
                    name=f'item-{i+name_offset}',
                    properties_expires=expiration
                )
            )
        return items

    def make_assets(self, items, count=2):
        assets = []
        for item in items:
            for i in range(count):
                assets.append(Asset(item=item, name=f'asset-{i}.tiff'))
        return assets

    def make_asset_uploads(self, assets):
        asset_uploads = []
        for asset in assets:
            asset_uploads.append(
                AssetUpload(
                    asset=asset,
                    upload_id=f"upload-id-{asset.item.name}/{asset.name}",
                    checksum_multihash="this is a dummy sha256sum",
                    number_parts=1,
                    md5_parts="this is a dummy md5sum",
                    status=AssetUpload.Status.IN_PROGRESS
                )
            )
        return asset_uploads

    def setUp(self):
        super().setUp()

        expiration = timezone.now() + timedelta(hours=self.expiring_deadline_hours)

        self.expiring_items = self.make_items(self.expiring_items_count, expiration, name_offset=0)
        self.remaining_items = self.make_items(
            self.remaining_items_count,
            expiration + timedelta(hours=1),
            name_offset=self.expiring_items_count
        )
        self.remaining_items_null_expiration = self.make_items(
            count=1,
            expiration=None,
            name_offset=(self.expiring_items_count + self.remaining_items_count)
        )
        self.expiring_assets = self.make_assets(self.expiring_items)
        self.remaining_assets = self.make_assets(self.remaining_items)
        self.expiring_asset_uploads = self.make_asset_uploads(self.expiring_assets)
        self.remaining_asset_uploads = self.make_asset_uploads(self.remaining_assets)

        Item.objects.bulk_create(
            self.expiring_items + self.remaining_items + self.remaining_items_null_expiration
        )
        Asset.objects.bulk_create(self.expiring_assets + self.remaining_assets)
        AssetUpload.objects.bulk_create(self.expiring_asset_uploads + self.remaining_asset_uploads)

        self.stderr = StringIO()
        self.expected_stderr_patterns = None
        self.stdout = StringIO()
        self.expected_stdout_patterns = [
            "running command to remove expired items",
            (
                f"deleting no more than 110000 or 50% items expired for longer than"
                f" {self.expected_default_min_age_hours} hours"
            ),
            f"successfully removed {self.expiring_items_count} expired items",
        ]

    def assert_object_exists(self, obj):
        cls = obj.__class__
        self.assertTrue(cls.objects.contains(obj), msg=f"{cls.__name__} unexpectedly absent: {obj}")

    def assert_objects_exist(self, objs):
        for obj in objs:
            self.assert_object_exists(obj)

    def assert_object_does_not_exist(self, obj):
        cls = obj.__class__
        self.assertFalse(
            cls.objects.contains(obj), msg=f"{cls.__name__} unexpectedly present: {obj}"
        )

    def assert_objects_do_not_exist(self, objs):
        for obj in objs:
            self.assert_object_does_not_exist(obj)

    def assert_output_patterns(self, expected_patterns, actual):
        for pattern in expected_patterns:
            self.assertIn(pattern, actual)

    def assert_stdout(self):
        self.assert_output_patterns(self.expected_stdout_patterns, self.stdout.getvalue())

    def assert_stderr(self):
        output = self.stderr.getvalue()
        if self.expected_stderr_patterns is None:
            self.assertEqual('', output)
        else:
            self.assert_output_patterns(self.expected_stderr_patterns, output)

    def tearDown(self):
        self.assert_stderr()
        self.assert_stdout()
        self.assert_objects_existence()
        # We keep this one within tearDown so it's not overridden by subclasses.
        # There is no reason for Items with no expiration to be deleted in these
        # tests.
        self.assert_objects_exist(self.remaining_items_null_expiration)
        super().tearDown()

    def assert_objects_existence(self):
        self.assert_objects_do_not_exist(
            self.expiring_items + self.expiring_assets + self.expiring_asset_uploads
        )
        self.assert_objects_exist(
            self.remaining_items + self.remaining_assets + self.remaining_asset_uploads
        )

    def run_test(
        self,
        expected_stdout_patterns=None,
        expected_stderr_patterns=None,
        now_offset=None,
        command_args=None
    ):
        if now_offset is None:
            now_offset = self.expected_default_min_age_hours + self.expiring_deadline_hours
        if expected_stdout_patterns is not None:
            self.expected_stdout_patterns = expected_stdout_patterns
        if expected_stderr_patterns is not None:
            self.expected_stderr_patterns = expected_stderr_patterns
        if command_args is None:
            command_args = []
        with patch.object(
            timezone, "now", return_value=timezone.now() + timedelta(hours=now_offset)
        ):
            return self._call_command(*command_args, stdout=self.stdout, stderr=self.stderr)


class RemoveExpiredItems(RemoveExpiredItemsBase):

    def test_remove_item(self):
        self.run_test()

    def test_max_deletions_small(self):
        self.run_test(
            command_args=["--max-deletions=1"],
            expected_stdout_patterns=[
                "deleting no more than 1 or 50% items expired for longer than 24 hours"
            ]
        )


class RemoveExpiredItemsAll(RemoveExpiredItemsBase):

    def assert_objects_existence(self):
        self.assert_objects_do_not_exist(
            self.expiring_items + self.remaining_items + self.expiring_assets +
            self.remaining_assets + self.expiring_asset_uploads + self.remaining_asset_uploads
        )

    def test_remove_item_min_age_hours_shorter(self):
        self.run_test(
            command_args=["--min-age-hours=12", "--max-deletions-percentage=100"],
            expected_stdout_patterns=[
                "deleting no more than 110000 or 100% items expired for longer than 12 hours",
            ]
        )


class RemoveExpiredItemsNoDelete(RemoveExpiredItemsBase):

    def setUp(self):
        super().setUp()
        self.expected_stdout_patterns = []

    def assert_objects_existence(self):
        self.assert_objects_exist(
            self.expiring_items + self.remaining_items + self.expiring_assets +
            self.remaining_assets + self.expiring_asset_uploads + self.remaining_asset_uploads
        )

    def test_remove_item_dry_run(self):
        self.run_test(
            command_args=["--dry-run"],
            expected_stdout_patterns=[
                "running command to remove expired items",
                "deleting no more than 110000 or 50% items expired for longer than 24 hours",
                "[dry run] would have removed 1 expired items",
            ]
        )

    def test_remove_item_no_expired_item(self):
        self.run_test(
            command_args=["--min-age-hours=30"],
            expected_stdout_patterns=[
                "running command to remove expired items",
                "deleting no more than 110000 or 50% items expired for longer than 30 hours",
                "successfully removed 0 expired items"
            ]
        )

    def test_min_age_hours_nan(self):
        self.assertRaisesRegex(
            CommandError,
            "--min-age-hours: invalid 'positive_int' value: 'NotANumber'",
            self.run_test,
            command_args=["--min-age-hours=NotANumber"]
        )

    def test_min_age_hours_negative(self):
        self.assertRaisesRegex(
            CommandError,
            "--min-age-hours: invalid 'positive_int' value: '-1'",
            self.run_test,
            command_args=["--min-age-hours=-1"]
        )

    def test_max_deletions_nan(self):
        self.assertRaisesRegex(
            CommandError,
            "--max-deletions: invalid 'positive_int' value: 'not-a-number1'",
            self.run_test,
            command_args=["--max-deletions=not-a-number1"]
        )

    def test_max_deletions_negative(self):
        self.assertRaisesRegex(
            CommandError,
            "--max-deletions: invalid 'positive_int' value: '-1'",
            self.run_test,
            command_args=["--max-deletions=-1"]
        )

    def test_max_deletions_exceeded(self):
        self.assertRaisesRegex(
            SafetyAbort,
            "Attempting to delete too many items: 1 > 0.",
            self.run_test,
            command_args=["--max-deletions=0"],
            expected_stderr_patterns=["Attempting to delete too many items: 1 > 0."]
        )

    def test_max_deletions_percentage_nan(self):
        self.assertRaisesRegex(
            CommandError,
            "--max-deletions-percentage: invalid 'percentage_int' value: 'not-a-number2'",
            self.run_test,
            command_args=["--max-deletions-percentage=not-a-number2"]
        )

    def test_max_deletions_percentage_negative(self):
        self.assertRaisesRegex(
            CommandError,
            "--max-deletions-percentage: invalid 'percentage_int' value: '-1'",
            self.run_test,
            command_args=["--max-deletions-percentage=-1"]
        )

    def test_max_deletions_percentage_over_100(self):
        self.assertRaisesRegex(
            CommandError,
            "--max-deletions-percentage: invalid 'percentage_int' value: '101'",
            self.run_test,
            command_args=["--max-deletions-percentage=101"]
        )

    def test_max_deletions_percentage_exceeded(self):
        self.assertRaisesRegex(
            SafetyAbort,
            "Attempting to delete too many items: 33.33% > 1%.",
            self.run_test,
            command_args=["--max-deletions-percentage=1"],
            expected_stderr_patterns=["Attempting to delete too many items: 33.33% > 1%."]
        )


class RemoveExpiredItemsManyWithProfiling(RemoveExpiredItemsBase):
    expiring_items_count = 1000
    remaining_items_count = 20

    def test_remove_item(self):
        self.run_test(command_args=["--max-deletions-percentage=99"], expected_stdout_patterns=[])

    def test_multiple_batches(self):
        self.run_test(
            command_args=["--max-deletions-percentage=99", "--batch-size=7"],
            expected_stdout_patterns=[]
        )

    @staticmethod
    def _diff_memory(before, after):
        diff = after.compare_to(before, 'filename')
        total = 0
        for d in diff:
            total += d.size_diff
        return total

    def _call_command(self, *args, **kwargs):
        tracemalloc.start()
        mem_before = tracemalloc.take_snapshot()

        time_before = time.time_ns()

        retval = super()._call_command(*args, **kwargs)

        time_after = time.time_ns()

        mem_after = tracemalloc.take_snapshot()
        tracemalloc.stop()

        time_consumed = (time_after - time_before) / 10**9
        mem_consumed = self._diff_memory(mem_before, mem_after)
        print(
            f"memory consumed: {mem_consumed} ({mem_consumed/self.expiring_items_count} per item)"
        )
        print(
            f"time consumed: {time_consumed}s ({time_consumed/self.expiring_items_count} per item)"
        )

        return retval


class RemoveExpiredItemsUpdateCollection(RemoveExpiredItemsBase):
    expiring_items_count = 2
    remaining_items_count = 2
    file_size = 5

    def make_assets(self, items, count=2):
        assets = super().make_assets(items, count)
        for asset in assets:
            asset.file_size = self.file_size
            asset.proj_epsg = 2056 if items is self.expiring_items else 4326
        return assets

    def setUp(self):
        super().setUp()
        self.other_collection = self.factory.create_collection_sample(
            name='other-collection', db_create=True
        ).model
        Collection.objects.update(extent_out_of_sync=False)
        self.collection.refresh_from_db()
        self.other_collection.refresh_from_db()

    @staticmethod
    def count_collection_updates():
        '''Number of collection rows updated in this transaction, including by triggers.'''
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_stat_get_xact_tuples_updated('stac_api_collection'::regclass)"
            )
            return cursor.fetchone()[0]

    def test_collection_values(self):
        # All the statements of a test run in one transaction, in which now() is constant.
        old_timestamp = timezone.now() - timedelta(days=1)
        Collection.objects.update(updated=old_timestamp)
        self.other_collection.refresh_from_db()
        before = Collection.objects.get(pk=self.collection.pk)
        self.assertEqual(before.total_data_size, 8 * self.file_size)
        self.assertCountEqual(before.summaries_proj_epsg, [2056, 4326])

        self.run_test(command_args=["--batch-size=3"])

        after = Collection.objects.get(pk=before.pk)
        self.assertEqual(after.total_data_size, 4 * self.file_size)
        self.assertEqual(after.summaries_proj_epsg, [4326])
        self.assertTrue(after.extent_out_of_sync)
        self.assertNotEqual(after.etag, before.etag)
        self.assertGreater(after.updated, old_timestamp)

        other = Collection.objects.get(pk=self.other_collection.pk)
        self.assertEqual(other.etag, self.other_collection.etag)
        self.assertEqual(other.updated, old_timestamp)
        self.assertFalse(other.extent_out_of_sync)

    def test_collection_updated_once_per_batch(self):
        updates_before = self.count_collection_updates()

        self.run_test()

        # One batch of assets, one batch of items, and two updates of the summary, when the count of
        # the removed proj:epsg value reaches 1 and then 0.
        self.assertEqual(self.count_collection_updates() - updates_before, 4)

    def test_triggers_enabled_after_command(self):
        self.run_test()
        self.collection.refresh_from_db()
        size_before = self.collection.total_data_size

        Asset.objects.create(
            item=self.remaining_items[0], name='new-asset.tiff', file_size=self.file_size
        )

        self.collection.refresh_from_db()
        self.assertEqual(self.collection.total_data_size, size_before + self.file_size)
