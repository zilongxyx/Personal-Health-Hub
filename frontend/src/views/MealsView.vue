<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import MuseConsentPanel from '../components/MuseConsentPanel.vue'
import { deleteMeal, deleteMealPhoto, getMeal, listMeals, localDate, localDayRange, mealLabels, mealTotals, mealTypes, rememberPhotoCleanup, retryPhotoCleanup, saveMeal, signedMealPhoto, uploadMealPhoto, type MealItemInput, type MealPayload, type MealRecord, type MealType } from '../services/meals'

const props = defineProps<{ userId: string; isDemo: boolean }>()
const date = ref(localDate(new Date()))
const selectedType = ref<MealType | 'all'>('all')
const records = ref<MealRecord[]>([])
const trend = ref<{ date: string; calories: number }[]>([])
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const notice = ref('')
const active = ref<MealRecord | null>(null)
const photoUrl = ref('')
const editingId = ref<string | null>(null)
const photoFile = ref<File | null>(null)
const removePhoto = ref(false)
const form = ref<MealPayload>(blankMeal())
let requestVersion = 0
function blankItem(): MealItemInput { return { food_name: '', estimated_weight_g: null, calories: 0, protein: 0, carbs: 0, fat: 0, estimated: false, confidence: null } }
function blankMeal(): MealPayload {
  return { meal_type: 'breakfast', eaten_at: new Date().toISOString(), notes: null, image_path: null, estimated: false, analysis_status: 'confirmed', client_request_id: crypto.randomUUID(), items: [blankItem()] }
}
function localTime(iso: string) {
  const d = new Date(iso)
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(d)
  const value = (type: string) => parts.find(part => part.type === type)?.value ?? '00'
  return `${localDate(d)}T${value('hour')}:${value('minute')}`
}
const eatenLocal = ref(localTime(form.value.eaten_at))
const filtered = computed(() => records.value.filter(m => selectedType.value === 'all' || m.meal_type === selectedType.value))
const dayTotals = computed(() => ({ total_calories: records.value.reduce((v, m) => v + Number(m.total_calories), 0), total_protein: records.value.reduce((v, m) => v + Number(m.total_protein), 0), total_carbs: records.value.reduce((v, m) => v + Number(m.total_carbs), 0), total_fat: records.value.reduce((v, m) => v + Number(m.total_fat), 0) }))
const draftTotals = computed(() => mealTotals(form.value.items))
const number = (n: number) => Number(n).toFixed(1).replace(/\.0$/, '')
async function refresh() {
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const { start, end } = localDayRange(date.value)
    const first = new Date(start)
    first.setUTCDate(first.getUTCDate() - 6)
    const all = await listMeals(props.userId, first.toISOString(), end)
    if (version !== requestVersion) return
    records.value = all.filter(m => m.eaten_at >= start && m.eaten_at < end)
    trend.value = Array.from({ length: 7 }, (_, index) => {
      const d = new Date(first)
      d.setUTCDate(d.getUTCDate() + index)
      const range = localDayRange(localDate(d))
      return { date: localDate(d), calories: all.filter(m => m.eaten_at >= range.start && m.eaten_at < range.end).reduce((sum, m) => sum + Number(m.total_calories), 0) }
    })
  } catch (cause) { if (version === requestVersion) error.value = message(cause) }
  finally { if (version === requestVersion) loading.value = false }
}
watch([date, () => props.userId], refresh)
onMounted(async () => {
  await refresh()
  if (!props.isDemo) {
    try { const count = await retryPhotoCleanup(props.userId); if (count) notice.value = `${count} 张照片清理待处理，请稍后刷新重试。` }
    catch (cause) { notice.value = `历史照片清理失败：${message(cause)}` }
  }
})
function message(cause: unknown) { return cause instanceof Error ? cause.message : '操作失败，请稍后重试' }
function startNew(type: MealType = 'breakfast') {
  editingId.value = null
  form.value = blankMeal()
  form.value.meal_type = type
  eatenLocal.value = `${date.value}T${localTime(new Date().toISOString()).slice(11)}`
  photoFile.value = null
  removePhoto.value = false
  error.value = ''
}
function startEdit(meal: MealRecord) {
  editingId.value = meal.id
  form.value = { meal_type: meal.meal_type, eaten_at: meal.eaten_at, notes: meal.notes, image_path: meal.image_path, estimated: meal.estimated, analysis_status: meal.analysis_status, client_request_id: meal.client_request_id ?? crypto.randomUUID(), items: meal.items.map(i => ({ food_name: i.food_name, estimated_weight_g: i.estimated_weight_g, calories: i.calories, protein: i.protein, carbs: i.carbs, fat: i.fat, estimated: i.estimated, confidence: i.confidence })) }
  eatenLocal.value = localTime(meal.eaten_at)
  photoFile.value = null
  removePhoto.value = false
  error.value = ''
}
async function showDetail(meal: MealRecord) {
  error.value = ''
  try {
    active.value = await getMeal(props.userId, meal.id)
    photoUrl.value = active.value.image_path ? await signedMealPhoto(props.userId, active.value.image_path) : ''
  } catch (cause) { error.value = `详情读取失败：${message(cause)}` }
}
function choosePhoto(event: Event) { photoFile.value = (event.target as HTMLInputElement).files?.[0] ?? null }
async function submit() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  notice.value = ''
  let uploaded: string | null = null
  let writeAttempted = false
  try {
    const original = editingId.value ? records.value.find(m => m.id === editingId.value) : undefined
    const payload: MealPayload = { ...form.value, eaten_at: new Date(`${eatenLocal.value}:00+08:00`).toISOString(), image_path: removePhoto.value ? null : form.value.image_path, items: form.value.items.map(item => ({ ...item, food_name: item.food_name.trim(), estimated_weight_g: item.estimated_weight_g === null || item.estimated_weight_g === ('' as unknown as number) ? null : Number(item.estimated_weight_g), calories: Number(item.calories), protein: Number(item.protein), carbs: Number(item.carbs), fat: Number(item.fat), confidence: item.confidence === null || item.confidence === ('' as unknown as number) ? null : Number(item.confidence) })) }
    if (photoFile.value && !props.isDemo) { uploaded = await uploadMealPhoto(props.userId, photoFile.value); payload.image_path = uploaded }
    writeAttempted = true
    const saved = await saveMeal(props.userId, payload, editingId.value ?? undefined)
    uploaded = null
    editingId.value = null
    form.value = blankMeal()
    photoFile.value = null
    removePhoto.value = false
    date.value = localDate(new Date(saved.eaten_at))
    await refresh()
    notice.value = '餐食保存成功'
    if (original?.image_path && original.image_path !== saved.image_path) {
      try { await deleteMealPhoto(props.userId, original.image_path) }
      catch (cause) { rememberPhotoCleanup(props.userId, original.image_path); notice.value = `餐食已保存，旧照片清理待处理（已记录路径）：${message(cause)}` }
    }
  } catch (cause) {
    error.value = message(cause)
    if (uploaded && writeAttempted) {
      // A network failure after commit is ambiguous: never delete an image that a committed row may reference.
      form.value.image_path = uploaded
      photoFile.value = null
      error.value += '；保存结果可能已提交，照片已保留，请刷新核对后再重试同一请求'
    } else if (uploaded) {
      try { await deleteMealPhoto(props.userId, uploaded) }
      catch (cleanupError) { rememberPhotoCleanup(props.userId, uploaded); error.value += `；照片清理待处理：${message(cleanupError)}` }
    }
  } finally { saving.value = false }
}
async function remove(meal: MealRecord) {
  if (!window.confirm(`确定删除${mealLabels[meal.meal_type]}及其全部食物？`)) return
  error.value = ''
  try { await deleteMeal(props.userId, meal); notice.value = '餐食已删除'; active.value = null }
  catch (cause) { error.value = message(cause) }
  finally { await refresh() }
}
</script>

