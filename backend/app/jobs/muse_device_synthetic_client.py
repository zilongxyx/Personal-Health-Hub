"""User-operated Muse VM outbound-only synthetic HMAC HTTPS verification.

Run ONLY after a separate Development TLS ingress and device Secret Manager exist.
Secrets are read from process environment; no listening socket, user JWT, Service
Role Key, ticket, meal photograph, model call, or local credential file is used.
Output is status-only, safe to return as a redacted test transcript.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import secrets
import ssl
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


def config():
    origin = os.environ.get('MUSE_PROXY_URL', '').rstrip('/')
    target = urlsplit(origin)
    if (target.scheme != 'https' or target.hostname != 'personal-health-hub-muse-proxy-dev.onrender.com'
        or target.port or target.username or target.password or target.query or target.fragment
        or target.path not in ('', '/')):
        raise RuntimeError('independent public HTTPS proxy origin required')
    device_id = os.environ.get('MUSE_DEVICE_ID', '')
    if device_id != 'muse-vm-dev':
        raise RuntimeError('Development PWA/device ID mismatch')
    try:
        key = base64.b64decode(os.environ['MUSE_DEVICE_HMAC_KEY_B64'], validate=True)
    except (KeyError, ValueError):
        raise RuntimeError('device HMAC key must come from VM Secret Manager') from None
    if len(key) < 32:
        raise RuntimeError('independent device HMAC key too short')
    return origin, device_id, key


def headers(device_id: str, key: bytes, method: str, path: str, body: bytes,
            nonce: str | None = None, wrong_key: bool = False):
    timestamp = str(int(time.time()))
    nonce = nonce or secrets.token_urlsafe(24)
    body_hash = hashlib.sha256(body).hexdigest()
    message = f'phh-device-v1\n{device_id}\n{timestamp}\n{nonce}\n{method}\n{path}\n{body_hash}'.encode()
    signature = hmac.new(b'wrong-synthetic-device-key-32-bytes' if wrong_key else key,
                         message, hashlib.sha256).hexdigest()
    return {'X-Device-Id': device_id, 'X-Device-Timestamp': timestamp,
            'X-Device-Nonce': nonce, 'X-Device-Signature': signature,
            'Content-Type': 'application/json'}


class NoDeviceRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        # A cross-origin 3xx must NEVER receive a fresh device HMAC signature.
        return None


def request(origin: str, method: str, path: str, signed_headers: dict,
            body: bytes = b'') -> tuple[int, dict]:
    operation = Request(origin + path, data=body if method == 'POST' else None,
                        headers=signed_headers, method=method)
    opener = build_opener(HTTPSHandler(context=ssl.create_default_context()),
                          NoDeviceRedirects())
    try:
        with opener.open(operation, timeout=12) as response:
            payload = response.read(32768)
            return response.status, json.loads(payload) if payload else {}
    except HTTPError as exc:
        exc.close()  # Never print a response body that might contain private data.
        return exc.code, {}


def signed(origin, device_id, key, method, path, body=b'', **kwargs):
    return request(origin, method, path,
                   headers(device_id, key, method, path, body, **kwargs), body)


def await_job(origin, device_id, key, timeout, call=None):
    call = call or signed
    path = '/v1/device/jobs/next'
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, data = call(origin, device_id, key, 'GET', path)
        if code != 200:
            raise RuntimeError(f'device poll rejected HTTP {code}')
        if data.get('job_id'):
            return str(data['job_id'])
        time.sleep(3)
    raise RuntimeError('no synthetic job available before timeout')


def claim_once(origin, device_id, key, job_id, call=None):
    call = call or signed
    path = f'/v1/device/jobs/{job_id}/claim'
    with ThreadPoolExecutor(max_workers=4) as workers:
        outcomes = list(workers.map(lambda _: call(origin,device_id,key,'POST',path),range(4)))
    if sum(code == 200 for code,_ in outcomes) != 1 or sum(code == 403 for code,_ in outcomes) != 3:
        raise RuntimeError('concurrent single-claim invariant failed')
    return next(data for code,data in outcomes if code == 200)


def run_disabled_check(origin, device_id, key, call=None):
    call = call or signed
    # Run while both the DB kill switch and optional static deny-list remain on.
    if call(origin, device_id, key, 'GET', '/v1/device/jobs/next')[0] != 403:
        raise RuntimeError('disabled device poll was not rejected')
    print('OBSERVED: device HTTP 403; gate NOT proven (confirm DB gate independently)', flush=True)


def run_result_submit(origin, device_id, key, timeout, call=None, negative=None):
    call = call or signed
    poll = '/v1/device/jobs/next'
    denied = (negative(origin, device_id, key, 'GET', poll) if negative
              else call(origin, device_id, key, 'GET', poll, wrong_key=True))
    if denied[0] != 403:
        raise RuntimeError('bad device credential was accepted')
    print('PASS: bad device credential rejected', flush=True)
    job_id = await_job(origin, device_id, key, timeout, call=call)
    claimed = claim_once(origin, device_id, key, job_id, call=call)
    execute_id = str(claimed['execute_id'])
    path = f'/v1/device/jobs/{job_id}/executions/{execute_id}/access'
    if call(origin, device_id, key, 'GET', path)[0] != 200:
        raise RuntimeError('initial access check failed')
    print('PASS: one atomic claim and access check', flush=True)
    candidate = {'execute_id': execute_id, 'candidate': {'foods': [{
        'food_name': 'synthetic oats', 'estimated_weight_g': 25,
        'calories': 10, 'protein': 1, 'carbs': 1, 'fat': 0, 'confidence': 0.5,
        'estimated': True}], 'summary': 'synthetic test only'}}
    body = json.dumps(candidate, separators=(',', ':')).encode()
    result_path = f'/v1/device/jobs/{job_id}/result'
    if call(origin, device_id, key, 'POST', result_path, body)[0] != 200:
        raise RuntimeError('synthetic candidate rejected')
    if call(origin, device_id, key, 'POST', result_path, body)[0] != 403:
        raise RuntimeError('candidate was accepted twice')
    print('PASS: synthetic result submitted once; second submission denied', flush=True)
    print('Verify owner sees unconfirmed candidate and no meal data changed.', flush=True)


def run_revoke_disable(origin, device_id, key, timeout, call=None,
                       negative=None, replay=None):
    call = call or signed
    poll = '/v1/device/jobs/next'
    denied = (negative(origin,device_id,key,'GET',poll) if negative
              else call(origin,device_id,key,'GET',poll,wrong_key=True))
    if denied[0] != 403:
        raise RuntimeError('bad device credential was accepted')
    print('PASS: bad device credential rejected',flush=True)
    job_id = await_job(origin,device_id,key,timeout,call=call)
    if replay:
        first, second = replay(origin,device_id,key,poll)
    else:
        fixed_headers = headers(device_id,key,'GET',poll,b'')
        first = request(origin,'GET',poll,fixed_headers)[0]
        second = request(origin,'GET',poll,fixed_headers)[0]
    if first != 200 or second != 403:
        raise RuntimeError('nonce replay was accepted')
    print('PASS: device poll and nonce replay rejection',flush=True)
    claimed = claim_once(origin,device_id,key,job_id,call=call)
    access = f"/v1/device/jobs/{job_id}/executions/{claimed['execute_id']}/access"
    if call(origin,device_id,key,'GET',access)[0] != 200:
        raise RuntimeError('initial access check failed')
    print('PASS: single atomic claim and access; WAIT_USER_REVOKE',flush=True)
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if call(origin,device_id,key,'GET',access)[0] == 403:
            print('OBSERVED: access HTTP 403; verify owner PWA status is revoked separately',flush=True)
            break
        time.sleep(3)
    else: raise RuntimeError('user revoke not observed before timeout')
    print('WAIT_OPERATOR_DEVICE_DISABLE',flush=True)
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if call(origin,device_id,key,'GET',poll)[0] == 403:
            print('OBSERVED: device poll HTTP 403; verify operator DB gate disabled separately',flush=True)
            return
        time.sleep(3)
    raise RuntimeError('device disable not observed before timeout')


def run_expiry(origin, device_id, key, timeout, call=None):
    call = call or signed
    job_id = await_job(origin,device_id,key,timeout,call=call)
    claimed = claim_once(origin,device_id,key,job_id,call=call)
    execution = str(claimed['execute_id'])
    access = f'/v1/device/jobs/{job_id}/executions/{execution}/access'
    if call(origin,device_id,key,'GET',access)[0] != 200:
        raise RuntimeError('initial access check failed')
    lease = datetime.fromisoformat(str(claimed['lease_expires_at']).replace('Z','+00:00'))
    wait = (lease-datetime.now(timezone.utc)).total_seconds()+2
    if wait < 0 or wait > 420:
        raise RuntimeError('unexpected lease duration')
    print('PASS: claimed; waiting for real lease expiry (up to five minutes)',flush=True)
    time.sleep(wait)
    if call(origin,device_id,key,'GET',access)[0] != 403:
        raise RuntimeError('expired access was accepted')
    candidate={'execute_id':execution,'candidate':{'foods':[{
        'food_name':'synthetic oats','calories':1,'protein':0,'carbs':0,'fat':0}],
        'summary':'synthetic only'}}
    body=json.dumps(candidate,separators=(',',':')).encode()
    if call(origin,device_id,key,'POST',f'/v1/device/jobs/{job_id}/result',body)[0] != 403:
        raise RuntimeError('expired result was accepted')
    print('OBSERVED: after lease deadline, access and submit HTTP 403; verify no revoke/disable separately',flush=True)


def main():
    parser=argparse.ArgumentParser(description='Outbound-only synthetic Muse device test')
    parser.add_argument('scenario',choices=('disabled-check','result-submit',
                                            'revoke-disable','expiry'))
    parser.add_argument('--timeout-seconds',type=int,default=180)
    args=parser.parse_args()
    if not 30<=args.timeout_seconds<=900:
        raise RuntimeError('timeout must be 30-900 seconds')
    origin,device_id,key=config()
    if args.scenario=='disabled-check': run_disabled_check(origin,device_id,key)
    elif args.scenario=='result-submit': run_result_submit(origin,device_id,key,args.timeout_seconds)
    elif args.scenario=='expiry': run_expiry(origin,device_id,key,args.timeout_seconds)
    else: run_revoke_disable(origin,device_id,key,args.timeout_seconds)
    print('Device HTTP checks complete; revoke/disable reasons need independent PWA/DB evidence.',flush=True)
    print('No user JWT, ticket, Service Role Key, meal photo or AI call used.',flush=True)


if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('FAILED:',type(exc).__name__,str(exc) if isinstance(exc,RuntimeError) else '(details suppressed)',file=sys.stderr)
        raise SystemExit(1)
