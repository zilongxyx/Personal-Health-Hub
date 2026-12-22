"""Standalone proxy entrypoint; NEVER run on the Muse VM or in production unreviewed.

Deployment requires a separately provisioned least-privilege PostgreSQL LOGIN
member of muse_analysis_proxy, an HTTPS ingress, and independently managed
secrets. This module intentionally never reads backend SUPABASE_SECRET_KEY.
"""
import base64
from datetime import datetime
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import uvicorn
import psycopg
from psycopg.conninfo import conninfo_to_dict
from app.api.muse_auth_api import create_app
from app.services.muse_authorization import (
    DeviceApiKeyRecord, DeviceApiKeyVerifier, DeviceVerifier, MuseAuthorizationService,
    SupabaseUserClient, TicketDeriver,
)
from app.services.muse_store import PostgresJobStore


def load_device_api_key_records(raw: str, allowed_devices: set[str]) -> tuple[DeviceApiKeyRecord, ...]:
    """Strict Development secret config: digest + metadata, never plaintext keys."""
    def utc_epoch(value: str) -> int:
        if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value):
            raise ValueError('UTC second precision required')
        return int(datetime.fromisoformat(value[:-1] + '+00:00').timestamp())

    try:
        data = json.loads(raw)
        if not isinstance(data, list) or not 1 <= len(data) <= 16:
            raise ValueError('invalid device API Key list')
        records = []
        for item in data:
            if (not isinstance(item, dict) or set(item) !=
                {'key_id', 'device_id', 'sha256', 'not_before', 'expires_at', 'revoked'}
                or item['device_id'] not in allowed_devices):
                raise ValueError('invalid device API Key metadata')
            records.append(DeviceApiKeyRecord(item['key_id'], item['device_id'],
                item['sha256'], utc_epoch(item['not_before']),
                utc_epoch(item['expires_at']), item['revoked']))
        # Also validates unique IDs, digest uniqueness, time bounds and flags.
        DeviceApiKeyVerifier(tuple(records), _NoDeviceDatabase())
        return tuple(records)
    except (ValueError, TypeError, KeyError, OverflowError):
        # JSON/parser details can contain accidentally pasted plaintext secrets.
        raise RuntimeError('invalid Development device API Key digest config') from None


class _NoDeviceDatabase:
    """Construction-time validation only: never authenticates a request."""


def build_app_from_environment():
    def required(name: str) -> str:
        value = os.environ.get(name, '').strip()
        if not value:
            raise RuntimeError(f'{name} must be provided by the proxy secret manager')
        return value

    transport_mode = os.environ.get('MUSE_TRANSPORT_MODE', 'strict_https').strip()
    if transport_mode not in {'strict_https', 'edge_tls_only'}:
        raise RuntimeError('unknown MUSE_TRANSPORT_MODE')
    render_mode = os.environ.get('RENDER') == 'true'
    if transport_mode == 'edge_tls_only':
        if not render_mode:
            raise RuntimeError('edge_tls_only requires Render runtime')
        if os.environ.get('MUSE_DEPLOYMENT_ENV') != 'development':
            raise RuntimeError('edge_tls_only requires explicit Development environment')
        if 'MUSE_TRUSTED_PROXY_CIDRS' in os.environ:
            raise RuntimeError('edge_tls_only must not configure trusted proxy CIDRs')
        if not os.environ.get('PORT', '').strip():
            raise RuntimeError('edge_tls_only requires Render PORT')
        render_port()  # Validate before reading business secrets or opening DB.
    supabase_url = required('SUPABASE_URL')
    if render_mode and supabase_url.rstrip('/') != 'https://jtkhpekamdwmodekufov.supabase.co':
        raise RuntimeError('Render proxy is Development-only')
    origins = set(filter(None, (part.strip() for part in required('MUSE_AUTH_ALLOWED_ORIGINS').split(','))))
    if not origins:
        raise RuntimeError('explicit exact HTTPS PWA origins required')
    for origin in origins:
        target = urlsplit(origin)
        if (target.scheme != 'https' or not target.hostname or target.username or target.password
            or target.path not in (('',) if transport_mode == 'edge_tls_only' else ('', '/'))
            or target.query or target.fragment
            or (transport_mode == 'edge_tls_only' and target.port)):
            raise RuntimeError('explicit exact HTTPS PWA origins required')
    if render_mode:
        cidrs = (() if transport_mode == 'edge_tls_only' else tuple(filter(None,
            (part.strip() for part in required('MUSE_TRUSTED_PROXY_CIDRS').split(',')))))
        public_host = required('RENDER_EXTERNAL_HOSTNAME')
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com', public_host):
            raise RuntimeError('Render hostname must be an exact onrender.com host')
        dsn = required('MUSE_PROXY_DATABASE_DSN')
        try:
            params = conninfo_to_dict(dsn)
        except Exception:
            # libpq parse errors can echo a malformed credential-bearing DSN.
            raise RuntimeError('invalid Development Session Pooler DSN (details suppressed)') from None
        ca_path = required('MUSE_PROXY_DB_CA_PATH')
        if (params.get('host', '').endswith('.pooler.supabase.com') is False
            or params.get('port') != '5432' or params.get('dbname') != 'postgres'
            or params.get('user') != 'muse_analysis_dev_login.jtkhpekamdwmodekufov'
            or params.get('sslmode') != 'verify-full'
            or params.get('sslrootcert') != ca_path
            or not Path(ca_path).is_file()):
            raise RuntimeError('Render requires Development Session Pooler:5432 and verified CA')
    else:
        cidrs = ()
        public_host = None
        dsn = required('MUSE_PROXY_DATABASE_DSN')
    user_client = SupabaseUserClient(supabase_url,
                                     required('MUSE_AUTH_PUBLISHABLE_KEY'))
    deriver = TicketDeriver(base64.b64decode(required('MUSE_TICKET_SECRET_B64'), validate=True))
    raw_keys = json.loads(required('MUSE_DEVICE_KEYS_JSON'))
    if not isinstance(raw_keys, dict) or not raw_keys:
        raise RuntimeError('dedicated device keys required')
    keys = {device_id: base64.b64decode(encoded, validate=True)
            for device_id, encoded in raw_keys.items()}
    api_key_config = os.environ.get('MUSE_DEVICE_API_KEYS_JSON', '')
    if 'MUSE_DEVICE_API_KEYS_JSON' in os.environ and not api_key_config.strip():
        raise RuntimeError('device API Key digest config must not be empty')
    if api_key_config and not (render_mode and transport_mode == 'edge_tls_only'
                               and os.environ.get('MUSE_DEPLOYMENT_ENV') == 'development'):
        raise RuntimeError('device API Key mode is Development Render-only')
    records = load_device_api_key_records(api_key_config, set(keys)) if api_key_config else ()
    store = PostgresJobStore(user_client, dsn, deriver)
    # Render Development startup probe: verify-full connection, transaction role
    # rollback and device gate. Explicit operator opt-in is required before an
    # enabled test device may survive a Render Free cold start or redeployment.
    # Never print driver errors: they can contain private DSN data.
    device_test_mode = os.environ.get('MUSE_DEV_DEVICE_TEST_MODE', '')
    if device_test_mode not in {'', 'allow_enabled'}:
        raise RuntimeError('unknown Development device test mode')
    if render_mode and transport_mode == 'edge_tls_only':
        verify_development_startup(dsn, store, keys,
                                   allow_enabled=device_test_mode == 'allow_enabled')
    else:
        for device_id in keys:
            store.device_enabled(device_id)
    service = MuseAuthorizationService(store, deriver, set(keys))
    disabled = set(filter(None, (part.strip() for part in
        os.environ.get('MUSE_DISABLED_DEVICES', '').split(','))))
    verifier = DeviceVerifier(keys, store, disabled=disabled)
    api_keys = DeviceApiKeyVerifier(records, store, disabled=disabled) if records else None
    return create_app(service, verifier, origins, transport_mode=transport_mode,
                      trusted_proxy_cidrs=cidrs, external_hostname=public_host,
                      device_api_keys=api_keys)


