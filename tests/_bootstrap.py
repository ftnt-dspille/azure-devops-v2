"""Makes the connector importable outside FortiSOAR: a stub of the connectors SDK, and the hyphenated repo
directory registered as the package `adov2`. Used by tests/conftest.py and tools/capture_ado.py."""
from __future__ import annotations

import logging
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PACKAGE = "adov2"


class ConnectorError(Exception):
    pass


def install() -> None:
    if "connectors" not in sys.modules:
        connectors = types.ModuleType("connectors")
        connectors.__path__ = []
        core = types.ModuleType("connectors.core")
        core.__path__ = []
        mod = types.ModuleType("connectors.core.connector")

        class Connector:
            pass

        mod.ConnectorError = ConnectorError
        mod.get_logger = lambda name: logging.getLogger(name)
        mod.Connector = Connector
        core.connector = mod
        connectors.core = core
        sys.modules["connectors"] = connectors
        sys.modules["connectors.core"] = core
        sys.modules["connectors.core.connector"] = mod
    if PACKAGE not in sys.modules:
        pkg = types.ModuleType(PACKAGE)
        pkg.__path__ = [str(REPO)]
        sys.modules[PACKAGE] = pkg
