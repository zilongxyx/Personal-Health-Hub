-- Service role bypasses RLS, but still requires PostgreSQL table privileges.
-- This migration only grants access; it never drops, resets or rewrites existing rows.
begin;
grant select, insert, update, delete on
 public.health_samples,
 public.sleep_records,
 public.workout_records,
 public.meal_records,
 public.meal_items,
 public.water_records,
 public.daily_reports,
 public.sync_runs
to service_role;
commit;
