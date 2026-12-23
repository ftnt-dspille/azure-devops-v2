"""The base-URL override fields: empty keeps the real Azure DevOps hosts, URLs send calls to a stub server."""

import importlib
import importlib.util
import json
import logging
import re
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parent.parent
ALIAS = 'connector_under_test'


def _install_sdk_stub():
    if 'connectors.core.connector' in sys.modules:
        return

    class ConnectorError(Exception):
        pass

    class Connector:
        def __init__(self, *args, **kwargs):
            pass

    module = types.ModuleType('connectors.core.connector')
    module.Connector = Connector
    module.ConnectorError = ConnectorError
    module.get_logger = logging.getLogger
    for name in ('connectors', 'connectors.core'):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules['connectors.core.connector'] = module



@pytest.fixture(scope='session')
def package():
    """The connector package imported under a fixed name (its folder name has dashes)."""
    _install_sdk_stub()  # here, not at import: the other test modules install their own stand-in first
    spec = importlib.util.spec_from_file_location(
        ALIAS, PACKAGE_DIR / '__init__.py' if (PACKAGE_DIR / '__init__.py').exists() else PACKAGE_DIR / 'connector.py',
        submodule_search_locations=[str(PACKAGE_DIR)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[ALIAS] = module
    spec.loader.exec_module(module)
    return module


class StubServer:
    """Records every request; routes are (method, path regex) -> (status, json body)."""

    def __init__(self):
        self.requests = []
        self.routes = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length).decode() if length else ''
                outer.requests.append({'method': self.command, 'path': self.path.split('?')[0], 'query': self.path,
                                       'headers': dict(self.headers), 'body': body})
                for method, pattern, status, payload in outer.routes:
                    if method == self.command and re.fullmatch(pattern, self.path.split('?')[0]):
                        data = json.dumps(payload).encode()
                        self.send_response(status)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_response(404)
                self.send_header('Content-Length', '0')
                self.end_headers()

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def route(self, method, pattern, payload, status=200):
        self.routes.append((method, pattern, status, payload))

    def paths(self):
        return [(r['method'], r['path']) for r in self.requests]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def stub():
    server = StubServer()
    server.route('POST', r'.*/oauth2/v2\.0/token', {'access_token': 'stub-token', 'expires_in': 3600, 'token_type': 'Bearer'})
    yield server
    server.close()


GUID = '11111111-2222-3333-4444-555555555555'
CONFIG = {'organization': 'org-example', 'tenant_id': GUID, 'client_id': GUID, 'client_secret': 'secret-1'}


@pytest.fixture
def conn(package):
    return importlib.import_module(package.__name__ + '.connections')


def test_defaults_unchanged_without_override_fields(conn):
    client = conn.AzureDevOpsClient(dict(CONFIG))
    assert client.org_base == 'https://dev.azure.com/org-example'
    assert client.vssps_base == 'https://vssps.dev.azure.com/org-example'
    assert client.vsaex_base == 'https://vsaex.dev.azure.com/org-example'
    assert client.audit_base == 'https://auditservice.dev.azure.com/org-example'
    assert client._token.authority == 'https://login.microsoftonline.com'
    blank = conn.AzureDevOpsClient({**CONFIG, 'auth_base_url': '', 'vssps_base_url': ' ', 'vsaex_base_url': None,
                                    'audit_base_url': ''})
    assert (blank.vssps_base, blank.vsaex_base, blank.audit_base) == (client.vssps_base, client.vsaex_base,
                                                                      client.audit_base)
    assert not blank._extra_hosts


def test_real_host_allow_list_still_refuses_other_hosts(conn):
    from connectors.core.connector import ConnectorError
    client = conn.AzureDevOpsClient(dict(CONFIG))
    with pytest.raises(ConnectorError, match='outside Azure DevOps'):
        client.request('GET', '/_apis/projects', base='https://example.com/org')


def test_operation_reaches_stub_server(package, stub):
    ops = importlib.import_module(package.__name__ + '.operations')
    stub.route('GET', r'/ado/org-example/_apis/projects', {'count': 1, 'value': [{'name': 'proj'}]})
    stub.route('GET', r'/vssps/org-example/_apis/graph/users', {'count': 0, 'value': []})
    config = {**CONFIG, 'server_url': stub.url + '/ado', 'auth_base_url': stub.url + '/login',
              'vssps_base_url': stub.url + '/vssps/'}
    assert ops.list_projects(config, {})['count'] == 1
    ops.list_users(config, {})
    paths = stub.paths()
    assert ('POST', '/login/%s/oauth2/v2.0/token' % GUID) in paths
    assert ('GET', '/ado/org-example/_apis/projects') in paths
    assert ('GET', '/vssps/org-example/_apis/graph/users') in paths


def test_error_from_stub_surfaces(package, stub):
    ops = importlib.import_module(package.__name__ + '.operations')
    stub.route('GET', r'/ado/org-example/_apis/projects', {'message': 'denied'}, status=403)
    config = {**CONFIG, 'server_url': stub.url + '/ado', 'auth_base_url': stub.url}
    with pytest.raises(Exception, match='403'):
        ops.list_projects(config, {})


@pytest.mark.parametrize('bad', ['ftp://host', 'http://user' + ':pw@host', 'http://host/?a=b', 'not a url'])
def test_malformed_override_rejected(conn, bad):
    from connectors.core.connector import ConnectorError
    with pytest.raises(ConnectorError):
        conn.AzureDevOpsClient({**CONFIG, 'vssps_base_url': bad})
