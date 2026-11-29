"""
A remote made of an S3 bucket for objects and one DynamoDB item for the lock.

The bucket, the table and an IAM policy that allows syncing are created together as one
CloudFormation stack, rendered from the remote's settings by
:py:func:`~safe_static_sync.backends.s3_dynamodb.stack_template`. Credentials and the
default region come from the standard AWS credential chain. Configured as::

    [tool.safe-static-sync.remotes.aws]
    type = "s3-dynamodb"
    bucket = "example-bucket"
    lock-table = "example-lock-table"
    prefix = ""                      # optional
    region = "us-east-1"             # optional
    lease-seconds = 900              # optional
"""

import datetime
import json
import mimetypes
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, override

import boto3
from botocore.exceptions import ClientError, NoCredentialsError, NoRegionError

from safe_static_sync.backends import (
    Infrastructure,
    Lock,
    LockHeldError,
    LockLostError,
    ObjectStore,
    ProvisioningError,
    ProvisioningState,
)
from safe_static_sync.config import ConfigError, S3DynamoDBRemote

if TYPE_CHECKING:
    from types_boto3_cloudformation.client import CloudFormationClient
    from types_boto3_cloudformation.type_defs import StackTypeDef
    from types_boto3_dynamodb.client import DynamoDBClient
    from types_boto3_dynamodb.type_defs import AttributeValueTypeDef
    from types_boto3_s3.client import S3Client

LOCK_ITEM_ID = "safe-static-sync"
"""
The ``id`` of the one item ever written to the lock table.
"""

IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
"""
Sent with blobs, which never change under their key and may be cached forever.
"""

MUTABLE_CACHE_CONTROL = "public, max-age=300"
"""
Sent with live objects and the history, which are replaced in place.
"""

LOCK_TABLE_CAPACITY = {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1}
"""
The capacity the lock table is given.

One unit each way is far more than one lock item needs, and provisioned capacity this
small is free where on-demand capacity is not.
"""

SETTLED_STACK_STATUSES = frozenset(
    {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"}
)
"""
Stack statuses that a new update can be applied on top of.
"""


def _code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


def _message(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Message", "")


def _is_missing(error: ClientError) -> bool:
    return _code(error) in {"NoSuchKey", "404", "NotFound"}


def _no_credentials() -> ConfigError:
    return ConfigError(
        "no AWS credentials were found; set AWS_PROFILE, or configure a default "
        "profile with `aws configure`"
    )


def _not_provisioned(what: str) -> ProvisioningError:
    return ProvisioningError(
        f"{what} does not exist yet; run `safe-static-sync provision` first"
    )


class S3Store(ObjectStore):
    """
    Objects in one bucket, under an optional key prefix.
    """

    def __init__(self, client: S3Client, bucket: str, prefix: str) -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = prefix

    def _key(self, key: str) -> str:
        return self.prefix + key

    def _cache_control(self, key: str) -> str:
        is_blob = "/.history/" in key
        return IMMUTABLE_CACHE_CONTROL if is_blob else MUTABLE_CACHE_CONTROL

    def _content_type(self, key: str) -> str:
        return mimetypes.guess_type(key)[0] or "application/octet-stream"

    @override
    def download(self, key: str, destination: Path) -> None:
        try:
            self.client.download_file(self.bucket, self._key(key), str(destination))
        except NoCredentialsError as error:
            raise _no_credentials() from error
        except ClientError as error:
            if _code(error) == "NoSuchBucket":
                raise _not_provisioned(f"bucket {self.bucket}") from error
            if _is_missing(error):
                raise KeyError(key) from error
            raise

    @override
    def upload(self, key: str, source: Path) -> None:
        self.client.upload_file(
            str(source),
            self.bucket,
            self._key(key),
            ExtraArgs={
                "CacheControl": self._cache_control(key),
                "ContentType": self._content_type(key),
            },
        )

    @override
    def copy(self, source: str, destination: str) -> None:
        self.client.copy_object(
            Bucket=self.bucket,
            Key=self._key(destination),
            CopySource={"Bucket": self.bucket, "Key": self._key(source)},
            MetadataDirective="REPLACE",
            CacheControl=self._cache_control(destination),
            ContentType=self._content_type(destination),
        )

    @override
    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._key(key))

    @override
    def destroy(self, key: str) -> None:
        full_key = self._key(key)
        listing = self.client.list_object_versions(Bucket=self.bucket, Prefix=full_key)
        generations = [*listing.get("Versions", []), *listing.get("DeleteMarkers", [])]
        for generation in generations:
            if generation["Key"] == full_key and generation.get("VersionId"):
                self.client.delete_object(
                    Bucket=self.bucket, Key=full_key, VersionId=generation["VersionId"]
                )
        self.client.delete_object(Bucket=self.bucket, Key=full_key)

    @override
    def stat(self, key: str) -> int | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=self._key(key))
        except ClientError as error:
            if _is_missing(error):
                return None
            raise
        return response["ContentLength"]


