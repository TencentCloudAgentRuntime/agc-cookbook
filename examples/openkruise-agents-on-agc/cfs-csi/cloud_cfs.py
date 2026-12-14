"""Resolve a Tencent Cloud CFS Standard NFS export by file system and VPC ID."""

import ipaddress
import json
import os
import sys
from pathlib import Path

CACHE = Path(".build/cloud-cfs.json")


def settings():
    return {
        key: os.environ[key]
        for key in ("TENCENTCLOUD_REGION", "CFS_FS_ID", "CFS_VPC_ID")
    }


def resolve(filesystems, targets, params):
    fs_id = params["CFS_FS_ID"]
    fs = [f for f in filesystems if f["FileSystemId"] == fs_id]
    if len(fs) != 1 or fs[0]["LifeCycleState"] != "available":
        raise ValueError("Expected one available CFS in this region")
    if fs[0]["Protocol"] != "NFS" or fs[0]["StorageType"] != "SD":
        raise ValueError("This lab requires Tencent Cloud CFS Standard (SD), NFS")
    matches = [
        t
        for t in targets
        if t["FileSystemId"] == fs_id
        and t.get("VpcId") == params["CFS_VPC_ID"]
        and t["LifeCycleState"] == "available"
    ]
    if len(matches) != 1:
        raise ValueError(
            "Expected exactly one available CFS mount target in CFS_VPC_ID"
        )
    return str(ipaddress.IPv4Address(matches[0]["IpAddress"]))


def query(params):
    from tencentcloud.cfs.v20190719 import cfs_client, models
    from tencentcloud.common import credential

    cred = credential.Credential(
        os.environ["TENCENTCLOUD_SECRET_ID"],
        os.environ["TENCENTCLOUD_SECRET_KEY"],
        os.environ.get("TENCENTCLOUD_SESSION_TOKEN"),
    )
    client = cfs_client.CfsClient(cred, params["TENCENTCLOUD_REGION"])
    fs = models.DescribeCfsFileSystemsRequest()
    mount = models.DescribeMountTargetsRequest()
    fs.FileSystemId = mount.FileSystemId = params["CFS_FS_ID"]
    systems = json.loads(client.DescribeCfsFileSystems(fs).to_json_string())
    targets = json.loads(client.DescribeMountTargets(mount).to_json_string())
    return resolve(systems["FileSystems"], targets["MountTargets"], params)


def main():
    params = settings()
    if sys.argv[1:] == ["--cached"]:
        cache = json.loads(CACHE.read_text())
        if cache["source"] != params:
            sys.exit("Region, CFS ID or VPC changed since verification")
        print(ipaddress.IPv4Address(cache["ip"]))
        return
    if sys.argv[1:]:
        sys.exit("Usage: python3 cloud_cfs.py [--cached]")
    ip = query(params)
    os.umask(0o077)
    CACHE.parent.mkdir(exist_ok=True)
    with CACHE.open("x") as stream:
        json.dump({"source": params, "ip": ip}, stream)
    print("Verified Tencent Cloud CFS Standard (NFS) in the requested VPC")


if __name__ == "__main__":
    main()
