import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import PromptView from './PromptView.vue'
import { apiDelete, apiGet, apiPost } from '../api/client'
import { useSettings } from '../composables/useSettings'

const stub = { template: '<div />' }
const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/prompt/:id?', component: stub },
    { path: '/', component: stub },
  ],
})

vi.mock('../api/client', () => ({
  newIdempotencyKey: () => 'test-idem',
  apiGet: vi.fn(async (path: string) => {
    if (path.includes('/api/categories')) {
      return {
        categories: [
          { id: 1, name: '分类A', parent_id: null, color: '#6366f1', prompt_count: 1, children: [] },
          { id: 2, name: '分类B', parent_id: null, color: '#22c55e', prompt_count: 0, children: [] },
        ],
      }
    }
    if (path.includes('/api/tags')) return { tags: [] }
    if (path.includes('/api/prompts/')) {
      return {
        id: 1,
        name: '示例',
        prompt: '内容',
        negative_prompt: '',
        steps: null,
        cfg_scale: null,
        sampler: '',
        seed: null,
        model: '',
        width: null,
        height: null,
        tags: '',
        note: '',
        created_at: '2026-10-30 10:00:00',
        updated_at: '2026-10-30 10:00:00',
        is_favorite: false,
        is_pinned: false,
        usage_count: 0,
        last_used_at: null,
        rating: null,
        categories: [{ id: 1, name: '分类A', color: '#6366f1' }],
        tags_detail: [],
      }
    }
    return {
      prompts: [
        {
          id: 1,
          prompt_preview: '内容',
          tags: '',
          steps: null,
          sampler: '',
          model: '',
          name: '示例',
          created_at: '2026-10-30 10:00:00',
          is_favorite: false,
          is_pinned: false,
          rating: null,
          usage_count: 0,
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
    }
  }),
  apiPost: vi.fn(async () => ({ success: true })),
  apiPut: vi.fn(async () => ({ success: true })),
  apiDelete: vi.fn(async () => ({ success: true })),
}))

async function mountView() {
  await router.push('/prompt')
  await router.isReady()
  const wrapper = mount(PromptView, {
    global: { plugins: [[VueQueryPlugin, { queryClient: new QueryClient() }], router] },
  })
  await flushPromises()
  return wrapper
}

async function mountWithSelect(selectId: number) {
  await router.push(`/prompt/${selectId}`)
  await router.isReady()
  const wrapper = mount(PromptView, {
    props: { selectId },
    global: { plugins: [[VueQueryPlugin, { queryClient: new QueryClient() }], router] },
  })
  await flushPromises()
  return wrapper
}

describe('PromptView 分类关联', () => {
  beforeEach(() => {
    vi.mocked(apiPost).mockClear()
    vi.mocked(apiDelete).mockClear()
    vi.mocked(apiPost).mockClear()
  })

  it('详情页列出所有分类', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.cat-chip').length).toBe(2)
  })

  it('已关联的分类高亮', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    const on = wrapper.findAll('.cat-chip').filter((c) => c.classes().includes('on'))
    expect(on.length).toBe(1)
    expect(on[0].text()).toBe('分类A')
  })

  it('点未关联的分类走 POST 关联', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    const target = wrapper.findAll('.cat-chip').find((c) => c.text() === '分类B')!
    await target.trigger('click')
    await flushPromises()

    expect(apiPost).toHaveBeenCalledTimes(1)
    expect(vi.mocked(apiPost).mock.calls[0][0]).toBe('/api/categories/2/prompts/1')
  })

  it('点已关联的分类走 DELETE 取消关联', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    const target = wrapper.findAll('.cat-chip').find((c) => c.text() === '分类A')!
    await target.trigger('click')
    await flushPromises()

    expect(apiDelete).toHaveBeenCalledTimes(1)
    expect(vi.mocked(apiDelete).mock.calls[0][0]).toBe('/api/categories/1/prompts/1')
  })
  it('「自动归类」调用单条自动分类端点', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()

    const btn = wrapper.findAll('.btn').find((b) => b.text().includes('自动归类'))!
    expect(btn).toBeTruthy()
    await btn.trigger('click')
    await flushPromises()

    expect(apiPost).toHaveBeenCalledTimes(1)
    expect(vi.mocked(apiPost).mock.calls[0][0]).toBe('/api/categories/auto-classify/1')
  })
})

