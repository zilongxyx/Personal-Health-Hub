-- Personal Health Hub: apply through Supabase migrations; never run against an unbacked-up live database.
begin;

create table public.health_samples (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 metric text not null check (metric in ('steps','heart_rate','resting_heart_rate','spo2','calories','distance','stress','weight')),
 value numeric not null check (value >= 0),
 unit text not null check (length(unit) between 1 and 32),
 measured_at timestamptz not null,
 source text not null check (length(source) between 1 and 64),
 device_name text not null default 'unknown',
 external_id text,
 idempotency_key text not null check (length(idempotency_key) between 1 and 160),
 raw_payload jsonb not null default '{}'::jsonb,
 created_at timestamptz not null default now(),
 unique (user_id, idempotency_key)
);
create index health_samples_user_metric_time on public.health_samples(user_id,metric,measured_at desc);

create table public.sleep_records (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 device_name text not null default 'unknown',
 start_time timestamptz not null,
 end_time timestamptz not null,
 duration_minutes integer not null check (duration_minutes >= 0),
 sleep_quality text,
 sleep_stages jsonb not null default '{}'::jsonb,
 raw_payload jsonb not null default '{}'::jsonb,
 idempotency_key text not null check (length(idempotency_key) between 1 and 160),
 created_at timestamptz not null default now(),
 check (end_time > start_time),
 unique (user_id,idempotency_key)
);
create index sleep_records_user_time on public.sleep_records(user_id,start_time desc);

create table public.workout_records (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 device_name text not null default 'unknown',
 sport_type text not null,
 start_time timestamptz not null,
 end_time timestamptz not null,
 duration_minutes integer not null check (duration_minutes >= 0),
 calories numeric check (calories >= 0),
 distance numeric check (distance >= 0),
 average_heart_rate numeric check (average_heart_rate >= 0),
 maximum_heart_rate numeric check (maximum_heart_rate >= 0),
 raw_payload jsonb not null default '{}'::jsonb,
 idempotency_key text not null check (length(idempotency_key) between 1 and 160),
 created_at timestamptz not null default now(),
 check (end_time > start_time),
 unique (user_id,idempotency_key)
);
create index workout_records_user_time on public.workout_records(user_id,start_time desc);

create table public.meal_records (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 meal_type text not null check (meal_type in ('breakfast','lunch','dinner','snack')),
 eaten_at timestamptz not null,
 total_calories numeric not null default 0 check (total_calories >= 0),
 total_protein numeric not null default 0 check (total_protein >= 0),
 total_carbs numeric not null default 0 check (total_carbs >= 0),
 total_fat numeric not null default 0 check (total_fat >= 0),
 image_path text check (image_path is null or image_path like user_id::text || '/%'),
 notes text,
 estimated boolean not null default true,
 analysis_status text not null default 'pending' check (analysis_status in ('pending','confirmed','rejected')),
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 unique (id,user_id)
);
create index meal_records_user_time on public.meal_records(user_id,eaten_at desc);

create table public.meal_items (
 id uuid primary key default gen_random_uuid(),
 meal_id uuid not null,
 user_id uuid not null references auth.users(id) on delete cascade,
 food_name text not null check (length(food_name) between 1 and 200),
 estimated_weight_g numeric check (estimated_weight_g >= 0),
 calories numeric not null check (calories >= 0),
 protein numeric not null check (protein >= 0),
 carbs numeric not null check (carbs >= 0),
 fat numeric not null check (fat >= 0),
 confidence numeric check (confidence between 0 and 1),
 foreign key (meal_id,user_id) references public.meal_records(id,user_id) on delete cascade
);
create index meal_items_user_meal on public.meal_items(user_id,meal_id);

create table public.water_records (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 recorded_at timestamptz not null,
 amount_ml integer not null check (amount_ml > 0 and amount_ml <= 10000),
 beverage_type text not null default 'water',
 notes text
);
create index water_records_user_time on public.water_records(user_id,recorded_at desc);

