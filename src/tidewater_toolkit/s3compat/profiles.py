"""Provider profiles: what an S3-compatible provider is, as data, not code.

A profile says where the provider answers (an address per region), which regions it has, which
features it offers, which kinds of default encryption, how bucket names and regions are sent, and its
list prices (settings a person may change; unset means "no price set", never a guess). Keys are never
part of a profile: they come from the person's own AWS-style config profile (~/.aws/config and
credentials, or the AWS_* environment), named by `keys_profile` in the plug-in's settings.

A provider plug-in declares its profile in a TOML file or a dict; `profile_from_dict` checks it and
says in plain words what is wrong. Two profiles are built in: AWS itself and LocalStack (tests and
development on this machine).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ..settings import TomlProblem, near, shown, shown_path, toml_table

# Every feature a profile may declare, with the words people see.
FEATURES: dict[str, str] = {
    "versioning": "Versioning",
    "lifecycle": "Lifecycle rules",
    "encryption": "Default encryption",
    "object_lock": "Object lock",
    "logging": "Access logs",
    "policy": "Bucket policies",
    "replication": "Replication",
    "notifications": "Event notifications",
    "metrics": "Request metrics",
    "cors": "CORS (browser access)",
    "public_access_block": "Public access block",
    "ownership_controls": "Object ownership (ACLs off)",
    "tagging": "Bucket tags",
}
ENCRYPTION_KINDS = ("SSE-S3", "SSE-KMS")
PRICE_KEYS = {
    "storage_gb_month": "Storage, per GB a month",
    "egress_gb": "Data out, per GB",
    "class_a_per_1000": "Writes and lists, per 1,000",
    "class_b_per_1000": "Reads, per 1,000",
}
ADDRESSING = ("virtual", "path")
NOT_ON_PROVIDER = "not on this provider"

_KEY_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
_REGION_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ANY_REGION_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?")    # a region of any provider
_PLACEHOLDER_RE = re.compile(r"{([a-z_]+)}")
# Words that would mean keys are being put in a Tidewater file: refused in any profile.
_KEY_WORDS = re.compile(r"(?i)(secret|access_?key|password|token|credential)")


class ProfileError(ValueError):
    """A profile that cannot be used, said in plain words."""


@dataclass(frozen=True)
class Profile:
    """One S3-compatible provider.

    endpoint: the address, with {region} and any names listed in endpoint_values (like {account_id}
    for a provider whose address holds the account), or "" for AWS's own addresses.
    features: what the provider offers (keys of FEATURES); everything else is "not on this provider".
    always_private / always_encrypted / https_only: what the provider holds on its own, so a guardrail
    the bucket cannot be told is still met (and said so) rather than named as a limit.
    """

    key: str
    label: str
    heading: str
    endpoint: str
    regions: tuple[str, ...]
    default_region: str
    features: frozenset[str]
    encryption_kinds: tuple[str, ...] = ("SSE-S3",)
    addressing: str = "virtual"
    location_constraint: bool = True      # CreateBucket sends the region (AWS: not for us-east-1)
    always_private: bool = False
    always_encrypted: bool = False
    https_only: bool = False
    endpoint_values: tuple[str, ...] = ()  # names the endpoint needs from settings, like account_id
    prices: Mapping[str, float | None] = field(default_factory=dict)
    notes: Mapping[str, str] = field(default_factory=dict)  # feature -> why it is missing or limited
    for_tests: bool = False               # LocalStack: keeps settings but does not enforce them

    def offers(self, feature: str) -> bool:
        """Whether the provider has a feature. A name that is no feature is refused, so a typing error does not read as "no"."""
        if feature not in FEATURES:
            raise ProfileError(f"{feature!r} is not a feature a profile can declare")
        return feature in self.features

    def why_not(self, feature: str) -> str:
        """The words for a feature this provider lacks."""
        note = self.notes.get(feature)
        return f"{FEATURES[feature]}: {NOT_ON_PROVIDER}" + (f" ({note})" if note else "")

    def endpoint_for(self, region: str, values: Mapping[str, str] | None = None) -> str | None:
        """The address for one region; None means AWS's own address (boto3 picks it)."""
        if region not in self.regions and "*" not in self.regions:
            raise ProfileError(f"{self.label} has no region {region!r}; it has {', '.join(self.regions)}")
        if not ANY_REGION_RE.fullmatch(region):    # "*" lets any name in, and the name becomes part of the address
            raise ProfileError(f"{shown(region)!r} is not a region name")
        if not self.endpoint:
            return None
        values = dict(values or {})
        missing = [n for n in self.endpoint_values if not values.get(n)]
        if missing:
            raise ProfileError(f"{self.label}'s address needs {', '.join(missing)} in the settings")
        for name, value in values.items():
            if name in self.endpoint_values and not re.fullmatch(r"[A-Za-z0-9-]{1,64}", str(value)):
                raise ProfileError(f"{name} may hold only letters, digits and hyphens")
        return self.endpoint.format(region=region, **{n: values[n] for n in self.endpoint_values})

    def price(self, key: str, overrides: Mapping[str, float] | None = None) -> float | None:
        """A list price, the settings' value first; None: no price set (shown as such, never zero)."""
        if overrides and overrides.get(key) is not None:
            return float(overrides[key])
        value = self.prices.get(key)
        return None if value is None else float(value)

    def to_dict(self) -> dict[str, Any]:
        """The profile as plain data, which profile_from_dict reads back."""
        return {"key": self.key, "label": self.label, "heading": self.heading, "endpoint": self.endpoint,
                "regions": list(self.regions), "default_region": self.default_region,
                "features": sorted(self.features), "encryption_kinds": list(self.encryption_kinds),
                "addressing": self.addressing, "location_constraint": self.location_constraint,
                "always_private": self.always_private, "always_encrypted": self.always_encrypted,
                "https_only": self.https_only, "endpoint_values": list(self.endpoint_values),
                "prices": dict(self.prices), "notes": dict(self.notes), "for_tests": self.for_tests}


