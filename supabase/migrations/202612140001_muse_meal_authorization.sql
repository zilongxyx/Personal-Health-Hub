-- Muse meal analysis, DB-only foundation. NOT a deployed HTTPS/device-auth proxy.
-- Apply only after reviewing/provisioning a separate, least-privilege proxy DB login.
-- No Muse/PWA user JWT, service-role key, device private key, raw ticket or photo URL is stored here.
begin;

-- A NOLOGIN execution role has no credentials and is NOT automatically available through
-- PostgREST. Provision a separate LOGIN credential via direct PostgreSQL connection,
-- e.g. GRANT muse_analysis_proxy TO dedicated_login WITH INHERIT FALSE, SET TRUE
-- on PG16+; on earlier PG versions
-- verify non-inheritance separately and require explicit SET ROLE in every connection.
-- NOINHERIT on this role alone does NOT prevent a LOGIN member from inheriting rights.
-- Never grant it to authenticator, authenticated, anon, service_role or Muse.
-- Fail closed if the name already exists: do not grant EXECUTE to a preexisting
-- possibly LOGIN/member-controlled role with an unreviewed privilege graph.
create role muse_analysis_proxy nologin noinherit;
grant usage on schema public to muse_analysis_proxy;

-- updated_at uses transaction-start now() and is not a safe version counter.
-- A row UPDATE (including through existing SECURITY DEFINER meal RPCs) increments
-- this monotonic revision even if timestamps or photo path remain unchanged.
alter table public.meal_records add column revision bigint not null default 0
 check (revision >= 0);
create function public.bump_meal_revision() returns trigger
 language plpgsql set search_path = '' as $$
begin
 new.revision := old.revision + 1;
 return new;
end $$;
create trigger meal_revision_guard before update on public.meal_records
 for each row execute function public.bump_meal_revision();
revoke all on function public.bump_meal_revision() from public,anon,authenticated,service_role;

-- Existing authenticated Storage UPDATE policy lets same-path content change without
-- a meal UPDATE. Stop future client-side photo replacement; insert-only uploads remain.
drop policy if exists meal_photo_update on storage.objects;

-- HTTPS proxy selects a random grant UUID and deterministically derives the 256-bit
-- ticket = HMAC-SHA256(server-only secret, canonical grant UUID|device_id|action).
-- Only SHA-256(ticket) enters this database. Keep HMAC secret exclusively in a
-- protected server secret store; never return ticket to PWA, Muse chat or model.
-- SQL cannot certify entropy of caller-supplied hashes; proxy controls derivation.
-- The raw ticket is a transient bound DB parameter in activate/claim; configure DB
-- statement/parameter/error logging to redact it, and never log RPC request bodies.
create table public.analysis_grants (
 grant_id uuid primary key default pg_catalog.gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 meal_id uuid not null,
 action text not null default 'analyze_existing_meal'
  check (action = 'analyze_existing_meal'),
 device_id text not null check (length(device_id) between 1 and 128
  and device_id ~ '^[A-Za-z0-9_.:-]+$'),
 ticket_hash bytea not null unique check (octet_length(ticket_hash) = 32),
 activated_at timestamptz,
 meal_revision bigint not null check (meal_revision >= 0),
 image_path_hash bytea not null check (octet_length(image_path_hash) = 32),
 photo_object_id uuid not null,
 photo_version text,
 photo_etag text,
 photo_updated_at timestamptz not null,
 issued_at timestamptz not null default pg_catalog.clock_timestamp(),
 claim_expires_at timestamptz not null,
 expires_at timestamptz not null,
 claimed_at timestamptz,
 revoked_at timestamptz,
 state text not null default 'issued'
  check (state in ('issued','claimed','result_ready','revoked','failed')),
 version bigint not null default 0 check (version >= 0),
 check (claim_expires_at > issued_at and expires_at > claim_expires_at),
 check (state <> 'claimed' or claimed_at is not null),
 check (state <> 'revoked' or revoked_at is not null)
);
create index analysis_grants_owner_meal on public.analysis_grants(user_id,meal_id,issued_at desc);
create index analysis_grants_expiry on public.analysis_grants(expires_at);

