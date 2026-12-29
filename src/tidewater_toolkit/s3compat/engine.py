"""The engine: list, read back, check, plan and apply buckets on any S3-compatible profile.

Plans are the exact, ordered calls apply makes (the kit's Call), sealed with a checksum, so the plan
shown is the plan applied. What the engine manages on a bucket is the guardrails and the bucket's
record:

    private           public access block, all four switches on
    ACLs off          object ownership: bucket owner enforced
    versioning        on
    encryption        on, of the recipe's kind (SSE-S3, or SSE-KMS with a key)
    TLS only          a bucket-policy statement that refuses plain http
    lifecycle         old versions and unfinished uploads cleared after the recipe's days
    record            the bucket's tags (ManagedBy and the recipe's own)

A feature the provider lacks is "not on this provider" in the plan and the check, and no call is made
for it. A guardrail the provider cannot hold is a provider limit, said by name; one the provider holds
on its own (always private, always encrypted, https only) is said to be met by the provider. The
other features (object lock, access logs, replication, notifications, request metrics, CORS) are read
back for the pages, never changed here. Object lock is the one of them a recipe may ask for, and only
when the bucket is made (it cannot be set later here, and never turned off): CreateBucket then carries
ObjectLockEnabledForBucket, and apply reads it back.

Delete: only an empty bucket this tool manages, with its name typed back; both are looked at again right before the call.
A change plan sends whole sets of tags, access rules, clear-up rules and encryption settings, so it is applied only while the
bucket still has the sets it was made from. What the bucket holds beside them and the plan does not speak of goes back as it
was read ("kept" in a fact's value): a policy's Id and version, the bucket key and the blocked kinds of encryption, and the
choice for small files in the clear-up rules. A change that has the provider start to
delete old versions, or delete old versions or files sooner, needs the name typed back too.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from tidewater_toolkit import measure
from tidewater_toolkit.apply import error_code, method_name, run_calls
from tidewater_toolkit.aws import CallRefused
from tidewater_toolkit.plan import Call, PlanError, check_checksum, check_header, seal, short, shows_plainly

from .. import plan_words as WORDS
from ..plan_changes import Change, changes
from .profiles import ANY_REGION_RE, FEATURES, Profile
from .removals import files_go, versions_go

PLAN_KIND = "tidewater-s3compat-plan"
PLAN_VERSION = 1
VERSIONS_GO = "This plan deletes earlier versions for good: type the bucket name back exactly to make it. Nothing was changed."
FILES_GO = "This plan deletes files sooner: type the bucket name back exactly to make it. Nothing was changed."
# The calls each kind of plan may hold, of those the access allows (a provider's plug-in may allow more
# settings than the engine's own). Apply refuses a plan with any other, before its first call.
PLAN_CALLS = {"create": re.compile("CreateBucket|Put[A-Za-z]+"), "change": re.compile("Put[A-Za-z]+"),
              "delete": re.compile("DeleteBucket")}
# The calls that replace a whole set, and the feature each writes: what somebody added since the plan was made would be lost.
WHOLE_SETS = {"PutBucketTagging": "tagging", "PutBucketPolicy": "policy", "PutBucketLifecycleConfiguration": "lifecycle",
              "PutBucketEncryption": "encryption"}
TLS_SID = "TidewaterTlsOnly"
OLD_VERSIONS_ID = "tidewater-old-versions"
UPLOADS_ID = "tidewater-unfinished-uploads"
# From which size the clear-up rules move files to cheaper storage: said beside the rules, and set back to S3's own when a
# call leaves it out.
SMALL_FILES = "TransitionDefaultMinimumObjectSize"
ALL_BLOCKED = {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
               "RestrictPublicBuckets": True}
# Answers that mean "nothing set" for a feature (S3's own codes).
UNSET_CODES = {
    "encryption": "ServerSideEncryptionConfigurationNotFoundError",
    "public_access_block": "NoSuchPublicAccessBlockConfiguration",
    "ownership_controls": "OwnershipControlsNotFoundError",
    "policy": "NoSuchBucketPolicy",
    "lifecycle": "NoSuchLifecycleConfiguration",
    "tagging": "NoSuchTagSet",
    "object_lock": "ObjectLockConfigurationNotFoundError",
    "replication": "ReplicationConfigurationNotFoundError",
    "cors": "NoSuchCORSConfiguration",
}
# Answers that mean the provider does not have the feature at all, whatever its profile says.
MISSING_CODES = {"NotImplemented", "NotImplementedError", "MethodNotAllowed", "UnsupportedOperation"}
# Calls made right after CreateBucket may not see the bucket for a moment: waited out, a few times.
RETRY_CODES = {"NoSuchBucket", "OperationAborted"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
LOCK_PURPOSE = "make the bucket, with object lock on (it can never be turned off)"
GUARDRAILS = ("private", "acls_off", "versioning", "encryption", "tls_only")
GUARDRAIL_LABELS = {"private": "Private", "acls_off": "ACLs off", "versioning": "Versioning",
                    "encryption": "Encryption", "tls_only": "TLS only", "lifecycle": "Old versions and uploads",
                    "record": "The bucket's record (tags)"}


@dataclass(frozen=True)
class Recipe:
    """What a bucket should have beyond the fixed guardrails."""

    encryption: str = "SSE-S3"
    kms_key: str = ""
    old_version_days: int = 7
    unfinished_upload_days: int = 7
    tags: Mapping[str, str] = field(default_factory=dict)
    object_lock: bool = False   # asked for when the bucket is made, never later; off unless picked


@dataclass(frozen=True)
class Fact:
    """One feature read back: state is "read", "not-on-provider" or "not-read" (with the error code)."""

    feature: str
    state: str
    value: Any = None
    code: str = ""

    def to_dict(self) -> dict[str, Any]:
        """As JSON, for a page or a command; the code only when there is one."""
        d: dict[str, Any] = {"feature": self.feature, "state": self.state, "value": self.value}
        if self.code:
            d["code"] = self.code
        return d


@dataclass
class EnginePlan:
    """One plan: the calls in order, what the provider lacks (notes), the guardrails it cannot hold
    (limits), and why nothing can be done (refused), if so."""

    provider: str
    action: str
    bucket: str
    region: str
    endpoint: str
    calls: list[Call] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    limits: list[str] = field(default_factory=list)
    refused: str | None = None
    confirm: str | None = None   # the name typed back (a delete, or old versions or files deleted sooner)
    # A change plan: the sets the bucket had when it was made, each as a short mark (_set_mark), so apply can tell a newer one.
    found: dict[str, str] = field(default_factory=dict)
    # What a change plan makes different, for showing. Not in the plan file, whose format stays as it was, so a
    # plan read back from a file has none.
    changes: list[Change] = field(default_factory=list, compare=False)

    def body(self) -> dict[str, Any]:
        """All that the checksum covers. changes is left out: it is for showing only."""
        return {"kind": PLAN_KIND, "version": PLAN_VERSION, "provider": self.provider, "action": self.action,
                "bucket": self.bucket, "region": self.region, "endpoint": self.endpoint,
                "calls": [c.to_dict() for c in self.calls], "notes": list(self.notes), "limits": list(self.limits),
                "refused": self.refused, "confirm": self.confirm, **({"found": dict(self.found)} if self.found else {})}

    def to_dict(self) -> dict[str, Any]:
        """The plan as its file holds it: body and its checksum."""
        return seal(self.body())

    def answer(self) -> dict[str, Any]:
        """The plan as a tool's service answers it. confirm_name: the name a page asks the person to type back before
        apply, or None."""
        return {"plan": self.to_dict(), "summary": self.text(), "refused": self.refused,
                "confirm_name": self.confirm if self.calls and self.refused is None else None}

    @classmethod
    def from_dict(cls, d: Any) -> "EnginePlan":
        """A plan read back from its file, or PlanError. Every part is checked, as the file may come from anywhere. The
        checksum shows a change since it was made; apply checks what the plan may do."""
        check_header(d, PLAN_KIND, PLAN_VERSION, "S3-compatible")
        for key in ("provider", "action", "bucket", "region", "endpoint"):
            if not shows_plainly(d.get(key)):
                raise PlanError(f"the plan is malformed ({key} is missing or is not one line of plain text)")
        for key in ("refused", "confirm"):
            if d.get(key) is not None and not shows_plainly(d[key], lines=True):
                raise PlanError(f"the plan is malformed ({key} is not plain text)")
        for key in ("calls", "notes", "limits"):
            if not isinstance(d.get(key), list):
                raise PlanError(f"the plan is malformed ({key} is missing or is not a list)")
        if not all(shows_plainly(n, lines=True) for n in [*d["notes"], *d["limits"]]):
            raise PlanError("the plan is malformed (a note or a limit is not plain text)")
        found = d.get("found", {})
        if not isinstance(found, dict) or not all(k in WHOLE_SETS.values() and shows_plainly(v) for k, v in found.items()):
            raise PlanError("the plan is malformed (found is not what the bucket had)")
        plan = cls(provider=d["provider"], action=d["action"], bucket=d["bucket"], region=d["region"],
                   endpoint=d["endpoint"], calls=[Call.from_dict(c) for c in d["calls"]], notes=list(d["notes"]),
                   limits=list(d["limits"]), refused=d.get("refused"), confirm=d.get("confirm"),
                   found=dict(found))
        check_checksum(d, seal(plan.body())["checksum"])
        return plan

    def text(self) -> str:
        """The plan for a person: the steps in plain words, before and after, what the provider lacks, then the exact calls."""
        where = self.endpoint or "AWS"
        lines = [f"{self.action.title()} {self.bucket} on {where} ({self.region})."]
        if self.refused:
            return "\n".join([*lines, f"Refused: {self.refused}", "Nothing will be sent."])
        # Plain words first, the exact calls under Details.
        if self.calls:
            lines += [WORDS.STEPS_HEAD, *WORDS.steps(self.calls), *WORDS.before_and_after(self.changes)]
        else:
            lines.append(WORDS.NONE_LINE)
        lines += [f"Provider limit: {x}" for x in self.limits]
        lines += [f"Note: {x}" for x in self.notes]
        if self.calls:
            # A provider with its own address is not AWS: its calls are S3 API calls. AWS itself reads as before.
            head = WORDS.DETAILS_HEAD_S3 if self.endpoint else WORDS.DETAILS_HEAD
            lines += ["", head, *WORDS.details(self.calls), *WORDS.long_values(self.changes)]
        if self.confirm:
            lines.append(f"Apply only with the name typed back: {self.confirm}")
        return "\n".join(lines)


def name_problem(name: str) -> str | None:
    """Why a bucket name will not do on any S3-compatible provider, or None. Dots are refused: a dotted
    name breaks https on virtual-host addresses."""
    if not _NAME_RE.fullmatch(name):
        return "a bucket name is 3 to 63 lowercase letters, digits and hyphens, starting and ending with a letter or digit"
    if "--" in name or name.startswith("xn-") or name.endswith(("-s3alias", "--ol-s3", "--x-s3")):
        return "the name uses a pattern S3 keeps for itself (two hyphens, xn-, -s3alias)"
    return None


def tls_statement(bucket: str) -> dict[str, Any]:
    """The policy statement that refuses plain http, for the bucket and everything in it."""
    return {"Sid": TLS_SID, "Effect": "Deny", "Principal": "*", "Action": "s3:*",
            "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}}}


def _listed(value: Any) -> list[Any]:
    """A policy writes one item with or without a list around it."""
    return value if isinstance(value, list) else [value]


def _whole_store(resources: list[Any]) -> bool:
    """A bucket and everything in it."""
    names = [str(r) for r in resources]
    return "*" in names or any("/" not in r and f"{r}/*" in names for r in names)


def is_tls_only(statement: Any) -> bool:
    """Whether this one statement refuses plain http to everyone, for every action, on the bucket and all in it, with no other
    condition. One that refuses only a part is not enough, and one written in a way not known here counts as not enough."""
    if not isinstance(statement, dict) or statement.get("Effect") != "Deny":
        return False
    who = statement.get("Principal")
    everyone = "*" in _listed(who.get("AWS") if isinstance(who, dict) else who)
    every_action = any(a in ("*", "s3:*") for a in _listed(statement.get("Action")))
    condition = statement.get("Condition")
    plain_http = isinstance(condition, dict) and list(condition) == ["Bool"] and isinstance(condition["Bool"], dict) and \
        list(condition["Bool"]) == ["aws:SecureTransport"] and \
        [str(v).lower() for v in _listed(condition["Bool"]["aws:SecureTransport"])] == ["false"]
    return everyone and every_action and plain_http and _whole_store(_listed(statement.get("Resource")))


def _rules(recipe: Recipe) -> list[dict[str, Any]]:
    return [{"ID": OLD_VERSIONS_ID, "Status": "Enabled", "Filter": {},
             "NoncurrentVersionExpiration": {"NoncurrentDays": recipe.old_version_days}},
            {"ID": UPLOADS_ID, "Status": "Enabled", "Filter": {},
             "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": recipe.unfinished_upload_days}}]


def _whole_bucket(rule: dict[str, Any]) -> bool:
    f = rule.get("Filter")
    if f is None:
        return not rule.get("Prefix")
    return not f or f == {"Prefix": ""}


class Engine:
    """access: EndpointAccess (or StandInAccess): .client("s3", region) and .endpoint(region)."""

    def __init__(self, profile: Profile, access: Any, managed_by: str = "tidewater-buckets",
                 sleep: Callable[[float], None] | None = None) -> None:
        self.profile = profile
        self.access = access
        self.managed_by = managed_by
        self._sleep = sleep

    def s3(self, region: str | None = None) -> Any:
        """The guarded S3 client for a region."""
        return self.access.client("s3", region or self.profile.default_region)

    def where(self, region: str) -> str:
        """The address a plan is made for, or "" for AWS's own. A plan is applied only at the same address."""
        return self.access.endpoint(region) or ""

    # ------------------------------------------------------------ list and read back

    def list_buckets(self) -> list[dict[str, Any]]:
        """Every bucket the keys can see, page after page, with its name and the time it was made."""
        out: list[dict[str, Any]] = []
        kw: dict[str, Any] = {}
        while True:
            page = self.s3().list_buckets(**kw)
            for b in page.get("Buckets", []):
                created = b.get("CreationDate")
                out.append({"name": b["Name"], "created": created.isoformat() if hasattr(created, "isoformat") else created})
            token = page.get("ContinuationToken")
            if not token:
                return out
            kw = {"ContinuationToken": token}

    def region_of(self, name: str) -> str:
        """A bucket's region. S3 answers nothing for us-east-1 and EU for eu-west-1; a region the profile does not know
        counts as its default one."""
        found = self.s3().get_bucket_location(Bucket=name).get("LocationConstraint")
        if not found:
            return "us-east-1" if "us-east-1" in self.profile.regions else self.profile.default_region
        if found == "EU":
            found = "eu-west-1"
        if found in self.profile.regions or "*" in self.profile.regions:
            return str(found)
        return self.profile.default_region

    def _read_one(self, client: Any, name: str, feature: str) -> Fact:
        if not self.profile.offers(feature):
            return Fact(feature, "not-on-provider")
        try:
            value = _READERS[feature](client, name)
        except Exception as e:  # botocore's ClientError, a refused call, no network
            code = error_code(e)
            if code == UNSET_CODES.get(feature):
                return Fact(feature, "read", _UNSET_VALUE[feature])
            if code in MISSING_CODES:
                return Fact(feature, "not-on-provider", code=code)
            return Fact(feature, "not-read", code=code)
        return Fact(feature, "read", value)

    def read(self, name: str, region: str | None = None) -> dict[str, Fact]:
        """Every feature of one bucket, as the provider answers (or why not)."""
        region = region or self.region_of(name)
        client = self.s3(region)
        return {feature: self._read_one(client, name, feature) for feature in FEATURES}

    # ------------------------------------------------------------ check

    def check(self, name: str, recipe: Recipe | None = None, facts: dict[str, Fact] | None = None,
              region: str | None = None) -> list[dict[str, Any]]:
        """Each guardrail and the record: ok, differs, provider-limit, not-on-provider or not-read,
        with a line in plain words."""
        recipe = recipe or Recipe()
        facts = facts if facts is not None else self.read(name, region)
        out = [self._judge(key, facts, recipe) for key in (*GUARDRAILS, "lifecycle", "record")]
        return out

    def _judge(self, key: str, facts: dict[str, Fact], recipe: Recipe) -> dict[str, Any]:
        p = self.profile
        label = GUARDRAIL_LABELS[key]

        def found(state: str, line: str, **more: Any) -> dict[str, Any]:
            return {"key": key, "label": label, "state": state, "line": line, **more}

        def unread(fact: Fact) -> dict[str, Any] | None:
            if fact.state == "not-read":
                return found("not-read", f"Could not read {FEATURES[fact.feature].lower()} ({fact.code}).")
            return None

        if key == "private":
            f = facts["public_access_block"]
            if f.state == "not-on-provider":
                if p.always_private:
                    return found("ok", f"{p.label} keeps every bucket private on its own.")
                return found("provider-limit", f"{p.why_not('public_access_block')}, so the bucket is private only "
                             "as far as the provider's own defaults go.")
            if (u := unread(f)):
                return u
            off = sorted(k for k, v in ALL_BLOCKED.items() if not (f.value or {}).get(k))
            return found("ok", "Public access is blocked.") if not off else \
                found("differs", f"Public access is not fully blocked: {', '.join(off)} off.", fix=True)
        if key == "acls_off":
            f = facts["ownership_controls"]
            if f.state == "not-on-provider":
                return found("provider-limit", f"{p.why_not('ownership_controls')}, so ACLs cannot be turned off here.")
            if (u := unread(f)):
                return u
            return found("ok", "ACLs are off (bucket owner enforced).") if f.value == "BucketOwnerEnforced" else \
                found("differs", f"ACLs are not off (object ownership: {f.value or 'not set'}).", fix=True)
        if key == "versioning":
            f = facts["versioning"]
            if f.state == "not-on-provider":
                return found("provider-limit", f"{p.why_not('versioning')}, so a deleted or overwritten object "
                             "cannot be brought back.")
            if (u := unread(f)):
                return u
            return found("ok", "Versioning is on.") if f.value == "Enabled" else \
                found("differs", f"Versioning is {str(f.value or 'off').lower()}, not on.", fix=True)
        if key == "encryption":
            f = facts["encryption"]
            if f.state == "not-on-provider":
                if p.always_encrypted:
                    return found("ok", f"{p.label} encrypts every object on its own.")
                return found("provider-limit", f"{p.why_not('encryption')}, so objects may be kept unencrypted.")
            if (u := unread(f)):
                return u
            kind, key_id = (f.value or {}).get("kind"), (f.value or {}).get("key", "")
            if kind == recipe.encryption and (recipe.encryption != "SSE-KMS" or key_id == recipe.kms_key):
                return found("ok", f"Encrypted ({kind}).")
            return found("differs", f"Encryption is {kind or 'off'}, not {recipe.encryption}.", fix=True)
        if key == "tls_only":
            f = facts["policy"]
            if f.state == "not-on-provider":
                if p.https_only:
                    return found("ok", f"{p.label} answers only on https.")
                return found("provider-limit", f"{p.why_not('policy')}, so plain http cannot be refused for this bucket.")
            if (u := unread(f)):
                return u
            return found("ok", "Plain http is refused (TLS only).") if (f.value or {}).get("tls_only") else \
                found("differs", "The bucket policy does not refuse plain http.", fix=True)
        if key == "lifecycle":
            f = facts["lifecycle"]
            if f.state == "not-on-provider":
                return found("not-on-provider", f"{p.why_not('lifecycle')}, so old versions and unfinished uploads stay "
                             "until removed by hand.")
            if (u := unread(f)):
                return u
            v = f.value or {}
            if v.get("old_version_days") == recipe.old_version_days and \
                    v.get("unfinished_upload_days") == recipe.unfinished_upload_days:
                return found("ok", f"Old versions go after {_days(recipe.old_version_days)}, unfinished uploads "
                             f"after {_days(recipe.unfinished_upload_days)}.")
            return found("differs", f"Old versions: {_days(v.get('old_version_days'))}, unfinished uploads: "
                         f"{_days(v.get('unfinished_upload_days'))}; the recipe says "
                         f"{_days(recipe.old_version_days)} and {_days(recipe.unfinished_upload_days)}.", fix=True)
        # record
        f = facts["tagging"]
        if f.state == "not-on-provider":
            return found("provider-limit", f"{p.why_not('tagging')}, so the bucket cannot carry its record, so the "
                         "tool cannot mark it as its own.")
        if (u := unread(f)):
            return u
        wanted = self.wanted_tags(recipe)
        tags = f.value or {}
        wrong = sorted(k for k, v in wanted.items() if tags.get(k) != v)
        return found("ok", "The record is complete.") if not wrong else \
            found("differs", f"Tags missing or changed: {', '.join(wrong)}.", fix=True)

    def wanted_tags(self, recipe: Recipe) -> dict[str, str]:
        """The recipe's tags and the tool's mark, which wins over a tag of the same name."""
        return {**dict(recipe.tags), "ManagedBy": self.managed_by}

    def is_managed(self, facts: dict[str, Fact]) -> bool | None:
        """True or False from the tags; None when the provider has no tags (it cannot be told)."""
        f = facts["tagging"]
        if f.state != "read":
            return None
        return (f.value or {}).get("ManagedBy") == self.managed_by

    # ------------------------------------------------------------ plans

    def _plan(self, action: str, name: str, region: str) -> EnginePlan:
        try:
            where = self.where(region)
        except ValueError:  # a region the provider does not have: the plan says so (refused)
            where = ""
        return EnginePlan(self.profile.key, action, name, region, where)

    def plan_create(self, name: str, recipe: Recipe | None = None, region: str | None = None) -> EnginePlan:
        """The calls that make a bucket with every guardrail the provider can hold. Nothing is sent; what cannot be done is
        in refused."""
        recipe = recipe or Recipe()
        region = region or self.profile.default_region
        plan = self._plan("create", name, region)
        problem = name_problem(name) or self._recipe_problem(recipe)
        if region not in self.profile.regions and "*" not in self.profile.regions:
            problem = problem or f"{self.profile.label} has no region {region}; it has {', '.join(self.profile.regions)}"
        if not ANY_REGION_RE.fullmatch(region):
            problem = problem or f"{short(region)} is not a region name"
        if problem:
            plan.refused = problem
            return plan
        params: dict[str, Any] = {"Bucket": name}
        if self.profile.location_constraint and region != "us-east-1":
            params["CreateBucketConfiguration"] = {"LocationConstraint": region}
        purpose = "make the bucket"
        if recipe.object_lock:
            params["ObjectLockEnabledForBucket"] = True
            purpose = LOCK_PURPOSE
        plan.calls.append(Call("CreateBucket", params, purpose, "s3"))
        facts = {f: Fact(f, "read", _UNSET_VALUE.get(f)) if self.profile.offers(f) else Fact(f, "not-on-provider")
                 for f in FEATURES}
        self._fix_calls(plan, name, recipe, facts, everything=True)
        return plan

    def plan_change(self, name: str, recipe: Recipe | None = None) -> EnginePlan:
        """The calls that bring a managed bucket back to its guardrails and recipe."""
        recipe = recipe or Recipe()
        try:
            region = self.region_of(name)
        except Exception as e:
            plan = self._plan("change", name, self.profile.default_region)
            plan.refused = _missing_or(e, name)
            return plan
        plan = self._plan("change", name, region)
        problem = self._recipe_problem(recipe)
        facts = self.read(name, region)
        if problem is None and self.is_managed(facts) is False:
            problem = f"{name} is not marked as managed by this tool (tag ManagedBy={self.managed_by})"
        unread = [f for f in facts.values() if f.state == "not-read"]
        if problem is None and unread:
            problem = "could not read " + ", ".join(f"{FEATURES[f.feature].lower()} ({f.code})" for f in unread)
        if problem:
            plan.refused = problem
            return plan
        self._fix_calls(plan, name, recipe, facts, everything=False)
        if recipe.object_lock and facts["object_lock"].value != "on":
            plan.notes.append(f"Object lock is set only when a bucket is made; {name}'s is not on and stays so.")
        plan.found = {f: _set_mark(facts[f]) for f in WHOLE_SETS.values()}
        plan.changes = changes(*before_and_after(plan.calls, facts), labels=CHANGE_LABELS, words=CHANGE_WORDS)
        if _deletes_sooner(plan, facts):
            plan.confirm = name
        return plan

    def _recipe_problem(self, recipe: Recipe) -> str | None:
        if self.profile.offers("encryption") and recipe.encryption not in self.profile.encryption_kinds:
            return f"{self.profile.label} offers {' and '.join(self.profile.encryption_kinds)} encryption, " \
                   f"not {recipe.encryption}"
        if recipe.encryption == "SSE-KMS" and not recipe.kms_key:
            return "SSE-KMS needs a key (kms_key)"
        if not isinstance(recipe.object_lock, bool):
            return "object lock is on or off (true or false)"
        if recipe.object_lock:
            for feature in ("object_lock", "versioning"):   # S3 keeps a locked bucket versioned
                if not self.profile.offers(feature):
                    return f"object lock cannot be turned on: {self.profile.why_not(feature)}"
        for days in (recipe.old_version_days, recipe.unfinished_upload_days):
            if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
                return "days must be 1 to 3650"
        for k, v in recipe.tags.items():
            if k == "ManagedBy" or not re.fullmatch(r"[A-Za-z0-9 _.:/=+@-]{1,128}", k) or len(str(v)) > 256:
                return f"tag {k!r} will not do (ManagedBy is the tool's; keys up to 128 plain characters)"
        return None

    def _fix_calls(self, plan: EnginePlan, name: str, recipe: Recipe, facts: dict[str, Fact], everything: bool) -> None:
        checks = {c["key"]: c for c in self.check(name, recipe, facts)}
        for c in checks.values():
            if c["state"] == "provider-limit":
                plan.limits.append(c["line"])
            elif c["state"] == "not-on-provider":
                plan.notes.append(c["line"])
            elif c["state"] == "ok" and c["line"].startswith(self.profile.label):
                plan.notes.append(c["line"])

        def wants(key: str) -> bool:
            return checks[key]["state"] == "differs" or (everything and checks[key]["state"] not in
                                                          ("provider-limit", "not-on-provider", "ok"))

        if everything and wants("record"):      # first on a new bucket: if the rest is cut off, a change plan can
            self._record_call(plan, name, recipe, facts)    # finish it and a delete plan can remove it
        if wants("private"):
            plan.calls.append(Call("PutPublicAccessBlock", {"Bucket": name, "PublicAccessBlockConfiguration":
                                                            dict(ALL_BLOCKED)}, "block all public access", "s3"))
        if wants("acls_off"):
            plan.calls.append(Call("PutBucketOwnershipControls", {"Bucket": name, "OwnershipControls": {
                "Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}}, "turn ACLs off", "s3"))
        if wants("versioning"):
            plan.calls.append(Call("PutBucketVersioning", {"Bucket": name, "VersioningConfiguration":
                                                           {"Status": "Enabled"}}, "keep old versions", "s3"))
        if wants("encryption"):
            held = facts["encryption"].value or {}
            kms = recipe.encryption == "SSE-KMS"
            rule: dict[str, Any] = {"SSEAlgorithm": held.get("algorithm", "aws:kms") if kms else "AES256"}
            if kms:
                rule["KMSMasterKeyID"] = recipe.kms_key
            plan.calls.append(Call("PutBucketEncryption", {"Bucket": name, "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": rule, "BucketKeyEnabled": kms, **held.get("kept", {})}]}},
                f"encrypt new objects ({recipe.encryption})", "s3"))
        if wants("tls_only"):
            found = facts["policy"].value or {}
            others = [s for s in found.get("statements", [])
                      if not is_tls_only(s) and not (isinstance(s, dict) and s.get("Sid") == TLS_SID)]   # one of each name
            # A policy's version says how its other statements are read, so an older one, or none, is not brought up to date.
            policy = {**found.get("kept", {"Version": "2012-10-17"}), "Statement": [*others, tls_statement(name)]}
            plan.calls.append(Call("PutBucketPolicy", {"Bucket": name, "Policy": json.dumps(policy)},
                                   "refuse plain http (TLS only)" + (", keeping the policy's other statements"
                                                                      if others else ""), "s3"))
        if wants("lifecycle"):
            kept = [r for r in (facts["lifecycle"].value or {}).get("rules", [])
                    if r.get("ID") not in (OLD_VERSIONS_ID, UPLOADS_ID)]
            plan.calls.append(Call("PutBucketLifecycleConfiguration", {"Bucket": name, "LifecycleConfiguration": {
                "Rules": [*kept, *_rules(recipe)]}, **(facts["lifecycle"].value or {}).get("kept", {})},
                f"clear old versions after {_days(recipe.old_version_days)} and unfinished uploads after "
                f"{_days(recipe.unfinished_upload_days)}" + (", keeping the other rules" if kept else ""), "s3"))
        if wants("record") and not everything:
            self._record_call(plan, name, recipe, facts)

    def _record_call(self, plan: EnginePlan, name: str, recipe: Recipe, facts: dict[str, Fact]) -> None:
        tags = {**(facts["tagging"].value or {}), **self.wanted_tags(recipe)}
        plan.calls.append(Call("PutBucketTagging", {"Bucket": name, "Tagging": {
            "TagSet": [{"Key": k, "Value": v} for k, v in sorted(tags.items())]}},
            "keep the bucket's record in its tags", "s3"))

    def plan_delete(self, name: str, typed: str | None) -> EnginePlan:
        """Delete an empty managed bucket; the name must be typed back."""
        try:
            region = self.region_of(name)
        except Exception as e:
            plan = self._plan("delete", name, self.profile.default_region)
            plan.refused = _missing_or(e, name)
            return plan
        plan = self._plan("delete", name, region)
        plan.confirm = name
        if typed != name:
            plan.refused = f"type the bucket's name back to delete it ({name})"
            return plan
        client = self.s3(region)
        record = self._read_one(client, name, "tagging")
        plan.refused = self._why_kept(name, record, client)
        if plan.refused is None:
            if record.state == "not-on-provider":
                plan.limits.append(f"{self.profile.why_not('tagging')}, so the tool cannot tell that it made this bucket")
            plan.calls.append(Call("DeleteBucket", {"Bucket": name}, "delete the empty bucket", "s3"))
        return plan

    def _why_kept(self, name: str, record: Fact, client: Any) -> str | None:
        """Why a bucket may not be deleted, as it is now, or None. record: its tags as just read. Only reads."""
        if record.state == "not-read":      # a no is not the same as a provider without tags
            return (f"Tidewater couldn’t read the tags of {name} ({record.code}), so it can’t tell whether it made this bucket. "
                    "It left the bucket alone.")
        if self.is_managed({"tagging": record}) is False:
            return f"{name} is not marked as managed by this tool; it is left alone"
        try:
            versions = client.list_object_versions(Bucket=name, MaxKeys=1)
            uploads = client.list_multipart_uploads(Bucket=name, MaxUploads=1)
        except Exception as e:
            return f"could not see whether {name} is empty ({error_code(e)})"
        if versions.get("Versions") or versions.get("DeleteMarkers"):
            return f"{name} is not empty (objects or old versions are left); empty it first"
        if uploads.get("Uploads"):
            return f"{name} has unfinished uploads; clear them first"
        return None

    # ------------------------------------------------------------ apply

    def _client_for(self, plan: EnginePlan) -> Any:
        """The client for a plan's calls, once the whole plan is one this engine could have made (the
        checksum shows a change, not who made it). Nothing is sent here."""
        if plan.action not in PLAN_CALLS:
            raise PlanError("this plan does not create, change or delete a bucket, so it cannot be applied")
        if plan.action == "delete" and plan.confirm != plan.bucket:
            raise PlanError("this delete plan does not ask for its bucket's name typed back; make it again")
        for c in plan.calls:
            if c.service != "s3" or not PLAN_CALLS[plan.action].fullmatch(c.operation):
                raise PlanError(f"a {plan.action} plan never makes the call {c.service} {c.operation}; make it again")
            if c.parameters.get("Bucket") != plan.bucket:
                raise PlanError(f"the call {c.operation} is not for this plan's bucket ({short(plan.bucket)}); make it again")
        if not ANY_REGION_RE.fullmatch(plan.region):
            raise PlanError(f"this plan's region is not the name of a region ({short(plan.region)}); make it again")
        try:
            where = self.where(plan.region)
        except ValueError as e:  # a region the provider does not have
            raise PlanError(f"this plan cannot be applied: {short(str(e), 300)}") from e
        if plan.endpoint != where:
            raise PlanError(f"this plan was made for {short(plan.endpoint) or 'AWS'}, not {where or 'AWS'}; make it again")
        client = self.s3(plan.region)
        for c in plan.calls:
            try:
                getattr(client, method_name(c.operation))
            except (CallRefused, AttributeError) as e:
                raise PlanError(f"this tool does not make the call {c.operation}; make the plan again") from e
        return client

    def _needs_name(self, plan: EnginePlan, client: Any) -> str:
        """Why the plan needs the name typed back, by the bucket's rules as they are now, or "". A plan file may be older
        than those rules, or than this check, so what it says itself (confirm) is not enough. Only reads."""
        if plan.action != "change" or not any(c.operation == "PutBucketLifecycleConfiguration" for c in plan.calls):
            return ""
        return _deletes_sooner(plan, {f: self._read_one(client, plan.bucket, f) for f in ("lifecycle", "versioning")})

    def _check_still_so(self, plan: EnginePlan, client: Any) -> None:
        """Refuse a saved plan whose bucket is no longer as the plan found it: a delete of one that is not this tool's or not empty
        any more, and a change that would write an older set of tags or rules over a newer one. Only reads."""
        name = short(plan.bucket)
        if plan.action == "delete" and (why := self._why_kept(plan.bucket, self._read_one(client, plan.bucket, "tagging"), client)):
            raise PlanError(why)
        if plan.action != "change":
            return
        for feature in dict.fromkeys(WHOLE_SETS[c.operation] for c in plan.calls if c.operation in WHOLE_SETS):
            what = "tags" if feature == "tagging" else FEATURES[feature].lower()
            if feature not in plan.found:
                raise PlanError("This plan was made by an older version, so nothing was changed. Make the plan again.")
            fact = self._read_one(client, plan.bucket, feature)
            if fact.state == "not-read":
                raise PlanError(f"Tidewater couldn’t read the {what} of {name} ({fact.code}), so nothing was changed.")
            if _set_mark(fact) != plan.found[feature]:
                raise PlanError(f"The {what} of {name} changed after this plan was made, so nothing was changed. Make the plan again.")

    def _check_resume(self, plan: EnginePlan, client: Any) -> None:
        """Refuse to resume unless the bucket is there and as bare as a create that was cut off leaves it, so a
        resume never writes over a bucket in use. Only reads.

        A plan saved before the tags were set second sets them last. Cut off after its access or clear-up rules,
        it leaves a bucket with rules and no tags: those rules are let through when they are exactly this plan's."""
        if plan.action != "create":
            raise PlanError("only a create plan can be resumed; make a new plan instead")
        name = short(plan.bucket)
        try:
            if plan.bucket not in {b["name"] for b in self.list_buckets()}:
                raise PlanError(f"there is no bucket {name} of yours to go on with; apply the plan without resume")
            if self.region_of(plan.bucket) != plan.region:
                raise PlanError(f"{name} is in another region than this plan's; it is left alone")
            held = client.list_object_versions(Bucket=plan.bucket, MaxKeys=1)
            bare = not (held.get("Versions") or held.get("DeleteMarkers") or
                        client.list_multipart_uploads(Bucket=plan.bucket, MaxUploads=1).get("Uploads"))
        except PlanError:
            raise
        except Exception as e:
            raise PlanError(f"could not look at {name} before going on ({error_code(e)}); nothing was changed") from e
        facts = self.read(plan.bucket, plan.region)
        for feature in ("tagging", "policy", "lifecycle"):
            if facts[feature].state == "not-read":
                raise PlanError(f"could not look at {name} before going on ({facts[feature].code}); nothing was changed")
        if self.is_managed(facts):
            raise PlanError(f"{name} is already marked as made by this tool; make a change plan to finish it")
        lock = facts["object_lock"]
        if _asks_lock(plan):    # going on leaves out CreateBucket, the only call that can set the lock
            if lock.state == "not-read":
                raise PlanError(f"could not look at {name} before going on ({lock.code}); nothing was changed")
            if lock.value != "on":
                raise PlanError(f"{name} was made without object lock, which this plan asks for and which can only "
                                "be set when a bucket is made; it is left alone (delete the empty bucket, then "
                                "apply the plan without resume)")
        elif lock.state == "read" and lock.value == "on":
            raise PlanError(f"{name} has object lock on, which this plan does not ask for, so the plan did not "
                            "make it; it is left alone")
        own = _set_before_tags(plan)
        if not bare or any(facts[f].state == "read" and facts[f].value != _UNSET_VALUE[f] and
                           (f not in own or _as_planned(facts[f]) != own[f]) for f in ("tagging", "policy", "lifecycle")):
            raise PlanError(f"{name} is in use (it holds objects, tags or rules), so it is left alone")

    def _gone(self, result: dict[str, Any], name: str) -> None:
        """Add whether the bucket is gone; None, and why in "unread", when the list cannot be read."""
        try:
            result["gone"] = name not in {b["name"] for b in self.list_buckets()}
        except Exception as e:  # the calls are made by now: their results must not be lost
            result["gone"], result["unread"] = None, error_code(e)

    def apply(self, plan: EnginePlan | dict[str, Any], typed: str | None = None,
              on_call: Callable[[dict[str, Any]], None] | None = None, resume: bool = False) -> dict[str, Any]:
        """Make the plan's calls in order, stop at the first failure, then read the bucket back. "unsaved" is in the
        result only when on_call could not write its progress down (see apply.run_calls).

        When the call it stopped on may have been made all the same (its reply was lost), "failed" holds "unknown": True.
        To go on after a create that was cut off: a change plan when the bucket has its tags, else the same plan with
        resume=True, which leaves out CreateBucket (and makes the plan's other calls again). After a delete, "gone" is None when the list could not be read."""
        if isinstance(plan, dict):
            plan = EnginePlan.from_dict(plan)
        if plan.provider != self.profile.key:
            raise PlanError(f"this plan is for {short(plan.provider)}, not {self.profile.key}")
        if plan.refused is not None:
            raise PlanError(f"this plan was refused: {short(plan.refused, 300)}")
        client = self._client_for(plan)
        if typed != plan.bucket and (why := self._needs_name(plan, client)):
            raise PlanError(why)
        if plan.confirm and typed != plan.confirm:
            raise PlanError(f"type the bucket's name back to apply ({short(plan.confirm)})")
        if resume:
            self._check_resume(plan, client)
        self._check_still_so(plan, client)
        kw: dict[str, Any] = {}
        if self._sleep is not None:
            kw["sleep"] = self._sleep
        run = run_calls(plan.calls, lambda c: client, on_call=on_call,
                        skip=lambda c: resume and c.operation == "CreateBucket",
                        retry=lambda c, code: code in RETRY_CODES and c.operation != "CreateBucket", **kw)
        result: dict[str, Any] = {"ok": run.ok, "calls": run.entries, "bucket": plan.bucket, "action": plan.action}
        if run.unsaved:
            result["unsaved"] = run.unsaved
        if not run.ok:
            result["failed"] = {"operation": run.failed, "code": run.code}
            if run.unknown:
                result["failed"]["unknown"] = True
                if plan.action == "delete":
                    self._gone(result, plan.bucket)
            return result
        if plan.action == "delete":
            self._gone(result, plan.bucket)
        else:
            facts = self.read(plan.bucket, plan.region)
            result["check"] = self.check(plan.bucket, _chosen(plan, facts), facts)
            if _asks_lock(plan):
                result["check"].append(self._lock_check(client, plan.bucket))
        return result

    def _lock_check(self, client: Any, name: str) -> dict[str, Any]:
        """Whether a bucket made with object lock asked for has it: a provider may take the call and not set it."""
        fact = self._read_one(client, name, "object_lock")
        out = {"key": "object_lock", "label": FEATURES["object_lock"]}
        if fact.state == "not-read":
            return {**out, "state": "not-read", "line": f"Could not read object lock ({fact.code})."}
        if fact.state == "read" and fact.value == "on":
            return {**out, "state": "ok", "line": "Object lock is on; it can never be turned off."}
        return {**out, "state": "differs", "line": "Object lock is not on, though the plan asked for it: the provider "
                "did not set it. It can only be set when a bucket is made."}


def _set_mark(fact: Fact) -> str:
    """A short mark of a set of tags, statements, rules or encryption settings as it was read: the same for the same set in
    another order."""
    held = fact.value or {}
    if fact.feature in ("tagging", "encryption"):
        parts = list(held.items())
    else:
        parts = [*held.get("statements" if fact.feature == "policy" else "rules", []), *held.get("kept", {}).items()]
    said = sorted(json.dumps(part, sort_keys=True, default=str) for part in parts)     # a rule's date may be a datetime
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def _deletes_sooner(plan: EnginePlan, facts: Mapping[str, Fact]) -> str:
    """The refusal of a plan that deletes old versions or files sooner than the bucket's own rules do, or "". What could
    not be read counts as sooner: there may be old versions, and nothing that deletes them yet."""
    found = (facts["lifecycle"].value or {}).get("rules")
    versioning = "Enabled" if facts["versioning"].state == "not-read" else facts["versioning"].value
    if versions_go(found, versioning, plan.calls):
        return VERSIONS_GO
    return FILES_GO if files_go(found, plan.calls) else ""


def _chosen(plan: EnginePlan, facts: Mapping[str, Fact]) -> Recipe:
    """The recipe a plan was made for, so that the check after it compares with the person's own choices. A plan file holds
    calls, not the recipe. A setting without a call was right when the plan was made, so there the bucket's own value counts;
    one that is not set at all, or that cannot be read out of the call, is compared with the usual recipe."""
    encryption = facts["encryption"].value or {}
    lifecycle = facts["lifecycle"].value or {}
    tags: dict[str, str] = {}
    try:
        for c in plan.calls:
            if c.operation == "PutBucketEncryption":
                encryption = _encryption_kind(c.parameters["ServerSideEncryptionConfiguration"]["Rules"])
            elif c.operation == "PutBucketLifecycleConfiguration":
                # Only the tool's own rules are its choice: another rule that clears sooner is still a difference.
                lifecycle = _lifecycle_days([r for r in c.parameters["LifecycleConfiguration"]["Rules"]
                                             if r.get("ID") in (OLD_VERSIONS_ID, UPLOADS_ID)])
            elif c.operation == "PutBucketTagging":
                tags = {t["Key"]: t["Value"] for t in c.parameters["Tagging"]["TagSet"] if t["Key"] != "ManagedBy"}
    except (AttributeError, KeyError, TypeError):   # the calls are made by now: their results must not be lost
        return Recipe()
    usual = Recipe()
    return Recipe(encryption=encryption.get("kind") or usual.encryption, kms_key=encryption.get("key") or usual.kms_key,
                  old_version_days=lifecycle.get("old_version_days") or usual.old_version_days,
                  unfinished_upload_days=lifecycle.get("unfinished_upload_days") or usual.unfinished_upload_days, tags=tags)


def _asks_lock(plan: EnginePlan) -> bool:
    return any(c.operation == "CreateBucket" and c.parameters.get("ObjectLockEnabledForBucket") is True
               for c in plan.calls)


def _as_planned(fact: Fact) -> Any:
    """A fact's value to compare with _set_before_tags. S3 answers its own choice for small files to rules that named none."""
    return {k: v for k, v in fact.value.items() if k != "kept"} if fact.feature == "lifecycle" else fact.value


def _set_before_tags(plan: EnginePlan) -> dict[str, Any]:
    """The access and clear-up rules a plan sets before its tags, as they read back; none when it sets its tags
    first, as plans do now, or sets no tags."""
    own: dict[str, Any] = {}
    for c in plan.calls:
        if c.operation == "PutBucketTagging":
            return own
        try:
            if c.operation == "PutBucketPolicy" and isinstance(c.parameters["Policy"], str):
                own["policy"] = _statements(c.parameters["Policy"])
            elif c.operation == "PutBucketLifecycleConfiguration":
                rules = c.parameters["LifecycleConfiguration"]["Rules"]
                if isinstance(rules, list):
                    own["lifecycle"] = {"rules": rules, **_lifecycle_days(rules)}
        except Exception:   # a plan whose call is not shaped as the tool's: nothing of it is let through
            own.pop("policy" if c.operation == "PutBucketPolicy" else "lifecycle", None)
    return {}


def _days(n: Any) -> str:
    if n is None:
        return "never"
    try:
        return measure.count(n, "day")
    except measure.MeasureError:     # a provider or an edited plan gave something else: shown as it is
        return f"{n} days"


# How a change plan's before and after are said.
CHANGE_LABELS = {"public": "Public access", "public.BlockPublicAcls": "Refuse new public ACLs",
                 "public.IgnorePublicAcls": "Ignore public ACLs already there",
                 "public.BlockPublicPolicy": "Refuse new public bucket policies",
                 "public.RestrictPublicBuckets": "Limit access where a policy is public",
                 "acls": "Who owns the objects", "versioning": "Versioning", "encryption": "Encryption of new objects",
                 "kms_key": "Encryption key", "tls_only": "Encrypted connections only",
                 "old_version_days": "Earlier versions removed", "unfinished_upload_days": "Unfinished uploads removed",
                 "tags": "Tag", "access": "Access rules", "rules": "Other clear-up rules"}
_OWNERS = {"": "not set", "BucketOwnerEnforced": "always the bucket's owner (ACLs off)",
           "BucketOwnerPreferred": "the bucket's owner when the upload says so (ACLs on)",
           "ObjectWriter": "whoever uploads them (ACLs on)"}
CHANGE_WORDS: dict[str, Callable[[Any], str]] = {
    "acls": lambda v: _OWNERS.get(v, str(v)),
    "versioning": lambda v: {"Enabled": "on", "Off": "off", "Suspended": "paused"}.get(v, str(v)),
    "encryption": lambda v: {"": "off", "SSE-S3": "keys the storage manages (SSE-S3)",
                             "SSE-KMS": "your own key (SSE-KMS)"}.get(v, str(v)),
    "old_version_days": lambda n: f"after {_days(n)}" if n else "never",
    "unfinished_upload_days": lambda n: f"after {_days(n)}" if n else "never",
}


def _by_name(items: list[Any], key: str) -> dict[str, Any]:
    """Policy statements or lifecycle rules by name; those with no name, or the same one, are numbered."""
    out: dict[str, Any] = {}
    for item in items:
        name = str(item.get(key) or "") if isinstance(item, dict) else ""
        name = name or "one with no name"
        n, free = 1, name
        while free in out:
            n += 1
            free = f"{name} ({n})"
        out[free] = item
    return out


def before_and_after(calls: list[Call], facts: Mapping[str, Fact]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The settings these calls change, as read back and as the calls leave them. Read from the calls themselves,
    because a provider's plug-in may change the engine's calls before the plan is shown."""
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}

    def was(feature: str) -> Any:
        return facts[feature].value if feature in facts else None

    for c in calls:
        p = c.parameters
        if c.operation == "PutPublicAccessBlock":
            will = p["PublicAccessBlockConfiguration"]
            before["public"] = {k: bool((was("public_access_block") or {}).get(k)) for k in ALL_BLOCKED}
            after["public"] = {k: bool(will.get(k)) for k in ALL_BLOCKED}
        elif c.operation == "PutBucketOwnershipControls":
            before["acls"] = was("ownership_controls") or ""
            after["acls"] = p["OwnershipControls"]["Rules"][0]["ObjectOwnership"]
        elif c.operation == "PutBucketVersioning":
            before["versioning"] = was("versioning") or "Off"
            after["versioning"] = p["VersioningConfiguration"]["Status"]
        elif c.operation == "PutBucketEncryption":
            for state, held in ((before, was("encryption") or {}),
                                (after, _encryption_kind(p["ServerSideEncryptionConfiguration"]["Rules"]))):
                state["encryption"], state["kms_key"] = held.get("kind") or "", held.get("key") or None
        elif c.operation == "PutBucketPolicy":
            for state, held in ((before, was("policy") or {}), (after, _statements(p["Policy"]))):
                found = held.get("statements", [])
                state["tls_only"] = any(is_tls_only(s) for s in found)
                state["access"] = _by_name([s for s in found if not is_tls_only(s)], "Sid")
        elif c.operation == "PutBucketLifecycleConfiguration":
            for state, rules in ((before, (was("lifecycle") or {}).get("rules", [])),
                                 (after, p["LifecycleConfiguration"]["Rules"])):
                days = _lifecycle_days(rules)
                state.update({k: n or 0 for k, n in days.items()})
                state["rules"] = _by_name([r for r in rules if r.get("ID") not in (OLD_VERSIONS_ID, UPLOADS_ID)], "ID")
        elif c.operation == "PutBucketTagging":
            before["tags"] = dict(was("tagging") or {})
            after["tags"] = {t["Key"]: t["Value"] for t in p["Tagging"]["TagSet"]}
    return before, after


def _missing_or(e: BaseException, name: str) -> str:
    code = error_code(e)
    if code in ("NoSuchBucket", "NotFound", "404"):
        return f"there is no bucket {name} on this provider"
    return f"could not find {name}'s region ({code})"


# ------------------------------------------------------------ readers, one per feature

def _r_versioning(c: Any, b: str) -> Any:
    return c.get_bucket_versioning(Bucket=b).get("Status") or "Off"


def _r_encryption(c: Any, b: str) -> Any:
    return _encryption_kind(c.get_bucket_encryption(Bucket=b).get("ServerSideEncryptionConfiguration", {}).get("Rules", []))


def _encryption_kind(rules: list[dict[str, Any]]) -> dict[str, Any]:
    """The kind and key of the first rule that has one (S3 allows one rule). algorithm: only when it is KMS's double
    encryption, which counts as SSE-KMS. kept: the rest of the rule, such as the bucket key and the blocked kinds."""
    for rule in rules:
        d = rule.get("ApplyServerSideEncryptionByDefault", {})
        alg = d.get("SSEAlgorithm")
        rest = {k: v for k, v in rule.items() if k != "ApplyServerSideEncryptionByDefault"}
        kept = {"kept": rest} if rest else {}
        if alg in ("aws:kms", "aws:kms:dsse"):
            return {"kind": "SSE-KMS", "key": d.get("KMSMasterKeyID", ""), **({"algorithm": alg} if alg != "aws:kms" else {}), **kept}
        if alg == "AES256":
            return {"kind": "SSE-S3", "key": "", **kept}
    return {"kind": None, "key": ""}


def _r_public(c: Any, b: str) -> Any:
    return dict(c.get_public_access_block(Bucket=b).get("PublicAccessBlockConfiguration") or {})


def _r_ownership(c: Any, b: str) -> Any:
    rules = (c.get_bucket_ownership_controls(Bucket=b).get("OwnershipControls") or {}).get("Rules", [])
    return rules[0].get("ObjectOwnership") if rules else None


def _r_policy(c: Any, b: str) -> Any:
    return _statements(c.get_bucket_policy(Bucket=b).get("Policy") or "{}")


def _statements(text: str) -> dict[str, Any]:
    """A policy's statements. kept: what else it says, its Id and version; left out when there is no policy."""
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = {}
    statements = doc.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    kept = {"kept": {k: v for k, v in doc.items() if k != "Statement"}} if doc else {}
    return {"statements": statements, "tls_only": any(is_tls_only(s) for s in statements), **kept}


def _r_lifecycle(c: Any, b: str) -> Any:
    answer = c.get_bucket_lifecycle_configuration(Bucket=b)
    rules = answer.get("Rules") or []
    small = answer.get(SMALL_FILES)
    return {"rules": rules, **_lifecycle_days(rules), **({"kept": {SMALL_FILES: small}} if small else {})}


def _lifecycle_days(rules: list[dict[str, Any]]) -> dict[str, Any]:
    """After how many days the rules for the whole bucket clear old versions and unfinished uploads."""
    on = [r for r in rules if r.get("Status") == "Enabled" and _whole_bucket(r)]
    old = [r["NoncurrentVersionExpiration"].get("NoncurrentDays") for r in on if r.get("NoncurrentVersionExpiration")]
    up = [r["AbortIncompleteMultipartUpload"].get("DaysAfterInitiation") for r in on
          if r.get("AbortIncompleteMultipartUpload")]
    return {"old_version_days": min(old) if old else None, "unfinished_upload_days": min(up) if up else None}


def _r_tags(c: Any, b: str) -> Any:
    return {t["Key"]: t["Value"] for t in c.get_bucket_tagging(Bucket=b).get("TagSet") or []}


def _r_lock(c: Any, b: str) -> Any:
    found = c.get_object_lock_configuration(Bucket=b).get("ObjectLockConfiguration") or {}
    return "on" if found.get("ObjectLockEnabled") == "Enabled" else "off"


def _r_logging(c: Any, b: str) -> Any:
    return "on" if c.get_bucket_logging(Bucket=b).get("LoggingEnabled") else "off"


def _r_replication(c: Any, b: str) -> Any:
    rules = (c.get_bucket_replication(Bucket=b).get("ReplicationConfiguration") or {}).get("Rules", [])
    return "on" if rules else "off"


def _r_notifications(c: Any, b: str) -> Any:
    found = c.get_bucket_notification_configuration(Bucket=b)
    keys = ("TopicConfigurations", "QueueConfigurations", "LambdaFunctionConfigurations", "EventBridgeConfiguration")
    return "on" if any(found.get(k) for k in keys) else "off"


def _r_metrics(c: Any, b: str) -> Any:
    return len(c.list_bucket_metrics_configurations(Bucket=b).get("MetricsConfigurationList") or [])


def _r_cors(c: Any, b: str) -> Any:
    return len(c.get_bucket_cors(Bucket=b).get("CORSRules") or [])


_READERS: dict[str, Callable[[Any, str], Any]] = {
    "versioning": _r_versioning, "encryption": _r_encryption, "public_access_block": _r_public,
    "ownership_controls": _r_ownership, "policy": _r_policy, "lifecycle": _r_lifecycle, "tagging": _r_tags,
    "object_lock": _r_lock, "logging": _r_logging, "replication": _r_replication,
    "notifications": _r_notifications, "metrics": _r_metrics, "cors": _r_cors,
}
_UNSET_VALUE: dict[str, Any] = {
    "versioning": "Off", "encryption": {"kind": None, "key": ""}, "public_access_block": {},
    "ownership_controls": None, "policy": {"statements": [], "tls_only": False},
    "lifecycle": {"rules": [], "old_version_days": None, "unfinished_upload_days": None}, "tagging": {},
    "object_lock": "off", "logging": "off", "replication": "off", "notifications": "off", "metrics": 0, "cors": 0,
}
assert set(_READERS) == set(FEATURES) == set(_UNSET_VALUE)