def _strings(d: Mapping[str, Any], name: str) -> tuple[str, ...]:
    value = d.get(name, ())
    if not isinstance(value, (list, tuple, set, frozenset)) or not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{name} must be a list of words")
    return tuple(value)


def _flag(d: Mapping[str, Any], name: str, default: bool) -> bool:
    value = d.get(name, default)
    if not isinstance(value, bool):
        raise ProfileError(f"{name} must be true or false")
    return value


def profile_from_dict(d: Mapping[str, Any]) -> Profile:
    """A profile from plain data (a TOML table), checked; ProfileError says what is wrong."""
    if not isinstance(d, Mapping):
        raise ProfileError("a profile is a table of settings")
    for name in _walk_keys(d):
        if _KEY_WORDS.search(name):
            raise ProfileError(f"{shown(name)!r}: keys never go in a profile; they come from the person's own AWS-style "
                               "config profile (keys_profile)")
    known = set(Profile.__dataclass_fields__)
    unknown = sorted(set(d) - known)
    if unknown:
        raise ProfileError(f"unknown profile settings: {shown(', '.join(map(str, unknown)))}{near(unknown[0], known)}")
    for name in ("key", "label", "endpoint"):
        if not isinstance(d.get(name), str):
            raise ProfileError(f"{name} is required, as text")
    key = d["key"]
    if not _KEY_RE.fullmatch(key):
        raise ProfileError("key uses lowercase letters, digits and single hyphens, like r2")
    regions = _strings(d, "regions")
    if not regions:
        raise ProfileError("regions must name at least one region")
    for region in regions:
        if region != "*" and not _REGION_RE.fullmatch(region):
            raise ProfileError(f"{shown(region)!r} is not a region name")
    default_region = d.get("default_region", regions[0])
    if default_region not in regions or default_region == "*":
        raise ProfileError("default_region must be one of the regions")
    features = _strings(d, "features")
    unknown_features = sorted(set(features) - set(FEATURES))
    if unknown_features:
        raise ProfileError(f"unknown features: {shown(', '.join(unknown_features))} (known: {', '.join(FEATURES)})")
    kinds = _strings(d, "encryption_kinds") if "encryption_kinds" in d else ("SSE-S3",)
    if not set(kinds) <= set(ENCRYPTION_KINDS):
        raise ProfileError(f"encryption_kinds may be {' and '.join(ENCRYPTION_KINDS)}")
    if "encryption" in features and not kinds:
        raise ProfileError("a profile with encryption names at least one kind in encryption_kinds")
    addressing = d.get("addressing", "virtual")
    if addressing not in ADDRESSING:
        raise ProfileError("addressing is virtual or path")
    values = _strings(d, "endpoint_values")
    endpoint = d["endpoint"]
    if endpoint:
        named = set(_PLACEHOLDER_RE.findall(endpoint))
        if not named <= {"region", *values}:
            raise ProfileError(f"the endpoint names {', '.join(sorted(named - {'region', *values}))}, "
                               "which endpoint_values does not list")
        from .addresses import EndpointRefused, check_endpoint
        try:
            check_endpoint(_PLACEHOLDER_RE.sub("x", endpoint))
        except EndpointRefused as e:
            raise ProfileError(str(e)) from e
    prices = d.get("prices", {})
    if not isinstance(prices, Mapping) or not set(prices) <= set(PRICE_KEYS):
        raise ProfileError(f"prices may set {', '.join(PRICE_KEYS)}")
    for name, value in prices.items():
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0):
            raise ProfileError(f"price {name} must be a number of dollars, 0 or more")
    notes = d.get("notes", {})
    if not isinstance(notes, Mapping) or not set(notes) <= set(FEATURES) or \
            not all(isinstance(v, str) for v in notes.values()):
        raise ProfileError("notes map a feature to a few words")
    return Profile(key=key, label=d["label"], heading=str(d.get("heading", d["label"])), endpoint=endpoint,
                   regions=regions, default_region=default_region, features=frozenset(features),
                   encryption_kinds=kinds if "encryption" in features else (), addressing=addressing,
                   location_constraint=_flag(d, "location_constraint", True),
                   always_private=_flag(d, "always_private", False),
                   always_encrypted=_flag(d, "always_encrypted", False), https_only=_flag(d, "https_only", False),
                   endpoint_values=values, prices=dict(prices), notes=dict(notes),
                   for_tests=_flag(d, "for_tests", False))


