"""Synthetic-only HTTP boundary for the dedicated connector Header."""
from datetime import datetime, timezone
import hashlib
import json
import time
from uuid import uuid4
from fastapi.testclient import TestClient
import pytest
from app.api.muse_auth_api import create_app
from app.services.muse_authorization import (
    DeviceApiKeyRecord, DeviceApiKeyVerifier, DeviceVerifier,
    MuseAuthorizationService, TicketDeriver,
)
from app.jobs import run_muse_proxy
from app.jobs.run_muse_proxy import load_device_api_key_records
from test_muse_authorization import (
    MockJobStore, TICKET_KEY, DEVICE_A, MEAL_A, MEAL_B, ACTION, signed_request,
)

KEY = 'K' * 64  # Synthetic, never a real connector secret.
HOST = 'https://proxy.example.test'
PWA = 'https://pwa.example.test'
DEVICE = 'muse-vm-dev'


def record(**kwargs):
    return DeviceApiKeyRecord('test-v1', DEVICE, hashlib.sha256(KEY.encode()).hexdigest(),
                              999990, 1003600, **kwargs)


def setup(api_mode=True):
    store = MockJobStore()
    service = MuseAuthorizationService(store, TicketDeriver(TICKET_KEY), {DEVICE})
    hmac_device = DeviceVerifier({DEVICE: DEVICE_A}, store, clock=lambda: store.clock)
    api_device = DeviceApiKeyVerifier((record(),), store, clock=lambda: store.clock) if api_mode else None
    app = create_app(service, hmac_device, {PWA}, device_api_keys=api_device)
    return store, TestClient(app, base_url=HOST)


def device_call(client, store, method='GET', path='/v1/device/jobs/next', *, key=KEY,
                device=DEVICE, nonce=None, timestamp=None, extra=None, body=None):
    headers = {'X-Device-Id': device,
               'X-Device-Timestamp': str(store.clock if timestamp is None else timestamp),
               'X-Device-Nonce': nonce or uuid4().hex}
    if key is not None:
        headers['X-Muse-Device-Key'] = key
    headers.update(extra or {})
    return client.request(method, path, headers=headers, json=body)


def owner_issue(client, meal=MEAL_A, jwt='a-jwt'):
    return client.post('/v1/meal-analysis/grants',
                       headers={'Origin': PWA, 'Authorization': 'Bearer ' + jwt},
                       json={'meal_id': str(meal), 'device_id': DEVICE, 'action': ACTION})


def test_api_key_endpoint_auth_failures_are_not_downgraded():
    store, client = setup()
    with client:
        assert device_call(client, store, key=None).status_code == 403
        assert device_call(client, store, key='X'*64).status_code == 403
        assert device_call(client, store, device='muse-other').status_code == 403
        assert device_call(client, store, timestamp=store.clock-61).status_code == 403
        assert device_call(client, store, extra={'X-Device-Signature': 'a'*64}).status_code == 403
        assert device_call(client, store, extra={'Authorization': 'Bearer a-jwt'}).status_code == 403
        duplicate = [('X-Device-Id', DEVICE), ('X-Device-Timestamp',str(store.clock)),
                     ('X-Device-Nonce',uuid4().hex), ('X-Muse-Device-Key',KEY),
                     ('X-Muse-Device-Key',KEY)]
        assert client.get('/v1/device/jobs/next', headers=duplicate).status_code == 403
        # A valid JWT cannot rescue an invalid or mixed device credential.
        assert not store.nonces
        assert device_call(client, store).status_code == 200


def test_disabled_gate_and_unsupported_mode():
    store, client = setup(api_mode=False)
    with client:
        assert device_call(client, store).status_code == 403
        assert signed_request(client, store, 'GET', '/v1/device/jobs/next').status_code == 200
    store, client = setup()
    store.disabled.add(DEVICE)
    with client:
        assert device_call(client, store).status_code == 403
        assert not store.nonces


def test_expired_and_revoked_key_rejected_by_http_routes():
    store, client = setup()
    store.clock = 1003600
    with client:
        assert device_call(client, store).status_code == 403
    store = MockJobStore()
    service = MuseAuthorizationService(store, TicketDeriver(TICKET_KEY), {DEVICE})
    hmac_device = DeviceVerifier({DEVICE: DEVICE_A}, store, clock=lambda: store.clock)
    revoked = DeviceApiKeyVerifier((record(revoked=True),), store, clock=lambda: store.clock)
    client = TestClient(create_app(service, hmac_device, {PWA}, device_api_keys=revoked),base_url=HOST)
    with client:
        assert device_call(client, store).status_code == 403
        assert signed_request(client, store, 'GET', '/v1/device/jobs/next').status_code == 200


