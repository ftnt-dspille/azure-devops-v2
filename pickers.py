"""Dropdown option providers (FortiSOAR apiOperation) for azure-devops-v2.

Each option operation is hidden in info.json (visible false) and returns a plain list of strings. A string is
"Display [value]" when the display name differs from the value the actions take, or the bare value when it does
not (a branch is listed as main). Cascading pickers read their parent parameters (project, repository_id,
pipeline_id) from the sibling values the UI passes with apiOnchange. A parent that is not set returns an empty
list, never an error. connector.execute strips the "[value]" suffix from every picker-bound parameter before the
operation runs, so a playbook can pass the label, the bare value, or a Jinja expression.
"""
from __future__ import annotations

import json
import re

from connectors.core.connector import ConnectorError

from .connections import AzureDevOpsClient, seg

VSSPS = 'https://vssps.dev.azure.com/'
PREVIEW_IDENTITY = '7.1-preview.1'
PICK_LIMIT = 100
WIQL_OPEN_ITEMS = ("select [System.Id] from WorkItems where [System.TeamProject] = @project "
                   "order by [System.ChangedDate] desc")
_LABEL = re.compile(r'^(?P<display>.*\S)\s*\[(?P<value>[^\[\]]+)\]$')

#: parameters whose value a picker fills; every one may carry a "[value]" suffix
PICKER_KEYS = ('project', 'repository_id', 'branch', 'source_branch', 'target_branch', 'pipeline_id', 'run_id',
               'pull_request_id', 'work_item_type', 'work_item_id', 'service_connection_id', 'wiki_id', 'user',
               'reviewer', 'reviewers')


def label(display, value) -> str:
    """The option string for one object: 'Display [value]', or the value alone when the two are the same."""
    text = str(value)
    shown = str(display or '').strip()
    if not shown or shown == text:
        return text
    return '%s [%s]' % (shown, text)


def unpick(value):
    """The value a picker option stands for: 'Display [value]' gives value; a bare value, a list, or a Jinja
    expression is returned unchanged (apart from a list, whose items are unpicked one by one)."""
    if isinstance(value, list):
        return [unpick(item) for item in value]
    if isinstance(value, str):
        match = _LABEL.match(value.strip())
        return match.group('value').strip() if match else value
    return value


def unpick_params(params: dict) -> dict:
    return {key: (unpick(value) if key in PICKER_KEYS else value) for key, value in (params or {}).items()}


def _items(data) -> list:
    return data.get('value', []) if isinstance(data, dict) else []


def _client(config) -> AzureDevOpsClient:
    return AzureDevOpsClient(config)


def _text(value) -> str:
    """A parent value as text. '' when it is unset or an unrendered Jinja expression, so the parent counts as
    missing (the option list is empty) instead of a path built from template text."""
    text = str(unpick(value if value is not None else '')).strip()
    return '' if ('{{' in text or '{%' in text) else text


def _project(config, params) -> str:
    """The project named by the sibling value, else the connector's Default Project; '' when neither is set."""
    return _text((params or {}).get('project') or (config or {}).get('project') or '')


def _numeric(value) -> str:
    """A numeric parent ID as text; anything else (empty, or a Jinja expression not yet rendered) is ''."""
    text = str(unpick(value if value is not None else '')).strip()
    return text if text.isdigit() else ''


# ---------------------------------------------------------------- organization level
def list_project_options(config, params):
    client = _client(config)
    data = client.request('GET', '/_apis/projects', params={'$top': PICK_LIMIT, 'stateFilter': 'wellFormed'})
    return [label(p.get('name'), p.get('name')) for p in _items(data) if p.get('name')]


def list_user_options(config, params):
    """Organization users (Graph), value = principal name (a reviewer or user action resolves it)."""
    client = _client(config)
    data = client.request('GET', '/_apis/graph/users', params={'$top': PICK_LIMIT, 'api-version': PREVIEW_IDENTITY},
                          base=VSSPS + client.organization)
    options = []
    for user in _items(data):
        value = user.get('principalName') or user.get('mailAddress')
        if value:
            options.append(label(user.get('displayName'), value))
    return options


