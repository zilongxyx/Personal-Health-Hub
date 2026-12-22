"""Offline synthetic platform-helper + real FastAPI transport integration."""
from io import BytesIO
from urllib.error import HTTPError, URLError
from uuid import uuid4
import json
import pytest
from fastapi.testclient import TestClient
from app.api.muse_auth_api import create_app
from app.jobs import muse_device_connector_client as connector
from app.jobs import muse_device_synthetic_client as scenarios
from app.services.muse_authorization import (
    DeviceApiKeyRecord, DeviceApiKeyVerifier, DeviceVerifier,
    MuseAuthorizationService, TicketDeriver,
)
from test_muse_authorization import MockJobStore, TICKET_KEY, DEVICE_A, MEAL_A, ACTION
import hashlib

KEY = 'K' * 64
PWA = 'https://pwa.example.test'


class Response:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, limit=2048): return json.dumps(self.payload).encode()[:limit]


class LocalOpener:
    def __init__(self, client):
        self.client, self.calls, self.fail_next = client, [], False
        self.on_health = None
        self.on_device_response = None
    def open(self, req, timeout):
        self.calls.append((req, timeout))
        if req.full_url.endswith('/healthz') and self.on_health:
            self.on_health()
        if self.fail_next:
            self.fail_next = False
            raise URLError('synthetic failure')
        response = self.client.request(req.get_method(), req.full_url,
            headers=dict(req.header_items()), content=req.data)
        if not req.full_url.endswith('/healthz') and self.on_device_response:
            self.on_device_response(response)
        if response.status_code >= 300:
            raise HTTPError(req.full_url,response.status_code,'synthetic',{},BytesIO(b''))
        return Response(response.status_code, response.json())


def setup():
    repo = MockJobStore()
    service = MuseAuthorizationService(repo, TicketDeriver(TICKET_KEY), {connector.DEVICE})
    hmac_device = DeviceVerifier({connector.DEVICE: DEVICE_A}, repo, clock=lambda: repo.clock)
    key_record = DeviceApiKeyRecord('test-v1', connector.DEVICE,
         hashlib.sha256(KEY.encode()).hexdigest(), repo.clock-10, repo.clock+3600)
    api_device = DeviceApiKeyVerifier((key_record,), repo, clock=lambda: repo.clock)
    app = create_app(service, hmac_device, {PWA}, transport_mode='edge_tls_only',
        external_hostname=connector.HOST, device_api_keys=api_device)
    client = TestClient(app, base_url='http://'+connector.HOST)
    opener = LocalOpener(client)
    injected = []
    def helper(req, credential_name, *, entry_name='access_token', allowed_hosts):
        injected.append((credential_name, tuple(allowed_hosts), entry_name))
        req.add_header('X-Muse-Device-Key', KEY)
    transport = connector.ConnectorTransport(helper, lambda resp: resp.payload,
        opener=opener, clock=lambda: repo.clock, nonce_factory=lambda: uuid4().hex,
        sleeper=lambda _: None)
    return repo, client, opener, injected, transport


def test_injected_only_into_exact_device_host_and_disabled_check(capsys):
    repo, client, opener, injected, transport = setup()
    with client:
        repo.disabled.add(connector.DEVICE)
        scenarios.run_disabled_check(connector.ORIGIN, connector.DEVICE, None,
                                      call=transport.signed)
        assert 'gate NOT proven' in capsys.readouterr().out
        assert injected == [(connector.CONNECTOR, (connector.HOST,), 'access_token')]
        assert opener.calls[0][0].full_url == connector.ORIGIN+'/healthz'
        assert not opener.calls[0][0].has_header('X-muse-device-key')
        assert not opener.calls[0][0].has_header('X-device-timestamp')
        assert opener.calls[0][1] == 75
        assert transport.missing_key(connector.ORIGIN,connector.DEVICE,None,'GET',
            '/v1/device/jobs/next')[0] == 403
        with pytest.raises(RuntimeError,match='destination or method denied'):
            transport.signed('https://evil.example', connector.DEVICE,None,'GET',
                '/v1/device/jobs/next')
        with pytest.raises(RuntimeError,match='destination or method denied'):
            transport.signed(connector.ORIGIN, connector.DEVICE,None,'POST',
                '/v1/meal-analysis/grants')
        with pytest.raises(RuntimeError,match='destination or method denied'):
            transport.signed(connector.ORIGIN, connector.DEVICE,None,'POST',
                '/v1/device/jobs/next')
        assert connector.NoRedirect().redirect_request(None,None,302,'',{},'https://evil.example') is None


