"""Synthetic-only Render edge TLS mode: transport headers never authenticate."""
import base64
import hashlib
import hmac
import json
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.api.muse_auth_api import create_app
from app.jobs import run_muse_proxy
from app.services.muse_authorization import DeviceVerifier, MuseAuthorizationService, TicketDeriver
from test_muse_authorization import (
    MockJobStore, MEAL_A, MEAL_B, DEVICE_A, TICKET_KEY, ACTION, signed_request,
)

HOST = 'muse-dev.onrender.com'
PWA = 'https://pwa.example.test'


def edge_client(rate=120, peer='127.0.0.1'):
    store = MockJobStore()
    service = MuseAuthorizationService(store, TicketDeriver(TICKET_KEY), {'muse-vm-dev'})
    verifier = DeviceVerifier({'muse-vm-dev': DEVICE_A}, store, clock=lambda: store.clock)
    app = create_app(service, verifier, {PWA}, transport_mode='edge_tls_only',
                     external_hostname=HOST, rate_limit_per_minute=rate)
    return store, TestClient(app, base_url='http://' + HOST, client=(peer, 50000))


def grant(client, jwt='a-jwt', origin=PWA, **extra):
    headers = {'Authorization':'Bearer '+jwt, 'Origin':origin, **extra}
    return client.post('/v1/meal-analysis/grants',
        json={'meal_id':str(MEAL_A if jwt != 'b-jwt' else MEAL_B),
              'device_id':'muse-vm-dev','action':ACTION}, headers=headers)


def render_env(monkeypatch):
    for key in ('MUSE_TRANSPORT_MODE','MUSE_DEPLOYMENT_ENV','RENDER',
                'RENDER_EXTERNAL_HOSTNAME','SUPABASE_URL','MUSE_AUTH_ALLOWED_ORIGINS',
                'MUSE_TRUSTED_PROXY_CIDRS','PORT','MUSE_PROXY_DATABASE_DSN',
                'MUSE_PROXY_DB_CA_PATH','MUSE_AUTH_PUBLISHABLE_KEY',
                'MUSE_TICKET_SECRET_B64','MUSE_DEVICE_KEYS_JSON',
                 'MUSE_DEV_DEVICE_TEST_MODE','MUSE_DEVICE_API_KEYS_JSON'):
        monkeypatch.delenv(key, raising=False)
    config = {'MUSE_TRANSPORT_MODE':'edge_tls_only','MUSE_DEPLOYMENT_ENV':'development',
        'RENDER':'true','RENDER_EXTERNAL_HOSTNAME':HOST,'PORT':'10000',
        'SUPABASE_URL':'https://jtkhpekamdwmodekufov.supabase.co',
        'MUSE_AUTH_ALLOWED_ORIGINS':PWA,
        'MUSE_PROXY_DATABASE_DSN':'postgresql://muse_analysis_dev_login.jtkhpekamdwmodekufov:synthetic@aws-0-us-west-2.pooler.supabase.com:5432/postgres?sslmode=verify-full&sslrootcert=/etc/secrets/prod-ca-2021.crt',
        'MUSE_PROXY_DB_CA_PATH':'/etc/secrets/prod-ca-2021.crt',
        'MUSE_AUTH_PUBLISHABLE_KEY':'synthetic-publishable',
        'MUSE_TICKET_SECRET_B64':base64.b64encode(TICKET_KEY).decode(),
        'MUSE_DEVICE_KEYS_JSON':json.dumps({'muse-vm-dev':base64.b64encode(DEVICE_A).decode()})}
    for key, value in config.items(): monkeypatch.setenv(key,value)
    monkeypatch.setattr(run_muse_proxy, 'verify_development_startup', lambda *args, **kwargs: None)
    return config


