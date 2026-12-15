-- Stage 3.1 additive UX correction: do not rewrite applied 202612140001.
-- Display expiry is a read-only projection. Database claim/check/submit already
-- enforce their own row-lock + clock_timestamp deadlines and remain authoritative.
begin;
create or replace function public.get_meal_analysis_job(p_job_id uuid) returns jsonb
 language plpgsql security definer set search_path = '' as $$
declare v_user uuid := auth.uid(); v_grant public.analysis_grants%rowtype;
 v_job public.analysis_jobs%rowtype; v_status text;
 v_now timestamptz;
begin
 if auth.role() is distinct from 'authenticated' or v_user is null then
  raise exception 'authentication required' using errcode='28000';
 end if;
 select g.* into v_grant from public.analysis_grants g
 join public.analysis_jobs j on j.grant_id=g.grant_id
 where j.job_id=p_job_id and g.user_id=v_user;
 if not found then return null; end if;
 select * into v_job from public.analysis_jobs where job_id=p_job_id;
 v_now := pg_catalog.clock_timestamp();
 v_status := v_job.status;
 if v_job.status='issued' and
   (v_grant.claim_expires_at<=v_now or v_grant.expires_at<=v_now) then
  v_status := 'expired';
 elsif v_job.status='claimed' and
   (v_job.lease_expires_at<=v_now or v_grant.expires_at<=v_now) then
  v_status := 'expired';
 end if;
 -- Already committed candidates remain reviewable after the lease expires,
 -- but never after their meal/photo snapshot changes.
 if v_grant.state='result_ready' then
  if public.analysis_snapshot_matches(v_grant) then
   return pg_catalog.jsonb_build_object('job_id',v_job.job_id,'status','result_ready',
    'action',v_grant.action,'meal_id',v_grant.meal_id,
    'candidate',v_job.candidate,'expires_at',v_grant.expires_at);
  end if;
  v_status := 'failed';
 end if;
 return pg_catalog.jsonb_build_object('job_id',v_job.job_id,'status',v_status,
  'action',v_grant.action,'meal_id',v_grant.meal_id,
  'expires_at',v_grant.expires_at);
end $$;
-- Replacing this function retains its established owner/ACL, but assert the
-- intended only-user EXECUTE explicitly for portability and future review.
revoke all on function public.get_meal_analysis_job(uuid)
 from public,anon,service_role,muse_analysis_proxy;
grant execute on function public.get_meal_analysis_job(uuid) to authenticated;
notify pgrst, 'reload schema';
commit;
