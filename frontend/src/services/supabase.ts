import { createClient, type SupabaseClient } from '@supabase/supabase-js'

const url = import.meta.env.VITE_SUPABASE_URL?.trim()
const publishableKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY?.trim()

/** Demo mode requires no credentials and never contacts Supabase. */
export const demoMode = import.meta.env.MODE === 'test' || import.meta.env.VITE_DEMO_MODE === 'true' || !url || !publishableKey

// Browser clients may use ONLY a public anon/publishable key; never inject a service-role key.
export const supabase: SupabaseClient | null = demoMode ? null : createClient(url!, publishableKey!, {
  auth: { autoRefreshToken: true, persistSession: true, detectSessionInUrl: true },
})
