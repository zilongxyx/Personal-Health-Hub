import { mount, flushPromises } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import App from './App.vue'

describe('authentication gate and dashboard', () => {
  it('shows login first, enters demo dashboard, and signs out', async () => {
    const wrapper = mount(App)
    expect(wrapper.text()).toContain('欢迎回来')
    expect(wrapper.find('section[aria-label="健康概览"]').exists()).toBe(false)
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('健康概览')
    expect(wrapper.text()).toContain('模拟数据')
    expect(wrapper.text()).toContain('6840')
    await wrapper.get('button').trigger('click')
    expect(wrapper.text()).toContain('欢迎回来')
    expect(wrapper.find('section[aria-label="健康概览"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
