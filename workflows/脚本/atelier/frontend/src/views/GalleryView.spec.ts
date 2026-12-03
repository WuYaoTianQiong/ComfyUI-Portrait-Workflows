import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import GalleryView from './GalleryView.vue'
import Lightbox from '../components/Lightbox.vue'
import PromptTrialPanel from '../components/PromptTrialPanel.vue'
import { apiGet, apiPost } from '../api/client'
import { useToast } from '../composables/useToast'
import { useSettings } from '../composables/useSettings'

/** 重跑初值读取走真实接口会很重，这里按传入的图片记录派生一份可断言的初值。 */
vi.mock('../composables/useRerunDraft', () => ({
  loadRerunInitial: vi.fn(
    async (item: { id: number; filename: string; prompt_params?: { prompt?: string } | null }) => ({
      prompt: item.prompt_params?.prompt ?? `来自图片 ${item.filename} 的提示词`,
      negative: '',
      workflowPath: '/wf/a.json',
      ratio: '1:1',
      tier: '1.0x',
      seed: 12345,
      count: 1,
      sourcePromptId: item.id,
    }),
  ),
}))

/**
 * 画廊列表的 mock 数据。用例里可以增删，用来模拟「灯箱打开后后台刷新」。
 * vi.mock 会被提升到文件顶部，必须用 vi.hoisted 共享这份可变状态。
 */
const { historyRows } = vi.hoisted(() => ({
  historyRows: [] as Array<Record<string, unknown>>,
}))

vi.mock('../api/client', () => ({
  newIdempotencyKey: () => 'test-idem',
  apiGet: vi.fn(async (path: string) => {
    if (path.includes('/api/images/ids')) {
      return { ids: [1, 2, 3], total: 3 }
    }
    if (path.includes('/api/images/facets')) {
      return {
        source: { local: 2, comfyui_sync: 0 },
        date: { '2026-10': 2 },
        model: {},
        orientation: { '竖图': 2 },
      }
    }
    if (path.includes('/api/workflows')) {
      return { workflows: [{ path: '/wf/a.json', name: '工作流A' }], default: '/wf/a.json' }
    }
    if (path.includes('/api/tags')) {
      return { tags: [{ id: 1, name: '标签', color: '#5b8fb9', usage_count: 0, prompt_count: 3 }] }
    }
    if (path.includes('/api/categories')) {
      return {
        categories: [
          {
            id: 7,
            name: '人像',
            parent_id: null,
            color: '#6366f1',
            sort_order: 0,
            prompt_count: 2,
            children: [],
          },
        ],
      }
    }
    return {
      items: historyRows,
      total: historyRows.length,
      page: 1,
      page_size: 60,
    }
  }),
  apiPost: vi.fn(async (path: string) => {
    if (path.includes('/api/images/sync/light')) {
      return { added: 0, total: 2, busy: false }
    }
    return {
      success: true,
      dry_run: true,
      total: 2,
      will_clean: 0,
      samples: [],
      guarded: false,
      message: '',
    }
  }),
  apiPut: vi.fn(),
  apiDelete: vi.fn(),
  thumbnailUrl: () => '/api/thumb?x.png',
  viewUrl: () => '/api/media/image?x.png',
}))

/** happy-dom 的 localStorage 不完整，这里补一份最小实现（刷新恢复用例需要）。 */
const store = new Map<string, string>()
vi.stubGlobal('localStorage', {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => {
    store.set(key, value)
  },
  removeItem: (key: string) => {
    store.delete(key)
  },
})

/** VTU 不支持 Playwright 的 has-text 选择器，只能 findAll + 过滤。 */
function cleanupButton(wrapper: ReturnType<typeof mount>) {
  const btn = wrapper.findAll('button').find((b) => b.text().includes('清理失效'))
  if (!btn) throw new Error('没找到「清理失效」按钮')
  return btn
}

/** 页面挂载时会调用一次轻量同步；断言业务写操作时把它排除掉。 */
function businessPostCalls() {
  return vi.mocked(apiPost).mock.calls.filter(
    ([path]) => String(path) !== '/api/images/sync/light',
  )
}

