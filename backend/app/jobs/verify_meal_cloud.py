"""Stage 2 Development-only synthetic meal/RLS/storage integration checks.

Creates two example.invalid Auth users and synthetic data. Does not reset the database
or remove prior users/records; deletes only meals/photos created in this test.
Passwords and JWTs remain in memory and are never printed.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4
import base64
import os
import subprocess
import secrets
import httpx
from dotenv import dotenv_values
from pydantic import ValidationError
from app.config.settings import Settings
from app.services.meal_service import MealService, MealPhotoService

EXPECTED = 'https://jtkhpekamdwmodekufov.supabase.co'
PNG_1PX = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lS8AAAAASUVORK5CYII=')


def check(ok: bool, label: str) -> None:
    if not ok:
        raise AssertionError(label)
    print('PASS:', label)


def meal(kind: str, key: str, eaten_at: str, calories: int = 100, image_path: str | None = None) -> dict:
    return {'meal_type': kind, 'client_request_id': key, 'eaten_at': eaten_at,
            'analysis_status': 'confirmed', 'estimated': True, 'image_path': image_path,
            'items': [
                {'food_name': 'synthetic oats', 'estimated_weight_g': 50, 'calories': calories,
                 'protein': 4, 'carbs': 16, 'fat': 2, 'estimated': True, 'confidence': 0.7},
                {'food_name': 'synthetic egg', 'estimated_weight_g': 60, 'calories': 70,
                 'protein': 6, 'carbs': 1, 'fat': 5, 'estimated': False, 'confidence': 1},
            ]}


def main() -> None:
    config = Settings()
    url = str(config.supabase_url).rstrip('/')
    check(url == EXPECTED, 'only Development project selected')
    root = Path(__file__).resolve().parents[3]
    public = dotenv_values(root / 'frontend' / '.env.local').get('VITE_SUPABASE_PUBLISHABLE_KEY')
    check(bool(public) and public != config.supabase_secret_key, 'publishable key distinct from backend secret')
    admin_headers = {'apikey': config.supabase_secret_key,
                     'Authorization': f'Bearer {config.supabase_secret_key}'}
    tag = uuid4().hex[:12]
    with httpx.Client(timeout=httpx.Timeout(25.0)) as http:
        accounts = []
        for letter in ('a', 'b'):
            email = f'phh-meal-s2-{tag}-{letter}@example.invalid'
            password = secrets.token_urlsafe(32)
            user = http.post(url + '/auth/v1/admin/users', headers=admin_headers,
                             json={'email': email, 'password': password, 'email_confirm': True})
            check(user.status_code in (200, 201), f'create synthetic user {letter} HTTP {user.status_code}')
            uid = UUID(user.json()['id'])
            auth = http.post(url + '/auth/v1/token', params={'grant_type': 'password'},
                             headers={'apikey': public}, json={'email': email, 'password': password})
            check(auth.status_code == 200 and bool(auth.json().get('access_token')),
                  f'normal JWT user {letter} login HTTP {auth.status_code}')
            accounts.append((uid, auth.json()['access_token']))
        (a_id, a_jwt), (b_id, b_jwt) = accounts
        print('Synthetic user UUIDs:', a_id, b_id)
        a = MealService(url, public, a_jwt, a_id, http)
        b = MealService(url, public, b_jwt, b_id, http)
        a_photo = MealPhotoService(url, public, a_jwt, a_id, http)
        b_photo = MealPhotoService(url, public, b_jwt, b_id, http)
        timestamp = datetime.now(timezone.utc).isoformat()
        local_day = datetime.now(timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo('Asia/Shanghai')).date()
        breakfast = meal('breakfast', tag + '-breakfast', timestamp)
        lunch = meal('lunch', tag + '-lunch', timestamp, 200)
        a_breakfast = a.create(breakfast)
        check(a_breakfast['total_calories'] == 170 and a_breakfast['duplicate'] is False,
              'create breakfast and sum two foods atomically')
        a_lunch = a.create(lunch)
        check(a_lunch['total_calories'] == 270, 'create lunch with multiple foods')
        duplicate = a.create(breakfast)
        check(duplicate['id'] == a_breakfast['id'] and duplicate['duplicate'] is True,
              'duplicate client_request_id returns same meal')
        check(len(a.list_day(local_day)) == 2, 'daily query returns breakfast and lunch')
        check(a.daily_totals(local_day)['total_calories'] == Decimal(440), 'daily nutrition sums 440 kcal')
        changed = meal('breakfast', tag + '-breakfast', timestamp, 130)
        changed['items'][0]['estimated_weight_g'] = 65
        updated = a.update(UUID(a_breakfast['id']), changed)
        check(updated['total_calories'] == 200, 'weight and nutrition edit updates meal totals')
        check(a.daily_totals(local_day)['total_calories'] == Decimal(470), 'daily totals recomputed after edit')
        try:
            a.create(breakfast)
        except httpx.HTTPStatusError as exc:
            check(exc.response.status_code in (400, 409), 'old request key cannot return changed meal')
        else:
            raise AssertionError('changed meal accepted stale original create request')
        b_breakfast = b.create(meal('breakfast', tag + '-breakfast', timestamp, 300))
        check(b_breakfast['total_calories'] == 370, 'user B can reuse request ID independently')
        check(len(a.list_day(local_day)) == 2 and len(b.list_day(local_day)) == 1,
              'each normal JWT sees only its own meals')
        direct_a = {'apikey': public, 'Authorization': f'Bearer {a_jwt}'}
        direct_b = {'apikey': public, 'Authorization': f'Bearer {b_jwt}'}
        rest = url + '/rest/v1/'
        b_items = http.get(rest + 'meal_items', headers=direct_b,
                           params={'meal_id': f'eq.{b_breakfast["id"]}', 'select': 'id,user_id'})
        check(b_items.status_code == 200 and len(b_items.json()) == 2, 'B reads both owned meal items')
        a_items = http.get(rest + 'meal_items', headers=direct_a,
                           params={'meal_id': f'eq.{b_breakfast["id"]}', 'select': 'id'})
        check(a_items.status_code == 200 and a_items.json() == [], 'A cannot read B items by meal_id')
        try:
            a.update(UUID(b_breakfast['id']), changed)
        except httpx.HTTPStatusError as exc:
            check(exc.response.status_code == 403, 'A cannot update B meal (HTTP 403)')
            check(b.list_day(local_day)[0]['total_calories'] == 370,
                  'failed cross-user update leaves B meal unchanged')
        else:
            raise AssertionError('A updated another user meal')
        check(not a.delete(UUID(b_breakfast['id'])), 'A cannot delete B meal')
        direct = http.post(rest + 'meal_items', headers=direct_a,
            json={'meal_id': a_breakfast['id'], 'user_id': str(a_id), 'food_name': 'bypass',
                  'calories': 1, 'protein': 0, 'carbs': 0, 'fat': 0})
        check(direct.status_code in (401, 403), 'direct item writes cannot bypass atomic RPC')
        direct_parent = http.post(rest + 'meal_records', headers=direct_a,
            json={'user_id': str(a_id), 'meal_type': 'snack', 'eaten_at': timestamp})
        check(direct_parent.status_code in (401, 403), 'direct parent writes cannot bypass atomic RPC')
        service_rpc = http.post(rest + 'rpc/create_meal', headers=admin_headers,
            json={'p_payload': meal('snack', tag + '-service-role', timestamp)})
        check(service_rpc.status_code in (401, 403, 404),
              'Service Role cannot execute meal RPC')
        def own_row_and_items():
            parent = http.get(rest + 'meal_records', headers=direct_a,
                params={'id': f'eq.{a_breakfast["id"]}', 'select': 'id,meal_type,image_path,total_calories,request_hash'})
            items = http.get(rest + 'meal_items', headers=direct_a,
                params={'meal_id': f'eq.{a_breakfast["id"]}', 'select': 'id,estimated_weight_g,calories,confidence', 'order': 'id.asc'})
            check(parent.status_code == 200 and items.status_code == 200,
                  'read synthetic meal and items for rollback baseline')
            return parent.json(), items.json()
        baseline = own_row_and_items()
        bad_cases = {
            'other-uuid-path': {'image_path': f'{b_id}/{uuid4()}.png'},
            'traversal-path': {'image_path': f'{a_id}/../{uuid4()}.png'},
            'nested-path': {'image_path': f'{a_id}/nested/{uuid4()}.png'},
            'backslash-path': {'image_path': f'{a_id}/x\\\\{uuid4()}.png'},
            'negative-weight': {'estimated_weight_g': -1},
            'invalid-confidence': {'confidence': 1.25},
            'nonfinite-weight': {'estimated_weight_g': 'NaN'},
            'nonfinite-calories': {'calories': 'Infinity'},
            'invalid-meal-type': {'meal_type': 'brunch'},
        }
        for label, fields in bad_cases.items():
            candidate = meal('snack', tag + '-' + label, timestamp)
            if 'image_path' in fields or 'meal_type' in fields:
                candidate.update(fields)
            else:
                candidate['items'][1].update(fields)
            denied = http.post(rest + 'rpc/create_meal', headers=direct_a, json={'p_payload': candidate})
            check(denied.status_code >= 400, f'normal JWT direct create rejects {label}')
            leftover = http.get(rest + 'meal_records', headers=direct_a,
                params={'client_request_id': f'eq.{tag}-{label}', 'select': 'id'})
            check(leftover.status_code == 200 and leftover.json() == [],
                  f'invalid {label} creates no partial parent')
            changed = dict(candidate, client_request_id=tag + '-breakfast')
            denied_update = http.post(rest + 'rpc/update_meal', headers=direct_a,
                json={'p_meal_id': a_breakfast['id'], 'p_payload': changed})
            check(denied_update.status_code >= 400, f'normal JWT direct update rejects {label}')
            check(own_row_and_items() == baseline, f'invalid {label} update rolls back parent and items')
        invalid = meal('snack', tag + '-invalid', timestamp)
        invalid['items'][1]['calories'] = -1
        failed = http.post(rest + 'rpc/create_meal', headers=direct_a,
                           json={'p_payload': invalid})
        check(failed.status_code in (400, 409), 'invalid item aborts full transaction')
        absent = http.get(rest + 'meal_records', headers=direct_a,
            params={'client_request_id': f'eq.{tag}-invalid', 'select': 'id'})
        check(absent.status_code == 200 and absent.json() == [], 'failed insert leaves no parent record')
        with_photo = b_photo.upload(PNG_1PX, 'image/png')
        check(with_photo.startswith(f'{b_id}/'), 'B uploads synthetic private image in own namespace')
        a_foreign_photo = meal('snack', tag + '-real-b-photo', timestamp, image_path=with_photo)
        denied_foreign_photo = http.post(rest + 'rpc/create_meal', headers=direct_a,
                                         json={'p_payload': a_foreign_photo})
        check(denied_foreign_photo.status_code >= 400, 'A normal JWT cannot link B existing private photo')
        absent_photo = http.get(rest + 'meal_records', headers=direct_a,
            params={'client_request_id': f'eq.{tag}-real-b-photo', 'select': 'id'})
        check(absent_photo.status_code == 200 and absent_photo.json() == [],
              'foreign photo rejection leaves no meal record')
        signed = b_photo.signed_url(with_photo, 30)
        check('token=' in signed and 'meal-photos' in signed, 'B obtains 30-second signed link')
        signed_cross = http.post(url + '/storage/v1/object/sign/meal-photos/' + with_photo,
                                 headers=direct_a, json={'expiresIn': 30})
        check(signed_cross.status_code in (400, 401, 403, 404),
              'A cannot generate link for B private image')
        storage_cross = http.get(url + '/storage/v1/object/authenticated/meal-photos/' + with_photo,
                                 headers=direct_a)
        check(storage_cross.status_code in (400, 401, 403, 404), 'A cannot download B photo')
        b_with_photo = b.update(UUID(b_breakfast['id']),
                                meal('breakfast', tag + '-breakfast', timestamp, 300, with_photo))
        check(b_with_photo['image_path'] == with_photo, 'B links private photo to owned meal')
        with pytest_validation_error():
            b.create(meal('snack', tag + '-bad-photo', timestamp, image_path=f'{a_id}/wrong.png'))
        check(a.delete(UUID(a_lunch['id'])), 'A deletes lunch and its details')
        check(a.daily_totals(local_day)['total_calories'] == Decimal(200),
              'daily totals after deletion exclude lunch')
        check(b.delete(UUID(b_breakfast['id']), b_photo), 'B deletes meal and corresponding photo')
        missing = http.get(url + '/storage/v1/object/authenticated/meal-photos/' + with_photo,
                           headers=direct_b)
        check(missing.status_code in (400, 404), 'deleted private image is no longer readable')
        node_env = os.environ.copy()
        node_env.pop('SUPABASE_SECRET_KEY', None)
        node_env.pop('SUPABASE_SERVICE_ROLE_KEY', None)
        node_env['SUPABASE_SMOKE_JWT'] = a_jwt  # ephemeral process env, never persisted or printed
        frontend_dir = root / 'frontend'
        runner = 'npx.cmd' if os.name == 'nt' else 'npx'
        smoke = subprocess.run([runner, '--no-install', 'vitest', 'run',
                                'src/services/meals.smoke.test.ts', '--mode', 'integration'],
                               cwd=frontend_dir, env=node_env, check=False)
        check(smoke.returncode == 0, 'frontend official SDK live RLS meal/items query')
        print('Synthetic run tag:', tag)
        print('No real health data, passwords, JWTs, or keys printed.')


class pytest_validation_error:
    def __enter__(self): return self
    def __exit__(self, kind, error, tb):
        if kind is ValidationError or kind is ValueError:
            print('PASS: cross-user photo path rejected before network request')
            return True
        if kind is None:
            raise AssertionError('cross-user photo path accepted')
        return False


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__, '(details suppressed)')
        raise SystemExit(1)
