"""PostgREST repository and deterministic, credentials-free mock for stage 1."""
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID
import httpx
from app.schemas.health import HealthSample


class HealthRepository(Protocol):
    def upsert_sample(self, sample: HealthSample) -> bool: ...
    def list_samples(self, user_id: UUID) -> list[dict]: ...


class SupabaseHealthRepository:
    """Server-side only. Never instantiate this class in browser or expose its key."""
    def __init__(self, url: str, service_role_key: str, client: httpx.Client | None = None):
        self._client = client or httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False)
        self._own_client = client is None
        self._url = url.rstrip('/') + '/rest/v1/health_samples'
        self._headers = {'apikey': service_role_key,
                         'Authorization': f'Bearer {service_role_key}'}

    def close(self) -> None:
        if self._own_client:
            self._client.close()

    def upsert_sample(self, sample: HealthSample) -> bool:
        # POST with ignore-duplicates is atomic under UNIQUE(user_id,idempotency_key).
        # A successful 201/200 with empty representation does NOT prove an insert.
        response = self._client.post(self._url,
            params={'on_conflict': 'user_id,idempotency_key'},
            headers={**self._headers, 'Prefer': 'resolution=ignore-duplicates,return=representation'},
            json=sample.model_dump(mode='json'))
        response.raise_for_status()
        return bool(response.json())

    def list_samples(self, user_id: UUID) -> list[dict]:
        response = self._client.get(self._url,
            params={'user_id': f'eq.{user_id}', 'order': 'measured_at.desc', 'limit': '100'},
            headers=self._headers)
        response.raise_for_status()
        return response.json()


class MockHealthRepository:
    def __init__(self):
        self._rows: dict[tuple[UUID, str], dict] = {}

    def upsert_sample(self, sample: HealthSample) -> bool:
        key = (sample.user_id, sample.idempotency_key)
        if key in self._rows:
            return False
        row = sample.model_dump(mode='json')
        row['measured_at'] = sample.measured_at.astimezone(timezone.utc).isoformat()
        self._rows[key] = row
        return True

    def list_samples(self, user_id: UUID) -> list[dict]:
        return sorted((row.copy() for (uid, _), row in self._rows.items() if uid == user_id),
                      key=lambda row: datetime.fromisoformat(row['measured_at']), reverse=True)
