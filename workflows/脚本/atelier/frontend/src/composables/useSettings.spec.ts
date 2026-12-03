import { nextTick } from 'vue'
import { describe, expect, it, vi } from 'vitest'

import { useSettings } from './useSettings'

function stubStorage(seed: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(seed))
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  })
  return store
}

describe('useSettings 工作流按页独立', () => {
  it('提示词页 / 组合器 / 换脸各写各的 localStorage 键', async () => {
    // happy-dom 的 localStorage 在测试里不一定可用，这里补一份
    stubStorage()

    const { workflowPath, composerWorkflowPath, faceswapWorkflowPath } = useSettings()

    workflowPath.value = 'prompt.json'
    composerWorkflowPath.value = 'composer.json'
    faceswapWorkflowPath.value = 'faceswap.json'
    await nextTick()

    expect(localStorage.getItem('pb.workflowPath')).toBe('prompt.json')
    expect(localStorage.getItem('pb.composerWorkflowPath')).toBe('composer.json')
    expect(localStorage.getItem('pb.faceswapWorkflowPath')).toBe('faceswap.json')
  })
})

describe('useSettings 弹窗作用域独立', () => {
  it('弹窗还没选过时用页面那份当初值，但不写自己那份', async () => {
    const store = stubStorage({ 'pb.workflowPath': 'page.json' })
    vi.resetModules()

    const fresh = await import('./useSettings')
    const page = fresh.useSettings().workflowPath
    const modal = fresh.useScopedWorkflow(() => 'prompt.replace.batch', () => page.value)

    expect(modal.value).toBe('page.json')
    expect(store.has('pb.workflowPath.prompt.replace.batch')).toBe(false)
  })

  it('弹窗选过之后各存各的，页面再改也不影响它', async () => {
    const store = stubStorage({ 'pb.workflowPath': 'page.json' })
    vi.resetModules()

    const fresh = await import('./useSettings')
    const page = fresh.useSettings().workflowPath
    const modal = fresh.useScopedWorkflow(() => 'prompt.missing', () => page.value)

    modal.value = 'missing.json'
    await nextTick()
    expect(store.get('pb.workflowPath.prompt.missing')).toBe('missing.json')
    expect(store.get('pb.workflowPath')).toBe('page.json')

    page.value = 'page-2.json'
    await nextTick()
    expect(modal.value).toBe('missing.json')
  })
})

describe('useSettings 收藏联动', () => {
  it('没有本地偏好时默认开启：收藏图片同时收藏提示词', async () => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
    vi.resetModules()

    const fresh = await import('./useSettings')
    expect(fresh.useSettings().favoriteWithPrompt.value).toBe(true)
  })
})