<template>
  <section aria-label="饮食记录" class="mt-8 space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3"><div><h2 class="text-2xl font-bold">饮食记录</h2><p class="text-sm text-slate-500">记录每餐食物、重量与营养 · 数据仅供参考</p></div><button type="button" class="rounded-xl bg-teal-700 px-4 py-2 text-white" @click="startNew()">＋ 新增餐食</button></div>
    <p v-if="error" role="alert" class="rounded-xl bg-rose-50 p-3 text-rose-800">{{ error }}</p>
    <p v-if="notice" role="status" class="rounded-xl bg-teal-50 p-3 text-teal-800">{{ notice }}</p>
    <div class="flex flex-wrap items-end gap-3"><label class="text-sm font-medium">日期 <input v-model="date" type="date" class="mt-1 block rounded-lg border p-2" /></label><label class="text-sm font-medium">餐次 <select v-model="selectedType" class="mt-1 block rounded-lg border p-2"><option value="all">全部餐次</option><option v-for="type in mealTypes" :key="type" :value="type">{{ mealLabels[type] }}</option></select></label></div>
    <div v-if="loading" role="status">正在加载餐食…</div>
    <div class="grid grid-cols-2 gap-3 sm:grid-cols-4"><article v-for="metric in [{ label: '热量', value: dayTotals.total_calories, unit: 'kcal' }, { label: '蛋白质', value: dayTotals.total_protein, unit: 'g' }, { label: '碳水', value: dayTotals.total_carbs, unit: 'g' }, { label: '脂肪', value: dayTotals.total_fat, unit: 'g' }]" :key="metric.label" class="rounded-xl bg-white p-4 shadow-sm"><p class="text-sm text-slate-500">{{ metric.label }}</p><p class="text-xl font-bold text-teal-700">{{ number(metric.value) }} <small>{{ metric.unit }}</small></p></article></div>
    <div class="rounded-xl bg-white p-4 shadow-sm"><h3 class="font-semibold">近 7 日热量趋势</h3><div class="mt-3 flex h-32 items-end justify-between gap-2" role="img" :aria-label="'近七日热量：' + trend.map(t => t.date + ' ' + number(t.calories) + '千卡').join('；')"><div v-for="day in trend" :key="day.date" class="flex min-w-0 flex-1 flex-col items-center gap-1 text-xs"><span>{{ number(day.calories) }}</span><div class="w-full rounded-t bg-teal-500" :style="{ height: `${Math.max(3, day.calories / Math.max(1, ...trend.map(t => t.calories)) * 70)}px` }"></div><span>{{ day.date.slice(5) }}</span></div></div></div>
    <div v-for="type in mealTypes" :key="type" class="rounded-xl bg-white p-4 shadow-sm"><div class="flex items-center justify-between"><h3 class="font-semibold">{{ mealLabels[type] }}</h3><button type="button" class="text-sm text-teal-700" @click="startNew(type)">＋ 添加</button></div><div v-if="!filtered.some(m => m.meal_type === type)" class="mt-2 text-sm text-slate-500">暂无记录</div><div v-for="meal in filtered.filter(m => m.meal_type === type)" :key="meal.id" class="mt-3 border-t pt-3"><div class="flex flex-wrap items-center justify-between gap-2"><button type="button" class="text-left font-medium text-teal-800 underline" @click="showDetail(meal)">{{ new Date(meal.eaten_at).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit' }) }} · {{ meal.items.map(i => i.food_name).join('、') }}</button><span>{{ number(meal.total_calories) }} kcal</span></div><p class="text-xs text-slate-500">蛋白 {{ number(meal.total_protein) }}g · 碳水 {{ number(meal.total_carbs) }}g · 脂肪 {{ number(meal.total_fat) }}g</p><div class="mt-1 flex gap-3 text-sm"><button type="button" class="text-teal-700" @click="startEdit(meal)">编辑整餐</button><button type="button" class="text-rose-700" @click="remove(meal)">删除</button></div></div></div>
    <section v-if="active" aria-label="食物详情" class="rounded-xl bg-white p-5 shadow-sm"><div class="flex justify-between"><h3 class="font-semibold">餐食详情 · {{ mealLabels[active.meal_type] }}</h3><button type="button" @click="active = null">关闭</button></div><p class="text-sm text-slate-500">{{ new Date(active.eaten_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }} · {{ active.analysis_status }} <span v-if="active.estimated">· 估算数据</span></p><img v-if="photoUrl" :src="photoUrl" alt="餐食照片" class="mt-3 max-h-52 rounded-lg object-cover" /><p v-if="active.notes">备注：{{ active.notes }}</p><div v-for="item in active.items" :key="item.id" class="mt-2 border-t pt-2 text-sm">{{ item.food_name }} · {{ item.estimated_weight_g ?? '—' }}g · {{ number(item.calories) }} kcal · 蛋白 {{ number(item.protein) }}g / 碳水 {{ number(item.carbs) }}g / 脂肪 {{ number(item.fat) }}g <span v-if="item.estimated">（估算）</span></div><MuseConsentPanel :key="active.id" :meal-id="active.id" :meal-label="mealLabels[active.meal_type]" :has-photo="!!active.image_path" :is-demo="isDemo" /></section>
    <form v-if="form && (editingId !== null || form.items.length)" aria-label="餐食编辑" class="rounded-xl bg-white p-5 shadow-sm" @submit.prevent="submit"><h3 class="font-semibold">{{ editingId ? '编辑整餐' : '新增餐食' }}</h3><div class="mt-3 grid gap-3 sm:grid-cols-2"><label>餐次 <select v-model="form.meal_type" class="block w-full rounded border p-2"><option v-for="type in mealTypes" :key="type" :value="type">{{ mealLabels[type] }}</option></select></label><label>用餐时间 <input v-model="eatenLocal" type="datetime-local" required class="block w-full rounded border p-2" /></label><label>备注 <input v-model="form.notes" type="text" class="block w-full rounded border p-2" /></label><label>照片（JPEG / PNG / WebP，最多 5 MB） <input type="file" accept="image/jpeg,image/png,image/webp" class="block w-full text-sm" :disabled="isDemo" @change="choosePhoto" /></label></div><label v-if="form.image_path" class="mt-2 block text-sm"><input v-model="removePhoto" type="checkbox" /> 删除已有照片</label><label class="mt-2 block text-sm"><input v-model="form.estimated" type="checkbox" /> 整餐营养为估算</label><label class="mt-2 block text-sm">分析状态 <select v-model="form.analysis_status" class="ml-2 rounded border p-1"><option value="confirmed">已确认</option><option value="pending">待确认</option><option value="rejected">已拒绝</option></select></label>
      <div v-for="(item, index) in form.items" :key="index" class="mt-4 rounded-lg border p-3"><div class="flex justify-between"><strong>食物 {{ index + 1 }}</strong><button type="button" class="text-rose-700" :disabled="form.items.length <= 1" @click="form.items.splice(index, 1)">移除</button></div><div class="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3"><label>名称<input v-model="item.food_name" required maxlength="200" class="block w-full rounded border p-2" /></label><label>重量 g<input v-model.number="item.estimated_weight_g" type="number" min="0" step="any" class="block w-full rounded border p-2" /></label><label>热量 kcal<input v-model.number="item.calories" type="number" min="0" step="any" required class="block w-full rounded border p-2" /></label><label>蛋白 g<input v-model.number="item.protein" type="number" min="0" step="any" required class="block w-full rounded border p-2" /></label><label>碳水 g<input v-model.number="item.carbs" type="number" min="0" step="any" required class="block w-full rounded border p-2" /></label><label>脂肪 g<input v-model.number="item.fat" type="number" min="0" step="any" required class="block w-full rounded border p-2" /></label><label>可信度 0–1<input v-model.number="item.confidence" type="number" min="0" max="1" step="0.01" class="block w-full rounded border p-2" /></label></div><label class="text-sm"><input v-model="item.estimated" type="checkbox" /> 估算食物</label></div>
      <button type="button" class="mt-3 text-teal-700" @click="form.items.push(blankItem())">＋ 添加食物</button><p class="mt-3 text-sm">合计：{{ number(draftTotals.total_calories) }} kcal · 蛋白 {{ number(draftTotals.total_protein) }}g · 碳水 {{ number(draftTotals.total_carbs) }}g · 脂肪 {{ number(draftTotals.total_fat) }}g</p><button type="submit" :disabled="saving" class="mt-3 rounded-xl bg-teal-700 px-5 py-2 text-white disabled:opacity-50">{{ saving ? '保存中…' : '保存餐食' }}</button><button v-if="editingId" type="button" class="ml-3" @click="startNew()">取消编辑</button></form>
  </section>
</template>