describe('PromptView 碎片级筛选', () => {
  const store = new Map<string, string>()

  beforeEach(() => {
    vi.mocked(apiGet).mockClear()
    store.clear()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
  })

  it('选类型 + 仅含后按碎片参数重查列表', async () => {
    const wrapper = await mountView()

    // 碎片下拉收在「筛选」面板里，先展开
    await wrapper.findAll('.side-filters .btn').find((b) => b.text().includes('筛选'))!.trigger('click')
    await flushPromises()

    // 碎片下拉框：选「人物面部」
    const fragSelect = wrapper.find('.frag-select')
    await fragSelect.setValue('人物面部')
    // 含有/仅含 toggle 出现后点「仅含」
    await wrapper.findAll('.frag-filter-row .btn').find((b) => b.text() === '仅含')!.trigger('click')
    await flushPromises()

    const calls = vi.mocked(apiGet).mock.calls.filter(([path]) => path === '/api/prompts')
    const lastParams = calls[calls.length - 1][1] as Record<string, unknown>
    expect(lastParams.fragment_types).toBe('人物面部')
    expect(lastParams.fragment_match).toBe('only')
    // 筛选 chip 要出现，否则用户不知道当前是按什么筛的
    expect(wrapper.find('.active-filters').text()).toContain('仅人物面部')
  })

  it('「全部清除」把碎片筛选一起清掉', async () => {
    const wrapper = await mountView()
    await wrapper.findAll('.side-filters .btn').find((b) => b.text().includes('筛选'))!.trigger('click')
    await flushPromises()
    const fragSelect = wrapper.find('.frag-select')
    await fragSelect.setValue('人物身材')
    await flushPromises()
    expect(wrapper.find('.active-filters').text()).toContain('人物身材')

    await wrapper.findAll('.btn').find((b) => b.text() === '全部清除')!.trigger('click')
    await flushPromises()

    expect(wrapper.find('.active-filters').exists()).toBe(false)
    const calls = vi.mocked(apiGet).mock.calls.filter(([path]) => path === '/api/prompts')
    const lastParams = calls[calls.length - 1][1] as Record<string, unknown>
    expect(lastParams.fragment_types).toBe('')
  })

  it('「仅收藏」开关按 favorite=true 重查列表，取消后不再带该参数', async () => {
    const wrapper = await mountView()

    await wrapper.find('.fav-toggle').trigger('click')
    await flushPromises()

    let calls = vi.mocked(apiGet).mock.calls.filter(([path]) => path === '/api/prompts')
    let lastParams = calls[calls.length - 1][1] as Record<string, unknown>
    expect(lastParams.favorite).toBe(true)
    expect(lastParams.page).toBe(1)
    expect(wrapper.find('.active-filters').text()).toContain('仅收藏')

    await wrapper.find('.fav-toggle').trigger('click')
    await flushPromises()

    calls = vi.mocked(apiGet).mock.calls.filter(([path]) => path === '/api/prompts')
    lastParams = calls[calls.length - 1][1] as Record<string, unknown>
    expect(lastParams.favorite).toBeUndefined()
    expect(wrapper.find('.active-filters').exists()).toBe(false)
  })
})

describe('PromptView 批量收藏', () => {
  beforeEach(() => {
    vi.mocked(apiPost).mockClear()
  })

  it('「收藏」与「取消收藏」分别按 favorite=true / false 提交', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row-check').trigger('click')
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === '收藏')!.trigger('click')
    await flushPromises()

    await wrapper.find('.row-check').trigger('click')
    await wrapper.findAll('button').find((b) => b.text() === '取消收藏')!.trigger('click')
    await flushPromises()

    const calls = vi
      .mocked(apiPost)
      .mock.calls.filter(([path]) => path === '/api/prompts/batch_favorite')
    expect(calls).toHaveLength(2)
    expect(calls[0][1]).toEqual({ ids: [1] })
    expect(calls[0][2]).toEqual({ favorite: true })
    expect(calls[1][1]).toEqual({ ids: [1] })
    expect(calls[1][2]).toEqual({ favorite: false })
  })
})

