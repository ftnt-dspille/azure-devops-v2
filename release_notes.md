# Release notes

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
