import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'

const mock = vi.hoisted(() => ({ getSession: vi.fn(), fetch: vi.fn() }))
vi.mock('./supabase', () => ({ demoMode: false, supabase: { auth: { getSession: mock.getSession } } }))
const mealId = '22f5a416-9ffc-43f5-84b1-fbf7d0007701'
const jobId = 'job-42'
async function service() { vi.resetModules(); return import('./museAnalysis') }
beforeEach(() => {
  vi.stubGlobal('fetch', mock.fetch)
  vi.stubEnv('VITE_MUSE_AUTH_API_URL', 'https://consent-dev.onrender.com/')
  vi.stubEnv('VITE_SUPABASE_URL', 'https://db.example.test')
  mock.getSession.mockResolvedValue({ data: { session: { access_token: 'short-user-access-token' } }, error: null })
  mock.fetch.mockResolvedValue({ ok: true, json: async () => ({ job_id: jobId, status: 'issued' }) })
})
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.clearAllMocks() })

describe('Muse independent HTTPS proxy contract', () => {
  it('defaults to unavailable and does not fetch when missing, HTTP or a Supabase origin', async () => {
    for (const value of ['', 'http://consent-dev.onrender.com/', 'https://db.example.test/', 'https://not-render.example.test/', 'https://consent-dev.onrender.com:8443/']) {
      vi.stubEnv('VITE_MUSE_AUTH_API_URL', value)
      const api = await service()
      expect(api.museProxyAvailable()).toBe(false)
      await expect(api.grantMuseMealAnalysis(mealId)).rejects.toThrow('未部署')
    }
    expect(mock.getSession).not.toHaveBeenCalled()
    expect(mock.fetch).not.toHaveBeenCalled()
  })
  it('limits bearer use to three proxy requests, fixed action and device, no redirect or cookie', async () => {
    const api = await service()
    await api.grantMuseMealAnalysis(mealId)
    await api.getMuseMealAnalysis(jobId)
    await api.revokeMuseMealAnalysis(jobId)
    expect(mock.fetch).toHaveBeenCalledTimes(3)
    expect(mock.fetch.mock.calls.map(([url, options]) => [String(url), options.method])).toEqual([
      ['https://consent-dev.onrender.com/v1/meal-analysis/grants', 'POST'],
      ['https://consent-dev.onrender.com/v1/meal-analysis/grants/job-42', 'GET'],
      ['https://consent-dev.onrender.com/v1/meal-analysis/grants/job-42', 'DELETE'],
    ])
    const options = mock.fetch.mock.calls[0][1]
    expect(options.headers.Authorization).toBe('Bearer short-user-access-token')
    expect(options.body).toBe(JSON.stringify({ meal_id: mealId, device_id: 'muse-vm-dev', action: 'analyze_existing_meal' }))
    expect(options).toMatchObject({ credentials: 'omit', redirect: 'error', cache: 'no-store' })
    expect(mock.fetch.mock.calls[1][1].body).toBeUndefined()
  })
  it('rejects bad identifiers, missing login and malformed proxy response without exposing token', async () => {
    const api = await service()
    expect(() => api.grantMuseMealAnalysis('../foreign')).toThrow('编号无效')
    expect(() => api.getMuseMealAnalysis('../foreign')).toThrow('编号无效')
    mock.getSession.mockResolvedValueOnce({ data: { session: null }, error: null })
    await expect(api.grantMuseMealAnalysis(mealId)).rejects.toThrow('会话已失效')
    mock.fetch.mockResolvedValueOnce({ ok: false, status: 403 })
    await expect(api.grantMuseMealAnalysis(mealId)).rejects.toThrow('HTTP 403')
    mock.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ job_id: '../unsafe', status: 'issued' }) })
    await expect(api.grantMuseMealAnalysis(mealId)).rejects.toThrow('响应格式无效')
    expect(mock.fetch).toHaveBeenCalledTimes(2)
  })
  it('parses candidate fields as inert structured data', async () => {
    mock.fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ job_id: jobId, status: 'result_ready', candidate: { foods: [{ food_name: '<script>evil</script>', calories: 90 }], summary: '核对' } }) })
    const api = await service()
    const result = await api.getMuseMealAnalysis(jobId)
    expect(result.candidate?.foods[0].food_name).toBe('<script>evil</script>')
    expect(result.candidate?.foods[0].calories).toBe(90)
  })
})
