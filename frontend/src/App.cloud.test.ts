import { mount, flushPromises } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import App from './App.vue'

declare const process: { env: Record<string, string | undefined> }

const live = import.meta.env.MODE === 'integration' && Boolean(process.env.PHH_TEST_A_EMAIL && process.env.PHH_TEST_B_EMAIL)

async function until(check: () => boolean, timeoutMs = 12000) {
  const started = Date.now()
  while (!check()) {
    if (Date.now() - started > timeoutMs) throw new Error('cloud UI state timed out')
    await new Promise((resolve) => setTimeout(resolve, 150))
    await flushPromises()
  }
}

describe.skipIf(!live)('live cloud Vue authentication', () => {
  it('logs in A, reads A data, logs out, and switches to B', async () => {
    const wrapper = mount(App)
    await until(() => wrapper.text().includes('欢迎回来'))
    for (const [label, expected] of [['A', '100'], ['B', '200']] as const) {
      const email = process.env[`PHH_TEST_${label}_EMAIL`]!
      const password = process.env[`PHH_TEST_${label}_PASSWORD`]!
      await wrapper.get('input[type="email"]').setValue(email)
      await wrapper.get('input[type="password"]').setValue(password)
      await wrapper.get('form').trigger('submit')
      await until(() => wrapper.find('section[aria-label="健康概览"]').exists())
      await until(() => wrapper.text().includes(`${expected} 步`))
      expect(wrapper.text()).not.toContain('模拟数据')
      await wrapper.get('button').trigger('click')
      await until(() => wrapper.text().includes('欢迎回来'))
    }
    wrapper.unmount()
  }, 35000)
})
