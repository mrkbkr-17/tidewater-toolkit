"""A plan that has the store start to delete old versions, or delete old versions or files sooner, is made only with the bucket's
name typed back. Stand-in answers only: no network, no keys."""

from __future__ import annotations

import copy
import json

import pytest

from tidewater_toolkit.plan import PlanError, seal
from tidewater_toolkit.s3compat import LOCALSTACK, Recipe
from tidewater_toolkit.s3compat.engine import OLD_VERSIONS_ID

from test_s3compat import NAME, bare, engine, made

VERSIONS = "This plan deletes earlier versions for good: type the bucket name back exactly to make it. Nothing was changed."
FILES = "This plan deletes files sooner: type the bucket name back exactly to make it. Nothing was changed."
PROVIDERS = {"everything": LOCALSTACK, "few": bare(features=["versioning", "lifecycle", "tagging"], regions=["eu-1"])}


@pytest.fixture(params=list(PROVIDERS))
def store(request):
    return made(PROVIDERS[request.param], Recipe())


def settings(s3):
    return s3.buckets[NAME]["settings"]


def old_rule(s3):
    return next(r for r in settings(s3)["lifecycle"] if r["ID"] == OLD_VERSIONS_ID)


def set_days(s3, n):
    old_rule(s3)["NoncurrentVersionExpiration"]["NoncurrentDays"] = n


def unsaid(plan):
    """The same plan as a file saved before the engine asked for the name."""
    return seal({**plan.body(), "confirm": None})


def refused_then_made(e, s3, plan, words=VERSIONS):
    was = copy.deepcopy(s3.buckets)
    for typed in (None, "", NAME.upper(), NAME + " ", True):
        s3.calls.clear()
        with pytest.raises(PlanError) as err:
            e.apply(plan, typed)
        assert str(err.value) == words
        assert s3.buckets == was and not [m for m, _ in s3.calls if m.startswith(("put_", "delete_"))]
    assert e.apply(plan, NAME)["ok"]


BY_HAND = {
    "longer": lambda s3: set_days(s3, 300),
    "off": lambda s3: old_rule(s3).update(Status="Disabled"),
    "gone": lambda s3: settings(s3)["lifecycle"].remove(old_rule(s3)),
    "no rules": lambda s3: settings(s3).pop("lifecycle"),
    "one folder": lambda s3: old_rule(s3).update(Filter={"Prefix": "tmp/"}),
    "newest kept": lambda s3: old_rule(s3)["NoncurrentVersionExpiration"].update(NewerNoncurrentVersions=5),
}


@pytest.mark.parametrize("how", ["longer", "off", "gone", "no rules", "one folder"])
def test_a_repair_asks_for_the_name(store, how):
    e, s3 = store
    BY_HAND[how](s3)
    plan = e.plan_change(NAME)
    assert plan.confirm == NAME and f"Apply only with the name typed back: {NAME}" in plan.text()
    refused_then_made(e, s3, json.loads(json.dumps(plan.to_dict())))
    assert old_rule(s3)["NoncurrentVersionExpiration"]["NoncurrentDays"] == 7


def test_a_rule_that_kept_the_newest_versions_and_no_longer_does_asks(store):
    e, s3 = store
    BY_HAND["newest kept"](s3)
    plan = e.plan_change(NAME, Recipe(unfinished_upload_days=1))
    assert plan.confirm == NAME
    refused_then_made(e, s3, plan)


def test_a_change_to_fewer_days_asks_also_among_other_changes(store):
    e, s3 = store
    settings(s3)["versioning"] = "Suspended"        # paused: it can have old versions
    plan = e.plan_change(NAME, Recipe(old_version_days=1, unfinished_upload_days=30, tags={"Owner": "pat"}))
    assert len(plan.calls) == 3 and plan.confirm == NAME
    refused_then_made(e, s3, plan)


def test_what_deletes_nothing_sooner_asks_nothing(store):
    e, s3 = store
    for recipe in (Recipe(old_version_days=30), Recipe(old_version_days=30, unfinished_upload_days=1),
                   Recipe(old_version_days=30, unfinished_upload_days=1, tags={"Owner": "pat"})):
        plan = e.plan_change(NAME, recipe)
        assert plan.calls and plan.confirm is None and plan.answer()["confirm_name"] is None
        assert e.apply(plan)["ok"]


