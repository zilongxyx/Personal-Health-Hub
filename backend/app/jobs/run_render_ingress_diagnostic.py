"""Standalone, Development-only Render ingress diagnostic; NO proxy business imports.

This module never imports DB, Supabase, device authorization or ticket modules.
Only a dedicated, temporary diagnostic token is read. Do not share this service
with proxy secrets or start its business entrypoint during diagnostic deployment.
"""
import logging
import os
import re
import secrets
from collections import defaultdict, deque
from ipaddress import ip_address
from threading import Lock
from time import monotonic

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

LOG = logging.getLogger('muse.ingress.diagnostic')
HOST = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com$')
SAFE_HOST = re.compile(r'^[a-zA-Z0-9.:-]{1,255}$')
BUSINESS_VARS = frozenset({
    'MUSE_PROXY_DATABASE_DSN', 'MUSE_PROXY_DB_CA_PATH', 'MUSE_TICKET_SECRET_B64',
    'MUSE_DEVICE_KEYS_JSON', 'MUSE_AUTH_PUBLISHABLE_KEY', 'SUPABASE_URL',
    'SUPABASE_SECRET_KEY', 'SUPABASE_SERVICE_ROLE_KEY', 'DATABASE_URL',
    'POSTGRES_PASSWORD', 'MUSE_DEVICE_HMAC_KEY_B64', 'MUSE_PROXY_URL',
    'MUSE_AUTH_ALLOWED_ORIGINS', 'MUSE_DISABLED_DEVICES',
    'MUSE_TRUSTED_PROXY_CIDRS',
})


def diagnostic_configuration() -> tuple[str, str, int]:
    if os.environ.get('MUSE_INGRESS_DIAGNOSTIC_MODE') != 'development':
        raise RuntimeError('Development diagnostic mode must be explicitly enabled')
    if any(name in os.environ for name in BUSINESS_VARS) or any(
        name.startswith(('MUSE_', 'SUPABASE_', 'POSTGRES_', 'DATABASE_'))
        and name not in {'MUSE_INGRESS_DIAGNOSTIC_MODE', 'MUSE_INGRESS_DIAGNOSTIC_TOKEN'}
        for name in os.environ
    ):
        raise RuntimeError('Remove all proxy business configuration before diagnosis')
    host = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '')
    if not HOST.fullmatch(host):
        raise RuntimeError('Exact Render onrender.com host required')
    token = os.environ.get('MUSE_INGRESS_DIAGNOSTIC_TOKEN', '')
    if not 32 <= len(token) <= 256 or not token.isascii() or any(c.isspace() for c in token):
        raise RuntimeError('Independent temporary diagnostic token required')
    raw_port = os.environ.get('PORT', '10000')
    if not raw_port.isdecimal() or not 1 <= int(raw_port) <= 65535:
        raise RuntimeError('Invalid diagnostic PORT')
    return host, token, int(raw_port)


def create_diagnostic_app(host: str, token: str) -> FastAPI:
    if not HOST.fullmatch(host) or len(token) < 32:
        raise ValueError('Invalid isolated diagnostic configuration')
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    attempts: dict[str, deque[float]] = defaultdict(deque)
    lock = Lock()

    @app.middleware('http')
    async def restrict(request: Request, call_next):
        if request.url.path == '/healthz' and request.method in ('GET', 'HEAD'):
            return await call_next(request)
        if request.url.path != '/__diagnostics/ingress' or request.method != 'GET':
            return JSONResponse({'detail': 'not found'}, status_code=404)
        # The ephemeral token must only travel in X-Diagnostic-Token, never a URL.
        if request.scope.get('query_string'):
            return JSONResponse({'detail': 'query denied'}, status_code=400)
        if request.headers.getlist('host') != [host]:
            return JSONResponse({'detail': 'host denied'}, status_code=403)
        supplied = request.headers.get('x-diagnostic-token', '')
        if not secrets.compare_digest(supplied, token):
            return JSONResponse({'detail': 'diagnostic access denied'}, status_code=403)
        peer_raw = request.client.host if request.client else ''
        try:
            peer = str(ip_address(peer_raw))  # Never trust X-Forwarded-For for peer.
        except ValueError:
            return JSONResponse({'detail': 'invalid peer'}, status_code=403)
        now = monotonic()
        with lock:
            if peer not in attempts and len(attempts) >= 256:
                for key in list(attempts):
                    if not attempts[key] or attempts[key][-1] <= now - 60:
                        attempts.pop(key, None)
                if len(attempts) >= 256:
                    return JSONResponse({'detail': 'rate limited'}, status_code=429,
                                        headers={'Retry-After': '60'})
            recent = attempts[peer]
            while recent and recent[0] <= now - 60:
                recent.popleft()
            if len(recent) >= 30:
                return JSONResponse({'detail': 'rate limited'}, status_code=429,
                                    headers={'Retry-After': '60'})
            recent.append(now)
        # Only authenticated operators can trigger body streaming; no body is
        # accepted or logged. Render edge/request timeouts remain necessary.
        declared = request.headers.get('content-length', '')
        if declared and (not declared.isdecimal() or int(declared) != 0):
            return JSONResponse({'detail': 'body denied'}, status_code=413)
        async for chunk in request.stream():
            if chunk:
                return JSONResponse({'detail': 'body denied'}, status_code=413)
        return await call_next(request)

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        return {'status': 'ok'}

    @app.get('/__diagnostics/ingress', include_in_schema=False)
    def ingress(request: Request):
        try:
            peer = str(ip_address(request.client.host if request.client else ''))
        except ValueError:
            peer = '[invalid-peer]'
        raw_host = request.headers.get('host', '')
        safe_host = raw_host if SAFE_HOST.fullmatch(raw_host) else '[invalid-host]'
        values = request.headers.getlist('x-forwarded-proto')
        # Never log raw header values; commas imply a forwarded chain, not a single value.
        category = values[0] if len(values) == 1 and values[0] in ('https', 'http') else 'other'
        if not values:
            category = 'absent'
        result = {'peer': peer, 'host': safe_host,
                  'xfp_present': bool(values), 'xfp_count': len(values),
                  'xfp_class': category}
        LOG.info('ingress peer=%s host=%s xfp_present=%s xfp_count=%s xfp_class=%s',
                 peer, safe_host, bool(values), len(values), category)
        return result

    return app


def main():
    host, token, port = diagnostic_configuration()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    # Do not pass * / proxy_headers=True: actual TCP peer must remain visible.
    uvicorn.run(create_diagnostic_app(host, token), host='0.0.0.0', port=port,
                proxy_headers=False, access_log=False, log_level='warning')


if __name__ == '__main__':
    main()