create table public.daily_reports (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 report_date date not null,
 report_period text not null default 'daily' check (report_period in ('daily','weekly')),
 summary text not null,
 activity_analysis text not null default '',
 nutrition_analysis text not null default '',
 sleep_analysis text not null default '',
 recommendations text not null default '',
 generated_at timestamptz not null default now(),
 unique (user_id,report_date,report_period)
);
create index daily_reports_user_date on public.daily_reports(user_id,report_date desc);

create table public.sync_runs (
 id uuid primary key default gen_random_uuid(),
 user_id uuid not null references auth.users(id) on delete cascade,
 source text not null,
 started_at timestamptz not null default now(),
 finished_at timestamptz,
 status text not null check (status in ('running','success','failed')),
 trigger_reason text not null,
 records_read integer not null default 0 check (records_read >= 0),
 records_inserted integer not null default 0 check (records_inserted >= 0),
 error_message text,
 check (finished_at is null or finished_at >= started_at)
);
create index sync_runs_user_started on public.sync_runs(user_id,started_at desc);

create function public.set_meal_updated_at() returns trigger language plpgsql set search_path = '' as $$
begin new.updated_at := now(); return new; end;
$$;
create trigger meal_updated_at before update on public.meal_records for each row execute function public.set_meal_updated_at();

-- Explicit grants: anon has no business table privileges; authenticated writes only user-maintained rows.
revoke all on public.health_samples,public.sleep_records,public.workout_records,public.meal_records,public.meal_items,public.water_records,public.daily_reports,public.sync_runs from anon, authenticated;
grant select on public.health_samples,public.sleep_records,public.workout_records,public.daily_reports,public.sync_runs to authenticated;
grant select,insert,update,delete on public.meal_records,public.meal_items,public.water_records to authenticated;

alter table public.health_samples enable row level security;
alter table public.sleep_records enable row level security;
alter table public.workout_records enable row level security;
alter table public.meal_records enable row level security;
alter table public.meal_items enable row level security;
alter table public.water_records enable row level security;
alter table public.daily_reports enable row level security;
alter table public.sync_runs enable row level security;

create policy owner_read on public.health_samples for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_read on public.sleep_records for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_read on public.workout_records for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_read on public.daily_reports for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_read on public.sync_runs for select to authenticated using ((select auth.uid()) = user_id);

create policy owner_select on public.meal_records for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_insert on public.meal_records for insert to authenticated with check ((select auth.uid()) = user_id);
create policy owner_update on public.meal_records for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy owner_delete on public.meal_records for delete to authenticated using ((select auth.uid()) = user_id);
create policy owner_select on public.meal_items for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_insert on public.meal_items for insert to authenticated with check ((select auth.uid()) = user_id);
create policy owner_update on public.meal_items for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy owner_delete on public.meal_items for delete to authenticated using ((select auth.uid()) = user_id);
create policy owner_select on public.water_records for select to authenticated using ((select auth.uid()) = user_id);
create policy owner_insert on public.water_records for insert to authenticated with check ((select auth.uid()) = user_id);
create policy owner_update on public.water_records for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy owner_delete on public.water_records for delete to authenticated using ((select auth.uid()) = user_id);

-- All images are private; paths must start with the authenticated user's UUID followed by '/'.
insert into storage.buckets (id,name,public) values ('meal-photos','meal-photos',false) on conflict (id) do update set public = false;
create policy meal_photo_read on storage.objects for select to authenticated
 using (bucket_id = 'meal-photos' and (storage.foldername(name))[1] = (select auth.uid())::text);
create policy meal_photo_insert on storage.objects for insert to authenticated
 with check (bucket_id = 'meal-photos' and (storage.foldername(name))[1] = (select auth.uid())::text);
create policy meal_photo_update on storage.objects for update to authenticated
 using (bucket_id = 'meal-photos' and (storage.foldername(name))[1] = (select auth.uid())::text)
 with check (bucket_id = 'meal-photos' and (storage.foldername(name))[1] = (select auth.uid())::text);
create policy meal_photo_delete on storage.objects for delete to authenticated
 using (bucket_id = 'meal-photos' and (storage.foldername(name))[1] = (select auth.uid())::text);
commit;