def test_development_startup_checks_transaction_rollback_and_disabled_gate(monkeypatch, capsys):
    class FakeConnection:
        def __init__(self):
            self.role = 'muse_analysis_dev_login'
            self.rollbacks = 0
            self.statements = []
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=None):
            self.statements.append((sql, params))
            if sql == 'set local role muse_analysis_proxy':
                self.role = 'muse_analysis_proxy'
            return self
        def fetchone(self):
            sql = self.statements[-1][0]
            if 'server_version_num' in str(self.statements[-1][1]):
                return (160000, 'muse_analysis_dev_login', self.role)
            if 'has_function_privilege' in sql:
                return ('muse_analysis_dev_login', self.role, True, False)
            return ('muse_analysis_dev_login', self.role)
        def rollback(self):
            self.rollbacks += 1
            self.role = 'muse_analysis_dev_login'
    connection = FakeConnection()
    calls = []
    def connect(dsn, connect_timeout):
        calls.append((dsn, connect_timeout))
        return connection
    monkeypatch.setattr(run_muse_proxy.psycopg, 'connect', connect)
    class Disabled:
        def device_enabled(self, device_id):
            calls.append(device_id)
            return False
    run_muse_proxy.verify_development_startup('synthetic-secret', Disabled(), {'muse-vm-dev': b'key'})
    assert connection.rollbacks == 2
    assert connection.statements[0][1] == ('server_version_num',)
    assert connection.statements[1][0] == 'set local role muse_analysis_proxy'
    assert calls == [('synthetic-secret', 10), 'muse-vm-dev']
    assert 'synthetic-secret' not in capsys.readouterr().out


def test_invalid_pooler_dsn_is_redacted_before_connect(monkeypatch):
    render_env(monkeypatch)
    monkeypatch.setenv('MUSE_PROXY_DATABASE_DSN', 'postgresql://private-token:private-secret@bad host')
    with pytest.raises(RuntimeError, match='details suppressed') as error:
        run_muse_proxy.build_app_from_environment()
    assert 'private-secret' not in str(error.value)
    assert error.value.__cause__ is None


def test_development_startup_fails_closed_and_redacts_connection_error(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('private-dsn')
    monkeypatch.setattr(run_muse_proxy.psycopg, 'connect', broken)
    with pytest.raises(RuntimeError, match='details suppressed') as error:
        run_muse_proxy.verify_development_startup('private-dsn', None, {'muse-vm-dev': b'key'})
    assert 'private-dsn' not in str(error.value)
    assert error.value.__cause__ is None


@pytest.mark.parametrize('version,login,rolled_back', [
    (150000, 'muse_analysis_dev_login', True),
    (160000, 'wrong_login', True),
    (160000, 'muse_analysis_dev_login', False),
])
def test_development_startup_rejects_version_login_or_role_leak(monkeypatch, version, login, rolled_back):
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=None):
            self.sql = sql
            self.params = params
            return self
        def fetchone(self):
            if self.params == ('server_version_num',):
                return (version, login, login)
            if 'has_function_privilege' in self.sql:
                return (login, 'muse_analysis_proxy', True, False)
            return (login, login if rolled_back else 'muse_analysis_proxy')
        def rollback(self): pass
    monkeypatch.setattr(run_muse_proxy.psycopg, 'connect', lambda *a, **k: Connection())
    with pytest.raises(RuntimeError, match='self-check failed'):
        run_muse_proxy.verify_development_startup('synthetic', None, {'muse-vm-dev': b'key'})


def test_development_startup_refuses_enabled_gate(monkeypatch):
    class Disabled:
        def device_enabled(self, device_id): return True
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=None):
            self.sql = sql
            self.params = params
            return self
        def fetchone(self):
            if self.params == ('server_version_num',): return (160000, 'muse_analysis_dev_login', 'muse_analysis_dev_login')
            if 'has_function_privilege' in self.sql: return ('muse_analysis_dev_login', 'muse_analysis_proxy', True, False)
            return ('muse_analysis_dev_login', 'muse_analysis_dev_login')
        def rollback(self): pass
    monkeypatch.setattr(run_muse_proxy.psycopg, 'connect', lambda *a, **k: Connection())
    with pytest.raises(RuntimeError, match='self-check failed'):
        run_muse_proxy.verify_development_startup('synthetic', Disabled(), {'muse-vm-dev': b'key'})
    # A Render Free cold start must remain possible after a separately approved
    # operator enables the gate for controlled synthetic VM tests.
    run_muse_proxy.verify_development_startup('synthetic', Disabled(),
                                              {'muse-vm-dev': b'key'}, allow_enabled=True)


def test_device_test_mode_requires_exact_operator_opt_in(monkeypatch):
    render_env(monkeypatch)
    monkeypatch.setattr(run_muse_proxy.Path, 'is_file', lambda path: True)
    monkeypatch.setattr(run_muse_proxy, 'PostgresJobStore', lambda *args: MockJobStore())
    monkeypatch.setenv('MUSE_DEV_DEVICE_TEST_MODE', 'true')
    with pytest.raises(RuntimeError, match='unknown Development device test mode'):
        run_muse_proxy.build_app_from_environment()


