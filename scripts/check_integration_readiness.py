"""Preflight only: print boolean statuses, never credentials or raw config errors.

Run with `python scripts/check_integration_readiness.py` from any directory.
This does not connect to Supabase and never changes any database state.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
sys.path.insert(0, str(BACKEND))
from dotenv import dotenv_values  # provided by pydantic-settings
from app.config.settings import Settings

EXPECTED_URL = 'https://jtkhpekamdwmodekufov.supabase.co'


def main() -> int:
    backend_file = BACKEND / '.env'
    frontend_file = ROOT / 'frontend' / '.env.local'
    print('backend/.env present:', backend_file.is_file())
    print('frontend/.env.local present:', frontend_file.is_file())
    if not backend_file.is_file() or not frontend_file.is_file():
        return 2
    try:
        backend = Settings()
        frontend = dotenv_values(frontend_file)
        backend_url_ok = str(backend.supabase_url).rstrip('/') == EXPECTED_URL
        frontend_url_ok = (frontend.get('VITE_SUPABASE_URL') or '').rstrip('/') == EXPECTED_URL
        frontend_public_key = frontend.get('VITE_SUPABASE_PUBLISHABLE_KEY') or ''
        frontend_public_key_ok = frontend_public_key.startswith('sb_publishable_')
        backend_secret_present = bool(backend.supabase_secret_key)
        separate_keys = frontend_public_key != backend.supabase_secret_key
        demo_disabled = (frontend.get('VITE_DEMO_MODE') or '').lower() != 'true'
    except Exception:
        # Deliberately omit exception text; validation errors can include input values.
        print('configuration parse: FAILED (values suppressed)')
        return 2
    checks = {
        'backend URL matches development project': backend_url_ok,
        'frontend URL matches development project': frontend_url_ok,
        'frontend publishable key format': frontend_public_key_ok,
        'backend secret configured': backend_secret_present,
        'frontend and backend keys are different': separate_keys,
        'frontend demo mode disabled': demo_disabled,
    }
    for name, success in checks.items():
        print(f'{name}: {"OK" if success else "FAILED"}')
    return 0 if all(checks.values()) else 2


if __name__ == '__main__':
    raise SystemExit(main())
