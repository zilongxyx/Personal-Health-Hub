"""Synthetic-only tests for proxy UX, device signatures and single-use semantics."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
from threading import Lock
from uuid import UUID, uuid4
from fastapi.testclient import TestClient
import pytest
from app.api.muse_auth_api import create_app
from app.services.muse_authorization import (
    ACTION, AuthorizationDenied, DeviceVerifier, MealCandidate,
    MuseAuthorizationService, SupabaseUserClient, TicketDeriver,
)
from app.services.muse_store import PostgresJobStore
from app.jobs.muse_device_synthetic_client import NoDeviceRedirects

A, B = uuid4(), uuid4()
MEAL_A, MEAL_B = uuid4(), uuid4()
DEVICE_A = b'only-a-device-secret-with-32-bytes-minimum'
DEVICE_B = b'only-b-device-secret-with-32-bytes-minimum'
TICKET_KEY = b'proxy-only-ticket-secret-at-least-thirty-two-bytes'


class MockJobStore:
    def __init__(self):
        self.clock = 1000000
        self.lock = Lock()
        self.users = {'a-jwt': A, 'b-jwt': B}
        self.meals = {MEAL_A: A, MEAL_B: B}
        self.jobs = {}
        self.nonces = set()
        self.disabled = set()
        self.official_meals = self.meals.copy()

    def authenticate_user(self, jwt):
        identity = self.users.get(jwt)
        if identity is None:
            raise AuthorizationDenied('synthetic JWT invalid')
        return identity

    def device_enabled(self, device_id):
        return device_id not in self.disabled

    def issue(self, jwt, grant_id, meal_id, device_id, ticket_hash):
        if self.meals.get(meal_id) != self.users.get(jwt):
            raise AuthorizationDenied('meal not found')
        job_id = uuid4()
        with self.lock:
            self.jobs[job_id] = {'grant_id': grant_id, 'owner': self.users[jwt],
                'meal_id': meal_id, 'device_id': device_id, 'action': ACTION,
                'ticket_hash': ticket_hash, 'expires': self.clock + 120,
                'lease': self.clock + 420, 'state': 'issued', 'execute_id': None,
                'candidate': None}
        return job_id

    def revoke(self, jwt, job_id):
        with self.lock:
            row = self.jobs.get(job_id)
            if not row or row['owner'] != self.users.get(jwt) or row['state'] not in {'issued','claimed'}:
                return False
            row['state'] = 'revoked'
            return True

    def status(self, jwt, job_id):
        row = self.jobs.get(job_id)
        if not row or row['owner'] != self.users.get(jwt):
            raise AuthorizationDenied('analysis job unavailable')
        response = {'job_id': str(job_id), 'meal_id': str(row['meal_id']),
                    'status': row['state'], 'action': ACTION,
                    'expires_at': 'synthetic-two-minute-expiry'}
        if row['state'] == 'result_ready':
            response['candidate'] = row['candidate']
        return response

    def consume_device_nonce(self, device_id, nonce):
        with self.lock:
            value = (device_id, nonce)
            if value in self.nonces:
                return False
            self.nonces.add(value)
            return True

    def next_job(self, device_id):
        with self.lock:
            return next((id for id, row in self.jobs.items() if row['device_id'] == device_id
                         and row['state'] == 'issued' and row['expires'] > self.clock), None)

    def grant_identity(self, job_id, device_id):
        row = self.jobs.get(job_id)
        if not row or row['device_id'] != device_id or row['state'] != 'issued' or row['expires'] <= self.clock:
            return None
        return row['grant_id'], row['action']

    def claim(self, job_id, device_id, ticket):
        with self.lock:
            row = self.jobs.get(job_id)
            if not row or row['device_id'] != device_id or row['state'] != 'issued' or row['expires'] <= self.clock:
                return None
            if not hmac.compare_digest(row['ticket_hash'], hashlib.sha256(ticket).digest()):
                return None
            row['state'] = 'claimed'
            row['execute_id'] = uuid4()
            return {'job_id': str(job_id), 'grant_id': str(row['grant_id']),
                    'user_id': str(row['owner']), 'meal_id': str(row['meal_id']),
                    'action': ACTION, 'execute_id': str(row['execute_id']),
                    'lease_expires_at': 'synthetic-five-minute-lease'}

    def can_access(self, job_id, device_id, execute_id):
        row = self.jobs.get(job_id)
        return bool(row and row['device_id'] == device_id and row['state'] == 'claimed'
                    and row['execute_id'] == execute_id and row['lease'] > self.clock)

    def submit(self, job_id, device_id, execute_id, candidate):
        with self.lock:
            if not self.can_access(job_id, device_id, execute_id):
                return False
            row = self.jobs[job_id]
            row['candidate'], row['state'] = candidate, 'result_ready'
            return True


def setup():
    repo = MockJobStore()
    deriver = TicketDeriver(TICKET_KEY)
    service = MuseAuthorizationService(repo, deriver, {'muse-vm-dev', 'muse-other'})
    verifier = DeviceVerifier({'muse-vm-dev': DEVICE_A, 'muse-other': DEVICE_B}, repo,
                              clock=lambda: repo.clock)
    app = create_app(service, verifier, {'https://pwa.example.test'}, transport_mode='strict_https')
    return repo, service, TestClient(app, base_url='https://proxy.example.test')


def signed_request(client, repo, method, path, device='muse-vm-dev', key=DEVICE_A,
                   body=None, nonce=None, timestamp=None):
    raw = b'' if body is None else json.dumps(body, separators=(',', ':')).encode()
    nonce = nonce or uuid4().hex
    timestamp = str(timestamp if timestamp is not None else repo.clock)
    signature = hmac.new(key, DeviceVerifier.message(device, timestamp, nonce,
                          method, path, raw), hashlib.sha256).hexdigest()
    return client.request(method, path, content=raw, headers={
        'X-Device-Id': device, 'X-Device-Timestamp': timestamp,
        'X-Device-Nonce': nonce, 'X-Device-Signature': signature,
        'Content-Type': 'application/json'})


def issue(client, meal=MEAL_A, jwt='a-jwt'):
    return client.post('/v1/meal-analysis/grants',
        json={'meal_id': str(meal), 'device_id': 'muse-vm-dev', 'action': ACTION},
        headers={'Authorization': 'Bearer ' + jwt, 'Origin': 'https://pwa.example.test'})


def test_two_user_consent_and_no_ticket_jwt_or_secret_in_responses():
    repo, service, client = setup()
    try:
        assert issue(client, MEAL_B).status_code == 403
        assert issue(client, MEAL_A, jwt='b-jwt').status_code == 403
        result = issue(client)
        assert result.status_code == 201
        job_id = result.json()['job_id']
        assert 'ticket' not in result.text.lower()
        assert 'a-jwt' not in result.text and 'secret' not in result.text
        assert client.get(f'/v1/meal-analysis/grants/{job_id}',
            headers={'Authorization': 'Bearer b-jwt', 'Origin': 'https://pwa.example.test'}).status_code == 404
        assert client.get(f'/v1/meal-analysis/grants/{job_id}',
            headers={'Authorization': 'Bearer a-jwt', 'Origin': 'https://pwa.example.test'}).json()['status'] == 'issued'
        assert not client.get('/v1/device/jobs/next').is_success
        assert client.get('/v1/meal-analysis/grants/' + job_id).status_code == 401
        assert client.post('/v1/meal-analysis/grants', json={'meal_id': str(MEAL_A),
            'device_id': 'muse-vm-dev', 'action': ACTION},
            headers={'Authorization': 'Bearer a-jwt', 'Origin': 'https://evil.example'}).status_code == 403
        assert repo.official_meals == {MEAL_A: A, MEAL_B: B}
    finally:
        client.close()


def test_device_signed_poll_claim_once_and_unconfirmed_candidate_only():
    repo, service, client = setup()
    try:
        job_id = issue(client).json()['job_id']
        path = '/v1/device/jobs/next'
        poll = signed_request(client, repo, 'GET', path)
        assert poll.status_code == 200 and poll.json()['job_id'] == job_id
        assert signed_request(client, repo, 'GET', path, device='muse-other', key=DEVICE_B).json()['job_id'] is None
        claim_path = f'/v1/device/jobs/{job_id}/claim'
        wrong_device = signed_request(client, repo, 'POST', claim_path,
                                     device='muse-other', key=DEVICE_B)
        assert wrong_device.status_code == 403
        claimed = signed_request(client, repo, 'POST', claim_path)
        assert claimed.status_code == 200
        execute_id = claimed.json()['execute_id']
        access_path = f'/v1/device/jobs/{job_id}/executions/{execute_id}/access'
        assert signed_request(client, repo, 'GET', access_path).json() == {'allowed': True}
        assert 'user_id' not in claimed.text and 'grant_id' not in claimed.text
        assert signed_request(client, repo, 'POST', claim_path).status_code == 403
        candidate = {'foods': [{'food_name': 'synthetic oats', 'estimated_weight_g': 50,
                      'calories': 100, 'protein': 4, 'carbs': 16, 'fat': 2, 'confidence': 0.8}],
                     'summary': 'synthetic estimate only'}
        result_path = f'/v1/device/jobs/{job_id}/result'
        result = signed_request(client, repo, 'POST', result_path,
            body={'execute_id': execute_id, 'candidate': candidate})
        assert result.status_code == 200 and result.json()['status'] == 'pending_user_confirmation'
        assert signed_request(client, repo, 'POST', result_path,
            body={'execute_id': execute_id, 'candidate': candidate}).status_code == 403
        status = client.get(f'/v1/meal-analysis/grants/{job_id}',
            headers={'Authorization': 'Bearer a-jwt', 'Origin': 'https://pwa.example.test'}).json()
        assert status['candidate']['foods'][0]['food_name'] == 'synthetic oats'
        assert repo.official_meals == {MEAL_A: A, MEAL_B: B}
    finally:
        client.close()


def test_issued_job_id_is_returned_when_followup_status_fails():
    repo, service, client = setup()
    original = repo.status
    try:
        repo.status = lambda jwt, job_id: (_ for _ in ()).throw(AuthorizationDenied('jwt expired'))
        issued = issue(client)
        assert issued.status_code == 201
        assert UUID(issued.json()['job_id']) in repo.jobs
        assert issued.json()['status'] == 'issued'
    finally:
        repo.status = original
        client.close()


def test_revoke_blocks_claim_result_and_device_replay():
    repo, service, client = setup()
    try:
        job_id = issue(client).json()['job_id']
        claim_path = f'/v1/device/jobs/{job_id}/claim'
        assert client.delete('/v1/meal-analysis/grants/' + job_id,
            headers={'Authorization': 'Bearer b-jwt', 'Origin': 'https://pwa.example.test'}).status_code == 403
        assert client.delete('/v1/meal-analysis/grants/' + job_id,
            headers={'Authorization': 'Bearer a-jwt', 'Origin': 'https://pwa.example.test'}).json()['revoked'] is True
        assert signed_request(client, repo, 'POST', claim_path).status_code == 403
        second_id = issue(client).json()['job_id']
        claimed = signed_request(client, repo, 'POST', f'/v1/device/jobs/{second_id}/claim')
        assert claimed.status_code == 200
        exec_id = claimed.json()['execute_id']
        assert client.delete('/v1/meal-analysis/grants/' + second_id,
            headers={'Authorization': 'Bearer a-jwt', 'Origin': 'https://pwa.example.test'}).json()['revoked'] is True
        assert signed_request(client, repo, 'GET',
            f'/v1/device/jobs/{second_id}/executions/{exec_id}/access').status_code == 403
        body = {'execute_id': exec_id, 'candidate': {'foods': [
            {'food_name': 'synthetic', 'calories': 1, 'protein': 1, 'carbs': 1, 'fat': 1}]}}
        path = f'/v1/device/jobs/{second_id}/result'
        assert signed_request(client, repo, 'POST', path, body=body).status_code == 403
        nonce = uuid4().hex
        assert signed_request(client, repo, 'GET', '/v1/device/jobs/next', nonce=nonce).status_code == 200
        assert signed_request(client, repo, 'GET', '/v1/device/jobs/next', nonce=nonce).status_code == 403
        assert repo.official_meals == {MEAL_A: A, MEAL_B: B}
    finally:
        client.close()


def test_device_client_refuses_cross_origin_redirects_with_hmac_headers():
    assert NoDeviceRedirects().redirect_request(None, None, 307, 'redirect', {},
        'https://attacker.example/collect') is None


def test_proxy_rejects_plaintext_jwt_and_database_transport():
    with pytest.raises(ValueError, match='HTTPS'):
        SupabaseUserClient('http://db.example.test', 'publishable')
    client = SupabaseUserClient('https://db.example.test', 'publishable')
    with pytest.raises(ValueError, match='verify-full'):
        PostgresJobStore(client, 'postgresql://proxy:password@db.example.test/health?sslmode=disable',
                         TicketDeriver(TICKET_KEY))
    client.close()


def test_operator_device_disable_takes_effect_on_next_request_without_restart():
    repo, service, client = setup()
    try:
        job_id = issue(client).json()['job_id']
        assert signed_request(client, repo, 'GET', '/v1/device/jobs/next').status_code == 200
        repo.disabled.add('muse-vm-dev')
        assert signed_request(client, repo, 'GET', '/v1/device/jobs/next').status_code == 403
        assert signed_request(client, repo, 'POST', f'/v1/device/jobs/{job_id}/claim').status_code == 403
        assert issue(client).status_code == 403
    finally:
        client.close()


def test_large_signed_device_body_is_rejected_without_saving():
    repo, service, client = setup()
    try:
        job_id = issue(client).json()['job_id']
        body = {'execute_id': str(uuid4()), 'candidate': {'foods': [
            {'food_name': 'synthetic', 'calories': 1, 'protein': 1, 'carbs': 1, 'fat': 1}],
            'summary': 'x' * 70000}}
        result = signed_request(client, repo, 'POST', f'/v1/device/jobs/{job_id}/result', body=body)
        assert result.status_code == 413
        assert repo.jobs[UUID(job_id)]['candidate'] is None
    finally:
        client.close()


def test_device_tamper_expiry_candidate_schema_and_parallel_claim():
    repo, service, client = setup()
    try:
        job_id = issue(client).json()['job_id']
        path = f'/v1/device/jobs/{job_id}/claim'
        assert signed_request(client, repo, 'POST', path, key=DEVICE_B).status_code == 403
        assert signed_request(client, repo, 'POST', path, timestamp=repo.clock-120).status_code == 403
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: signed_request(client, repo, 'POST', path).status_code,
                                     range(4)))
        assert statuses.count(200) == 1 and statuses.count(403) == 3
        execute_id = repo.jobs[UUID(job_id)]['execute_id']
        invalid = {'execute_id': str(execute_id), 'candidate': {'foods': [
            {'food_name': 'synthetic', 'calories': 1, 'protein': 1, 'carbs': 1, 'fat': 1}],
            'photo_url': 'https://not-allowed.example'}}
        assert signed_request(client, repo, 'POST', f'/v1/device/jobs/{job_id}/result',
                              body=invalid).status_code == 422
        repo.clock += 430
        valid = {'execute_id': str(execute_id), 'candidate': {'foods': [
            {'food_name': 'synthetic', 'calories': 1, 'protein': 1, 'carbs': 1, 'fat': 1}]}}
        assert signed_request(client, repo, 'POST', f'/v1/device/jobs/{job_id}/result',
                              body=valid).status_code == 403
        expired_id = issue(client).json()['job_id']
        repo.clock += 121
        assert signed_request(client, repo, 'POST', f'/v1/device/jobs/{expired_id}/claim').status_code == 403
        assert repo.official_meals == {MEAL_A: A, MEAL_B: B}
    finally:
        client.close()
