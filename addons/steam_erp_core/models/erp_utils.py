"""Shared configuration and HTTP/time utilities for STEAM ERP Core."""

from datetime import datetime, timezone
import logging
import os

import requests

_logger = logging.getLogger(__name__)


def utc_now_iso():
    """Return current UTC timestamp formatted as ISO-8601 string with Z suffix."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def get_internal_api_key():
    """Read shared internal service secret strictly from environment variables."""
    return os.environ.get('INTERNAL_SERVICE_SECRET') or os.environ.get('ODOO_API_KEY') or ''


def get_omnichannel_hub_url():
    """Return base URL for project-2-omnichannel-hub."""
    return (os.environ.get('OMNICHANNEL_HUB_URL') or 'http://omnichannel-hub:3000').rstrip('/')


def get_einvoice_base_url():
    """Return base URL for project-3a-einvoice-gateway."""
    return (os.environ.get('EINVOICE_BASE_URL') or 'http://einvoice-gateway:5001').rstrip('/')


def build_internal_headers(idempotency_key=None):
    """Build standard inter-service headers for REST calls."""
    headers = {'Content-Type': 'application/json'}
    api_key = get_internal_api_key()
    if api_key:
        headers['X-Internal-Api-Key'] = api_key
    if idempotency_key:
        headers['X-Idempotency-Key'] = idempotency_key
    return headers


def post_internal_json(url, payload, idempotency_key=None, timeout=10):
    """Send a best-effort JSON POST request to an internal microservice."""
    headers = build_internal_headers(idempotency_key=idempotency_key)
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        return response
    except requests.RequestException as exc:
        _logger.warning('Internal HTTP POST to %s failed: %s', url, exc)
        return None
