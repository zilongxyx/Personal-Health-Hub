"""Run a no-credentials health sample roundtrip; not a scheduler or live sync."""
from datetime import datetime, timezone
from uuid import UUID
from app.schemas.health import HealthSample
from app.services.health_repository import MockHealthRepository


def run_demo() -> dict:
    repository = MockHealthRepository()
    sample = HealthSample(user_id=UUID('00000000-0000-4000-8000-000000000001'),
                          metric='steps', value=3200, unit='count',
                          measured_at=datetime(2026, 12, 11, 8, tzinfo=timezone.utc),
                          source='mock', device_name='unknown', idempotency_key='mock:steps:2026-12-11')
    first = repository.upsert_sample(sample)
    duplicate = repository.upsert_sample(sample)
    rows = repository.list_samples(sample.user_id)
    return {'first_insert': first, 'duplicate_insert': duplicate, 'records': rows}


if __name__ == '__main__':
    import json
    print(json.dumps(run_demo(), ensure_ascii=False))
