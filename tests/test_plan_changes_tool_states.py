"""Before and after from the states a warehouse tool's plans keep.

The Redshift tool keeps before and expected in every plan. These are made-up states in those shapes, read by
`changes` as the list says they read, so the list stays true while the toolkit changes. The shaping a tool does
itself (leave out what is only shown, name its queues) is written here as the list gives it.
"""

from __future__ import annotations

import json
from typing import Any

from tidewater_toolkit.plan_changes import change_lines, changes, full_lines

QUEUES = "wlm_json_configuration"
LABELS = {"attached_group": "Parameter group", "cluster_status": "Cluster", "cluster": "Cluster",
          "schema_exists": "Schema", "table_exists": "Table", "external_exists": "External schema",
          "query_execution_time": "running time", "scan_row_count": "rows scanned",
          "usage_limit.limit.amount": "Monthly compute limit",
          "usage_limit.limit.breach_action": "When the limit is reached"}
WORDS = {"schema_exists": lambda v: "there" if v else "not there",
         "table_exists": lambda v: "there" if v else "not there",
         "external_exists": lambda v: "there" if v else "not there",
         "amount": lambda n: f"{n:,} RPU-hours"}


def queue_setting(groups: dict[str, str], seconds: int, scaling: tuple[str, ...] = ()) -> str:
    """The queue setting as the cluster keeps it: one text of JSON, the queues in order with no name of their own."""
    def rules(n: int) -> list[dict[str, Any]]:
        return [{"rule_name": f"long_query_{n}", "action": "abort",
                 "predicate": [{"metric_name": "query_execution_time", "operator": ">", "value": seconds}]}]
    out: list[dict[str, Any]] = [
        {"user_group": [g], "user_group_wild_card": 0, "query_group": [g], "query_group_wild_card": 0, "auto_wlm": True,
         "queue_type": "auto", "priority": p, **({"concurrency_scaling": "auto"} if g in scaling else {}),
         "rules": rules(i)} for i, (g, p) in enumerate(groups.items(), 1)]
    return json.dumps([*out, {"auto_wlm": True, "priority": "normal", "rules": rules(0)}, {"short_query_queue": True}])


def queues(text: Any) -> Any:
    """The queue setting by queue name, each limit by what it measures. Text that is not such a list stays as it is."""
    try:
        items = json.loads(text)
        out: dict[str, Any] = {}
        for item in items:
            if item.get("short_query_queue"):
                out["Short query queue"] = True
                continue
            names = [*item.get("user_group", []), *item.get("query_group", [])]
            out[f"Queue {names[0]}" if names else "Default queue"] = {
                "priority": item.get("priority"), "extra_capacity": item.get("concurrency_scaling") == "auto",
                "limits": {r["predicate"][0]["metric_name"]: f"{r['action']} over {r['predicate'][0]['value']:,}"
                           for r in item.get("rules", [])}}
        return out
    except (TypeError, ValueError, AttributeError, KeyError, IndexError):
        return text


def shaped(state: dict[str, Any]) -> dict[str, Any]:
    """A plan's state as it is compared: without what is only shown, the parameters and queues at the top."""
    out: dict[str, Any] = {}
    for key, kept in state.items():
        if key in ("parameters", "config"):
            for name, value in kept.items():
                found = queues(value) if name == QUEUES else value
                out.update(found if isinstance(found, dict) else {name: found})
        elif key not in ("info", "group"):
            out[key] = kept
    return out


