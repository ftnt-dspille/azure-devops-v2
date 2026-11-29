"""Offline shape tests for the dropdown option operations (pickers.py) and the picker value handling in
connector.execute. They replay hand-written responses in the documented Azure DevOps shapes, so they check the
logic (labels, cascade, missing parents, stripping) and do NOT count as live replays: the live recordings
(fixtures/live/<op>.json) are the success mocks the coverage gate requires for each option operation."""
from __future__ import annotations

from urllib.parse import urlparse

import pytest

import _bootstrap  # noqa: F401
from adov2 import connections
from adov2.connector import AzureDevOpsV2
from adov2.pickers import label, unpick, unpick_params
from adov2.typed import OPERATION_MODELS
from fake_ado import FakeResponse, TEST_ORG, TEST_PROJECT

CONNECTOR = AzureDevOpsV2()
PAT = {"organization": TEST_ORG, "project": TEST_PROJECT, "auth_type": "Personal Access Token",
       "api_key": "example-pat", "server_url": "https://dev.azure.com"}
NO_DEFAULT = dict(PAT, project="")
GUID = "00000000-0000-0000-0000-0000000000aa"


class Routes:
    """Answers each request by method and path suffix; records every call so a test can assert none was made."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, **kwargs):
        path = urlparse(url).path.replace("/%s" % TEST_ORG, "", 1)
        self.calls.append((method, path))
        for (verb, suffix), body in self.routes.items():
            if verb == method and path.endswith(suffix):
                return FakeResponse(200, body)
        raise AssertionError("no route for %s %s" % (method, path))


def _install(monkeypatch, routes):
    monkeypatch.setattr(connections.requests, "request", routes)


def _run(op, config, params):
    return CONNECTOR.execute(dict(config), op, dict(params))


# ------------------------------------------------------------------ labels and stripping

def test_label_shows_the_value_only_when_display_equals_value():
    assert label("main", "main") == "main"
    assert label("sample-app", GUID) == "sample-app [%s]" % GUID
    assert label("", "42") == "42"


@pytest.mark.parametrize("picked, value", [
    ("sample-app [%s]" % GUID, GUID),
    ("Fix [urgent] tracker [12]", "12"),
    ("  main  ", "  main  "),
    ("{{vars.input.repo}}", "{{vars.input.repo}}"),
    ("feature/x", "feature/x"),
])
def test_unpick_returns_the_value_a_label_stands_for(picked, value):
    assert unpick(picked) == value


def test_unpick_handles_a_multiselect_list():
    assert unpick(["Ada Lovelace [ada@example.com]", "bare@example.com"]) == ["ada@example.com", "bare@example.com"]


def test_unpick_params_only_touches_picker_keys():
    params = unpick_params({"repository_id": "sample-app [%s]" % GUID, "title": "Keep [this]", "pipeline_id": "7 [9]"})
    assert params == {"repository_id": GUID, "title": "Keep [this]", "pipeline_id": "9"}


# ------------------------------------------------------------------ organization level

def test_project_options_are_plain_names(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/_apis/projects"): {"value": [{"id": GUID, "name": "example-project"}]}}))
    assert _run("list_project_options", PAT, {}) == ["example-project"]


def test_user_options_put_the_principal_name_in_the_value(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/_apis/graph/users"): {"value": [
        {"displayName": "Ada Lovelace", "principalName": "ada@example.com"},
        {"displayName": "No Principal", "mailAddress": "mail@example.com"},
        {"displayName": "Nothing"},
    ]}}))
    assert _run("list_user_options", PAT, {}) == ["Ada Lovelace [ada@example.com]",
                                                  "No Principal [mail@example.com]"]


# ------------------------------------------------------------------ cascade: missing parent is an empty list

@pytest.mark.parametrize("op, params", [
    ("list_repository_options", {}),
    ("list_branch_options", {}),
    ("list_pipeline_options", {}),
    ("list_pipeline_run_options", {"pipeline_id": "{{vars.input.pipeline}}"}),
    ("list_pipeline_run_options", {"pipeline_id": ""}),
    ("list_work_item_type_options", {}),
    ("list_work_item_options", {}),
    ("list_service_connection_options", {}),
    ("list_wiki_options", {}),
])
def test_missing_parent_is_an_empty_list_with_no_call(monkeypatch, op, params):
    routes = Routes({})
    _install(monkeypatch, routes)
    assert _run(op, NO_DEFAULT, params) == []
    assert routes.calls == []


def test_repository_options_use_the_default_project_when_no_sibling_is_set(monkeypatch):
    routes = Routes({("GET", "/%s/_apis/git/repositories" % TEST_PROJECT): {"value": [
        {"id": GUID, "name": "sample-app"}, {"name": "no-id"}]}})
    _install(monkeypatch, routes)
    assert _run("list_repository_options", PAT, {}) == ["sample-app [%s]" % GUID]


def test_repository_options_follow_the_project_sibling(monkeypatch):
    routes = Routes({("GET", "/xyz/_apis/git/repositories"): {"value": [{"id": GUID, "name": "app"}]}})
    _install(monkeypatch, routes)
    assert _run("list_repository_options", PAT, {"project": "Other [xyz]"}) == ["app [%s]" % GUID]
    assert routes.calls == [("GET", "/xyz/_apis/git/repositories")]


# ------------------------------------------------------------------ branches

def test_branch_options_strip_refs_heads(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/refs"): {"value": [
        {"name": "refs/heads/main"}, {"name": "refs/heads/feature/x"}, {"name": "refs/tags/v1"}]}}))
    assert _run("list_branch_options", PAT, {"repository_id": "sample-app [%s]" % GUID}) == ["main", "feature/x"]


def test_run_pipeline_branch_uses_the_pipeline_yaml_repository(monkeypatch):
    routes = Routes({
        ("GET", "/pipelines/7"): {"id": 7, "configuration": {"type": "yaml", "repository": {"id": GUID}}},
        ("GET", "/refs"): {"value": [{"name": "refs/heads/main"}]},
    })
    _install(monkeypatch, routes)
    assert _run("list_branch_options", PAT, {"pipeline_id": "Build [7]"}) == ["main"]
    assert ("GET", "/%s/_apis/pipelines/7" % TEST_PROJECT) in routes.calls


def test_branch_options_with_a_pipeline_without_a_repository_is_empty(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/pipelines/7"): {"id": 7, "configuration": {"type": "unknown"}}}))
    assert _run("list_branch_options", PAT, {"pipeline_id": "7"}) == []


# ------------------------------------------------------------------ pipelines, runs, work items, wiki, service connections

def test_pipeline_run_options_use_the_pipeline_sibling(monkeypatch):
    routes = Routes({("GET", "/pipelines/42/runs"): {"value": [{"id": 9, "name": "20261129.1"}]}})
    _install(monkeypatch, routes)
    assert _run("list_pipeline_run_options", PAT, {"pipeline_id": "Build [42]"}) == ["20261129.1 [9]"]


def test_pipeline_options_are_label_value(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/pipelines"): {"value": [{"id": 3, "name": "sample-app-ci"}]}}))
    assert _run("list_pipeline_options", PAT, {}) == ["sample-app-ci [3]"]


def test_pull_request_options_are_project_wide_without_a_repository(monkeypatch):
    routes = Routes({("GET", "/%s/_apis/git/pullrequests" % TEST_PROJECT): {"value": [
        {"pullRequestId": 5, "title": "Add docs"}]}})
    _install(monkeypatch, routes)
    assert _run("list_pull_request_options", PAT, {}) == ["Add docs [5]"]


def test_pull_request_options_follow_the_repository_sibling(monkeypatch):
    routes = Routes({("GET", "/repositories/%s/pullrequests" % GUID): {"value": [
        {"pullRequestId": 6, "title": "Fix"}]}})
    _install(monkeypatch, routes)
    assert _run("list_pull_request_options", PAT, {"repository_id": GUID}) == ["Fix [6]"]


def test_work_item_options_read_titles_of_the_open_items(monkeypatch):
    routes = Routes({
        ("POST", "/wiql"): {"workItems": [{"id": 11}, {"id": 12}]},
        ("GET", "/workitems"): {"value": [{"id": 11, "fields": {"System.Title": "Triage [alert]"}},
                                          {"id": 12, "fields": {"System.Title": "Second"}}]},
    })
    _install(monkeypatch, routes)
    assert _run("list_work_item_options", PAT, {}) == ["Triage [alert] [11]", "Second [12]"]


def test_work_item_type_options_are_names(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/workitemtypes"): {"value": [{"name": "Issue"}, {"name": "Task"}]}}))
    assert _run("list_work_item_type_options", PAT, {}) == ["Issue", "Task"]


def test_service_connection_and_wiki_options(monkeypatch):
    _install(monkeypatch, Routes({
        ("GET", "/serviceendpoint/endpoints"): {"value": [{"id": GUID, "name": "example-generic-connection"}]},
        ("GET", "/wiki/wikis"): {"value": [{"id": "wiki-guid", "name": "Lab wiki"}]},
    }))
    assert _run("list_service_connection_options", PAT, {}) == ["example-generic-connection [%s]" % GUID]
    assert _run("list_wiki_options", PAT, {}) == ["Lab wiki [wiki-guid]"]


# ------------------------------------------------------------------ actions take a label as well as a bare value

def test_an_action_accepts_a_picked_pipeline_and_run(monkeypatch):
    routes = Routes({("GET", "/pipelines/42/runs/9"): {"id": 9, "state": "completed", "result": "succeeded"}})
    _install(monkeypatch, routes)
    result = _run("get_pipeline_run", PAT, {"pipeline_id": "Build [42]", "run_id": "20261129.1 [9]"})
    assert result["result"] == "succeeded"
    assert routes.calls == [("GET", "/%s/_apis/pipelines/42/runs/9" % TEST_PROJECT)]


def test_a_picked_reviewer_list_becomes_identity_ids(monkeypatch):
    routes = Routes({
        ("POST", "/pullrequests"): {"pullRequestId": 1, "title": "t"},
    })
    _install(monkeypatch, routes)
    result = _run("create_pull_request", PAT, {
        "repository_id": "sample-app [%s]" % GUID, "source_branch": "feature/x [feature/x]",
        "title": "t", "reviewers": ["Ada [%s]" % GUID]})
    assert result["pullRequestId"] == 1


def test_a_jinja_expression_in_a_text_picker_is_kept_for_the_render(monkeypatch):
    # the UI sends a Jinja expression as typed text; it is not stripped, and an unrendered parent counts as missing
    routes = Routes({})
    _install(monkeypatch, routes)
    assert unpick("{{vars.input.branch}}") == "{{vars.input.branch}}"
    assert _run("list_branch_options", PAT, {"repository_id": "{{vars.input.repo}}"}) == []
    assert routes.calls == []


def test_picker_results_are_plain_string_lists(monkeypatch):
    _install(monkeypatch, Routes({("GET", "/_apis/projects"): {"value": [{"id": GUID, "name": "A"}]}}))
    result = _run("list_project_options", PAT, {})
    assert isinstance(result, list) and all(isinstance(item, str) for item in result)
    assert OPERATION_MODELS["list_project_options"][1].model_validate(result).root == ["A"]
