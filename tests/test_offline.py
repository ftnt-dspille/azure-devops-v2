"""Offline tests for the Azure DevOps v2 connector. Every operation is replayed from its live recording
(fixtures/live/<op>.json, or a labelled synthetic one) through tests/fake_ado.py; error paths use the live
error recordings. Nothing here calls Azure DevOps or Entra ID."""
from __future__ import annotations

import json

import pytest

import _bootstrap  # noqa: F401  (the conftest installed the SDK stub and the package alias)
from adov2 import connections
from adov2.connector import AzureDevOpsV2
from adov2.operations import OPERATIONS, check_health
from adov2.typed import OPERATION_MODELS
from fake_ado import LIVE, SYNTH, WRONG_SECRET, Replay, TEST_ORG, TEST_PROJECT, load, load_error
from fake_ado import FakeResponse
from connectors.core.connector import ConnectorError

CONNECTOR = AzureDevOpsV2()
SP_CONFIG = {"organization": TEST_ORG, "project": TEST_PROJECT, "auth_type": "Entra ID Service Principal",
             "tenant_id": "00000000-0000-0000-0000-000000000001",
             "client_id": "00000000-0000-0000-0000-000000000002", "client_secret": "example-secret",
             "server_url": "https://dev.azure.com", "verify_ssl": True}
PAT_CONFIG = {"organization": TEST_ORG, "project": TEST_PROJECT, "auth_type": "Personal Access Token",
              "api_key": "example-pat", "server_url": "https://dev.azure.com"}
STATUS = {code: json.loads((LIVE / "status" / (code + ".json")).read_text()) for code in ("400", "401", "403", "404")}


@pytest.fixture(autouse=True)
def _no_token_cache(monkeypatch):
    connections._token_cache.clear()
    yield
    connections._token_cache.clear()


def _install(monkeypatch, replay):
    monkeypatch.setattr(connections.requests, "request", lambda method, url, **kw: replay.handle(method, url, **kw))
    monkeypatch.setattr(connections.requests, "post", lambda url, **kw: replay.post(url, **kw))


def _success_ops():
    names = sorted(p.stem for p in LIVE.glob("*.json")) + sorted(p.stem for p in SYNTH.glob("*.json"))
    return sorted(set(names))


def _error_names():
    return sorted(p.stem for p in (LIVE / "errors").glob("*.json"))


# ------------------------------------------------------------------ every operation, from its recording

@pytest.mark.parametrize("op", _success_ops())
def test_success_replays_the_recorded_exchange(op, monkeypatch):
    recorded = load(op)
    replay = Replay(recorded["calls"], wrong_secret_body=STATUS["401"]["body"])
    _install(monkeypatch, replay)
    result = CONNECTOR.execute(dict(SP_CONFIG), op, dict(recorded["params"]))
    assert replay.unused() == [], "recorded calls the operation did not make: %s" % replay.unused()
    assert json.loads(json.dumps(result)) == json.loads(json.dumps(recorded["result"]))
    OPERATION_MODELS[op][1].model_validate(result)


@pytest.mark.parametrize("name", _error_names())
def test_error_replays_the_recorded_refusal(name, monkeypatch):
    recorded = load_error(name)
    replay = Replay(recorded["calls"], wrong_secret_body=STATUS["401"]["body"])
    _install(monkeypatch, replay)
    op = name.split(".")[0]
    config = dict(SP_CONFIG)
    if recorded.get("status") == 401:
        config["client_secret"] = WRONG_SECRET
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(config, op, dict(recorded["params"]))
    text = str(raised.value).replace(TEST_PROJECT, "<project>").replace(TEST_ORG, "<organization>")
    assert text == recorded["error"]


@pytest.mark.parametrize("code", ["400", "401", "403", "404"])
def test_status_class_bodies_exist_once(code):
    body = STATUS[code]
    assert body["status"] == int(code)
    assert body["error"]


def test_429_is_synthetic_and_says_so():
    data = json.loads((LIVE / "status" / "429.json").read_text())
    assert data["source"] == "synthetic" and data["reason"]


