import { demoMode, supabase } from './supabase'

export interface HealthSummary {
  recordedAt: string
  heartRate: number | null
  sleepHours: number | null
  steps: number | null
  source: 'demo' | 'supabase'
}

export const demoSummary: HealthSummary = {
  recordedAt: '2026-01-01T08:00:00Z',
  heartRate: 72,
  sleepHours: 7.5,
  steps: 6840,
  source: 'demo',
}

/** Uses the actual stage-1 tables; each request is constrained again by Supabase RLS. */
export async function getHealthSummary(userId: string): Promise<HealthSummary | null> {
  if (demoMode) return { ...demoSummary }
  if (!supabase) throw new Error('Supabase 客户端未配置')
  const [steps, heartRate, sleep] = await Promise.all([
    supabase.from('health_samples').select('value,measured_at').eq('user_id', userId)
      .eq('metric', 'steps').order('measured_at', { ascending: false }).limit(1).maybeSingle(),
    supabase.from('health_samples').select('value,measured_at').eq('user_id', userId)
      .eq('metric', 'heart_rate').order('measured_at', { ascending: false }).limit(1).maybeSingle(),
    supabase.from('sleep_records').select('duration_minutes,end_time').eq('user_id', userId)
      .order('end_time', { ascending: false }).limit(1).maybeSingle(),
  ])
  for (const response of [steps, heartRate, sleep]) if (response.error) throw response.error
  if (!steps.data && !heartRate.data && !sleep.data) return null
  return {
    recordedAt: steps.data?.measured_at ?? heartRate.data?.measured_at ?? sleep.data!.end_time,
    heartRate: heartRate.data == null ? null : Number(heartRate.data.value),
    sleepHours: sleep.data == null ? null : Number(sleep.data.duration_minutes) / 60,
    steps: steps.data == null ? null : Number(steps.data.value),
    source: 'supabase',
  }
}
