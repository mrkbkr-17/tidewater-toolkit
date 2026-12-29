"""Clients for a provider's address, each behind the engine's allowed-calls list.

Keys come from the person's own AWS-style config profile (keys_profile), never from Tidewater files.
Every client is wrapped in the kit's GuardedClient: a call not on ENGINE_ALLOWED is refused before
anything is sent. The engine never reads, writes or deletes objects; it lists versions and unfinished
uploads (one each) only to see that a bucket is empty before it is deleted.

Addresses: https always, except a server on this machine (localhost, 127.0.0.1, ::1), which may be
http (LocalStack, a MinIO for tests). An address with a user name or password in it is refused.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Mapping

from tidewater_toolkit.aws import GuardedClient, allow_list

from .addresses import EndpointRefused, check_endpoint, is_loopback
from .profiles import Profile, ProfileError

__all__ = ["ENGINE_ALLOWED", "EndpointAccess", "EndpointRefused", "check_endpoint", "is_loopback"]

READS = (
    "ListBuckets", "GetBucketLocation", "GetBucketVersioning", "GetBucketEncryption", "GetPublicAccessBlock",
    "GetBucketOwnershipControls", "GetBucketPolicy", "GetBucketLifecycleConfiguration", "GetBucketTagging",
    "GetObjectLockConfiguration", "GetBucketLogging", "GetBucketReplication", "GetBucketNotificationConfiguration",
    "ListBucketMetricsConfigurations", "GetBucketCors",
    # Emptiness only, one entry each (MaxKeys=1, MaxUploads=1), before a delete.
    "ListObjectVersions", "ListMultipartUploads",
)
CHANGES = (
    "CreateBucket", "PutBucketVersioning", "PutBucketEncryption", "PutPublicAccessBlock",
    "PutBucketOwnershipControls", "PutBucketPolicy", "PutBucketLifecycleConfiguration", "PutBucketTagging",
    "DeleteBucket",
)
ENGINE_ALLOWED: dict[str, tuple[str, ...]] = {"s3": READS + CHANGES}
USER_AGENT = "tw-s3compat/1"
class EndpointAccess:
    """Clients for one profile. keys_profile: the person's own AWS-style profile (None: the usual
    AWS places). endpoint_values: what the profile's address needs (like account_id). endpoint_url:
    an address of the person's own, instead of the profile's (a LocalStack on another port, say).
    session_factory: tests pass one; it gets profile_name."""

    def __init__(self, profile: Profile, keys_profile: str | None = None,
                 endpoint_values: Mapping[str, str] | None = None, endpoint_url: str | None = None,
                 session_factory: Callable[..., Any] | None = None,
                 allow: Mapping[str, tuple[str, ...]] = ENGINE_ALLOWED) -> None:
        self.profile = profile
        self.keys_profile = keys_profile
        self.endpoint_values = dict(endpoint_values or {})
        self.endpoint_url = check_endpoint(endpoint_url) if endpoint_url else None
        self._factory = session_factory
        self._allowed = allow_list(allow)
        self._session: Any = None
        self._clients: dict[tuple[str, str], Any] = {}
        self._making = threading.RLock()        # one session, and one client made from it at a time, as in aws.AwsAccess

    def endpoint(self, region: str) -> str | None:
        """The address for a region, checked before any key is used with it. None: AWS's own, which boto3 picks."""
        if self.endpoint_url:
            return self.endpoint_url
        url = self.profile.endpoint_for(region, self.endpoint_values)
        return check_endpoint(url) if url else None

    def session(self) -> Any:
        """The boto3 session with the person's own keys, made when it is first needed."""
        with self._making:
            if self._session is None:
                kw = {"profile_name": self.keys_profile} if self.keys_profile else {}
                if self._factory is not None:
                    self._session = self._factory(**kw)
                else:
                    import boto3
                    self._session = boto3.Session(**kw)
            return self._session

    def client(self, service: str, region: str) -> Any:
        """A client that refuses every call not on the list before it is sent. One for each service and region is kept."""
        key = (service, region)
        with self._making:
            if key not in self._clients:
                if service not in self._allowed:
                    raise ProfileError(f"the engine makes no {service} calls")
                kw: dict[str, Any] = {"region_name": region}
                url = self.endpoint(region)
                if url:
                    kw["endpoint_url"] = url
                if self._factory is None:
                    from botocore.config import Config
                    kw["config"] = Config(signature_version="s3v4", user_agent_extra=USER_AGENT,
                                          s3={"addressing_style": self.profile.addressing})
                raw = self.session().client(service, **kw)
                self._clients[key] = GuardedClient(raw, service, self._allowed[service])
            return self._clients[key]
