# Release notes

## 3.1.2

- Optional base-URL override fields (leave empty for the real service; set to a mock server for demos and tests). With the fields empty nothing changes.

## 3.1.1

Sample playbooks now cover every operation: 35 per-operation playbooks were added beside the existing use-case playbooks. Each one takes its operation's parameters as typed inputs, makes one connector call and returns a summary. The sample collection is renamed to "Sample - Azure DevOps v2 - 3.1.1".

Every operation now declares an `output_schema` in info.json: the shape of its recorded success result, with the values blanked (strings empty, numbers 0, booleans false). tools/build_info.py derives it from the success fixtures, so the playbook builder shows each operation's output fields. No connector runtime code changed.

Verification: offline tests and compile/validate. The new playbooks have not been run against a live box.

## 3.1.0

Dropdowns for existing objects. Every parameter that names an existing object the connector can look up is a
dropdown (a FortiSOAR select, or a multiselect for reviewers), filled by a hidden option operation, so a user picks
a project, repository, branch, pipeline, pipeline run, pull request, work item, work item type, service connection,
wiki or user instead of typing an ID. Typed text and Jinja expressions still work (the parameters stay editable).

- Eleven option operations (`list_project_options`, `list_user_options`, `list_repository_options`,
  `list_branch_options`, `list_pipeline_options`, `list_pipeline_run_options`, `list_pull_request_options`,
  `list_work_item_type_options`, `list_work_item_options`, `list_service_connection_options`, `list_wiki_options`).
  They return plain lists of `Display [value]` strings, hidden from the playbook palette.
- Cascading: repository follows project; branch follows repository (run pipeline follows the pipeline's YAML
  repository); pipeline run follows pipeline; pull request follows repository (or the project); the others follow
  project. A parent that is not set returns an empty list, not an error.
- Picker values are stripped to the value before an operation runs (`connector.execute`), so `Display [value]`,
  a bare value and a Jinja expression all work.
- `create_pull_request.reviewers` is a multiselect; a comma-separated text value still works.
- info.json is generated from the models; picker fields carry `apiOperation` (and `apiOnchange` where they
  cascade) and the option operations carry `visible: false`.

Live status: the option operations' recordings (success and 401 mocks) are pending a lab capture, so this release
has not yet passed the coverage gate or a box run.

## 3.0.0

Next major version of the Azure DevOps connector (stock 2.0.0), built to the v2 quality bar: pydantic input and
output models for every operation, live-captured and sanitised mocks with error mocks, an `execute an API
request` operation, offline tests with a coverage gate, a live run on a FortiSOAR box that exercises every
operation, and use-case playbooks run live on every branch.

### Breaking changes

- Authentication: the recommended mode is now an Entra ID service principal (client credentials, resource
  499b84ac-1321-427f-aa17-267ca6975798). The delegated (OAuth authorization code) mode of 2.0.0 is removed; a
  configuration that used it must be recreated with the service principal or a personal access token.
- `push_repository` takes `files` (a JSON object of path to content) instead of a local `clone_path`, so a playbook
  never reads from the FortiSOAR server's filesystem. The push never deletes files that are not listed.
- `update_pull_request` no longer completes a pull request (completing needs the merge commit); it sets title,
  description, draft state or status (active or abandoned).
- `update_repository` addresses the repository by ID and always sends its name.

### New operations

- Work items: `create_work_item`, `get_work_item`, `update_work_item`, `query_work_items`,
  `add_work_item_comment`, `list_work_item_comments`.
- Wiki: `get_wiki_page`, `create_or_update_wiki_page` (replaces an existing page only at the version it read).
- Service connections: `list_service_connections`, `revoke_service_connection_pipeline_access`.
- Access and audit: `list_audit_log`, `update_user_access`.

### Fixes carried from 2.0.0

- A reviewer name that matches several identities is refused instead of being guessed.
- Binary files are no longer read in text mode.
- Entra ID refusals no longer carry the trace and correlation IDs in the error text.
- Graph, identity and audit calls use the preview API versions they require.
- A 429 response is retried honouring Retry-After, then reported with the wait.

### Playbooks

- ADO Incident To Work Item, ADO PR Review Gate, ADO Revoke Service Access (sample collection, cloned on use).