class DynamoLock(Lock):
    """
    A lease held as one item, taken and given up with conditional writes.
    """

    def __init__(
        self, client: DynamoDBClient, table: str, lease_seconds: float
    ) -> None:
        self.client = client
        self.table = table
        self.lease_seconds = lease_seconds
        self.token: str | None = None

    def _read(self) -> dict[str, AttributeValueTypeDef] | None:
        response = self.client.get_item(
            TableName=self.table,
            Key={"id": {"S": LOCK_ITEM_ID}},
            ConsistentRead=True,
        )
        return response.get("Item")

    @override
    def acquire(self, owner: str) -> None:
        now = time.time()
        token = str(uuid.uuid4())
        since = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
        try:
            self.client.put_item(
                TableName=self.table,
                Item={
                    "id": {"S": LOCK_ITEM_ID},
                    "owner": {"S": owner},
                    "since": {"S": since},
                    "expires": {"N": str(now + self.lease_seconds)},
                    "token": {"S": token},
                },
                ConditionExpression="attribute_not_exists(id) OR expires < :now",
                ExpressionAttributeValues={":now": {"N": str(now)}},
            )
        except NoCredentialsError as error:
            raise _no_credentials() from error
        except ClientError as error:
            if _code(error) == "ResourceNotFoundException":
                raise _not_provisioned(f"lock table {self.table}") from error
            if _code(error) != "ConditionalCheckFailedException":
                raise
            held = self._read() or {}
            raise LockHeldError(
                held.get("owner", {}).get("S", "another run"),
                held.get("since", {}).get("S", "an unknown time"),
            ) from error
        self.token = token

    @override
    def renew(self) -> None:
        now = time.time()
        try:
            self.client.update_item(
                TableName=self.table,
                Key={"id": {"S": LOCK_ITEM_ID}},
                UpdateExpression="SET expires = :expires",
                ConditionExpression="#token = :token AND expires > :now",
                ExpressionAttributeNames={"#token": "token"},
                ExpressionAttributeValues={
                    ":expires": {"N": str(now + self.lease_seconds)},
                    ":token": {"S": self.token or ""},
                    ":now": {"N": str(now)},
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            raise LockLostError(
                "the lock was lost before it could be renewed"
            ) from error

    @override
    def release(self) -> None:
        if self.token is None:
            return
        try:
            self.client.delete_item(
                TableName=self.table,
                Key={"id": {"S": LOCK_ITEM_ID}},
                ConditionExpression="#token = :token",
                ExpressionAttributeNames={"#token": "token"},
                ExpressionAttributeValues={":token": {"S": self.token}},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        self.token = None


def stack_template(settings: S3DynamoDBRemote, description: str) -> dict[str, Any]:
    """
    Render the CloudFormation template for one remote's resources.

    Every name comes from the remote's settings: the bucket and lock table are named as
    configured, and the policy is the bucket's name with ``-sync`` added. The policy
    allows exactly what syncing does and is attached to nobody.
    """
    bucket, prefix = settings.bucket, settings.prefix
    blocked = [
        "BlockPublicAcls",
        "BlockPublicPolicy",
        "IgnorePublicAcls",
        "RestrictPublicBuckets",
    ]
    statements = [
        {
            "Sid": "Objects",
            "Effect": "Allow",
            "Action": [
                "s3:GetObject",
                "s3:PutObject",
                "s3:DeleteObject",
                "s3:DeleteObjectVersion",
            ],
            "Resource": {"Fn::Sub": "${Bucket.Arn}/" + prefix + "*"},
        },
        {
            "Sid": "ObjectListing",
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:ListBucketVersions"],
            "Resource": {"Fn::GetAtt": ["Bucket", "Arn"]},
        },
        {
            "Sid": "Lock",
            "Effect": "Allow",
            "Action": [
                "dynamodb:GetItem",
                "dynamodb:PutItem",
                "dynamodb:UpdateItem",
                "dynamodb:DeleteItem",
                "dynamodb:DescribeTable",
            ],
            "Resource": {"Fn::GetAtt": ["LockTable", "Arn"]},
        },
    ]
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": description,
        "Resources": {
            "Bucket": {
                "Type": "AWS::S3::Bucket",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "BucketName": bucket,
                    "PublicAccessBlockConfiguration": dict.fromkeys(blocked, True),
                },
            },
            "LockTable": {
                "Type": "AWS::DynamoDB::Table",
                "Properties": {
                    "TableName": settings.lock_table,
                    "BillingMode": "PROVISIONED",
                    "ProvisionedThroughput": LOCK_TABLE_CAPACITY,
                    "AttributeDefinitions": [
                        {"AttributeName": "id", "AttributeType": "S"}
                    ],
                    "KeySchema": [{"AttributeName": "id", "KeyType": "HASH"}],
                },
            },
            "SyncPolicy": {
                "Type": "AWS::IAM::ManagedPolicy",
                "Properties": {
                    "ManagedPolicyName": f"{bucket}-sync",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": statements,
                    },
                },
            },
        },
        "Outputs": {"SyncPolicyArn": {"Value": {"Ref": "SyncPolicy"}}},
    }