-- The job ID is a nonsecret lookup key; its one attempt/execute_id is never recycled.
create table public.analysis_jobs (
 job_id uuid primary key default pg_catalog.gen_random_uuid(),
 grant_id uuid not null unique references public.analysis_grants(grant_id) on delete cascade,
 action text not null default 'analyze_existing_meal'
  check (action = 'analyze_existing_meal'),
 request_id uuid not null unique default pg_catalog.gen_random_uuid(),
 execute_id uuid unique,
 claimed_at timestamptz,
 lease_expires_at timestamptz,
 result_at timestamptz,
 candidate jsonb,
 status text not null default 'issued'
  check (status in ('issued','claimed','result_ready','revoked','failed')),
 failure_code text check (failure_code in ('meal_changed','expired','revoked')),
 check ((status <> 'claimed' and status <> 'result_ready')
  or (execute_id is not null and claimed_at is not null and lease_expires_at is not null)),
 check ((status = 'result_ready') = (candidate is not null and result_at is not null)),
 check (candidate is null or octet_length(candidate::text) <= 32768)
);

-- Append-only, code-only audit: no token, digest, photograph, health data or candidate.
create table public.analysis_audit (
 audit_id bigint generated always as identity primary key,
 grant_id uuid not null,
 job_id uuid not null,
 at timestamptz not null default pg_catalog.clock_timestamp(),
 actor text not null check (actor in ('user','proxy')),
 event text not null check (event in ('issued','claimed','claim_denied','result_ready',
  'result_denied','access_checked','access_denied','revoked','revoke_denied','failed')),
 reason_code text not null check (reason_code in ('ok','not_found','invalid_state',
  'expired','revoked','device_mismatch','ticket_mismatch','meal_changed','invalid_result'))
);
create index analysis_audit_grant_at on public.analysis_audit(grant_id,at desc);

-- Durable, cross-instance replay barrier for proxy-verified device HMAC requests.
-- Retain entries longer than the accepted signed timestamp skew; an operator may
-- periodically delete rows only AFTER expires_at (outside the request path).
create table public.analysis_device_nonces (
 device_id text not null check (length(device_id) between 1 and 128
  and device_id ~ '^[A-Za-z0-9_.:-]+$'),
 nonce_hash bytea not null check (octet_length(nonce_hash)=32),
 used_at timestamptz not null default pg_catalog.clock_timestamp(),
 expires_at timestamptz not null,
 primary key(device_id,nonce_hash),
 check (expires_at > used_at)
);
create index analysis_device_nonces_expiry on public.analysis_device_nonces(expires_at);

alter table public.analysis_grants enable row level security;
alter table public.analysis_jobs enable row level security;
alter table public.analysis_audit enable row level security;
alter table public.analysis_device_nonces enable row level security;
-- No policies and no direct table ACL: only narrowly authorized SECURITY DEFINER RPCs.
revoke all on public.analysis_grants,public.analysis_jobs,public.analysis_audit,
 public.analysis_device_nonces
 from public,anon,authenticated,service_role,muse_analysis_proxy;
revoke all on sequence public.analysis_audit_audit_id_seq
 from public,anon,authenticated,service_role,muse_analysis_proxy;

-- Internal snapshot predicate: lock the meal AND private Storage object in one
-- transaction and compare owner, revision, path, object identity, version, etag and
-- update time. Storage paths/URLs are never returned by public analysis RPCs.
create function public.analysis_snapshot_matches(p_grant public.analysis_grants)
 returns boolean language plpgsql security definer set search_path = '' as $$
declare v_row record;
begin
 select m.revision,m.image_path,s.id,s.version,
  s.metadata->>'eTag' as etag,s.updated_at
 into v_row from public.meal_records m
 join storage.objects s on s.bucket_id='meal-photos' and s.name=m.image_path
 where m.id=p_grant.meal_id and m.user_id=p_grant.user_id
 for share of m,s;
 if not found then return false; end if;
 return v_row.revision=p_grant.meal_revision
  and pg_catalog.sha256(pg_catalog.convert_to(v_row.image_path,'UTF8'))=p_grant.image_path_hash
  and v_row.id=p_grant.photo_object_id
  and v_row.version is not distinct from p_grant.photo_version
  and v_row.etag is not distinct from p_grant.photo_etag
  and v_row.updated_at=p_grant.photo_updated_at;
end $$;
revoke all on function public.analysis_snapshot_matches(public.analysis_grants)
 from public,anon,authenticated,service_role,muse_analysis_proxy;

