import { describe, expect, it } from 'vitest'
import { demoMode, supabase } from './supabase'
import { deleteMeal, listMeals, localDate, localDayRange, mealTotals, saveMeal, validateMeal, type MealPayload } from './meals'

const payload = (request = crypto.randomUUID()): MealPayload => ({
  meal_type: 'lunch', eaten_at: '2026-12-12T04:00:00.000Z', notes: '测试', image_path: null,
  estimated: false, analysis_status: 'confirmed', client_request_id: request,
  items: [
    { food_name: '米饭', estimated_weight_g: 150, calories: 174, protein: 4, carbs: 40, fat: 1, estimated: false, confidence: null },
    { food_name: '豆腐', estimated_weight_g: 100, calories: 83, protein: 8, carbs: 2, fat: 5, estimated: true, confidence: 0.8 },
  ],
})

describe('meals demo and validation', () => {
  it('runs offline and computes multi-food totals', async () => {
    expect(demoMode).toBe(true)
    expect(supabase).toBeNull()
    const userId = crypto.randomUUID()
    const meal = await saveMeal(userId, payload())
    expect(mealTotals(meal.items)).toEqual({ total_calories: 257, total_protein: 12, total_carbs: 42, total_fat: 6 })
    expect(meal.items[1].estimated).toBe(true)
    expect(await listMeals(userId, '2026-12-12T00:00:00Z', '2026-12-13T00:00:00Z')).toHaveLength(1)
    expect(await listMeals(crypto.randomUUID(), '2026-12-12T00:00:00Z', '2026-12-13T00:00:00Z')).toHaveLength(0)
    await deleteMeal(userId, meal)
    expect(await listMeals(userId, '2026-12-12T00:00:00Z', '2026-12-13T00:00:00Z')).toEqual([])
  })
  it('deduplicates create requests and atomically replaces all items in demo', async () => {
    const userId = crypto.randomUUID()
    const input = payload()
    const original = await saveMeal(userId, input)
    expect((await saveMeal(userId, input)).id).toBe(original.id)
    const updated = await saveMeal(userId, { ...input, items: [input.items[0]] }, original.id)
    expect(updated.items).toHaveLength(1)
    expect(updated.total_calories).toBe(174)
    await expect(saveMeal(userId, input)).rejects.toThrow('请求标识与已有记录冲突')
  })
  it('rejects invalid nutrition and cross-account image paths', () => {
    const input = payload()
    expect(() => validateMeal({ ...input, image_path: 'other/photo.jpg' }, 'owner')).toThrow('照片路径')
    const owner = crypto.randomUUID()
    expect(() => validateMeal({ ...input, image_path: `${owner}/../escape.jpg` }, owner)).toThrow('照片路径')
    expect(() => validateMeal({ ...input, image_path: `${owner}/nested/${crypto.randomUUID()}.jpg` }, owner)).toThrow('照片路径')
    expect(() => validateMeal({ ...input, items: [{ ...input.items[0], fat: -1 }] }, 'owner')).toThrow('非负')
    expect(() => validateMeal({ ...input, items: [] }, 'owner')).toThrow('1–50')
  })
  it('uses half-open local-day intervals and rejects invalid dates', () => {
    const range = localDayRange('2026-12-12')
    expect(new Date(range.end).getTime() - new Date(range.start).getTime()).toBe(86400000)
    expect(localDate(new Date(range.start))).toBe('2026-12-12')
    expect(() => localDayRange('2026-02-30')).toThrow('日期无效')
  })
})
