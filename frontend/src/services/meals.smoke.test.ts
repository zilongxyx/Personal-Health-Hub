import { createClient } from '@supabase/supabase-js'
import { describe, expect, it } from 'vitest'

// Opt-in read-only smoke check. Supply an already-created synthetic user JWT via
// SUPABASE_SMOKE_JWT; no user creation, writes, or migration execution occurs here.
const url = import.meta.env.VITE_SUPABASE_URL
const publishableKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY
const jwt = (globalThis as typeof globalThis & { process?: { env?: Record<string, string | undefined> } }).process?.env?.SUPABASE_SMOKE_JWT
const smoke = url && publishableKey && jwt ? describe : describe.skip
smoke('live Supabase authenticated read-only meals smoke', () => {
  it('reads RLS-scoped meals and items using a synthetic user JWT', async () => {
    const client = createClient(url!, publishableKey!, {
      global: { headers: { Authorization: `Bearer ${jwt}` } },
      auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false },
    })
    const [meals, items] = await Promise.all([
      client.from('meal_records').select('id,user_id,client_request_id,meal_type,total_calories').limit(5),
      client.from('meal_items').select('id,user_id,meal_id,estimated').limit(5),
    ])
    expect(meals.error).toBeNull()
    expect(items.error).toBeNull()
    const sub = JSON.parse(atob(jwt!.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sub as string
    expect(meals.data?.every(row => row.user_id === sub)).toBe(true)
    expect(items.data?.every(row => row.user_id === sub)).toBe(true)
  })
})