def test_edge_start_requires_render_dev_host_port_origin_and_rejects_wildcard(monkeypatch):
    cfg = render_env(monkeypatch)
    mock = MockJobStore()
    monkeypatch.setattr(run_muse_proxy.Path,'is_file',lambda path: path.name=='prod-ca-2021.crt')
    monkeypatch.setattr(run_muse_proxy,'PostgresJobStore',lambda *args: mock)
    app = run_muse_proxy.build_app_from_environment()
    with TestClient(app,base_url='http://'+HOST,client=('127.0.0.1', 50000)) as client:
        assert client.get('/v1/device/jobs/next').status_code == 403
        assert client.get('/v1/meal-analysis/grants/'+str(uuid4())).status_code == 401
    for name, value in [('RENDER',None),('MUSE_DEPLOYMENT_ENV',None),
                        ('RENDER_EXTERNAL_HOSTNAME',None),('PORT',None),('PORT','0'),
                        ('SUPABASE_URL','https://other.supabase.co'),
                        ('MUSE_AUTH_ALLOWED_ORIGINS','http://pwa.example.test')]:
        previous = cfg[name]
        if value is None: monkeypatch.delenv(name)
        else: monkeypatch.setenv(name,value)
        with pytest.raises((RuntimeError,ValueError)):
            run_muse_proxy.build_app_from_environment()
        monkeypatch.setenv(name,previous)
    monkeypatch.setenv('MUSE_TRUSTED_PROXY_CIDRS','0.0.0.0/0')
    with pytest.raises(RuntimeError,match='must not configure'):
        run_muse_proxy.build_app_from_environment()
    monkeypatch.delenv('MUSE_TRUSTED_PROXY_CIDRS')
    monkeypatch.setenv('MUSE_TRANSPORT_MODE','insecure')
    with pytest.raises(RuntimeError,match='unknown MUSE_TRANSPORT_MODE'):
        run_muse_proxy.build_app_from_environment()
    with pytest.raises(ValueError,match='exact Render Host'):
        create_app(None,None,{PWA},transport_mode='edge_tls_only',external_hostname='evil.example')


@pytest.mark.parametrize('render_value,allowed',[
    ('true',True),('false',False),('0',False),('',False),('TRUE',False),(None,False),
])
def test_render_marker_must_be_exact_true(monkeypatch,render_value,allowed):
    render_env(monkeypatch)
    monkeypatch.setattr(run_muse_proxy.Path,'is_file',lambda path: path.name=='prod-ca-2021.crt')
    monkeypatch.setattr(run_muse_proxy,'PostgresJobStore',lambda *args: MockJobStore())
    if render_value is None: monkeypatch.delenv('RENDER')
    else: monkeypatch.setenv('RENDER',render_value)
    if allowed:
        assert run_muse_proxy.build_app_from_environment() is not None
    else:
        with pytest.raises(RuntimeError,match='requires Render runtime'):
            run_muse_proxy.build_app_from_environment()


def test_strict_render_mode_keeps_legacy_origin_compatibility(monkeypatch):
    cfg=render_env(monkeypatch)
    monkeypatch.setenv('MUSE_TRANSPORT_MODE','strict_https')
    monkeypatch.setenv('MUSE_TRUSTED_PROXY_CIDRS','127.0.0.1/32')
    monkeypatch.setenv('MUSE_AUTH_ALLOWED_ORIGINS','https://pwa.example.test:8443/')
    monkeypatch.setattr(run_muse_proxy.Path,'is_file',lambda path: path.name=='prod-ca-2021.crt')
    monkeypatch.setattr(run_muse_proxy,'PostgresJobStore',lambda *args: MockJobStore())
    assert run_muse_proxy.build_app_from_environment() is not None


def test_strict_mode_still_denies_internal_http_without_verified_proxy():
    store = MockJobStore()
    app = create_app(MuseAuthorizationService(store,TicketDeriver(TICKET_KEY),{'muse-vm-dev'}),
                     DeviceVerifier({'muse-vm-dev':DEVICE_A},store),{PWA},
                     transport_mode='strict_https')
    with TestClient(app,base_url='http://'+HOST,client=('127.0.0.1',50000)) as client:
        response = grant(client,**{'X-Forwarded-Proto':'https'})
        assert response.status_code == 403 and response.json()['detail']=='HTTPS required'


