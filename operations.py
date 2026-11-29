"""Azure DevOps v2 operations. Each takes the connector config and the validated parameter dict.

Every call goes through connections.AzureDevOpsClient (Entra service principal or PAT). Paths are built from
validated segments, never from raw input, and the only hosts touched are the Azure DevOps ones.
"""

from __future__ import annotations

import json
import re
from typing import Any

from connectors.core.connector import ConnectorError, get_logger

from .connections import ZERO_OBJECT_ID, AzureDevOpsClient, check_guid, seg
from .pickers import PICKER_OPERATIONS

logger = get_logger('azure-devops-v2')

VSSPS = 'https://vssps.dev.azure.com/'
VSAEX = 'https://vsaex.dev.azure.com/'
AUDIT = 'https://auditservice.dev.azure.com/'
PATCH_TYPE = 'application/json-patch+json'
PR_STATUS = {'all': 'all', 'active': 'active', 'abandoned': 'abandoned', 'completed': 'completed',
             'notSet': 'notSet'}
_SHA = re.compile(r'^[0-9a-f]{40}$')
PREVIEW_IDENTITY = '7.1-preview.1'
PREVIEW_AUDIT = '7.1-preview.1'
PREVIEW_ENTITLEMENT = '7.1-preview.3'


def _client(config: dict) -> AzureDevOpsClient:
    return AzureDevOpsClient(config)


def _project(config: dict, params: dict) -> str:
    project = (params.get('project') or (config or {}).get('project') or '').strip()
    if not project:
        raise ConnectorError('Project is required (set it on the operation or the Default Project on the connector)')
    return seg(project, 'Project')


def _branch(name: str) -> str:
    name = str(name or '').strip()
    if not name:
        raise ConnectorError('Branch is required')
    return name[len('refs/heads/'):] if name.startswith('refs/heads/') else name


def _drop_empty(data: dict) -> dict:
    return {k: v for k, v in data.items() if v is not None and v != ''}


def _project_id(client: AzureDevOpsClient, project: str) -> str:
    return client.request('GET', '/_apis/projects/%s' % project)['id']


def _ref_sha(client: AzureDevOpsClient, project: str, repo: str, branch: str) -> str:
    refs = client.request('GET', '/%s/_apis/git/repositories/%s/refs' % (project, seg(repo, 'Repository')),
                          params={'filter': 'heads/' + _branch(branch)})
    for item in (refs or {}).get('value', []):
        if item.get('name') == 'refs/heads/' + _branch(branch):
            return item['objectId']
    raise ConnectorError('Branch not found: %s' % _branch(branch))


def _push(client, project, repo, branch, old, commit_message, changes) -> dict:
    body = {'refUpdates': [{'name': 'refs/heads/' + _branch(branch), 'oldObjectId': old}],
            'commits': [{'comment': commit_message, 'changes': changes}]}
    return client.request('POST', '/%s/_apis/git/repositories/%s/pushes' % (project, seg(repo, 'Repository')),
                          body=json.dumps(body))


def _identity_id(client: AzureDevOpsClient, query: str) -> str:
    """A reviewer or user to an identity ID. A GUID is used as is; a name is searched in Azure DevOps identities."""
    query = str(query or '').strip()
    if not query:
        raise ConnectorError('Reviewer is required')
    if re.match(r'^[0-9a-fA-F-]{36}$', query):
        return query
    base = VSSPS + client.organization
    found = client.request('GET', '/_apis/identities', params={'searchFilter': 'General', 'filterValue': query,
                                                               'api-version': PREVIEW_IDENTITY},
                           base=base) or {}
    values = found.get('value') or []
    exact = [v for v in values if (v.get('providerDisplayName') == query or v.get('customDisplayName') == query
                                   or v.get('properties', {}).get('Mail', {}).get('$value') == query)]
    chosen = exact or values
    if len(chosen) != 1:
        raise ConnectorError('Reviewer %r matched %d identities; use the identity ID or a unique UPN' %
                             (query, len(chosen)))
    return chosen[0]['id']


# ---------------------------------------------------------------- pipelines
def list_pipelines(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/pipelines' % project, params={'$top': params.get('top', 100)})


def list_pipeline_runs(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/pipelines/%d/runs' % (project, params['pipeline_id']),
                          params={'$top': params.get('top', 100)})


def get_pipeline_run(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/pipelines/%d/runs/%d' % (project, params['pipeline_id'],
                                                                      params['run_id']))


