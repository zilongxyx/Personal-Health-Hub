"""Development-only Stage 3.1 synthetic two-user/database authorization checks.

This script uses the existing ignored backend/frontend environment at RUNTIME only;
never prints passwords, JWTs, ticket bytes, API keys or image paths. It is NOT a
Muse/device deployment and does not provision a privileged proxy LOGIN.
"""
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
import hashlib
import json
import os
import secrets
import subprocess
import httpx
from dotenv import dotenv_values
from app.config.settings import Settings
from app.jobs.verify_meal_cloud import PNG_1PX, meal
from app.services.meal_service import MealService, MealPhotoService
from app.services.muse_authorization import ACTION, SupabaseUserClient, TicketDeriver

EXPECTED = 'https://jtkhpekamdwmodekufov.supabase.co'


def check(condition: bool, label: str):
    if not condition:
        raise AssertionError(label)
    print('PASS:', label)


def sql_query(root: Path, query: str):
    # Only fixed SQL templates containing synthetic, locally-generated UUIDs/hex.
    executable = 'npx.cmd' if os.name == 'nt' else 'npx'
    proc = subprocess.run([executable, '--yes', 'supabase', 'db', 'query', '--remote',
                           '--yes', '--output-format=json', query], cwd=root,
                          capture_output=True, text=True, timeout=90, check=False)
    if proc.returncode != 0:
        raise RuntimeError('Development SQL verification failed (details suppressed)')
    return json.loads(proc.stdout)


def sql_scalar(root: Path, expression: str, column: str):
    rows = sql_query(root, f'select {expression} as {column}')
    if len(rows) != 1:
        raise RuntimeError('Development SQL verification returned unexpected row count')
    return rows[0][column]


