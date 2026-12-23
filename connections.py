"""Azure DevOps REST client used by the connector operations.

Auth (config `auth_type`):
- "Entra ID Service Principal" (default): OAuth2 client credentials against Microsoft Entra ID, resource
  499b84ac-1321-427f-aa17-267ca6975798 (Azure DevOps). The app must be a user in the organization with the
  project permissions the operation needs. Tokens are cached in process per (tenant, client, secret digest).
- "Personal Access Token": HTTP Basic with an empty user name and the PAT as password (customer option).

Hosts: the organization API is server_url/<organization>; the vssps (identities, graph) and vsaex (user
entitlements) and auditservice hosts are derived from the same organization. The token is only ever sent to
the Azure DevOps hosts below; endpoints are validated as paths or as one of those hosts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from urllib.parse import quote, urlsplit

import requests

from connectors.core.connector import ConnectorError, get_logger

logger = get_logger('azure-devops-v2')

ADO_RESOURCE = '499b84ac-1321-427f-aa17-267ca6975798'
AUTHORITY_HOST = 'https://login.microsoftonline.com'
DEFAULT_SERVER = 'https://dev.azure.com'
VSSPS = 'https://vssps.dev.azure.com/'
VSAEX = 'https://vsaex.dev.azure.com/'
AUDIT = 'https://auditservice.dev.azure.com/'
AUTH_SP = 'Entra ID Service Principal'
AUTH_PAT = 'Personal Access Token'
API_VERSION = '7.1'
DEFAULT_TIMEOUT = 30
MAX_RETRIES = 3
_TOKEN_REFRESH_MARGIN = 60
ZERO_OBJECT_ID = '0' * 40

_ORG = re.compile(r'^[A-Za-z0-9][A-Za-z0-9-]{0,49}$')
_GUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
_HOST_ALLOW = ('dev.azure.com', 'vssps.dev.azure.com', 'vsaex.dev.azure.com', 'auditservice.dev.azure.com')

_token_cache: dict = {}
_token_lock = threading.Lock()


def override_base(value, default: str, label: str) -> str:
    """The base URL of an optional override field. Empty means the real service (``default``); anything else
    must be an http(s) URL with no credentials, query or fragment, so a mock server or proxy can stand in."""
    value = str(value or '').strip()
    if not value:
        return default
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.username
                 and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ConnectorError('%s must be an http or https URL without credentials, query or fragment: %r'
                             % (label, value))
    return value.rstrip('/')


def check_organization(name: str) -> str:
    if not name or not _ORG.match(name):
        raise ConnectorError('Organization name must be letters, digits or dashes: %r' % name)
    return name


def check_guid(value: str, label: str) -> str:
    if not value or not _GUID.match(str(value)):
        raise ConnectorError('%s must be a GUID' % label)
    return str(value)


def safe_path(path: str) -> str:
    """A path, never a URL, with no parent segments or encoded separators."""
    path = str(path or '').strip()
    if not path:
        raise ConnectorError('Endpoint is required')
    if '://' in path or path.startswith('//'):
        raise ConnectorError('Endpoint must be a path, for example /_apis/projects, not a full URL')
    head = path.split('?')[0]
    if '..' in head.split('/') or '\\' in head or '%2e' in head.lower() or '%2f' in head.lower():
        raise ConnectorError('Endpoint must be a plain path without parent segments or encoded separators')
    return path if path.startswith('/') else '/' + path


def seg(value, label: str) -> str:
    """A URL path segment: refuses empty values and separators, encodes the rest."""
    text = str(value if value is not None else '').strip()
    if not text:
        raise ConnectorError('%s is required' % label)
    if '/' in text or '\\' in text or '?' in text or '#' in text:
        raise ConnectorError('%s must not contain / \\ ? or #' % label)
    return quote(text, safe='')


def _error_text(method: str, path: str, response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    message = ''
    if isinstance(body, dict):
        message = body.get('message') or ''
    text = '%s %s returned HTTP %s' % (method, path, response.status_code)
    if message:
        text += ': %s' % str(message)[:500]
    elif response.text:
        text += ': %s' % response.text[:300]
    if response.status_code == 429 and response.headers.get('Retry-After'):
        text += ' (retry after %s seconds)' % response.headers.get('Retry-After')
    return text


class _EntraToken:
    """Client-credentials token for the Azure DevOps resource."""

    def __init__(self, tenant_id, client_id, client_secret, verify_ssl, authority=AUTHORITY_HOST):
        self.authority = authority
        self.key = (authority, tenant_id, client_id, hashlib.sha256(client_secret.encode()).hexdigest())
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.client_secret = client_secret
        self.verify_ssl = verify_ssl

    def get(self) -> str:
        with _token_lock:
            cached = _token_cache.get(self.key)
            if cached and cached['expires'] - _TOKEN_REFRESH_MARGIN > time.time():
                return cached['token']
            data = {'grant_type': 'client_credentials', 'client_id': self.client_id,
                    'client_secret': self.client_secret, 'scope': ADO_RESOURCE + '/.default'}
            url = '%s/%s/oauth2/v2.0/token' % (self.authority, self.tenant_id)
            try:
                response = requests.post(url, data=data, timeout=DEFAULT_TIMEOUT, verify=self.verify_ssl)
            except requests.RequestException as error:
                raise ConnectorError('Could not reach Microsoft Entra ID: %s' % error.__class__.__name__)
            if response.status_code != 200:
                try:
                    description = response.json().get('error_description', '')
                except ValueError:
                    description = ''
                # the message without the trace and correlation tail, which change on every call
                detail = description.split('Trace ID')[0].strip() if description else 'no detail'
                raise ConnectorError('Microsoft Entra ID refused the client credentials (HTTP %s): %s'
                                     % (response.status_code, detail[:300]))
            body = response.json()
            _token_cache[self.key] = {'token': body['access_token'],
                                      'expires': time.time() + int(body.get('expires_in', 3600))}
            return body['access_token']


class AzureDevOpsClient:
    def __init__(self, config: dict):
        config = config or {}
        organization = check_organization(str(config.get('organization') or '').strip())
        server = str(config.get('server_url') or DEFAULT_SERVER).strip().rstrip('/')
        if not server.startswith('https://') and not server.startswith('http://'):
            server = 'https://' + server
        self.organization = organization
        self.org_base = '%s/%s' % (server, organization)
        # Optional overrides (empty = the real Azure DevOps hosts) so a mock server can stand in for demos and
        # tests. server_url already names the organization host; the sibling hosts and the Entra authority get
        # their own fields. Only a host the administrator typed into one of these fields is added to the allow-list.
        self.vssps_base = '%s%s' % (VSSPS, organization)
        self.vsaex_base = '%s%s' % (VSAEX, organization)
        self.audit_base = '%s%s' % (AUDIT, organization)
        self._extra_hosts = set()
        if server != DEFAULT_SERVER:
            self._extra_hosts.add(urlsplit(server).netloc)
        for attr, key, default in (('vssps_base', 'vssps_base_url', VSSPS), ('vsaex_base', 'vsaex_base_url', VSAEX),
                                   ('audit_base', 'audit_base_url', AUDIT)):
            value = override_base(config.get(key), '', key)
            if value:
                setattr(self, attr, '%s/%s' % (value, organization))
                self._extra_hosts.add(urlsplit(value).netloc)
        authority = override_base(config.get('auth_base_url'), AUTHORITY_HOST, 'Authority base URL (override)')
        self.verify_ssl = bool(config.get('verify_ssl', True))
        self.api_version = str(config.get('api_version') or API_VERSION)
        self.default_project = config.get('project') or ''
        auth_type = config.get('auth_type') or AUTH_SP
        self.headers = {'Accept': 'application/json'}
        if auth_type == AUTH_PAT:
            pat = config.get('api_key') or ''
            if not pat:
                raise ConnectorError('Personal access token is required for this auth type')
            self.headers['Authorization'] = 'Basic ' + base64.b64encode((':' + pat).encode()).decode()
            self._token = None
        elif auth_type == AUTH_SP:
            tenant_id = check_guid(config.get('tenant_id'), 'Directory (tenant) ID')
            client_id = check_guid(config.get('client_id'), 'Application (client) ID')
            secret = config.get('client_secret') or ''
            if not secret:
                raise ConnectorError('Client secret is required for the service principal auth type')
            self._token = _EntraToken(tenant_id, client_id, secret, self.verify_ssl, authority)
        else:
            raise ConnectorError('Unsupported auth type: %s' % auth_type)

    def _auth_header(self):
        if self._token is not None:
            return {'Authorization': 'Bearer ' + self._token.get()}
        return {}

    def _url(self, path: str, base: str | None = None) -> str:
        if base:
            return base + safe_path(path)
        return self.org_base + safe_path(path)

    def request(self, method: str, path: str, params=None, body=None, base=None, content_type=None,
                expect_body=True, headers_extra=None, with_headers=False):
        """Calls one endpoint. Returns the decoded JSON body, or None for empty responses.
        with_headers=True returns (body, response headers), for ETag and version headers."""
        url = self._url(path, base)
        host = url.split('/')[2]
        if host not in _HOST_ALLOW and not host.endswith('.dev.azure.com') and host not in self._extra_hosts:
            raise ConnectorError('Refusing to call a host outside Azure DevOps: %s' % host)
        query = dict(params or {})
        query.setdefault('api-version', self.api_version)
        headers = dict(self.headers)
        headers.update(self._auth_header())
        headers.update(headers_extra or {})
        if body is not None:
            headers['Content-Type'] = content_type or 'application/json'
        data = None if body is None else (body if isinstance(body, (bytes, str)) else _json(body))
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = requests.request(method, url, params=query, data=data, headers=headers,
                                            timeout=DEFAULT_TIMEOUT, verify=self.verify_ssl)
            except requests.exceptions.SSLError:
                raise ConnectorError('SSL certificate validation failed')
            except requests.exceptions.Timeout:
                raise ConnectorError('The request to Azure DevOps timed out')
            except requests.RequestException as error:
                raise ConnectorError('Could not reach Azure DevOps: %s' % error.__class__.__name__)
            if response.status_code == 429 and attempt < MAX_RETRIES:
                try:
                    wait = min(int(response.headers.get('Retry-After', '1')), 30)
                except ValueError:
                    wait = 1
                time.sleep(wait)
                continue
            break
        if response.status_code >= 400:
            raise ConnectorError(_error_text(method, safe_path(path)[:200], response))
        if response.status_code == 204 or not response.content or not expect_body:
            return (None, response.headers) if with_headers else None
        try:
            payload = response.json()
        except ValueError:
            payload = {'content': response.text}
        return (payload, response.headers) if with_headers else payload


def _json(value) -> str:
    return json.dumps(value)