describe('PromptView 列表行右键菜单', () => {
  beforeEach(() => {
    vi.mocked(apiPost).mockClear()
  })

  // 菜单 Teleport 到 body：用例会各挂一份，收尾清掉，免得下一个用例摸到上一个的菜单
  afterEach(() => {
    document.body.querySelectorAll('.ctx-menu').forEach((el) => el.remove())
  })

  /** 菜单在 body 下，不在 wrapper 里。 */
  function menuEl() {
    return document.body.querySelector('.ctx-menu')
  }

  it('右键行唤出菜单，条目覆盖删除/收藏/复制/替换', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('contextmenu', { clientX: 120, clientY: 200 })
    await flushPromises()

    const menu = menuEl()
    expect(menu).toBeTruthy()
    for (const text of ['复制提示词', '复制名称', '收藏', '置顶', '替换碎片出图', '删除这条']) {
      expect(menu!.textContent).toContain(text)
    }
    // 标题是那一行的名称，不是当前详情
    expect(menu!.querySelector('.ctx-title')?.textContent).toBe('示例')
  })

  it('点「收藏」收藏被右击的那条（不依赖详情 selection）', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('contextmenu', { clientX: 120, clientY: 200 })
    await flushPromises()

    const favorite = Array.from(menuEl()!.querySelectorAll('button'))
      .find((b) => b.textContent?.includes('收藏'))!
    favorite.click()
    await flushPromises()

    const calls = vi.mocked(apiPost).mock.calls.filter(([path]) => path === '/api/prompts/1/favorite')
    expect(calls).toHaveLength(1)
    expect(calls[0][2]).toEqual({ favorite: true })
    // 点完菜单要收起
    expect(menuEl()).toBeNull()
  })

  it('「标为 18+」按单条写覆盖层，不牵动勾选集合', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('contextmenu', { clientX: 120, clientY: 200 })
    await flushPromises()

    const nsfw = Array.from(menuEl()!.querySelectorAll('button'))
      .find((b) => b.textContent?.includes('标为 18+'))!
    nsfw.click()
    await flushPromises()

    const calls = vi
      .mocked(apiPost)
      .mock.calls.filter(([path]) => path === '/api/assets/overrides/batch')
    expect(calls).toHaveLength(1)
    expect(calls[0][1]).toEqual({ asset_type: 'prompt', keys: ['1'], rating: 'nsfw' })
    expect(menuEl()).toBeNull()
  })

  it('悬浮「⋯」唤出同一张菜单', async () => {
    const wrapper = await mountView()
    await wrapper.find('.row .row-menu').trigger('click')
    await flushPromises()
    expect(menuEl()).toBeTruthy()
  })
})

describe('PromptView 切换提示词', () => {
  const store = new Map<string, string>()
  // 本组会改写 apiGet 的实现，结束后还原成文件顶部 mock 工厂里的版本
  const baseApiGet = vi.mocked(apiGet).getMockImplementation()!

  function promptDetail(id: number) {
    return {
      id,
      name: `提示词${id}`,
      prompt: `内容${id}`,
      negative_prompt: '',
      steps: null,
      cfg_scale: null,
      sampler: '',
      seed: null,
      model: '',
      width: null,
      height: null,
      tags: '',
      note: '',
      created_at: '2026-10-30 10:00:00',
      updated_at: '2026-10-30 10:00:00',
      is_favorite: false,
      is_pinned: false,
      usage_count: 0,
      last_used_at: null,
      rating: null,
      categories: [],
      tags_detail: [],
    }
  }

  function promptListItem(id: number) {
    return {
      id,
      prompt_preview: `内容${id}`,
      tags: '',
      steps: null,
      sampler: '',
      model: '',
      name: `提示词${id}`,
      created_at: '2026-10-30 10:00:00',
      is_favorite: false,
      is_pinned: false,
      rating: null,
      usage_count: 0,
    }
  }

  beforeEach(() => {
    store.clear()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
    vi.mocked(apiGet).mockImplementation(async (path: string) => {
      if (path === '/api/prompts') {
        return {
          prompts: [promptListItem(1), promptListItem(2)],
          total: 2,
          page: 1,
          page_size: 50,
        }
      }
      if (path.includes('/history')) return { items: [] }
      if (path.includes('/api/categories')) return { categories: [] }
      if (path.includes('/api/tags')) return { tags: [] }
      const matched = path.match(/^\/api\/prompts\/(\d+)/)
      if (matched) return promptDetail(Number(matched[1]))
      return {}
    })
  })

  afterEach(() => {
    vi.mocked(apiGet).mockImplementation(baseApiGet)
  })

  it('在已看过的两条提示词之间来回切换，不误报未保存修改', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = await mountView()

    // 首次进入缓存了 #1 的详情；切到 #2 再切回 #1 时 #1 走缓存，不经过 undefined
    await wrapper.find('.row[data-id="2"]').trigger('click')
    await flushPromises()
    await wrapper.find('.row[data-id="1"]').trigger('click')
    await flushPromises()

    expect(confirmSpy).not.toHaveBeenCalled()
    expect(wrapper.find('.dirty-badge').exists()).toBe(false)
    confirmSpy.mockRestore()
  })

  /**
   * 回归：以前保存后仍会弹「有未保存的修改」。
   *
   * 两个原因：服务端保存时把标签重拼成 `", "`（与前端原文不同），以及保存到
   * 详情 refetch 落地之间的空窗期 `dirty` 还是 true。
   */
  it('保存后（服务端重拼标签）再切条目，不误报未保存修改', async () => {
    let serverTags = 'a,b'
    let serverPrompt = '内容1'
    vi.mocked(apiGet).mockImplementation(async (path: string) => {
      if (path === '/api/prompts') {
        return {
          prompts: [promptListItem(1), promptListItem(2)],
          total: 2,
          page: 1,
          page_size: 50,
        }
      }
      if (path.includes('/history')) return { items: [] }
      if (path.includes('/api/categories')) return { categories: [] }
      if (path.includes('/api/tags')) return { tags: [] }
      const matched = path.match(/^\/api\/prompts\/(\d+)/)
      if (matched) {
        const id = Number(matched[1])
        return id === 1
          ? { ...promptDetail(1), tags: serverTags, prompt: serverPrompt }
          : promptDetail(id)
      }
      return {}
    })

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = await mountView()

    await wrapper.find('textarea.editor.pos').setValue('内容1（改过）')
    await flushPromises()
    expect(wrapper.find('.dirty-badge').exists()).toBe(true)

    // 服务端此刻已落库：正文更新 + 标签被 sync_prompt_tags() 重拼成 ", "
    serverPrompt = '内容1（改过）'
    serverTags = 'a, b'
    await wrapper.find('.action-bar .btn.primary').trigger('click')
    await flushPromises()
    expect(wrapper.find('.dirty-badge').exists()).toBe(false)

    await wrapper.find('.row[data-id="2"]').trigger('click')
    await flushPromises()
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(wrapper.find('.dirty-badge').exists()).toBe(false)
    confirmSpy.mockRestore()
  })
})