def test_nonce_replay_and_jwt_separation():
    store, client = setup()
    nonce = uuid4().hex
    with client:
        assert device_call(client, store, nonce=nonce).status_code == 200
        assert device_call(client, store, nonce=nonce).status_code == 403
        payload = {'meal_id': str(MEAL_A), 'device_id': DEVICE, 'action': ACTION}
        assert client.post('/v1/meal-analysis/grants', json=payload, headers={
            'Origin': PWA, 'X-Muse-Device-Key': KEY}).status_code in (401, 403)
        assert client.post('/v1/meal-analysis/grants', json=payload, headers={
            'Origin': PWA, 'Authorization': 'Bearer '+KEY}).status_code == 403
        assert client.post('/v1/meal-analysis/grants', json=payload, headers={
            'Origin': PWA, 'Authorization': 'Bearer a-jwt',
            'X-Muse-Device-Key': KEY}).status_code == 403
        assert owner_issue(client).status_code == 201


def test_synthetic_claim_submit_cross_owner_and_revoke():
    store, client = setup()
    with client:
        job = owner_issue(client).json()['job_id']
        path = '/v1/device/jobs/next'
        assert device_call(client, store, path=path).json()['job_id'] == job
        claim_path = f'/v1/device/jobs/{job}/claim'
        claim = device_call(client, store, 'POST', claim_path)
        assert claim.status_code == 200
        assert device_call(client, store, 'POST', claim_path).status_code == 403
        execution = claim.json()['execute_id']
        access = f'/v1/device/jobs/{job}/executions/{execution}/access'
        assert device_call(client, store, path=access).status_code == 200
        candidate = {'execute_id': execution, 'candidate': {
            'foods': [{'food_name':'synthetic oats', 'calories':1,
                       'protein':0, 'carbs':0, 'fat':0}], 'summary':'synthetic only'}}
        result_path = f'/v1/device/jobs/{job}/result'
        assert device_call(client, store, 'POST', result_path, body=candidate).status_code == 200
        assert device_call(client, store, 'POST', result_path, body=candidate).status_code == 403
        owner_status = f'/v1/meal-analysis/grants/{job}'
        assert client.get(owner_status, headers={'Origin':PWA,
            'Authorization':'Bearer b-jwt'}).status_code == 404
        assert client.get(owner_status, headers={'Origin':PWA,
            'Authorization':'Bearer a-jwt'}).json()['candidate']['foods'][0]['food_name'] == 'synthetic oats'
        # A separate still-claimed grant is revocable by its owner, not another user.
        other = owner_issue(client).json()['job_id']
        second = device_call(client, store, 'POST', f'/v1/device/jobs/{other}/claim').json()
        assert client.delete(f'/v1/meal-analysis/grants/{other}',headers={'Origin':PWA,
            'Authorization':'Bearer b-jwt'}).status_code == 403
        assert client.delete(f'/v1/meal-analysis/grants/{other}',headers={'Origin':PWA,
            'Authorization':'Bearer a-jwt'}).status_code == 200
        assert device_call(client, store, path=f'/v1/device/jobs/{other}/executions/{second["execute_id"]}/access').status_code == 403
        assert store.official_meals == {MEAL_A: store.users['a-jwt'], MEAL_B: store.users['b-jwt']}


def test_render_starts_with_digest_only_and_rejects_empty_config(monkeypatch):
    from test_muse_edge_tls import render_env, HOST as EDGE_HOST
    render_env(monkeypatch)
    repo = MockJobStore()
    repo.clock = int(time.time())
    fmt = lambda moment: datetime.fromtimestamp(moment, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    monkeypatch.setattr(run_muse_proxy.Path,'is_file',lambda path: True)
    monkeypatch.setattr(run_muse_proxy,'PostgresJobStore',lambda *args: repo)
    raw = json.dumps([{'key_id':'dev-v1','device_id':DEVICE,
        'sha256':hashlib.sha256(KEY.encode()).hexdigest(),
        'not_before':fmt(repo.clock-10),'expires_at':fmt(repo.clock+3600),
        'revoked':False}])
    monkeypatch.setenv('MUSE_DEVICE_API_KEYS_JSON',raw)
    app = run_muse_proxy.build_app_from_environment()
    with TestClient(app,base_url='http://'+EDGE_HOST) as client:
        assert device_call(client,repo).status_code == 200
    monkeypatch.setenv('MUSE_DEVICE_API_KEYS_JSON','')
    with pytest.raises(RuntimeError,match='must not be empty'):
        run_muse_proxy.build_app_from_environment()
    monkeypatch.setenv('MUSE_DEVICE_API_KEYS_JSON',raw)
    monkeypatch.setenv('MUSE_DEPLOYMENT_ENV','production')
    with pytest.raises(RuntimeError,match='Development'):
        run_muse_proxy.build_app_from_environment()


def test_digest_config_strict_and_no_plaintext():
    valid = json.dumps([{'key_id':'dev-v1','device_id':DEVICE,
        'sha256': hashlib.sha256(KEY.encode()).hexdigest(),
        'not_before':'2026-12-22T00:00:00Z','expires_at':'2026-12-29T00:00:00Z',
        'revoked':False}])
    assert len(load_device_api_key_records(valid,{DEVICE})) == 1
    for bad in (valid.replace('"sha256"', '"key"'),
                valid.replace(DEVICE, 'other-device'),
                valid.replace('00:00:00Z', '00:00:00'),
                valid.replace('false','"false"')):
        with pytest.raises(RuntimeError, match='invalid Development device API Key digest config'):
            load_device_api_key_records(bad,{DEVICE})