def verify_development_startup(dsn: str, store: PostgresJobStore, keys: dict,
                               allow_enabled: bool = False) -> None:
    """Fail closed before binding; SELECT/SET LOCAL/ROLLBACK only, no live jobs.

    The client-to-Pooler TLS peer and hostname are checked by libpq verify-full.
    pg_stat_ssl describes the Pooler-to-Postgres leg and cannot prove that peer.
    """
    try:
        with psycopg.connect(dsn, connect_timeout=10) as connection:
            version, session, current = connection.execute(
                'select current_setting(%s)::integer, session_user, current_user',
                ('server_version_num',)).fetchone()
            if (version < 160000 or session != 'muse_analysis_dev_login'
                or current != session):
                raise RuntimeError('Development PostgreSQL version or login rejected')
            # A prior SELECT opened this transaction; SET LOCAL must not escape it.
            connection.execute('set local role muse_analysis_proxy')
            after = connection.execute(
                """select session_user, current_user,
                   has_function_privilege(current_user,
                     'public.muse_analysis_device_enabled(text)','EXECUTE'),
                   has_table_privilege(current_user,'public.analysis_grants','SELECT')""").fetchone()
            if after != (session, 'muse_analysis_proxy', True, False):
                raise RuntimeError('Development transaction role or ACL rejected')
            connection.rollback()
            if connection.execute('select session_user,current_user').fetchone() != (session, session):
                raise RuntimeError('Development transaction role did not reset')
            connection.rollback()
        # Existing adapter independently checks actual membership and effective ACL
        # on fresh Pooler connections. The default still blocks an enabled device;
        # allow_enabled is only an explicit opt-in for controlled VM testing.
        for device_id in keys:
            if store.device_enabled(device_id) and not allow_enabled:
                raise RuntimeError('Development device gate must remain disabled')
    except Exception:
        # Do not chain connection/driver errors: they can include DSN credentials.
        raise RuntimeError('Development Session Pooler startup self-check failed (details suppressed)') from None
    print('PASS: Development Pooler TLS, login, role rollback, ACL and device gate checked')


# Configure a trusted HTTPS reverse proxy / ASGI ingress before using this app.
# No server is started on import; Muse VM remains inbound-closed.
def render_port() -> int:
    raw = os.environ.get('PORT', '10000')
    if not raw.isdecimal() or not 1 <= int(raw) <= 65535:
        raise RuntimeError('invalid PORT')
    return int(raw)


if __name__ == '__main__':
    # Render terminates TLS; never expose a container TLS key. Do not let Uvicorn
    # rewrite the actual peer/scheme from client-supplied X-Forwarded-* headers.
    uvicorn.run(build_app_from_environment(), host='0.0.0.0', port=render_port(),
                access_log=False, proxy_headers=False)
