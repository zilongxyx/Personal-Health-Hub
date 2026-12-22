"""Purely synthetic VM client checks: never call a real endpoint."""
import pytest
from app.jobs import muse_device_synthetic_client as client


def test_disabled_check_requires_rejection(monkeypatch):
    monkeypatch.setattr(client, 'signed', lambda *args, **kwargs: (403, {}))
    client.run_disabled_check('https://synthetic.example', 'muse-vm-dev', b'synthetic')
    monkeypatch.setattr(client, 'signed', lambda *args, **kwargs: (200, {}))
    with pytest.raises(RuntimeError, match='disabled device poll'):
        client.run_disabled_check('https://synthetic.example', 'muse-vm-dev', b'synthetic')


def test_result_submit_is_one_time_and_has_no_private_fields(monkeypatch):
    monkeypatch.setattr(client, 'await_job', lambda *args, **kwargs: '11111111-1111-1111-1111-111111111111')
    monkeypatch.setattr(client, 'claim_once', lambda *args, **kwargs: {'execute_id':
        '22222222-2222-2222-2222-222222222222'})
    seen = []
    def fake_signed(origin, device_id, key, method, path, body=b'', **kwargs):
        seen.append((method, path, body, kwargs))
        if kwargs.get('wrong_key'):
            return (403, {})
        if path.endswith('/access'):
            return (200, {'allowed': True})
        if path.endswith('/result'):
            return (200, {'accepted': True}) if sum(p.endswith('/result') for _, p, _, _ in seen) == 1 else (403, {})
        raise AssertionError('unexpected call')
    monkeypatch.setattr(client, 'signed', fake_signed)
    client.run_result_submit('https://synthetic.example', 'muse-vm-dev', b'synthetic', 180)
    results = [body for method, path, body, _ in seen if path.endswith('/result')]
    assert len(results) == 2 and results[0] == results[1]
    assert b'synthetic oats' in results[0]
    for forbidden in (b'jwt', b'ticket', b'service_role', b'photo_url'):
        assert forbidden not in results[0]
