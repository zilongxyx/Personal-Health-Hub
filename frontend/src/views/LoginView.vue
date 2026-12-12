<script setup lang="ts">
import { ref } from 'vue'
import { demoMode, supabase } from '../services/supabase'

const emit = defineEmits<{ demoLogin: [] }>()
const email = ref('')
const password = ref('')
const busy = ref(false)
const errorMessage = ref('')

async function signIn() {
  if (!supabase) return
  busy.value = true
  errorMessage.value = ''
  try {
    const { error } = await supabase.auth.signInWithPassword({ email: email.value, password: password.value })
    if (error) throw error
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登录失败'
  } finally { busy.value = false }
}
</script>

<template>
  <main class="flex min-h-screen items-center justify-center px-5 py-10">
    <div class="w-full max-w-sm rounded-3xl bg-white p-7 shadow-sm sm:p-9">
      <p class="text-sm font-semibold text-teal-700">PERSONAL HEALTH HUB</p>
      <h1 class="mt-3 text-2xl font-bold">欢迎回来</h1>
      <p class="mt-2 text-sm text-slate-500">登录后查看你的健康概览。</p>
      <button v-if="demoMode" type="button" class="mt-8 w-full rounded-xl bg-teal-700 px-4 py-3 font-semibold text-white" @click="emit('demoLogin')">进入演示面板</button>
      <form v-else class="mt-7 space-y-4" @submit.prevent="signIn">
        <label class="block text-sm font-medium">邮箱<input v-model="email" type="email" autocomplete="email" required class="mt-2 w-full rounded-xl border border-slate-300 px-4 py-3" /></label>
        <label class="block text-sm font-medium">密码<input v-model="password" type="password" autocomplete="current-password" required class="mt-2 w-full rounded-xl border border-slate-300 px-4 py-3" /></label>
        <p v-if="errorMessage" role="alert" class="text-sm text-rose-700">{{ errorMessage }}</p>
        <button type="submit" :disabled="busy" class="w-full rounded-xl bg-teal-700 px-4 py-3 font-semibold text-white disabled:opacity-50">{{ busy ? '登录中…' : '登录' }}</button>
      </form>
      <p class="mt-5 text-xs leading-relaxed text-slate-500">仅用于基础框架演示；无凭证时自动启用本地模拟数据。</p>
    </div>
  </main>
</template>
