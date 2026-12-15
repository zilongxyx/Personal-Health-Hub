"""Run on Render or trusted operator host with Dev Session Pooler secrets injected.

No administrative credentials or role creation; never prints DSN/password/CA.
This is mandatory after actual configuration and cannot be replaced by mocks.
"""
import os
from pathlib import Path
from psycopg.conninfo import conninfo_to_dict
from app.jobs.dev_proxy_login import verify_login, PROJECT
from app.jobs.run_muse_proxy import build_app_from_environment


ROLE = 'muse_analysis_dev_login'


def main():
    if not os.environ.get('RENDER'):
        raise RuntimeError('Render Development environment required')
    dsn = os.environ.get('MUSE_PROXY_DATABASE_DSN', '')
    ca = os.environ.get('MUSE_PROXY_DB_CA_PATH', '')
    params = conninfo_to_dict(dsn)
    if (not params.get('host', '').endswith('.pooler.supabase.com')
        or params.get('port') != '5432'
        or params.get('user') != ROLE + '.' + PROJECT
        or params.get('sslmode') != 'verify-full'
        or params.get('sslrootcert') != ca or not ca or not Path(ca).is_file()):
        raise RuntimeError('Development Session Pooler/TLS configuration rejected')
    # Startup exercises the same actual credential/role/ACL guard as live requests.
    build_app_from_environment()
    for _ in range(2):
        verify_login(dsn, ROLE, 'https://' + PROJECT + '.supabase.co',
                     os.environ['MUSE_AUTH_PUBLISHABLE_KEY'])
    print('PASS: two real Session Pooler connections verify TLS, role and SET LOCAL ROLE')


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__, '(details suppressed)')
        raise SystemExit(1)