-- Contract: authenticated user JWT only, invoked by the HTTPS authorization service
-- after explicit PWA consent and CSRF/Origin checks. Never accept a caller user_id.
-- Only the job_id (not the ticket, hash or photo path) may be returned to the browser.
create function public.issue_meal_analysis_grant(
 p_grant_id uuid,p_meal_id uuid,p_device_id text,p_ticket_hash bytea) returns uuid
 language plpgsql security definer set search_path = '' as $$
declare v_user uuid := auth.uid(); v_meal record; v_grant uuid; v_job uuid;
 v_now timestamptz;
begin
 if auth.role() is distinct from 'authenticated' or v_user is null then
  raise exception 'authentication required' using errcode='28000';
 end if;
 if p_grant_id is null or p_device_id is null or length(p_device_id) not between 1 and 128
  or p_device_id !~ '^[A-Za-z0-9_.:-]+$'
  or p_ticket_hash is null or octet_length(p_ticket_hash) <> 32 then
  raise exception 'invalid analysis authorization' using errcode='22023';
 end if;
 -- Direct JWT RPC calls cannot prove consent; cap same-user active grants.
 perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(v_user::text,0));
 if (select count(*) from public.analysis_grants
   where user_id=v_user and state in ('issued','claimed')
    and expires_at>pg_catalog.clock_timestamp()) >= 3 then
  raise exception 'too many active analysis grants' using errcode='22023';
 end if;
 -- Lock meal AND Storage object while snapshotting; no photo is not this action.
 select m.revision,m.image_path,s.id as photo_id,s.version as photo_version,
  s.metadata->>'eTag' as photo_etag,s.updated_at as photo_updated_at
 into v_meal from public.meal_records m
 join storage.objects s on s.bucket_id='meal-photos' and s.name=m.image_path
 where m.id=p_meal_id and m.user_id=v_user for share of m,s;
 if not found then
  raise exception 'meal/photo not found' using errcode='42501';
 end if;
 v_now := pg_catalog.clock_timestamp();
 insert into public.analysis_grants(grant_id,user_id,meal_id,device_id,ticket_hash,
   meal_revision,image_path_hash,photo_object_id,photo_version,photo_etag,
   photo_updated_at,issued_at,claim_expires_at,expires_at)
 values(p_grant_id,v_user,p_meal_id,p_device_id,p_ticket_hash,v_meal.revision,
   pg_catalog.sha256(pg_catalog.convert_to(v_meal.image_path,'UTF8')),
   v_meal.photo_id,v_meal.photo_version,v_meal.photo_etag,v_meal.photo_updated_at,
   v_now,v_now + interval '2 minutes',v_now + interval '7 minutes')
 returning grant_id into v_grant;
 insert into public.analysis_jobs(grant_id) values(v_grant) returning job_id into v_job;
 insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
 values(v_grant,v_job,'user','issued','ok');
 return v_job;
end $$;

-- Authenticated owner can revoke an issued or claimed grant, never revive it.
-- result_ready is already a completed disclosure; caller can hide candidate in UI,
-- but cannot undo bytes sent to a third party. Returns false for absent/terminal job.
create function public.revoke_meal_analysis_grant(p_job_id uuid) returns boolean
 language plpgsql security definer set search_path = '' as $$
declare v_user uuid := auth.uid(); v_grant uuid;
begin
 if auth.role() is distinct from 'authenticated' or v_user is null then
  raise exception 'authentication required' using errcode='28000';
 end if;
 update public.analysis_grants g set state='revoked',revoked_at=pg_catalog.clock_timestamp(),
  version=version+1
 from public.analysis_jobs j
 where j.job_id=p_job_id and j.grant_id=g.grant_id and g.user_id=v_user
  and g.state in ('issued','claimed')
 returning g.grant_id into v_grant;
 if v_grant is null then return false; end if;
 update public.analysis_jobs set status='revoked',failure_code='revoked'
 where job_id=p_job_id and grant_id=v_grant;
 insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
 values(v_grant,p_job_id,'user','revoked','ok');
 return true;
end $$;

