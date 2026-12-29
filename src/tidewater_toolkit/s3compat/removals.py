"""Whether a plan's calls have the store delete old versions or files sooner than the bucket's own rules do.

A clean-up rule also acts on what is in the bucket already, so such a plan needs the bucket's name typed back. Works on the
rules as the provider gives them; nothing here reads a provider or changes a rule. What cannot be understood counts as sooner.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, NamedTuple


class _Files(NamedTuple):
    """The files a rule is for."""

    prefix: str
    tags: frozenset[tuple[str, str]]
    larger: float
    smaller: float

    def hold(self, other: "_Files") -> bool:
        """Every file of the other rule is one of this rule's too."""
        return (other.prefix.startswith(self.prefix) and self.tags <= other.tags and
                self.larger <= other.larger and self.smaller >= other.smaller)


def _files(rule: dict[str, Any]) -> _Files:
    only = rule.get("Filter") or {}
    parts = only.get("And") or only
    tags = [*(parts.get("Tags") or ()), *([parts["Tag"]] if parts.get("Tag") else ())]
    larger, smaller = parts.get("ObjectSizeGreaterThan"), parts.get("ObjectSizeLessThan")
    return _Files(parts.get("Prefix") or rule.get("Prefix") or "",
                  frozenset((t["Key"], t.get("Value", "")) for t in tags),
                  -1 if larger is None else larger, float("inf") if smaller is None else smaller)


# When a rule deletes, as numbers or words where less is sooner; None when it does not.

def _old_versions(rule: dict[str, Any]) -> tuple[Any, ...] | None:
    ends = rule.get("NoncurrentVersionExpiration")
    return (ends.get("NoncurrentDays") or 0, ends.get("NewerNoncurrentVersions") or 0) if ends else None


def _after_days(rule: dict[str, Any]) -> tuple[Any, ...] | None:
    days = (rule.get("Expiration") or {}).get("Days")
    return None if days is None else (days,)


def _on_a_date(rule: dict[str, Any]) -> tuple[Any, ...] | None:
    date = (rule.get("Expiration") or {}).get("Date")
    return None if date is None else (str(date)[:10],)


def _sooner(found: Any, calls: Iterable[Any], when: Callable[[dict[str, Any]], tuple[Any, ...] | None]) -> bool:
    """A rule the calls save deletes something that no one rule of the bucket (found) deletes that soon."""
    try:
        have = [(_files(r), when(r)) for r in found or () if r.get("Status") == "Enabled"]
        for c in calls:
            if c.operation != "PutBucketLifecycleConfiguration":
                continue
            for rule in c.parameters["LifecycleConfiguration"]["Rules"]:
                new = when(rule) if rule.get("Status") == "Enabled" else None
                if new is not None and not any(old is not None and files.hold(_files(rule)) and
                                               all(a <= b for a, b in zip(old, new)) for files, old in have):
                    return True
    except (AttributeError, KeyError, TypeError):
        return True
    return False


def versions_go(found: Any, versioning: Any, calls: Iterable[Any]) -> bool:
    """The calls have old versions deleted, or deleted sooner. versioning: the bucket's status; one that never had it on
    has no old versions."""
    return versioning in ("Enabled", "Suspended") and _sooner(found, calls, _old_versions)


def files_go(found: Any, calls: Iterable[Any]) -> bool:
    """The calls have current files deleted, or deleted sooner."""
    calls = list(calls)
    return _sooner(found, calls, _after_days) or _sooner(found, calls, _on_a_date)


__all__ = ["files_go", "versions_go"]