def test_connector_real_routers_synthetic_result_once_and_replay(capsys):
    repo, client, opener, injected, transport = setup()
    with client:
        job = client.post('/v1/meal-analysis/grants',json={
            'meal_id':str(MEAL_A),'device_id':connector.DEVICE,'action':ACTION},
            headers={'Origin':PWA,'Authorization':'Bearer a-jwt'}).json()['job_id']
        scenarios.run_result_submit(connector.ORIGIN, connector.DEVICE, None, 30,
            call=transport.signed, negative=transport.missing_key)
        assert 'synthetic result submitted once' in capsys.readouterr().out
        assert repo.jobs[next(iter(repo.jobs))]['state'] == 'result_ready'
        assert transport.replay(connector.ORIGIN,connector.DEVICE,None,
                                '/v1/device/jobs/next') == (200,403)
        assert injected and all(pair[1] == (connector.HOST,) for pair in injected)
        assert all(req.full_url == connector.ORIGIN+'/healthz' or
                   req.full_url.startswith(connector.ORIGIN+'/v1/device/') for req,_ in opener.calls)


def test_render_cold_start_wakes_without_key_before_timestamp_and_nonce():
    repo, client, opener, injected, transport = setup()
    opener.on_health = lambda: setattr(repo, 'clock', repo.clock + 95)
    with client:
        assert transport.signed(connector.ORIGIN,connector.DEVICE,None,'GET',
                                '/v1/device/jobs/next')[0] == 200
        wake, device = (entry[0] for entry in opener.calls)
        assert wake.full_url == connector.ORIGIN + '/healthz'
        assert not wake.has_header('X-muse-device-key')
        assert not wake.has_header('X-device-nonce')
        assert device.get_header('X-device-timestamp') == str(repo.clock)
        assert device.get_header('X-device-nonce')
        assert injected == [(connector.CONNECTOR,(connector.HOST,),'access_token')]


def test_delayed_403_cannot_be_mislabeled_as_gate_rejection(capsys):
    repo, client, opener, injected, transport = setup()
    repo.disabled.add(connector.DEVICE)
    opener.on_device_response = lambda response: setattr(repo,'clock',repo.clock+61)
    with client, pytest.raises(RuntimeError,match='timestamp may have expired'):
        scenarios.run_disabled_check(connector.ORIGIN,connector.DEVICE,None,
                                      call=transport.signed)
    assert 'gate' not in capsys.readouterr().out.lower()


def test_healthz_failure_never_injects_or_mints_device_request():
    repo, client, opener, injected, transport = setup()
    original = opener.open
    opener.open = lambda req,timeout: (Response(503,{'status':'warming'})
        if req.full_url.endswith('/healthz') else original(req,timeout))
    with client, pytest.raises(RuntimeError,match='public healthz'):
        transport.signed(connector.ORIGIN,connector.DEVICE,None,'GET',
                         '/v1/device/jobs/next')
    assert not injected and not opener.calls and not repo.nonces


def test_idle_client_rewarms_before_next_device_request():
    repo, client, opener, injected, transport = setup()
    tick = [0.0]
    transport._monotonic = lambda: tick[0]
    with client:
        transport.signed(connector.ORIGIN,connector.DEVICE,None,'GET','/v1/device/jobs/next')
        tick[0] = 601.0
        transport.signed(connector.ORIGIN,connector.DEVICE,None,'GET','/v1/device/jobs/next')
    assert [req.full_url for req,_ in opener.calls].count(connector.ORIGIN+'/healthz') == 2


def test_retry_get_with_new_nonce_but_never_retry_post():
    repo, client, opener, injected, transport = setup()
    with client:
        transport.wake_without_credentials()
        assert len(opener.calls) == 1 and opener.calls[0][0].full_url.endswith('/healthz')
        opener.fail_next = True
        assert transport.signed(connector.ORIGIN,connector.DEVICE,None,'GET',
                                '/v1/device/jobs/next')[0] == 200
        assert opener.calls[1][0].get_header('X-device-nonce') != opener.calls[2][0].get_header('X-device-nonce')
        opener.fail_next = True
        assert transport.request(connector.ORIGIN,connector.DEVICE,None,'GET',
            '/v1/device/jobs/next',nonce='fixed_nonce_01234567890123456')[0] == 200
        assert opener.calls[3][0].get_header('X-device-nonce') != opener.calls[4][0].get_header('X-device-nonce')
        opener.fail_next = True
        with pytest.raises(RuntimeError,match='transport unavailable'):
            transport.signed(connector.ORIGIN,connector.DEVICE,None,'POST',
                             f'/v1/device/jobs/{uuid4()}/claim')
        assert len(opener.calls) == 6