# ------------------------------------------------------------------ auth and the request layer

def test_service_principal_requests_a_client_credentials_token(monkeypatch):
    seen = {}

    def fake_post(url, data=None, **kwargs):
        seen["url"], seen["data"] = url, data
        return FakeResponse(200, {"access_token": "t", "expires_in": 3600})

    monkeypatch.setattr(connections.requests, "post", fake_post)
    monkeypatch.setattr(connections.requests, "request",
                        lambda method, url, **kw: FakeResponse(200, {"value": []},
                                                               {}) if "projects" in url else None)
    CONNECTOR.execute(dict(SP_CONFIG), "list_projects", {"top": 1})
    assert seen["url"].endswith("/00000000-0000-0000-0000-000000000001/oauth2/v2.0/token")
    assert seen["data"]["grant_type"] == "client_credentials"
    assert seen["data"]["scope"] == "499b84ac-1321-427f-aa17-267ca6975798/.default"


def test_service_principal_refusal_is_a_connector_error(monkeypatch):
    monkeypatch.setattr(connections.requests, "post",
                        lambda url, **kw: FakeResponse(401, {"error_description": "AADSTS7000215: bad secret"}))
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(dict(SP_CONFIG), "list_projects", {"top": 1})
    assert "HTTP 401" in str(raised.value) and "AADSTS7000215" in str(raised.value)


def test_pat_sends_basic_auth_with_empty_user(monkeypatch):
    seen = {}

    def fake_request(method, url, **kwargs):
        seen["auth"] = kwargs["headers"]["Authorization"]
        return FakeResponse(200, {"value": []})

    monkeypatch.setattr(connections.requests, "request", fake_request)
    CONNECTOR.execute(dict(PAT_CONFIG), "list_projects", {"top": 1})
    import base64
    assert base64.b64decode(seen["auth"].split(" ", 1)[1]).decode() == ":example-pat"


def test_pat_auth_needs_a_token():
    with pytest.raises(ConnectorError):
        CONNECTOR.execute(dict(PAT_CONFIG, api_key=""), "list_projects", {"top": 1})


def test_host_outside_azure_devops_is_refused():
    client = connections.AzureDevOpsClient(dict(PAT_CONFIG))
    with pytest.raises(ConnectorError):
        client.request("GET", "/_apis/projects", base="https://evil.example.com/")


def test_path_with_parent_segments_is_refused():
    with pytest.raises(ConnectorError):
        connections.safe_path("/_apis/../../secret")
    with pytest.raises(ConnectorError):
        connections.safe_path("https://evil.example.com/x")


def test_segment_refuses_separators():
    with pytest.raises(ConnectorError):
        connections.seg("a/b", "Repository")


def test_429_is_retried_then_succeeds(monkeypatch):
    import adov2.connections as cn
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return FakeResponse(429, {"message": "slow down"}, {"Retry-After": "0"})
        return FakeResponse(200, {"value": []})

    monkeypatch.setattr(cn.requests, "request", fake_request)
    monkeypatch.setattr(cn.time, "sleep", lambda s: None)
    CONNECTOR.execute(dict(PAT_CONFIG), "list_projects", {"top": 1})
    assert len(calls) == 2


def test_429_after_retries_is_reported_with_retry_after(monkeypatch):
    import adov2.connections as cn
    monkeypatch.setattr(cn.requests, "request",
                        lambda method, url, **kw: FakeResponse(429, {"message": "busy"}, {"Retry-After": "7"}))
    monkeypatch.setattr(cn.time, "sleep", lambda s: None)
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(dict(PAT_CONFIG), "list_projects", {"top": 1})
    assert "HTTP 429" in str(raised.value) and "retry after 7" in str(raised.value)


# ------------------------------------------------------------------ connector input handling

def test_unknown_operation_is_refused():
    with pytest.raises(ConnectorError):
        CONNECTOR.execute(dict(PAT_CONFIG), "delete_everything", {})


