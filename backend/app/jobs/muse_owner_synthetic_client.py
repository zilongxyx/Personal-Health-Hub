"""Interactive, local-only Dev test-user orchestrator; never run on Muse VM.

Uses only the Development publishable key and a test user's password/JWT held in
memory. Requires an already-created synthetic meal belonging to that user.
Never prints JWT, password, request/response bodies, DSN or meal contents.
"""
import argparse
import getpass
import re
import sys
import time
from uuid import UUID

import httpx

SUPABASE = 'https://jtkhpekamdwmodekufov.supabase.co'
PROXY = 'https://personal-health-hub-muse-proxy-dev.onrender.com'
PWA = 'https://personal-health-hub-pwa-dev.onrender.com'
DEVICE = 'muse-vm-dev'
ACTION = 'analyze_existing_meal'


def owner_flow(client: httpx.Client, token: str, meal_id: UUID, scenario: str,
               timeout: int = 90) -> None:
    auth = {'Authorization': 'Bearer ' + token, 'Origin': PWA}
    issued = client.post(PROXY + '/v1/meal-analysis/grants', headers=auth,
                         json={'meal_id': str(meal_id), 'device_id': DEVICE, 'action': ACTION})
    if issued.status_code != 201:
        raise RuntimeError(f'owner grant denied HTTP {issued.status_code}')
    job_id = str(UUID(issued.json()['job_id']))
    print('PASS: synthetic user grant issued; device may poll/claim', flush=True)
    deadline = time.monotonic() + timeout
    expected = 'result_ready' if scenario == 'result-submit' else 'claimed'
    while time.monotonic() < deadline:
        response = client.get(PROXY + '/v1/meal-analysis/grants/' + job_id, headers=auth)
        if response.status_code != 200:
            raise RuntimeError(f'owner status rejected HTTP {response.status_code}')
        state = response.json().get('status')
        if state == expected:
            break
        if state not in ('issued', 'claimed'):
            raise RuntimeError('unexpected synthetic job status')
        time.sleep(2)
    else:
        raise RuntimeError('synthetic job did not reach expected state before expiry')
    if scenario == 'result-submit':
        candidate = response.json().get('candidate') or {}
        foods = candidate.get('foods') or []
        if (not foods or foods[0].get('food_name') != 'synthetic oats'
            or candidate.get('summary') != 'synthetic test only'):
            raise RuntimeError('synthetic candidate missing or unexpected')
        print('PASS: owner sees only synthetic, unconfirmed result candidate', flush=True)
    else:
        revoked = client.delete(PROXY + '/v1/meal-analysis/grants/' + job_id, headers=auth)
        if revoked.status_code != 200 or revoked.json().get('revoked') is not True:
            raise RuntimeError(f'owner revoke rejected HTTP {revoked.status_code}')
        print('PASS: owner revoked claimed synthetic job', flush=True)


def main():
    p = argparse.ArgumentParser(description='Development synthetic owner test; never run on VM')
    p.add_argument('scenario', choices=('result-submit', 'revoke-disable'))
    p.add_argument('--meal-id', type=UUID, required=True, help='Already-created synthetic meal UUID')
    args = p.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise RuntimeError('Use a private, local interactive terminal')
    if input('Type SYNTHETIC to confirm this is a dedicated test-user meal: ').strip() != 'SYNTHETIC':
        raise RuntimeError('synthetic meal consent required')
    email = input('Development synthetic test user email: ').strip()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise RuntimeError('test user email invalid')
    password = getpass.getpass('Development test user password (hidden): ')
    public_key = getpass.getpass('Development publishable key (hidden): ')
    if not password or not public_key:
        raise RuntimeError('local test-user credentials missing')
    with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as client:
        auth = client.post(SUPABASE + '/auth/v1/token', params={'grant_type': 'password'},
                           headers={'apikey': public_key},
                           json={'email': email, 'password': password})
        password = ''
        public_key = ''
        if auth.status_code != 200:
            raise RuntimeError(f'Development test-user Auth rejected HTTP {auth.status_code}')
        token = auth.json().get('access_token')
        if not isinstance(token, str) or not token:
            raise RuntimeError('Development test-user JWT missing')
        print('Start the matching VM scenario now; press Enter to issue the grant.', flush=True)
        input()
        owner_flow(client, token, args.meal_id, args.scenario)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('FAILED: synthetic owner flow (details suppressed)', file=sys.stderr)
        raise SystemExit(1) from None
