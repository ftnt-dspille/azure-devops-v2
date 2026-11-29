"""Pydantic input and output models for every azure-devops-v2 operation.

Input models validate the parameters the connector receives (FortiSOAR sends empty strings for unset fields;
the connector drops those before validation). Output models describe the Azure DevOps REST payload and keep
unknown fields (extra='allow'), because the service adds fields between API versions.
info.json's parameter list is generated from these input models (tools/build_info.py), and a test fails if
they drift.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Out = ConfigDict(extra='allow')


class _In(BaseModel):
    model_config = ConfigDict(extra='forbid')


class _Out(BaseModel):
    model_config = ConfigDict(extra='allow')


# ---------------------------------------------------------------- shared
Project = Field(None, description='Project name or ID. Leave empty to use the Default Project configured on the connector.')
RepositoryId = Field(..., description='Repository name or ID.')
Branch = Field(..., description='Branch name, for example main or feature/example. The refs/heads/ prefix is optional.')
PullRequestId = Field(..., description='Pull request ID.')
WorkItemId = Field(..., description='Work item ID.')
Top = Field(100, description='Maximum number of items to return (1 to 1000).', ge=1, le=1000)


# ---------------------------------------------------------------- pipelines
class ListPipelinesIn(_In):
    project: Optional[str] = Project
    top: int = Top


class ListPipelinesOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class ListPipelineRunsIn(_In):
    project: Optional[str] = Project
    pipeline_id: int = Field(..., description='Pipeline ID.')
    top: int = Top


class ListPipelineRunsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class GetPipelineRunIn(_In):
    project: Optional[str] = Project
    pipeline_id: int = Field(..., description='Pipeline ID.')
    run_id: int = Field(..., description='Run ID.')


class GetPipelineRunOut(_Out):
    id: int
    state: Optional[str] = None
    result: Optional[str] = None


class RunPipelineIn(_In):
    project: Optional[str] = Project
    pipeline_id: int = Field(..., description='Pipeline ID.')
    branch: Optional[str] = Field(None, description='Branch to run, for example main. Leave empty for the default branch.')
    variables: Optional[dict[str, Any]] = Field(None, description='Pipeline variables as a JSON object (name to value).')


class RunPipelineOut(_Out):
    id: int
    state: Optional[str] = None


# ---------------------------------------------------------------- projects and repositories
class ListProjectsIn(_In):
    top: int = Top
    state_filter: Literal['wellFormed', 'all', 'createPending', 'deleted', 'deleting', 'new', 'unchanged'] = Field(
        'wellFormed', description='Project state to list.')


class ListProjectsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class ListRepositoriesIn(_In):
    project: Optional[str] = Project


class ListRepositoriesOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class CreateRepositoryIn(_In):
    project: Optional[str] = Project
    name: str = Field(..., description='Repository name.')


class CreateRepositoryOut(_Out):
    id: str
    name: str


class UpdateRepositoryIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    name: Optional[str] = Field(None, description='New repository name.')
    is_disabled: Optional[bool] = Field(None, description='Disable (true) or enable (false) the repository.')


class UpdateRepositoryOut(_Out):
    id: str
    name: str
    isDisabled: Optional[bool] = None


# ---------------------------------------------------------------- branches and commits
class ListBranchesIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    filter_contains: Optional[str] = Field(None, description='Only branches whose name contains this text.')
    top: int = Top


class ListBranchesOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class CreateBranchIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    branch: str = Field(..., description='New branch name.')
    source_branch: str = Field('main', description='Existing branch to start from.')


class RefUpdateOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class DeleteBranchIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    branch: str = Field(..., description='Branch to delete.')


class ListCommitsIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    branch: Optional[str] = Field(None, description='Branch to list commits from. Leave empty for the default branch.')
    top: int = Top


class ListCommitsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class GetCommitIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    commit_id: str = Field(..., description='Commit SHA (40 hex characters).')


class GetCommitOut(_Out):
    commitId: str
    comment: Optional[str] = None


# ---------------------------------------------------------------- files
class GetFileIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    branch: str = Field('main', description='Branch to read from.')
    path: str = Field(..., description='File path in the repository, for example /README.md.')


class GetFileOut(_Out):
    content: Optional[str] = None
    path: Optional[str] = None


class _FileCommitIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    branch: str = Branch
    commit_message: str = Field(..., description='Commit message.')


class CreateFileIn(_FileCommitIn):
    file_path: str = Field(..., description='Path of the new file, for example /docs/new.md.')
    content: str = Field('', description='File content (text).')


class UpdateFileIn(_FileCommitIn):
    file_path: str = Field(..., description='Path of the file to change.')
    content: str = Field('', description='Content to write or append.')
    operation: Literal['replace', 'append'] = Field('replace', description='Replace the file or append to it.')


class DeleteFileIn(_FileCommitIn):
    file_path: str = Field(..., description='Path of the file to delete.')


class PushIn(_FileCommitIn):
    files: dict[str, str] = Field(..., description='JSON object of path to text content. Paths missing from the '
                                                   'object are not deleted.')


class PushOut(_Out):
    commitId: Optional[str] = None
    refUpdates: list[dict[str, Any]] = []


# ---------------------------------------------------------------- pull requests
class ListPullRequestsIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    status: Literal['all', 'active', 'abandoned', 'completed', 'notSet'] = Field('active', description='Status filter.')
    top: int = Top


class ListPullRequestsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class GetPullRequestIn(_In):
    project: Optional[str] = Project
    pull_request_id: int = PullRequestId


class PullRequestOut(_Out):
    pullRequestId: int
    title: Optional[str] = None
    status: Optional[str] = None


class CreatePullRequestIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    source_branch: str = Field(..., description='Source branch.')
    target_branch: str = Field('main', description='Target branch.')
    title: str = Field(..., description='Pull request title.')
    description: Optional[str] = Field(None, description='Pull request description.')
    reviewers: Optional[str] = Field(None, description='Comma-separated reviewers (display name, UPN or ID).')
    is_draft: bool = Field(False, description='Create as a draft.')


class UpdatePullRequestIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[Literal['active', 'abandoned']] = Field(None, description='Reactivate or abandon the pull request.')
    is_draft: Optional[bool] = None


class ListReviewersIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId


class ListReviewersOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class AddReviewerIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId
    reviewer: str = Field(..., description='Reviewer display name, UPN or identity ID.')
    is_required: bool = Field(False, description='Required reviewer.')


class AddReviewerOut(_Out):
    id: str
    vote: Optional[int] = None


class ListPullRequestCommitsIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId


class ListPullRequestCommitsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class CreatePrCommentIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId
    content: str = Field(..., description='Comment text.')
    thread_id: Optional[int] = Field(None, description='Existing thread to reply to. Leave empty to start a thread.')
    parent_comment_id: Optional[int] = Field(None, description='Comment to reply to within the thread.')


class ListPrCommentsIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    pull_request_id: int = PullRequestId
    thread_id: Optional[int] = Field(None, description='Only this thread. Leave empty for all threads.')


class ListPrCommentsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class CreateMergeIn(_In):
    project: Optional[str] = Project
    repository_id: str = RepositoryId
    parents: str = Field(..., description='Comma-separated parent commit IDs (two or more).')
    comment: str = Field('', description='Merge commit message.')


class MergeOut(_Out):
    commitId: Optional[str] = None


# ---------------------------------------------------------------- users
class ListUsersIn(_In):
    top: int = Top


class ListUsersOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


# ---------------------------------------------------------------- work items
class CreateWorkItemIn(_In):
    project: Optional[str] = Project
    work_item_type: str = Field(..., description='Work item type, for example Issue, Task or Epic (as the process allows).')
    title: str = Field(..., description='Title.')
    description: Optional[str] = Field(None, description='Description (HTML or text).')
    fields: Optional[dict[str, Any]] = Field(None, description='Other fields as a JSON object, for example '
                                                              '{"System.Tags": "soc; fortisoar"}.')


class WorkItemOut(_Out):
    id: int
    rev: Optional[int] = None
    fields: dict[str, Any] = {}


class GetWorkItemIn(_In):
    project: Optional[str] = Project
    work_item_id: int = WorkItemId


class UpdateWorkItemIn(_In):
    project: Optional[str] = Project
    work_item_id: int = WorkItemId
    fields: dict[str, Any] = Field(..., description='Fields to set, as a JSON object of field reference name to value, '
                                                    'for example {"System.State": "Doing"}.')


class QueryWorkItemsIn(_In):
    project: Optional[str] = Project
    wiql: Optional[str] = Field(None, description='WIQL query text. Leave empty for all work items in the project.')
    top: int = Top


class QueryWorkItemsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class AddWorkItemCommentIn(_In):
    project: Optional[str] = Project
    work_item_id: int = WorkItemId
    text: str = Field(..., description='Comment text.')


class CommentOut(_Out):
    id: int
    text: Optional[str] = None


class ListWorkItemCommentsIn(_In):
    project: Optional[str] = Project
    work_item_id: int = WorkItemId
    top: int = Top


class ListWorkItemCommentsOut(_Out):
    count: int = 0
    comments: list[dict[str, Any]] = []


# ---------------------------------------------------------------- wiki
class GetWikiPageIn(_In):
    project: Optional[str] = Project
    wiki_id: str = Field(..., description='Wiki ID or name.')
    path: str = Field('/Home', description='Page path, for example /Home.')


class WikiPageOut(_Out):
    path: Optional[str] = None
    content: Optional[str] = None


class CreateOrUpdateWikiPageIn(_In):
    project: Optional[str] = Project
    wiki_id: str = Field(..., description='Wiki ID or name.')
    path: str = Field(..., description='Page path, for example /Runbooks/Triage.')
    content: str = Field(..., description='Page content (Markdown).')


# ---------------------------------------------------------------- service connections and access
class ListServiceConnectionsIn(_In):
    project: Optional[str] = Project
    type: Optional[str] = Field(None, description='Service connection type, for example generic or github.')


class ListServiceConnectionsOut(_Out):
    count: int = 0
    value: list[dict[str, Any]] = []


class RevokePipelineAccessIn(_In):
    project: Optional[str] = Project
    service_connection_id: str = Field(..., description='Service connection ID (GUID).')
    authorized: bool = Field(False, description='False removes access for all pipelines; true grants it to all.')


class PipelinePermissionOut(_Out):
    allPipelines: dict[str, Any] = {}
    resource: Optional[dict[str, Any]] = None


class ListAuditLogIn(_In):
    start_time: str = Field(..., description='Start of the window, ISO 8601 UTC, for example 2000-01-01T00:00:00Z.')
    end_time: str = Field(..., description='End of the window, ISO 8601 UTC.')
    top: int = Field(100, description='Maximum entries (1 to 200).', ge=1, le=200)
    action_ids: Optional[str] = Field(None, description='Comma-separated audit action IDs to keep, for example '
                                                        'Git.RepoCreated,Pipelines.PipelineCreated.')


class ListAuditLogOut(_Out):
    decoratedAuditLogEntries: list[dict[str, Any]] = []
    continuationToken: Optional[str] = None


class UpdateUserAccessIn(_In):
    user: str = Field(..., description='User principal name, display name or identity GUID.')
    access_level: Literal['express', 'stakeholder', 'none'] = Field(
        'express', description='Basic (express), Stakeholder, or none (remove all access).')


class UpdateUserAccessOut(_Out):
    isSuccess: Optional[bool] = None
    userEntitlement: Optional[dict[str, Any]] = None


# ---------------------------------------------------------------- generic
class ExecuteApiRequestIn(_In):
    method: Literal['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] = Field(..., description='HTTP method.')
    endpoint: str = Field(..., description='Path under the organization, for example /_apis/projects. Must not be a URL.')
    query_params: Optional[dict[str, Any]] = Field(None, description='Query parameters as a JSON object.')
    payload: Optional[Any] = Field(None, description='Request body as a JSON value.')
    content_type: Optional[str] = Field(None, description='Content-Type override, for example application/json-patch+json.')


class ExecuteApiRequestOut(_Out):
    content: Optional[str] = None
