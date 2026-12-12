import { describe, expect, it, vi, beforeEach } from 'vitest'
import type { MealPayload } from './meals'

const mock = vi.hoisted(() => ({ rpc: vi.fn(), select: vi.fn(), remove: vi.fn(), signed: vi.fn(), upload: vi.fn() }))
vi.mock('./supabase', () => ({ demoMode: false, supabase: {
  rpc: mock.rpc,
  from: () => ({ select: mock.select }),
  storage: { from: () => ({ remove: mock.remove, createSignedUrl: mock.signed, upload: mock.upload }) },
} }))
import { deleteMeal, listMeals, saveMeal, signedMealPhoto, uploadMealPhoto, type MealRecord } from './meals'
const userId = '22f5a416-9ffc-43f5-84b1-fbf7d0007701'
const payload: MealPayload = { meal_type: 'snack', eaten_at: '2026-12-12T12:00:00Z', notes: null, image_path: null, estimated: false, analysis_status: 'confirmed', client_request_id: 'request-1', items: [{ food_name: '苹果', estimated_weight_g: 100, calories: 52, protein: 0, carbs: 14, fat: 0, estimated: false, confidence: null }] }
const query = (data: unknown) => {
  const result = Promise.resolve({ data, error: null })
  const chain = { eq: vi.fn(), gte: vi.fn(), lt: vi.fn(), order: vi.fn(), single: vi.fn(() => result), then: result.then.bind(result) }
  chain.eq.mockReturnValue(chain); chain.gte.mockReturnValue(chain); chain.lt.mockReturnValue(chain); chain.order.mockReturnValue(chain)
  mock.select.mockReturnValue(chain)
  return chain
}
describe('authenticated meal RPC and private photo contract', () => {
  const storage = new Map<string, string>()
  beforeEach(() => { vi.clearAllMocks(); storage.clear(); vi.stubGlobal('localStorage', { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value) }) })
  it('lists only owner rows inside half-open time bounds', async () => {
    const chain = query([])
    await listMeals(userId, '2026-12-12T00:00:00Z', '2026-12-13T00:00:00Z')
    expect(chain.eq).toHaveBeenCalledWith('user_id', userId)
    expect(chain.gte).toHaveBeenCalledWith('eaten_at', '2026-12-12T00:00:00Z')
    expect(chain.lt).toHaveBeenCalledWith('eaten_at', '2026-12-13T00:00:00Z')
  })
  it('uses create/update RPC with JWT-bound payload, never direct table writes', async () => {
    mock.rpc.mockResolvedValue({ data: { id: 'meal-1' }, error: null }); query({ ...payload, id: 'meal-1', user_id: userId, items: [], total_calories: 52 })
    await saveMeal(userId, payload)
    expect(mock.rpc).toHaveBeenCalledWith('create_meal', { p_payload: payload })
    await saveMeal(userId, payload, 'meal-1')
    expect(mock.rpc).toHaveBeenCalledWith('update_meal', { p_meal_id: 'meal-1', p_payload: payload })
  })
  it('deletes DB first and records cleanup failure without claiming the meal remains', async () => {
    mock.rpc.mockResolvedValue({ data: true, error: null })
    mock.remove.mockResolvedValue({ error: { message: 'storage unavailable' } })
    const meal = { ...payload, id: 'meal-1', user_id: userId, image_path: `${userId}/00000000-0000-4000-8000-000000000002.jpg` } as MealRecord
    await expect(deleteMeal(userId, meal)).rejects.toThrow('记录已删除，照片清理待处理')
    expect(mock.rpc).toHaveBeenCalledWith('delete_meal', { p_meal_id: 'meal-1' })
    expect(JSON.parse(localStorage.getItem(`meal-photo-cleanup:${userId}`)!)).toEqual([meal.image_path])
  })
  it('issues one-minute private signed URL and rejects foreign path', async () => {
    mock.signed.mockResolvedValue({ data: { signedUrl: 'https://example.test/signed' }, error: null })
    expect(await signedMealPhoto(userId, `${userId}/00000000-0000-4000-8000-000000000003.webp`)).toContain('signed')
    expect(mock.signed).toHaveBeenCalledWith(`${userId}/00000000-0000-4000-8000-000000000003.webp`, 60)
    await expect(signedMealPhoto(userId, 'other/photo.webp')).rejects.toThrow('无权')
    await expect(uploadMealPhoto(userId, new File(['x'], 'photo.gif', { type: 'image/gif' }))).rejects.toThrow('仅支持')
  })
})