def _walk_keys(d: Any) -> list[str]:
    out: list[str] = []
    if isinstance(d, Mapping):
        for k, v in d.items():
            out.append(str(k))
            if k != "notes":
                out.extend(_walk_keys(v))
    return out


def load_profile(path: str | Path) -> Profile:
    """A profile from a TOML file (the whole file, or its [profile] table)."""
    try:
        data = toml_table(path)
    except FileNotFoundError:
        raise ProfileError(f"profile file not found: {shown_path(path)}") from None
    except TomlProblem as e:
        raise ProfileError(f"the profile file {shown_path(path)} {e}") from None
    return profile_from_dict(data.get("profile", data))


# AWS S3 itself: every feature, both encryption kinds; addresses are AWS's own.
AWS = profile_from_dict({
    "key": "aws", "label": "Amazon S3", "heading": "Amazon S3", "endpoint": "",
    "regions": ["us-east-1", "*"], "default_region": "us-east-1", "features": list(FEATURES),
    "encryption_kinds": list(ENCRYPTION_KINDS), "always_encrypted": True,
    # AWS's list prices are tw-s3's own (prices.py, by storage class and region); none here.
})

# LocalStack on this machine: tests and development only. It keeps every bucket setting S3 has, but
# does not enforce them (a "private" bucket is not really guarded), so pages say it is for tests.
LOCALSTACK = profile_from_dict({
    "key": "localstack", "label": "LocalStack", "heading": "LocalStack (tests)",
    "endpoint": "http://localhost:4566", "regions": ["us-east-1", "*"], "default_region": "us-east-1",
    "features": list(FEATURES), "encryption_kinds": list(ENCRYPTION_KINDS), "addressing": "path",
    "for_tests": True, "prices": {"storage_gb_month": 0, "egress_gb": 0, "class_a_per_1000": 0, "class_b_per_1000": 0},
})

BUILT_IN: dict[str, Profile] = {p.key: p for p in (AWS, LOCALSTACK)}
