"""User-JWT meal service; every multi-row write is one atomic PostgREST RPC.

The publishable key is public. A service-role key is deliberately not accepted here:
RPC ownership is bound to auth.uid() from the normal user's JWT.
"""
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
import httpx
from app.schemas.meal import MealInput, nutrition_totals, CANONICAL_IMAGE_PATH


class PhotoCleanupError(RuntimeError):
    """The meal was deleted, but its private object still needs cleanup."""


def day_bounds(day: date, timezone_name: str = 'Asia/Shanghai') -> tuple[str, str]:
    zone = ZoneInfo(timezone_name)
    start = datetime.combine(day, time.min, zone)
    end = datetime.combine(day + timedelta(days=1), time.min, zone)
    return start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()


class MealService:
    def __init__(self, url: str, publishable_key: str, access_token: str,
                 user_id: UUID, client: httpx.Client | None = None):
        if not all((url, publishable_key, access_token)):
            raise ValueError('Supabase URL, publishable key, and user JWT required')
        self.user_id = user_id
        self._root = url.rstrip('/')
        self._headers = {'apikey': publishable_key, 'Authorization': f'Bearer {access_token}'}
        self._client = client or httpx.Client(timeout=httpx.Timeout(15.0), follow_redirects=False)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _payload(self, value: MealInput | dict) -> dict:
        meal = MealInput.model_validate(value)
        if meal.image_path and not meal.image_path.startswith(f'{self.user_id}/'):
            raise ValueError('image_path must belong to authenticated user')
        return meal.model_dump(mode='json', exclude_none=True)

    def create(self, value: MealInput | dict) -> dict:
        response = self._client.post(self._root + '/rest/v1/rpc/create_meal',
            headers=self._headers, json={'p_payload': self._payload(value)})
        response.raise_for_status()
        return response.json()

    def update(self, meal_id: UUID, value: MealInput | dict) -> dict:
        response = self._client.post(self._root + '/rest/v1/rpc/update_meal',
            headers=self._headers,
            json={'p_meal_id': str(meal_id), 'p_payload': self._payload(value)})
        response.raise_for_status()
        return response.json()

    def list_day(self, day: date, meal_type: str | None = None,
                 timezone_name: str = 'Asia/Shanghai') -> list[dict]:
        start, end = day_bounds(day, timezone_name)
        params = {'select': '*,meal_items(*)', 'user_id': f'eq.{self.user_id}',
                  'eaten_at': f'gte.{start}', 'order': 'eaten_at.asc'}
        # PostgREST needs a single logical 'and' to bound the same column twice.
        params.pop('eaten_at')
        params['and'] = f'(eaten_at.gte.{start},eaten_at.lt.{end})'
        if meal_type:
            if meal_type not in ('breakfast', 'lunch', 'dinner', 'snack'):
                raise ValueError('unsupported meal type')
            params['meal_type'] = f'eq.{meal_type}'
        response = self._client.get(self._root + '/rest/v1/meal_records',
                                    headers=self._headers, params=params)
        response.raise_for_status()
        return response.json()

    def daily_totals(self, day: date, timezone_name: str = 'Asia/Shanghai') -> dict[str, Decimal]:
        rows = self.list_day(day, timezone_name=timezone_name)
        return {name: sum((Decimal(str(row[name])) for row in rows), Decimal(0))
                for name in ('total_calories', 'total_protein', 'total_carbs', 'total_fat')}

    def delete(self, meal_id: UUID, photo_service: 'MealPhotoService | None' = None) -> bool:
        # Read under the user's JWT; RLS hides other users' image paths.
        response = self._client.get(self._root + '/rest/v1/meal_records',
            headers=self._headers, params={'id': f'eq.{meal_id}', 'user_id': f'eq.{self.user_id}',
                                           'select': 'id,image_path'})
        response.raise_for_status()
        rows = response.json()
        if not rows:
            return False
        if rows[0].get('image_path') and photo_service is None:
            raise ValueError('photo service required to clean up existing meal image')
        response = self._client.post(self._root + '/rest/v1/rpc/delete_meal',
            headers=self._headers, json={'p_meal_id': str(meal_id)})
        response.raise_for_status()
        deleted = bool(response.json())
        if deleted and rows[0].get('image_path') and photo_service:
            try:
                photo_service.delete(rows[0]['image_path'])
            except (httpx.HTTPError, ValueError) as exc:
                raise PhotoCleanupError('meal deleted; private photo cleanup needed') from exc
        return deleted


