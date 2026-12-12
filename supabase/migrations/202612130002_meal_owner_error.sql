-- Return a proper authorization error rather than HTTP 500 for a missing/foreign meal.
-- Replaces only the function body; keeps tables, data, and previous migration immutable.
begin;
create or replace function public.update_meal(p_meal_id uuid,p_payload jsonb) returns jsonb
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
 if not found then raise exception 'meal not found' using errcode='42501'; end if;
 update public.meal_records set
  meal_type=p_payload->>'meal_type',eaten_at=(p_payload->>'eaten_at')::timestamptz,
  image_path=p_payload->>'image_path',notes=p_payload->>'notes',
  estimated=coalesce((p_payload->>'estimated')::boolean,true),
  analysis_status=coalesce(p_payload->>'analysis_status','confirmed'),
  request_hash=null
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
notify pgrst, 'reload schema';
commit;
