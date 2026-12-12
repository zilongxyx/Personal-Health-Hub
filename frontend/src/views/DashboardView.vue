<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getHealthSummary, type HealthSummary } from '../services/health'
import MealsView from './MealsView.vue'

const props = defineProps<{ userId: string; displayName: string; isDemo: boolean }>()
const emit = defineEmits<{ signOut: [] }>()
const summary = ref<HealthSummary | null>(null)
const loading = ref(true)
const errorMessage = ref('')
function formatShanghaiDate(value: string): string {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

onMounted(async () => {
  try { summary.value = await getHealthSummary(props.userId) }
  catch (error) { errorMessage.value = error instanceof Error ? error.message : '读取失败' }
  finally { loading.value = false }
})
</script>

<template>
  <main class="mx-auto min-h-screen max-w-3xl px-5 py-8 sm:px-8">
    <header class="flex items-center justify-between gap-4">
      <div><p class="text-sm font-semibold text-teal-700">PERSONAL HEALTH HUB</p><h1 class="mt-2 text-2xl font-bold sm:text-3xl">你好，{{ displayName }}</h1></div>
      <button type="button" class="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-medium shadow-sm" @click="emit('signOut')">退出</button>
    </header>
    <p v-if="isDemo" role="status" class="mt-6 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900">演示模式 · 以下数值仅为模拟数据，不构成医疗建议。</p>
    <section aria-label="健康概览" class="mt-7">
      <h2 class="text-lg font-semibold">健康概览</h2>
      <p v-if="loading" role="status" class="mt-4 text-slate-500">正在读取概览…</p>
      <p v-else-if="errorMessage" role="alert" class="mt-4 rounded-xl bg-rose-50 p-4 text-rose-800">{{ errorMessage }}</p>
      <p v-else-if="!summary" class="mt-4 rounded-xl bg-white p-5 text-slate-500">暂无健康记录。</p>
      <template v-else>
        <p class="mt-2 text-sm text-slate-500">最近记录（上海时间）：{{ formatShanghaiDate(summary.recordedAt) }}</p>
        <div class="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <article class="rounded-2xl bg-white p-5 shadow-sm"><h3 class="text-sm text-slate-500">心率</h3><p class="mt-3 text-3xl font-bold text-teal-700">{{ summary.heartRate ?? '—' }} <span class="text-sm font-normal">次/分</span></p></article>
          <article class="rounded-2xl bg-white p-5 shadow-sm"><h3 class="text-sm text-slate-500">睡眠</h3><p class="mt-3 text-3xl font-bold text-teal-700">{{ summary.sleepHours ?? '—' }} <span class="text-sm font-normal">小时</span></p></article>
          <article class="rounded-2xl bg-white p-5 shadow-sm"><h3 class="text-sm text-slate-500">步数</h3><p class="mt-3 text-3xl font-bold text-teal-700">{{ summary.steps ?? '—' }} <span class="text-sm font-normal">步</span></p></article>
        </div>
      </template>
    </section>
    <MealsView :user-id="userId" :is-demo="isDemo" />
  </main>
</template>
