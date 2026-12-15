"""Probe a temporary Development-only direct PostgreSQL LOGIN over verify-full TLS."""
from pathlib import Path
import secrets
from dotenv import dotenv_values
from app.jobs.dev_proxy_login import PROJECT, admin_sql, temporary_proxy_login, verify_login
from app.services.muse_authorization import AuthorizationDenied, SupabaseUserClient, TicketDeriver
from app.services.muse_store import PostgresJobStore


def main():
    root = Path(__file__).resolve().parents[3]
    public = dotenv_values(root / 'frontend' / '.env.local').get('VITE_SUPABASE_PUBLISHABLE_KEY')
    if not public:
        raise RuntimeError('Development publishable key configuration required')
    with temporary_proxy_login(root) as (dsn, role):
        verify_login(dsn, role, f'https://{PROJECT}.supabase.co', public)
        # A deliberately misconfigured, one-hour temporary LOGIN must fail closed
        # even when it can SET ROLE. Never grant an ACL on a persistent role.
        admin_sql(root, f'grant select on public.analysis_grants to {role}')
        try:
            client = SupabaseUserClient(f'https://{PROJECT}.supabase.co', public)
            try:
                store = PostgresJobStore(client, dsn, TicketDeriver(secrets.token_bytes(32)))
                try:
                    store.device_enabled('muse-vm-dev')
                except AuthorizationDenied:
                    print('PASS: accidental direct business-table ACL rejects proxy LOGIN')
                else:
                    raise RuntimeError('misconfigured LOGIN unexpectedly accepted')
            finally:
                client.close()
        finally:
            admin_sql(root, f'revoke select on public.analysis_grants from {role}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__,
              str(exc) if isinstance(exc, RuntimeError) else '(details suppressed)')
        raise SystemExit(1)