def test_edge_headers_do_not_authenticate_but_correct_jwt_can_issue():
    store, client = edge_client()
    with client:
        assert client.get('/healthz').json()=={'status':'ok'}
        unsigned = client.get('/v1/device/jobs/next',headers={'X-Forwarded-Proto':'https',
            'X-Forwarded-For':'1.1.1.1', 'Cookie':'session=fake'})
        assert unsigned.status_code==403 and unsigned.json()['detail']=='device authentication denied'
        no_jwt = client.get('/v1/meal-analysis/grants/'+str(uuid4()),
            headers={'X-Forwarded-Proto':'https'})
        assert no_jwt.status_code==401
        assert client.get('/v1/meal-analysis/grants/'+str(uuid4()),
            headers={'Cookie':'access_token=a-jwt','X-Forwarded-Proto':'https'}).status_code==401
        for value in (None,'http','https','https,http'):
            headers={'X-Forwarded-For':'203.0.113.10'}
            if value is not None: headers['X-Forwarded-Proto']=value
            response=grant(client,**headers)
            assert response.status_code==201 and response.json()['status']=='issued'
        duplicated=client.post('/v1/meal-analysis/grants',json={
            'meal_id':str(MEAL_A),'device_id':'muse-vm-dev','action':ACTION},headers=[
            ('Authorization','Bearer a-jwt'),('Origin',PWA),
            ('X-Forwarded-Proto','https'),('X-Forwarded-Proto','http'),
            ('X-Forwarded-For','127.0.0.1')])
        assert duplicated.status_code==201
        assert len(store.jobs)==5


def test_edge_exact_host_origin_jwt_and_device_auth():
    store, client = edge_client()
    with client:
        bad_host=grant(client,**{'Host':'evil.onrender.com','X-Forwarded-Proto':'https'})
        assert bad_host.status_code==403 and bad_host.json()['detail']=='host denied'
        duplicate_host=client.post('/v1/meal-analysis/grants',json={
            'meal_id':str(MEAL_A),'device_id':'muse-vm-dev','action':ACTION},headers=[
            ('Host',HOST),('Host','evil.onrender.com'),('Authorization','Bearer a-jwt')])
        assert duplicate_host.status_code==403 and duplicate_host.json()['detail']=='host denied'
        bad_origin=grant(client,origin='https://evil.example')
        assert bad_origin.status_code==403 and bad_origin.json()['detail']=='origin denied'
        duplicate_origin=client.post('/v1/meal-analysis/grants',json={
            'meal_id':str(MEAL_A),'device_id':'muse-vm-dev','action':ACTION},headers=[
            ('Authorization','Bearer a-jwt'),('Origin',PWA),('Origin','https://evil.example')])
        assert duplicate_origin.status_code==403 and duplicate_origin.json()['detail']=='origin denied'
        invalid=grant(client,jwt='synthetic-forged')
        expired=grant(client,jwt='synthetic-expired')
        assert invalid.status_code==403 and expired.status_code==403
        assert client.options('/v1/meal-analysis/grants',headers={
            'Origin':'https://evil.example','Access-Control-Request-Method':'POST'
        }).headers.get('access-control-allow-origin') is None
        signed=signed_request(client,store,'GET','/v1/device/jobs/next')
        assert signed.status_code==200 and signed.json()=={'job_id':None}
        assert signed_request(client,store,'GET','/v1/device/jobs/next',key=b'wrong-device-key-at-least-thirty-two-bytes').status_code==403
        job=grant(client).json()['job_id']
        other=client.get('/v1/meal-analysis/grants/'+job,headers={
            'Authorization':'Bearer b-jwt','Origin':PWA})
        assert other.status_code==404


