from datetime import datetime, timezone
from uuid import UUID
import httpx
import pytest
from pydantic import ValidationError
from app.schemas.health import HealthSample
from app.services.health_repository import MockHealthRepository, SupabaseHealthRepository
from app.jobs.demo_read_write import run_demo

USER = UUID('00000000-0000-4000-8000-000000000001')
OTHER = UUID('00000000-0000-4000-8000-000000000002')


def sample(user_id=USER):
    return HealthSample(user_id=user_id, metric='steps', value=123, unit='count',
                        measured_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
                        source='mock', idempotency_key='sample-1')


def test_mock_read_write_dedup_and_user_scoping():
    repo = MockHealthRepository()
    assert repo.upsert_sample(sample())
    assert not repo.upsert_sample(sample())
    assert repo.list_samples(OTHER) == []
    assert len(repo.list_samples(USER)) == 1
    assert repo.upsert_sample(sample(OTHER))


def test_model_rejects_naive_timestamp_and_negative_values():
    data = sample().model_dump()
    data['value'] = -1
    with pytest.raises(ValidationError):
        HealthSample.model_validate(data)
    data['value'] = 1
    data['measured_at'] = datetime(2026, 12, 11)
    with pytest.raises(ValidationError):
        HealthSample.model_validate(data)


def test_rest_upsert_and_list_use_service_key_only_on_server():
    requests = []
    def handler(request):
        requests.append(request)
        assert request.headers['authorization'] == 'Bearer server-secret'
        if request.method == 'POST':
            assert 'resolution=ignore-duplicates' in request.headers['prefer']
            return httpx.Response(201, json=[{'id': '1'}])
        return httpx.Response(200, json=[{'metric': 'steps'}])
    client = httpx.Client(transport=httpx.MockTransport(handler))
    repo = SupabaseHealthRepository('https://example.supabase.co', 'server-secret', client)
    assert repo.upsert_sample(sample())
    assert repo.list_samples(USER)[0]['metric'] == 'steps'
    assert 'user_id=eq.' in str(requests[1].url)
    assert all('server-secret' not in str(request.url) for request in requests)
    client.close()


def test_rest_duplicate_and_error_propagation():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(201, json=[])))
    assert not SupabaseHealthRepository('https://example.supabase.co', 'secret', client).upsert_sample(sample())
    client.close()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503, json={'message':'down'})))
    with pytest.raises(httpx.HTTPStatusError):
        SupabaseHealthRepository('https://example.supabase.co', 'secret', client).upsert_sample(sample())
    client.close()


def test_demo_read_write():
    result = run_demo()
    assert result['first_insert'] and not result['duplicate_insert']
    assert len(result['records']) == 1