/** 列表默认两条记录；需要模拟新增时直接往 historyRows 里插。 */
function baseHistoryRows() {
  return [
    { id: 1, filename: 'a.png', subfolder: '', img_type: 'output', view_url: '', is_favorite: false, missing: false, created_at: '', captured_at: '', source: 'local', prompt_name: '', prompt_params: null, categories: [], tags: [] },
    { id: 2, filename: 'b.png', subfolder: '', img_type: 'output', view_url: '', is_favorite: false, missing: false, created_at: '', captured_at: '', source: 'local', prompt_name: '', prompt_params: null, categories: [], tags: [] },
  ]
}

/** 最近一次 mountView 的 queryClient，用例里用来触发后台刷新。 */
let testQueryClient: QueryClient | null = null

describe('GalleryView 清理失效', () => {
  beforeEach(() => {
    vi.mocked(apiPost).mockClear()
    // toast 是模块级单例，测试之间要清干净
    useToast().toasts.value = []
    // 会话状态会跨用例保留，先清空再断言默认行为
    store.clear()
    // 收藏联动是全局设置，用例之间要复位
    useSettings().favoriteWithPrompt.value = false
    // 每个用例都从默认两条记录开始
    historyRows.splice(0, historyRows.length, ...baseHistoryRows())
    testQueryClient = null
  })

  /** `shared` 用于模拟「同一会话里离开再回来」：缓存与路由沿用上一份。 */
  async function mountView(shared?: { queryClient?: QueryClient; path?: string }) {
    const queryClient = shared?.queryClient ?? new QueryClient()
    testQueryClient = queryClient
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div />' } }, { path: '/gallery', component: { template: '<div />' } }],
    })
    if (shared?.path) {
      await router.push(shared.path)
      await router.isReady()
    }
    const wrapper = mount(GalleryView, {
      global: {
      plugins: [
        [VueQueryPlugin, { queryClient }],
        // 画廊会读 route.query.image（深链定位），没有 router 会直接抛错
        router,
      ],
      // Modal 用 Teleport 渲染到 body，测试里要 stub 掉才能在 wrapper 内查到
      stubs: { teleport: true },
    },
    })
    await flushPromises()
    return wrapper
  }

  it('分类筛选写入 category_id 并回到第 1 页', async () => {
    const wrapper = await mountView()
    const category = wrapper.findAll('.cat').find((b) => b.text().includes('人像'))
    expect(category).toBeTruthy()

    await category!.trigger('click')
    await flushPromises()

    const calls = vi.mocked(apiGet).mock.calls.filter(
      ([path]) =>
        String(path).includes('/api/images') &&
        !String(path).includes('/facets') &&
        !String(path).includes('/ids'),
    )
    const last = calls[calls.length - 1]
    expect(last?.[1]).toMatchObject({ category_id: 7, page: 1 })
  })

  it('挂载时先跑一次轻量增量同步', async () => {
    await mountView()
    const paths = vi.mocked(apiPost).mock.calls.map((c) => c[0])
    expect(paths).toContain('/api/images/sync/light')
  })

  it('切排序会重新请求当前列表', async () => {
    const wrapper = await mountView()
    await flushPromises()

    await wrapper.find('select[title="排序"]').setValue('oldest')
    await flushPromises()

    const historyCalls = vi
      .mocked(apiGet)
      .mock.calls.filter((c) => String(c[0]).includes('/api/images') && !String(c[0]).includes('facets'))
    const last = historyCalls[historyCalls.length - 1]
    expect((last[1] as Record<string, unknown>)?.sort).toBe('oldest')
  })

  it('点「清理失效」先发 dry_run 预览，不直接写库', async () => {    const wrapper = await mountView()
    await cleanupButton(wrapper).trigger('click')
    await flushPromises()

    expect(businessPostCalls()).toHaveLength(1)
    const [path, body, params] = businessPostCalls()[0]
    expect(path).toBe('/api/images/cleanup_missing')
    expect(body).toBeUndefined()
    expect(params).toMatchObject({ dry_run: true })
    expect(params).not.toHaveProperty('confirm')
  })

  it('清理范围不带 missing —— 「只看失效」是清单不是范围', async () => {
    const wrapper = await mountView()
    await cleanupButton(wrapper).trigger('click')
    await flushPromises()

    const params = businessPostCalls()[0][2] as Record<string, unknown>
    expect(params).not.toHaveProperty('missing')
  })

  it('无需清理时给出提示而不是弹确认框', async () => {
    const wrapper = await mountView()
    await cleanupButton(wrapper).trigger('click')
    await flushPromises()
    await wrapper.vm.$nextTick()

    // ToastHost 挂在 App.vue 根上，单测 GalleryView 时不在 DOM 里 —— 直接看 toast 状态
    const toasts = useToast().toasts.value
    expect(toasts.length).toBe(1)
    expect(toasts[0].text).toContain('无需清理')
  })
  it('点分面 chip 会把该维度加进查询参数', async () => {
    const wrapper = await mountView()
    await flushPromises()

    const chip = wrapper.findAll('.chip').find((b) => b.text().includes('local'))
    expect(chip).toBeTruthy()
    await chip!.trigger('click')
    await flushPromises()

    const historyCalls = vi
      .mocked(apiGet)
      .mock.calls.filter((c) => String(c[0]).includes('/api/images') && !String(c[0]).includes('facets'))
    const last = historyCalls[historyCalls.length - 1]
    expect((last[1] as Record<string, unknown>)?.source).toBe('local')
  })

  it('再点一次同一个 chip 取消该维度筛选', async () => {
    const wrapper = await mountView()
    await flushPromises()

    const chip = wrapper.findAll('.chip').find((b) => b.text().includes('local'))
    await chip!.trigger('click')
    await flushPromises()
    await wrapper.findAll('.chip').find((b) => b.text().includes('local'))!.trigger('click')
    await flushPromises()

    const historyCalls = vi
      .mocked(apiGet)
      .mock.calls.filter((c) => String(c[0]).includes('/api/images') && !String(c[0]).includes('facets'))
    const last = historyCalls[historyCalls.length - 1]
    expect((last[1] as Record<string, unknown>)?.source).toBe('')
  })
  it('「全选全部」跨页拉取当前筛选下的所有 id', async () => {
    const wrapper = await mountView()
    await flushPromises()

    const btn = wrapper.findAll('button').find((b) => b.text().includes('全选全部'))
    expect(btn).toBeTruthy()
    await btn!.trigger('click')
    await flushPromises()

    const idsCalls = vi
      .mocked(apiGet)
      .mock.calls.filter((c) => String(c[0]).includes('/api/images/ids'))
    expect(idsCalls.length).toBe(1)
  })
  it('侧栏「只看已收藏」写入 favorite=true', async () => {
    const wrapper = await mountView()
    const label = wrapper.findAll('label.check').find((l) => l.text().includes('只看已收藏'))
    expect(label).toBeTruthy()

    await label!.find('input').setValue(true)
    await flushPromises()

    const historyCalls = vi
      .mocked(apiGet)
      .mock.calls.filter(
        (c) =>
          String(c[0]).includes('/api/images') &&
          !String(c[0]).includes('/facets') &&
          !String(c[0]).includes('/ids'),
      )
    const last = historyCalls[historyCalls.length - 1]
    expect((last[1] as Record<string, unknown>)?.favorite).toBe(true)
  })

  it('工具栏「同步提示词」开启后，卡片收藏请求带 with_prompt', async () => {
    const wrapper = await mountView()
    const toggle = wrapper.findAll('button').find((b) => b.text().includes('同步提示词'))
    expect(toggle).toBeTruthy()

    await toggle!.trigger('click')
    await flushPromises()
    expect(useSettings().favoriteWithPrompt.value).toBe(true)

    await wrapper.find('.card .fav').trigger('click')
    await flushPromises()

    expect(apiPost).toHaveBeenCalledWith('/api/images/1/favorite', undefined, {
      with_prompt: true,
      favorite: true,
    })
  })
  it('批量弹层提供「继承分类」与「投喂处理」', async () => {
    const wrapper = await mountView()
    const picks = wrapper.findAll('.card .pick')
    await picks[0].trigger('click')
    await picks[1].trigger('click')
    await flushPromises()

    const btn = wrapper.findAll('.btn').find((b) => b.text().includes('打标签'))
    expect(btn).toBeTruthy()
    await btn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('继承分类')
    expect(wrapper.text()).toContain('投喂处理')
  })

  it('「继承分类」按张调用 /api/images/{id}/inherit', async () => {
    const wrapper = await mountView()
    const picks = wrapper.findAll('.card .pick')
    await picks[0].trigger('click')
    await picks[1].trigger('click')
    await flushPromises()

    await wrapper.findAll('.btn').find((b) => b.text().includes('打标签'))!.trigger('click')
    await flushPromises()
    await wrapper.findAll('.btn').find((b) => b.text().includes('继承分类'))!.trigger('click')
    await flushPromises()

    const paths = vi.mocked(apiPost).mock.calls.map((c) => c[0])
    expect(paths).toContain('/api/images/1/inherit')
    expect(paths).toContain('/api/images/2/inherit')
  })

  it('内容分级筛选写入 content_rating 并回到第 1 页', async () => {
    const wrapper = await mountView()
    const select = wrapper.find('select[title^="内容分级"]')
    expect(select.exists()).toBe(true)

    await select.setValue('nsfw')
    await flushPromises()

    const calls = vi.mocked(apiGet).mock.calls.filter(
      ([path]) =>
        String(path).includes('/api/images') &&
        !String(path).includes('/facets') &&
        !String(path).includes('/ids'),
    )
    const last = calls[calls.length - 1]
    expect(last?.[1]).toMatchObject({ content_rating: 'nsfw', page: 1 })
  })

  it('批量标分级只发一次批量接口，不逐张 PUT', async () => {
    const wrapper = await mountView()
    const picks = wrapper.findAll('.card .pick')
    await picks[0].trigger('click')
    await picks[1].trigger('click')
    await flushPromises()

    await wrapper.findAll('.btn').find((b) => b.text().includes('打标签'))!.trigger('click')
    await flushPromises()
    await wrapper.find('select.bulk-select').setValue('nsfw')
    await wrapper.findAll('.btn').find((b) => b.text().includes('应用到选中的'))!.trigger('click')
    await flushPromises()

    const ratingCalls = businessPostCalls().filter((c) => String(c[0]) === '/api/images/rating')
    expect(ratingCalls).toHaveLength(1)
    expect(ratingCalls[0][1]).toMatchObject({
      ids: [1, 2],
      rating: 'nsfw',
      sync_prompt: true,
    })
  })

  it('右键单张图弹出菜单，标 18+ 只改这一张并同步提示词', async () => {
    const wrapper = await mountView()
    await wrapper.findAll('.card')[0].trigger('contextmenu', { clientX: 40, clientY: 60 })
    await flushPromises()

    const menu = wrapper.find('.ctx-menu')
    expect(menu.exists()).toBe(true)

    const nsfwItem = wrapper.findAll('.ctx-item').find((b) => b.text().includes('标为 18+'))
    await nsfwItem!.trigger('click')
    await flushPromises()

    const calls = businessPostCalls().filter((c) => String(c[0]) === '/api/images/rating')
    expect(calls).toHaveLength(1)
    expect(calls[0][1]).toMatchObject({ ids: [1], rating: 'nsfw', sync_prompt: true })
    // 点完即关，不留浮层
    expect(wrapper.find('.ctx-menu').exists()).toBe(false)
  })

  it('右击已选中的图时，分级命令作用于整批', async () => {
    const wrapper = await mountView()
    const picks = wrapper.findAll('.card .pick')
    await picks[0].trigger('click')
    await picks[1].trigger('click')
    await flushPromises()

    await wrapper.findAll('.card')[0].trigger('contextmenu', { clientX: 10, clientY: 10 })
    await flushPromises()
    await wrapper.findAll('.ctx-item').find((b) => b.text().includes('标为安全'))!.trigger('click')
    await flushPromises()

    const calls = businessPostCalls().filter((c) => String(c[0]) === '/api/images/rating')
    expect(calls.at(-1)?.[1]).toMatchObject({ ids: [1, 2], rating: 'safe' })
  })

  it('右键「清除分级覆盖」按空串提交，关掉同步时只改图片', async () => {
    // 同步开关是持久化设置：先落成本机关闭，再挂载（工具栏那个「★ 同步提示词」是收藏联动，不是它）
    store.set('pb.gallery.ratingSyncPrompt', '0')
    const wrapper = await mountView()

    await wrapper.findAll('.card')[0].trigger('contextmenu', { clientX: 10, clientY: 10 })
    await flushPromises()
    await wrapper.findAll('.ctx-item').find((b) => b.text().includes('清除分级覆盖'))!.trigger('click')
    await flushPromises()

    const calls = businessPostCalls().filter((c) => String(c[0]) === '/api/images/rating')
    expect(calls.at(-1)?.[1]).toMatchObject({ ids: [1], rating: '', sync_prompt: false })
  })

  it('批量删除的「同时删磁盘文件」勾选态会被记住并随请求发送', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const settings = useSettings()
    settings.deleteFiles.value = false

    const wrapper = await mountView()
    const deleteBtn = () => wrapper.findAll('.btn').find((b) => b.text().includes('删除选中'))!

    await wrapper.findAll('.card .pick')[0].trigger('click')
    await flushPromises()
    await deleteBtn().trigger('click')
    await flushPromises()
    expect(businessPostCalls()[0][1]).toMatchObject({ ids: [1], delete_files: false })

    // 勾上之后必须落到 localStorage，下次进页面还认
    settings.deleteFiles.value = true
    await flushPromises()
    expect(store.get('pb.deleteFiles')).toBe('1')

    // 记住的勾选态要真的带进下一次请求（删除后选中被清空，重新选一张）
    await wrapper.findAll('.card .pick')[0].trigger('click')
    await flushPromises()
    await deleteBtn().trigger('click')
    await flushPromises()
    expect(businessPostCalls()[1][1]).toMatchObject({ ids: [1], delete_files: true })

    confirmSpy.mockRestore()
  })

  it('灯箱里能打开「以这张图重跑」弹层', async () => {
    localStorage.setItem('pb.session.gallery', JSON.stringify({ viewerId: 2 }))
    const wrapper = await mountView()
    await flushPromises()

    const lightbox = wrapper.findComponent(Lightbox)
    expect(lightbox.props('canRerun')).toBe(true)

    lightbox.vm.$emit('rerun', { id: 2, filename: 'b.png', prompt_id: null, prompt_params: null })
    await flushPromises()

    const panel = wrapper.findComponent(PromptTrialPanel)
    expect(panel.props('open')).toBe(true)
    expect(panel.props('scope')).toBe('rerun')
    expect(panel.props('raised')).toBe(true)

    const initial = panel.props('initial') as {
      prompt: string
      workflowPath: string
      sourcePromptId: number
    }
    expect(initial.prompt).toContain('b.png')
    expect(initial.workflowPath).toBe('/wf/a.json')
    expect(initial.sourcePromptId).toBe(2)

    localStorage.setItem('pb.session.gallery', JSON.stringify({ viewerId: null }))
  })

  it('刷新后按图片 id 恢复上次打开的灯箱', async () => {
    localStorage.setItem('pb.session.gallery', JSON.stringify({ viewerId: 2 }))
    const wrapper = await mountView()
    await flushPromises()

    // mock 数据里 id=2 是第二张（下标 1）
    expect(wrapper.findComponent(Lightbox).props('index')).toBe(1)
    localStorage.setItem('pb.session.gallery', JSON.stringify({ viewerId: null }))
  })

  /**
   * 「返回图片」是 SPA 内跳转：列表还在 TanStack 缓存里，挂载瞬间 items 就是满的，
   * `watch(items)` 不会触发。回归点——不能因为数据没"变化"就把滚动位置丢掉。
   */
  it('从提示词页返回时恢复网格滚动位置（列表命中缓存）', async () => {
    const queryClient = new QueryClient()
    const first = await mountView({ queryClient })
    const grid = first.find('.grid').element as HTMLElement
    grid.scrollTop = 500
    first.unmount()

    expect(JSON.parse(store.get('pb.session.gallery') as string).scrollTop).toBe(500)

    const back = await mountView({ queryClient })
    expect((back.find('.grid').element as HTMLElement).scrollTop).toBe(500)
  })

  /**
   * 深链弹窗不能等后端：从提示词页返回时列表还在缓存里，先开灯箱再静默取最新。
   * 这里让按文件名查找的那条请求永远不返回，灯箱仍必须出现。
   */
  it('深链优先用缓存里的记录开灯箱，不等后端那一次查找', async () => {
    const queryClient = new QueryClient()
    queryClient.setQueryData(
      ['history', 1, 60, 'newest', null, '', 'all', false, false, '', '', '', '', '', ''],
      { items: baseHistoryRows(), total: 2, page: 1, page_size: 60 },
    )

    const original = vi.mocked(apiGet).getMockImplementation()
    vi.mocked(apiGet).mockImplementation(((path: string, params?: Record<string, unknown>) => {
      // 模拟服务端卡顿：按文件名查图那条永远不返回
      if (path === '/api/images' && params?.search) return new Promise(() => {})
      return original!(path, params as never)
    }) as never)

    try {
      const wrapper = await mountView({ queryClient, path: '/gallery?image=b.png' })
      await flushPromises()
      const lightbox = wrapper.findComponent(Lightbox)
      expect(lightbox.exists()).toBe(true)
      expect((lightbox.props('items') as Array<{ filename: string }>)[0].filename).toBe('b.png')
    } finally {
      vi.mocked(apiGet).mockImplementation(original as never)
    }
  })

  it('灯箱跳到提示词时带上当前图文件名，并保留灯箱以便返回', async () => {
    const wrapper = await mountView()
    await wrapper.findAll('.card')[0].trigger('click')
    await flushPromises()

    const lightbox = wrapper.findComponent(Lightbox)
    lightbox.vm.$emit('jump-to-prompt', 99)
    await flushPromises()

    // 第二个参数供提示词页「返回图片」回到这张图
    expect(wrapper.emitted('jump-to-prompt')?.[0]).toEqual([99, 'a.png'])
    // 不主动关灯箱：离开画廊时保存的会话让浏览器后退也能恢复
    expect(wrapper.findComponent(Lightbox).exists()).toBe(true)
  })

  it('灯箱打开后列表新增图片，当前图不会被挤掉', async () => {
    const wrapper = await mountView()
    await flushPromises()

    // 打开第二张（id=2 / 下标 1）
    await wrapper.findAll('.card')[1].trigger('click')
    await flushPromises()
    const lightbox = wrapper.findComponent(Lightbox)
    expect(lightbox.props('index')).toBe(1)
    expect((lightbox.props('items') as Array<{ id: number }>)[1].id).toBe(2)

    // 模拟后台刷新：出图完成 / 窗口回焦后新图插到列表最前
    historyRows.unshift({ ...baseHistoryRows()[0], id: 3, filename: 'c.png' })
    await testQueryClient!.invalidateQueries({ queryKey: ['history'] })
    await flushPromises()
    await wrapper.vm.$nextTick()

    // 网格确实刷新到了 3 张，但灯箱仍停在原来那张
    expect(wrapper.findAll('.card')).toHaveLength(3)
    const after = wrapper.findComponent(Lightbox)
    expect(after.props('index')).toBe(1)
    expect((after.props('items') as Array<{ id: number }>)[1].id).toBe(2)
  })

  it('卡片由缩略图、元信息行与操作区三段组成', async () => {
    const wrapper = await mountView()
    const card = wrapper.find('.card')

    expect(card.find('.thumb').exists()).toBe(true)
    expect(card.find('.caption .filename').exists()).toBe(true)
    expect(card.find('.caption .dim').exists()).toBe(true)
    expect(card.find('.actions .pick').exists()).toBe(true)
    expect(card.find('.actions .fav').exists()).toBe(true)
    expect(card.find('.actions .locate').exists()).toBe(true)
  })

  it('默认标准密度，可切换到紧凑档', async () => {
    const wrapper = await mountView()
    expect(wrapper.find('.cards').classes()).toContain('standard')
    expect(wrapper.find('.cards').classes()).not.toContain('compact')

    const compact = wrapper.findAll('button').find((b) => b.text() === '紧凑')!
    await compact.trigger('click')

    expect(wrapper.find('.cards').classes()).toContain('compact')
  })

  it('选中卡片后进入 picked 态并显示右上角对勾', async () => {
    const wrapper = await mountView()
    await wrapper.findAll('.card .pick')[0].trigger('click')
    await flushPromises()

    expect(wrapper.find('.card').classes()).toContain('picked')
    expect(wrapper.find('.card .check-mark').exists()).toBe(true)
  })
})
