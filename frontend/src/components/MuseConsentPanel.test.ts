// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import MuseConsentPanel from './MuseConsentPanel.vue'

const mock = vi.hoisted(() => ({ available: vi.fn(), grant: vi.fn(), status: vi.fn(), revoke: vi.fn() }))
vi.mock('../services/museAnalysis', () => ({ museProxyAvailable: mock.available, grantMuseMealAnalysis: mock.grant, getMuseMealAnalysis: mock.status, revokeMuseMealAnalysis: mock.revoke }))
const mealId = '22f5a416-9ffc-43f5-84b1-fbf7d0007701'
beforeEach(() => { mock.available.mockReturnValue(true); mock.grant.mockResolvedValue({ job_id: 'task-1', status: 'issued' }); mock.status.mockResolvedValue({ job_id: 'task-1', status: 'result_ready', candidate: { foods: [{ food_name: '<img src=x onerror=alert(1)>', calories: 63 }] } }); mock.revoke.mockResolvedValue({ job_id: 'task-1', status: 'revoked' }) })
afterEach(() => vi.clearAllMocks())

describe('Muse per-meal consent panel', () => {
  it('clearly shows undeployed/demo and never calls proxy', async () => {
    mock.available.mockReturnValue(false)
    const wrapper = mount(MuseConsentPanel, { props: { mealId, isDemo: false } })
    expect(wrapper.text()).toContain('需先为此餐上传私有照片')
    expect(wrapper.findAll('button')).toHaveLength(0)
    await wrapper.setProps({ isDemo: true })
    expect(mock.grant).not.toHaveBeenCalled()
  })
  it('grants only on explicit click, polls candidate as text and revokes without writing a meal', async () => {
    const wrapper = mount(MuseConsentPanel, { props: { mealId, isDemo: false, mealLabel: '午餐', hasPhoto: true } })
    expect(mock.grant).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('及照片')
    expect(wrapper.text()).toContain('第三方模型')
    await wrapper.get('button').trigger('click'); await flushPromises()
    expect(mock.grant).toHaveBeenCalledWith(mealId)
    expect(wrapper.text()).toContain('已授权，待领取')
    await wrapper.get('button').trigger('click'); await flushPromises()
    expect(mock.status).toHaveBeenCalledWith('task-1')
    expect(wrapper.text()).toContain('待确认候选')
    expect(wrapper.text()).toContain('<img src=x onerror=alert(1)>')
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.text()).toContain('不会执行写入或确认')
    expect(wrapper.findAll('button').some(button => button.text().includes('撤销'))).toBe(false)
    expect(mock.revoke).not.toHaveBeenCalled()
  })
  it('revokes an issued authorization before device claim', async () => {
    const wrapper = mount(MuseConsentPanel, { props: { mealId, isDemo: false, hasPhoto: true } })
    await wrapper.get('button').trigger('click'); await flushPromises()
    const revoke = wrapper.findAll('button').find(button => button.text().includes('撤销'))!
    await revoke.trigger('click'); await flushPromises()
    expect(mock.revoke).toHaveBeenCalledWith('task-1')
    expect(wrapper.text()).toContain('已撤销')
  })
  it('discards an old meal’s in-flight grant when detail switches', async () => {
    let resolve!: (value: unknown) => void
    mock.grant.mockReturnValueOnce(new Promise(value => { resolve = value }))
    const wrapper = mount(MuseConsentPanel, { props: { mealId, isDemo: false, hasPhoto: true } })
    await wrapper.get('button').trigger('click')
    await wrapper.setProps({ mealId: 'a8e166a1-594d-4102-8ce5-b3a3fdb08be1' })
    resolve({ job_id: 'old-task', status: 'issued' }); await flushPromises()
    expect(wrapper.text()).not.toContain('old-task')
    expect(wrapper.text()).toContain('明确授权分析此餐一次')
  })
})
