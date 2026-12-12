// Node-only integration test using the same public SDK/auth APIs as the Vue app.
// Receives synthetic test passwords in ephemeral process environment; never logs them.
import { loadEnv } from 'vite'
import { createClient } from '@supabase/supabase-js'

const env = loadEnv('development', process.cwd(), 'VITE_')
const supabase = createClient(env.VITE_SUPABASE_URL, env.VITE_SUPABASE_PUBLISHABLE_KEY,
  { auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false } })
const accounts = [
  [process.env.PHH_TEST_A_EMAIL, process.env.PHH_TEST_A_PASSWORD, process.env.PHH_TEST_A_ID],
  [process.env.PHH_TEST_B_EMAIL, process.env.PHH_TEST_B_PASSWORD, process.env.PHH_TEST_B_ID],
]
try {
  for (const [email, password, id] of accounts) {
    if (!email || !password || !id) throw new Error('synthetic account config missing')
    const signed = await supabase.auth.signInWithPassword({ email, password })
    if (signed.error || signed.data.user?.id !== id) throw new Error('sign-in identity mismatch')
    const { data, error } = await supabase.from('health_samples').select('id,user_id')
      .eq('user_id', id).limit(10)
    if (error || data?.length !== 1 || data[0].user_id !== id) throw new Error('authenticated read failed')
    console.log('PASS: public SDK signed in and read current user synthetic sample')
    const signout = await supabase.auth.signOut()
    if (signout.error) throw new Error('sign-out failed')
    const session = await supabase.auth.getSession()
    if (session.data.session !== null) throw new Error('session persisted after sign-out')
    console.log('PASS: public SDK signed out and cleared session')
  }
  console.log('PASS: public SDK switched from A to B without cross-user session reuse')
} catch {
  console.log('FAILED: public SDK auth flow (details suppressed)')
  process.exitCode = 1
}
