"""Every plan in plain words, with the exact AWS calls under Details (built in tidewater-s3; moved to the kit with the
S3-compatible engine, which uses it).

A plan is shown in two parts. First what it does, one plain line per call, for the person deciding: no API names,
no JSON, no AWS constants. Then **Details**: the exact calls in order, each with its service, its API operation, the
reason recorded in the plan and its parameters as the plan file holds them (a policy shown as the JSON it is). The plan
file itself is not changed: a call's recorded reason (purpose) stays as it was, so checksums of plans already saved
still hold; the plain line is worked out from it here when the plan is shown. A secret is shown as "(hidden)" (hide.py).

Used by every place a plan is printed or sent: tw-s3's plan text, the check's repair plans, setup's plan, the
console's /v1/plan answer and the S3-compatible engine (s3compat). The rules below are for the calls S3 tools make;
a call no rule fits is shown with its recorded reason.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable

from tidewater_toolkit.hide import mask_text
from tidewater_toolkit.plan import shown_parameters
from tidewater_toolkit.plan_changes import CHANGES_HEAD, FULL_HEAD, Change, change_lines, full_lines

STEPS_HEAD = "What this plan does:"
DETAILS_HEAD = "Details, the exact AWS calls in order:"
# The same heading for a plan sent to another S3-compatible provider (s3compat, a profile with its own address).
DETAILS_HEAD_S3 = "Details, the exact S3 API calls in order:"
NONE_LINE = "Calls: none, nothing to do."

# AWS's storage class names in plain words (as the console's Storage card names them).
STORAGE_WORDS = {
    "STANDARD": "Standard", "STANDARD_IA": "Standard-IA", "ONEZONE_IA": "One Zone-IA",
    "INTELLIGENT_TIERING": "Intelligent-Tiering", "GLACIER_IR": "Glacier Instant", "GLACIER": "Glacier Flexible",
    "DEEP_ARCHIVE": "Glacier Deep Archive", "EXPRESS_ONEZONE": "Express One Zone", "REDUCED_REDUNDANCY": "Reduced Redundancy",
}


def storage_words(name: str) -> str:
    """AWS's name of a storage class in plain words: "GLACIER_IR" is "Glacier Instant". One not known here is given back
    as it is, as AWS adds new ones."""
    return STORAGE_WORDS.get(name, name)


Rule = tuple[str, str, "re.Pattern[str] | None", Callable[[re.Match[str]], str]]


def rule(service: str, operation: str, pattern: str | None, words: str | Callable[[re.Match[str]], str]) -> Rule:
    """One rule: words may be a template for the reason that fits the pattern, or a function of the match."""
    fn = words if callable(words) else (lambda m, w=words: m.expand(w))
    return service, operation, re.compile(pattern) if pattern is not None else None, fn


def storage_line(m: re.Match[str]) -> str:
    """The line of a rule that fits a bucket and a storage class."""
    cls = m.group(2)
    return f"Have S3 copy new objects to {m.group(1)}, stored as {storage_words(cls)}"


# (service, operation, the recorded reason it fits or None for any, the plain line). The first that fits is used; a
# call no rule fits is shown with its recorded reason, which most already are in plain words.
RULES: tuple[Rule, ...] = (
    rule("s3", "PutBucketTagging", r"^Set the tags \(ManagedBy marks it as managed by this tool\)$",
         "Label the bucket with its tags (owner, purpose and the rest), marking it as managed by this tool"),
    rule("s3", "PutBucketTagging", r"^Record intended grant$", "Write the new access into the bucket's tags, as the record"),
    rule("s3", "PutBucketTagging", r"^Remove grant record$", "Take the access out of the bucket's tags, the record"),
    rule("s3", "PutBucketTagging", r"^Record (.+?)(?: in the bucket's tags)?$", r"Write \1 into the bucket's tags, as the record"),
    rule("s3", "PutBucketOwnershipControls", None,
         "Switch off per-object sharing (ACLs), so the bucket's own account owns every object"),
    rule("s3", "PutBucketEncryption", r"^(?!.*(?:S3-managed|AES256)).*KMS", "Encrypt new objects by default with this account's own key for the region (KMS)"),
    rule("s3", "PutBucketEncryption", r"S3-managed|AES256", "Encrypt new objects by default with keys S3 manages"),
    rule("s3", "PutBucketVersioning", r"^Switch versioning on$",
         "Keep earlier versions of objects that are replaced or deleted (versioning on)"),
    rule("s3", "PutBucketPolicy", r"^Enforce TLS and the managed object grants$",
         "Rewrite the bucket's access rules: encrypted connections only, plus the access given with this tool"),
    rule("s3", "PutBucketPolicy", r"^Require secure transport$", "Rewrite the bucket's access rules: encrypted connections only"),
    rule("s3", "PutBucketPolicy", r"^Refuse connections without TLS (.+)$",
         r"Rewrite the bucket's access rules: refuse connections not encrypted with TLS \1"),
    rule("s3", "PutBucketPolicy", r"^Refuse requests not only from (.+)$",
         r"Rewrite the bucket's access rules: refuse every request that does not come through \1"),
    rule("s3", "PutBucketPolicy", r"^Remove the website's read statement \(bucket policy\)$",
         "Take the website's read rule out of the bucket's access rules"),
    rule("s3", "PutBucketPolicy", r"^(.*) out of the policy$", r"\1 out of the bucket's access rules"),
    rule("s3", "PutBucketLifecycleConfiguration", r"^(Objects expire .*)$",
         lambda m: "Set when S3 removes or moves objects: " + m.group(1)[0].lower() + m.group(1)[1:]),
    rule("s3", "PutBucketIntelligentTieringConfiguration", r"^Archive (the bucket|folder \S+): (.+)$",
         r"Move objects in \1 that no one reads to cheaper archive tiers: \2"),
    rule("s3", "PutBucketInventoryConfiguration", r"^An? (daily|weekly) inventory report \((.+)\) to (.+)$",
         r"Have S3 write a \1 list of the bucket's objects (\2) to \3"),
    rule("s3", "PutBucketNotificationConfiguration", None,
         "Send a message when objects change, keeping the messages already set up"),
    rule("s3", "PutBucketReplication", r"^copy new objects to (\S+) \(([A-Z_]+)\)$", storage_line),
    rule("s3control", "PutAccessPointPolicy", r"^Limit it to its folder and mode, TLS only$",
         "Limit the access point to its folder and its mode, encrypted connections only"),
    rule("kms", "CreateGrant", r"^Allow use of the bucket key$", "Let them use the bucket's encryption key (KMS)"),
    rule("cloudfront", "UpdateDistribution", r"^Turn the distribution off (.*)$", r"Turn the website off in CloudFront \1"),
    rule("cloudfront", "DeleteDistribution", r"^Delete the distribution once CloudFront has turned it off everywhere$",
         "Delete the website from CloudFront once it is off everywhere"),
    rule("cloudfront", "DeleteOriginAccessControl", None,
         "Remove CloudFront's private way into the bucket (its origin access control)"),
)


def field_of(call: Any, key: str) -> Any:
    """One field of a call, whether it is a dict from a plan file or an object."""
    return call.get(key) if isinstance(call, dict) else getattr(call, key, None)


def step(call: Any) -> str:
    """One call in plain words: a rule's line, else the reason the plan recorded, starting with a capital."""
    service, operation = field_of(call, "service") or "s3", field_of(call, "operation") or ""
    purpose = mask_text(str(field_of(call, "purpose") or "")).strip()
    for svc, op, pattern, words in RULES:
        if svc != service or op != operation:
            continue
        m = pattern.search(purpose) if pattern is not None else re.match(r"", purpose)
        if m:
            purpose = words(m)
            break
    for name, plain in STORAGE_WORDS.items():
        purpose = re.sub(rf"(?<![A-Za-z_]){name}(?![A-Za-z_])", plain, purpose)
    if not purpose:
        return "A change with no reason recorded (see Details)"
    return purpose[0].upper() + purpose[1:]


