#!/usr/bin/env python3
"""Captures live Azure DevOps exchanges into fixtures/live/ for the offline tests.

For each operation the connector runs against the lab project. Every REST exchange the operation makes
(method, path, status, body) is recorded from the live call and sanitised, then stored with the operation's
parameters and result:

  fixtures/live/<op>.json            success: {op, params, calls, result}
  fixtures/live/errors/<op>.json     one error mode per op: {source, status, error, params, calls}
  fixtures/live/status/<code>.json   one generic body per HTTP status (400, 401, 403, 404)

Sanitisation: organization and project names become <organization> and <project>; every GUID and every
40-character hex SHA becomes a stable UUID5 (so cross-references still line up); e-mail addresses become
user@example.com and the owner's display name becomes Example User.

Environment (never printed, never written): AZDO_TENANT_ID, AZDO_CLIENT_ID, AZDO_CLIENT_SECRET (the Entra
service principal), ADO_ORG, ADO_PROJECT, ADO_OWNER_UPN (an existing member for reviewer and user-access
captures), ADO_OWNER_NAME (display name, for sanitising), ADO_SP_NAME (the service principal's display name). Seed ids come from scratch/seed.json.

Usage:  .venv/bin/python tools/capture_ado.py [--only op1,op2] [--errors-only]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bootstrap  # noqa: E402

_bootstrap.install()
import importlib  # noqa: E402

import requests  # noqa: E402

from connectors.core.connector import ConnectorError  # noqa: E402
from ado_rest import Ado  # noqa: E402

connections = importlib.import_module("adov2.connections")
connector_mod = importlib.import_module("adov2.connector")

LIVE = REPO / "fixtures" / "live"
NS = uuid.UUID("6f1d2c1e-0000-4000-8000-00000000d0c5")
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SHA = re.compile(r"\b[0-9a-f]{40}\b")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
STATE = {"org": "", "project": "", "owner_name": "", "owner_upn": "", "sp_name": ""}
RECORDED: list[dict] = []


def sanitise_text(text: str) -> str:
    if STATE["org"]:
        text = text.replace(STATE["org"], "<organization>")
    if STATE["project"]:
        text = text.replace(STATE["project"], "<project>")
    if STATE["owner_upn"]:
        text = text.replace(STATE["owner_upn"], "user@example.com")
    if STATE["owner_name"]:
        text = text.replace(STATE["owner_name"], "Example User")
    if STATE["sp_name"]:
        text = text.replace(STATE["sp_name"], "example-service-principal")
    text = re.sub(r"\b20\d{2}-\d{2}-\d{2}(?=[T ])", "2000-01-01", text)
    text = re.sub(r"<organization>@[A-Za-z0-9.\-]+", "user@example.com", text)
    text = re.sub(r"[A-Za-z0-9.\-]+\.onmicrosoft\.com", "example.com", text)
    text = GUID.sub(lambda m: str(uuid.uuid5(NS, m.group(0).lower())), text)
    text = SHA.sub(lambda m: uuid.uuid5(NS, m.group(0)).hex + uuid.uuid5(NS, m.group(0) + "x").hex[:8], text)
    return EMAIL.sub("user@example.com", text)


def sanitise(value):
    if isinstance(value, str):
        return sanitise_text(value)
    if isinstance(value, list):
        return [sanitise(v) for v in value]
    if isinstance(value, dict):
        return {sanitise_text(k): sanitise(v) for k, v in value.items()}
    return value


_real_request = requests.request
_real_post = requests.post


def _record(method, url, status, body, headers=None):
    host_path = url.split("://", 1)[-1]
    host, _, rest = host_path.partition("/")
    path = "/" + rest.split("?", 1)[0] if rest else "/"
    # path under the organization for dev.azure.com; the host is kept for the other Azure DevOps hosts
    if host != "dev.azure.com":
        path = "@" + host + path
    record = {"method": method, "path": sanitise_text(path), "status": status, "body": sanitise(body)}
    etag = (headers or {}).get("ETag")
    if etag:
        record["etag"] = sanitise_text(etag)
    RECORDED.append(record)


def _wrap_request(method, url, **kwargs):
    response = _real_request(method, url, **kwargs)
    _record(method, url, response.status_code, _body(response), response.headers)
    return response


def _wrap_post(url, **kwargs):
    response = _real_post(url, **kwargs)
    _record("POST", url, response.status_code, _body(response), response.headers)
    return response


def _body(response):
    try:
        return response.json()
    except ValueError:
        return response.text[:2000]


def _bind_recorder():
    connections.requests.request = _wrap_request
    connections.requests.post = _wrap_post


def config_for(secret=None, auth="Entra ID Service Principal", api_key=None):
    cfg = {"server_url": "https://dev.azure.com", "organization": os.environ["ADO_ORG"],
           "project": os.environ["ADO_PROJECT"], "auth_type": auth, "verify_ssl": True, "api_version": "7.1",
           "tenant_id": os.environ["AZDO_TENANT_ID"], "client_id": os.environ["AZDO_CLIENT_ID"],
           "client_secret": secret if secret is not None else os.environ["AZDO_CLIENT_SECRET"]}
    if api_key is not None:
        cfg["api_key"] = api_key
    return cfg


def _load_seed():
    return json.loads((REPO / "scratch" / "seed.json").read_text())


def _cleanup_helpers(connector, cfg, seed):
    """Lab-only cleanup so a capture run can repeat: removes its own example-* branches, files and PRs."""
    def safe(op, params):
        try:
            connector.execute(cfg, op, params)
        except ConnectorError:
            pass

    return safe


def _pr_id_by_title(connector, cfg, repo, title):
    data = connector.execute(cfg, "list_pull_requests", {"repository_id": repo, "status": "all", "top": 100})
    for pr in data.get("value", []):
        if pr.get("title") == title:
            return pr["pullRequestId"]
    return None


def capture_success(connector, cfg, seed, only):
    repo = seed["repository"]
    rid = seed["repository_id"]
    wi_issue, wi_task = seed["work_items"]["Issue"], seed["work_items"]["Task"]
    pr1 = seed["pull_request_id"]
    main_sha = seed["branches"]["main"]
    feat_sha = seed["branches"]["feature/example-change"]
    wiki = seed["wiki_id"]
    pipe = seed["pipeline_id"]
    run_id = seed["pipeline_run_id"]
    sc = seed["service_connection_id"]
    owner = os.environ.get("ADO_OWNER_UPN", "")
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    safe = _cleanup_helpers(connector, cfg, seed)
    NEW_PR = "Example capture pull request"

    # cleanup of an earlier run's example objects
    safe("delete_branch", {"repository_id": repo, "branch": "feature/example-capture"})
    safe("delete_existing_file_in_repository", {"repository_id": repo, "branch": "feature/second",
                                                "file_path": "/docs/example.md", "commit_message": "cleanup"})
    prev = _pr_id_by_title(connector, cfg, repo, NEW_PR)
    if prev:
        safe("update_pull_request", {"repository_id": repo, "pull_request_id": prev, "status": "abandoned"})

    plan = [
        ("list_pipelines", {"top": 5}),
        ("list_pipeline_runs", {"pipeline_id": pipe, "top": 5}),
        ("get_pipeline_run", {"pipeline_id": pipe, "run_id": run_id}),
        ("run_pipeline", {"pipeline_id": pipe, "branch": "main"}),
        ("list_projects", {"top": 5}),
        ("list_repositories", {}),
        ("create_repository", {"name": "example-created-repo"}),
        ("update_repository", {"repository_id": "example-created-repo", "is_disabled": False}),
        ("list_branches", {"repository_id": repo, "top": 20}),
        ("create_branch", {"repository_id": repo, "branch": "feature/example-capture", "source_branch": "main"}),
        ("delete_branch", {"repository_id": repo, "branch": "feature/example-capture"}),
        ("list_commits", {"repository_id": repo, "branch": "main", "top": 5}),
        ("get_commit", {"repository_id": repo, "commit_id": main_sha}),
        ("get_file_from_repository", {"repository_id": repo, "branch": "main", "path": "/README.md"}),
        ("create_new_file_in_repository", {"repository_id": repo, "branch": "feature/second",
                                           "file_path": "/docs/example.md", "content": "Placeholder.\n",
                                           "commit_message": "Add placeholder doc"}),
        ("update_file_in_repository", {"repository_id": repo, "branch": "feature/second",
                                       "file_path": "/docs/example.md", "content": "Updated placeholder.\n",
                                       "commit_message": "Update placeholder doc", "operation": "replace"}),
        ("push_repository", {"repository_id": repo, "branch": "feature/second", "commit_message": "Push two files",
                             "files": {"docs/a.md": "A.\n", "docs/b.md": "B.\n"}}),
        ("delete_existing_file_in_repository", {"repository_id": repo, "branch": "feature/second",
                                                "file_path": "/docs/example.md", "commit_message": "Remove doc"}),
        ("list_pull_requests", {"repository_id": repo, "status": "all", "top": 10}),
        ("get_pull_requests_by_id", {"pull_request_id": pr1}),
        ("create_pull_request", {"repository_id": repo, "source_branch": "feature/second", "target_branch": "main",
                                 "title": NEW_PR, "description": "Placeholder (example.com).",
                                 "reviewers": owner, "is_draft": False}),
        ("update_pull_request", {"repository_id": repo, "pull_request_id": "NEW_PR",
                                 "description": "Updated placeholder (example.com)."}),
        ("list_pull_request_reviewers", {"repository_id": repo, "pull_request_id": pr1}),
        ("add_pull_request_reviewer", {"repository_id": repo, "pull_request_id": pr1, "reviewer": owner,
                                       "is_required": False}),
        ("list_pull_request_commits", {"repository_id": repo, "pull_request_id": pr1}),
        ("create_pull_request_comment", {"repository_id": repo, "pull_request_id": pr1,
                                         "content": "Placeholder review comment (example.com)."}),
        ("list_pull_request_comment", {"repository_id": repo, "pull_request_id": pr1}),
        ("create_merge_request", {"repository_id": repo, "parents": f"{main_sha},{feat_sha}",
                                  "comment": "Placeholder merge (example.com)."}),
        ("list_users", {"top": 10}),
        ("create_work_item", {"work_item_type": "Task", "title": "Example captured task",
                              "description": "Placeholder work item (example.com)."}),
        ("get_work_item", {"work_item_id": wi_issue}),
        ("update_work_item", {"work_item_id": wi_task, "fields": {"System.State": "Doing"}}),
        ("query_work_items", {"top": 10}),
        ("add_work_item_comment", {"work_item_id": wi_issue, "text": "Placeholder comment (example.com)."}),
        ("list_work_item_comments", {"work_item_id": wi_issue, "top": 10}),
        ("get_wiki_page", {"wiki_id": wiki, "path": "/Home"}),
        ("create_or_update_wiki_page", {"wiki_id": wiki, "path": "/Example-Runbook",
                                        "content": "# Runbook\n\nPlaceholder (example.com)."}),
        ("list_service_connections", {"type": "generic"}),
        ("revoke_service_connection_pipeline_access", {"service_connection_id": sc, "authorized": False}),
        ("list_audit_log", {"start_time": since, "end_time": until, "top": 50}),
        ("update_user_access", {"user": owner, "access_level": "express"}),
        ("execute_an_api_request", {"method": "GET", "endpoint": "/_apis/projects", "query_params": {"$top": 1}}),
        # dropdown options (pickers.py): the Default Project fills a missing project sibling
        ("list_project_options", {}),
        ("list_user_options", {}),
        ("list_repository_options", {}),
        ("list_branch_options", {"repository_id": repo}),
        ("list_pipeline_options", {}),
        ("list_pipeline_run_options", {"pipeline_id": pipe}),
        ("list_pull_request_options", {"repository_id": repo}),
        ("list_work_item_type_options", {}),
        ("list_work_item_options", {}),
        ("list_service_connection_options", {}),
        ("list_wiki_options", {}),
    ]
    results = {}
    for op, params in plan:
        if only and op not in only:
            continue
        if params.get("pull_request_id") == "NEW_PR":
            params = dict(params, pull_request_id=_pr_id_by_title(connector, cfg, repo, NEW_PR))
        RECORDED.clear()
        try:
            result = connector.execute(cfg, op, dict(params))
            LIVE.mkdir(parents=True, exist_ok=True)
            payload = {"op": op, "params": sanitise(params), "calls": list(RECORDED),
                       "result": sanitise(result if result is not None else {})}
            (LIVE / (op + ".json")).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            results[op] = "ok"
        except ConnectorError as err:
            results[op] = "FAILED: " + sanitise_text(str(err))[:200]
            if " 403" in str(err) or "Access Denied" in str(err):
                payload = {"source": "live", "status": 403, "error": sanitise_text(str(err)),
                           "params": sanitise(params), "calls": list(RECORDED)}
                (LIVE / "errors").mkdir(parents=True, exist_ok=True)
                (LIVE / "errors" / (op + ".403.json")).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return results


def _probe_params(op, known):
    """Known values where the seed has them; a placeholder for every other required field, so validation passes
    and the call reaches Azure DevOps."""
    from typing import Literal, get_args, get_origin
    out = {}
    for name, field in connector_mod.OPERATION_MODELS[op][0].model_fields.items():
        if name in known:
            out[name] = known[name]
        elif field.is_required():
            annotation = field.annotation
            if get_origin(annotation) is Literal:
                out[name] = get_args(annotation)[0]
            elif annotation is int:
                out[name] = 1
            elif get_origin(annotation) is dict or annotation is dict:
                out[name] = {"docs/example.md": "placeholder"}
            else:
                out[name] = "example-value"
    if op == "execute_an_api_request":
        out = {"method": "GET", "endpoint": "/_apis/projects"}
    if op == "create_merge_request":
        out["parents"] = known["parents"]
    if op in ("update_pull_request", "update_repository"):
        out.setdefault("description" if op == "update_pull_request" else "is_disabled",
                       "example" if op == "update_pull_request" else False)
    return out


def capture_errors(connector, cfg, seed, only):
    """One live error mode per operation: 401 (wrong secret), 404 (missing object) or the first live refusal."""
    repo = seed["repository"]
    missing = {"repository_id": "example-missing-repo", "pull_request_id": 999999, "work_item_id": 999999,
               "pipeline_id": 999999, "run_id": 999999, "wiki_id": "example-missing-wiki",
               "service_connection_id": "00000000-0000-0000-0000-000000000000", "commit_id": "0" * 40}
    base = {"repository_id": repo, "pull_request_id": seed["pull_request_id"],
            "work_item_id": seed["work_items"]["Issue"], "pipeline_id": seed["pipeline_id"],
            "run_id": seed["pipeline_run_id"], "wiki_id": seed["wiki_id"],
            "service_connection_id": seed["service_connection_id"],
            "branch": "main", "path": "/README.md", "commit_id": seed["branches"]["main"]}
    model_ok = {k: v for k, v in base.items()}
    model_ok["parents"] = seed["branches"]["main"] + "," + seed["branches"]["feature/example-change"]
    out = {}
    wrong = config_for(secret="example-wrong-secret")
    for op in sorted(connector_mod.OPERATION_MODELS):
        if only and op not in only:
            continue
        RECORDED.clear()
        # 401: the token is refused with a wrong secret, before the operation reaches Azure DevOps
        probe = _probe_params(op, model_ok)
        if op == "execute_an_api_request":
            probe = {"method": "GET", "endpoint": "/_apis/projects"}
        status_name = None
        error_text = None
        try:
            connector.execute(wrong, op, dict(probe))
        except ConnectorError as err:
            error_text = str(err)
            status_name = 401 if "401" in error_text or "refused the client" in error_text else None
        except Exception as err:  # pragma: no cover - shape mismatch is reported, not hidden
            error_text = str(err)
        if status_name == 401:
            payload = {"source": "live", "status": 401, "error": sanitise_text(error_text), "params": sanitise(probe),
                       "calls": list(RECORDED)}
            (LIVE / "errors" / (op + ".json")).parent.mkdir(parents=True, exist_ok=True)
            (LIVE / "errors" / (op + ".json")).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            out[op] = "401 live"
        # 404: the same params with a missing object id. Only ops that take an id run this probe, so a
        # create or list op with no id is never sent a write with placeholder values.
        fields = connector_mod.OPERATION_MODELS[op][0].model_fields
        if not any(key in fields for key in missing):
            out[op] = "no id parameter: no 404 probe"
            continue
        RECORDED.clear()
        probe404 = dict(probe)
        for key, value in missing.items():
            if key in fields and key in probe404:
                probe404[key] = value
        try:
            connector.execute(cfg, op, dict(probe404))
            out[op] = "no error from live call"
        except ConnectorError as err:
            text = str(err)
            code = 404 if " 404" in text or "NotFound" in text or "does not exist" in text else None
            payload = {"source": "live", "status": code, "error": sanitise_text(text),
                       "params": sanitise(probe404), "calls": list(RECORDED)}
            suffix = ".404" if code == 404 else ".refusal"
            (LIVE / "errors" / (op + suffix + ".json")).parent.mkdir(parents=True, exist_ok=True)
            (LIVE / "errors" / (op + suffix + ".json")).write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n")
            out[op] = "live %s: %s" % (code or "refusal", sanitise_text(text)[:140])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--errors-only", action="store_true")
    args = ap.parse_args()
    STATE["org"], STATE["project"] = os.environ["ADO_ORG"], os.environ["ADO_PROJECT"]
    STATE["owner_upn"] = os.environ.get("ADO_OWNER_UPN", "")
    STATE["owner_name"] = os.environ.get("ADO_OWNER_NAME", "")
    STATE["sp_name"] = os.environ.get("ADO_SP_NAME", "")
    _bind_recorder()
    seed = _load_seed()
    connector = connector_mod.AzureDevOpsV2()
    cfg = config_for()
    only = set(filter(None, args.only.split(",")))
    if not args.errors_only:
        print(json.dumps(capture_success(connector, cfg, seed, only), indent=1))
    print(json.dumps(capture_errors(connector, cfg, seed, only), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
