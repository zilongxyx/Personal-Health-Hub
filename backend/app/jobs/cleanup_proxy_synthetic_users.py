"""Remove ONLY Stage 3.2 synthetic Auth users after their meal/photo cleanup."""
import re
import httpx
from app.config.settings import Settings

PATTERN = re.compile(r'^phh-s32-[0-9a-f]{10}-[ab]@example\.invalid$')


def main():
    cfg = Settings()
    url = str(cfg.supabase_url).rstrip('/')
    if url != 'https://jtkhpekamdwmodekufov.supabase.co':
        raise RuntimeError('Development project only')
    headers = {'apikey': cfg.supabase_secret_key,
               'Authorization': 'Bearer ' + cfg.supabase_secret_key}
    with httpx.Client(timeout=30) as http:
        page, matches = 1, []
        while True:
            response = http.get(url + '/auth/v1/admin/users', headers=headers,
                                params={'page':page,'per_page':100})
            response.raise_for_status()
            users = response.json().get('users', [])
            matches.extend((user['id'] for user in users
                            if PATTERN.fullmatch(user.get('email') or '')))
            if len(users) < 100: break
            page += 1
        if len(matches) != 2:
            raise RuntimeError('unexpected synthetic account count; manual review required')
        for user_id in matches:
            response = http.delete(url + '/auth/v1/admin/users/' + user_id, headers=headers)
            if response.status_code not in (200,204):
                raise RuntimeError('synthetic user cleanup failed')
        print('PASS: exactly two Stage 3.2 synthetic Auth users removed')


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__, '(details suppressed)')
        raise SystemExit(1)