@pytest.mark.parametrize('method',('POST','GET','DELETE'))
def test_user_operations_require_exact_single_origin_and_bearer(method):
    store, client=edge_client()
    with client:
        issued=grant(client)
        assert issued.status_code==201
        job=issued.json()['job_id']
        path=('/v1/meal-analysis/grants' if method=='POST'
              else '/v1/meal-analysis/grants/'+job)
        body={'meal_id':str(MEAL_A),'device_id':'muse-vm-dev','action':ACTION} if method=='POST' else None
        def send(headers):
            return client.request(method,path,json=body,headers=headers)
        for headers in (
            [('Authorization','Bearer a-jwt')],
            [('Authorization','Bearer a-jwt'),('Origin','https://evil.example')],
            [('Authorization','Bearer a-jwt'),('Origin',PWA),('Origin',PWA)],
            [('Authorization','Bearer a-jwt'),('Origin',PWA),('Origin','https://evil.example')],
        ):
            response=send(headers)
            assert response.status_code==403 and response.json()['detail']=='origin denied'
        assert send([('Origin',PWA)]).status_code==401
        assert send([('Origin',PWA),('Authorization','Bearer synthetic-forged')]).status_code==403
        for headers in (
            [('Origin',PWA),('Authorization','Bearer a-jwt'),('Authorization','Bearer a-jwt')],
            [('Origin',PWA),('Authorization','Bearer a-jwt'),('Authorization','Bearer b-jwt')],
            [('Origin',PWA),('Cookie','access_token=a-jwt')],
        ):
            response=send(headers)
            assert response.status_code==401 and response.json()['detail']=='user authentication required'
        assert store.jobs[next(iter(store.jobs))]['state']=='issued'
        valid=send([('Origin',PWA),('Authorization','Bearer a-jwt')])
        assert valid.status_code==(201 if method=='POST' else 200)


def test_each_device_auth_header_must_occur_once_before_nonce_consumption():
    store, client=edge_client()
    path='/v1/device/jobs/next'
    nonce=uuid4().hex
    timestamp=str(store.clock)
    signature=hmac.new(DEVICE_A,DeviceVerifier.message(
        'muse-vm-dev',timestamp,nonce,'GET',path,b''),hashlib.sha256).hexdigest()
    valid={'X-Device-Id':'muse-vm-dev','X-Device-Timestamp':timestamp,
           'X-Device-Nonce':nonce,'X-Device-Signature':signature}
    with client:
        for name in valid:
            missing=[(key,value) for key,value in valid.items() if key!=name]
            duplicate=list(valid.items())+[(name,valid[name])]
            for headers in (missing,duplicate):
                denied=client.get(path,headers=headers)
                assert denied.status_code==403
                assert denied.json()['detail']=='device authentication denied'
                assert store.nonces==set()
        # A missing Origin is permitted for a device, but only a genuinely
        # signed request can consume its nonce and reach the queue.
        accepted=client.get(path,headers=valid)
        assert accepted.status_code==200 and accepted.json()=={'job_id':None}
        assert store.nonces=={('muse-vm-dev',nonce)}


def test_edge_verified_user_device_limits_ignore_shared_peer_and_xff():
    store, client = edge_client(rate=8)
    with client:
        for index in range(2):
            assert grant(client,**{'X-Forwarded-For':f'203.0.113.{index+1}'}).status_code==201
        denied=grant(client,**{'X-Forwarded-For':'203.0.113.77'})
        assert denied.status_code==429 and denied.headers['retry-after']=='60'
        # A different Supabase-verified owner and device can still make progress
        # even though every request shares the very same Render loopback peer.
        assert grant(client,jwt='b-jwt').status_code==201
        for i in range(2):
            assert signed_request(client,store,'GET','/v1/device/jobs/next').status_code==200
        assert signed_request(client,store,'GET','/v1/device/jobs/next').status_code==429
        assert client.get('/v1/meal-analysis/grants/'+str(uuid4())).status_code==401


def test_edge_hmac_binds_method_path_body_nonce_expiry_and_disable():
    store, client=edge_client()
    def signature(method,path,raw=b'',nonce=None,timestamp=None):
        nonce=nonce or uuid4().hex
        timestamp=str(store.clock if timestamp is None else timestamp)
        message=DeviceVerifier.message('muse-vm-dev',timestamp,nonce,method,path,raw)
        return {'X-Device-Id':'muse-vm-dev','X-Device-Timestamp':timestamp,
            'X-Device-Nonce':nonce,'X-Device-Signature':hmac.new(
                DEVICE_A,message,hashlib.sha256).hexdigest()}
    with client:
        path='/v1/device/jobs/next'
        same=signature('GET',path)
        assert client.get(path,headers=same).status_code==200
        assert client.get(path,headers=same).status_code==403
        assert client.get(path,headers=signature('GET','/different')).status_code==403
        job=grant(client).json()['job_id']
        claim=f'/v1/device/jobs/{job}/claim'
        assert client.post(claim,headers=signature('GET',claim)).status_code==403
        assert client.get(path,headers=signature('GET',path,timestamp=store.clock-61)).status_code==403
        result=f'/v1/device/jobs/{job}/result'
        assert client.post(result,content=b'{"x":1}',
            headers=signature('POST',result,b'{}')).status_code==403
        store.disabled.add('muse-vm-dev')
        assert client.get(path,headers=signature('GET',path)).status_code==403


