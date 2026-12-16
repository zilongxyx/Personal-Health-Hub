"""Development-only REAL localhost HTTPS + TLS-verified proxy PostgreSQL E2E.

A temporary non-inheriting LOGIN, synthetic users/photos, and a self-signed
localhost test CA are discarded after the run. This does NOT execute on Muse VM
or establish a public HTTPS ingress/PWA browser; do not claim it does.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import UUID, uuid4
import base64
import hashlib
import hmac
import json
import secrets
import socket
import time
import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from dotenv import dotenv_values
from app.api.muse_auth_api import create_app
from app.config.settings import Settings
from app.jobs.dev_proxy_login import PROJECT, admin_sql, temporary_proxy_login, verify_login
from app.jobs.verify_meal_cloud import PNG_1PX, meal
from app.services.meal_service import MealService, MealPhotoService
from app.services.muse_authorization import ACTION, DeviceVerifier, MuseAuthorizationService, SupabaseUserClient, TicketDeriver
from app.services.muse_store import PostgresJobStore

DEVICE = 'muse-vm-dev'


def check(condition, label):
    if not condition:
        raise AssertionError(label)
    print('PASS:', label)


def make_localhost_cert(directory: Path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
                        x509.IPAddress(ip_address('127.0.0.1'))]),critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
        .sign(key, hashes.SHA256()))
    cert_path, key_path = directory / 'localhost.crt', directory / 'localhost.key'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                         serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert_path, key_path


def signed(http: httpx.Client, method: str, path: str, key: bytes, *,
           candidate: dict | None = None, nonce: str | None = None,
           wrong_key: bool = False):
    body = b'' if candidate is None else json.dumps(candidate, separators=(',', ':')).encode()
    nonce = nonce or uuid4().hex
    timestamp = str(int(time.time()))
    digest = hmac.new(b'incorrect-device-key-synthetic-32bytes' if wrong_key else key,
        DeviceVerifier.message(DEVICE, timestamp, nonce, method, path, body), hashlib.sha256).hexdigest()
    return http.request(method, path, content=body, headers={
        'X-Device-Id': DEVICE, 'X-Device-Timestamp': timestamp,
        'X-Device-Nonce': nonce, 'X-Device-Signature': digest,
        'Content-Type': 'application/json'})


def main():
    root = Path(__file__).resolve().parents[3]
    cfg = Settings()
    url = str(cfg.supabase_url).rstrip('/')
    check(url == f'https://{PROJECT}.supabase.co', 'isolated Development project only')
    # Reset a previously interrupted run before provisioning any credential.
    admin_sql(root,"update public.analysis_device_controls set disabled_at=pg_catalog.clock_timestamp(),changed_at=pg_catalog.clock_timestamp() where device_id='muse-vm-dev'")
    public = dotenv_values(root / 'frontend' / '.env.local').get('VITE_SUPABASE_PUBLISHABLE_KEY')
    check(bool(public) and public != cfg.supabase_secret_key, 'proxy uses publishable key only')
    admin_headers = {'apikey': cfg.supabase_secret_key,
                     'Authorization': f'Bearer {cfg.supabase_secret_key}'}
    tag = uuid4().hex[:10]
    print('Synthetic run tag:', tag)
    created = []
    auth_user_ids = []
    uploaded_photos = {}
    with temporary_proxy_login(root) as (dsn, role):
        with httpx.Client(timeout=30) as network:
            accounts, meals, photos = [], [], []
            try:
                verify_login(dsn, role, url, public)
                for letter in ('a','b'):
                    email = f'phh-s32-{tag}-{letter}@example.invalid'
                    password = secrets.token_urlsafe(36)
                    user = network.post(url + '/auth/v1/admin/users', headers=admin_headers,
                        json={'email': email, 'password': password, 'email_confirm': True})
                    check(user.status_code in (200,201), f'create synthetic user {letter}')
                    user_id = UUID(user.json()['id'])
                    auth_user_ids.append(user_id)
                    login = network.post(url + '/auth/v1/token', params={'grant_type':'password'},
                        headers={'apikey': public}, json={'email':email,'password':password})
                    check(login.status_code == 200, f'synthetic user {letter} normal JWT')
                    token = login.json()['access_token']
                    accounts.append((user_id, token))
                    meals.append(MealService(url, public, token, user_id, network))
                    photos.append(MealPhotoService(url, public, token, user_id, network))
                    path = photos[-1].upload(PNG_1PX, 'image/png')
                    uploaded_photos[len(photos)-1] = path
                    payload = meal('lunch',f'{tag}-{letter}',datetime.now(timezone.utc).isoformat(),
                                   130,path)
                    created.append(UUID(meals[-1].create(payload)['id']))
                user_client = SupabaseUserClient(url, public, network)
                ticket_key = secrets.token_bytes(32)
                device_key = secrets.token_bytes(32)
                store = PostgresJobStore(user_client, dsn, TicketDeriver(ticket_key))
                service = MuseAuthorizationService(store, TicketDeriver(ticket_key), {DEVICE})
                verifier = DeviceVerifier({DEVICE:device_key}, store)
                app = create_app(service, verifier, {'https://pwa.dev.example'}, transport_mode='strict_https')
                with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
                    sock.bind(('127.0.0.1',0))
                    port = sock.getsockname()[1]
                with TemporaryDirectory(prefix='phh-s32-tls-') as temp:
                    cert_path,key_path = make_localhost_cert(Path(temp))
                    config = uvicorn.Config(app, host='127.0.0.1', port=port,
                        ssl_certfile=str(cert_path), ssl_keyfile=str(key_path),
                        log_level='error', access_log=False, proxy_headers=False)
                    server = uvicorn.Server(config)
                    thread = Thread(target=server.run,daemon=True)
                    thread.start()
                    for _ in range(100):
                        if server.started: break
                        time.sleep(0.1)
                    check(server.started, 'independent localhost HTTPS test listener started')
                    try:
                        with httpx.Client(base_url=f'https://127.0.0.1:{port}',
                                          verify=str(cert_path), timeout=90) as https:
                            check(https.get('/v1/device/jobs/next').status_code == 403,
                                  'unsigned request rejected over real HTTPS')
                            def user_headers(token):
                                return {'Authorization':'Bearer '+token,'Origin':'https://pwa.dev.example'}
                            def grant(meal_id, token):
                                return https.post('/v1/meal-analysis/grants',
                                    headers=user_headers(token),json={
                                        'meal_id':str(meal_id),'device_id':DEVICE,'action':ACTION})
                            check(grant(created[0],accounts[0][1]).status_code == 403,
                                  'default-disabled device cannot receive authorization')
                            admin_sql(root,"update public.analysis_device_controls set disabled_at=null,changed_at=pg_catalog.clock_timestamp() where device_id='muse-vm-dev'")
                            check(store.device_enabled(DEVICE), 'operator enabled device via Development DB')
                            own = grant(created[0],accounts[0][1])
                            check(own.status_code == 201, 'PWA-equivalent HTTPS POST verifies real user JWT and creates job')
                            job_id = UUID(own.json()['job_id'])
                            check(grant(created[1],accounts[0][1]).status_code == 403,
                                  'A cannot authorize B photo/meal via real HTTPS proxy')
                            check(https.get(f'/v1/meal-analysis/grants/{job_id}',
                                  headers=user_headers(accounts[1][1])).status_code == 404,
                                  'B cannot inspect A grant')
                            poll = '/v1/device/jobs/next'
                            check(signed(https,'GET',poll,device_key,wrong_key=True).status_code == 403,
                                  'incorrect device signature rejected')
                            nonce = uuid4().hex
                            check(signed(https,'GET',poll,device_key,nonce=nonce).json()['job_id'] == str(job_id),
                                  'real HTTPS signed outbound device poll sees assigned job')
                            check(signed(https,'GET',poll,device_key,nonce=nonce).status_code == 403,
                                  'persistent DB nonce rejects HTTPS replay')
                            claim_path = f'/v1/device/jobs/{job_id}/claim'
                            print('Concurrent real HTTPS claim requests starting')
                            with ThreadPoolExecutor(max_workers=3) as pool:
                                claims = list(pool.map(lambda _: signed(https,'POST',claim_path,device_key), range(3)))
                            check(sum(r.status_code==200 for r in claims)==1 and
                                  sum(r.status_code==403 for r in claims)==2,
                                  'three real HTTPS concurrent claims succeed exactly once')
                            execution = next(r.json()['execute_id'] for r in claims if r.status_code==200)
                            access_path = f'/v1/device/jobs/{job_id}/executions/{execution}/access'
                            check(signed(https,'GET',access_path,device_key).json()=={'allowed':True},
                                  'claimed job has short-lived access check without photo transfer')
                            revoke = https.delete(f'/v1/meal-analysis/grants/{job_id}',
                                headers=user_headers(accounts[0][1]))
                            check(revoke.status_code==200 and revoke.json()['status']=='revoked',
                                  'user revoked claimed job via authenticated HTTPS')
                            check(signed(https,'GET',access_path,device_key).status_code==403,
                                  'revoked job denies device further access')
                            candidate = {'execute_id':execution,'candidate':{
                                'foods':[{'food_name':'synthetic oats','calories':90,
                                          'protein':3,'carbs':18,'fat':1,'estimated':True}],
                                'summary':'synthetic test only'}}
                            check(signed(https,'POST',f'/v1/device/jobs/{job_id}/result',device_key,
                                candidate=candidate).status_code==403,
                                'revoked job denies candidate submission')
                            # Fresh grant; simulate expiry in *only this test grant* instead of waiting minutes.
                            expired = grant(created[1],accounts[1][1])
                            check(expired.status_code==201, 'B creates independent synthetic grant')
                            expired_id = UUID(expired.json()['job_id'])
                            admin_sql(root,f"update public.analysis_grants set issued_at=pg_catalog.clock_timestamp()-interval '3 minutes',claim_expires_at=pg_catalog.clock_timestamp()-interval '1 second' where grant_id=(select grant_id from public.analysis_jobs where job_id='{expired_id}')")
                            check(signed(https,'POST',f'/v1/device/jobs/{expired_id}/claim',device_key).status_code==403,
                                  'expired claim window denies device over real HTTPS')
                            check(https.get(f'/v1/meal-analysis/grants/{expired_id}',
                                  headers=user_headers(accounts[1][1])).json()['status']=='expired',
                                  'expired job status visible to owner')
                            # A different synthetic job tests lease and total-grant expiry
                            # AFTER successful claim, including access and submission.
                            leased = grant(created[1],accounts[1][1])
                            check(leased.status_code==201, 'fresh synthetic lease grant issued')
                            lease_id = UUID(leased.json()['job_id'])
                            lease_claim = signed(https,'POST',f'/v1/device/jobs/{lease_id}/claim',device_key)
                            check(lease_claim.status_code==200, 'lease grant claimed once')
                            lease_execution = lease_claim.json()['execute_id']
                            lease_access = f'/v1/device/jobs/{lease_id}/executions/{lease_execution}/access'
                            check(signed(https,'GET',lease_access,device_key).status_code==200,
                                  'pre-expiry lease permits access')
                            admin_sql(root,f"update public.analysis_jobs set lease_expires_at=pg_catalog.clock_timestamp()-interval '1 second' where job_id='{lease_id}'")
                            lease_candidate = {**candidate,'execute_id':lease_execution}
                            check(signed(https,'GET',lease_access,device_key).status_code==403,
                                  'expired lease denies further access')
                            check(signed(https,'POST',f'/v1/device/jobs/{lease_id}/result',device_key,
                                candidate=lease_candidate).status_code==403,
                                'expired lease denies candidate submit')
                            total = grant(created[1],accounts[1][1])
                            check(total.status_code==201, 'fresh synthetic total-expiry grant issued')
                            total_id = UUID(total.json()['job_id'])
                            total_claim = signed(https,'POST',f'/v1/device/jobs/{total_id}/claim',device_key)
                            check(total_claim.status_code==200, 'total-expiry grant claimed once')
                            total_execution = total_claim.json()['execute_id']
                            total_access = f'/v1/device/jobs/{total_id}/executions/{total_execution}/access'
                            admin_sql(root,f"update public.analysis_grants set issued_at=pg_catalog.clock_timestamp()-interval '8 minutes',claim_expires_at=pg_catalog.clock_timestamp()-interval '6 minutes',expires_at=pg_catalog.clock_timestamp()-interval '1 second' where grant_id=(select grant_id from public.analysis_jobs where job_id='{total_id}')")
                            total_candidate = {**candidate,'execute_id':total_execution}
                            check(signed(https,'GET',total_access,device_key).status_code==403,
                                  'expired total grant denies further access')
                            check(signed(https,'POST',f'/v1/device/jobs/{total_id}/result',device_key,
                                candidate=total_candidate).status_code==403,
                                'expired total grant denies candidate submit')
                            # Operator kill switch is read from DB per request, no server restart.
                            admin_sql(root,"update public.analysis_device_controls set disabled_at=pg_catalog.clock_timestamp(),changed_at=pg_catalog.clock_timestamp() where device_id='muse-vm-dev'")
                            check(signed(https,'GET',poll,device_key).status_code==403,
                                  'operator disable immediately denies next signed request')
                            check(grant(created[0],accounts[0][1]).status_code==403,
                                  'disabled device rejects new user grants')
                            check(signed(https,'POST',f'/v1/device/jobs/{job_id}/result',device_key,
                                candidate=candidate).status_code==403,
                                'disabled device cannot submit even for prior job')
                            print('No image bytes sent to proxy/Muse/model; no user JWT sent to device.')
                    finally:
                        server.should_exit=True
                        thread.join(timeout=10)
                        check(not thread.is_alive(), 'localhost HTTPS listener stopped')
            finally:
                cleanup_errors = []
                # Disabling is mandatory: cleanup failure must never exit zero.
                try:
                    admin_sql(root,"update public.analysis_device_controls set disabled_at=pg_catalog.clock_timestamp(),changed_at=pg_catalog.clock_timestamp() where device_id='muse-vm-dev'")
                except Exception:
                    cleanup_errors.append('device gate disable')
                for index, meal_id in enumerate(created):
                    try:
                        if not meals[index].delete(meal_id,photos[index]):
                            cleanup_errors.append('synthetic meal removal')
                        else:
                            uploaded_photos.pop(index, None)
                    except Exception:
                        cleanup_errors.append('synthetic meal/photo removal')
                for index, path in uploaded_photos.items():
                    try: photos[index].delete(path)
                    except Exception: cleanup_errors.append('orphan synthetic photo removal')
                if not [error for error in cleanup_errors if error != 'device gate disable']:
                    for user_id in auth_user_ids:
                        try:
                            deleted = network.delete(url + '/auth/v1/admin/users/' + str(user_id),
                                headers=admin_headers)
                            if deleted.status_code not in (200,204):
                                cleanup_errors.append('synthetic Auth user removal')
                        except Exception:
                            cleanup_errors.append('synthetic Auth user removal')
                if cleanup_errors:
                    raise RuntimeError('Development cleanup failed: '+', '.join(set(cleanup_errors)))
                print('PASS: Development device disabled; synthetic photos/meals/users removed')


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('FAILED:',type(exc).__name__,'(details suppressed)')
        raise SystemExit(1)