describe('PromptView 筛选区呈现', () => {
  const store = new Map<string, string>()
  const baseApiGet = vi.mocked(apiGet).getMockImplementation()!

  beforeEach(() => {
    store.clear()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
  })

  afterEach(() => {
    vi.mocked(apiGet).mockImplementation(baseApiGet)
  })

  it('列表标题旁显示结果总数，搜索框带图标', async () => {
    const wrapper = await mountView()
    expect(wrapper.find('.list-total').text()).toContain('共 1 条')
    expect(wrapper.find('.search-box .search-icon').exists()).toBe(true)
  })

  it('无结果时给出「清空筛选」动作', async () => {
    vi.mocked(apiGet).mockImplementation(async (path: string) => {
      if (path === '/api/prompts') return { prompts: [], total: 0, page: 1, page_size: 50 }
      if (path.includes('/api/categories')) return { categories: [] }
      if (path.includes('/api/tags')) return { tags: [] }
      return {}
    })

    const wrapper = await mountView()
    const empty = wrapper.find('.empty-state')
    expect(empty.text()).toContain('没有符合条件的提示词')
    expect(empty.text()).toContain('清空筛选')
  })
})

describe('PromptView 外部跳转与草稿恢复', () => {
  // happy-dom 的 localStorage 只提供 getItem/setItem，这里补一个完整实现
  const store = new Map<string, string>()

  beforeEach(() => {
    vi.mocked(apiGet).mockClear()
    vi.mocked(apiPost).mockClear()
    vi.mocked(apiDelete).mockClear()
    store.clear()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
  })

  it('跳到提示词：直接查询目标 id 而不是列表第一条', async () => {
    await mountWithSelect(7)

    // 目标 id 不在列表首页里，也必须查询 7
    expect(vi.mocked(apiGet)).toHaveBeenCalledWith('/api/prompts/7')
  })

  it('详情到达后恢复本地草稿', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    localStorage.setItem('pb.draft.7', JSON.stringify({ prompt: '草稿内容' }))

    const wrapper = await mountWithSelect(7)

    const editor = wrapper.find('textarea').element as HTMLTextAreaElement
    expect(editor.value).toBe('草稿内容')
    confirmSpy.mockRestore()
    localStorage.removeItem('pb.draft.7')
  })

  it('放弃恢复时清掉本地草稿', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    localStorage.setItem('pb.draft.7', JSON.stringify({ prompt: '草稿内容' }))

    const wrapper = await mountWithSelect(7)

    const editor = wrapper.find('textarea').element as HTMLTextAreaElement
    expect(editor.value).toBe('内容')
    expect(localStorage.getItem('pb.draft.7')).toBeNull()
    confirmSpy.mockRestore()
  })

  it('回到提示词页时恢复上次的搜索词', async () => {
    localStorage.setItem(
      'pb.session.prompt',
      JSON.stringify({
        page: 2,
        search: '关键词',
        categoryId: null,
        tagIds: [],
        tagMatch: 'all',
        selectedId: 1,
        scrollTop: 0,
      }),
    )

    const wrapper = await mountView()

    expect((wrapper.find('.search').element as HTMLInputElement).value).toBe('关键词')
  })

  it('刷新后恢复左侧勾选', async () => {
    localStorage.setItem(
      'pb.session.prompt',
      JSON.stringify({
        page: 1,
        search: '',
        categoryId: null,
        tagIds: [],
        tagMatch: 'all',
        selectedId: null,
        selectedIds: [1],
        scrollTop: 0,
      }),
    )

    const wrapper = await mountView()

    expect(wrapper.find('.row[data-id="1"] .row-check').classes()).toContain('on')
    expect(wrapper.find('.bulk-count').text()).toBe('已选 1 条')
  })

  it('勾选变化写入会话，下次打开还能恢复', async () => {
    const wrapper = await mountView()

    await wrapper.find('.row[data-id="1"] .row-check').trigger('click')
    await flushPromises()

    const saved = JSON.parse(localStorage.getItem('pb.session.prompt') ?? '{}')
    expect(saved.selectedIds).toEqual([1])
  })
})