def test_a_new_bucket_and_one_that_never_kept_versions_ask_nothing(store):
    e, s3 = store
    assert e.plan_create("another-made-up-bucket", Recipe(old_version_days=1)).confirm is None
    del settings(s3)["versioning"], settings(s3)["lifecycle"]
    plan = e.plan_change(NAME)
    assert plan.calls and plan.confirm is None
    assert e.apply(plan)["ok"]


def test_a_provider_that_keeps_one_version_asks_nothing():
    e, s3 = made(bare(features=["lifecycle"], regions=["eu-1"]), Recipe())
    set_days(s3, 300)
    plan = e.plan_change(NAME)
    assert plan.calls and plan.confirm is None
    assert e.apply(plan)["ok"]


def test_a_plan_file_that_does_not_say_it_is_refused_too(store):
    e, s3 = store
    set_days(s3, 300)
    refused_then_made(e, s3, unsaid(e.plan_change(NAME)))


def test_a_plan_made_before_the_buckets_rule_was_changed_is_refused_too(store):
    e, s3 = store
    plan = e.plan_change(NAME, Recipe(unfinished_upload_days=1))
    assert plan.confirm is None
    set_days(s3, 300)
    with pytest.raises(PlanError) as err:
        e.apply(plan)
    assert str(err.value) == VERSIONS
    with pytest.raises(PlanError, match="changed after this plan was made"):     # the name does not bring the older rules back
        e.apply(plan, NAME)
    refused_then_made(e, s3, e.plan_change(NAME, Recipe(unfinished_upload_days=1)))


def test_when_the_rules_cannot_be_read_the_name_is_asked(store):
    e, s3 = store
    plan = unsaid(e.plan_change(NAME, Recipe(unfinished_upload_days=1)))
    s3.fail.update(get_bucket_lifecycle_configuration="AccessDenied", get_bucket_versioning="AccessDenied")
    with pytest.raises(PlanError) as err:
        e.apply(plan)
    assert str(err.value) == VERSIONS


@pytest.mark.parametrize("ends", [{"Days": 3}, {"Date": "2027-01-01T00:00:00Z"}], ids=["days", "date"])
@pytest.mark.parametrize("where", [{"Prefix": "tmp/"}, {"Tag": {"Key": "keep", "Value": "no"}},
                                   {"And": {"Prefix": "tmp/", "ObjectSizeGreaterThan": 100}}], ids=["folder", "tag", "and"])
def test_a_plan_that_deletes_files_sooner_is_refused_too(store, where, ends):
    """The engine makes no such plan itself; a provider's own plug-in may add the rule."""
    e, s3 = store
    plan = e.plan_change(NAME, Recipe(unfinished_upload_days=1))
    rules = plan.calls[0].parameters["LifecycleConfiguration"]["Rules"]
    rules.append({"ID": "files", "Status": "Enabled", "Filter": where, "Expiration": ends})
    refused_then_made(e, s3, plan, FILES)
    plan = e.plan_change(NAME)
    assert plan.calls and plan.confirm is None        # the rule is the bucket's own now
    assert e.apply(plan)["ok"]


def test_the_answer_to_a_plan_names_what_to_type(store):
    e, s3 = store
    set_days(s3, 300)
    plan = e.plan_change(NAME)
    assert plan.answer() == {"plan": plan.to_dict(), "summary": plan.text(), "refused": None, "confirm_name": NAME}
    assert e.plan_delete(NAME, NAME).answer()["confirm_name"] == NAME
    refused = e.plan_delete(NAME, "wrong").answer()        # nothing to make, so nothing to type
    assert refused["refused"] and refused["confirm_name"] is None
    assert e.plan_create("another-made-up-bucket").answer()["confirm_name"] is None


def test_delete_keeps_its_own_words(store):
    e, _ = store
    with pytest.raises(PlanError) as err:
        e.apply(e.plan_delete(NAME, NAME))
    assert str(err.value) == f"type the bucket's name back to apply ({NAME})"
