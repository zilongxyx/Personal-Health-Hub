"""Verify Development PostgreSQL TLS chain/hostname without real credentials."""
import os
from pathlib import Path
import psycopg
from psycopg.conninfo import make_conninfo
from app.jobs.dev_proxy_login import DB_HOST


def main():
    ca_path = os.environ.get('MUSE_PROXY_DB_CA_PATH', 'system')
    if ca_path != 'system' and not Path(ca_path).is_file():
        raise RuntimeError('trusted database CA file missing')
    dsn = make_conninfo(host=DB_HOST, port=5432, dbname='postgres',
        user='nonexistent_synthetic_tls_probe', password='synthetic-not-a-secret',
        sslmode='verify-full', sslrootcert=ca_path, connect_timeout=8)
    try:
        with psycopg.connect(dsn):
            raise AssertionError('unregistered synthetic role connected unexpectedly')
    except psycopg.OperationalError as exc:
        text = str(exc).lower()
        if 'password authentication failed' in text or 'role' in text or 'no pg_hba.conf' in text:
            print('PASS: verified TLS reached PostgreSQL; synthetic login rejected')
        elif 'certificate' in text or 'ssl' in text:
            category = ('missing-trust-anchor' if 'root certificate file' in text or 'root.crt' in text
                        else 'issuer-untrusted' if 'issuer' in text or 'verify failed' in text
                        else 'hostname-mismatch' if 'host name' in text or 'hostname' in text
                        else 'other-tls-error')
            print('FAILED: certificate/hostname verification did not succeed:', category)
            raise SystemExit(1)
        else:
            print('FAILED: database transport unavailable (details suppressed)')
            raise SystemExit(1)


if __name__ == '__main__':
    main()
