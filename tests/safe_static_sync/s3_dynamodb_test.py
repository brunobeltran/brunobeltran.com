from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from safe_static_sync.backends import (
    LockHeldError,
    LockLostError,
    ObjectStore,
    ProvisioningError,
    ProvisioningState,
    Remote,
    open_remote,
)
from safe_static_sync.config import S3DynamoDBRemote

SETTINGS = S3DynamoDBRemote(
    bucket="test-bucket", lock_table="test-lock", prefix="site/", region="us-east-1"
)


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Remote]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="test-bucket")
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="test-lock",
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            ProvisionedThroughput={"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        )
        yield open_remote("aws", SETTINGS)


def put(store: ObjectStore, key: str, data: bytes, tmp_path: Path) -> None:
    source = tmp_path / "upload"
    source.write_bytes(data)
    store.upload(key, source)


def test_objects_round_trip_under_the_prefix(remote: Remote, tmp_path: Path) -> None:
    store = remote.store
    put(store, "files/.history/2026-11/blob.txt", b"bytes", tmp_path)
    store.copy("files/.history/2026-11/blob.txt", "files/live.txt")

    store.download("files/live.txt", tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == b"bytes"
    assert store.stat("files/live.txt") == 5
    raw = boto3.client("s3", region_name="us-east-1")
    blob = raw.head_object(
        Bucket="test-bucket", Key="site/files/.history/2026-11/blob.txt"
    )
    live = raw.head_object(Bucket="test-bucket", Key="site/files/live.txt")
    assert "immutable" in blob["CacheControl"]
    assert "immutable" not in live["CacheControl"]
    assert live["ContentType"] == "text/plain"

    store.delete("files/live.txt")
    assert store.stat("files/live.txt") is None
    with pytest.raises(KeyError):
        store.download("files/live.txt", tmp_path / "copy")


def test_destroy_removes_every_generation_of_a_versioned_object(
    remote: Remote, tmp_path: Path
) -> None:
    raw = boto3.client("s3", region_name="us-east-1")
    raw.put_bucket_versioning(
        Bucket="test-bucket", VersioningConfiguration={"Status": "Enabled"}
    )
    put(remote.store, "files/secret.txt", b"one", tmp_path)
    put(remote.store, "files/secret.txt", b"two", tmp_path)
    remote.store.destroy("files/secret.txt")

    listing = raw.list_object_versions(Bucket="test-bucket", Prefix="site/files/secret")
    assert not listing.get("Versions")


def test_only_one_owner_holds_the_lock(remote: Remote, tmp_path: Path) -> None:
    other = open_remote("aws", SETTINGS)
    remote.lock.acquire("first")
    remote.lock.renew()
    with pytest.raises(LockHeldError, match="first"):
        other.lock.acquire("second")
    with pytest.raises(LockLostError):
        other.lock.renew()

    remote.lock.release()
    other.lock.acquire("second")
    other.lock.renew()


def test_an_expired_lease_can_be_taken_over_and_not_renewed(
    remote: Remote, tmp_path: Path
) -> None:
    expired = open_remote("aws", SETTINGS.model_copy(update={"lease_seconds": -1}))
    expired.lock.acquire("crashed")
    with pytest.raises(LockLostError):
        expired.lock.renew()
    remote.lock.acquire("next")
    expired.lock.release()
    remote.lock.renew()


@pytest.fixture
def unprovisioned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Remote]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        yield open_remote("aws", SETTINGS)


def test_using_a_remote_before_provisioning_says_to_provision(
    unprovisioned: Remote, tmp_path: Path
) -> None:
    with pytest.raises(ProvisioningError, match="lock table test-lock does not exist"):
        unprovisioned.lock.acquire("me")
    with pytest.raises(ProvisioningError, match="run `safe-static-sync provision`"):
        unprovisioned.store.download(".history.jsonl", tmp_path / "history")


def test_provisioning_creates_everything_once_and_keeps_its_first_description(
    unprovisioned: Remote, tmp_path: Path
) -> None:
    infrastructure = unprovisioned.infrastructure
    assert infrastructure.state() is ProvisioningState.ABSENT
    assert infrastructure.problems() == ["stack test-bucket is absent"]
    assert '"BucketName": "test-bucket"' in infrastructure.plan("Created by a test.")
    assert infrastructure.state() is ProvisioningState.ABSENT

    infrastructure.provision("Created by a test.")

    assert infrastructure.state() is ProvisioningState.READY
    assert infrastructure.problems() == []
    unprovisioned.lock.acquire("me")
    source = tmp_path / "file"
    source.write_text("bytes")
    unprovisioned.store.upload("files/a.txt", source)

    infrastructure.provision("Created by somebody else, later.")

    raw = boto3.client("cloudformation", region_name="us-east-1")
    stack = raw.describe_stacks(StackName="test-bucket")["Stacks"][0]
    assert stack["Description"] == "Created by a test."
    assert unprovisioned.store.stat("files/a.txt") == 5
    policies = boto3.client("iam", region_name="us-east-1").list_policies(Scope="Local")
    assert [p["PolicyName"] for p in policies["Policies"]] == ["test-bucket-sync"]


def test_a_lock_table_that_could_cost_money_is_a_problem(unprovisioned: Remote) -> None:
    unprovisioned.infrastructure.provision("Created by a test.")
    boto3.client("dynamodb", region_name="us-east-1").update_table(
        TableName="test-lock", BillingMode="PAY_PER_REQUEST"
    )
    assert unprovisioned.infrastructure.problems() == [
        "lock table test-lock is not provisioned at 1 read and 1 write unit, so it "
        "may cost money"
    ]
