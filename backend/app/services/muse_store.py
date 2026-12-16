"""Trusted proxy database adapter; no Supabase Secret/Service Role key on Muse.

The direct PostgreSQL LOGIN must be separately provisioned as a member of the
NOLOGIN muse_analysis_proxy role. A postgres/superuser connection is refused.
All SQL calls are fixed and parameterized. Neither ticket nor JWT is logged.
"""
from uuid import UUID
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb
from app.services.muse_authorization import (
    AuthorizationDenied, SupabaseUserClient, TicketDeriver, ACTION,
)


class PostgresJobStore:
    def __init__(self, user_client: SupabaseUserClient, database_dsn: str,
                 ticket_deriver: TicketDeriver):
        if not database_dsn:
            raise ValueError('dedicated proxy PostgreSQL DSN required')
        try:
            params = conninfo_to_dict(database_dsn)
        except Exception:
            raise ValueError('invalid dedicated proxy PostgreSQL DSN') from None
        if params.get('sslmode') != 'verify-full':
            raise ValueError('proxy PostgreSQL DSN requires sslmode=verify-full')
        self._users = user_client
        self._dsn = database_dsn
        self._tickets = ticket_deriver

    def _proxy_call(self, sql: str, values: tuple, device_id: str | None = None):
        # Call only with literal SQL defined below; never accept a client SQL string.
        with psycopg.connect(self._dsn, connect_timeout=10) as connection:
            role = connection.execute("""select r.rolname,r.rolsuper,r.rolinherit,
                r.rolbypassrls,r.rolcreaterole,r.rolcreatedb,r.rolreplication,
                pg_has_role(r.oid,'muse_analysis_proxy','MEMBER'),
                pg_has_role(r.oid,'muse_analysis_proxy','USAGE'),
                pg_has_role(r.oid,'muse_analysis_proxy','SET'),
                has_table_privilege(r.oid,'public.meal_records','SELECT'),
                has_table_privilege(r.oid,'public.analysis_grants','SELECT'),
                has_schema_privilege(r.oid,'public','CREATE'),
                has_function_privilege(r.oid,'public.claim_meal_analysis_job(uuid,text,bytea)','EXECUTE')
                from pg_roles r where r.rolname=session_user""").fetchone()
            if (not role or role[0] in {'postgres', 'service_role'}
                or role[0].startswith('postgres.') or any(role[1:7])
                or role[7:10] != (True, False, True) or any(role[10:14])):
                raise AuthorizationDenied('dedicated non-inheriting proxy login required')
            membership = connection.execute("""select inherit_option,set_option,admin_option
                from pg_auth_members where member=session_user::regrole
                and roleid='muse_analysis_proxy'::regrole""").fetchone()
            other_roles = connection.execute("""select count(*) from pg_auth_members
                where member in (session_user::regrole,'muse_analysis_proxy'::regrole)
                and roleid<>'muse_analysis_proxy'::regrole""").fetchone()[0]
            if membership != (False, True, False) or other_roles:
                raise AuthorizationDenied('unexpected proxy membership or inherited role')
            # Effective privileges include PUBLIC grants and per-column ACLs. A
            # separately granted private table/column must never ride along with
            # this LOGIN, even if it cannot inherit muse_analysis_proxy itself.
            direct_access = connection.execute("""select exists (
                select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace
                join pg_roles r on r.rolname=session_user
                where n.nspname in ('public','auth','storage','vault')
                  and c.relkind in ('r','p','v','m','f')
                  and not (n.nspname='public' and c.relname='spatial_ref_sys')
                  and (c.relowner=r.oid
                    or exists (select 1 from unnest(array[
                        'SELECT','INSERT','UPDATE','DELETE','TRUNCATE',
                        'REFERENCES','TRIGGER']) as p(priv)
                        where has_table_privilege(r.oid,c.oid,p.priv))
                    or exists (select 1 from pg_attribute a
                        cross join unnest(array['SELECT','INSERT','UPDATE','REFERENCES']) as p(priv)
                        where a.attrelid=c.oid and a.attnum>0 and not a.attisdropped
                          and has_column_privilege(r.oid,c.oid,a.attnum,p.priv)))
                )""").fetchone()[0]
            direct_proxy_functions = connection.execute("""select exists (
                select 1 from pg_proc p join pg_namespace n on n.oid=p.pronamespace
                join pg_roles r on r.rolname=session_user
                where n.nspname='public' and p.proname in (
                    'activate_meal_analysis_job','consume_meal_analysis_device_nonce',
                    'next_meal_analysis_job','lookup_meal_analysis_job',
                    'claim_meal_analysis_job','check_meal_analysis_access',
                    'submit_meal_analysis_result','muse_analysis_device_enabled',
                    'lock_muse_analysis_device_enabled')
                  and has_function_privilege(r.oid,p.oid,'EXECUTE')
                )""").fetchone()[0]
            if direct_access or direct_proxy_functions:
                raise AuthorizationDenied('proxy LOGIN has direct sensitive access')
            connection.execute('set local role muse_analysis_proxy')
            if device_id is not None:
                enabled = connection.execute(
                    'select public.lock_muse_analysis_device_enabled(%s)',
                    (device_id,)).fetchone()[0]
                if not enabled:
                    raise AuthorizationDenied('device authentication denied')
            return connection.execute(sql, values).fetchone()[0]

    def authenticate_user(self, jwt: str) -> UUID:
        return self._users.verify_user(jwt)

    def issue(self, jwt: str, grant_id: UUID, meal_id: UUID, device_id: str,
              ticket_hash: bytes) -> UUID:
        self._users.verify_user(jwt)
        job_id = UUID(self._users.rpc(jwt, 'issue_meal_analysis_grant', {
            'p_grant_id': str(grant_id), 'p_meal_id': str(meal_id),
            'p_device_id': device_id, 'p_ticket_hash': '\\x' + ticket_hash.hex(),
        }))
        ticket = self._tickets.ticket(grant_id, device_id, ACTION)
        try:
            activated = self._proxy_call(
                'select public.activate_meal_analysis_job(%s,%s,%s)',
                (job_id, device_id, ticket), device_id=device_id)
        except Exception:
            # An unactivated job is never visible to a Muse poll. Best-effort revoke.
            try:
                self._users.rpc(jwt, 'revoke_meal_analysis_grant', {'p_job_id': str(job_id)})
            except Exception:
                pass
            raise AuthorizationDenied('analysis authorization unavailable') from None
        if not activated:
            try:
                self._users.rpc(jwt, 'revoke_meal_analysis_grant', {'p_job_id': str(job_id)})
            except Exception:
                pass
            raise AuthorizationDenied('analysis authorization unavailable')
        return job_id

    def revoke(self, jwt: str, job_id: UUID) -> bool:
        self._users.verify_user(jwt)
        return bool(self._users.rpc(jwt, 'revoke_meal_analysis_grant', {'p_job_id': str(job_id)}))

    def status(self, jwt: str, job_id: UUID) -> dict:
        self._users.verify_user(jwt)
        result = self._users.rpc(jwt, 'get_meal_analysis_job', {'p_job_id': str(job_id)})
        if result is None:
            raise AuthorizationDenied('analysis job unavailable')
        return result

    def device_enabled(self, device_id: str) -> bool:
        return bool(self._proxy_call('select public.muse_analysis_device_enabled(%s)',
                                     (device_id,)))

    def consume_device_nonce(self, device_id: str, nonce: str) -> bool:
        return bool(self._proxy_call(
            'select public.consume_meal_analysis_device_nonce(%s,%s)',
            (device_id, nonce), device_id=device_id))

    def next_job(self, device_id: str) -> UUID | None:
        result = self._proxy_call('select public.next_meal_analysis_job(%s)', (device_id,), device_id=device_id)
        return UUID(str(result)) if result is not None else None

    def grant_identity(self, job_id: UUID, device_id: str) -> tuple[UUID, str] | None:
        result = self._proxy_call('select public.lookup_meal_analysis_job(%s,%s)',
                                  (job_id, device_id), device_id=device_id)
        return (UUID(result['grant_id']), result['action']) if result else None

    def claim(self, job_id: UUID, device_id: str, ticket: bytes) -> dict | None:
        return self._proxy_call('select public.claim_meal_analysis_job(%s,%s,%s)',
                                (job_id, device_id, ticket), device_id=device_id)

    def can_access(self, job_id: UUID, device_id: str, execute_id: UUID) -> bool:
        return bool(self._proxy_call('select public.check_meal_analysis_access(%s,%s,%s)',
                                     (job_id, device_id, execute_id), device_id=device_id))

    def submit(self, job_id: UUID, device_id: str, execute_id: UUID,
               candidate: dict) -> bool:
        return bool(self._proxy_call(
            'select public.submit_meal_analysis_result(%s,%s,%s,%s)',
            (job_id, device_id, execute_id, Jsonb(candidate)), device_id=device_id))