def test_edge_revoke_claim_once_expiry_without_official_meal_write():
    store, client=edge_client()
    with client:
        first=grant(client).json()['job_id']
        assert client.delete('/v1/meal-analysis/grants/'+first,headers={
            'Authorization':'Bearer a-jwt','Origin':PWA}).json()['revoked'] is True
        assert signed_request(client,store,'POST',f'/v1/device/jobs/{first}/claim').status_code==403
        second=grant(client).json()['job_id']
        claim=f'/v1/device/jobs/{second}/claim'
        claimed=signed_request(client,store,'POST',claim)
        assert claimed.status_code==200
        assert signed_request(client,store,'POST',claim).status_code==403
        execute=claimed.json()['execute_id']
        access=f'/v1/device/jobs/{second}/executions/{execute}/access'
        assert signed_request(client,store,'GET',access).json()=={'allowed':True}
        assert client.delete('/v1/meal-analysis/grants/'+second,headers={
            'Authorization':'Bearer a-jwt','Origin':PWA}).json()['revoked'] is True
        assert signed_request(client,store,'GET',access).status_code==403
        result=f'/v1/device/jobs/{second}/result'
        candidate={'execute_id':execute,'candidate':{'foods':[
            {'food_name':'synthetic oats','calories':1,'protein':1,'carbs':1,'fat':1}]}}
        assert signed_request(client,store,'POST',result,body=candidate).status_code==403
        third=grant(client).json()['job_id']
        store.clock+=121
        assert signed_request(client,store,'POST',f'/v1/device/jobs/{third}/claim').status_code==403
        assert store.official_meals==store.meals


def test_edge_candidate_stays_unconfirmed_and_never_writes_official_meal():
    store, client=edge_client()
    with client:
        job=grant(client).json()['job_id']
        claim=signed_request(client,store,'POST',f'/v1/device/jobs/{job}/claim')
        assert claim.status_code==200
        candidate={'execute_id':claim.json()['execute_id'], 'candidate':{'foods':[
            {'food_name':'synthetic oats','calories':100,'protein':4,'carbs':16,'fat':2}]}}
        submitted=signed_request(client,store,'POST',f'/v1/device/jobs/{job}/result',body=candidate)
        assert submitted.status_code==200
        assert submitted.json()['status']=='pending_user_confirmation'
        assert signed_request(client,store,'POST',f'/v1/device/jobs/{job}/result',
            body=candidate).status_code==403
        status=client.get(f'/v1/meal-analysis/grants/{job}',headers={
            'Authorization':'Bearer a-jwt','Origin':PWA})
        assert status.json()['candidate']['foods'][0]['food_name']=='synthetic oats'
        assert store.official_meals==store.meals


def test_valid_overquota_credential_cannot_bypass_global_work_budget():
    store, client=edge_client(rate=4)
    auth_calls=[]
    original=store.authenticate_user
    def counted(jwt):
        auth_calls.append(jwt)
        return original(jwt)
    store.authenticate_user=counted
    with client:
        assert grant(client).status_code==201
        for _ in range(3):
            assert grant(client).status_code==429
        assert len(auth_calls)==4
        assert grant(client).status_code==429
        # The fifth attempt is rejected before any Supabase/DB auth lookup.
        assert len(auth_calls)==4


def test_edge_global_admission_protects_unauthenticated_flood():
    store, client=edge_client(rate=4)
    with client:
        for _ in range(4):
            response=client.get('/v1/meal-analysis/grants/'+str(uuid4()))
            assert response.status_code==401
        blocked=client.get('/v1/meal-analysis/grants/'+str(uuid4()))
        assert blocked.status_code==429 and blocked.headers['retry-after']=='60'
