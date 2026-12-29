"""The shared pages: Overview, bucket list, bucket page, New bucket form and what the provider offers.

Built with the kit's page kinds (summary, list, detail, form), in the same shape as tw-s3's own pages,
and filled from a profile, so a provider plug-in only declares its profile, menu heading and settings.
Lists take 1,000+ buckets: a search (q), pages of PAGE_SIZE and a "Next page" row (after). A feature
the provider lacks reads "not on this provider"; a guardrail it cannot hold is a provider limit.
Example data is labelled as such (example=True).
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping
from urllib.parse import quote

from tidewater_toolkit import measure, money
from tidewater_toolkit import pages as P

from .engine import GUARDRAILS, Fact, Recipe
from .profiles import FEATURES, NOT_ON_PROVIDER, PRICE_KEYS, Profile

PAGE_SIZE = 100
_TONE = {"ok": "ok", "differs": "attention", "provider-limit": "attention", "not-on-provider": "idle",
         "not-read": "broken"}


def _count(rows: Iterable[Mapping[str, Any]], key: str) -> int:
    return sum(1 for r in rows if any(c["key"] == key and c["state"] == "ok" for c in r.get("checks", [])))


def _worst(checks: list[dict[str, Any]]) -> tuple[str, str]:
    order = ("not-read", "differs", "provider-limit", "not-on-provider", "ok")
    for state in order:
        hit = [c for c in checks if c["state"] == state]
        if hit:
            return _TONE[state], hit[0]["line"] if state != "ok" else "All guardrails hold."
    return "idle", "Not read yet."


def provider_limits(profile: Profile) -> list[str]:
    """The guardrails this provider cannot hold, from its profile alone (no call is made)."""
    from .engine import Engine
    from .standin import StandInAccess
    facts = {f: Fact(f, "read", None) if profile.offers(f) else Fact(f, "not-on-provider") for f in FEATURES}
    checks = Engine(profile, StandInAccess(profile)).check("made-up", Recipe(), facts)
    return [c["line"] for c in checks if c["state"] in ("provider-limit", "not-on-provider")]


def overview(profile: Profile, rows: list[Mapping[str, Any]], *, base: str = "/v1/pages",
             example: bool = False) -> dict[str, Any]:
    """rows: [{name, region, checks}] (checks from Engine.check)."""
    n = len(rows)
    cards = [P.card("Buckets", n, details=f"on {profile.label}")]
    for key, label in (("private", "Private"), ("versioning", "Versioned"), ("encryption", "Encrypted"),
                       ("tls_only", "TLS only")):
        ok = _count(rows, key)
        cards.append(P.card(label, ok, of=n, tone="ok" if ok == n else "attention"))
    checks = [P.check(GUARDRAIL_NAMES.get(line.split(":")[0], "Provider limit"), "attention", line)
              for line in provider_limits(profile)]
    drift = [r for r in rows if any(c["state"] in ("differs", "not-read") for c in r.get("checks", []))]
    if drift:
        checks.append(P.check("Differences", "attention", f"{measure.count(len(drift))} of {measure.count(n)} buckets "
                              "differ from their guardrails",
                              details=", ".join(r["name"] for r in drift[:10])))
    line = f"{measure.count(n, 'bucket')} on {profile.label}" + (" (for tests only)" if profile.for_tests else "")
    return P.summary(profile.heading, line, cards, checks=checks, example=example)


GUARDRAIL_NAMES = {label: label for label in FEATURES.values()}


def bucket_list(profile: Profile, rows: list[Mapping[str, Any]], *, q: str = "", after: str = "",
                base: str = "/v1/pages/buckets", new_form: str = "/v1/forms/new") -> dict[str, Any]:
    """rows: [{name, region, checks?}], any order; searched by name, paged by name."""
    want = q.strip().lower()
    found = sorted((r for r in rows if want in r["name"].lower()), key=lambda r: r["name"])
    shown = [r for r in found if r["name"] > after][:PAGE_SIZE]
    out = []
    for r in shown:
        tone, status = _worst(list(r.get("checks", [])))
        out.append(P.row(r["name"], r["name"], status, tone, open=f"{base}/{quote(r['name'])}",
                         details=r.get("region")))
    if len(found) > len(shown) and shown and shown[-1]["name"] != found[-1]["name"]:
        out.append(P.row("next", "Next page", "more", "idle",
                         open=f"{base}?q={quote(q)}&after={quote(shown[-1]['name'])}"))
    total = measure.count(len(rows), "bucket")
    line = f"{measure.count(len(found))} of {total}" if want else total
    return P.list_page("Buckets", out, line=line, empty=f"No buckets on {profile.label} yet.",
                       actions=[P.action("new", "New bucket", form=new_form, primary=True)])


def _shown(fact: Fact) -> str:
    if fact.state == "not-on-provider":
        return NOT_ON_PROVIDER
    if fact.state == "not-read":
        return f"not read ({fact.code})"
    v = fact.value
    if fact.feature == "encryption":
        return v.get("kind") or "off"
    if fact.feature == "public_access_block":
        return "all blocked" if v and all(v.values()) and len(v) == 4 else "not fully blocked"
    if fact.feature == "policy":
        return measure.count(len(v["statements"]), "statement") + (", TLS only" if v["tls_only"] else "")
    if fact.feature == "lifecycle":
        return measure.count(len(v["rules"]), "rule")
    if fact.feature == "tagging":
        return ", ".join(f"{k}={val}" for k, val in sorted(v.items())) or "none"
    if fact.feature in ("metrics", "cors"):
        return f"{v} configured"
    return str(v if v is not None else "not set")


def bucket_page(profile: Profile, name: str, region: str, facts: Mapping[str, Fact],
                checks: list[dict[str, Any]]) -> dict[str, Any]:
    """One bucket: its guardrails, each setting as read back, and the two things a person can do with it."""
    tone, status = _worst(checks)
    shown = [P.fact("Provider", profile.label), P.fact("Region", region)]
    shown += [P.fact(c["label"], c["state"].replace("-", " "), details=c["line"]) for c in checks]
    shown += [P.fact(FEATURES[f], _shown(facts[f]), details=profile.notes.get(f)) for f in FEATURES]
    actions = [P.action("change", "Bring back to its guardrails", plan={"action": "change", "bucket": name},
                        undo="Settings changed back by hand; nothing is deleted"),
               P.action("delete", "Delete (empty only)", plan={"action": "delete", "bucket": name},
                        confirm_name=name, undo="Cannot be undone: the empty bucket and its name are gone")]
    return P.detail(name, shown, status=status, tone=tone, actions=actions)


def new_bucket_form(profile: Profile, recipe: Recipe | None = None) -> dict[str, Any]:
    """The form for a new bucket. It asks only for what this provider offers, and says what it cannot hold."""
    recipe = recipe or Recipe()
    regions = [r for r in profile.regions if r != "*"]
    fields = [P.field("name", "Bucket name", required=True, pattern="^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$",
                      help="3 to 63 lowercase letters, digits and hyphens"),
              P.field("region", "Region", "choice", choices=regions, default=profile.default_region,
                      allow_other="*" in profile.regions, required=True)]
    if profile.offers("encryption"):
        fields.append(P.field("encryption", "Encryption", "choice", choices=list(profile.encryption_kinds),
                              default=recipe.encryption if recipe.encryption in profile.encryption_kinds
                              else profile.encryption_kinds[0]))
        if "SSE-KMS" in profile.encryption_kinds:
            fields.append(P.field("kms_key", "KMS key (for SSE-KMS)", help="the key's ARN or alias"))
    if profile.offers("lifecycle"):
        fields += [P.field("old_version_days", "Keep earlier versions for (days)", "number", default=recipe.old_version_days),
                   P.field("unfinished_upload_days", "Clear unfinished uploads after (days)", "number",
                           default=recipe.unfinished_upload_days)]
    if profile.offers("object_lock") and profile.offers("versioning"):
        fields.append(P.field("object_lock", "Object lock", "check", default=bool(recipe.object_lock),
                              help="Lets objects be kept from deletion until a date. Only now, when the bucket is "
                                   "made; it can never be turned off"))
    if profile.offers("tagging"):
        fields.append(P.field("owner", "Owner", help="who is responsible for it; kept in the bucket's Owner tag"))
    limits = provider_limits(profile)
    line = "Private, ACLs off, versioning, encryption and TLS only, where the provider offers them."
    if limits:
        line += " On " + profile.label + ": " + "; ".join(x.rstrip(".") for x in limits) + "."
    return P.form(f"New bucket on {profile.label}", fields, submit_label="Plan it",
                  plan={"action": "create", "provider": profile.key}, line=line)


def provider_page(profile: Profile, price_overrides: Mapping[str, float] | None = None) -> dict[str, Any]:
    """What the provider offers, its limits and its list prices (settings; "no price set" when unset)."""
    facts = [P.fact(label, "yes" if profile.offers(f) else NOT_ON_PROVIDER, details=profile.notes.get(f))
             for f, label in FEATURES.items()]
    if profile.offers("encryption"):
        facts.append(P.fact("Encryption kinds", ", ".join(profile.encryption_kinds)))
    for key, label in PRICE_KEYS.items():
        price = profile.price(key, price_overrides)
        facts.append(P.fact(label, money.price(price),
                            details="a setting; list price, check the provider's page"))
    facts.append(P.fact("Keys", "from your own AWS-style config profile (keys_profile), never in Tidewater files"))
    limits = provider_limits(profile)
    return P.detail(profile.label, facts, status="; ".join(limits) if limits else "Every guardrail can be held.",
                    tone="attention" if limits else "ok")


__all__ = ["GUARDRAILS", "PAGE_SIZE", "bucket_list", "bucket_page", "new_bucket_form", "overview", "provider_limits",
           "provider_page"]
