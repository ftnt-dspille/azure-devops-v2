"""Writes info.json from typed/models.py. Run after any model change: `python tools/build_info.py`.

The operation list and each parameter come from the input model, so info.json cannot drift from the code
(tests/test_operation_coverage.py checks it). Titles, categories and descriptions live here.
"""
from __future__ import annotations

import json
import sys
import types
import typing
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from typed import OPERATION_MODELS  # noqa: E402

OPS = {
    'list_pipelines': ('List Pipelines', 'investigation', 'Lists the pipelines in a project.'),
    'list_pipeline_runs': ('List Pipeline Runs', 'investigation', 'Lists the recent runs of a pipeline.'),
    'get_pipeline_run': ('Get Pipeline Run', 'investigation', 'Returns one pipeline run with its state and result.'),
    'run_pipeline': ('Run Pipeline', 'remediation', 'Starts a run of a pipeline, optionally on a branch with variables.'),
    'list_projects': ('List Projects', 'investigation', 'Lists the projects in the organization.'),
    'list_repositories': ('List Repositories', 'investigation', 'Lists the Git repositories in a project.'),
    'create_repository': ('Create Repository', 'remediation', 'Creates an empty Git repository in a project.'),
    'update_repository': ('Update Repository', 'containment', 'Renames a repository or disables and re-enables it.'),
    'list_branches': ('List Branches', 'investigation', 'Lists the branches of a repository.'),
    'create_branch': ('Create Branch', 'remediation', 'Creates a branch from an existing branch.'),
    'delete_branch': ('Delete Branch', 'remediation', 'Deletes a branch.'),
    'list_commits': ('List Commits', 'investigation', 'Lists commits, optionally on one branch.'),
    'get_commit': ('Get Commit', 'investigation', 'Returns one commit by SHA.'),
    'get_file_from_repository': ('Get File From Repository', 'investigation', 'Reads a file from a branch.'),
    'create_new_file_in_repository': ('Create File In Repository', 'remediation', 'Commits a new file to a branch.'),
    'update_file_in_repository': ('Update File In Repository', 'remediation', 'Replaces or appends to a file on a branch.'),
    'delete_existing_file_in_repository': ('Delete File In Repository', 'remediation', 'Commits the deletion of a file.'),
    'push_repository': ('Push Files To Repository', 'remediation', 'Commits several text files to a branch in one push. Never deletes.'),
    'list_pull_requests': ('List Pull Requests', 'investigation', 'Lists the pull requests of a repository.'),
    'get_pull_requests_by_id': ('Get Pull Request', 'investigation', 'Returns one pull request by ID.'),
    'create_pull_request': ('Create Pull Request', 'remediation', 'Opens a pull request, optionally with reviewers.'),
    'update_pull_request': ('Update Pull Request', 'remediation', 'Changes a pull request title, description, draft state or status (active or abandoned).'),
    'list_pull_request_reviewers': ('List Pull Request Reviewers', 'investigation', 'Lists reviewers and their votes.'),
    'add_pull_request_reviewer': ('Add Pull Request Reviewer', 'remediation', 'Adds a reviewer to a pull request.'),
    'list_pull_request_commits': ('List Pull Request Commits', 'investigation', 'Lists the commits of a pull request.'),
    'create_pull_request_comment': ('Create Pull Request Comment', 'ticketing', 'Starts a comment thread on a pull request, or replies in a thread.'),
    'list_pull_request_comment': ('List Pull Request Comments', 'investigation', 'Lists the threads of a pull request, or the comments in one thread.'),
    'create_merge_request': ('Create Merge Commit', 'remediation', 'Creates a merge commit of two or more parent commits.'),
    'list_users': ('List Users', 'investigation', 'Lists the users in the organization (Graph).'),
    'create_work_item': ('Create Work Item', 'ticketing', 'Creates a work item (Issue, Task or Epic as the process allows), for example from a FortiSOAR incident.'),
    'get_work_item': ('Get Work Item', 'ticketing', 'Returns one work item with its fields.'),
    'update_work_item': ('Update Work Item', 'ticketing', 'Sets fields on a work item, for example System.State, to sync status.'),
    'query_work_items': ('Query Work Items', 'ticketing', 'Runs a WIQL query and returns the matching work items.'),
    'add_work_item_comment': ('Add Work Item Comment', 'ticketing', 'Adds a comment to a work item.'),
    'list_work_item_comments': ('List Work Item Comments', 'ticketing', 'Lists the comments of a work item.'),
    'get_wiki_page': ('Get Wiki Page', 'investigation', 'Reads a wiki page with its content.'),
    'create_or_update_wiki_page': ('Create Or Update Wiki Page', 'remediation', 'Creates or replaces a wiki page.'),
    'list_service_connections': ('List Service Connections', 'investigation', 'Lists the service connections (endpoints) of a project.'),
    'revoke_service_connection_pipeline_access': ('Revoke Service Connection Pipeline Access', 'containment', 'Stops all pipelines using a service connection (authorized false), without deleting it.'),
    'list_audit_log': ('List Audit Log', 'investigation', 'Lists organization audit entries in a time window (repo, pipeline and permission changes).'),
    'update_user_access': ('Update User Access', 'containment', 'Sets a user access level, for example none to remove access, through the user entitlements API.'),
    'execute_an_api_request': ('Execute API Request', 'generic', 'Calls any Azure DevOps REST endpoint of the organization with the connector credentials.'),
}

