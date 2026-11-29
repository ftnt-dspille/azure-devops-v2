"""Seed the live test project with placeholder data (example.com, example-* names). Idempotent.

Usage:  python tools/seed_ado.py --org <organization> --project <project> [--reviewer <upn>]

Creates, in the project: a Git repo `sample-app` (main, two feature branches, a pull request with a
reviewer), an Issue and a Task with comments, a YAML pipeline over the repo (run may be refused on new
organisations with no free parallel job; the capture records that), a project wiki with a home page, and a
generic service connection with no secret. The result is written to scratch/seed.json (gitignored) with the
ids the live run needs. Nothing here is a real customer name, host or credential.
Auth: AZDO_TOKEN, or AZDO_TENANT_ID / AZDO_CLIENT_ID / AZDO_CLIENT_SECRET (see tools/ado_rest.py).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ado_rest import Ado  # noqa: E402

ZERO = "0" * 40
REPO = "sample-app"
PIPELINE_YAML = """trigger:
  branches:
    include: [main]
pool:
  vmImage: ubuntu-latest
steps:
  - script: echo "example pipeline step"
    displayName: Example step
"""
FILES_MAIN = {
    "README.md": "# sample-app\n\nPlaceholder repository for connector tests (example.com).\n",
    "src/app.py": "def greet(name):\n    return 'hello ' + name\n",
    "azure-pipelines.yml": PIPELINE_YAML,
}


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def push(ado: Ado, repo_id: str, branch: str, old: str, comment: str, changes: list) -> str:
    body = {"refUpdates": [{"name": "refs/heads/" + branch, "oldObjectId": old}],
            "commits": [{"comment": comment, "changes": changes}]}
    _, res = ado.call("POST", ado.proj_url("git/repositories/%s/pushes?api-version=7.1" % repo_id), body)
    return res["commits"][0]["commitId"]


def ref_of(ado: Ado, repo_id: str, branch: str) -> str:
    _, res = ado.call("GET", ado.proj_url("git/repositories/%s/refs?filter=heads/%s&api-version=7.1"
                                          % (repo_id, branch)))
    for item in res.get("value", []):
        if item["name"] == "refs/heads/" + branch:
            return item["objectId"]
    return ""


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--org", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--reviewer", default="", help="UPN of an existing org member to add as PR reviewer")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "scratch" / "seed.json"))
    args = p.parse_args()
    ado = Ado(args.org, args.project)
    out = {"organization": args.org, "project": args.project}

    _, proj = ado.call("GET", "https://dev.azure.com/%s/_apis/projects/%s?api-version=7.1" % (args.org, args.project))
    project_id = proj["id"]
    out["project_id"] = project_id

    # Repo, main, feature branches
    _, repos = ado.call("GET", ado.proj_url("git/repositories?api-version=7.1"))
    repo = next((r for r in repos["value"] if r["name"] == REPO), None)
    if repo is None:
        _, repo = ado.call("POST", ado.proj_url("git/repositories?api-version=7.1"), {"name": REPO})
    repo_id = repo["id"]
    out["repository"] = REPO
    out["repository_id"] = repo_id
    main_sha = ref_of(ado, repo_id, "main")
    if not main_sha:
        main_sha = push(ado, repo_id, "main", ZERO, "Initial placeholder commit",
                        [{"changeType": "add", "item": {"path": "/" + k},
                          "newContent": {"content": v, "contentType": "rawtext"}} for k, v in FILES_MAIN.items()])
    feature_sha = ref_of(ado, repo_id, "feature/example-change")
    if not feature_sha:
        ado.call("POST", ado.proj_url("git/repositories/%s/refs?api-version=7.1" % repo_id),
                 [{"name": "refs/heads/feature/example-change", "oldObjectId": ZERO, "newObjectId": main_sha}])
        feature_sha = push(ado, repo_id, "feature/example-change", main_sha, "Example change to greet",
                           [{"changeType": "edit", "item": {"path": "/src/app.py"},
                             "newContent": {"content": "def greet(name):\n    return 'hi ' + name\n",
                                            "contentType": "rawtext"}}])
    if not ref_of(ado, repo_id, "feature/second"):
        ado.call("POST", ado.proj_url("git/repositories/%s/refs?api-version=7.1" % repo_id),
                 [{"name": "refs/heads/feature/second", "oldObjectId": ZERO, "newObjectId": main_sha}])
    out["branches"] = {"main": main_sha, "feature/example-change": feature_sha, "feature/second": main_sha}

    # Pull request (feature/example-change -> main)
    _, prs = ado.call("GET", ado.proj_url("git/repositories/%s/pullrequests?searchCriteria.status=all&"
                                          "api-version=7.1" % repo_id))
    pr = next((x for x in prs["value"] if x["title"] == "Example change to greet"), None)
    if pr is None:
        body = {"title": "Example change to greet", "description": "Placeholder pull request (example.com).",
                "sourceRefName": "refs/heads/feature/example-change", "targetRefName": "refs/heads/main"}
        _, pr = ado.call("POST", ado.proj_url("git/repositories/%s/pullrequests?api-version=7.1" % repo_id), body)
    out["pull_request_id"] = pr["pullRequestId"]
    if args.reviewer:
        _, ids = ado.call("GET", "https://vssps.dev.azure.com/%s/_apis/identities?searchFilter=General&"
                          "filterValue=%s&api-version=7.1" % (args.org, args.reviewer))
        if ids.get("value"):
            reviewer = ids["value"][0]["id"]
            ado.call("PUT", ado.proj_url("git/repositories/%s/pullrequests/%s/reviewers/%s?api-version=7.1"
                                         % (repo_id, pr["pullRequestId"], reviewer)),
                     {"id": reviewer, "isRequired": False, "vote": 0}, ok=(200, 201))

    # Work items: Issue and Task (Basic process has no Bug type), with comments
    wiql = {"query": "select [System.Id] from WorkItems where [System.TeamProject] = @project "
                     "order by [System.Id]"}
    _, found = ado.call("POST", ado.proj_url("wit/wiql?api-version=7.1"), wiql)
    titles = {}
    existing = [w["id"] for w in found.get("workItems", [])]
    if existing:
        _, items = ado.call("GET", ado.proj_url("wit/workitems?ids=%s&fields=System.Title,System.WorkItemType"
                                                "&api-version=7.1" % ",".join(str(i) for i in existing[:200])))
        titles = {w["fields"]["System.Title"]: w["id"] for w in items["value"]}
    work = {}
    for kind, title in [("Issue", "Example incident follow-up"), ("Task", "Example task")]:
        if title in titles:
            work[kind] = titles[title]
            continue
        ops = [{"op": "add", "path": "/fields/System.Title", "value": title},
               {"op": "add", "path": "/fields/System.Description",
                "value": "Placeholder work item (example.com)."}]
        _, wi = ado.call("POST", ado.proj_url("wit/workitems/$%s?api-version=7.1" % kind),
                         ops, ok=(200, 201), content_type="application/json-patch+json")
        work[kind] = wi["id"]
        ado.call("POST", ado.proj_url("wit/workItems/%s/comments?api-version=7.1-preview.4" % wi["id"]),
                 {"text": "Placeholder comment one (example.com)."}, ok=(200, 201))
    out["work_items"] = work

    # YAML pipeline over the repo
    _, pls = ado.call("GET", ado.proj_url("pipelines?api-version=7.1"))
    pipe = next((x for x in pls["value"] if x["name"] == "sample-app-ci"), None)
    if pipe is None:
        body = {"name": "sample-app-ci", "folder": "\\",
                "configuration": {"type": "yaml", "path": "/azure-pipelines.yml",
                                  "repository": {"id": repo_id, "type": "azureReposGit", "name": REPO}}}
        _, pipe = ado.call("POST", ado.proj_url("pipelines?api-version=7.1"), body)
    out["pipeline_id"] = pipe["id"]

    # Project wiki with a home page
    _, wikis = ado.call("GET", ado.proj_url("wiki/wikis?api-version=7.1"))
    wiki = next((w for w in wikis["value"] if w["type"] == "projectWiki"), None)
    if wiki is None:
        _, wiki = ado.call("POST", ado.proj_url("wiki/wikis?api-version=7.1"),
                           {"name": "sample-wiki", "type": "projectWiki", "projectId": project_id})
    try:
        ado.call("PUT", ado.proj_url("wiki/wikis/%s/pages?path=/Home&api-version=7.1" % wiki["id"]),
                 {"content": "# Home\n\nPlaceholder wiki page (example.com)."}, ok=(200, 201))
    except RuntimeError as err:
        if "already exists" not in str(err):
            raise
    out["wiki_id"] = wiki["id"]

    # Generic service connection, placeholder credentials only, example.com
    _, eps = ado.call("GET", ado.proj_url("serviceendpoint/endpoints?api-version=7.1-preview.4"))
    ep = next((e for e in eps.get("value", []) if e.get("name") == "example-generic-connection"), None)
    if ep is None:
        body = {"name": "example-generic-connection", "type": "generic", "url": "https://example.com",
                "authorization": {"scheme": "UsernamePassword", "parameters": {"username": "example-user", "password": "example-placeholder"}}, "isShared": False,
                "serviceEndpointProjectReferences": [{"projectReference": {"id": project_id},
                                                      "name": "example-generic-connection"}]}
        _, ep = ado.call("POST", ado.proj_url("serviceendpoint/endpoints?api-version=7.1-preview.4"), body)
    out["service_connection_id"] = ep["id"]

    # Pipeline run (may be refused when the org has no free parallel job)
    try:
        _, run = ado.call("POST", ado.proj_url("pipelines/%s/runs?api-version=7.1" % pipe["id"]), {})
        out["pipeline_run_id"] = run["id"]
    except RuntimeError as err:
        out["pipeline_run_error"] = str(err)[:300]

    # flat keys for the live harness (live.yaml reads ${seed:key})
    out.update({
        "repository_name": REPO,
        "work_item_issue": work["Issue"],
        "work_item_task": work["Task"],
        "main_sha": main_sha,
        "feature_sha": feature_sha,
        "wiki_name_or_id": out["wiki_id"],
    })
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print("seed written to", args.out, "keys:", sorted(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
