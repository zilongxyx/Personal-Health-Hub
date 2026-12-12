<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { Subscription } from '@supabase/supabase-js'
import { demoMode, supabase } from './services/supabase'
import DashboardView from './views/DashboardView.vue'
import LoginView from './views/LoginView.vue'

const loading = ref(!demoMode)
const userId = ref<string | null>(null)
const displayName = ref('')
let subscription: Subscription | undefined

onMounted(async () => {
  if (!supabase) return
  const { data: { subscription: authSubscription } } = supabase.auth.onAuthStateChange((_event, session) => {
    userId.value = session?.user.id ?? null
    displayName.value = session?.user.email ?? '用户'
    loading.value = false
  })
  subscription = authSubscription
  const { data, error } = await supabase.auth.getSession()
  if (error) console.error('会话检查失败', error)
  userId.value = data.session?.user.id ?? null
  displayName.value = data.session?.user.email ?? '用户'
  loading.value = false
})
onUnmounted(() => subscription?.unsubscribe())

function enterDemo() { userId.value = 'demo-user'; displayName.value = '演示用户' }
async function signOut() {
  if (demoMode) { userId.value = null; return }
  const { error } = await supabase!.auth.signOut()
  if (error) console.error('退出失败', error)
}
</script>

<template>
  <div v-if="loading" role="status" class="grid min-h-screen place-items-center text-slate-500">正在检查登录状态…</div>
  <DashboardView v-else-if="userId" :user-id="userId" :display-name="displayName" :is-demo="demoMode" @sign-out="signOut" />
  <LoginView v-else @demo-login="enterDemo" />
</template>