# ---------------------------------------------------------------- project scope
def list_repository_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/git/repositories' % seg(project, 'Project'))
    return [label(r.get('name'), r.get('id')) for r in _items(data) if r.get('id')]


def list_branch_options(config, params):
    """Branches of the repository. A pipeline (run_pipeline has no repository) names its YAML repository."""
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    repo = _text((params or {}).get('repository_id'))
    if not repo:
        pipeline = _numeric((params or {}).get('pipeline_id'))
        if not pipeline:
            return []
        found = client.request('GET', '/%s/_apis/pipelines/%s' % (seg(project, 'Project'), pipeline)) or {}
        repo = str(((found.get('configuration') or {}).get('repository') or {}).get('id') or '')
        if not repo:
            return []
    data = client.request('GET', '/%s/_apis/git/repositories/%s/refs' % (seg(project, 'Project'),
                                                                        seg(repo, 'Repository')),
                          params={'filter': 'heads/', '$top': PICK_LIMIT})
    names = []
    for ref in _items(data):
        name = str(ref.get('name') or '')
        if name.startswith('refs/heads/'):
            names.append(name[len('refs/heads/'):])
    return names


def list_pipeline_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/pipelines' % seg(project, 'Project'), params={'$top': PICK_LIMIT})
    return [label(p.get('name'), p.get('id')) for p in _items(data) if p.get('id') is not None]


def list_pipeline_run_options(config, params):
    project = _project(config, params)
    pipeline = _numeric((params or {}).get('pipeline_id'))
    if not project or not pipeline:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/pipelines/%s/runs' % (seg(project, 'Project'), pipeline),
                          params={'$top': PICK_LIMIT})
    return [label(r.get('name') or r.get('id'), r.get('id')) for r in _items(data) if r.get('id') is not None]


def list_pull_request_options(config, params):
    """Pull requests of the repository when one is set, else of the whole project."""
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    repo = _text((params or {}).get('repository_id'))
    path = '/%s/_apis/git/' % seg(project, 'Project')
    path += ('repositories/%s/pullrequests' % seg(repo, 'Repository')) if repo else 'pullrequests'
    data = client.request('GET', path, params={'searchCriteria.status': 'all', '$top': PICK_LIMIT})
    return [label(pr.get('title'), pr.get('pullRequestId')) for pr in _items(data)
            if pr.get('pullRequestId') is not None]


def list_work_item_type_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/wit/workitemtypes' % seg(project, 'Project'))
    return [label(t.get('name'), t.get('name')) for t in _items(data) if t.get('name')]


def list_work_item_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    found = client.request('POST', '/%s/_apis/wit/wiql' % seg(project, 'Project'), params={'$top': PICK_LIMIT},
                           body=json.dumps({'query': WIQL_OPEN_ITEMS})) or {}
    ids = [str(w['id']) for w in found.get('workItems', []) if w.get('id') is not None][:PICK_LIMIT]
    if not ids:
        return []
    items = client.request('GET', '/%s/_apis/wit/workitems' % seg(project, 'Project'),
                           params={'ids': ','.join(ids), 'fields': 'System.Title'}) or {}
    return [label((w.get('fields') or {}).get('System.Title'), w.get('id')) for w in _items(items)
            if w.get('id') is not None]


def list_service_connection_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/serviceendpoint/endpoints' % seg(project, 'Project'))
    return [label(e.get('name'), e.get('id')) for e in _items(data) if e.get('id')]


def list_wiki_options(config, params):
    project = _project(config, params)
    if not project:
        return []
    client = _client(config)
    data = client.request('GET', '/%s/_apis/wiki/wikis' % seg(project, 'Project'))
    return [label(w.get('name'), w.get('id')) for w in _items(data) if w.get('id')]


PICKER_OPERATIONS = {
    'list_project_options': list_project_options,
    'list_user_options': list_user_options,
    'list_repository_options': list_repository_options,
    'list_branch_options': list_branch_options,
    'list_pipeline_options': list_pipeline_options,
    'list_pipeline_run_options': list_pipeline_run_options,
    'list_pull_request_options': list_pull_request_options,
    'list_work_item_type_options': list_work_item_type_options,
    'list_work_item_options': list_work_item_options,
    'list_service_connection_options': list_service_connection_options,
    'list_wiki_options': list_wiki_options,
}