def main():
    root = Path(__file__).resolve().parents[3]
    cfg = Settings()
    url = str(cfg.supabase_url).rstrip('/')
    check(url == EXPECTED, 'target is the Development Supabase project only')
    public = dotenv_values(root / 'frontend' / '.env.local').get('VITE_SUPABASE_PUBLISHABLE_KEY')
    check(bool(public) and public != cfg.supabase_secret_key,
          'normal-user publishable key is distinct from test-only admin credential')
    admin = {'apikey': cfg.supabase_secret_key,
             'Authorization': f'Bearer {cfg.supabase_secret_key}'}
    tag = uuid4().hex[:10]
    accounts = []
    created = []
    with httpx.Client(timeout=httpx.Timeout(30)) as http:
        for letter in ('a', 'b'):
            email, password = f'phh-muse-s31-{tag}-{letter}@example.invalid', secrets.token_urlsafe(32)
            response = http.post(url + '/auth/v1/admin/users', headers=admin,
                                 json={'email': email, 'password': password, 'email_confirm': True})
            check(response.status_code in (200, 201), f'synthetic user {letter} created')
            user_id = UUID(response.json()['id'])
            response = http.post(url + '/auth/v1/token', params={'grant_type': 'password'},
                                 headers={'apikey': public}, json={'email': email, 'password': password})
            check(response.status_code == 200, f'synthetic user {letter} received normal JWT')
            accounts.append((user_id, response.json()['access_token']))
        (a_id, a_jwt), (b_id, b_jwt) = accounts
        users = SupabaseUserClient(url, public, http)
        deriver = TicketDeriver(secrets.token_bytes(32))  # synthetic; never persisted
        meals, photos, paths = [], [], []
        try:
            for (uid, jwt), letter in zip(accounts, ('a', 'b')):
                meals.append(MealService(url, public, jwt, uid, http))
                photos.append(MealPhotoService(url, public, jwt, uid, http))
                photo_path = photos[-1].upload(PNG_1PX, 'image/png')
                paths.append(photo_path)
                payload = meal('lunch', f'{tag}-{letter}', datetime.now(timezone.utc).isoformat(),
                               150, photo_path)
                created.append(UUID(meals[-1].create(payload)['id']))
            a_meal, b_meal = created
            a_grant, b_grant = uuid4(), uuid4()
            def issue(jwt, grant_id, meal_id, device='muse-vm-dev'):
                return UUID(users.rpc(jwt, 'issue_meal_analysis_grant', {
                    'p_grant_id': str(grant_id), 'p_meal_id': str(meal_id),
                    'p_device_id': device,
                    'p_ticket_hash': '\\x' + deriver.digest(grant_id, device).hex()}))
            try:
                issue(a_jwt, uuid4(), b_meal)
            except Exception:
                check(True, 'A cannot issue an analysis grant on B meal/photo')
            else:
                raise AssertionError('cross-user grant accepted')
            a_job = issue(a_jwt, a_grant, a_meal)
            b_job = issue(b_jwt, b_grant, b_meal)
            check(bool(a_job and b_job), 'both owners issue distinct bound grants')
            check(users.rpc(b_jwt, 'get_meal_analysis_job', {'p_job_id': str(a_job)}) is None,
                  'B cannot view A grant/job/candidate')
            check(users.rpc(b_jwt, 'revoke_meal_analysis_grant', {'p_job_id': str(a_job)}) is False,
                  'B cannot revoke A grant')
            jwt_a_headers = {'apikey': public, 'Authorization': 'Bearer ' + a_jwt}
            direct = http.post(url + '/rest/v1/rpc/claim_meal_analysis_job',
                               headers=jwt_a_headers,
                               json={'p_job_id': str(a_job), 'p_device_id': 'muse-vm-dev',
                                     'p_ticket': '\\x' + deriver.ticket(a_grant, 'muse-vm-dev').hex()})
            check(direct.status_code in (401, 403, 404),
                  'normal JWT cannot call proxy-only claim even with ticket')
            check(sql_scalar(root, f"public.lookup_meal_analysis_job('{a_job}'::uuid,'muse-vm-dev')",
                             'lookup') is None,
                  'unactivated direct-user grant invisible to device queue')
            check(sql_scalar(root,
                f"public.activate_meal_analysis_job('{a_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(a_grant,'muse-vm-dev').hex()}'::bytea)",
                'activated') is True, 'trusted DB proxy activates only correct HMAC proof')
            check(sql_scalar(root,
                f"public.activate_meal_analysis_job('{b_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(b_grant,'muse-vm-dev').hex()}'::bytea)",
                'activated') is True, 'B grant activated by synthetic proxy proof')
            lookup = sql_scalar(root,
                f"public.lookup_meal_analysis_job('{a_job}'::uuid,'muse-vm-dev')", 'lookup')
            check(lookup['grant_id'] == str(a_grant) and lookup['action'] == ACTION,
                  'device-bound lookup returns only grant UUID/action')
            nonce = uuid4().hex
            check(sql_scalar(root, f"public.consume_meal_analysis_device_nonce('muse-vm-dev','{nonce}')",
                             'consumed') is True and
                  sql_scalar(root, f"public.consume_meal_analysis_device_nonce('muse-vm-dev','{nonce}')",
                             'consumed') is False, 'durable nonce prevents replay across database calls')
            ticket_a = deriver.ticket(a_grant, 'muse-vm-dev').hex()
            check(sql_scalar(root,
                  f"public.claim_meal_analysis_job('{a_job}'::uuid,'muse-other','\\x{ticket_a}'::bytea)",
                  'claim') is None, 'wrong device cannot claim even with ticket bytes')
            claimed_a = sql_scalar(root,
                f"public.claim_meal_analysis_job('{a_job}'::uuid,'muse-vm-dev','\\x{ticket_a}'::bytea)",
                'claim')
            check(claimed_a is not None and UUID(claimed_a['execute_id']),
                  'bound device claims A job atomically')
            check(sql_scalar(root,
                  f"public.claim_meal_analysis_job('{a_job}'::uuid,'muse-vm-dev','\\x{ticket_a}'::bytea)",
                  'claim') is None, 'second claim cannot consume same job')
            check(users.rpc(a_jwt, 'revoke_meal_analysis_grant', {'p_job_id': str(a_job)}) is True,
                  'A can revoke own claimed job')
            check(sql_scalar(root,
                f"public.check_meal_analysis_access('{a_job}'::uuid,'muse-vm-dev','{claimed_a['execute_id']}'::uuid)",
                'access') is False, 'revocation blocks subsequent data access')
            candidate = {'foods': [{'food_name': 'synthetic oats', 'calories': 100,
                         'protein': 4, 'carbs': 16, 'fat': 2, 'estimated': True}],
                         'summary': 'synthetic estimate only'}
            candidate_json = json.dumps(candidate, separators=(',', ':'))
            check(sql_scalar(root,
                f"public.submit_meal_analysis_result('{a_job}'::uuid,'muse-vm-dev','{claimed_a['execute_id']}'::uuid,'{candidate_json}'::jsonb)",
                'submitted') is False, 'revocation blocks result submission')
            ticket_b = deriver.ticket(b_grant, 'muse-vm-dev').hex()
            claimed_b = sql_scalar(root,
                f"public.claim_meal_analysis_job('{b_job}'::uuid,'muse-vm-dev','\\x{ticket_b}'::bytea)",
                'claim')
            check(bool(claimed_b), 'B own grant can be claimed independently')
            bad = json.dumps({**candidate, 'photo_url': 'https://invalid.example/photo'}, separators=(',', ':'))
            check(sql_scalar(root,
                f"public.submit_meal_analysis_result('{b_job}'::uuid,'muse-vm-dev','{claimed_b['execute_id']}'::uuid,'{bad}'::jsonb)",
                'submitted') is False, 'arbitrary photo URL field rejected by DB candidate whitelist')
            check(sql_scalar(root,
                f"public.submit_meal_analysis_result('{b_job}'::uuid,'muse-vm-dev','{claimed_b['execute_id']}'::uuid,'{candidate_json}'::jsonb)",
                'submitted') is True, 'B synthetic result accepted only once')
            check(sql_scalar(root,
                f"public.submit_meal_analysis_result('{b_job}'::uuid,'muse-vm-dev','{claimed_b['execute_id']}'::uuid,'{candidate_json}'::jsonb)",
                'submitted') is False, 'duplicate execute_id/result submission rejected')
            own = users.rpc(b_jwt, 'get_meal_analysis_job', {'p_job_id': str(b_job)})
            check(own['candidate']['foods'][0]['food_name'] == 'synthetic oats',
                  'owner sees unconfirmed candidate only')
            check(users.rpc(a_jwt, 'get_meal_analysis_job', {'p_job_id': str(b_job)}) is None,
                  'A cannot read B candidate')
            formal = http.get(url + '/rest/v1/meal_records',
                headers={'apikey': public, 'Authorization': 'Bearer ' + b_jwt},
                params={'id': f'eq.{b_meal}', 'select': 'analysis_status'})
            check(formal.status_code == 200 and formal.json() == [{'analysis_status': 'confirmed'}],
                  'candidate did not mutate formal confirmed meal')
            original_photo = paths[1]
            overwrite = http.put(url + '/storage/v1/object/meal-photos/' + original_photo,
                headers={**{'apikey': public, 'Authorization': 'Bearer ' + b_jwt},
                         'x-upsert': 'true', 'Content-Type': 'image/png'}, content=PNG_1PX)
            check(overwrite.status_code >= 400,
                  'owner cannot overwrite referenced private photo at same path')
            # Change A meal after issuing a fresh grant; revision must fail at claim.
            change_grant = uuid4()
            change_job = issue(a_jwt, change_grant, a_meal)
            check(sql_scalar(root,
                f"public.activate_meal_analysis_job('{change_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(change_grant,'muse-vm-dev').hex()}'::bytea)",
                'activated') is True, 'new A job activated')
            revised = meal('lunch', f'{tag}-a', datetime.now(timezone.utc).isoformat(), 180, paths[0])
            meals[0].update(a_meal, revised)
            check(sql_scalar(root,
                f"public.claim_meal_analysis_job('{change_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(change_grant,'muse-vm-dev').hex()}'::bytea)",
                'claim') is None, 'monotonic meal revision invalidates stale grant')
            check(users.rpc(a_jwt, 'get_meal_analysis_job', {'p_job_id': str(change_job)})['status'] == 'failed',
                  'snapshot failure is observable to owner without candidate')
            expiry_grant = uuid4()
            expiry_job = issue(a_jwt, expiry_grant, a_meal)
            check(sql_scalar(root,
                f"public.activate_meal_analysis_job('{expiry_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(expiry_grant,'muse-vm-dev').hex()}'::bytea)",
                'activated') is True, 'test grant activated before expiry projection')
            # Simulate elapsed time only on this synthetic test grant; actual DB clock stays real.
            adjusted = sql_query(root, f"update public.analysis_grants set issued_at=pg_catalog.clock_timestamp()-interval '3 minutes', claim_expires_at=pg_catalog.clock_timestamp()-interval '1 second' where grant_id='{expiry_grant}'::uuid returning grant_id")
            check(len(adjusted) == 1 and users.rpc(a_jwt, 'get_meal_analysis_job',
                  {'p_job_id': str(expiry_job)})['status'] == 'expired',
                  'expired claim window projects as expired rather than misleading issued')
            check(sql_scalar(root,
                f"public.claim_meal_analysis_job('{expiry_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(expiry_grant,'muse-vm-dev').hex()}'::bytea)",
                'claim') is None, 'expired claim window blocks actual device claim')
            lease_grant = uuid4()
            lease_job = issue(b_jwt, lease_grant, b_meal)
            check(sql_scalar(root,
                f"public.activate_meal_analysis_job('{lease_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(lease_grant,'muse-vm-dev').hex()}'::bytea)",
                'activated') is True, 'test lease grant activated')
            lease_claim = sql_scalar(root,
                f"public.claim_meal_analysis_job('{lease_job}'::uuid,'muse-vm-dev','\\x{deriver.ticket(lease_grant,'muse-vm-dev').hex()}'::bytea)",
                'claim')
            check(bool(lease_claim), 'lease task claimed once')
            adjusted_lease = sql_query(root, f"update public.analysis_jobs set lease_expires_at=pg_catalog.clock_timestamp()-interval '1 second' where job_id='{lease_job}'::uuid returning job_id")
            check(len(adjusted_lease) == 1 and users.rpc(b_jwt, 'get_meal_analysis_job',
                  {'p_job_id': str(lease_job)})['status'] == 'expired',
                  'expired lease projects as expired rather than misleading claimed')
            check(sql_scalar(root,
                f"public.check_meal_analysis_access('{lease_job}'::uuid,'muse-vm-dev','{lease_claim['execute_id']}'::uuid)",
                'access') is False, 'expired lease blocks access revalidation')
            print('Synthetic users/meal/photos only; no model, production or Muse runtime touched.')
        finally:
            for index, meal_id in enumerate(created):
                try:
                    meals[index].delete(meal_id, photos[index])
                except Exception:
                    print('WARN: synthetic cleanup failed; manual cleanup needed for test-created meal')
            for index in range(len(created), len(paths)):
                try:
                    photos[index].delete(paths[index])
                except Exception:
                    print('WARN: synthetic orphan photo cleanup failed')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__, '(details suppressed)')
        raise SystemExit(1)