def test_invalid_input_is_refused_before_any_call(monkeypatch):
    _install(monkeypatch, Replay([]))
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(dict(PAT_CONFIG), "get_pull_requests_by_id", {"pull_request_id": "not-a-number"})
    assert "Invalid input for get_pull_requests_by_id" in str(raised.value)


def test_empty_form_fields_are_absent_fields(monkeypatch):
    recorded = load("list_pipelines")
    replay = Replay(recorded["calls"])
    _install(monkeypatch, replay)
    CONNECTOR.execute(dict(SP_CONFIG), "list_pipelines", {"top": 5, "project": ""})
    assert replay.unused() == []


def test_json_fields_arrive_as_text_and_are_parsed(monkeypatch):
    recorded = load("create_work_item")
    replay = Replay(recorded["calls"])
    _install(monkeypatch, replay)
    result = CONNECTOR.execute(dict(SP_CONFIG), "create_work_item", {
        "work_item_type": "Task", "title": "Example captured task", "description": "Placeholder work item (example.com).",
        "fields": '{"System.Tags": "soc"}'})
    assert result["id"] is not None


def test_bad_json_field_is_refused():
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(dict(PAT_CONFIG), "push_repository", {"repository_id": "r", "branch": "main",
                                                               "commit_message": "m", "files": "{not json"})
    assert "files must be a JSON object" in str(raised.value)


def test_push_refuses_an_empty_file_set(monkeypatch):
    _install(monkeypatch, Replay([]))
    with pytest.raises(ConnectorError):
        OPERATIONS["push_repository"](dict(PAT_CONFIG), {"repository_id": "r", "branch": "main",
                                                        "commit_message": "m", "files": {}})


def test_update_repository_sends_name_first(monkeypatch):
    recorded = load("update_repository")
    replay = Replay(recorded["calls"])
    bodies = []
    original = replay.handle

    def spy(method, url, **kw):
        if method == "PATCH":
            bodies.append(kw["data"])
        return original(method, url, **kw)

    monkeypatch.setattr(connections.requests, "request", spy)
    monkeypatch.setattr(connections.requests, "post", lambda url, **kw: replay.post(url, **kw))
    CONNECTOR.execute(dict(SP_CONFIG), "update_repository", {"repository_id": "example-created-repo",
                                                             "is_disabled": False})
    assert bodies and json.loads(bodies[0]).get("name") and list(json.loads(bodies[0]))[0] == "name"


def test_wiki_update_sends_the_read_version_as_if_match(monkeypatch):
    recorded = load("create_or_update_wiki_page")
    replay = Replay(recorded["calls"])
    headers_seen = []
    original = replay.handle

    def spy(method, url, **kw):
        if method == "PUT":
            headers_seen.append(kw["headers"].get("If-Match"))
        return original(method, url, **kw)

    monkeypatch.setattr(connections.requests, "request", spy)
    monkeypatch.setattr(connections.requests, "post", lambda url, **kw: replay.post(url, **kw))
    CONNECTOR.execute(dict(SP_CONFIG), "create_or_update_wiki_page", {
        "wiki_id": recorded["params"]["wiki_id"], "path": "/Example-Runbook", "content": "# Runbook"})
    assert headers_seen and headers_seen[0] == next(c["etag"] for c in recorded["calls"] if c.get("etag"))


def test_health_check_requires_the_principal_when_configured(monkeypatch):
    monkeypatch.setattr("adov2.operations.list_users", lambda config, params: {"value": [{"principalName": "other"}]})
    monkeypatch.setattr(connections.requests, "request", lambda method, url, **kw: FakeResponse(200, {"value": []}))
    with pytest.raises(ConnectorError):
        check_health(dict(PAT_CONFIG, principalName="svc@example.com"))


def test_secret_never_appears_in_an_error(monkeypatch):
    monkeypatch.setattr(connections.requests, "post",
                        lambda url, **kw: FakeResponse(401, {"error_description": "nope"}))
    with pytest.raises(ConnectorError) as raised:
        CONNECTOR.execute(dict(SP_CONFIG, client_secret="s3cret-value-for-test"), "list_projects", {"top": 1})
    assert "s3cret-value-for-test" not in str(raised.value)
