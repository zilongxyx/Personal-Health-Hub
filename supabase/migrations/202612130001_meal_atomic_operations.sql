-- Stage 2: atomically manage meals and items without modifying prior migrations.
-- SECURITY DEFINER is strictly limited to auth.uid() and explicit owner checks.
begin;
alter table public.meal_records add column client_request_id text;
alter table public.meal_records add constraint meal_request_id_length
 check (client_request_id is null or length(client_request_id) between 1 and 160);
alter table public.meal_records add column request_hash text;
create unique index meal_user_request_unique on public.meal_records(user_id,client_request_id)
 where client_request_id is not null;
alter table public.meal_items add column estimated boolean not null default true;
alter table public.meal_items add constraint meal_food_name_not_blank check (length(btrim(food_name)) > 0);
alter table public.meal_records add constraint meal_notes_length check (notes is null or length(notes) <= 5000);

-- Prevent clients from bypassing atomic total calculations with direct table writes.
revoke insert,update,delete on public.meal_records,public.meal_items from authenticated;

create function public.create_meal(p_payload jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
 v_user uuid := (select auth.uid());
 v_req text;
 v_hash text;
 v_id uuid;
 v_old_hash text;
begin
 if v_user is null or (select auth.role()) is distinct from 'authenticated' then
  raise exception 'authentication required' using errcode='28000';
 end if;
 if p_payload is null or jsonb_typeof(p_payload) <> 'object' or p_payload ? 'user_id' then
  raise exception 'invalid meal payload' using errcode='22023';
 end if;
 v_req := p_payload->>'client_request_id';
 if v_req is null or length(v_req) not between 1 and 160 then
  raise exception 'client_request_id required' using errcode='22023';
 end if;
 if jsonb_typeof(p_payload->'items') is distinct from 'array'
    or jsonb_array_length(p_payload->'items') not between 1 and 50 then
  raise exception 'meal must contain 1 to 50 items' using errcode='22023';
 end if;
 if (p_payload->>'eaten_at') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' then
  raise exception 'eaten_at requires timezone offset' using errcode='22023';
 end if;
 v_hash := md5(p_payload::text);
 insert into public.meal_records
  (user_id,meal_type,eaten_at,image_path,notes,estimated,analysis_status,client_request_id,request_hash)
 values
  (v_user,p_payload->>'meal_type',(p_payload->>'eaten_at')::timestamptz,
   p_payload->>'image_path',p_payload->>'notes',
   coalesce((p_payload->>'estimated')::boolean,true),
   coalesce(p_payload->>'analysis_status','confirmed'),v_req,v_hash)
 on conflict (user_id,client_request_id) where client_request_id is not null do nothing
 returning id into v_id;
 if v_id is null then
  select id,request_hash into v_id,v_old_hash from public.meal_records
   where user_id=v_user and client_request_id=v_req;
  if v_id is null or v_old_hash is distinct from v_hash then
   raise exception 'client_request_id conflicts with another payload' using errcode='23505';
  end if;
  return (select to_jsonb(m) || jsonb_build_object('duplicate',true)
   from public.meal_records m where m.id=v_id and m.user_id=v_user);
 end if;
 insert into public.meal_items
  (meal_id,user_id,food_name,estimated_weight_g,calories,protein,carbs,fat,estimated,confidence)
 select v_id,v_user,i.food_name,i.estimated_weight_g,i.calories,i.protein,i.carbs,i.fat,
        coalesce(i.estimated,true),i.confidence
 from jsonb_to_recordset(p_payload->'items') as i
  (food_name text,estimated_weight_g numeric,calories numeric,protein numeric,
   carbs numeric,fat numeric,estimated boolean,confidence numeric);
 update public.meal_records m set
  total_calories=t.calories,total_protein=t.protein,total_carbs=t.carbs,total_fat=t.fat
 from (select coalesce(sum(calories),0) calories,coalesce(sum(protein),0) protein,
              coalesce(sum(carbs),0) carbs,coalesce(sum(fat),0) fat
       from public.meal_items where meal_id=v_id and user_id=v_user) t
 where m.id=v_id and m.user_id=v_user;
 return (select to_jsonb(m) || jsonb_build_object('duplicate',false)
  from public.meal_records m where m.id=v_id and m.user_id=v_user);
end;
$$;

create function public.update_meal(p_meal_id uuid,p_payload jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_user uuid := (select auth.uid()); v_id uuid;
begin
 if v_user is null or (select auth.role()) is distinct from 'authenticated' then
  raise exception 'authentication required' using errcode='28000';
 end if;
 if p_payload is null or jsonb_typeof(p_payload) <> 'object' or p_payload ? 'user_id' then
  raise exception 'invalid meal payload' using errcode='22023';
 end if;
 if jsonb_typeof(p_payload->'items') is distinct from 'array'
    or jsonb_array_length(p_payload->'items') not between 1 and 50 then
  raise exception 'meal must contain 1 to 50 items' using errcode='22023';
 end if;
 if (p_payload->>'eaten_at') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' then
  raise exception 'eaten_at requires timezone offset' using errcode='22023';
 end if;
 perform 1 from public.meal_records where id=p_meal_id and user_id=v_user for update;
 if not found then raise exception 'meal not found' using errcode='P0002'; end if;
 update public.meal_records set
  meal_type=p_payload->>'meal_type',eaten_at=(p_payload->>'eaten_at')::timestamptz,
  image_path=p_payload->>'image_path',notes=p_payload->>'notes',
  estimated=coalesce((p_payload->>'estimated')::boolean,true),
  analysis_status=coalesce(p_payload->>'analysis_status','confirmed'),
  request_hash=null -- Replaying the original create after edits must conflict, not return changed content.
 where id=p_meal_id and user_id=v_user returning id into v_id;
 delete from public.meal_items where meal_id=v_id and user_id=v_user;
 insert into public.meal_items
  (meal_id,user_id,food_name,estimated_weight_g,calories,protein,carbs,fat,estimated,confidence)
 select v_id,v_user,i.food_name,i.estimated_weight_g,i.calories,i.protein,i.carbs,i.fat,
        coalesce(i.estimated,true),i.confidence
 from jsonb_to_recordset(p_payload->'items') as i
  (food_name text,estimated_weight_g numeric,calories numeric,protein numeric,
   carbs numeric,fat numeric,estimated boolean,confidence numeric);
 update public.meal_records m set
  total_calories=t.calories,total_protein=t.protein,total_carbs=t.carbs,total_fat=t.fat
 from (select coalesce(sum(calories),0) calories,coalesce(sum(protein),0) protein,
              coalesce(sum(carbs),0) carbs,coalesce(sum(fat),0) fat
       from public.meal_items where meal_id=v_id and user_id=v_user) t
 where m.id=v_id and m.user_id=v_user;
 return (select to_jsonb(m) from public.meal_records m where m.id=v_id and m.user_id=v_user);
end;
$$;

create function public.delete_meal(p_meal_id uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
declare v_user uuid := (select auth.uid()); v_id uuid;
begin
 if v_user is null or (select auth.role()) is distinct from 'authenticated' then
  raise exception 'authentication required' using errcode='28000';
 end if;
 delete from public.meal_records where id=p_meal_id and user_id=v_user returning id into v_id;
 return v_id is not null;
end;
$$;

revoke all on function public.create_meal(jsonb),public.update_meal(uuid,jsonb),public.delete_meal(uuid)
 from public,anon,service_role;
grant execute on function public.create_meal(jsonb),public.update_meal(uuid,jsonb),public.delete_meal(uuid)
 to authenticated;
notify pgrst, 'reload schema';
commit;