-- Proxy SQL functions require a separately provisioned login SET ROLE muse_analysis_proxy.
-- Device key verification, disable/rotation, signature timestamp/method/path/body
-- checks, environment isolation, TLS and rate limits MUST be in the HTTPS proxy.
-- No client-provided device_id is sufficient without that independent verification.
-- Call consume_device_nonce AFTER verifying the signature and timestamp, BEFORE
-- executing each device request; reject false. Signed timestamps must have bounded
-- skew (e.g. +/- 2 minutes), shorter than this 10-minute durable nonce lifetime.
create function public.consume_meal_analysis_device_nonce(
 p_device_id text,p_nonce text) returns boolean
 language plpgsql security definer set search_path = '' as $$
declare v_inserted integer; v_now timestamptz := pg_catalog.clock_timestamp();
begin
 if p_device_id is null or length(p_device_id) not between 1 and 128
  or p_device_id !~ '^[A-Za-z0-9_.:-]+$' or p_nonce is null
  or length(p_nonce) not between 16 and 128 then return false; end if;
 insert into public.analysis_device_nonces(device_id,nonce_hash,used_at,expires_at)
 values(p_device_id,pg_catalog.sha256(pg_catalog.convert_to(p_nonce,'UTF8')),
  v_now,v_now + interval '10 minutes')
 on conflict (device_id,nonce_hash) do nothing;
 get diagnostics v_inserted = row_count;
 return v_inserted=1;
end $$;

-- User-JWT issuance is NOT delivery: only a trusted proxy that knows the
-- server-only HMAC secret can activate the task. This prevents direct user JWT
-- RPC callers from poisoning the device's outbound polling queue.
create function public.activate_meal_analysis_job(
 p_job_id uuid,p_device_id text,p_ticket bytea) returns boolean
 language plpgsql security definer set search_path = '' as $$
declare v_id uuid;
begin
 if p_job_id is null or p_device_id is null or p_ticket is null
  or octet_length(p_ticket) <> 32 then return false; end if;
 update public.analysis_grants g set activated_at=pg_catalog.clock_timestamp(),
  version=version+1
 from public.analysis_jobs j
 where j.job_id=p_job_id and j.grant_id=g.grant_id
  and g.state='issued' and j.status='issued' and g.activated_at is null
  and g.device_id=p_device_id
  and g.claim_expires_at>pg_catalog.clock_timestamp()
  and g.ticket_hash=pg_catalog.sha256(p_ticket)
 returning g.grant_id into v_id;
 return v_id is not null;
end $$;

-- Polling discovers only the first currently claimable task for this authenticated
-- device (the service validates device identity first); job_id grants no access.
create function public.next_meal_analysis_job(p_device_id text) returns uuid
 language sql security definer set search_path = '' as $$
 select j.job_id from public.analysis_jobs j
 join public.analysis_grants g on g.grant_id=j.grant_id
 where g.device_id=p_device_id and g.state='issued' and j.status='issued'
  and g.activated_at is not null and g.claim_expires_at>pg_catalog.clock_timestamp()
  and g.expires_at>pg_catalog.clock_timestamp() and g.revoked_at is null
 order by g.issued_at,j.job_id limit 1
$$;

-- Lookup reveals only assigned, live grant ID/action for a caller that already
-- passed device authentication. This ID enables server-side HMAC recomputation.
create function public.lookup_meal_analysis_job(
 p_job_id uuid,p_device_id text) returns jsonb
 language sql security definer set search_path = '' as $$
 select pg_catalog.jsonb_build_object('grant_id',g.grant_id,'action',g.action)
 from public.analysis_grants g join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id and g.device_id=p_device_id
  and g.state='issued' and j.status='issued' and g.activated_at is not null
  and g.claim_expires_at>pg_catalog.clock_timestamp()
  and g.expires_at>pg_catalog.clock_timestamp() and g.revoked_at is null
$$;

create function public.claim_meal_analysis_job(
 p_job_id uuid,p_device_id text,p_ticket bytea) returns jsonb
 language plpgsql security definer set search_path = '' as $$
declare v_grant public.analysis_grants%rowtype; v_job public.analysis_jobs%rowtype;
 v_now timestamptz; v_execute uuid;
