"""Small Azure DevOps REST helper for the seed and capture tools (setup only, not the connector).

Token: the Entra service principal's client-credentials token by default (read from the environment:
AZDO_TENANT_ID, AZDO_CLIENT_ID, AZDO_CLIENT_SECRET), or a token passed in AZDO_TOKEN (for example
`az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798`). Nothing is printed.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"


def _token() -> str:
    if os.environ.get("AZDO_TOKEN"):
        return os.environ["AZDO_TOKEN"]
    data = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": os.environ["AZDO_CLIENT_ID"],
        "client_secret": os.environ["AZDO_CLIENT_SECRET"],
        "scope": ADO_RESOURCE + "/.default",
    }).encode()
    url = "https://login.microsoftonline.com/%s/oauth2/v2.0/token" % os.environ["AZDO_TENANT_ID"]
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as resp:
        return json.load(resp)["access_token"]


class Ado:
    def __init__(self, org: str, project: str):
        self.org = org
        self.project = project
        self.token = _token()

    def call(self, method: str, url: str, body=None, ok=(200, 201, 202, 204), content_type=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + self.token,
            "Content-Type": content_type or ("application/json" if body is not None else "application/octet-stream"),
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8-sig")
                return resp.status, (json.loads(raw) if raw.strip() else None)
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8-sig", "replace")
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = raw
            if err.code in ok:
                return err.code, parsed
            raise RuntimeError("%s %s -> %s: %s" % (method, url.split(self.org)[-1], err.code,
                                                   str(parsed)[:300]))

    def org_url(self, path: str, host: str = "https://dev.azure.com") -> str:
        return "%s/%s/%s" % (host, self.org, path.lstrip("/"))

    def proj_url(self, path: str) -> str:
        return "https://dev.azure.com/%s/%s/_apis/%s" % (self.org, self.project, path.lstrip("/"))
