import { defineComponent, h, nextTick, ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

import { useWorkflowQuality } from './useWorkflowQuality'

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

describe('useWorkflowQuality 画质按工作流记忆', () => {
  beforeEach(() => {
    stubStorage()
  })

  it('首次使用默认 1.0×，不从上一个工作流继承', () => {
    const path = ref('/wf/a.json')
    const quality = useWorkflowQuality(path)
    expect(quality.value).toBe('1.0x')
  })

  it('旧版本存的 2K/4K/8K 读取时归一成倍率键', () => {
    const store = stubStorage()
    store.set('pb.quality:/wf/legacy.json', '8K')
    const quality = useWorkflowQuality(ref('/wf/legacy.json'))
    expect(quality.value).toBe('1.5x')
  })

  it('两个工作流各存各的，切换后互不影响', async () => {
    const store = stubStorage()
    const path = ref('/wf/switch-a.json')
    const quality = useWorkflowQuality(path)

    quality.value = '0.75x'
    await nextTick()
    path.value = '/wf/switch-b.json'
    expect(quality.value).toBe('1.0x')

    quality.value = '1.5x'
    await nextTick()
    expect(store.get('pb.quality:/wf/switch-a.json')).toBe('0.75x')
    expect(store.get('pb.quality:/wf/switch-b.json')).toBe('1.5x')

    path.value = '/wf/switch-a.json'
    expect(quality.value).toBe('0.75x')
  })

  it('同一路径的多个组件共用同一个值', () => {
    const path = ref('/wf/shared-1.json')
    const first = useWorkflowQuality(path)
    const second = useWorkflowQuality(path)

    first.value = '1.25x'
    expect(second.value).toBe('1.25x')
  })
})

describe('useWorkflowQuality 画质按作用域独立', () => {
  beforeEach(() => {
    stubStorage()
  })

  it('同一工作流在页面与弹窗各存各的，互不覆盖', async () => {
    const store = stubStorage()
    const path = ref('/wf/scope-a.json')
    const page = useWorkflowQuality(path, 'prompt')
    const modal = useWorkflowQuality(path, 'prompt.replace.batch')

    page.value = '1.5x'
    await nextTick()
    expect(modal.value).toBe('1.0x')

    modal.value = '0.75x'
    await nextTick()
    expect(store.get('pb.quality.prompt:/wf/scope-a.json')).toBe('1.5x')
    expect(store.get('pb.quality.prompt.replace.batch:/wf/scope-a.json')).toBe('0.75x')
    expect(page.value).toBe('1.5x')
  })

  it('作用域第一次使用时继承老键（按工作流的那份）当默认值', () => {
    const store = stubStorage()
    store.set('pb.quality:/wf/scope-legacy.json', '8K')
    expect(useWorkflowQuality(ref('/wf/scope-legacy.json'), 'composer').value).toBe('1.5x')
  })

  it('作用域可以是个会变的取值（弹窗按入口切换存储位置）', async () => {
    const store = stubStorage()
    const path = ref('/wf/scope-dyn.json')
    const scope = ref('prompt.replace.batch')
    const quality = useWorkflowQuality(path, () => scope.value)

    quality.value = '2.0x'
    await nextTick()
    scope.value = 'prompt.replace.single'
    expect(quality.value).toBe('1.0x')

    await nextTick()
    expect(store.get('pb.quality.prompt.replace.batch:/wf/scope-dyn.json')).toBe('2.0x')
  })
})

describe('useWorkflowQuality 落盘不随创建它的组件卸载失效', () => {
  beforeEach(() => {
    stubStorage()
  })

  /** 与 useWorkflowAspectRatio 同一个坑：模块级 ref 的 watch 不能被组件 scope 带走。 */
  it('组件卸载后改档位仍然写进 localStorage', async () => {
    const store = stubStorage()
    const path = ref('/wf/unmount-quality.json')
    let quality: ReturnType<typeof useWorkflowQuality> | null = null
    const Holder = defineComponent({
      setup() {
        quality = useWorkflowQuality(path, 'trial')
        void quality.value
        return () => h('div')
      },
    })

    const wrapper = mount(Holder)
    quality!.value = '1.5x'
    await nextTick()
    expect(store.get('pb.quality.trial:/wf/unmount-quality.json')).toBe('1.5x')

    wrapper.unmount()
    quality!.value = '2.0x'
    await nextTick()
    expect(store.get('pb.quality.trial:/wf/unmount-quality.json')).toBe('2.0x')
  })
})