def run_pipeline(config, params):
    client = _client(config)
    project = _project(config, params)
    body: dict[str, Any] = {}
    if params.get('branch'):
        body['resources'] = {'repositories': {'self': {'refName': 'refs/heads/' + _branch(params['branch'])}}}
    if params.get('variables'):
        body['variables'] = {k: {'value': str(v)} for k, v in params['variables'].items()}
    return client.request('POST', '/%s/_apis/pipelines/%d/runs' % (project, params['pipeline_id']),
                          body=json.dumps(body))


# ---------------------------------------------------------------- projects and repositories
def list_projects(config, params):
    client = _client(config)
    return client.request('GET', '/_apis/projects', params={'$top': params.get('top', 100),
                                                            'stateFilter': params.get('state_filter', 'wellFormed')})


def list_repositories(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/git/repositories' % project)


def create_repository(config, params):
    client = _client(config)
    project = _project(config, params)
    body = {'name': params['name'], 'project': {'id': _project_id(client, project)}}
    return client.request('POST', '/%s/_apis/git/repositories' % project, body=json.dumps(body))


def update_repository(config, params):
    """Azure DevOps refuses a bare isDisabled change, so the body always carries the repository name."""
    client = _client(config)
    project = _project(config, params)
    path = '/%s/_apis/git/repositories/%s' % (project, seg(params['repository_id'], 'Repository'))
    if params.get('is_disabled') is None and not params.get('name'):
        raise ConnectorError('Nothing to update: set name or is_disabled')
    current = client.request('GET', path) or {}
    # Azure DevOps answers 400 when the PATCH path uses the name, and when isDisabled comes ahead of name:
    # the repository is addressed by its ID, and the body carries the name first.
    body = {'name': params.get('name') or current.get('name')}
    if params.get('is_disabled') is not None:
        body['isDisabled'] = bool(params['is_disabled'])
    return client.request('PATCH', '/%s/_apis/git/repositories/%s' % (project, seg(current.get('id'), 'Repository')),
                          body=json.dumps(body))


# ---------------------------------------------------------------- branches and commits
def list_branches(config, params):
    client = _client(config)
    project = _project(config, params)
    query = {'filter': 'heads/'}
    if params.get('filter_contains'):
        query['filterContains'] = params['filter_contains']
    query['$top'] = params.get('top', 100)
    return client.request('GET', '/%s/_apis/git/repositories/%s/refs' % (project, seg(params['repository_id'],
                                                                                    'Repository')), params=query)


def create_branch(config, params):
    client = _client(config)
    project = _project(config, params)
    repo = params['repository_id']
    source = _ref_sha(client, project, repo, params.get('source_branch') or 'main')
    body = [{'name': 'refs/heads/' + _branch(params['branch']), 'oldObjectId': ZERO_OBJECT_ID, 'newObjectId': source}]
    return client.request('POST', '/%s/_apis/git/repositories/%s/refs' % (project, seg(repo, 'Repository')),
                          body=json.dumps(body))


def delete_branch(config, params):
    client = _client(config)
    project = _project(config, params)
    repo = params['repository_id']
    current = _ref_sha(client, project, repo, params['branch'])
    body = [{'name': 'refs/heads/' + _branch(params['branch']), 'oldObjectId': current,
             'newObjectId': ZERO_OBJECT_ID}]
    return client.request('POST', '/%s/_apis/git/repositories/%s/refs' % (project, seg(repo, 'Repository')),
                          body=json.dumps(body))


def list_commits(config, params):
    client = _client(config)
    project = _project(config, params)
    query = {'$top': params.get('top', 100)}
    if params.get('branch'):
        query['searchCriteria.itemVersion.version'] = _branch(params['branch'])
        query['searchCriteria.itemVersion.versionType'] = 'branch'
    return client.request('GET', '/%s/_apis/git/repositories/%s/commits' % (project, seg(params['repository_id'],
                                                                                        'Repository')), params=query)


def get_commit(config, params):
    client = _client(config)
    project = _project(config, params)
    sha = str(params['commit_id']).strip().lower()
    if not _SHA.match(sha):
        raise ConnectorError('Commit ID must be a 40 character SHA')
    return client.request('GET', '/%s/_apis/git/repositories/%s/commits/%s' % (
        project, seg(params['repository_id'], 'Repository'), sha))


# ---------------------------------------------------------------- files
def get_file_from_repository(config, params):
    client = _client(config)
    project = _project(config, params)
    path = params['path'] if params['path'].startswith('/') else '/' + params['path']
    query = {'path': path, 'versionDescriptor.version': _branch(params['branch']),
             'versionDescriptor.versionType': 'branch', 'includeContent': 'true', '$format': 'json'}
    return client.request('GET', '/%s/_apis/git/repositories/%s/items' % (project, seg(params['repository_id'],
                                                                                      'Repository')), params=query)


def create_new_file_in_repository(config, params):
    client = _client(config)
    project = _project(config, params)
    old = _ref_sha(client, project, params['repository_id'], params['branch'])
    change = {'changeType': 'add', 'item': {'path': params['file_path']},
              'newContent': {'content': params.get('content', ''), 'contentType': 'rawtext'}}
    return _push(client, project, params['repository_id'], params['branch'], old, params['commit_message'], [change])


def update_file_in_repository(config, params):
    client = _client(config)
    project = _project(config, params)
    repo = params['repository_id']
    old = _ref_sha(client, project, repo, params['branch'])
    content = params.get('content', '')
    if params.get('operation') == 'append':
        current = client.request('GET', '/%s/_apis/git/repositories/%s/items' % (project, seg(repo, 'Repository')),
                                 params={'path': params['file_path'], '$format': 'json', 'includeContent': 'true',
                                         'versionDescriptor.version': _branch(params['branch']),
                                         'versionDescriptor.versionType': 'branch'}) or {}
        content = (current.get('content') or '') + content
    change = {'changeType': 'edit', 'item': {'path': params['file_path']},
              'newContent': {'content': content, 'contentType': 'rawtext'}}
    return _push(client, project, repo, params['branch'], old, params['commit_message'], [change])


def delete_existing_file_in_repository(config, params):
    client = _client(config)
    project = _project(config, params)
    old = _ref_sha(client, project, params['repository_id'], params['branch'])
    change = {'changeType': 'delete', 'item': {'path': params['file_path']}}
    return _push(client, project, params['repository_id'], params['branch'], old, params['commit_message'], [change])


def push_repository(config, params):
    """Commits several text files in one push. Files not listed are left alone (this never deletes)."""
    files = params.get('files') or {}
    if not files:
        raise ConnectorError('files must list at least one path')
    client = _client(config)
    project = _project(config, params)
    repo = params['repository_id']
    old = _ref_sha(client, project, repo, params['branch'])
    existing = set()
    tree = client.request('GET', '/%s/_apis/git/repositories/%s/items' % (project, seg(repo, 'Repository')),
                          params={'recursionLevel': 'full', 'versionDescriptor.version': _branch(params['branch']),
                                  'versionDescriptor.versionType': 'branch', 'scopePath': '/'}) or {}
    for item in tree.get('value', []) if isinstance(tree, dict) else []:
        if item.get('gitObjectType') == 'blob':
            existing.add(item['path'])
    changes = []
    for path, content in files.items():
        full = path if path.startswith('/') else '/' + path
        changes.append({'changeType': 'edit' if full in existing else 'add', 'item': {'path': full},
                        'newContent': {'content': content, 'contentType': 'rawtext'}})
    return _push(client, project, repo, params['branch'], old, params['commit_message'], changes)


# ---------------------------------------------------------------- pull requests
def list_pull_requests(config, params):
    client = _client(config)
    project = _project(config, params)
    query = {'searchCriteria.status': PR_STATUS[params.get('status', 'active')], '$top': params.get('top', 100)}
    return client.request('GET', '/%s/_apis/git/repositories/%s/pullrequests' % (
        project, seg(params['repository_id'], 'Repository')), params=query)


def get_pull_requests_by_id(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/git/pullrequests/%d' % (project, params['pull_request_id']))


def create_pull_request(config, params):
    client = _client(config)
    project = _project(config, params)
    repo = params['repository_id']
    body: dict[str, Any] = {
        'title': params['title'],
        'description': params.get('description') or '',
        'sourceRefName': 'refs/heads/' + _branch(params['source_branch']),
        'targetRefName': 'refs/heads/' + _branch(params.get('target_branch') or 'main'),
        'isDraft': bool(params.get('is_draft')),
    }
    reviewers = params.get('reviewers')
    if reviewers:
        # a multiselect arrives as a list; a text value is a comma-separated list
        names = reviewers if isinstance(reviewers, list) else str(reviewers).split(',')
        body['reviewers'] = [{'id': _identity_id(client, str(name).strip()), 'isRequired': False}
                             for name in names if str(name).strip()]
    return client.request('POST', '/%s/_apis/git/repositories/%s/pullrequests' % (project, seg(repo, 'Repository')),
                          body=json.dumps(body))


def update_pull_request(config, params):
    client = _client(config)
    project = _project(config, params)
    body = _drop_empty({'title': params.get('title'), 'description': params.get('description'),
                        'status': params.get('status'), 'isDraft': params.get('is_draft')})
    if not body:
        raise ConnectorError('Nothing to update: set title, description, status or is_draft')
    return client.request('PATCH', '/%s/_apis/git/repositories/%s/pullrequests/%d' % (
        project, seg(params['repository_id'], 'Repository'), params['pull_request_id']), body=json.dumps(body))


def _pr_path(project, repo, pr_id: int, tail: str) -> str:
    return '/%s/_apis/git/repositories/%s/pullRequests/%d%s' % (project, seg(repo, 'Repository'), pr_id, tail)


def list_pull_request_reviewers(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', _pr_path(project, params['repository_id'], params['pull_request_id'], '/reviewers'))


def add_pull_request_reviewer(config, params):
    client = _client(config)
    project = _project(config, params)
    body = [{'id': _identity_id(client, params['reviewer']), 'isRequired': bool(params.get('is_required'))}]
    return client.request('PUT', _pr_path(project, params['repository_id'], params['pull_request_id'],
                                          '/reviewers/' + body[0]['id']), body=json.dumps(body[0]))


def list_pull_request_commits(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', _pr_path(project, params['repository_id'], params['pull_request_id'], '/commits'))


def create_pull_request_comment(config, params):
    client = _client(config)
    project = _project(config, params)
    repo, pr_id = params['repository_id'], params['pull_request_id']
    if params.get('thread_id'):
        body: dict[str, Any] = {'content': params['content'], 'commentType': 1}
        if params.get('parent_comment_id'):
            body['parentCommentId'] = params['parent_comment_id']
        return client.request('POST', _pr_path(project, repo, pr_id, '/threads/%d/comments' % params['thread_id']),
                              body=json.dumps(body))
    body = {'comments': [{'parentCommentId': 0, 'content': params['content'], 'commentType': 1}], 'status': 1}
    return client.request('POST', _pr_path(project, repo, pr_id, '/threads'), body=json.dumps(body))


def list_pull_request_comment(config, params):
    client = _client(config)
    project = _project(config, params)
    tail = '/threads'
    if params.get('thread_id'):
        tail = '/threads/%d/comments' % params['thread_id']
    return client.request('GET', _pr_path(project, params['repository_id'], params['pull_request_id'], tail))


def create_merge_request(config, params):
    client = _client(config)
    project = _project(config, params)
    parents = [p.strip() for p in str(params['parents']).split(',') if p.strip()]
    if len(parents) < 2:
        raise ConnectorError('A merge needs at least two parent commit IDs')
    body = {'parents': parents, 'comment': params.get('comment', '')}
    return client.request('POST', '/%s/_apis/git/repositories/%s/merges' % (project, seg(params['repository_id'],
                                                                                       'Repository')),
                          body=json.dumps(body))


# ---------------------------------------------------------------- users
def list_users(config, params):
    client = _client(config)
    return client.request('GET', '/_apis/graph/users', params={'$top': params.get('top', 100),
                                                               'api-version': PREVIEW_IDENTITY},
                          base=VSSPS + client.organization)


# ---------------------------------------------------------------- work items
def create_work_item(config, params):
    client = _client(config)
    project = _project(config, params)
    ops = [{'op': 'add', 'path': '/fields/System.Title', 'value': params['title']}]
    if params.get('description'):
        ops.append({'op': 'add', 'path': '/fields/System.Description', 'value': params['description']})
    for name, value in (params.get('fields') or {}).items():
        ops.append({'op': 'add', 'path': '/fields/' + name, 'value': value})
    return client.request('POST', '/%s/_apis/wit/workitems/$%s' % (project, seg(params['work_item_type'],
                                                                              'Work item type')),
                          body=json.dumps(ops), content_type=PATCH_TYPE)


def get_work_item(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/wit/workitems/%d' % (project, params['work_item_id']))


def update_work_item(config, params):
    client = _client(config)
    project = _project(config, params)
    if not params.get('fields'):
        raise ConnectorError('fields must set at least one field')
    ops = [{'op': 'add', 'path': '/fields/' + name, 'value': value} for name, value in params['fields'].items()]
    return client.request('PATCH', '/%s/_apis/wit/workitems/%d' % (project, params['work_item_id']),
                          body=json.dumps(ops), content_type=PATCH_TYPE)


def query_work_items(config, params):
    client = _client(config)
    project = _project(config, params)
    wiql = params.get('wiql') or ("select [System.Id] from WorkItems where [System.TeamProject] = @project "
                                  "order by [System.Id]")
    found = client.request('POST', '/%s/_apis/wit/wiql' % project, params={'$top': params.get('top', 100)},
                           body=json.dumps({'query': wiql})) or {}
    ids = [str(w['id']) for w in found.get('workItems', [])][:params.get('top', 100)]
    if not ids:
        return {'count': 0, 'value': []}
    items = client.request('GET', '/%s/_apis/wit/workitems' % project, params={'ids': ','.join(ids)}) or {}
    return {'count': len(items.get('value', [])), 'value': items.get('value', [])}


def add_work_item_comment(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('POST', '/%s/_apis/wit/workItems/%d/comments' % (project, params['work_item_id']),
                          body=json.dumps({'text': params['text']}), params={'api-version': '7.1-preview.4'})


def list_work_item_comments(config, params):
    client = _client(config)
    project = _project(config, params)
    data = client.request('GET', '/%s/_apis/wit/workItems/%d/comments' % (project, params['work_item_id']),
                          params={'$top': params.get('top', 100), 'api-version': '7.1-preview.4'}) or {}
    return {'count': data.get('totalCount', len(data.get('comments', []))), 'comments': data.get('comments', [])}


# ---------------------------------------------------------------- wiki
def get_wiki_page(config, params):
    client = _client(config)
    project = _project(config, params)
    return client.request('GET', '/%s/_apis/wiki/wikis/%s/pages' % (project, seg(params['wiki_id'], 'Wiki')),
                          params={'path': params.get('path') or '/Home', 'includeContent': 'true'})


def create_or_update_wiki_page(config, params):
    client = _client(config)
    project = _project(config, params)
    wiki = seg(params['wiki_id'], 'Wiki')
    path = params['path'] if params['path'].startswith('/') else '/' + params['path']
    url_path = '/%s/_apis/wiki/wikis/%s/pages' % (project, wiki)
    headers_extra = None
    try:
        _, headers = client.request('GET', url_path, params={'path': path}, with_headers=True)
        etag = headers.get('ETag')
        if etag:
            # an existing page is replaced only at the version this read returned (its ETag)
            headers_extra = {'If-Match': etag}
    except ConnectorError:
        headers_extra = None
    return client.request('PUT', url_path, params={'path': path}, body=json.dumps({'content': params['content']}),
                          headers_extra=headers_extra)


# ---------------------------------------------------------------- service connections and access
def list_service_connections(config, params):
    client = _client(config)
    project = _project(config, params)
    query = {'includeFailed': 'true'}
    if params.get('type'):
        query['type'] = params['type']
    data = client.request('GET', '/%s/_apis/serviceendpoint/endpoints' % project, params=query) or {}
    return {'count': len(data.get('value', [])) if isinstance(data, dict) else 0,
            'value': data.get('value', []) if isinstance(data, dict) else []}


def revoke_service_connection_pipeline_access(config, params):
    client = _client(config)
    project = _project(config, params)
    endpoint_id = check_guid(params['service_connection_id'], 'Service connection ID')
    body = {'allPipelines': {'authorized': bool(params.get('authorized')), 'authorizedBy': None},
            'pipelines': []}
    return client.request('PATCH', '/%s/_apis/pipelines/pipelinePermissions/endpoint/%s' % (project, endpoint_id),
                          body=json.dumps(body), params={'api-version': '7.1-preview.1'})


def list_audit_log(config, params):
    client = _client(config)
    query = {'startTime': params['start_time'], 'endTime': params['end_time'], 'batchSize': params.get('top', 100),
             'api-version': PREVIEW_AUDIT}
    if params.get('action_ids'):
        query['actionIds'] = params['action_ids']
    return client.request('GET', '/_apis/audit/auditlog', params=query, base=AUDIT + client.organization)


def update_user_access(config, params):
    client = _client(config)
    base = VSAEX + client.organization
    wanted = str(params['user']).strip().lower()
    found = client.request('GET', '/_apis/userentitlements', params={'top': 1000, 'api-version': PREVIEW_ENTITLEMENT},
                           base=base) or {}
    members = [m for m in found.get('members', []) if wanted in (
        str(m.get('user', {}).get('principalName', '')).lower(), str(m.get('user', {}).get('displayName', '')).lower(),
        str(m.get('id', '')).lower())]
    if len(members) != 1:
        raise ConnectorError('User %r matched %d entitlements' % (params['user'], len(members)))
    entitlement = members[0]
    level = {'express': 'express', 'stakeholder': 'stakeholder', 'none': 'none'}[params.get('access_level', 'express')]
    body = [{'from': '', 'op': 'replace', 'path': '/accessLevel', 'value': {'accountLicenseType': level}}]
    result = client.request('PATCH', '/_apis/userentitlements/%s' % seg(entitlement['id'], 'Entitlement ID'),
                            body=json.dumps(body), base=base, content_type=PATCH_TYPE,
                            params={'api-version': PREVIEW_ENTITLEMENT}) or {}
    return {'isSuccess': result.get('isSuccess', True), 'userEntitlement': result.get('userEntitlement', {})}


# ---------------------------------------------------------------- generic
def execute_an_api_request(config, params):
    client = _client(config)
    payload = params.get('payload')
    body = None if payload in (None, '', {}, []) else (payload if isinstance(payload, str) else json.dumps(payload))
    response = client.request(params['method'], params['endpoint'], params=params.get('query_params') or {},
                              body=body, content_type=params.get('content_type'))
    return response if response is not None else {'content': ''}


OPERATIONS = {
    'list_pipelines': list_pipelines, 'list_pipeline_runs': list_pipeline_runs,
    'get_pipeline_run': get_pipeline_run, 'run_pipeline': run_pipeline,
    'list_projects': list_projects, 'list_repositories': list_repositories,
    'create_repository': create_repository, 'update_repository': update_repository,
    'list_branches': list_branches, 'create_branch': create_branch, 'delete_branch': delete_branch,
    'list_commits': list_commits, 'get_commit': get_commit,
    'get_file_from_repository': get_file_from_repository,
    'create_new_file_in_repository': create_new_file_in_repository,
    'update_file_in_repository': update_file_in_repository,
    'delete_existing_file_in_repository': delete_existing_file_in_repository,
    'push_repository': push_repository,
    'list_pull_requests': list_pull_requests, 'get_pull_requests_by_id': get_pull_requests_by_id,
    'create_pull_request': create_pull_request, 'update_pull_request': update_pull_request,
    'list_pull_request_reviewers': list_pull_request_reviewers,
    'add_pull_request_reviewer': add_pull_request_reviewer,
    'list_pull_request_commits': list_pull_request_commits,
    'create_pull_request_comment': create_pull_request_comment,
    'list_pull_request_comment': list_pull_request_comment,
    'create_merge_request': create_merge_request,
    'list_users': list_users,
    'create_work_item': create_work_item, 'get_work_item': get_work_item,
    'update_work_item': update_work_item, 'query_work_items': query_work_items,
    'add_work_item_comment': add_work_item_comment, 'list_work_item_comments': list_work_item_comments,
    'get_wiki_page': get_wiki_page, 'create_or_update_wiki_page': create_or_update_wiki_page,
    'list_service_connections': list_service_connections,
    'revoke_service_connection_pipeline_access': revoke_service_connection_pipeline_access,
    'list_audit_log': list_audit_log, 'update_user_access': update_user_access,
    'execute_an_api_request': execute_an_api_request,
    **PICKER_OPERATIONS,
}


def check_health(config):
    """Reads the organization's project list with the configured auth and checks the principal name when set."""
    client = _client(config)
    client.request('GET', '/_apis/projects', params={'$top': 1})
    principal = (config or {}).get('principalName')
    if principal:
        users = list_users(config, {'top': 1000}).get('value', [])
        if not any(u.get('principalName') == principal or u.get('mailAddress') == principal for u in users):
            raise ConnectorError('Principal name %r is not a member of the organization' % principal)
    return True
