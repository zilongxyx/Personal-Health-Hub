// Official SDK check; never log keys, sessions or returned row data.
import { loadEnv } from 'vite'
import { createClient } from '@supabase/supabase-js'

const env = loadEnv('development', process.cwd(), 'VITE_')
const url = env.VITE_SUPABASE_URL
const key = env.VITE_SUPABASE_PUBLISHABLE_KEY
if (!url || !key) { console.log('SDK config: unavailable'); process.exitCode = 2 }
else {
  const client = createClient(url, key, { auth: { persistSession: false, autoRefreshToken: false } })
  try {
    const tables = ['health_samples', 'sleep_records', 'workout_records', 'meal_records',
      'meal_items', 'water_records', 'daily_reports', 'sync_runs']
    for (const table of tables) {
      const { data, error, status } = await client.from(table).select('id').limit(1)
      console.log(`${table}: HTTP ${status}, ${error ? `error code ${error.code ?? 'unknown'}` : `anonymous rows visible=${data?.length ?? 0}`}`)
      if (error?.code === 'PGRST205') process.exitCode = 1
    }
    const { error: storageError } = await client.storage.from('meal-photos').list('', { limit: 1 })
    console.log('private bucket anonymous list:', storageError ? `denied code ${storageError.statusCode ?? 'unknown'}` : 'accepted (requires RLS review)')
  } catch { console.log('SDK connection failed (details suppressed)'); process.exitCode = 1 }
}
