"""Render TLS ingress, health, CORS and request-boundary regressions (synthetic)."""
from uuid import uuid4
from fastapi.testclient import TestClient
import pytest
from app.api.muse_auth_api import create_app
from app.jobs.run_muse_proxy import build_app_from_environment, render_port
from app.services.muse_authorization import DeviceVerifier, MuseAuthorizationService, TicketDeriver
from test_muse_authorization import MockJobStore, TICKET_KEY, DEVICE_A, ACTION


def client_for(peer='10.8.0.5', rate=120):
    store = MockJobStore()
    service = MuseAuthorizationService(store, TicketDeriver(TICKET_KEY), {'muse-vm-dev'})
    verifier = DeviceVerifier({'muse-vm-dev': DEVICE_A}, store, clock=lambda: store.clock)
    app = create_app(service, verifier, {'https://pwa.example.test'},
        trusted_proxy_cidrs=('10.8.0.5/32',), external_hostname='dev-proxy.onrender.com',
        rate_limit_per_minute=rate)
    return store, TestClient(app, base_url='http://dev-proxy.onrender.com', client=(peer,50000))


def grant(client, *, headers=None, content=None):
    from json import dumps
    body = content if content is not None else dumps({
        'meal_id':str(uuid4()),'device_id':'muse-vm-dev','action':ACTION}).encode()
    return client.post('/v1/meal-analysis/grants', content=body,
        headers={'Authorization':'Bearer a-jwt','Origin':'https://pwa.example.test',
                 'Content-Type':'application/json', **(headers or {})})


def test_healthz_is_constant_and_no_db_or_secrets_leak():
    store, client = client_for(peer='192.0.2.1')
    try:
        response = client.get('/healthz', headers={'X-Forwarded-Proto':'http'})
        assert response.status_code == 200 and response.json() == {'status':'ok'}
        assert not any(word in response.text.lower() for word in ('database','secret','dsn','key'))
        assert client.get('/rest/v1/meal_records').status_code == 403
    finally: client.close()


def test_untrusted_forwarded_proto_never_upgrades_http_to_https():
    store, client = client_for(peer='192.0.2.1')
    try:
        assert grant(client, headers={'X-Forwarded-Proto':'https'}).status_code == 403
    finally: client.close()


def test_trusted_peer_requires_one_exact_https_proto_and_exact_host():
    store, client = client_for()
    try:
        assert grant(client).status_code == 403
        assert grant(client, headers={'X-Forwarded-Proto':'https,http'}).status_code == 403
        assert grant(client, headers={'X-Forwarded-Proto':'http'}).status_code == 403
        assert grant(client, headers={'X-Forwarded-Proto':'https', 'Host':'evil.onrender.com'}).status_code == 403
        assert grant(client, headers={'X-Forwarded-Proto':'https'}).status_code == 403
        # Last request reached the service, which rejects the unknown synthetic meal.
    finally: client.close()


def test_chunked_grant_body_limit_and_exact_cors():
    store, client = client_for()
    try:
        big = b'{' + b' ' * 65536 + b'}'
        response = grant(client, content=big,
            headers={'X-Forwarded-Proto':'https','Content-Length':''})
        assert response.status_code == 413 and store.jobs == {}
        oversized_get = client.request('GET','/v1/device/jobs/next',
            content=big,headers={'X-Forwarded-Proto':'https','Content-Length':''})
        assert oversized_get.status_code == 413
        allowed = client.options('/v1/meal-analysis/grants', headers={
            'Origin':'https://pwa.example.test','Access-Control-Request-Method':'POST',
            'X-Forwarded-Proto':'https'})
        assert allowed.headers.get('access-control-allow-origin') == 'https://pwa.example.test'
        denied = client.options('/v1/meal-analysis/grants', headers={
            'Origin':'https://evil.example','Access-Control-Request-Method':'POST',
            'X-Forwarded-Proto':'https'})
        assert denied.headers.get('access-control-allow-origin') is None
    finally: client.close()


def test_global_peer_limit_ignores_spoofed_forwarded_for():
    store, client = client_for(rate=2)
    try:
        for i in range(2):
            assert client.get('/v1/device/jobs/next',headers={
                'X-Forwarded-Proto':'https','X-Forwarded-For':f'203.0.113.{i+1}'}).status_code == 403
        blocked = client.get('/v1/device/jobs/next',headers={
            'X-Forwarded-Proto':'https','X-Forwarded-For':'203.0.113.99'})
        assert blocked.status_code == 429 and blocked.headers['retry-after'] == '60'
    finally: client.close()


def test_configuration_rejects_wildcard_trusted_peers():
    with pytest.raises(ValueError, match='exact'):
        store=MockJobStore()
        create_app(MuseAuthorizationService(store,TicketDeriver(TICKET_KEY),{'muse-vm-dev'}),
            DeviceVerifier({'muse-vm-dev':DEVICE_A},store),{'https://pwa.example.test'},
            trusted_proxy_cidrs=('0.0.0.0/0',))


def test_render_environment_fails_closed_before_database_or_listener(monkeypatch):
    monkeypatch.setenv('RENDER','true')
    monkeypatch.delenv('SUPABASE_URL',raising=False)
    with pytest.raises(RuntimeError,match='SUPABASE_URL'):
        build_app_from_environment()
    monkeypatch.setenv('SUPABASE_URL','https://jtkhpekamdwmodekufov.supabase.co')
    monkeypatch.setenv('MUSE_AUTH_ALLOWED_ORIGINS','https://pwa.example.test/path')
    with pytest.raises(RuntimeError,match='exact HTTPS'):
        build_app_from_environment()
    monkeypatch.setenv('MUSE_AUTH_ALLOWED_ORIGINS','https://pwa.example.test')
    monkeypatch.delenv('MUSE_TRUSTED_PROXY_CIDRS',raising=False)
    with pytest.raises(RuntimeError,match='MUSE_TRUSTED_PROXY_CIDRS'):
        build_app_from_environment()
    monkeypatch.setenv('MUSE_TRUSTED_PROXY_CIDRS','10.8.0.5/32')
    monkeypatch.setenv('RENDER_EXTERNAL_HOSTNAME','dev-proxy.onrender.com')
    monkeypatch.delenv('MUSE_PROXY_DATABASE_DSN',raising=False)
    with pytest.raises(RuntimeError,match='MUSE_PROXY_DATABASE_DSN'):
        build_app_from_environment()
    monkeypatch.setenv('MUSE_PROXY_DATABASE_DSN',
        'postgresql://muse_analysis_dev_login.jtkhpekamdwmodekufov:synthetic@aws-0-us-west-2.pooler.supabase.com:6543/postgres?sslmode=verify-full&sslrootcert=/etc/secrets/prod-ca-2021.crt')
    monkeypatch.setenv('MUSE_PROXY_DB_CA_PATH','/etc/secrets/prod-ca-2021.crt')
    with pytest.raises(RuntimeError,match='Session Pooler'):
        build_app_from_environment()


def test_port_environment(monkeypatch):
    monkeypatch.setenv('PORT','10000')
    assert render_port() == 10000
    for port in ('0','65536','10000anything','-1'):
        monkeypatch.setenv('PORT',port)
        with pytest.raises(RuntimeError,match='PORT'):
            render_port()
