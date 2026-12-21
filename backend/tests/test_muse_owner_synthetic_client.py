"""Only synthetic responses; never connect to Supabase or Render."""
from uuid import UUID
import pytest
from app.jobs import muse_owner_synthetic_client as owner

MEAL = UUID('11111111-1111-1111-1111-111111111111')
JOB = '22222222-2222-2222-2222-222222222222'


class Response:
    def __init__(self, status, data):
        self.status_code, self.data = status, data
    def json(self): return self.data


class Client:
    def __init__(self, states):
        self.states = iter(states)
        self.calls = []
    def post(self, url, **kwargs):
        self.calls.append(('POST', url, kwargs))
        return Response(201, {'job_id': JOB})
    def get(self, url, **kwargs):
        self.calls.append(('GET', url, kwargs))
        value = next(self.states)
        data = {'status': value}
        if value == 'result_ready':
            data['candidate'] = {'foods': [{'food_name': 'synthetic oats'}],
                                 'summary': 'synthetic test only'}
        return Response(200, data)
    def delete(self, url, **kwargs):
        self.calls.append(('DELETE', url, kwargs))
        return Response(200, {'revoked': True})


def test_owner_result_uses_only_user_jwt_and_synthetic_meal(monkeypatch):
    monkeypatch.setattr(owner.time, 'sleep', lambda _: None)
    client = Client(['issued', 'result_ready'])
    owner.owner_flow(client, 'synthetic-test-jwt', MEAL, 'result-submit')
    grant = client.calls[0]
    assert grant[2]['json'] == {'meal_id': str(MEAL), 'device_id': 'muse-vm-dev',
                                'action': 'analyze_existing_meal'}
    assert grant[2]['headers']['Origin'] == owner.PWA
    assert all(call[0] != 'DELETE' for call in client.calls)


def test_owner_claimed_job_revoke():
    client = Client(['claimed'])
    owner.owner_flow(client, 'synthetic-test-jwt', MEAL, 'revoke-disable')
    assert client.calls[-1][0] == 'DELETE'


def test_owner_rejects_non_synthetic_candidate():
    client = Client(['result_ready'])
    def wrong(url, **kwargs):
        return Response(200, {'status': 'result_ready',
                              'candidate': {'foods': [{'food_name': 'private meal'}]}})
    client.get = wrong
    with pytest.raises(RuntimeError, match='synthetic candidate'):
        owner.owner_flow(client, 'synthetic-test-jwt', MEAL, 'result-submit')
