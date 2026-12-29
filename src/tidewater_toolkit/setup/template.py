"""The setup file: a CloudFormation template for one stack, with no choices left to make on AWS's page.

It makes the role with the permissions of the level picked, and a way for this computer to sign in: AWS trusts its certificate, for
this one role, an hour at a time. Only the public certificate is in it.

part() gives the same resources for a console that joins the files of all tools into one stack. They are made from document(),
never written a second time, so the role, its trust and its permissions can't differ between the two.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any
from urllib.parse import quote

from ..tags import mark as made_mark
from . import words as W
from .facts import Answers, Facts, Statement

FINISH, VALUE = "FinishInTidewater", "ConnectionValue"      # the two outputs, named by the console
ANCHOR, PROFILE = "ThisComputer", "ThisComputerProfile"
MOST_RULES = 10_240     # characters AWS allows in a role's own permissions; spaces between them are not counted
NO_CERTIFICATE = "MADE UP: no certificate is in this example"
_IN_TEXT = re.compile(r"\$\{([A-Za-z0-9]+)(?=[.}])")       # ${Name} and ${Name.Attribute}; never ${AWS::Region}


class TooLong(ValueError):
    """AWS would not take a role with this many characters of permissions."""


def role_id(facts: Facts) -> str:
    """The role's name inside the file."""
    return f"Tidewater{facts.label}Role"


# ------------------------------------------------------------ the permissions

def _placed(value: Any) -> Any:
    """REGION and ACCOUNT become AWS's own names for the region and the account of the stack."""
    if isinstance(value, dict):
        return {k: _placed(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_placed(v) for v in value]
    if isinstance(value, str) and ("REGION" in value or "ACCOUNT" in value):
        return {"Fn::Sub": value.replace("REGION", "${AWS::Region}").replace("ACCOUNT", "${AWS::AccountId}")}
    return value


def statements(facts: Facts, level: str, answers: Answers) -> list[Statement]:
    """The permissions of a level and of those before it, then what AWS must refuse at every level. The answers go in last, so a folder
    that is called REGION stays a folder."""
    given = [done for each in facts.up_to(level) for statement in each.statements
             for done in facts.fill(_placed(copy.deepcopy(statement)), answers)]
    return given + [_placed(copy.deepcopy(statement)) for statement in facts.denies]


def rules_length(rules: list[Statement]) -> int:
    """The characters AWS counts, with the longest region and account filled in."""
    def plain(value: Any) -> Any:
        if isinstance(value, dict) and set(value) == {"Fn::Sub"}:
            return value["Fn::Sub"].replace("${AWS::Region}", "r" * 16).replace("${AWS::AccountId}", "0" * 12)
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        return [plain(v) for v in value] if isinstance(value, list) else value
    return len(json.dumps({"Version": "2012-10-17", "Statement": plain(rules)}, separators=(",", ":")))


# ------------------------------------------------------------ the file

def _tags(facts: Facts, level: str) -> list[dict[str, str]]:
    """The one mark of what a tool makes, and the level."""
    key, value = made_mark(facts.id)
    return [{"Key": key, "Value": value}, {"Key": "TidewaterLevel", "Value": level}]


def _tagged(resource: dict[str, Any], tags: list[dict[str, str]]) -> dict[str, Any]:
    """A tool's own resource with the setup's tags in front of its own. One that says no Tags stays as it is: AWS refuses tags on a kind
    that takes none. Most kinds have a list of Key and Value, some (a Glue job) a plain map."""
    own = resource.get("Properties", {}).get("Tags")
    if own is None:
        return resource
    if isinstance(own, dict):
        both: Any = {**own, **{tag["Key"]: tag["Value"] for tag in tags}}
    else:
        ours = {tag["Key"] for tag in tags}
        both = [*tags, *(tag for tag in own if tag["Key"] not in ours)]
    return {**resource, "Properties": {**resource["Properties"], "Tags": both}}


def _resources(facts: Facts, level: str, answers: Answers, certificate: str) -> dict[str, Any]:
    rules = statements(facts, level, answers)
    if rules_length(rules) > MOST_RULES:
        raise TooLong
    tags = _tags(facts, level)
    # Only a session signed with this computer's certificate comes through this anchor, so nobody else can become the role.
    trust = {"Effect": "Allow", "Principal": {"Service": "rolesanywhere.amazonaws.com"},
             "Action": ["sts:AssumeRole", "sts:SetSourceIdentity", "sts:TagSession"],
             "Condition": {"ArnEquals": {"aws:SourceArn": {"Fn::GetAtt": [ANCHOR, "TrustAnchorArn"]}}}}
    own = {
        ANCHOR: {"Type": "AWS::RolesAnywhere::TrustAnchor", "Properties": {
            "Name": facts.stack, "Enabled": True, "Tags": tags,
            "Source": {"SourceType": "CERTIFICATE_BUNDLE", "SourceData": {"X509CertificateData": certificate}}}},
        role_id(facts): {"Type": "AWS::IAM::Role", "Properties": {
            "RoleName": facts.role_name, "Description": f"Tidewater for {facts.name}: {facts.level(level).title}", "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [trust]},
            "Policies": [{"PolicyName": facts.role_name, "PolicyDocument": {"Version": "2012-10-17", "Statement": rules}}],
            "Tags": tags}},
        PROFILE: {"Type": "AWS::RolesAnywhere::Profile", "Properties": {
            "Name": facts.stack, "Enabled": True, "Tags": tags, "DurationSeconds": 3600,
            "RoleArns": [{"Fn::GetAtt": [role_id(facts), "Arn"]}]}}}
    more = facts.resources(level, answers)
    if set(own) & set(more):
        raise ValueError("a resource of the tool has the name of one of the setup's own")
    return {**own, **{name: _tagged(resource, tags) for name, resource in more.items()}}


def document(facts: Facts, level: str, answers: Answers, certificate: str, address: str, return_key: str, mark: str = "") -> dict[str, Any]:
    """The template. answers: checked ones. certificate: the public one, in lines. mark: says which answers are in this file, and comes
    back in the value; "" for a tool that asks nothing. Raises TooLong."""
    parts = [*facts.value_start.split(":"), "${AWS::AccountId}", "${AWS::Region}", f"${{{ANCHOR}.TrustAnchorId}}",
             f"${{{PROFILE}.ProfileId}}", "${AWS::StackName}", level, *([mark] if mark else [])]
    # What AWS fills in is letters, digits and hyphens, so only the colons between the parts need the link's spelling.
    link = f"{address}/setup/aws?key={quote(return_key, safe='')}&from={'%3A'.join(parts)}"
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": W.say(facts, W.FILE_ABOUT),
        "Metadata": {"Tidewater": {"Level": facts.level(level).title, "Undo": W.undo(facts, facts.stack)}},
        "Resources": _resources(facts, level, answers, certificate),
        "Outputs": {FINISH: {"Description": W.FINISH_ABOUT, "Value": {"Fn::Sub": link}},
                    VALUE: {"Description": W.VALUE_ABOUT, "Value": {"Fn::Sub": ":".join(parts)}}}}


