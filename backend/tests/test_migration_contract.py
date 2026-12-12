"""Static safety checks only; live Supabase RLS integration still required."""
from pathlib import Path

SQL = (Path(__file__).resolve().parents[2] / 'supabase' / 'migrations' /
       '202612110001_initial_schema.sql').read_text(encoding='utf-8').lower()
TABLES = ('health_samples', 'sleep_records', 'workout_records', 'meal_records',
          'meal_items', 'water_records', 'daily_reports', 'sync_runs')


def test_all_business_tables_have_owner_and_rls():
    for name in TABLES:
        assert f'create table public.{name}' in SQL
        assert f'alter table public.{name} enable row level security' in SQL
        assert f'on public.{name} for select to authenticated using ((select auth.uid()) = user_id)' in SQL


def test_no_anonymous_grants_and_server_only_health_writes():
    assert 'revoke all on' in SQL
    assert 'from anon, authenticated' in SQL
    for table in ('health_samples', 'sleep_records', 'workout_records', 'daily_reports', 'sync_runs'):
        assert f'for insert to authenticated' not in SQL.split(f'on public.{table} ')[1].split(';')[0]
    assert "values ('meal-photos','meal-photos',false)" in SQL
