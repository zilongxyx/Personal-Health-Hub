import { demoMode, supabase } from './supabase'

/** Browser-facing contract only. The independently deployed proxy owns grants, tickets and Muse delivery. */
export interface MuseCandidateItem {
  food_name: string
  estimated_weight_g?: number | null
  calories?: number | null
  protein?: number | null
  carbs?: number | null
  fat?: number | null
  confidence?: number | null
}
export interface MuseCandidate {
  foods: MuseCandidateItem[]
  summary?: string | null
}
export interface MuseJob {
  job_id: string
  status: 'issued' | 'claimed' | 'result_ready' | 'revoked' | 'expired' | 'failed' | 'user_confirmed' | 'user_rejected'
  candidate?: MuseCandidate | null
  expires_at?: string
}

const endpoint = import.meta.env.VITE_MUSE_AUTH_API_URL?.trim() || ''
const jobIdPattern = /^[a-zA-Z0-9_-]{1,128}$/
const mealIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function configuredProxy(): URL | null {
  if (demoMode || !supabase || !endpoint) return null
  try {
    const url = new URL(endpoint)
    // A dedicated HTTPS origin, not the Supabase API, with no URL-borne credentials.
    const supabaseOrigin = import.meta.env.VITE_SUPABASE_URL ? new URL(import.meta.env.VITE_SUPABASE_URL).origin : ''
    if (url.protocol !== 'https:' || url.origin === supabaseOrigin || url.username || url.password || url.search || url.hash || url.pathname !== '/' || url.port || !/^[a-z0-9-]+\.onrender\.com$/i.test(url.hostname)) return null
    return url
  } catch { return null }
}

export const museProxyAvailable = () => configuredProxy() !== null

async function request(method: 'POST' | 'GET' | 'DELETE', path: string, body?: object): Promise<MuseJob> {
  const proxy = configuredProxy()
  if (!proxy || !supabase) throw new Error('Muse 分析授权代理未部署或未配置；当前不可联网授权')
  const { data, error } = await supabase.auth.getSession()
  if (error || !data.session?.access_token) throw new Error('用户会话已失效，请重新登录后授权')
  // Only these three proxy calls use the short-lived user access token; never persist or log it.
  const response = await fetch(new URL(path, proxy), {
    method,
    headers: { Authorization: `Bearer ${data.session.access_token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    redirect: 'error', // Never forward Authorization to an HTTP redirect or an unexpected destination.
    cache: 'no-store',
    credentials: 'omit',
  })
  if (!response.ok) throw new Error(`授权代理请求失败（HTTP ${response.status}），请稍后核对任务状态`)
  const raw: unknown = await response.json()
  if (!raw || typeof raw !== 'object') throw new Error('授权代理响应格式无效')
  const value = raw as Record<string, unknown>
  if (typeof value.job_id !== 'string' || !jobIdPattern.test(value.job_id) || !['issued', 'claimed', 'result_ready', 'revoked', 'expired', 'failed', 'user_confirmed', 'user_rejected'].includes(String(value.status))) throw new Error('授权代理响应格式无效')
  const candidate = parseCandidate(value.candidate)
  return { job_id: value.job_id, status: value.status as MuseJob['status'], candidate, expires_at: typeof value.expires_at === 'string' ? value.expires_at : undefined }
}

function parseCandidate(value: unknown): MuseCandidate | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (!Array.isArray(raw.foods)) return null
  const foods = raw.foods.slice(0, 20).filter((item): item is Record<string, unknown> => !!item && typeof item === 'object' && typeof item.food_name === 'string').map(item => ({
    food_name: String(item.food_name).slice(0, 200),
    ...Object.fromEntries(['estimated_weight_g', 'calories', 'protein', 'carbs', 'fat', 'confidence'].map(key => [key, typeof item[key] === 'number' && Number.isFinite(item[key]) ? item[key] : null])),
  })) as MuseCandidateItem[]
  return { foods, summary: typeof raw.summary === 'string' ? raw.summary.slice(0, 2000) : null }
}

export function grantMuseMealAnalysis(mealId: string): Promise<MuseJob> {
  if (!mealIdPattern.test(mealId)) throw new Error('餐食编号无效')
  return request('POST', '/v1/meal-analysis/grants', { meal_id: mealId, device_id: 'muse-vm-dev', action: 'analyze_existing_meal' })
}
export function revokeMuseMealAnalysis(jobId: string): Promise<MuseJob> {
  if (!jobIdPattern.test(jobId)) throw new Error('任务编号无效')
  return request('DELETE', `/v1/meal-analysis/grants/${encodeURIComponent(jobId)}`)
}
export function getMuseMealAnalysis(jobId: string): Promise<MuseJob> {
  if (!jobIdPattern.test(jobId)) throw new Error('任务编号无效')
  return request('GET', `/v1/meal-analysis/grants/${encodeURIComponent(jobId)}`)
}