def example(facts: Facts, level: str, answers: Answers, address: str, return_key: str, value: str) -> dict[str, Any]:
    """The sample's file: everything the real one holds, to read, but nothing AWS could make. AWS refuses a file without resources.
    value: a made-up one, to paste in the sample's own setup."""
    doc = document(facts, level, answers, NO_CERTIFICATE, address, return_key)
    held = {k: doc[k] for k in ("Description", "Metadata", "Resources", "Outputs")}
    return {"AWSTemplateFormatVersion": doc["AWSTemplateFormatVersion"], "Description": W.EXAMPLE,
            "Metadata": {"PasteThisInTheSample": value, "WhatARealFileHolds": held}, "Resources": {}}


def text(doc: dict[str, Any]) -> str:
    """A template as the file a person downloads: plain ASCII, so no editor or browser can change a character."""
    return json.dumps(doc, indent=1, ensure_ascii=True) + "\n"


# ------------------------------------------------------------ a part of one file for all tools

def _follow(node: Any, names: dict[str, str]) -> Any:
    """The same piece of the template, with every place that points at one of these names pointing at its new one."""
    if isinstance(node, list):
        return [_follow(x, names) for x in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, x in node.items():
        if key == "Fn::GetAtt":
            out[key] = [names[x[0]], *x[1:]]
        elif key == "Fn::Sub" and isinstance(x, str):
            out[key] = _IN_TEXT.sub(lambda m: "${" + names[m[1]], x)
        elif key == "Ref":
            out[key] = names.get(x, x)      # AWS::Region and the like stay
        elif key == "DependsOn":
            out[key] = names[x] if isinstance(x, str) else [names[name] for name in x]
        else:
            out[key] = _follow(x, names)
    return out


def part(facts: Facts, level: str, answers: Answers, certificate: str, mark: str = "", sample: bool = False) -> dict[str, Any]:
    """What the console joins with the parts of the other tools. Every name starts with the tool's label, as two tools may use the same
    one. sample: each resource is of a kind AWS does not know, so AWS refuses any file it is in."""
    doc = document(facts, level, answers, certificate, "", "", mark)
    names = {name: facts.label + name.removeprefix("Tidewater").removeprefix(facts.label) for name in doc["Resources"]}
    resources = {names[name]: _follow(x, names) for name, x in doc["Resources"].items()}
    if sample:
        resources = {name: {**x, "Type": x["Type"].replace("AWS::", "MadeUpSample::", 1)} for name, x in resources.items()}
    makes = [f"{W.ROLE_MADE}: {facts.role_name}", W.SIGN_IN_MADE,
             *(f"{m.what}: {m.name}" for m in facts.made if m.name and level in (m.levels or facts.values))]
    return {"tool": facts.id, "label": facts.label, "parameters": {}, "conditions": {}, "rules": {}, "resources": resources,
            "value": _follow(doc["Outputs"][VALUE]["Value"], names), "makes": makes}
