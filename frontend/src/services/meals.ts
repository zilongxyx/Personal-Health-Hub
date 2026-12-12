import { demoMode, supabase } from './supabase'

export type MealType = 'breakfast' | 'lunch' | 'dinner' | 'snack'
export const mealLabels: Record<MealType, string> = { breakfast: '早餐', lunch: '午餐', dinner: '晚餐', snack: '加餐' }
export const mealTypes = Object.keys(mealLabels) as MealType[]
export interface MealItemInput {
  food_name: string
  estimated_weight_g: number | null
  calories: number
  protein: number
  carbs: number
  fat: number
  estimated: boolean
  confidence: number | null
}
export interface MealPayload {
  meal_type: MealType
  eaten_at: string
  notes: string | null
  image_path: string | null
  estimated: boolean
  analysis_status: 'pending' | 'confirmed' | 'rejected'
  client_request_id: string
  items: MealItemInput[]
}
export interface MealRecord extends Omit<MealPayload, 'client_request_id'> {
  id: string
  user_id: string
  client_request_id: string | null
  total_calories: number
  total_protein: number
  total_carbs: number
  total_fat: number
  items: (MealItemInput & { id: string })[]
}

const canonicalPhotoPath = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.(jpg|jpeg|png|webp|heic)$/
const demoMeals = new Map<string, MealRecord[]>()
const demoRequestHashes = new Map<string, string>()
const demoUser = (id: string) => {
  if (!demoMeals.has(id)) demoMeals.set(id, [])
  return demoMeals.get(id)!
}
const client = () => {
  if (!supabase) throw new Error('Supabase 客户端未配置')
  return supabase
}
export function localDayRange(date: string): { start: string; end: string } {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error('日期格式无效')
  // Health-day boundaries use the configured default Asia/Shanghai, never browser locale.
  const start = new Date(`${date}T00:00:00+08:00`)
  if (Number.isNaN(start.getTime()) || localDate(start) !== date) throw new Error('日期无效')
  const end = new Date(start.getTime() + 86400000)
  return { start: start.toISOString(), end: end.toISOString() }
}
export function localDate(date: Date): string {
  const fields = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Shanghai',
    year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(date)
  const part = (type: string) => fields.find(field => field.type === type)?.value ?? ''
  return `${part('year')}-${part('month')}-${part('day')}`
}
export function mealTotals(items: MealItemInput[]) {
  return {
    total_calories: items.reduce((v, item) => v + Number(item.calories), 0),
    total_protein: items.reduce((v, item) => v + Number(item.protein), 0),
    total_carbs: items.reduce((v, item) => v + Number(item.carbs), 0),
    total_fat: items.reduce((v, item) => v + Number(item.fat), 0),
  }
}
export function validateMeal(payload: MealPayload, userId: string) {
  if (!mealTypes.includes(payload.meal_type) || !/(Z|[+-]\d{2}:\d{2})$/.test(payload.eaten_at) || !Number.isFinite(Date.parse(payload.eaten_at))) throw new Error('请填写有效的餐次与带时区用餐时间')
  if (!payload.items.length || payload.items.length > 50) throw new Error('每餐须包含 1–50 种食物')
  if (payload.notes && payload.notes.length > 5000) throw new Error('备注最多 5000 字')
  if (!payload.client_request_id.trim() || payload.client_request_id.length > 160) throw new Error('请求标识长度无效')
  if (payload.image_path && (!canonicalPhotoPath.test(payload.image_path) || !payload.image_path.startsWith(`${userId}/`))) throw new Error('照片路径不属于当前用户或格式无效')
  for (const item of payload.items) {
    if (!item.food_name.trim() || item.food_name.length > 200) throw new Error('食物名称应为 1–200 字')
    for (const n of [item.calories, item.protein, item.carbs, item.fat, item.estimated_weight_g]) if (n !== null && (!Number.isFinite(n) || n < 0)) throw new Error('重量及营养值必须为非负数字')
    if (item.confidence !== null && (!Number.isFinite(item.confidence) || item.confidence < 0 || item.confidence > 1)) throw new Error('可信度必须介于 0 和 1')
  }
}
export async function listMeals(userId: string, from: string, until: string): Promise<MealRecord[]> {
  if (demoMode) return demoUser(userId).filter(m => m.eaten_at >= from && m.eaten_at < until).sort((a, b) => b.eaten_at.localeCompare(a.eaten_at))
  const { data, error } = await client().from('meal_records').select('id,user_id,meal_type,eaten_at,notes,image_path,estimated,analysis_status,client_request_id,total_calories,total_protein,total_carbs,total_fat,items:meal_items(id,food_name,estimated_weight_g,calories,protein,carbs,fat,estimated,confidence)')
    .eq('user_id', userId).gte('eaten_at', from).lt('eaten_at', until).order('eaten_at', { ascending: false })
  if (error) throw error
  return (data ?? []).map(raw => ({ ...raw, items: raw.items ?? [] })) as MealRecord[]
}
export async function getMeal(userId: string, id: string): Promise<MealRecord> {
  if (demoMode) {
    const found = demoUser(userId).find(m => m.id === id)
    if (!found) throw new Error('餐食不存在')
    return found
  }
  const { data, error } = await client().from('meal_records').select('id,user_id,meal_type,eaten_at,notes,image_path,estimated,analysis_status,client_request_id,total_calories,total_protein,total_carbs,total_fat,items:meal_items(id,food_name,estimated_weight_g,calories,protein,carbs,fat,estimated,confidence)')
    .eq('user_id', userId).eq('id', id).single()
  if (error) throw error
  return { ...data, items: data.items ?? [] } as MealRecord
}
export async function saveMeal(userId: string, payload: MealPayload, id?: string): Promise<MealRecord> {
  validateMeal(payload, userId)
  if (demoMode) {
    const meals = demoUser(userId)
    const existing = id ? meals.find(m => m.id === id) : meals.find(m => m.client_request_id === payload.client_request_id)
    if (id && !existing) throw new Error('餐食不存在')
    const requestKey = `${userId}:${payload.client_request_id}`
    if (!id && existing) {
      if (demoRequestHashes.get(requestKey) !== JSON.stringify(payload)) throw new Error('请求标识与已有记录冲突')
      return existing
    }
    const result: MealRecord = { ...payload, id: id ?? crypto.randomUUID(), user_id: userId, items: payload.items.map((item) => ({ ...item, id: crypto.randomUUID() })), ...mealTotals(payload.items) }
    if (existing) {
      demoRequestHashes.set(`${userId}:${existing.client_request_id}`, '__updated__')
      result.client_request_id = existing.client_request_id
      meals.splice(meals.indexOf(existing), 1, result)
    } else {
      demoRequestHashes.set(requestKey, JSON.stringify(payload))
      meals.push(result)
    }
    return result
  }
  const { data, error } = id
    ? await client().rpc('update_meal', { p_meal_id: id, p_payload: payload })
    : await client().rpc('create_meal', { p_payload: payload })
  if (error) throw error
  const resultId = (data as { id?: string } | null)?.id ?? id
  if (!resultId) throw new Error('餐食已保存，但接口未返回 id；请刷新后确认')
  try { return await getMeal(userId, resultId) }
  catch {
    // The atomic RPC committed; a subsequent read failure must not be treated as a failed upload.
    return { ...payload, id: resultId, user_id: userId, items: payload.items.map((item, index) => ({ ...item, id: `pending-${index}` })), ...mealTotals(payload.items) }
  }
}
export async function deleteMeal(userId: string, meal: MealRecord): Promise<void> {
  if (demoMode) {
    const meals = demoUser(userId)
    const index = meals.findIndex(m => m.id === meal.id)
    if (index < 0) throw new Error('餐食不存在')
    demoRequestHashes.delete(`${userId}:${meals[index].client_request_id}`)
    meals.splice(index, 1)
    return
  }
  if (meal.image_path) assertOwnPath(userId, meal.image_path)
  const { data, error } = await client().rpc('delete_meal', { p_meal_id: meal.id })
  if (error) throw error
  if (data !== true) throw new Error('餐食未删除，请刷新核对')
  if (meal.image_path) {
    try { await deleteMealPhoto(userId, meal.image_path) }
    catch (cleanupError) {
      rememberPhotoCleanup(userId, meal.image_path)
      throw new Error(`记录已删除，照片清理待处理（已记录路径）：${cleanupError instanceof Error ? cleanupError.message : '未知错误'}`)
    }
  }
}
export function rememberPhotoCleanup(userId: string, path: string) {
  try {
    const key = `meal-photo-cleanup:${userId}`
    const previous = JSON.parse(localStorage.getItem(key) ?? '[]') as string[]
    localStorage.setItem(key, JSON.stringify([...new Set([...previous, path])]))
  } catch { console.error('照片清理路径无法写入本地存储（细节已隐藏）') }
}
export async function retryPhotoCleanup(userId: string): Promise<number> {
  if (demoMode) return 0
  const key = `meal-photo-cleanup:${userId}`
  const pending = JSON.parse(localStorage.getItem(key) ?? '[]') as string[]
  const remaining: string[] = []
  for (const path of pending) {
    try { await deleteMealPhoto(userId, path) }
    catch { remaining.push(path) }
  }
  localStorage.setItem(key, JSON.stringify(remaining))
  return remaining.length
}
function assertOwnPath(userId: string, path: string) {
  if (!path.startsWith(`${userId}/`) || !canonicalPhotoPath.test(path)) throw new Error('无权访问此照片路径')
}
export async function uploadMealPhoto(userId: string, file: File): Promise<string> {
  if (demoMode) throw new Error('演示模式不上传照片')
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) throw new Error('仅支持 JPEG、PNG、WebP 照片')
  if (file.size > 5 * 1024 * 1024) throw new Error('照片不能超过 5 MB')
  const suffix = ({ 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' } as Record<string, string>)[file.type]
  const path = `${userId}/${crypto.randomUUID()}.${suffix}`
  const { error } = await client().storage.from('meal-photos').upload(path, file, { contentType: file.type, upsert: false })
  if (error) throw error
  return path
}
export async function deleteMealPhoto(userId: string, path: string) {
  if (demoMode) return
  assertOwnPath(userId, path)
  const { error } = await client().storage.from('meal-photos').remove([path])
  if (error) throw error
}
export async function signedMealPhoto(userId: string, path: string): Promise<string> {
  if (demoMode) return ''
  assertOwnPath(userId, path)
  const { data, error } = await client().storage.from('meal-photos').createSignedUrl(path, 60)
  if (error) throw error
  return data.signedUrl
}
