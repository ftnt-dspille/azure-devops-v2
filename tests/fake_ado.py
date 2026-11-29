"""Replays the live REST exchanges recorded for one operation (fixtures/live/<op>.json), in process.

The connector's own requests calls are replaced by Replay.handle: each call is matched by method and by the
sanitised path (the organization and project names in the test config are mapped to <organization> and
<project>, the same as tools/capture_ado.py did when it recorded). A call the recording does not contain
raises AssertionError, so a test fails loudly instead of passing on a guess.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "fixtures" / "live"
SYNTH = ROOT / "fixtures" / "synthetic"
TEST_ORG = "example-org"
TEST_PROJECT = "example-project"
WRONG_SECRET = "example-wrong-secret"


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status_code = status
        self._body = body
        self.headers = dict(headers or {})
        self.ok = status < 400
        if body is None:
            self.content = b""
            self.text = ""
        elif isinstance(body, str):
            self.content = body.encode()
            self.text = body
        else:
            self.text = json.dumps(body)
            self.content = self.text.encode()

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        if isinstance(self._body, str):
            return json.loads(self._body)
        return json.loads(json.dumps(self._body))


def normalise(url: str) -> tuple[str, str]:
    """(host, sanitised path) for a request URL, the way capture_ado.py recorded it."""
    parsed = urlparse(url)
    path = re.sub(r"/%s(?=/|$)" % re.escape(TEST_ORG), "/<organization>", parsed.path)
    path = re.sub(r"/%s(?=/|$)" % re.escape(TEST_PROJECT), "/<project>", path)
    if parsed.netloc != "dev.azure.com":
        return parsed.netloc, "@" + parsed.netloc + path
    return parsed.netloc, path


def load(op: str) -> dict:
    return json.loads((LIVE / (op + ".json")).read_text()) if (LIVE / (op + ".json")).exists() \
        else json.loads((SYNTH / (op + ".json")).read_text())


def load_error(name: str) -> dict:
    return json.loads((LIVE / "errors" / (name + ".json")).read_text())


class Replay:
    def __init__(self, calls, wrong_secret_body=None):
        self.calls = [dict(c) for c in calls]
        self.used = [False] * len(self.calls)
        self.wrong_secret_body = wrong_secret_body
        self.seen = []

    def _token(self, url, data):
        if (data or {}).get("client_secret") == WRONG_SECRET:
            # the refusal recorded with this operation (same correlation ids), else the generic 401 body
            for call in self.calls:
                if call["method"] == "POST" and "oauth2/v2.0/token" in call["path"]:
                    return FakeResponse(call["status"], call["body"])
            return FakeResponse(401, self.wrong_secret_body or {"error": "invalid_client"})
        return FakeResponse(200, {"access_token": "example-token", "expires_in": 3600, "token_type": "Bearer"})

    def handle(self, method, url, **kwargs):
        host, path = normalise(url)
        self.seen.append((method, path))
        if host == "login.microsoftonline.com":
            return self._token(url, kwargs.get("data"))
        for index, call in enumerate(self.calls):
            if self.used[index] or call["method"] != method or call["path"] != path:
                continue
            self.used[index] = True
            headers = {"ETag": call["etag"]} if call.get("etag") else {}
            return FakeResponse(call["status"], call["body"], headers)
        raise AssertionError("unexpected call %s %s (not in the recording)" % (method, path))

    def post(self, url, **kwargs):
        return self.handle("POST", url, **kwargs)

    def unused(self):
        return [c["method"] + " " + c["path"] for i, c in enumerate(self.calls) if not self.used[i]]
