"""Stage 1.5 synthetic-only integration checks; no reset or destructive cleanup.

Run intentionally once against the dedicated Development project. Creates two test Auth
users and synthetic records, leaving them for audit. Never prints tokens or passwords.
"""
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
import os
import subprocess
import secrets
import httpx
from dotenv import dotenv_values
from app.config.settings import Settings
from app.schemas.health import HealthSample
from app.services.health_repository import SupabaseHealthRepository

EXPECTED_URL = 'https://jtkhpekamdwmodekufov.supabase.co'


class IntegrationFailure(Exception):
    pass


def require(condition: bool, label: str) -> None:
    if not condition:
        raise IntegrationFailure(label)
    print('PASS:', label)


def main() -> None:
    settings = Settings()
    url = str(settings.supabase_url).rstrip('/')
    require(url == EXPECTED_URL, 'target is Development project')
    frontend = dotenv_values(Path(__file__).resolve().parents[3] / 'frontend' / '.env.local')
    publishable = frontend.get('VITE_SUPABASE_PUBLISHABLE_KEY') or ''
    require(bool(publishable) and publishable != settings.supabase_secret_key,
            'public and server keys are separate')
    run_tag = uuid4().hex[:12]
    secret_headers = {'apikey': settings.supabase_secret_key,
                      'Authorization': f'Bearer {settings.supabase_secret_key}'}
    public_headers = {'apikey': publishable}
    with httpx.Client(timeout=httpx.Timeout(20.0)) as client:
        probe = client.get(url + '/rest/v1/health_samples', headers=secret_headers,
                           params={'select': 'id', 'limit': '0'})
        require(probe.status_code == 200,
                f'service role can access health table (HTTP {probe.status_code})')
        users = []
        accounts = []
        for label in ('a', 'b'):
            # Reserved example.invalid ensures no real mailbox receives test traffic.
            email = f'phh-stage15-{run_tag}-{label}@example.invalid'
            password = secrets.token_urlsafe(32)
            response = client.post(url + '/auth/v1/admin/users', headers=secret_headers,
                                   json={'email': email, 'password': password, 'email_confirm': True})
            require(response.status_code in (200, 201), f'create synthetic Auth user {label} (HTTP {response.status_code})')
            user_id = UUID(response.json()['id'])
            sign_in = client.post(url + '/auth/v1/token', params={'grant_type': 'password'},
                                  headers=public_headers, json={'email': email, 'password': password})
            require(sign_in.status_code == 200, f'password sign-in with public key {label} (HTTP {sign_in.status_code})')
            token = sign_in.json().get('access_token', '')
            require(bool(token), f'normal user {label} JWT obtained (not printed)')
            users.append((user_id, {**public_headers, 'Authorization': f'Bearer {token}'}))
            accounts.append((email, password, str(user_id)))
        (a_id, a_headers), (b_id, b_headers) = users
        print('Synthetic test user UUIDs:', str(a_id), str(b_id))
        timestamp = datetime.now(timezone.utc)
        repo = SupabaseHealthRepository(url, settings.supabase_secret_key, client)
        for label, user_id in (('a', a_id), ('b', b_id)):
            sample = HealthSample(user_id=user_id, metric='steps', value=100 if label == 'a' else 200,
                                  unit='count', measured_at=timestamp, source='integration_mock',
                                  device_name='unknown', idempotency_key=f'stage15:{run_tag}:{label}')
            require(repo.upsert_sample(sample), f'Python service inserts synthetic sample {label}')
            require(not repo.upsert_sample(sample), f'unique idempotency suppresses duplicate {label}')
            rows = repo.list_samples(user_id)
            require(len(rows) == 1 and rows[0]['idempotency_key'] == sample.idempotency_key,
                    f'Python service reads back synthetic sample {label}')
        rest = url + '/rest/v1/'
        def query(table: str, headers: dict, **params):
            return client.get(rest + table, headers=headers, params=params)
        for label, owner_id, other_id, jwt_headers in (
            ('A', a_id, b_id, a_headers), ('B', b_id, a_id, b_headers)):
            own = query('health_samples', jwt_headers, select='id,user_id', user_id=f'eq.{owner_id}')
            require(own.status_code == 200 and len(own.json()) == 1,
                    f'normal JWT {label} reads own health sample')
            other = query('health_samples', jwt_headers, select='id', user_id=f'eq.{other_id}')
            require(other.status_code == 200 and other.json() == [],
                    f'normal JWT {label} cannot read other health sample')
            update = client.patch(rest + 'health_samples', headers={**jwt_headers, 'Prefer': 'return=representation'},
                                  params={'user_id': f'eq.{other_id}'}, json={'value': 999})
            require(update.status_code in (401, 403),
                    f'normal JWT {label} cannot update read-only health samples')
        meals = []
        for label, owner_id, jwt_headers in (('A', a_id, a_headers), ('B', b_id, b_headers)):
            response = client.post(rest + 'meal_records', headers={**jwt_headers, 'Prefer': 'return=representation'},
                json={'user_id': str(owner_id), 'meal_type': 'snack', 'eaten_at': timestamp.isoformat(),
                      'total_calories': 1, 'total_protein': 0, 'total_carbs': 0, 'total_fat': 0,
                      'notes': f'stage15 synthetic {run_tag}', 'estimated': True, 'analysis_status': 'pending'})
            require(response.status_code == 201 and len(response.json()) == 1,
                    f'normal JWT {label} inserts own synthetic meal')
            meals.append(response.json()[0]['id'])
        insert_item = client.post(rest + 'meal_items', headers={**b_headers, 'Prefer': 'return=representation'},
            json={'user_id': str(b_id), 'meal_id': meals[1], 'food_name': 'synthetic test food',
                  'estimated_weight_g': 1, 'calories': 1, 'protein': 0, 'carbs': 0, 'fat': 0})
        require(insert_item.status_code == 201, 'B inserts meal item under own meal')
        item_id = insert_item.json()[0]['id']
        for label, jwt_headers in (('A', a_headers), ('B', b_headers)):
            rows = query('meal_items', jwt_headers, select='id', id=f'eq.{item_id}')
            require(rows.status_code == 200 and len(rows.json()) == (0 if label == 'A' else 1),
                    f'normal JWT {label} sees only authorized meal item')
        for method in ('patch', 'delete'):
            kwargs = {'json': {'calories': 999}} if method == 'patch' else {}
            response = getattr(client, method)(rest + 'meal_items', headers={**a_headers, 'Prefer': 'return=representation'},
                params={'id': f'eq.{item_id}'}, **kwargs)
            denied = response.status_code in (401, 403)
            no_rows_changed = response.status_code in (200, 204) and (not response.content or response.json() == [])
            require(denied or no_rows_changed, f'A cannot {method} B meal item')
        cross = client.post(rest + 'meal_items', headers=a_headers,
            json={'user_id': str(a_id), 'meal_id': meals[1], 'food_name': 'invalid cross-owner item',
                  'calories': 1, 'protein': 0, 'carbs': 0, 'fat': 0})
        require(cross.status_code in (400, 403, 409), 'composite FK rejects cross-owner meal item')
        path = f'{b_id}/stage15/{run_tag}.txt'
        object_url = url + '/storage/v1/object/meal-photos/' + path
        upload = client.post(object_url, headers={**b_headers, 'Content-Type': 'text/plain'},
                             content=b'synthetic storage isolation test')
        require(upload.status_code in (200, 201), f'B uploads synthetic private object (HTTP {upload.status_code})')
        read_url = url + '/storage/v1/object/authenticated/meal-photos/' + path
        own_read = client.get(read_url, headers=b_headers)
        require(own_read.status_code == 200, 'B reads own private storage object')
        cross_read = client.get(read_url, headers=a_headers)
        require(cross_read.status_code in (400, 401, 403, 404),
                'A cannot read B private storage object')
        frontend_dir = Path(__file__).resolve().parents[3] / 'frontend'
        node_env = os.environ.copy()
        for key in ('SUPABASE_SECRET_KEY', 'SUPABASE_SERVICE_ROLE_KEY'):
            node_env.pop(key, None)
        for label, (email, password, user_id) in zip(('A', 'B'), accounts):
            node_env[f'PHH_TEST_{label}_EMAIL'] = email
            node_env[f'PHH_TEST_{label}_PASSWORD'] = password
            node_env[f'PHH_TEST_{label}_ID'] = user_id
        sdk_test = subprocess.run(['node', 'scripts/test_auth_switch.mjs'], cwd=frontend_dir,
                                  env=node_env, check=False)
        require(sdk_test.returncode == 0, 'official browser SDK login, logout and user switch')
        runner = 'npx.cmd' if os.name == 'nt' else 'npx'
        vue_test = subprocess.run([runner, '--no-install', 'vitest', 'run',
                                   'src/App.cloud.test.ts', '--mode', 'integration'],
                                  cwd=frontend_dir, env=node_env, check=False)
        require(vue_test.returncode == 0, 'real Supabase Vue component login, read, logout and switch')
        print('Synthetic run tag:', run_tag)
        print('No actual health information, tokens, passwords, or secret values were printed.')


if __name__ == '__main__':
    try:
        main()
    except IntegrationFailure as exc:
        print('FAILED:', exc)
        raise SystemExit(1)
    except Exception as exc:
        print('FAILED: unexpected', type(exc).__name__, '(details suppressed)')
        raise SystemExit(1)
