from datetime import date
from decimal import Decimal
from uuid import UUID
import httpx
import pytest
from pydantic import ValidationError
from app.schemas.meal import MealInput, nutrition_totals
from app.services.meal_service import MealService, MealPhotoService, MockMealService, day_bounds, PhotoCleanupError

A = UUID('00000000-0000-4000-8000-000000000001')
B = UUID('00000000-0000-4000-8000-000000000002')


def meal(kind='breakfast', req='one', calories='100'):
    return {'meal_type': kind, 'eaten_at': '2026-12-13T08:00:00+08:00',
            'client_request_id': req, 'analysis_status': 'confirmed',
            'items': [{'food_name': '燕麦', 'estimated_weight_g': 50, 'calories': calories,
                       'protein': 4, 'carbs': 16, 'fat': 2, 'estimated': True, 'confidence': 0.7},
                      {'food_name': '鸡蛋', 'estimated_weight_g': 60, 'calories': 70,
                       'protein': 6, 'carbs': 1, 'fat': 5, 'estimated': False, 'confidence': 1}]}


def test_model_validates_multi_food_and_nutrition():
    model = MealInput.model_validate(meal())
    assert len(model.items) == 2
    assert nutrition_totals(model.items) == {'total_calories': Decimal(170),
        'total_protein': Decimal(10), 'total_carbs': Decimal(17), 'total_fat': Decimal(7)}
    for change in ({'eaten_at': '2026-12-13T08:00:00'}, {'meal_type': 'brunch'},
                   {'items': []}, {'items': [{'food_name': ' ', 'calories': 1, 'protein': 0, 'carbs': 0, 'fat': 0}]},
                   {'user_id': str(B)},
                   {'items': [meal()['items'][0] | {'estimated_weight_g': -1}]},
                   {'items': [meal()['items'][0] | {'confidence': 1.2}]},
                   {'items': [meal()['items'][0] | {'calories': 'Infinity'}]},
                   {'image_path': f'{A}/../photo.jpg'},
                   {'image_path': f'{A}/nested/00000000-0000-4000-8000-000000000003.jpg'}):
        with pytest.raises(ValidationError):
            MealInput.model_validate(meal() | change)


def test_mock_breakfast_lunch_edit_totals_dedup_and_delete():
    repo = MockMealService(A)
    breakfast = repo.create(meal())
    lunch = repo.create(meal('lunch', 'two', '200'))
    assert breakfast['total_calories'] == '170'
    assert lunch['total_calories'] == '270'
    assert repo.create(meal())['duplicate'] is True
    assert len(repo.list_day(date(2026, 12, 13), 'breakfast')) == 1
    assert repo.daily_totals(date(2026, 12, 13))['total_calories'] == Decimal(440)
    changed = meal('breakfast', 'one', '130')
    changed['items'][0]['estimated_weight_g'] = 65
    updated = repo.update(UUID(breakfast['id']), changed)
    assert updated['items'][0]['estimated_weight_g'] == '65'
    assert repo.daily_totals(date(2026, 12, 13))['total_calories'] == Decimal(470)
    changed['meal_type'] = 'dinner'
    assert repo.update(UUID(breakfast['id']), changed)['meal_type'] == 'dinner'
    assert len(repo.list_day(date(2026, 12, 13), 'dinner')) == 1
    with pytest.raises(ValueError):
        repo.create(meal())  # old request key cannot silently revive changed payload
    assert repo.delete(UUID(lunch['id']))
    assert repo.daily_totals(date(2026, 12, 13))['total_calories'] == Decimal(200)


def test_two_user_isolation_and_duplicate_conflict():
    shared = {}
    a, b = MockMealService(A, shared), MockMealService(B, shared)
    a_row = a.create(meal(req='same'))
    b_row = b.create(meal(req='same'))
    assert len(a.list_day(date(2026, 12, 13))) == 1
    assert len(b.list_day(date(2026, 12, 13))) == 1
    assert not a.delete(UUID(b_row['id']))
    with pytest.raises(LookupError):
        a.update(UUID(b_row['id']), meal())
    assert b_row['id'] in shared and a_row['id'] in shared
    with pytest.raises(ValueError):
        a.create(meal(req='same', calories='999'))


def test_day_bounds_respect_shanghai_local_midnight():
    start, end = day_bounds(date(2026, 12, 13))
    assert start.startswith('2026-12-12T16:00:00')
    assert end.startswith('2026-12-13T16:00:00')


def test_rpc_calls_normal_jwt_and_never_trust_payload_user_id():
    requests = []
    def handler(request):
        requests.append(request)
        assert request.headers['authorization'] == 'Bearer synthetic-user-jwt'
        if request.url.path.endswith('/create_meal'):
            return httpx.Response(200, json={'id': str(A), 'duplicate': False})
        if request.url.path.endswith('/update_meal'):
            return httpx.Response(200, json={'id': str(A)})
        if request.method == 'GET':
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=True)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    service = MealService('https://example.supabase.co', 'public-key', 'synthetic-user-jwt', A, client)
    assert service.create(meal())['duplicate'] is False
    assert service.update(A, meal())['id'] == str(A)
    assert service.list_day(date(2026, 12, 13)) == []
    assert service.daily_totals(date(2026, 12, 13))['total_calories'] == 0
    assert 'user_id' not in requests[0].content.decode()
    assert 'eaten_at.lt.' in str(requests[2].url)
    with pytest.raises(ValidationError):
        service.create(meal() | {'user_id': str(B)})
    with pytest.raises(ValueError):
        service.create(meal() | {'image_path': f'{B}/00000000-0000-4000-8000-000000000004.jpg'})
    client.close()


def test_private_photo_path_and_short_signed_url():
    calls = []
    def handler(request):
        calls.append(request)
        if '/sign/' in request.url.path:
            return httpx.Response(200, json={'signedURL': '/object/sign/meal-photos/private?token=synthetic'})
        return httpx.Response(200, json={'Key': 'ok'})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    photos = MealPhotoService('https://example.supabase.co', 'public-key', 'user-jwt', A, client)
    path = photos.upload(b'fake image bytes', 'image/jpeg')
    assert path.startswith(f'{A}/')
    assert photos.signed_url(path, 30).startswith('https://example.supabase.co/storage/v1/object/sign/')
    photos.delete(path)
    assert all(c.headers['authorization'] == 'Bearer user-jwt' for c in calls)
    for operation in (lambda: photos.delete(f'{B}/bad.jpg'),
                      lambda: photos.signed_url(f'{B}/bad.jpg'),
                      lambda: photos.signed_url(path, 61),
                      lambda: photos.upload(b'', 'image/jpeg')):
        with pytest.raises(ValueError):
            operation()
    client.close()
