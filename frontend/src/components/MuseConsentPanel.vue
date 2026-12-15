<script setup lang="ts">
import { ref, watch } from 'vue'
import { getMuseMealAnalysis, grantMuseMealAnalysis, museProxyAvailable, revokeMuseMealAnalysis, type MuseJob } from '../services/museAnalysis'

/** Mount only for a meal already fetched for the authenticated user. No candidate is written here. */
const props = defineProps<{ mealId: string; isDemo: boolean; mealLabel?: string; hasPhoto?: boolean }>()
const job = ref<MuseJob | null>(null)
const busy = ref(false)
const error = ref('')
let version = 0
watch(() => props.mealId, () => { version++; job.value = null; busy.value = false; error.value = '' })
const enabled = () => !props.isDemo && !!props.hasPhoto && museProxyAvailable()
const canRevoke = () => job.value && ['issued', 'claimed'].includes(job.value.status)
async function perform(action: 'grant' | 'refresh' | 'revoke') {
  if (busy.value || !enabled() || (action !== 'grant' && !job.value)) return
  const current = ++version
  const mealId = props.mealId
  const jobId = job.value?.job_id
  busy.value = true
  error.value = ''
  try {
    const result = action === 'grant' ? await grantMuseMealAnalysis(mealId)
      : action === 'revoke' ? await revokeMuseMealAnalysis(jobId!) : await getMuseMealAnalysis(jobId!)
    if (current === version && mealId === props.mealId) job.value = result
  } catch (cause) {
    if (current === version) error.value = cause instanceof Error ? cause.message : '代理暂不可用，请稍后核对状态'
  } finally { if (current === version) busy.value = false }
}
</script>

<template>
  <section aria-label="Muse 餐食分析独立授权" class="mt-4 rounded-lg border border-teal-200 p-4 text-sm">
    <h4 class="font-semibold">Muse 分析 · 独立授权</h4>
    <p class="mt-1">仅针对当前已有餐食{{ mealLabel ? `（${mealLabel}）` : '' }}，授权 Muse 设备分析一次。未来启用实际分析时，代理将按此餐读取必要的餐食信息及照片，并可能发送至第三方模型；目前未接入模型或照片传输，授权短时有效，默认约 2 分钟，具体以代理返回为准。不会授权 Muse 查看其他餐食或修改正式餐食。</p>
    <p class="mt-1">分析结果仅作为待确认候选；本页面不自动保存、确认或覆盖原餐食。撤销会阻止代理后续读取或提交，但无法追回已发送给设备/模型的数据。</p>
    <p v-if="!hasPhoto" role="status" class="mt-2 text-amber-800">本轮照片分析需先为此餐上传私有照片；无照片时不可授权。</p>
    <p v-else-if="!enabled()" role="status" class="mt-2 text-amber-800">Muse 独立 HTTPS 授权代理未部署或未配置；演示模式不可联网授权。</p>
    <template v-else>
      <button v-if="!job || ['revoked', 'expired', 'failed'].includes(job.status)" type="button" :disabled="busy" class="mt-3 rounded bg-teal-700 px-3 py-1 text-white disabled:opacity-50" @click="perform('grant')">明确授权分析此餐一次</button>
      <div v-if="job" class="mt-3 space-y-2">
        <p role="status">任务状态：{{ ({ issued: '已授权，待领取', claimed: '分析中', result_ready: '候选待确认', revoked: '已撤销', expired: '已过期', failed: '失败', user_confirmed: '已由代理标记确认', user_rejected: '已由代理标记拒绝' } as Record<string, string>)[job.status] }}；任务编号：{{ job.job_id }}<span v-if="job.expires_at">；到期：{{ job.expires_at }}</span></p>
        <div class="flex gap-3"><button type="button" :disabled="busy" class="text-teal-700 underline disabled:opacity-50" @click="perform('refresh')">查询任务状态</button><button v-if="canRevoke()" type="button" :disabled="busy" class="text-rose-700 underline disabled:opacity-50" @click="perform('revoke')">撤销此授权</button></div>
        <div v-if="job.status === 'result_ready'" aria-label="Muse 待确认候选" class="rounded bg-amber-50 p-3">
          <strong>待确认候选（仅供核对，未写入正式餐食）</strong>
          <p v-if="!job.candidate?.foods.length">代理尚未提供可显示的结构化候选，请核对任务状态。</p>
          <ul v-else class="list-inside list-disc"><li v-for="(item, index) in job.candidate.foods" :key="index">{{ item.food_name }} · {{ item.estimated_weight_g ?? '—' }} g · {{ item.calories ?? '—' }} kcal · 蛋白 {{ item.protein ?? '—' }} g / 碳水 {{ item.carbs ?? '—' }} g / 脂肪 {{ item.fat ?? '—' }} g <span v-if="item.confidence !== null && item.confidence !== undefined">· 可信度 {{ item.confidence }}</span></li></ul>
          <p v-if="job.candidate?.summary">候选说明：{{ job.candidate.summary }}</p>
          <p>如需采用，请在原餐食编辑区手动核对并输入；这里不会执行写入或确认。</p>
        </div>
      </div>
      <p v-if="error" role="alert" class="mt-2 text-rose-700">{{ error }}</p>
    </template>
  </section>
</template>
