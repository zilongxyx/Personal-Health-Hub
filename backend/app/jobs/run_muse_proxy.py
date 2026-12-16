"""Standalone proxy entrypoint; NEVER run on the Muse VM or in production unreviewed.

Deployment requires a separately provisioned least-privilege PostgreSQL LOGIN
member of muse_analysis_proxy, an HTTPS ingress, and independently managed
secrets. This module intentionally never reads backend SUPABASE_SECRET_KEY.
"""
import base64
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import uvicorn
from psycopg.conninfo import conninfo_to_dict
from app.api.muse_auth_api import create_app
from app.services.muse_authorization import (
    DeviceVerifier, MuseAuthorizationService, SupabaseUserClient, TicketDeriver,
)
from app.services.muse_store import PostgresJobStore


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
        params = conninfo_to_dict(dsn)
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
    store = PostgresJobStore(user_client, dsn, deriver)
    # Fail closed before binding a listener if TLS, role membership or the durable
    # device gate is unavailable. False means intentionally disabled, not failure.
    for device_id in keys:
        store.device_enabled(device_id)
    service = MuseAuthorizationService(store, deriver, set(keys))
    verifier = DeviceVerifier(keys, store,
        disabled=set(filter(None, (part.strip() for part in os.environ.get('MUSE_DISABLED_DEVICES', '').split(',')))))
    return create_app(service, verifier, origins, transport_mode=transport_mode,
                      trusted_proxy_cidrs=cidrs, external_hostname=public_host)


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