class StackInfrastructure(Infrastructure):
    """
    The bucket, lock table and sync policy, managed as one CloudFormation stack.

    The stack is named after the bucket. Creating it needs far broader permissions than
    syncing does, so
    :py:meth:`~safe_static_sync.backends.s3_dynamodb.StackInfrastructure.provision` is
    run with an administrator's credentials and everything else with an identity that
    holds only the sync policy.
    """

    def __init__(
        self, session: boto3.session.Session, settings: S3DynamoDBRemote
    ) -> None:
        self.settings = settings
        self.bucket = settings.bucket
        self.table = settings.lock_table
        self.stack_name = self.bucket.replace(".", "-")
        self.cloudformation: CloudFormationClient = session.client("cloudformation")
        self.s3: S3Client = session.client("s3")
        self.dynamodb: DynamoDBClient = session.client("dynamodb")

    def _stack(self) -> StackTypeDef | None:
        try:
            found = self.cloudformation.describe_stacks(StackName=self.stack_name)
        except NoCredentialsError as error:
            raise _no_credentials() from error
        except ClientError as error:
            if "does not exist" in _message(error):
                return None
            raise
        return found["Stacks"][0]

    def _template(self, description: str) -> str:
        """
        Render the template, keeping the description of a stack that already exists.
        """
        stack = self._stack()
        if stack is not None:
            description = stack.get("Description", description)
        return json.dumps(stack_template(self.settings, description), indent=2)

    @override
    def state(self) -> ProvisioningState:
        stack = self._stack()
        if stack is None:
            return ProvisioningState.ABSENT
        status = stack["StackStatus"]
        if status in SETTLED_STACK_STATUSES:
            return ProvisioningState.READY
        if status.endswith("_IN_PROGRESS"):
            return ProvisioningState.IN_PROGRESS
        return ProvisioningState.BROKEN

    @override
    def plan(self, description: str) -> str:
        return (
            f"CloudFormation stack {self.stack_name}, from this template:\n"
            + self._template(description)
        )

    @override
    def provision(self, description: str) -> None:
        state = self.state()
        if state in {ProvisioningState.BROKEN, ProvisioningState.IN_PROGRESS}:
            raise ProvisioningError(
                f"stack {self.stack_name} is {state}; wait for it or delete it in "
                "the CloudFormation console, then provision again"
            )
        template = self._template(description)
        if state is ProvisioningState.ABSENT:
            self.cloudformation.create_stack(
                StackName=self.stack_name,
                TemplateBody=template,
                Capabilities=["CAPABILITY_NAMED_IAM"],
            )
            created = self.cloudformation.get_waiter("stack_create_complete")
            created.wait(StackName=self.stack_name)
            return
        try:
            self.cloudformation.update_stack(
                StackName=self.stack_name,
                TemplateBody=template,
                Capabilities=["CAPABILITY_NAMED_IAM"],
            )
        except ClientError as error:
            if "No updates are to be performed" in _message(error):
                return
            raise
        updated = self.cloudformation.get_waiter("stack_update_complete")
        updated.wait(StackName=self.stack_name)

    def _table_problems(self) -> list[str]:
        try:
            table = self.dynamodb.describe_table(TableName=self.table)["Table"]
        except ClientError as error:
            if _code(error) != "ResourceNotFoundException":
                raise
            return [f"lock table {self.table} does not exist"]
        found = []
        if table["KeySchema"] != [{"AttributeName": "id", "KeyType": "HASH"}]:
            found.append(f"lock table {self.table} is not keyed by a string `id`")
        on_demand = table.get("BillingModeSummary", {}).get("BillingMode")
        capacity = table.get("ProvisionedThroughput", {})
        is_minimal = all(capacity.get(k) == v for k, v in LOCK_TABLE_CAPACITY.items())
        if on_demand == "PAY_PER_REQUEST" or not is_minimal:
            found.append(
                f"lock table {self.table} is not provisioned at 1 read and 1 write "
                "unit, so it may cost money"
            )
        return found

    @override
    def problems(self) -> list[str]:
        state = self.state()
        if state is not ProvisioningState.READY:
            return [f"stack {self.stack_name} is {state}"]
        found = []
        try:
            self.s3.head_bucket(Bucket=self.bucket)
        except ClientError:
            found.append(f"bucket {self.bucket} does not exist or cannot be reached")
        return [*found, *self._table_problems()]


def open_backend(
    settings: S3DynamoDBRemote,
) -> tuple[S3Store, DynamoLock, StackInfrastructure]:
    """
    Open the bucket and lock table an S3 remote's settings name.

    Raises
    ------
    ConfigError
        If no region is given in the settings or in the AWS configuration.
    """
    session = boto3.session.Session(region_name=settings.region)
    try:
        store = S3Store(session.client("s3"), settings.bucket, settings.prefix)
        lock = DynamoLock(
            session.client("dynamodb"), settings.lock_table, settings.lease_seconds
        )
        return store, lock, StackInfrastructure(session, settings)
    except NoRegionError as error:
        raise ConfigError(
            "no AWS region is set; add `region` to the remote's table, or configure "
            "a default region with `aws configure`"
        ) from error