def lines(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return change_lines(changes(shaped(before), shaped(after), labels=LABELS, words=WORDS), indent="")


def test_a_stop_and_a_resize_read_from_their_states_as_they_are():
    assert lines({"cluster_status": "available", "instances": {}}, {"cluster_status": "paused", "instances": {}}) == [
        "- Cluster: from available to paused"]
    assert lines({"cluster_status": "available", "node_type": "ra3.large", "nodes": 2},
                 {"cluster_status": "available", "node_type": "ra3.xlplus", "nodes": 4}) == [
        "- Node type: from ra3.large to ra3.xlplus", "- Nodes: from 2 to 4"]


def test_the_queue_setting_as_kept_reads_as_cut_json():
    """Why a tool names its queues first: the setting is one long text, and its queues carry no name."""
    before = {"parameters": {QUEUES: queue_setting({"etl": "high", "reports": "normal"}, 600)}}
    after = {"parameters": {QUEUES: queue_setting({"etl": "high", "reports": "low"}, 600)}}
    found = changes(before, after)
    assert [c.label for c in found] == ["Parameters, wlm json configuration"] and found[0].folded
    assert '"rules": [{"rule_name"' in found[0].line


def test_queues_named_by_the_tool_read_one_line_a_setting():
    group = {"attached_group": "wh-params", "group": {"ours": True}}
    before = {**group, "parameters": {QUEUES: queue_setting({"etl": "high", "reports": "normal"}, 600)},
              "info": {"cluster_status": "available", "parameter_apply_status": "in-sync"}}
    after = {**group, "parameters": {QUEUES: queue_setting({"etl": "high", "reports": "low", "adhoc": "lowest"}, 900,
                                                           ("etl",))}}
    assert lines(before, after) == [
        "- Queue etl, extra capacity: from off to on",
        "- Queue etl, limits, running time: from abort over 600 to abort over 900",
        "- Queue reports, priority: from normal to low",
        "- Queue reports, limits, running time: from abort over 600 to abort over 900",
        "- Queue adhoc, priority: set to lowest",
        "- Queue adhoc, extra capacity: set to off",
        "- Queue adhoc, limits, running time: set to abort over 900",
        "- Default queue, limits, running time: from abort over 600 to abort over 900"]


def test_a_queue_taken_out_is_one_line_with_its_settings_under_details():
    before = {"parameters": {QUEUES: queue_setting({"etl": "high", "reports": "normal"}, 600)}}
    after = {"parameters": {QUEUES: queue_setting({"etl": "high"}, 600)}}
    found = changes(shaped(before), shaped(after), labels=LABELS, words=WORDS)
    assert change_lines(found, indent="") == ["- Queue reports: removed (see Details)"]
    assert "normal" in "\n".join(full_lines(found))


def test_a_queue_setting_that_cannot_be_read_is_still_said():
    before = {"parameters": {QUEUES: "[{oops"}}
    after = {"parameters": {QUEUES: queue_setting({}, 600)}}
    assert lines(before, after) == [
        "- Default queue, priority: set to normal", "- Default queue, extra capacity: set to off",
        "- Default queue, limits, running time: set to abort over 600", "- Short query queue: set to on",
        "- Wlm json configuration: removed (was [{oops)"]


def test_what_is_only_shown_is_left_out_by_the_tool_not_by_the_toolkit():
    before = {"parameters": {"require_ssl": "false"}, "info": {"cluster_status": "available"}}
    after = {"parameters": {"require_ssl": "true"}}
    assert change_lines(changes(before, after), indent="") == [
        "- Parameters, require SSL: from false to true", "- Info: removed (see Details)"]
    assert lines(before, after) == ["- Require SSL: from false to true"]


def test_a_new_parameter_group_and_hardening():
    before = {"attached_group": "default.redshift-1.0", "group": None, "parameters": {}}
    after = {"attached_group": "wh-params", "group": {"ours": True},
             "parameters": {"require_ssl": "true", "enable_user_activity_logging": "true"}}
    assert lines(before, after) == [
        "- Parameter group: from default.redshift-1.0 to wh-params", "- Require SSL: set to true",
        "- Enable user activity logging: set to true"]


def test_a_serverless_workgroup_and_its_monthly_limit():
    before = {"config": {"max_query_execution_time": "0", "search_path": "$user, public"},
              "usage_limit": {"count": 0, "limit": None}, "info": {"workgroup_status": "AVAILABLE"}}
    after = {"config": {"max_query_execution_time": "900", "search_path": "$user, public"},
             "usage_limit": {"count": 1, "limit": {"amount": 1296, "breach_action": "deactivate"}}}
    assert lines(before, after) == [
        "- Max query execution time: from 0 to 900", "- Usage limit, count: from 0 to 1",
        "- Monthly compute limit: set to 1,296 RPU-hours", "- When the limit is reached: set to deactivate"]
    after["usage_limit"]["limit"]["amount"] = 2000
    before["usage_limit"] = {"count": 1, "limit": {"amount": 1296, "breach_action": "deactivate"}}
    assert lines(before, after)[1:] == ["- Monthly compute limit: from 1,296 RPU-hours to 2,000 RPU-hours"]
    assert lines(after, after) == []


def test_a_schema_its_roles_a_grant_a_snapshot_and_a_table():
    roles = ["sales_owner", "sales_reader", "sales_writer"]
    assert lines({"schema_exists": False, "roles": []}, {"schema_exists": True, "roles": roles}) == [
        "- Schema: from not there to there", "- Roles: from empty to sales_owner, sales_reader, sales_writer"]
    assert lines({"schema_exists": True, "roles": ["sales_reader"]}, {"schema_exists": True, "roles": roles}) == [
        "- Roles: adds sales_owner, sales_writer"]
    assert lines({"cluster": "paused"}, {"schema_exists": True, "roles": roles, "cluster": "available",
                                         "access_missing": [], "access_granted": ["read ana", "write etl_role"],
                                         "external_exists": True}) == [
        "- Schema: set to there", "- Roles: set to sales_owner, sales_reader, sales_writer",
        "- Cluster: from paused to available", "- Access missing: set to empty",
        "- Access granted: set to read ana, write etl_role", "- External schema: set to there"]
    found = {"role_found": True, "grantee_found": True}
    assert lines({**found, "granted": False}, {**found, "granted": True}) == ["- Granted: from off to on"]
    assert lines({"snapshot": None}, {"snapshot": "available"}) == ["- Snapshot: set to available"]
    assert lines({"schema_exists": True, "table_exists": False, "loaded": "not yet"},
                 {"schema_exists": True, "table_exists": True, "loaded": "loaded"}) == [
        "- Table: from not there to there", "- Loaded: from not yet to loaded"]


def test_a_plan_that_changes_nothing_has_no_lines():
    state = {"attached_group": "wh-params", "group": {"ours": True},
             "parameters": {QUEUES: queue_setting({"etl": "high"}, 600)}}
    assert lines({**state, "info": {"cluster_status": "available"}}, state) == []


def test_a_first_install_of_the_guard_is_a_line_for_every_setting():
    """Why a plan that only makes things is better left to its steps, as on S3-compatible storage."""
    after = {"role": {"ours": True}, "function": {"Runtime": "python3.12", "Timeout": 60, "MemorySize": 256},
             "function_ours": True, "permission": True, "rule": {"ScheduleExpression": "rate(15 minutes)",
                                                                 "State": "ENABLED"},
             "targets": [{"Id": "guard", "Arn": "made-up"}], "log_group": {"retention_days": 30}}
    before = {"role": None, "function": None, "function_ours": False, "permission": False, "rule": None, "targets": [],
              "log_group": None}
    found = lines(before, after)
    assert len(found) == 10 and found[-1] == "- Log group, retention days: set to 30"
    assert "- Rule, schedule expression: set to rate(15 minutes)" in found
