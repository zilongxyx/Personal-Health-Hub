"""Development-only short-lived LOGIN, real TLS/PostgreSQL authorization probe.

No password is written to disk or printed. This temporary LOGIN is removed in
finally; its one-hour expiry limits damage if an interrupted process cannot clean
up. Durable production credentials belong in an operator Secret Manager instead.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import secrets
import subprocess
import psycopg
from psycopg.conninfo import make_conninfo
from app.services.muse_authorization import SupabaseUserClient, TicketDeriver
from app.services.muse_store import PostgresJobStore

PROJECT = 'jtkhpekamdwmodekufov'
DB_HOST = f'db.{PROJECT}.supabase.co'


def admin_sql(root: Path, statement: str) -> list:
    executable = 'npx.cmd' if os.name == 'nt' else 'npx'
    # SQL goes through stdin, never process argv (visible to OS process monitors).
    result = subprocess.run([executable, '--yes', 'supabase', 'db', 'query',
                             '--remote', '--yes', '--output-format=json'],
                            input=statement, cwd=root, capture_output=True,
                            text=True, timeout=90, check=False)
    if result.returncode != 0:
        diagnostic = (result.stderr + result.stdout).lower()
        reason = next((label for label in ('syntax error','permission denied','must be member',
                     'network','timeout','role already exists','invalid value','authentication failed')
                     if label in diagnostic), 'unknown')
        raise RuntimeError(f'Development administrative SQL failed: {reason} (details suppressed)')
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return []


@contextmanager
def temporary_proxy_login(root: Path):
    role = 'muse_proxy_s32_' + secrets.token_hex(6)
    password = secrets.token_urlsafe(48)
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    created = False
    try:
        # Identifiers/password derive exclusively from restricted generators above.
        admin_sql(root, f"begin; create role {role} login noinherit nosuperuser "
            f"nocreatedb nocreaterole noreplication nobypassrls connection limit 12 "
            f"password '{password}' valid until '{expires}'; "
            f"grant connect on database postgres to {role}; "
            f"grant muse_analysis_proxy to {role} with inherit false, set true, admin false; commit;")
        created = True
        # Supabase's project CA must be fetched from the trusted Dashboard and
        # supplied out of band; never trust a certificate downloaded in-band from
        # the unverified PostgreSQL socket. No sslmode downgrade is permitted.
        ca_path = os.environ.get('MUSE_PROXY_DB_CA_PATH', 'system')
        if ca_path != 'system' and not Path(ca_path).is_file():
            raise RuntimeError('trusted Development database CA file is missing')
        dsn = make_conninfo(host=DB_HOST, port=5432, dbname='postgres',
                            user=role, password=password, sslmode='verify-full',
                            sslrootcert=ca_path, connect_timeout=15)
        yield dsn, role
    finally:
        password = ''  # Best-effort shorten lifetime of the local reference.
        if not created:
            # A transport error could hide a successful server-side COMMIT.
            try:
                created = bool(admin_sql(root,
                    f"select 1 as found from pg_roles where rolname='{role}'"))
            except Exception:
                print('WARN: check for possible expired temporary Development LOGIN:', role)
        if created:
            try:
                admin_sql(root, f'begin; revoke muse_analysis_proxy from {role}; '
                         f'revoke connect on database postgres from {role}; '
                         f'drop role if exists {role}; commit;')
                print('PASS: temporary Development LOGIN removed')
            except Exception:
                print('WARN: temporary Development LOGIN cleanup requires operator review:', role)
                raise


def require(condition: bool, message: str):
    if not condition:
        raise RuntimeError(message)


def verify_login(dsn: str, role: str, url: str, public_key: str):
    with psycopg.connect(dsn, connect_timeout=15) as connection:
        session = connection.execute("select session_user,current_user,"
            "pg_has_role(session_user,'muse_analysis_proxy','MEMBER'),"
            "pg_has_role(session_user,'muse_analysis_proxy','USAGE'),"
            "pg_has_role(session_user,'muse_analysis_proxy','SET'),"
            "has_function_privilege(current_user,'public.claim_meal_analysis_job(uuid,text,bytea)','EXECUTE')").fetchone()
        require(session == (role, role, True, False, True, False),
                'LOGIN must not inherit proxy EXECUTE')
        tls = connection.execute('select ssl,version,cipher from pg_stat_ssl where pid=pg_backend_pid()').fetchone()
        require(bool(tls and tls[0] is True and tls[1] and tls[2]),
                'real PostgreSQL session must use TLS')
        can_read = connection.execute("select has_table_privilege(current_user,'public.meal_records','SELECT'),"
            "has_table_privilege(current_user,'public.analysis_grants','SELECT'),"
            "has_table_privilege(current_user,'public.health_samples','SELECT'),"
            "(select has_table_privilege(current_user,c.oid,'SELECT') from pg_class c "
            "join pg_namespace n on n.oid=c.relnamespace "
            "where n.nspname='storage' and c.relname='objects')").fetchone()
        require(can_read == (False, False, False, False),
                'LOGIN must not read business/analysis/storage tables')
        print('PASS: dedicated LOGIN lacks direct sensitive SELECT')
        member = connection.execute("select inherit_option,set_option,admin_option from pg_auth_members "
            "where roleid='muse_analysis_proxy'::regrole and member=session_user::regrole").fetchone()
        require(member == (False, True, False),
                'membership must grant SET only, not INHERIT or ADMIN')
        connection.execute('set local role muse_analysis_proxy')
        proxy = connection.execute('select session_user,current_user,has_function_privilege('
            "current_user,'public.claim_meal_analysis_job(uuid,text,bytea)','EXECUTE'),"
            "has_table_privilege(current_user,'public.meal_records','SELECT'),"
            "has_table_privilege(current_user,'public.analysis_grants','SELECT'),"
            "has_table_privilege(current_user,'public.health_samples','SELECT'),"
            "(select has_table_privilege(current_user,c.oid,'SELECT') from pg_class c "
            "join pg_namespace n on n.oid=c.relnamespace "
            "where n.nspname='storage' and c.relname='objects')").fetchone()
        require(proxy == (role, 'muse_analysis_proxy', True, False, False, False, False),
                'SET LOCAL ROLE must grant only proxy RPC, no unrelated table access')
        print('PASS: SET LOCAL ROLE has function-only sensitive permissions')
        for table in ('public.meal_records', 'public.analysis_grants',
                      'public.health_samples', 'storage.objects'):
            connection.execute('savepoint forbidden_select')
            try:
                # Identifiers are fixed local literals, never client input.
                connection.execute(f'select 1 from {table} limit 1')
            except psycopg.errors.InsufficientPrivilege:
                connection.execute('rollback to savepoint forbidden_select')
            else:
                raise RuntimeError('unrelated table unexpectedly readable')
            finally:
                connection.execute('release savepoint forbidden_select')
            print('PASS: actual SELECT denied on', table)
        connection.rollback()
    # Exercise exactly the adapter used by the HTTPS service, with no admin login.
    client = SupabaseUserClient(url, public_key)
    try:
        store = PostgresJobStore(client, dsn, TicketDeriver(secrets.token_bytes(32)))
        require(store.device_enabled('muse-vm-dev') is False, 'device defaults disabled')
    finally:
        client.close()
    print('PASS: actual TLS PostgreSQL LOGIN is non-inheriting; SET LOCAL ROLE is narrow')