describe('PromptView 出图（所见即所得 + 张数即变体）', () => {
  const store = new Map<string, string>()

  class FakeEventSource {
    onerror: unknown = null
    constructor(public url: string) {}
    addEventListener() {}
    close() {}
  }

  beforeEach(() => {
    store.clear()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    })
    vi.stubGlobal('EventSource', FakeEventSource)
    vi.mocked(apiPost).mockClear()
    vi.mocked(apiPost).mockResolvedValue({ success: true, job_id: 7 })
    useSettings().workflowPath.value = '/wf/a.json'
  })

  async function mountAndSelect() {
    const wrapper = await mountView()
    await wrapper.find('.row').trigger('click')
    await flushPromises()
    return wrapper
  }

  const runCalls = () => vi.mocked(apiPost).mock.calls.filter((c) => c[0] === '/api/runs')

  it('出图把编辑框当前文本作为 override 提交', async () => {
    const wrapper = await mountAndSelect()
    await wrapper.find('.editor.pos').setValue('改过的草稿文本')
    await wrapper.findAll('button').find((b) => b.text().includes('出图'))!.trigger('click')
    await flushPromises()

    const calls = runCalls()
    expect(calls.length).toBe(1)
    expect(calls[0][1]).toMatchObject({
      id: 1,
      prompt_override: '改过的草稿文本',
      negative_prompt_override: '',
    })
    expect(wrapper.text()).toContain('含未保存修改')
  })

  it('张数选 3 + 种子 100：提交 3 次，种子依次 +1', async () => {
    const wrapper = await mountAndSelect()
    await wrapper.findAll('.run-counts button').find((b) => b.text() === '3')!.trigger('click')
    await wrapper.find('.seed-input').setValue('100')
    await wrapper.findAll('button').find((b) => b.text().includes('出图'))!.trigger('click')
    await flushPromises()

    const calls = runCalls()
    expect(calls.length).toBe(3)
    expect(calls.map((c) => (c[1] as Record<string, unknown>).seed)).toEqual([100, 101, 102])
  })

  it('空种子出多张：底种子随机但依次 +1，不会 N 张同种子', async () => {
    const wrapper = await mountAndSelect()
    await wrapper.findAll('.run-counts button').find((b) => b.text() === '2')!.trigger('click')
    await wrapper.findAll('button').find((b) => b.text().includes('出图'))!.trigger('click')
    await flushPromises()

    const seeds = runCalls().map((c) => (c[1] as Record<string, unknown>).seed as number)
    expect(seeds.length).toBe(2)
    expect(seeds[0]).toBeGreaterThan(0)
    expect(seeds[1]).toBe(seeds[0] + 1)
  })

  it('单张空种子不传种子，沿用后端回退（提示词种子/随机）', async () => {
    const wrapper = await mountAndSelect()
    await wrapper.findAll('button').find((b) => b.text().includes('出图'))!.trigger('click')
    await flushPromises()

    const calls = runCalls()
    expect(calls.length).toBe(1)
    expect((calls[0][1] as Record<string, unknown>).seed).toBeNull()
  })
})
