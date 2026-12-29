"""An S3 stand-in that answers as a provider with a given profile would: for tests and sample mode.

It keeps buckets in memory and answers the engine's calls with botocore's own errors (NoSuchBucket,
NoSuchTagSet, BucketNotEmpty, ...). A call for a feature the profile does not offer is answered
NotImplemented, as a provider without it does. Every call is recorded in `calls`.

STAND_IN_CASES maps each feature to the calls that read and change it, so a test can show that every
feature a profile may declare has a stand-in case.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from botocore.exceptions import ClientError

from .engine import UNSET_CODES
from .profiles import FEATURES, Profile

STAND_IN_CASES: dict[str, tuple[str, ...]] = {
    "versioning": ("get_bucket_versioning", "put_bucket_versioning"),
    "encryption": ("get_bucket_encryption", "put_bucket_encryption"),
    "public_access_block": ("get_public_access_block", "put_public_access_block"),
    "ownership_controls": ("get_bucket_ownership_controls", "put_bucket_ownership_controls"),
    "policy": ("get_bucket_policy", "put_bucket_policy"),
    "lifecycle": ("get_bucket_lifecycle_configuration", "put_bucket_lifecycle_configuration"),
    "tagging": ("get_bucket_tagging", "put_bucket_tagging"),
    "object_lock": ("get_object_lock_configuration",),   # set only by create_bucket (ObjectLockEnabledForBucket)
    "logging": ("get_bucket_logging",),
    "replication": ("get_bucket_replication",),
    "notifications": ("get_bucket_notification_configuration",),
    "metrics": ("list_bucket_metrics_configurations",),
    "cors": ("get_bucket_cors",),
}
_FEATURE_OF = {method: feature for feature, methods in STAND_IN_CASES.items() for method in methods}
assert set(STAND_IN_CASES) == set(FEATURES)


def error(code: str, operation: str, message: str = "") -> ClientError:
    """An error of S3 as botocore raises it, so the engine reads its code in the usual way."""
    return ClientError({"Error": {"Code": code, "Message": message or code}}, operation)


def _operation(method: str) -> str:
    return "".join(part.title() for part in method.split("_"))


class StandInS3:
    """One provider's S3 answers. buckets: {name: {"region", "settings": {feature: value}, "objects",
    "uploads"}}; fail: {method: error code} answers that call with an error, once per call."""

    def __init__(self, profile: Profile, buckets: dict[str, dict[str, Any]] | None = None,
                 fail: dict[str, str] | None = None) -> None:
        self.profile = profile
        self.buckets: dict[str, dict[str, Any]] = copy.deepcopy(buckets or {})
        self.fail = dict(fail or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []

    # ------------------------------------------------------------ helpers

    def _enter(self, method: str, kw: dict[str, Any]) -> None:
        self.calls.append((method, copy.deepcopy(kw)))
        if method in self.fail:
            raise error(self.fail[method], _operation(method))
        feature = _FEATURE_OF.get(method)
        if feature and not self.profile.offers(feature):
            raise error("NotImplemented", _operation(method), "A header you provided implies functionality that is "
                                                               "not implemented")

    def _bucket(self, method: str, name: str) -> dict[str, Any]:
        if name not in self.buckets:
            raise error("NoSuchBucket", _operation(method), "The specified bucket does not exist")
        return self.buckets[name]

    def _get(self, method: str, kw: dict[str, Any], feature: str) -> Any:
        self._enter(method, kw)
        b = self._bucket(method, kw["Bucket"])
        if feature not in b["settings"]:
            if feature in UNSET_CODES:
                raise error(UNSET_CODES[feature], _operation(method))
            return None
        return copy.deepcopy(b["settings"][feature])

    def _put(self, method: str, kw: dict[str, Any], feature: str, value: Any) -> dict[str, Any]:
        self._enter(method, kw)
        self._bucket(method, kw["Bucket"])["settings"][feature] = copy.deepcopy(value)
        return {}

    # ------------------------------------------------------------ buckets

    def list_buckets(self, **kw: Any) -> dict[str, Any]:
        """All buckets by name, in one page, with one made-up time."""
        self._enter("list_buckets", kw)
        when = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return {"Buckets": [{"Name": n, "CreationDate": b.get("created", when)} for n, b in sorted(self.buckets.items())]}

    def get_bucket_location(self, **kw: Any) -> dict[str, Any]:
        """As S3 does: nothing for us-east-1."""
        self._enter("get_bucket_location", kw)
        region = self._bucket("get_bucket_location", kw["Bucket"])["region"]
        return {"LocationConstraint": None if region == "us-east-1" else region}

    def create_bucket(self, **kw: Any) -> dict[str, Any]:
        """A new empty bucket; refused when the name is taken, or when it asks for a lock the provider lacks."""
        self._enter("create_bucket", kw)
        name = kw["Bucket"]
        if name in self.buckets:
            raise error("BucketAlreadyOwnedByYou", "CreateBucket")
        region = (kw.get("CreateBucketConfiguration") or {}).get("LocationConstraint") or self.profile.default_region
        settings: dict[str, Any] = {}
        if kw.get("ObjectLockEnabledForBucket"):    # as S3 does: the lock on, and versioning with it
            if not self.profile.offers("object_lock"):
                raise error("NotImplemented", "CreateBucket", "A header you provided implies functionality that is "
                                                              "not implemented")
            settings = {"object_lock": {"ObjectLockEnabled": "Enabled"}, "versioning": "Enabled"}
        self.buckets[name] = {"region": region, "settings": settings, "objects": 0, "uploads": 0}
        return {"Location": f"/{name}"}

    def delete_bucket(self, **kw: Any) -> dict[str, Any]:
        """Refused with BucketNotEmpty while files or unfinished uploads are left."""
        self._enter("delete_bucket", kw)
        b = self._bucket("delete_bucket", kw["Bucket"])
        if b.get("objects") or b.get("uploads"):
            raise error("BucketNotEmpty", "DeleteBucket")
        del self.buckets[kw["Bucket"]]
        return {}

    def list_object_versions(self, **kw: Any) -> dict[str, Any]:
        """As many made-up versions as the bucket has objects, up to MaxKeys."""
        self._enter("list_object_versions", kw)
        n = self._bucket("list_object_versions", kw["Bucket"]).get("objects", 0)
        return {"Versions": [{"Key": f"made-up-{i}", "VersionId": str(i)} for i in range(min(n, kw.get("MaxKeys", 1000)))],
                "IsTruncated": n > kw.get("MaxKeys", 1000)}

    def list_multipart_uploads(self, **kw: Any) -> dict[str, Any]:
        """As many made-up uploads as the bucket has unfinished, up to MaxUploads."""
        self._enter("list_multipart_uploads", kw)
        n = self._bucket("list_multipart_uploads", kw["Bucket"]).get("uploads", 0)
        return {"Uploads": [{"Key": f"made-up-{i}", "UploadId": str(i)} for i in range(min(n, kw.get("MaxUploads", 1000)))]}

    # ------------------------------------------------------------ settings
    # Each get and put answers as S3 does: a setting that is not set gives S3's own error (_get), and one the
    # profile does not offer gives NotImplemented (_enter).

    def get_bucket_versioning(self, **kw: Any) -> dict[str, Any]:
        status = self._get("get_bucket_versioning", kw, "versioning")
        return {"Status": status} if status else {}

    def put_bucket_versioning(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_bucket_versioning", kw, "versioning", kw["VersioningConfiguration"]["Status"])

    def get_bucket_encryption(self, **kw: Any) -> dict[str, Any]:
        return {"ServerSideEncryptionConfiguration": self._get("get_bucket_encryption", kw, "encryption")}

    def put_bucket_encryption(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_bucket_encryption", kw, "encryption", kw["ServerSideEncryptionConfiguration"])

    def get_public_access_block(self, **kw: Any) -> dict[str, Any]:
        return {"PublicAccessBlockConfiguration": self._get("get_public_access_block", kw, "public_access_block")}

    def put_public_access_block(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_public_access_block", kw, "public_access_block", kw["PublicAccessBlockConfiguration"])

    def get_bucket_ownership_controls(self, **kw: Any) -> dict[str, Any]:
        return {"OwnershipControls": self._get("get_bucket_ownership_controls", kw, "ownership_controls")}

    def put_bucket_ownership_controls(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_bucket_ownership_controls", kw, "ownership_controls", kw["OwnershipControls"])

    def get_bucket_policy(self, **kw: Any) -> dict[str, Any]:
        return {"Policy": self._get("get_bucket_policy", kw, "policy")}

    def put_bucket_policy(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_bucket_policy", kw, "policy", kw["Policy"])

    def get_bucket_lifecycle_configuration(self, **kw: Any) -> dict[str, Any]:
        rules = self._get("get_bucket_lifecycle_configuration", kw, "lifecycle")
        small = self.buckets[kw["Bucket"]]["settings"].get("small_files")
        return {"Rules": rules, **({"TransitionDefaultMinimumObjectSize": small} if small else {})}

    def put_bucket_lifecycle_configuration(self, **kw: Any) -> dict[str, Any]:
        self._put("put_bucket_lifecycle_configuration", kw, "lifecycle", kw["LifecycleConfiguration"]["Rules"])
        settings = self.buckets[kw["Bucket"]]["settings"]
        settings.pop("small_files", None)       # as S3 does: a call that leaves the choice out sets it back
        if "TransitionDefaultMinimumObjectSize" in kw:
            settings["small_files"] = kw["TransitionDefaultMinimumObjectSize"]
        return {}

    def get_bucket_tagging(self, **kw: Any) -> dict[str, Any]:
        return {"TagSet": self._get("get_bucket_tagging", kw, "tagging")}

    def put_bucket_tagging(self, **kw: Any) -> dict[str, Any]:
        return self._put("put_bucket_tagging", kw, "tagging", kw["Tagging"]["TagSet"])

    def get_object_lock_configuration(self, **kw: Any) -> dict[str, Any]:
        return {"ObjectLockConfiguration": self._get("get_object_lock_configuration", kw, "object_lock")}

    def get_bucket_logging(self, **kw: Any) -> dict[str, Any]:
        found = self._get("get_bucket_logging", kw, "logging")
        return {"LoggingEnabled": found} if found else {}

    def get_bucket_replication(self, **kw: Any) -> dict[str, Any]:
        return {"ReplicationConfiguration": self._get("get_bucket_replication", kw, "replication")}

    def get_bucket_notification_configuration(self, **kw: Any) -> dict[str, Any]:
        return dict(self._get("get_bucket_notification_configuration", kw, "notifications") or {})

    def list_bucket_metrics_configurations(self, **kw: Any) -> dict[str, Any]:
        found = self._get("list_bucket_metrics_configurations", kw, "metrics")
        return {"MetricsConfigurationList": found or [], "IsTruncated": False}

    def get_bucket_cors(self, **kw: Any) -> dict[str, Any]:
        return {"CORSRules": self._get("get_bucket_cors", kw, "cors")}


class StandInAccess:
    """Stands in for EndpointAccess: one StandInS3 behind the engine's allowed-calls list."""

    def __init__(self, profile: Profile, s3: StandInS3 | None = None) -> None:
        from tidewater_toolkit.aws import GuardedClient, allow_list

        from .access import ENGINE_ALLOWED
        self.profile = profile
        self.s3 = s3 or StandInS3(profile)
        self._client = GuardedClient(self.s3, "s3", allow_list(ENGINE_ALLOWED)["s3"])

    def endpoint(self, region: str) -> str | None:
        """The address the profile gives, with a made-up word for each value it needs."""
        return self.profile.endpoint_for(region, {n: "made-up" for n in self.profile.endpoint_values})

    def client(self, service: str, region: str) -> Any:
        """The one stand-in client, for every service and region."""
        return self._client