begin
 if p_job_id is null or p_device_id is null or p_ticket is null
  or octet_length(p_ticket) < 32 or octet_length(p_ticket) > 128 then
  return null;
 end if;
 -- Row lock is the compare-and-set serialization point. No second claim succeeds.
 select g.* into v_grant from public.analysis_grants g
 join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id for update of g;
 if not found then return null; end if;
 v_now := pg_catalog.clock_timestamp();
 if v_grant.state <> 'issued' or v_grant.activated_at is null
  or v_grant.claim_expires_at <= v_now
  or v_grant.expires_at <= v_now or v_grant.revoked_at is not null
  or v_grant.device_id <> p_device_id
  or v_grant.ticket_hash <> pg_catalog.sha256(p_ticket) then
  insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
  values(v_grant.grant_id,p_job_id,'proxy','claim_denied',
   case when v_grant.revoked_at is not null then 'revoked'
    when v_grant.claim_expires_at <= v_now or v_grant.expires_at <= v_now then 'expired'
    when v_grant.state <> 'issued' or v_grant.activated_at is null then 'invalid_state'
    when v_grant.device_id <> p_device_id then 'device_mismatch'
    else 'ticket_mismatch' end);
  return null;
 end if;
 if not public.analysis_snapshot_matches(v_grant) then
  update public.analysis_grants set state='failed',version=version+1
   where grant_id=v_grant.grant_id;
  update public.analysis_jobs set status='failed',failure_code='meal_changed'
   where job_id=p_job_id;
  insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
   values(v_grant.grant_id,p_job_id,'proxy','failed','meal_changed');
  return null;
 end if;
 v_now := pg_catalog.clock_timestamp();
 if v_grant.claim_expires_at <= v_now or v_grant.expires_at <= v_now then
  insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
  values(v_grant.grant_id,p_job_id,'proxy','claim_denied','expired');
  return null;
 end if;
 v_execute := pg_catalog.gen_random_uuid();
 update public.analysis_grants set state='claimed',claimed_at=v_now,version=version+1
  where grant_id=v_grant.grant_id and state='issued';
 update public.analysis_jobs set status='claimed',claimed_at=v_now,
  lease_expires_at=least(v_grant.expires_at,v_now+interval '5 minutes'),
  execute_id=v_execute where job_id=p_job_id and status='issued'
  returning * into v_job;
 if not found then raise exception 'inconsistent analysis job state'; end if;
 insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
 values(v_grant.grant_id,p_job_id,'proxy','claimed','ok');
 return pg_catalog.jsonb_build_object('job_id',p_job_id,'grant_id',v_grant.grant_id,
  'meal_id',v_grant.meal_id,'user_id',v_grant.user_id,'action',v_grant.action,
  'execute_id',v_execute,'lease_expires_at',v_job.lease_expires_at);
end $$;

-- Invoke before EVERY data access/stream or model request, not just once at claim.
-- A true check does not grant lasting access; proxy must also whitelist this exact
-- meal/photo, recheck after network delays, and never return Storage signed URLs.
create function public.check_meal_analysis_access(
 p_job_id uuid,p_device_id text,p_execute_id uuid) returns boolean
 language plpgsql security definer set search_path = '' as $$
declare v_grant public.analysis_grants%rowtype; v_job public.analysis_jobs%rowtype;
 v_now timestamptz; v_ok boolean := false;
begin
 select g.* into v_grant from public.analysis_grants g
 join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id for update of g;
 if not found then return false; end if;
 select * into v_job from public.analysis_jobs where job_id=p_job_id;
 v_now := pg_catalog.clock_timestamp();
 if v_grant.state='claimed' and v_job.status='claimed'
  and v_grant.device_id=p_device_id and v_job.execute_id=p_execute_id
  and v_grant.revoked_at is null and v_grant.expires_at>v_now
  and v_job.lease_expires_at>v_now then
  v_ok := public.analysis_snapshot_matches(v_grant);
  v_now := pg_catalog.clock_timestamp();
  v_ok := v_ok and v_grant.expires_at>v_now and v_job.lease_expires_at>v_now;
 end if;
 insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
 values(v_grant.grant_id,p_job_id,'proxy',
  case when v_ok then 'access_checked' else 'access_denied' end,
  case when v_ok then 'ok' when v_grant.revoked_at is not null then 'revoked'
   when v_grant.expires_at<=v_now or v_job.lease_expires_at<=v_now then 'expired'
   when v_grant.device_id is distinct from p_device_id then 'device_mismatch'
   else 'invalid_state' end);
 return v_ok;
end $$;

