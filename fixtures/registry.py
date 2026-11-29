"""What is not a live capture, and why. Every other success or error mock was captured live from the lab project
(tools/capture_ado.py) and is replayed by tests/fake_ado.py.
"""
from __future__ import annotations

#: operation -> why its success mock is synthetic (fixtures/synthetic/<op>.json)
SYNTHETIC_OPS: dict[str, str] = {
    "list_audit_log": (
        "The lab identity has no org-level 'View audit log' permission (live 403), and granting an org-level "
        "permission is outside the least-project-permission grant. The success body is the documented shape "
        "(empty entries); the live 403 is captured."),
    "update_user_access": (
        "The lab identity has no org-level 'Users' permission (live 403 on the PATCH). The GET is the live capture of "
        "the owner's entitlement; the PATCH success body is the documented shape built from that entitlement."),
}

#: HTTP status -> why its generic body is synthetic (fixtures/live/status/<code>.json)
SYNTHETIC_STATUS: dict[str, str] = {
    "429": "Azure DevOps throttling cannot be provoked on demand on a lab project",
}

#: operation -> live success was not reached, with the reason (must be empty for a fully live op)
NOT_LIVE_SUCCESS: dict[str, str] = {}

#: operation -> error modes that cannot be produced live (the 404 probe is not possible for ops without an id)
NO_404_PROBE: tuple = (
    "create_repository", "create_work_item", "execute_an_api_request", "list_audit_log", "list_pipelines",
    "list_projects", "list_repositories", "list_service_connections", "list_users", "query_work_items",
    "update_user_access",
    # a pipeline id that does not exist lists as an empty run list (HTTP 200), so no 404 mode exists live
    "list_pipeline_runs",
    # dropdown options: a missing or unknown parent lists as an empty list, never a 404 (see pickers.py)
    "list_branch_options", "list_pipeline_options", "list_pipeline_run_options", "list_project_options",
    "list_pull_request_options", "list_repository_options", "list_service_connection_options",
    "list_user_options", "list_wiki_options", "list_work_item_options", "list_work_item_type_options",
)
