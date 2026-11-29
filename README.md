# Azure DevOps v2 (FortiSOAR connector)

Azure DevOps connector for FortiSOAR, version 3.1.0. It manages repositories, branches, files, pull requests,
merges, pipelines and runs, work items, wiki pages, service connection pipeline access and user access in an Azure
DevOps organization, and reads the organization audit log. It also offers a generic `execute_an_api_request`
operation for any Azure DevOps REST endpoint of the organization. See `release_notes.md` for what changed from the
2.0.0 connector.

Authentication: a Microsoft Entra ID service principal with client credentials (recommended), or a personal access
token (a customer option).

## Operations

42 operations, each with input and output models in `typed/models.py`, and 11 hidden dropdown option operations
(`list_*_options`, in `pickers.py`). Parameters are generated into `info.json` from those models (`make build-info`).

Dropdowns: every parameter that names an existing object (project, repository, branch, pipeline, pipeline run, pull
request, work item, work item type, service connection, wiki, user, reviewers) is a select (reviewers a multiselect)
whose options come from an option operation. Cascading pickers re-read their parents: repository by project, branch
by repository (or by a pipeline's YAML repository for run pipeline), pipeline run by pipeline, pull request by
repository (or the whole project). A parent that is not set gives an empty list, not an error. The dropdown still
accepts typed text and a Jinja expression. Option values are `Display [value]` strings; `connector.execute` strips
the `[value]` before an operation runs, so a playbook may pass the label or the bare value. Free text (titles,
descriptions, WIQL, file content, commit IDs, the comma-separated parents of a merge) stays text.

Operations that need an org-level permission (audit log, user access) are documented in the live test notes below.

## Playbooks

`playbooks/playbooks.yaml` (source) and `playbooks/playbooks.json` (compiled, box-specific configuration pinned to
the default). Three use cases, each with a branch per outcome:

- ADO Incident To Work Item: create an Issue from an incident, comment, read it back.
- ADO PR Review Gate: reviewers of a pull request, then awaiting_review or approved.
- ADO Revoke Service Access: stop pipelines using a service connection, or not_found.

## Setting up a test environment

Placeholders in angle brackets. Do not commit real names, IDs or secrets. The commands use the az CLI and the
Azure DevOps REST API, and the lab identity is a service principal.

1. Organization and project: create an Azure DevOps organization linked to a tenant, and a project for tests
   (`<project>`). Use the Basic process (it has Issue and Task work item types).

2. Service principal: register an app in Entra ID (single tenant), add a client secret, and note the client ID,
   tenant ID and secret value. Add the app to the organization as a service principal with Basic access. The
   organization's user entitlements UI does this; through the REST API the service principal is created with
   `POST https://vssps.dev.azure.com/<organization>/_apis/graph/serviceprincipals` (originId = the object ID of the
   enterprise application), then entitled with
   `POST https://vsaex.dev.azure.com/<organization>/_apis/serviceprincipalentitlements?api-version=7.1-preview.1`
   and the body `{"accessLevel": {"accountLicenseType": "express"}, "serviceprincipal": {"subjectKind":
   "servicePrincipal", "principalName": "<object ID>", "origin": "aad", "originId": "<object ID>"}}`.

3. Project permissions (least needed for the live tests): add the service principal to the project's
   Contributors group. Creating a repository also needs the Git "Create repository" permission (bit 256 of the Git
   Repositories security namespace) granted to the service principal at project scope; the live tests create a lab
   repository. A service connection's pipeline authorization needs the Administrator role on that one connection
   (`PUT .../_apis/securityroles/scopes/distributedtask.serviceendpointrole/roleassignments/resources/<project-id>_<endpoint-id>`).

4. Organization-level permissions are not granted by the tests. The audit log needs "View audit log" and user access
   changes need the "Users" permission; without them the live tests record the 403 and the success path is not
   live-tested.

5. Seed placeholder data (`example.com` names only):

```bash
make seed ADO_ORG=<organization> ADO_PROJECT=<project>
```

This writes `scratch/seed.json` (gitignored): a Git repository with branches and a pull request, an Issue and a Task
with comments, a YAML pipeline (its run uses a Microsoft-hosted agent), a project wiki and a generic service
connection with placeholder credentials.

6. Environment for the capture (never printed or written): `AZDO_TENANT_ID`, `AZDO_CLIENT_ID`,
`AZDO_CLIENT_SECRET`, `ADO_ORG`, `ADO_PROJECT`, `ADO_OWNER_UPN` (an existing member, used as reviewer and for the
user-access check), `ADO_OWNER_NAME` (its display name) and `ADO_SP_NAME` (the service principal's display name).
`make capture` re-records `fixtures/live/`. Recorded bodies are sanitised: organization and project names become
`<organization>` and `<project>`, GUIDs and SHAs become stable UUID5 values, e-mail addresses and dates become
placeholders.

## Tests

```bash
make test          # offline, no Azure DevOps call: every operation is replayed from its live recording
```

`tests/fake_ado.py` replays the recorded REST exchanges of one operation in process. A call the recording does not
contain fails the test. `tests/test_operation_coverage.py` is the gate: every operation has models, a success mock
(live, or synthetic and listed in `fixtures/registry.py`), a 401 mock, and info.json matches the models.

## Live run

```bash
make live INSTANCE=<pyfsr-alias>      # ops, then the playbook branches (live.yaml)
```

`live.yaml` runs every operation on the box and each playbook branch. `ADO_RUN_TAG` (set per run by `make live`)
keeps created objects apart between runs. The run writes `docs/live-record.json` (no box names, timestamps or
secrets).

Not live-tested, with reasons (also in `live.yaml`):

- `list_audit_log` success and `update_user_access` success: the lab identity lacks the org-level permissions (live
  403 captured; the success shape is synthetic).
- HTTP 401 on every operation: a 401 needs a second configuration with a wrong secret. The live 401 recordings cover
  each operation offline.
- HTTP 429: throttling cannot be provoked on demand (synthetic body).
- Dropdown options: the success and 401 mocks for each `list_*_options` operation need a live capture
  (`make capture`, lab credentials in the environment), and are not in `fixtures/live` yet for 3.1.0.
- Disabling a repository through the API: Azure DevOps refuses it for this repository type. The live run enables.
- PR review gate, approved branch: the lab identity cannot cast an approving vote on a pull request it did not
  author.

## Layout

- `connections.py`: the REST client (service principal or PAT, host guard, 429 retry).
- `operations.py`: the operations, with the 2.0.0 fixes and the v2 additions.
- `typed/models.py`, `typed/__init__.py`: models and the operation map.
- `connector.py`: input cleaning (empty fields, JSON text fields) and dispatch.
- `tools/`: `seed_ado.py`, `capture_ado.py`, `build_info.py`, `ado_rest.py` (setup helper).
- `fixtures/live/`, `fixtures/synthetic/`, `fixtures/registry.py`: recordings and what is not live.
- `tests/`: offline tests and the coverage gate.