-- Strict, flat candidate schema: foods array of food_name,calories,protein,
-- carbs,fat with optional estimated_weight_g,confidence,estimated; summary text.
-- Extra fields, nested JSON, URLs, credential-like strings and invalid values fail.
create function public.analysis_candidate_valid(p_candidate jsonb) returns boolean
 language plpgsql immutable set search_path = '' as $$
declare v_food jsonb; v_key text; v_summary text;
begin
 if p_candidate is null or pg_catalog.jsonb_typeof(p_candidate)<>'object'
  or (select count(*) from pg_catalog.jsonb_object_keys(p_candidate))<>2
  or not (p_candidate ? 'foods' and p_candidate ? 'summary')
  or pg_catalog.jsonb_typeof(p_candidate->'foods')<>'array'
  or pg_catalog.jsonb_array_length(p_candidate->'foods') not between 1 and 20
  or pg_catalog.jsonb_typeof(p_candidate->'summary')<>'string' then return false; end if;
 v_summary := p_candidate->>'summary';
 if length(v_summary)>2000
  or v_summary ~* '(https?://|www[.]|bearer|token|secret|service.role|eyJ[A-Za-z0-9_-]{20})'
  then return false; end if;
 for v_food in select value from pg_catalog.jsonb_array_elements(p_candidate->'foods') loop
  if pg_catalog.jsonb_typeof(v_food)<>'object'
   or not (v_food ? 'food_name' and v_food ? 'calories' and v_food ? 'protein'
    and v_food ? 'carbs' and v_food ? 'fat')
   or pg_catalog.jsonb_typeof(v_food->'food_name')<>'string' then return false; end if;
  for v_key in select pg_catalog.jsonb_object_keys(v_food) loop
   if v_key not in ('food_name','estimated_weight_g','calories','protein',
    'carbs','fat','confidence','estimated') then return false; end if;
  end loop;
  if length(v_food->>'food_name') not between 1 and 200
   or (v_food->>'food_name') ~* '(https?://|www[.]|bearer|token|secret|service.role|eyJ[A-Za-z0-9_-]{20})'
   then return false; end if;
  foreach v_key in array array['calories','protein','carbs','fat','estimated_weight_g'] loop
   if v_food ? v_key then
    if v_key='estimated_weight_g' and pg_catalog.jsonb_typeof(v_food->v_key)='null'
     then continue; end if;
    if pg_catalog.jsonb_typeof(v_food->v_key)<>'number'
     or (v_food->>v_key)::numeric not between 0 and 10000 then return false; end if;
   end if;
  end loop;
  if v_food ? 'confidence'
   and pg_catalog.jsonb_typeof(v_food->'confidence')<>'null'
   and (pg_catalog.jsonb_typeof(v_food->'confidence')<>'number'
    or (v_food->>'confidence')::numeric not between 0 and 1) then return false; end if;
  if v_food ? 'estimated' and pg_catalog.jsonb_typeof(v_food->'estimated')<>'boolean'
    then return false; end if;
 end loop;
 return true;
exception when others then return false;
end $$;
revoke all on function public.analysis_candidate_valid(jsonb)
 from public,anon,authenticated,service_role,muse_analysis_proxy;

-- Candidate is segregated in analysis_jobs. No INSERT/UPDATE to meal_records/items;
-- user confirmation is an independent, user-JWT-controlled flow (NOT implemented).
create function public.submit_meal_analysis_result(
 p_job_id uuid,p_device_id text,p_execute_id uuid,p_candidate jsonb) returns boolean
 language plpgsql security definer set search_path = '' as $$
declare v_grant public.analysis_grants%rowtype; v_job public.analysis_jobs%rowtype;
 v_now timestamptz; v_valid boolean := false;