class MealPhotoService:
    """Storage operations use normal user JWT; signed URLs are short-lived bearer links."""
    _MIMES = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/heic': 'heic'}

    def __init__(self, url: str, publishable_key: str, access_token: str,
                 user_id: UUID, client: httpx.Client | None = None):
        self.user_id = user_id
        self._root = url.rstrip('/') + '/storage/v1/object'
        self._headers = {'apikey': publishable_key, 'Authorization': f'Bearer {access_token}'}
        self._client = client or httpx.Client(timeout=httpx.Timeout(20.0), follow_redirects=False)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _own_path(self, path: str) -> str:
        if not path.startswith(f'{self.user_id}/') or not CANONICAL_IMAGE_PATH.fullmatch(path):
            raise ValueError('photo path belongs to another user or is unsafe')
        return path

    def upload(self, image: bytes, content_type: str) -> str:
        if content_type not in self._MIMES or not image or len(image) > 10 * 1024 * 1024:
            raise ValueError('unsupported photo type or size')
        path = f'{self.user_id}/{uuid4()}.{self._MIMES[content_type]}'
        response = self._client.post(self._root + '/meal-photos/' + path,
            headers={**self._headers, 'Content-Type': content_type, 'x-upsert': 'false'},
            content=image)
        response.raise_for_status()
        return path

    def signed_url(self, path: str, seconds: int = 60) -> str:
        self._own_path(path)
        if not 1 <= seconds <= 60:
            raise ValueError('signed photo links expire within 60 seconds')
        response = self._client.post(self._root + '/sign/meal-photos/' + path,
            headers=self._headers, json={'expiresIn': seconds})
        response.raise_for_status()
        signed = response.json()['signedURL']
        return signed if signed.startswith('https://') else self._root.rsplit('/object', 1)[0] + signed

    def delete(self, path: str) -> None:
        self._own_path(path)
        response = self._client.delete(self._root + '/meal-photos/' + path, headers=self._headers)
        response.raise_for_status()


class MockMealService:
    """In-memory atomic test double; no network, account, or real personal data."""
    def __init__(self, user_id: UUID, shared: dict | None = None):
        self.user_id = user_id
        self.rows = shared if shared is not None else {}

    def create(self, value: MealInput | dict) -> dict:
        meal = MealInput.model_validate(value)
        if meal.image_path and not meal.image_path.startswith(f'{self.user_id}/'):
            raise ValueError('photo belongs to another user')
        key = (str(self.user_id), meal.client_request_id)
        payload = meal.model_dump(mode='json', exclude_none=True)
        for row in self.rows.values():
            if (row['user_id'], row['client_request_id']) == key:
                if row['_original_payload'] != payload:
                    raise ValueError('client_request_id conflicts with another payload')
                return {k: v for k, v in row.items() if k != '_original_payload'} | {'duplicate': True}
        row = {'id': str(uuid4()), 'user_id': str(self.user_id), **payload,
               **{key: str(val) for key, val in nutrition_totals(meal.items).items()},
               'duplicate': False, '_original_payload': payload}
        self.rows[row['id']] = row
        return {k: v for k, v in row.items() if k != '_original_payload'}

    def update(self, meal_id: UUID, value: MealInput | dict) -> dict:
        row = self.rows.get(str(meal_id))
        if not row or row['user_id'] != str(self.user_id):
            raise LookupError('meal not found')
        meal = MealInput.model_validate(value)
        if meal.image_path and not meal.image_path.startswith(f'{self.user_id}/'):
            raise ValueError('photo belongs to another user')
        updated = meal.model_dump(mode='json', exclude_none=True)
        updated.pop('client_request_id', None)  # immutable deduplication key
        row.update(updated)
        row['_original_payload'] = None  # old create retry now conflicts rather than returning changed content
        row.update({key: str(val) for key, val in nutrition_totals(meal.items).items()})
        return {k: v for k, v in row.items() if k != '_original_payload'}

    def list_day(self, day: date, meal_type: str | None = None,
                 timezone_name: str = 'Asia/Shanghai') -> list[dict]:
        zone = ZoneInfo(timezone_name)
        return [{k: v for k, v in row.items() if k != '_original_payload'} for row in self.rows.values()
                if row['user_id'] == str(self.user_id)
                and datetime.fromisoformat(row['eaten_at']).astimezone(zone).date() == day
                and (meal_type is None or row['meal_type'] == meal_type)]

    def daily_totals(self, day: date) -> dict[str, Decimal]:
        rows = self.list_day(day)
        return {name: sum((Decimal(row[name]) for row in rows), Decimal(0))
                for name in ('total_calories', 'total_protein', 'total_carbs', 'total_fat')}

    def delete(self, meal_id: UUID) -> bool:
        row = self.rows.get(str(meal_id))
        if not row or row['user_id'] != str(self.user_id):
            return False
        del self.rows[str(meal_id)]
        return True
