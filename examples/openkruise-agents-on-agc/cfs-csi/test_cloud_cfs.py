"""Offline checks for selecting the only eligible cloud mount target."""

import unittest

from cloud_cfs import resolve


class CloudCfsTest(unittest.TestCase):
    def setUp(self):
        self.params = {"CFS_FS_ID": "cfs-example", "CFS_VPC_ID": "vpc-example"}
        self.fs = {
            "FileSystemId": "cfs-example",
            "LifeCycleState": "available",
            "StorageType": "SD",
            "Protocol": "NFS",
        }
        self.target = {
            "FileSystemId": "cfs-example",
            "LifeCycleState": "available",
            "VpcId": "vpc-example",
            "IpAddress": "10.0.0.10",
        }

    def test_select_cloud_export(self):
        self.assertEqual(resolve([self.fs], [self.target], self.params), "10.0.0.10")

    def test_reject_other_filesystems(self):
        for field in ("Protocol", "StorageType", "LifeCycleState", "FileSystemId"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                resolve([{**self.fs, field: "unexpected"}], [self.target], self.params)

    def test_reject_wrong_or_ambiguous_mount(self):
        for targets in (
            [],
            [self.target, self.target],
            *[
                [{**self.target, field: "unexpected"}]
                for field in ("FileSystemId", "VpcId", "LifeCycleState", "IpAddress")
            ],
        ):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                resolve([self.fs], targets, self.params)


if __name__ == "__main__":
    unittest.main()
