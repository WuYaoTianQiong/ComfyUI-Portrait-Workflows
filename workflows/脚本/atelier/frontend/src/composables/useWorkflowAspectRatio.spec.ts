import { defineComponent, h, nextTick, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import { useWorkflowAspectRatio } from './useWorkflowAspectRatio'

function stubStorage() {
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  })
  return store
}

describe('useWorkflowAspectRatio 比例按工作流记忆', () => {
  beforeEach(() => {
    stubStorage()
  })

  it('首次为空，交给工作流默认比例兜底', () => {
    const path = ref('/wf/ratio-a.json')
    expect(useWorkflowAspectRatio(path).value).toBe('')
  })

  it('两个工作流各存各的，切换后互不影响', async () => {
    const store = stubStorage()
    const path = ref('/wf/ratio-b.json')
    const ratio = useWorkflowAspectRatio(path)

    ratio.value = '9:16'
    await nextTick()
    path.value = '/wf/ratio-c.json'
    expect(ratio.value).toBe('')

    ratio.value = '1:1'
    await nextTick()
    expect(store.get('pb.aspectRatio:/wf/ratio-b.json')).toBe('9:16')
    expect(store.get('pb.aspectRatio:/wf/ratio-c.json')).toBe('1:1')

    path.value = '/wf/ratio-b.json'
    expect(ratio.value).toBe('9:16')
  })
})

describe('useWorkflowAspectRatio 比例按作用域独立', () => {
  beforeEach(() => {
    stubStorage()
  })

  it('同一工作流在页面与弹窗各存各的', async () => {
    const store = stubStorage()
    const path = ref('/wf/ratio-scope.json')
    const page = useWorkflowAspectRatio(path, 'prompt')
    const modal = useWorkflowAspectRatio(path, 'gallery')

    page.value = '9:16'
    await nextTick()
    expect(modal.value).toBe('')

    modal.value = '1:1'
    await nextTick()
    expect(store.get('pb.aspectRatio.prompt:/wf/ratio-scope.json')).toBe('9:16')
    expect(store.get('pb.aspectRatio.gallery:/wf/ratio-scope.json')).toBe('1:1')
  })

  it('作用域第一次使用时继承老键当默认值', () => {
    const store = stubStorage()
    store.set('pb.aspectRatio:/wf/ratio-legacy.json', '3:2')
    expect(useWorkflowAspectRatio(ref('/wf/ratio-legacy.json'), 'upscale').value).toBe('3:2')
  })
})

describe('useWorkflowAspectRatio 落盘不随创建它的组件卸载失效', () => {
  beforeEach(() => {
    stubStorage()
  })

  /**
   * 2026-12-02 的 bug：ref 是模块级 cache，落盘 watch 却是在首次求值时创建的。
   * 若首次求值发生在弹窗 / 页面组件的 setup 里，watch 会挂到那个组件的 effect
   * scope 上，组件卸载就被 stop，之后改比例只改内存不落盘 —— 刷新就回默认。
   */
  it('组件卸载后改比例仍然写进 localStorage', async () => {
    const store = stubStorage()
    const path = ref('/wf/unmount-ratio.json')
    let ratio: ReturnType<typeof useWorkflowAspectRatio> | null = null
    const Holder = defineComponent({
      setup() {
        ratio = useWorkflowAspectRatio(path, 'trial')
        // setup 同步栈里读一次：ref 与落盘 watch 就是在这一刻创建的
        void ratio.value
        return () => h('div')
      },
    })

    const wrapper = mount(Holder)
    ratio!.value = '9:16'
    await nextTick()
    expect(store.get('pb.aspectRatio.trial:/wf/unmount-ratio.json')).toBe('9:16')

    wrapper.unmount()
    ratio!.value = '3:2'
    await nextTick()
    expect(store.get('pb.aspectRatio.trial:/wf/unmount-ratio.json')).toBe('3:2')
  })
})