begin
 if p_candidate is null or octet_length(p_candidate::text)>32768
  or not public.analysis_candidate_valid(p_candidate) then return false; end if;
 select g.* into v_grant from public.analysis_grants g
 join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id for update of g;
 if not found then return false; end if;
 select * into v_job from public.analysis_jobs where job_id=p_job_id;
 v_now := pg_catalog.clock_timestamp();
 if v_grant.state='claimed' and v_job.status='claimed'
  and v_grant.device_id=p_device_id and v_job.execute_id=p_execute_id
  and v_grant.revoked_at is null and v_grant.expires_at>v_now
  and v_job.lease_expires_at>v_now then
  v_valid := public.analysis_snapshot_matches(v_grant);
  v_now := pg_catalog.clock_timestamp();
  v_valid := v_valid and v_grant.expires_at>v_now and v_job.lease_expires_at>v_now;
 end if;
 if not v_valid then
  insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
  values(v_grant.grant_id,p_job_id,'proxy','result_denied',
   case when v_grant.revoked_at is not null then 'revoked'
    when v_grant.expires_at<=v_now or v_job.lease_expires_at<=v_now then 'expired'
    when v_grant.device_id is distinct from p_device_id then 'device_mismatch'
    when v_grant.state='claimed' and v_job.status='claimed'
     and v_job.execute_id is not distinct from p_execute_id then 'meal_changed'
    else 'invalid_state' end);
  return false;
 end if;
 update public.analysis_jobs set status='result_ready',result_at=v_now,candidate=p_candidate
 where job_id=p_job_id and status='claimed' and execute_id=p_execute_id;
 if not found then raise exception 'inconsistent analysis job state'; end if;
 update public.analysis_grants set state='result_ready',version=version+1
 where grant_id=v_grant.grant_id and state='claimed';
 insert into public.analysis_audit(grant_id,job_id,actor,event,reason_code)
 values(v_grant.grant_id,p_job_id,'proxy','result_ready','ok');
 return true;
end $$;

-- User reads only their own finished candidate; no direct SELECT on secret-bearing tables.
create function public.get_meal_analysis_job(p_job_id uuid) returns jsonb
 language plpgsql security definer set search_path = '' as $$
declare v_user uuid := auth.uid(); v_grant public.analysis_grants%rowtype;
 v_job public.analysis_jobs%rowtype;
begin
 if auth.role() is distinct from 'authenticated' or v_user is null then
  raise exception 'authentication required' using errcode='28000';
 end if;
 select g.* into v_grant from public.analysis_grants g
 join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id and g.user_id=v_user;
 if not found then return null; end if;
 select * into v_job from public.analysis_jobs where job_id=p_job_id;
 -- Expiry stops new proxy work, not the owner's review of a result that was
 -- already committed before expiry. Never expose a revoked/changed meal candidate.
 if v_grant.state='result_ready' then
  if public.analysis_snapshot_matches(v_grant) then
   return pg_catalog.jsonb_build_object('job_id',v_job.job_id,'status',v_job.status,
    'action',v_grant.action,'meal_id',v_grant.meal_id,'candidate',v_job.candidate,
    'expires_at',v_grant.expires_at);
  end if;
 end if;
 return pg_catalog.jsonb_build_object('job_id',v_job.job_id,'status',v_job.status,
  'action',v_grant.action,'meal_id',v_grant.meal_id,
  'expires_at',v_grant.expires_at);
end $$;

-- PostgreSQL functions otherwise default to PUBLIC EXECUTE. Explicitly isolate them.
revoke all on function public.issue_meal_analysis_grant(uuid,uuid,text,bytea),
 public.revoke_meal_analysis_grant(uuid),public.get_meal_analysis_job(uuid),
 public.consume_meal_analysis_device_nonce(text,text),
 public.activate_meal_analysis_job(uuid,text,bytea),
 public.next_meal_analysis_job(text),public.lookup_meal_analysis_job(uuid,text),
 public.claim_meal_analysis_job(uuid,text,bytea),
 public.check_meal_analysis_access(uuid,text,uuid),
 public.submit_meal_analysis_result(uuid,text,uuid,jsonb)
 from public,anon,authenticated,service_role,muse_analysis_proxy;
grant execute on function public.issue_meal_analysis_grant(uuid,uuid,text,bytea),
 public.revoke_meal_analysis_grant(uuid),public.get_meal_analysis_job(uuid)
 to authenticated;
grant execute on function public.consume_meal_analysis_device_nonce(text,text),
 public.activate_meal_analysis_job(uuid,text,bytea),
 public.next_meal_analysis_job(text),public.lookup_meal_analysis_job(uuid,text),
 public.claim_meal_analysis_job(uuid,text,bytea),
 public.check_meal_analysis_access(uuid,text,uuid),
 public.submit_meal_analysis_result(uuid,text,uuid,jsonb)
 to muse_analysis_proxy;
notify pgrst, 'reload schema';
commit;
