import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import BatchGenerateModal from './BatchGenerateModal.vue'
import type { WorkflowCaps } from '../composables/useWorkflowCaps'
import type { WorkflowRow } from '../composables/useWorkflows'

const caps: WorkflowCaps = {
  prompt: true,
  negative: true,
  negative_effective: true,
  negative_cfg: 3,
  quality: true,
  orientation: true,
}

function mountModal(overrides: Record<string, unknown> = {}) {
  return mount(BatchGenerateModal, {
    props: {
      open: true,
      selectedCount: 3,
      previewItems: [
        { id: 11, name: '甲' },
        { id: 12, name: '乙' },
      ],
      previewLoading: false,
      previewError: '',
      workflowPath: '/wf/a.json',
      workflows: [{ path: '/wf/a.json', name: '工作流A' } as unknown as WorkflowRow],
      caps,
      quality: '1.0x',
      qualityOptions: [{ value: '1.0x', label: '原生' }],
      orientation: 'portrait',
      aspectRatios: ['2:3'],
      aspectRatio: '2:3',
      defaultRatio: '2:3',
      submitting: false,
      ...overrides,
    },
    global: { stubs: { teleport: true } },
  })
}

describe('BatchGenerateModal 批量出图确认', () => {
  it('展示选中条数与本页条目名，并说明还有未展开的部分', () => {
    const wrapper = mountModal()
    const text = wrapper.text()
    expect(text).toContain('共 3 条')
    expect(text).toContain('甲')
    expect(text).toContain('乙')
    expect(text).toContain('另有 1 条未能读取（可能已删除）。')
  })

  it('点左卡名称时发出跳转事件', async () => {
    const wrapper = mountModal()
    const item = wrapper.findAll('.item').find((c) => c.text() === '乙')!
    await item.trigger('click')
    expect(wrapper.emitted('jump-to-prompt')?.[0]).toEqual([12])
  })

  it('超过一页时按 30 条分页，可翻到下一页', async () => {
    const items = Array.from({ length: 60 }, (_, index) => ({
      id: index + 1,
      name: `P${index + 1}`,
    }))
    const wrapper = mountModal({ previewItems: items, selectedCount: 60 })
    expect(wrapper.findAll('.item')).toHaveLength(30)
    expect(wrapper.find('.grid').classes()).toContain('full')
    expect(wrapper.text()).toContain('1 / 2')

    const next = wrapper.findAll('button').find((b) => b.text() === '›')!
    await next.trigger('click')
    expect(wrapper.findAll('.item')).toHaveLength(30)
    expect(wrapper.text()).toContain('2 / 2')
  })

  it('提交时带上当前工作流与画幅参数', async () => {
    const wrapper = mountModal()
    const btn = wrapper.findAll('button').find((b) => b.text().includes('开始出图'))!
    await btn.trigger('click')

    expect(wrapper.emitted('submit')?.[0]?.[0]).toEqual({
      workflowPath: '/wf/a.json',
      quality: '1.0x',
      orientation: 'portrait',
      aspectRatio: '2:3',
    })
  })

  it('工作流不注入提示词时不允许提交', async () => {
    const wrapper = mountModal({ caps: { ...caps, prompt: false } })
    expect(wrapper.text()).toContain('不能用于批量出图')
    const btn = wrapper.findAll('button').find((b) => b.text().includes('开始出图'))!
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })
})
