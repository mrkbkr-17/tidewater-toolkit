"""GET /v1/tags: the tags on the things a tool sees (made-up things; nothing reaches AWS)."""

import pytest
from test_serve import Tool
from tidewater_toolkit import tags_used as U
from tidewater_toolkit.serve import Service

AT = "2026-12-26T06:00:00Z"
THINGS = [{"id": "a", "name": "a", "tags": {"team": "web", "ManagedBy": "tidewater-buckets", "aws:x": "y"}},
          {"id": "b", "name": "b", "tags": {"team": "data", "note": ""}}, {"id": "c", "name": "c", "tags": {"team": "web"}}]


def test_the_answer_counts_and_leaves_out_what_people_do_not_manage():
    doc = U.answer(THINGS, AT)
    assert doc["tags"] == [{"key": "note", "values": [{"value": "", "count": 1}]},
                           {"key": "team", "values": [{"value": "web", "count": 2}, {"value": "data", "count": 1}]}]
    assert doc["total"] == 3 and doc["things"][0] == {"id": "a", "name": "a", "tags": {"team": "web"}}
    assert U.answer([], None)["things"] == [] and "own_list" not in doc


@pytest.mark.parametrize("change", [{"read_at": "today"}, {"total": 1}, {"extra": 1}, {"tags": None}, {"own_list": [{"nokey": 1}]},
                                    {"things": [{"id": "arn:aws:s3:::x", "name": "x", "tags": {}}]}, {"things": [{"id": "x"}]}])
def test_a_wrong_answer_is_refused(change):
    with pytest.raises(U.TagsUsedError):
        U.check({**U.answer(THINGS, AT), **change})


def test_the_service_answers_only_for_a_tool_that_has_it():
    class Tagged(Tool):
        def tags_used(self, person):
            return U.answer(THINGS, AT)

    class Wrong(Tool):
        def tags_used(self, person):
            return {}

    def get(tool):
        return Service(tool, open=True).handle("GET", "/v1/tags")
    status, doc = get(Tagged())[:2]
    assert status == 200 and doc["total"] == 3
    assert get(Tool())[0] == 404 and get(Wrong())[0] == 500
