import { describe, expect, it } from 'vitest'
import { demoMode, supabase } from './supabase'
import { demoSummary, getHealthSummary } from './health'

describe('health summary service', () => {
  it('uses local demo data without credentials or network calls', async () => {
    expect(demoMode).toBe(true)
    expect(supabase).toBeNull()
    expect(await getHealthSummary('demo-user')).toEqual(demoSummary)
  })
  it('returns a fresh copy of demo data', async () => {
    const first = await getHealthSummary('demo-user')
    expect(first).not.toBe(demoSummary)
    expect(await getHealthSummary('another-user')).toEqual(first)
  })
})
