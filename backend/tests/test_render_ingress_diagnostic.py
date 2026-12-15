"""Development-only isolated ingress diagnostic safety tests."""
import logging
from fastapi.testclient import TestClient
import pytest
from app.jobs.run_render_ingress_diagnostic import (
    create_diagnostic_app, diagnostic_configuration, BUSINESS_VARS,
)

HOST = 'muse-dev-diagnostic.onrender.com'
TOKEN = 'synthetic-diagnostic-token-not-for-deployment-123456789'


def test_start_requires_explicit_mode_render_host_token_and_no_business_keys(monkeypatch):
    for name in BUSINESS_VARS | {'MUSE_INGRESS_DIAGNOSTIC_MODE',
                                  'MUSE_INGRESS_DIAGNOSTIC_TOKEN',
                                  'RENDER_EXTERNAL_HOSTNAME', 'PORT'}:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match='explicitly'):
        diagnostic_configuration()
    monkeypatch.setenv('MUSE_INGRESS_DIAGNOSTIC_MODE','development')
    monkeypatch.setenv('RENDER_EXTERNAL_HOSTNAME',HOST)
    monkeypatch.setenv('MUSE_INGRESS_DIAGNOSTIC_TOKEN',TOKEN)
    monkeypatch.setenv('PORT','10000')
    assert diagnostic_configuration() == (HOST,TOKEN,10000)
    monkeypatch.setenv('MUSE_PROXY_DATABASE_DSN','do-not-read-this-secret')
    with pytest.raises(RuntimeError, match='Remove all proxy business'):
        diagnostic_configuration()
    monkeypatch.delenv('MUSE_PROXY_DATABASE_DSN')
    monkeypatch.setenv('MUSE_DEVICE_ID','unexpected-device-context')
    with pytest.raises(RuntimeError, match='Remove all proxy business'):
        diagnostic_configuration()
    monkeypatch.delenv('MUSE_DEVICE_ID')
    monkeypatch.setenv('RENDER_EXTERNAL_HOSTNAME','production.example.com')
    with pytest.raises(RuntimeError, match='onrender.com'):
        diagnostic_configuration()


def test_only_health_and_token_guarded_metadata_no_sensitive_logs(caplog):
    app = create_diagnostic_app(HOST,TOKEN)
    with TestClient(app, base_url='http://'+HOST,
                    client=('192.0.2.54', 50000)) as client:
        health = client.get('/healthz',headers={'Cookie':'secret-cookie',
            'Authorization':'Bearer secret-jwt'})
        assert health.json() == {'status':'ok'}
        assert client.get('/v1/device/jobs/next',headers={'X-Diagnostic-Token':TOKEN}).status_code == 404
        assert client.get('/v1/meal-analysis/grants/abc',headers={'X-Diagnostic-Token':TOKEN}).status_code == 404
        assert client.post('/__diagnostics/ingress',headers={'X-Diagnostic-Token':TOKEN}).status_code == 404
        assert client.get('/__diagnostics/ingress').status_code == 403
        # No query parameters are accepted, even when a valid Header is present.
        assert client.get('/__diagnostics/ingress?token=synthetic-url-leak',
            headers={'X-Diagnostic-Token':TOKEN}).status_code == 400
        assert client.get('/__diagnostics/ingress?token=synthetic-url-leak').status_code == 400
        assert client.get('/__diagnostics/ingress',headers={'Host':'evil.example',
            'X-Diagnostic-Token':TOKEN}).status_code == 403
        assert client.request('GET','/__diagnostics/ingress',content=b'secret-body',
            headers={'X-Diagnostic-Token':TOKEN}).status_code == 413
        caplog.set_level(logging.INFO,logger='muse.ingress.diagnostic')
        response = client.get('/__diagnostics/ingress',headers={
            'X-Diagnostic-Token':TOKEN,
            'X-Forwarded-For':'1.2.3.4',
            'X-Forwarded-Proto':'https',
            'Cookie':'secret-cookie',
            'Authorization':'Bearer secret-jwt'})
        assert response.json() == {'peer':'192.0.2.54','host':HOST,
            'xfp_present':True,'xfp_count':1,'xfp_class':'https'}
        assert TOKEN not in response.text and TOKEN not in health.text
        assert 'secret-cookie' not in caplog.text
        assert 'secret-jwt' not in caplog.text
        assert TOKEN not in caplog.text
        assert 'secret-body' not in caplog.text
        assert '1.2.3.4' not in caplog.text


def test_spoofed_and_duplicate_forwarded_headers_never_change_peer(caplog):
    caplog.set_level(logging.INFO,logger='muse.ingress.diagnostic')
    with TestClient(create_diagnostic_app(HOST,TOKEN),base_url='http://'+HOST,
                    client=('198.51.100.9', 50000)) as client:
        missing = client.get('/__diagnostics/ingress',headers={'X-Diagnostic-Token':TOKEN})
        assert missing.json()['xfp_class'] == 'absent'
        spoofed = client.get('/__diagnostics/ingress',headers={
            'X-Diagnostic-Token':TOKEN,'X-Forwarded-Proto':'http',
            'X-Forwarded-For':'127.0.0.1'})
        assert spoofed.json()['peer'] == '198.51.100.9'
        assert spoofed.json()['xfp_class'] == 'http'
        duplicates = client.get('/__diagnostics/ingress',headers=[
            ('X-Diagnostic-Token',TOKEN),('X-Forwarded-Proto','https'),
            ('X-Forwarded-Proto','http')])
        assert duplicates.json()['xfp_present'] is True
        assert duplicates.json()['xfp_count'] == 2
        assert duplicates.json()['xfp_class'] == 'other'
        assert '127.0.0.1' not in caplog.text


def test_diagnostic_rate_limit_does_not_use_spoofed_forwarded_for():
    with TestClient(create_diagnostic_app(HOST,TOKEN),base_url='http://'+HOST,
                    client=('192.0.2.44',50000)) as client:
        for i in range(30):
            response = client.get('/__diagnostics/ingress',headers={
                'X-Diagnostic-Token':TOKEN,'X-Forwarded-For':f'203.0.113.{i+1}'})
            assert response.status_code == 200
        blocked = client.get('/__diagnostics/ingress',headers={
            'X-Diagnostic-Token':TOKEN,'X-Forwarded-For':'203.0.113.99'})
        assert blocked.status_code == 429
        assert blocked.headers['retry-after'] == '60'


def test_unknown_paths_never_load_business_state():
    with TestClient(create_diagnostic_app(HOST,TOKEN),base_url='http://'+HOST) as client:
        for path in ('/openapi.json','/docs','/rest/v1/meal_records',
                     '/storage/v1/object/meal-photos','/auth/v1/user'):
            assert client.get(path,headers={'X-Diagnostic-Token':TOKEN}).status_code == 404
