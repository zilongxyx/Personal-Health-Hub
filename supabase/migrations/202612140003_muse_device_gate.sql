-- Stage 3.2 Development device kill switch: additive, never edit applied migrations.
-- No device key is stored here. Absent/disabled entries fail closed; only the
-- trusted proxy SQL role may read the effective flag via a narrow function.
begin;
create table public.analysis_device_controls (
 device_id text primary key check (length(device_id) between 1 and 128
  and device_id ~ '^[A-Za-z0-9_.:-]+$'),
 disabled_at timestamptz default pg_catalog.clock_timestamp(),
 changed_at timestamptz not null default pg_catalog.clock_timestamp()
);
alter table public.analysis_device_controls enable row level security;
revoke all on public.analysis_device_controls
 from public,anon,authenticated,service_role,muse_analysis_proxy;
-- The known Development device remains disabled until a reviewed operator action
-- configures separate HMAC secrets on Muse and the HTTPS proxy.
insert into public.analysis_device_controls(device_id) values('muse-vm-dev');
create function public.muse_analysis_device_enabled(p_device_id text) returns boolean
 language sql security definer set search_path = '' stable as $$
 select coalesce((select d.disabled_at is null
  from public.analysis_device_controls d where d.device_id=p_device_id), false)
$$;
revoke all on function public.muse_analysis_device_enabled(text)
 from public,anon,authenticated,service_role,muse_analysis_proxy;
grant execute on function public.muse_analysis_device_enabled(text)
 to muse_analysis_proxy;
-- Proxy must call this in the SAME transaction, before every device operation.
-- The SHARE row lock serializes operator disable UPDATE with in-flight requests:
-- once disabling commits, no later proxy operation can pass this gate.
create function public.lock_muse_analysis_device_enabled(p_device_id text)
 returns boolean language plpgsql security definer set search_path = '' as $$
declare v_disabled timestamptz;
begin
 select disabled_at into v_disabled from public.analysis_device_controls
  where device_id=p_device_id for share;
 if not found then return false; end if;
 return v_disabled is null;
end $$;
revoke all on function public.lock_muse_analysis_device_enabled(text)
 from public,anon,authenticated,service_role,muse_analysis_proxy;
grant execute on function public.lock_muse_analysis_device_enabled(text)
 to muse_analysis_proxy;
notify pgrst, 'reload schema';
commit;
