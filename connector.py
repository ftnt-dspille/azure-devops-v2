"""
Copyright start
MIT License
Copyright (c) 2026 Fortinet Inc
Copyright end
"""

import json

from connectors.core.connector import Connector, ConnectorError, get_logger

from .operations import OPERATIONS, check_health as _check_health
from .pickers import unpick_params
from .typed import OPERATION_MODELS

logger = get_logger('azure-devops-v2')


JSON_FIELDS = ('fields', 'variables', 'query_params', 'payload', 'files')


def _clean(params: dict) -> dict:
    """Empty form fields are absent fields: a playbook that passes '' for an optional value means 'not set'.
    JSON form fields arrive as text and are parsed here; `payload` may be any JSON value, else it stays text."""
    cleaned = {key: value for key, value in (params or {}).items() if value not in ('', None)}
    for key in JSON_FIELDS:
        value = cleaned.get(key)
        if isinstance(value, str):
            try:
                cleaned[key] = json.loads(value)
            except ValueError:
                if key != 'payload':
                    raise ConnectorError('%s must be a JSON object' % key)
    return cleaned


class AzureDevOpsV2(Connector):
    def execute(self, config, operation, params, **kwargs):
        handler = OPERATIONS.get(operation)
        if handler is None:
            raise ConnectorError('Unsupported operation: %s' % operation)
        cleaned = _clean(unpick_params(params))
        model_in, _ = OPERATION_MODELS[operation]
        try:
            validated = model_in.model_validate(cleaned)
        except Exception as error:
            first = str(error).splitlines()
            raise ConnectorError('Invalid input for %s: %s' % (operation, first[-1] if first else error))
        try:
            return handler(config or {}, validated.model_dump(exclude_none=True) | {
                k: v for k, v in cleaned.items() if k not in model_in.model_fields})
        except ConnectorError:
            raise
        except Exception as error:
            logger.error(str(error))
            raise ConnectorError(str(error))

    def check_health(self, config):
        try:
            return _check_health(config or {})
        except ConnectorError:
            raise
        except Exception as error:
            logger.error(str(error))
            raise ConnectorError(str(error))