# Dropdown option operations (apiOperation targets): hidden from the playbook palette (visible false) and called
# by the UI to fill a select. They are listed here so the generator knows their titles.
OPTION_OPS = {
    'list_project_options': ('Get Project Options (dropdown)', 'Lists the projects of the organization for the Project dropdown.'),
    'list_user_options': ('Get User Options (dropdown)', 'Lists organization users (principal names) for the reviewer and user dropdowns.'),
    'list_repository_options': ('Get Repository Options (dropdown)', 'Lists the repositories of the project (the Project sibling) for the Repository dropdown.'),
    'list_branch_options': ('Get Branch Options (dropdown)', 'Lists the branches of the repository (or of a pipeline repository) for the Branch dropdown.'),
    'list_pipeline_options': ('Get Pipeline Options (dropdown)', 'Lists the pipelines of the project for the Pipeline dropdown.'),
    'list_pipeline_run_options': ('Get Pipeline Run Options (dropdown)', 'Lists the runs of the pipeline (the Pipeline sibling) for the Pipeline Run dropdown.'),
    'list_pull_request_options': ('Get Pull Request Options (dropdown)', 'Lists the pull requests of the repository, or of the project, for the Pull Request dropdown.'),
    'list_work_item_type_options': ('Get Work Item Type Options (dropdown)', 'Lists the work item types of the project for the Work Item Type dropdown.'),
    'list_work_item_options': ('Get Work Item Options (dropdown)', 'Lists open work items of the project for the Work Item dropdown.'),
    'list_service_connection_options': ('Get Service Connection Options (dropdown)', 'Lists the service connections of the project for the Service Connection dropdown.'),
    'list_wiki_options': ('Get Wiki Options (dropdown)', 'Lists the wikis of the project for the Wiki dropdown.'),
}

JSON_TYPES = {dict, list, typing.Any}


FIXTURES = REPO / 'fixtures'


def _blank(value):
    """A response reduced to its shape: strings become "", numbers 0, booleans false, null stays null. A list keeps one
    element shape, merged over every element so a key any element carries is kept. Keys are never invented."""
    if value is None:
        return None
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, str):
        return ''
    if isinstance(value, list):
        if not value:
            return []
        shape = _blank(value[0])
        for item in value[1:]:
            shape = _union(shape, _blank(item))
        return [shape]
    if isinstance(value, dict):
        return {key: _blank(item) for key, item in value.items()}
    return ''


def _union(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        merged = dict(left)
        for key, item in right.items():
            merged[key] = _union(merged[key], item) if key in merged else item
        return merged
    if isinstance(left, list) and isinstance(right, list) and left and right:
        return [_union(left[0], right[0])]
    return left if left not in (None, [], {}) else right


def output_schema(operation):
    """The output_schema of an operation: the blanked shape of its recorded success result (the value the connector
    returns to the playbook). The live capture is authoritative; the synthetic mock is used only where the live
    success path is not reachable on the lab (see fixtures/registry.py)."""
    fixture = FIXTURES / 'live' / (operation + '.json')
    if not fixture.exists():
        fixture = FIXTURES / 'synthetic' / (operation + '.json')
    if not fixture.exists():
        raise SystemExit('no success fixture for %s: cannot build its output_schema' % operation)
    return _blank(json.loads(fixture.read_text())['result'])


def _ptype(annotation):
    origin = typing.get_origin(annotation)
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    if origin is typing.Literal:
        return 'select', list(typing.get_args(annotation))
    if origin in (typing.Union, types.UnionType):
        return _ptype(args[0]) if args else ('text', None)
    if origin is dict or origin is list or annotation in JSON_TYPES or annotation is typing.Any:
        return 'textarea', None
    if annotation is bool:
        return 'checkbox', None
    if annotation is int:
        return 'integer', None
    return 'text', None


def _param(name, field, annotation):
    ptype, options = _ptype(annotation)
    picker = (field.json_schema_extra or {}) if isinstance(field.json_schema_extra, dict) else {}
    description = field.description or name.replace('_', ' ').capitalize()
    if picker.get('apiOperation'):
        # a dropdown: the options come from the hidden option operation (see OPTION_OPS)
        ptype, options = picker.get('picker', 'select'), None
    entry = {
        'title': name.replace('_', ' ').title(),
        'name': name,
        'type': ptype,
        'description': description,
        'tooltip': description,
        'required': field.is_required(),
        'editable': True,
        'visible': True,
    }
    if options is not None:
        entry['options'] = options
    if picker.get('apiOperation'):
        entry['apiOperation'] = picker['apiOperation']
        if picker.get('apiOnchange'):
            entry['apiOnchange'] = True
    if not field.is_required() and field.default not in (None, ...):
        entry['value'] = field.default
    return entry


def build() -> dict:
    operations = []
    for name, (model_in, _model_out) in OPERATION_MODELS.items():
        if name in OPTION_OPS:
            title, description = OPTION_OPS[name]
            category, visible = 'investigation', False
        else:
            title, category, description = OPS[name]
            visible = True
        params = []
        for field_name, field in model_in.model_fields.items():
            params.append(_param(field_name, field, field.annotation))
        operations.append({
            'operation': name,
            'title': title,
            'description': description,
            'category': category,
            'annotation': name,
            'output_schema': output_schema(name),
            'enabled': True,
            'parameters': params,
        })
        if not visible:
            operations[-1]['visible'] = False
    operations.sort(key=lambda o: o['operation'])
    return {'operations': operations}


def main() -> int:
    info_path = REPO / 'info.json'
    info = json.loads(info_path.read_text())
    info['operations'] = build()['operations']
    info_path.write_text(json.dumps(info, indent=2) + '\n')
    print('wrote %d operations to %s' % (len(info['operations']), info_path))
    return 0


if __name__ == '__main__':
    sys.exit(main())