def parameters(call: Any) -> dict[str, Any]:
    """The call's parameters as the plan file holds them, a policy shown as the JSON it is and secrets hidden."""
    return shown_parameters(field_of(call, "parameters") or {})


def steps(calls: Any, indent: str = "  ") -> list[str]:
    """One line in plain words for each call, in the order they are made."""
    return [f"{indent}- {step(c)}" for c in calls]


def details(calls: Any, indent: str = "  ") -> list[str]:
    """Each call numbered: "1. Operation: the recorded reason", then its service (and region, when the call has its
    own) and its parameters exactly, but for secrets."""
    lines: list[str] = []
    pad = indent + "   "
    for i, c in enumerate(calls, 1):
        lines.append(f"{indent}{i}. {field_of(c, 'operation')}: {mask_text(str(field_of(c, 'purpose')))}")
        where = f"service {field_of(c, 'service') or 's3'}"
        if field_of(c, "region"):
            where += f", region {field_of(c, 'region')}"
        lines.append(f"{pad}{where}; parameters: {json.dumps(parameters(c), ensure_ascii=False)}")
    return lines


def before_and_after(changes: Iterable[Change]) -> list[str]:
    """The plan's changes under their heading, or nothing when there are none."""
    lines = change_lines(changes)
    return [CHANGES_HEAD, *lines] if lines else []


def long_values(changes: Iterable[Change]) -> list[str]:
    """The folded values whole, for after the calls under Details, or nothing when none is folded."""
    lines = full_lines(changes)
    return [FULL_HEAD, *lines] if lines else []


def plan_lines(calls: Any, notes: Any = (), note_prefix: str = "Note: ", changes: Iterable[Change] = (),
               details_head: str = DETAILS_HEAD) -> list[str]:
    """A plan's body: what it does in plain words, what is different after it (changes, from plan_changes), its
    notes, then Details (details_head: DETAILS_HEAD_S3 for a provider that is not AWS). No calls: one line saying so
    (then the notes, which say why)."""
    calls, changes = list(calls), list(changes)
    notes = [f"{note_prefix}{mask_text(str(n))}" for n in notes]
    if not calls:
        return [NONE_LINE, *notes]
    return [STEPS_HEAD, *steps(calls), *before_and_after(changes), *notes, "", details_head, *details(calls),
            *long_values(changes)]
