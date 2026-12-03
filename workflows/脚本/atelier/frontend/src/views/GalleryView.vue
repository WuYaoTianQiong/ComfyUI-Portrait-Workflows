<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { useRoute, useRouter } from 'vue-router'

import Lightbox from '../components/Lightbox.vue'
import Icon from '../components/Icon.vue'
import CompareModal from '../components/CompareModal.vue'
import PromptTrialPanel from '../components/PromptTrialPanel.vue'
import BatchReplaceModal from '../components/BatchReplaceModal.vue'
import Modal from '../components/Modal.vue'
import GalleryFilterSidebar from '../components/GalleryFilterSidebar.vue'
import GalleryGrid from '../components/GalleryGrid.vue'
import ContextMenu, { type ContextMenuItem } from '../components/ContextMenu.vue'
import { apiGet, apiPost } from '../api/client'
import {
  backfillImageTaxonomy,
  batchDeleteImages,
  cleanupMissingImages,
  getImageFacets,
  listImageIds,
  listImages,
  setImageFavorite,
  setImagesRating,
  syncImagesLight,
  type ImageRating,
} from '../api/images'
import { listCategories, listTags } from '../api/taxonomy'
import { useToast } from '../composables/useToast'
import { useWorkflows } from '../composables/useWorkflows'
import { useWorkflowCaps } from '../composables/useWorkflowCaps'
import { useGenerate } from '../composables/useGenerate'
import { loadRerunInitial, type RerunInitial } from '../composables/useRerunDraft'
import { findHistoryItem } from '../composables/useImagePreview'
import { useSettings, useScopedWorkflow } from '../composables/useSettings'
import { useWorkflowQuality } from '../composables/useWorkflowQuality'
import { useWorkflowAspectRatio } from '../composables/useWorkflowAspectRatio'
import { useImageLocation } from '../composables/useImageLocation'
import { useGallerySelection } from '../composables/useGallerySelection'
import type { HistoryItem, HistoryPage, ImageFacets } from '../api/types'
import { flattenCategories } from '../utils/categories'
import { batchReplaceSegments, type ReplacementItem } from '../utils/segmentation'

import { confirmDialog, confirmDialogWithCheckbox } from '../utils/naive'
import { CONFIRM_PROMPTS } from '../utils/confirmKeys'
import { formatApiError } from '../utils/errors'
import { readSession, writeSession } from '../composables/useSessionState'

/**
 * 会话状态：筛选 / 排序 / 页码 / 滚动位置。
 *
 * 切页或刷新后回到上次看到的那一屏；`pb.gallerySidebar` 只管侧栏开合。
 */
interface GallerySession {
  page: number
  pageSize: number
  sortBy: string
  search: string
  categoryId: number | null
  selectedTags: number[]
  tagMatch: 'all' | 'any'
  onlyMissing: boolean
  /** 只看已收藏图片 */
  onlyFavorite: boolean
  source: string
  dateFacet: string
  model: string
  orientation: string
  /** 内容分级筛选（nsfw / pending / safe；空 = 全部） */
  contentRating: string
  scrollTop: number
  /** 卡片密度：紧凑 / 标准（纯展示偏好，不影响筛选与分页）。 */
  density: 'standard' | 'compact'
  /** 刷新后要恢复的灯箱图片 id（null = 灯箱当时没开）。 */
  viewerId?: number | null
}

const SESSION_KEY = 'pb.session.gallery'
const savedSession = readSession<GallerySession>(SESSION_KEY, {
  page: 1,
  pageSize: 60,
  sortBy: 'newest',
  search: '',
  categoryId: null,
  selectedTags: [],
  tagMatch: 'all',
  onlyMissing: false,
  onlyFavorite: false,
  source: '',
  dateFacet: '',
  model: '',
  orientation: '',
  contentRating: '',
  scrollTop: 0,
  density: 'standard',
  viewerId: null,
})

const pageSize = ref(savedSession.pageSize)
const sortBy = ref(savedSession.sortBy)
const page = ref(savedSession.page)
const search = ref(savedSession.search)
const categoryId = ref<number | null>(savedSession.categoryId)
const selectedTags = ref<number[]>(savedSession.selectedTags)
const tagMatch = ref<'all' | 'any'>(savedSession.tagMatch)
const onlyMissing = ref(savedSession.onlyMissing)
const onlyFavorite = ref(savedSession.onlyFavorite)

// 分面筛选（来源 / 年月 / 模型 / 方向）—— 每个维度单选，再点一次取消
const source = ref(savedSession.source)
const dateFacet = ref(savedSession.dateFacet)
const model = ref(savedSession.model)
const orientation = ref(savedSession.orientation)
// 内容分级：图片分级是派生的（图片覆盖 > 来源提示词 > 安全），只做筛选不改数据
const contentRating = ref(savedSession.contentRating)

/** 卡片密度：默认标准，紧凑档缩小列宽与间距。 */
const density = ref<'standard' | 'compact'>(savedSession.density ?? 'standard')
const skeletonCount = computed(() => (density.value === 'compact' ? 18 : 10))

function setDensity(value: 'standard' | 'compact') {
  density.value = value
}

/**
 * 侧栏折叠：低频分面不该常驻吃掉 240px，折叠状态记在本机。
 * 新键 `pb.gallery_sidebar_v1`；旧键 `pb.gallerySidebar` 只在无新键时只读回落
 * （旧键不删、不再写入，保证老用户的折叠偏好仍然生效）。
 */
const SIDEBAR_KEY = 'pb.gallery_sidebar_v1'
const LEGACY_SIDEBAR_KEY = 'pb.gallerySidebar'
const sidebarOpen = ref(true)
try {
  const saved = localStorage.getItem(SIDEBAR_KEY)
  if (saved === '1' || saved === '0') {
    sidebarOpen.value = saved === '1'
  } else {
    sidebarOpen.value = localStorage.getItem(LEGACY_SIDEBAR_KEY) !== '0'
  }
} catch {
  /* 隐私模式下保持默认展开 */
}

function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
  try {
    localStorage.setItem(SIDEBAR_KEY, sidebarOpen.value ? '1' : '0')
  } catch {
    /* 忽略 */
  }
}

/** 当前生效的筛选数量（折叠侧栏时提示用户"还有筛选在生效"）。 */
const filterBadge = computed(
  () =>
    (categoryId.value ? 1 : 0) +
    (selectedTags.value.length ? 1 : 0) +
    (source.value ? 1 : 0) +
    (dateFacet.value ? 1 : 0) +
    (model.value ? 1 : 0) +
    (orientation.value ? 1 : 0) +
    (contentRating.value ? 1 : 0) +
    (onlyMissing.value ? 1 : 0) +
    (onlyFavorite.value ? 1 : 0) +
    (search.value.trim() ? 1 : 0),
)

const queryClient = useQueryClient()

/**
 * 列表状态全部收敛成"一个缓存键"。
 *
 * 旧前端把分页/筛选/排序拆在十几个 `window._galleryXxx` 裸变量里，
 * 任何一处漏同步就是"筛选筛了、全选选到范围外"。这里键变了就重查，
 * 键没变就用缓存，不存在两边不同步的可能。
 */
const historyKey = computed(() => [
  'history',
  page.value,
  pageSize,
  sortBy.value,
  categoryId.value,
  selectedTags.value.slice().sort((a, b) => a - b).join(','),
  tagMatch.value,
  onlyMissing.value,
  onlyFavorite.value,
  search.value.trim(),
  source.value,
  dateFacet.value,
  model.value,
  orientation.value,
  contentRating.value,
])

/** 排序变了要回到第 1 页：停在第 3 页看新顺序没有意义。 */
watch(sortBy, () => {
  if (page.value !== 1) page.value = 1
})

/** 列表与「全选全部」共用的筛选参数（后者不需要分页参数）。 */
function historyFilterParams() {
  return {
    page: page.value,
    page_size: pageSize.value,
    sort: sortBy.value,
    category_id: categoryId.value ?? undefined,
    tag_ids: selectedTags.value.join(','),
    tag_match: tagMatch.value,
    missing: onlyMissing.value ? 1 : undefined,
    favorite: onlyFavorite.value ? true : undefined,
    search: search.value.trim(),
    source: source.value,
    date: dateFacet.value,
    model: model.value,
    orientation: orientation.value,
    content_rating: contentRating.value,
  }
}
/** 列表与分面共用的筛选参数（不含分面维度自身 —— 后端就是按这个口径算的）。 */
const facetScope = computed(() => ({
  search: search.value.trim(),
  category_id: categoryId.value ?? undefined,
  tag_ids: selectedTags.value.join(','),
  tag_match: tagMatch.value,
  missing: onlyMissing.value ? 1 : undefined,
  favorite: onlyFavorite.value ? true : undefined,
  content_rating: contentRating.value,
}))

const {
  data: history,
  isFetching,
  isError,
  error,
} = useQuery<HistoryPage>({
  queryKey: historyKey,
  queryFn: () => listImages(historyFilterParams()),
  // 翻页时保留上一页内容，避免整页闪烁
  placeholderData: (prev) => prev,
})

/** 分面计数：后端按「当前筛选（不含分面维度自身）」算，避免「数出来的和筛出来的对不上」。 */
const { data: facets } = useQuery<ImageFacets>({
  queryKey: computed(() => ['facets', facetScope.value]),
  queryFn: () => getImageFacets(facetScope.value),
  placeholderData: (prev) => prev,
  staleTime: 15_000,
})

const { data: tagData } = useQuery({
  queryKey: ['tags', 'image'],
  queryFn: () => listTags({ count_scope: 'image' }),
})

const { data: catData } = useQuery({
  queryKey: ['categories', 'gallery'],
  queryFn: () => listCategories({ tree: true, count_scope: 'image' }),
})

/** 收藏的乐观覆盖：点击后立即变星，请求失败再回滚；成功后以服务端返回值为准。 */
const favoriteDrafts = ref<Record<number, boolean>>({})
/** 正在提交收藏的图片 id：按钮暂时禁用（后端已幂等，这是二道保险）。 */
const favoritePending = ref<number[]>([])

/**
 * 分级的乐观覆盖：右键/批量改完立刻换角标。
 *
 * 分级是后端派生的（图片覆盖 > 来源提示词 > 安全），本地没有权威值可算，
 * 所以只保存"我刚设成什么"，等服务端列表回来再以它为准（清除时直接删键）。
 */
const ratingDrafts = ref<Record<number, string>>({})

/** 改分级时是否同步来源提示词（默认开：图片页与提示词页一套账）。 */
const RATING_SYNC_KEY = 'pb.gallery.ratingSyncPrompt'
const ratingSyncPrompt = ref(true)
try {
  ratingSyncPrompt.value = localStorage.getItem(RATING_SYNC_KEY) !== '0'
} catch {
  /* localStorage 不可用时保持默认开启 */
}

function toggleRatingSyncPrompt() {
  ratingSyncPrompt.value = !ratingSyncPrompt.value
  try {
    if (ratingSyncPrompt.value) localStorage.setItem(RATING_SYNC_KEY, '1')
    else localStorage.setItem(RATING_SYNC_KEY, '0')
  } catch {
    /* 忽略 */
  }
}

const items = computed<HistoryItem[]>(() => {
  const rows = history.value?.items ?? []
  const draftFavs = favoriteDrafts.value
  const draftRatings = ratingDrafts.value
  if (!Object.keys(draftFavs).length && !Object.keys(draftRatings).length) return rows
  return rows.map((it) => {
    let next = it
    if (draftFavs[it.id] !== undefined) next = { ...next, is_favorite: draftFavs[it.id] }
    if (draftRatings[it.id] !== undefined) next = { ...next, content_rating: draftRatings[it.id] }
    return next
  })
})
const total = computed(() => history.value?.total ?? 0)

/**
 * 深链（`/gallery?image=<文件名>`）：组合器 / 任务页点「在画廊中查看」过来。
 *
 * 不覆盖当前筛选、也不往网格里塞一张不属于本页的卡片 —— 单独取那条记录
 * 交给灯箱，取不到就提示（图还没入库）。看完关闭即回到正常画廊。
 */
const route = useRoute()
const router = useRouter()
const deepLinkItem = ref<HistoryItem | null>(null)
/**
 * 灯箱打开时的列表快照。
 *
 * 背景刷新（出图完成、窗口重新聚焦）会把新图按「最新优先」插到列表头部，
 * 灯箱按下标取图时当前图就会被挤成另一张。打开时冻结一份，保证翻页对象稳定；
 * 网格本身仍照常刷新，关闭灯箱后看到的就是最新列表。
 */
const viewerSnapshot = ref<HistoryItem[] | null>(null)
/**
 * 灯箱下标（null = 关闭）。
 *
 * 声明必须早于下面的深链 watcher：它带 `immediate`，命中缓存时会同步写这个
 * ref，晚声明就撞上暂时性死区。
 */
const lightboxIndex = ref<number | null>(null)
/** 灯箱的数据源：深链那张单图、打开时的快照，或当前网格这一页。 */
const viewerItems = computed<HistoryItem[]>(() =>
  deepLinkItem.value
    ? [deepLinkItem.value]
    : (viewerSnapshot.value ?? items.value),
)


const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))

const gridEl = ref<HTMLElement | null>(null)
let scrollSaveTimer: number | undefined

function saveSession() {
  writeSession(SESSION_KEY, {
    page: page.value,
    pageSize: pageSize.value,
    sortBy: sortBy.value,
    search: search.value,
    categoryId: categoryId.value,
    selectedTags: selectedTags.value,
    tagMatch: tagMatch.value,
    onlyMissing: onlyMissing.value,
    onlyFavorite: onlyFavorite.value,
    source: source.value,
    dateFacet: dateFacet.value,
    model: model.value,
    orientation: orientation.value,
    contentRating: contentRating.value,
    density: density.value,
    scrollTop: gridEl.value?.scrollTop ?? savedSession.scrollTop,
    viewerId:
      lightboxIndex.value !== null ? (viewerItems.value[lightboxIndex.value]?.id ?? null) : null,
  })
}

watch(
  () =>
    [
      page.value,
      pageSize.value,
      sortBy.value,
      search.value,
      categoryId.value,
      selectedTags.value.join(','),
      tagMatch.value,
      onlyMissing.value,
      onlyFavorite.value,
      source.value,
      dateFacet.value,
      model.value,
      orientation.value,
      contentRating.value,
      density.value,
    ].join('|'),
  saveSession,
)

/** 滚动很频繁，节流后再写。 */
function onGridScroll() {
  if (scrollSaveTimer) return
  scrollSaveTimer = window.setTimeout(() => {
    scrollSaveTimer = undefined
    saveSession()
  }, 300)
}

/** 图片加载完成前网格高度还会变，恢复要等这一页数据到位。 */
let scrollRestored = false
let viewerRestored = false
/** 网格还没被数据撑开时的重试次数（最多 3 帧，避免无休止地滚）。 */
let scrollRetries = 0

/**
 * 恢复网格滚动位置。
 *
 * 不能只靠 `watch(items)`：从提示词页点「← 返回图片」回来时，列表还在
 * TanStack 缓存里，挂载瞬间 `items` 就是满的（不会触发变化），后台重取回来
 * 的数据经深比较后还是同一份引用 —— watcher 一次都不跑，网格就停在最上面。
 * 所以挂载后再主动试一次，并用「赋值后真的落到位」作为成功判定。
 */
async function restoreGridScroll() {
  if (scrollRestored || !savedSession.scrollTop) return
  if (!items.value.length) return
  await nextTick()
  const el = gridEl.value
  if (!el) return
  el.scrollTop = savedSession.scrollTop
  // 高度还不够时浏览器会把 scrollTop 裁小：隔一帧再试（最多 3 次，别滚个没完）
  if (el.scrollTop < savedSession.scrollTop && scrollRetries < 3) {
    scrollRetries += 1
    requestAnimationFrame(() => void restoreGridScroll())
    return
  }
  scrollRestored = true
}

watch(items, () => {
  // 刷新后回到上次打开的那张图（按 id 找，不依赖页码下标）
  if (!viewerRestored && savedSession.viewerId) {
    viewerRestored = true
    const idx = items.value.findIndex((it) => it.id === savedSession.viewerId)
    if (idx >= 0) {
      // 与手动打开一致：冻结当时的列表，后续刷新不会换掉正在看的图
      viewerSnapshot.value = items.value.slice()
      lightboxIndex.value = idx
    } else saveSession()
  }
  void restoreGridScroll()
})

/** 暖缓存直接挂载时 `items` 不会变化，watcher 不触发，这里补一次。 */
onMounted(() => {
  void restoreGridScroll()
})

/**
 * 在已有数据里按文件名找那条记录：先看网格这一页，再扫 TanStack 缓存里任何一份列表。
 *
 * 「← 返回图片」是从提示词页 SPA 跳回来的，那张图必然还躺在刚才的列表缓存里；
 * 能直接拿到就不必等网络，灯箱可以立刻弹出。
 */
function findCachedHistoryItem(filename: string): HistoryItem | null {
  const fromGrid = items.value.find((it) => it.filename === filename)
  if (fromGrid) return fromGrid
  for (const query of queryClient.getQueryCache().getAll()) {
    const key = query.queryKey
    if (!Array.isArray(key)) continue
    if (key[0] !== 'history' && key[0] !== 'prompt-history') continue
    const page = query.state.data as HistoryPage | undefined
    const hit = page?.items?.find((it) => it.filename === filename)
    if (hit) return hit
  }
  return null
}

/**
 * 深链进来时优先展示那张图，别被会话里"上次开着的灯箱"抢走。
 *
 * 分两步：先用手上已有的记录立刻开灯箱（返回图片场景永远是命中），
 * 再去后端取一份最新记录静默替换 —— 后端的这次往返不再挡在弹窗前面，
 * 遇到服务端卡顿（列表那条 2~4s 的慢请求）也不会让用户干等。
 */
watch(
  () => route.query.image,
  async (filename) => {
    if (typeof filename !== 'string' || !filename) return
    // 用完即抹掉：否则刷新、返回都会再次触发，且没法回到普通画廊地址
    router.replace({ path: '/gallery' })

    const cached = findCachedHistoryItem(filename)
    if (cached) {
      viewerRestored = true
      deepLinkItem.value = cached
      viewerSnapshot.value = null
      lightboxIndex.value = 0
    }

    try {
      const hit = await findHistoryItem({ filename })
      if (!hit) {
        if (!cached) toast.info('这张图还没入库，暂时无法在画廊中查看')
        return
      }
      viewerRestored = true
      deepLinkItem.value = hit
      viewerSnapshot.value = null
      lightboxIndex.value = 0
    } catch (e) {
      // 缓存已经开出来了就别用报错打断；只有完全没东西可看时才提示
      if (cached) return
      toast.error(`打开图片失败：${e instanceof Error ? e.message : String(e)}`)
    }
  },
  { immediate: true },
)

/** 关闭灯箱时把深链那张单图放掉，回到正常网格。 */
function closeLightbox() {
  lightboxIndex.value = null
  deepLinkItem.value = null
  viewerSnapshot.value = null
}

onBeforeUnmount(() => {
  if (scrollSaveTimer) window.clearTimeout(scrollSaveTimer)
  saveSession()
})

// ---------------- 选择与批量操作 ----------------

const {
  selected,
  selectedCount,
  toggle: toggleSelect,
  selectAll,
  selectPage: selectAllOnPage,
  invertPage: invertPageSelection,
  clear: clearSelection,
} = useGallerySelection(() => items.value.map((it) => it.id))
const selectingAll = ref(false)

/**
 * 全选全部：跨页把当前筛选下的所有记录都选上。
 *
 * 后端 `/api/images/ids` 不分页，返回当前筛选下的全部 id —— 旧前端的"全选全部"
 * 就是这个语义，新前端之前只支持"全选本页"，批量删除时得翻页累加。
 */
async function selectAllMatching() {
  selectingAll.value = true
  try {
    const data = await listImageIds(historyFilterParams())
    selectAll(data.ids)
    if (!data.ids.length) toast.info('当前筛选下没有可选的图片')
  } catch (e) {
    toast.error(`全选失败：${e instanceof Error ? e.message : String(e)}`)
  } finally {
    selectingAll.value = false
  }
}

const deleteMutation = useMutation({
  mutationFn: (payload: { ids: number[]; deleteFiles: boolean }) =>
    batchDeleteImages(payload.ids, payload.deleteFiles),
  onSuccess: (data, payload) => {
    clearSelection()
    queryClient.invalidateQueries({ queryKey: ['history'] })
    // 删除后分面计数会变，不刷的话侧栏数字停在旧值
    queryClient.invalidateQueries({ queryKey: ['facets'] })
    // 勾了「同时删文件」但部分原图已经不在磁盘上时，明确告知实际删掉了几个
    if (payload.deleteFiles) {
      toast.info(`已删除 ${data.deleted} 条记录，清理磁盘文件 ${data.files_deleted ?? 0} 个`)
    }
  },
})

const favoriteMutation = useMutation({
  // 传显式目标值：重复点击/重试都只会把状态设成同一个值，不会被 toggle 成反状态
  mutationFn: (payload: { id: number; favorite: boolean }) =>
    setImageFavorite(payload.id, favoriteWithPrompt.value, payload.favorite),
  onMutate: ({ id, favorite }) => {
    favoriteDrafts.value = { ...favoriteDrafts.value, [id]: favorite }
    favoritePending.value = [...favoritePending.value, id]
  },
  onError: (_err, { id }) => {
    const next = { ...favoriteDrafts.value }
    delete next[id]
    favoriteDrafts.value = next
  },
  onSuccess: (data, { id }) => {
    favoriteDrafts.value = { ...favoriteDrafts.value, [id]: data.is_favorite }
    queryClient.invalidateQueries({ queryKey: ['history'] })
    queryClient.invalidateQueries({ queryKey: ['facets'] })
    if (data?.prompt_favorited) {
      queryClient.invalidateQueries({ queryKey: ['prompts'] })
      toast.success('已收藏图片，并同步收藏关联提示词')
    }
  },
  onSettled: (_data, _err, { id }) => {
    favoritePending.value = favoritePending.value.filter((x) => x !== id)
  },
})

/** 网格里点星标：按当前（可能已被乐观覆盖的）状态取目标值。 */
function favoriteImage(id: number) {
  const current = items.value.find((it) => it.id === id)?.is_favorite ?? false
  favoriteMutation.mutate({ id, favorite: !current })
}

async function batchDelete(targetIds?: number[]) {
  const ids = targetIds ?? Array.from(selected.value)
  if (!ids.length) return
  const { confirmed, checked } = await confirmDialogWithCheckbox({
    title: '删除图片记录',
    content: `确定删除选中的 ${ids.length} 张图片记录吗？`,
    checkboxLabel: '同时删除磁盘上的原图文件（不可恢复）',
    // 勾选态跨弹窗记忆：上次勾过就默认勾上（见 useSettings.deleteFiles）
    defaultChecked: deleteFiles.value,
    positiveText: '删除',
    negativeText: '取消',
  })
  // 无论确认还是取消，都记住这次的选择，下次打开还是这个样子
  deleteFiles.value = checked
  if (!confirmed) return
  deleteMutation.mutate({ ids, deleteFiles: checked })
}

function batchDownload() {
  const targets = items.value.filter((it) => selected.value.has(it.id))
  if (!targets.length) return
  // 浏览器对并发下载有限制，逐个触发并留间隔
  targets.forEach((item, i) => {
    setTimeout(() => window.open(`/api/images/${item.id}/download`, '_blank'), i * 400)
  })
}

// ---------------- 灯箱 ----------------


/**
 * 多图对比：选中 2~4 张后打开对比弹层。
 *
 * 上限 4 张是旧版沿用的限制 —— 再多就没法看了，用户也不需要。
 */
const compareOpen = ref(false)

const compareItems = computed<HistoryItem[]>(() =>
  items.value.filter((it) => selected.value.has(it.id)),
)

function openCompare() {
  if (selected.value.size < 2) {
    toast.info('至少选择 2 张图片才能对比')
    return
  }
  if (selected.value.size > 4) {
    toast.error('对比最多只能选择 4 张图片，请取消部分选择')
    return
  }
  compareOpen.value = true
}

/**
 * 用这张图的提示词重新出图（旧版灯箱里的 🔄）。
 *
 * 走统一的出图入口 useGenerate.run —— 同样的工作流/画质/画幅设置，
 * 进度照旧用 SSE 跟踪。
 */
const {
  workflowPath: pageWorkflowPath,
  orientation: outOrientation,
  deleteFiles,
  outputSubfolder,
  favoriteWithPrompt,
} = useSettings()
/**
 * 画廊自己一份工作流：和提示词页各记各的，别把页面上选的那一个改掉。
 * 自己那份还没选过时沿用提示词页的选择（只读）——画廊本身没有工作流选择器，
 * 首次进来不该直接落到「后端默认流」：历史上那是一份要喂图的编辑流，
 * 用它替换碎片出图会因缺图被 ComfyUI 整批拒绝。
 */
const workflowPath = useScopedWorkflow(() => 'gallery', () => pageWorkflowPath.value)
const quality = useWorkflowQuality(workflowPath, 'gallery')
const aspectRatio = useWorkflowAspectRatio(workflowPath, 'gallery')
const { revealImage } = useImageLocation()
/** 出图提交：单任务订阅 —— `run` / `runText` 都跟踪到终态，busy 期间按钮转圈、防连点。 */
const { run, runText, busy: regenerating, error: generateError } = useGenerate()

/**
 * 用这张图的提示词和当前工作流再抽一张。
 *
 * 明确不承诺复现原图：
 * - 有 `prompt_id` → `/api/runs`，seed 传 0（后端视为未指定并随机）；
 * - 没有 `prompt_id`（试跑/同步图）→ 用 `prompt_params.prompt` 走 `/api/runs/text`，
 *   seed 传 null 同样随机。
 * 原实现会在试跑图上沿用原 seed，导致“再出一张”和原图几乎一样。
 */
async function regenerate(target: HistoryItem) {
  const params = (target.prompt_params ?? {}) as Record<string, unknown>
  try {
    if (target.prompt_id) {
      await run(target.prompt_id, {
        workflowPath: workflowPath.value,
        quality: caps.value.quality ? quality.value : '1.0x',
        orientation: caps.value.orientation ? outOrientation.value : 'keep',
        aspectRatio: aspectRatio.value || defaultRatio.value,
        seed: 0,
      })
    } else if (typeof params.prompt === 'string' && params.prompt.trim()) {
      await runText({
        prompt: params.prompt,
        negative_prompt: typeof params.negative_prompt === 'string' ? params.negative_prompt : '',
        seed: null,
        workflowPath: workflowPath.value,
        quality: caps.value.quality ? quality.value : '1.0x',
        orientation: caps.value.orientation ? outOrientation.value : 'keep',
        aspectRatio: aspectRatio.value || defaultRatio.value,
      })
    } else {
      toast.error('这张图没有可复用的出图参数')
      return
    }
    // 提交完才关灯箱：期间按钮转圈，关掉后也有 toast，不会出现"点了没反应"
    if (generateError.value) toast.error(`提交失败：${generateError.value}`)
    else toast.success('已提交再抽一张，可在「任务」页看进度')
  } finally {
    closeLightbox()
  }
}
/** 画廊向上层抛的事件：跨页跳转（跳到提示词）。 */
const emit = defineEmits<{
  (e: 'jump-to-prompt', promptId: number, returnImage?: string): void
}>()

/**
 * 从灯箱跳到提示词。
 *
 * 带上当前图的文件名，提示词页才能提供「返回图片」并回到这张图；
 * 不主动关灯箱 —— 离开时保存的会话让浏览器后退也能恢复同一张图。
 */
function jumpToPrompt(promptId: number) {
  const current = lightboxIndex.value !== null ? viewerItems.value[lightboxIndex.value] : null
  emit('jump-to-prompt', promptId, current?.filename ?? '')
}

// ---------------- 以这张图为模板重跑 ----------------

const trialRerunOpen = ref(false)
const rerunInitial = ref<RerunInitial | null>(null)

/**
 * 用这张图的参数打开「临时试跑」弹窗（scope=rerun）。
 *
 * 每次打开都重新读取初值，不复用上一张图的结果，避免换图后参数串台。
 * 灯箱保持打开，关掉弹窗就回到原图。
 */
async function openRerun(target: HistoryItem) {
  try {
    rerunInitial.value = await loadRerunInitial(target)
    trialRerunOpen.value = true
  } catch (e) {
    toast.error(`读取这张图的参数失败：${formatApiError(e)}`)
  }
}

// ---------------- 替换碎片重跑 ----------------

/** 免弹窗设置：全局一套（替换清单 + 工作流 + 画质 / 比例），与提示词页隔离。 */
interface ReplaceRerunConfig {
  replacements: ReplacementItem[]
  workflowPath: string
  quality: string
  aspectRatio: string
}

const QUICK_REPLACE_KEY = 'pb.gallery.replaceRerun'
const quickReplaceEnabled = ref(false)
try {
  quickReplaceEnabled.value =
    localStorage.getItem(`${QUICK_REPLACE_KEY}.enabled`) === '1'
} catch {
  /* localStorage 不可用时按关闭处理 */
}

const replaceModalOpen = ref(false)
const replaceTarget = ref<HistoryItem | null>(null)
const replaceJobId = ref<number | null>(null)
/** 一键重跑用队列模式：提交请求返回即放行，可以连续重跑多张。 */
const {
  runBatchReplace: runReplaceBatch,
  busy: replaceSubmitting,
  error: replaceError,
} = useGenerate('', { queue: true })

function readQuickReplaceConfig(): ReplaceRerunConfig | null {
  try {
    const raw = localStorage.getItem(`${QUICK_REPLACE_KEY}.config`)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<ReplaceRerunConfig>
    if (!Array.isArray(parsed.replacements)) return null
    const replacements = parsed.replacements
      .filter(
        (row): row is ReplacementItem =>
          !!row &&
          typeof row.type === 'string' &&
          !!row.type &&
          typeof row.content === 'string' &&
          !!row.content.trim(),
      )
      .map((row) => ({
        type: row.type,
        content: row.content,
        missing: row.missing === 'append' ? ('append' as const) : ('skip' as const),
      }))
    return {
      replacements,
      workflowPath: typeof parsed.workflowPath === 'string' ? parsed.workflowPath : '',
      quality: typeof parsed.quality === 'string' ? parsed.quality : '',
      aspectRatio: typeof parsed.aspectRatio === 'string' ? parsed.aspectRatio : '',
    }
  } catch {
    return null
  }
}

function writeQuickReplaceConfig(config: ReplaceRerunConfig) {
  try {
    localStorage.setItem(`${QUICK_REPLACE_KEY}.config`, JSON.stringify(config))
  } catch {
    /* localStorage 不可用时忽略 */
  }
}

function setQuickReplaceEnabled(value: boolean) {
  quickReplaceEnabled.value = value
  try {
    if (value) localStorage.setItem(`${QUICK_REPLACE_KEY}.enabled`, '1')
    else localStorage.removeItem(`${QUICK_REPLACE_KEY}.enabled`)
  } catch {
    /* localStorage 不可用时忽略 */
  }
}

/** 图片可用的提示词 id：直接关联优先，其次替换产物保留的源提示词。 */
function replacePromptIdOf(target: HistoryItem | null): number | null {
  if (!target) return null
  const direct = Number(target.prompt_id ?? 0)
  if (Number.isFinite(direct) && direct > 0) return direct
  const params = (target.prompt_params ?? {}) as Record<string, unknown>
  const source = Number(params.source_prompt_id ?? 0)
  return Number.isFinite(source) && source > 0 ? source : null
}

/** 弹窗头部展示用的提示词名：替换产物只有快照里的 source_prompt_name。 */
function replacePromptNameOf(target: HistoryItem | null): string {
  if (!target) return ''
  if (target.prompt_name) return target.prompt_name
  const params = (target.prompt_params ?? {}) as Record<string, unknown>
  return typeof params.source_prompt_name === 'string' ? params.source_prompt_name : ''
}

function openReplaceSettings(target: HistoryItem) {
  replaceTarget.value = target
  replaceJobId.value = null
  replaceModalOpen.value = true
}

/** 工具栏普通点击：免弹窗开启就直接跑，0 配置也跑（原提示词 + 当前工作流）。 */
function openReplaceRerun(target: HistoryItem) {
  if (!replacePromptIdOf(target)) {
    toast.info('这张图没有关联提示词，无法按替换设置重跑')
    return
  }
  if (!quickReplaceEnabled.value) {
    openReplaceSettings(target)
    return
  }
  // 没保存过设置也别拦：空清单 = 不做替换，沿用当前工作流即可出图
  const config = readQuickReplaceConfig() ?? {
    replacements: [],
    workflowPath: workflowPath.value,
    quality: '',
    aspectRatio: '',
  }
  void quickReplace(target, config)
}

function onQuickReplaceConfig(config: ReplaceRerunConfig) {
  writeQuickReplaceConfig(config)
}

/** 随机种子：连续点击每次都能出不同的图。 */
function randomSeed(): number {
  return Math.floor(Math.random() * (2 ** 32 - 2)) + 1
}

async function quickReplace(target: HistoryItem, config: ReplaceRerunConfig) {
  const promptId = replacePromptIdOf(target)
  if (!promptId) return
  // 设置里没存工作流就用画廊当前选的，别因为"0 配置"把人拦在门外
  const wfPath = config.workflowPath || workflowPath.value
  if (!wfPath) {
    toast.error('还没有选工作流，请先在画廊选一个')
    openReplaceSettings(target)
    return
  }
  try {
    const detail = await apiGet<{ prompt?: string }>(`/api/prompts/${promptId}`)
    const text = typeof detail?.prompt === 'string' ? detail.prompt : ''
    if (!text.trim()) {
      toast.error('读取提示词正文失败，无法重跑')
      return
    }
    // 空清单 = 原提示词直接出图；有清单才走替换，没命中也退回原文而不是报错
    let finalText = text
    if (config.replacements.length) {
      const outcomes = await batchReplaceSegments([{ id: promptId, text }], config.replacements)
      const replaced = outcomes.get(promptId)?.replaced
      if (replaced !== null && replaced !== undefined) finalText = replaced
    }
    const sameWorkflow = wfPath === workflowPath.value
    const jobId = await runReplaceBatch(
      [{ promptId, seed: randomSeed(), promptOverride: finalText }],
      {
        workflowPath: wfPath,
        quality: config.quality || '1.0x',
        orientation: sameWorkflow && caps.value.orientation ? outOrientation.value : 'keep',
        aspectRatio:
          config.aspectRatio || (sameWorkflow ? aspectRatio.value || defaultRatio.value : ''),
        title: '按替换设置重跑',
      },
    )
    if (jobId) toast.success('已提交重跑，可在「任务」页看进度')
    else toast.error(replaceError.value || '提交失败，请检查工作流设置')
  } catch (e) {
    toast.error(`重跑失败：${formatApiError(e)}`)
  }
}

async function onReplaceSubmit(payload: {
  types: string[]
  workflowPath: string
  quality?: string
  aspectRatio?: string
  items: Array<{ promptId: number; seed: number | null; promptOverride: string }>
}) {
  if (!payload.workflowPath) {
    toast.error('请先选择工作流')
    return
  }
  if (!payload.items.length) return
  // 弹窗里可能临时换了工作流：能力按它判断，别拿画廊自己那一个的 caps 套
  const wfCaps = allWorkflows.value.find((w) => w.path === payload.workflowPath)?.caps
  const jobId = await runReplaceBatch(payload.items, {
    workflowPath: payload.workflowPath,
    quality: payload.quality || '1.0x',
    orientation: (wfCaps ?? caps.value).orientation ? outOrientation.value : 'keep',
    aspectRatio: payload.aspectRatio || defaultRatio.value,
    title: '替换碎片出图',
  })
  if (jobId) {
    // 弹窗不关：切到「任务与结果」页签，继续看进度与出图
    replaceJobId.value = jobId
    toast.success('已提交替换任务')
  } else {
    toast.error(replaceError.value || '提交失败，请检查工作流设置')
  }
}

/**
 * 批量给选中的图片打标签 / 分类（旧版 bulkAddTag / bulkAddCategory）。
 *
 * 后端只有单张的关联端点（`/api/images/{id}/tags/{tag_id}`），批量就是循环调用；
 * 逐张独立处理，某张失败不影响其它。
 */
const bulkOpen = ref(false)
const bulkTagId = ref<number | null>(null)
const bulkCatId = ref<number | null>(null)
/** '' = 还没选；`clear` = 清除覆盖（与"没选"区分开，下拉才能表达四种动作） */
const bulkRating = ref<'nsfw' | 'pending' | 'safe' | 'clear' | ''>('')
const bulkBusy = ref(false)

const { data: bulkTags } = useQuery({
  queryKey: ['tags', 'bulk'],
  queryFn: () => listTags({ count_scope: 'image' }),
  enabled: computed(() => bulkOpen.value),
})

const { data: bulkCats } = useQuery({
  queryKey: ['categories', 'bulk'],
  queryFn: () => listCategories({ tree: true }),
  enabled: computed(() => bulkOpen.value),
})

const bulkCatList = computed(() => flattenCategories(bulkCats.value?.categories))


/** 批量投喂工作流用：要套哪个工作流。 */
const bulkWf = ref('')

/**
 * 批量把选中的图片投喂给工作流处理（超分 / 重绘等）。
 *
 * 与灯箱里的单张投喂同一个端点 `/api/images/{id}/process`，只是循环调用。
 */
async function applyProcess() {
  if (!bulkWf.value) {
    toast.error('请先选择工作流')
    return
  }
  await applyBulk('/api/images/{id}/process', '处理', {
    workflow_path: bulkWf.value,
    output_subfolder: outputSubfolder.value,
  })
}

/**
 * 批量继承来源分类：把图片对应提示词上的标签/分类继承过来。
 *
 * 同步进来的图片常常没有分类/标签（prompt_id 是空的），继承不了 ——
 * 这种图点了会返回 0，正常。
 */
async function applyInherit() {
  await applyBulk('/api/images/{id}/inherit', '继承分类')
}

/** 一次性给全库缺分类/标签的图片补齐。 */
async function backfillTaxonomy() {
  const ok = await confirmDialog({
    title: '补齐分类 / 标签',
    content: '为所有缺少分类/标签的图片补齐（一次性全库操作，可能要跑一会儿）。继续？',
    positiveText: '开始',
    negativeText: '取消',
    rememberKey: CONFIRM_PROMPTS.backfillTaxonomy.key,
  })
  if (!ok) return
  try {
    const result = await backfillImageTaxonomy()
    toast.success(`已补齐 ${result.backfilled} 张图片的分类/标签`)
    queryClient.invalidateQueries({ queryKey: ['history'] })
    queryClient.invalidateQueries({ queryKey: ['tags'] })
    queryClient.invalidateQueries({ queryKey: ['categories'] })
  } catch (e) {
    toast.error(`补齐失败：${e instanceof Error ? e.message : String(e)}`)
  }
}
async function applyBulkTag() {
  if (!bulkTagId.value) return
  await applyBulk(`/api/images/{id}/tags/${bulkTagId.value}`, '标签')
}

async function applyBulkCat() {
  if (!bulkCatId.value) return
  await applyBulk(`/api/images/{id}/categories/${bulkCatId.value}`, '分类')
}

// ---------------- 内容分级（右键菜单 / 批量条） ----------------

/** 提交中标记：分级写入是"一次请求写一批"，连点会写出互相覆盖的多笔。 */
const ratingBusy = ref(false)

/**
 * 右击的那张图若在已选集合里，命令作用于整批。
 *
 * 资源管理器 / 图库的通行惯例：先框选、再右击其中一张、批量操作。
 * 没选中时只影响这一张，不会莫名其妙改到别的图上。
 */
function ratingTargets(item: HistoryItem): number[] {
  return selected.value.has(item.id) ? Array.from(selected.value) : [item.id]
}

function ratingLabel(rating: ImageRating): string {
  if (rating === 'nsfw') return '18+'
  if (rating === 'pending') return '待确认'
  if (rating === 'safe') return '安全'
  return '未标记'
}

/**
 * 把一批图设成某个分级（`''` = 清除覆盖，回落到派生口径）。
 *
 * 后端会顺手把同一分级写给来源提示词（`ratingSyncPrompt` 控制），
 * 所以提示词页、安全模式、以后新出的图看到的都是同一个结论。
 */
async function applyRating(ids: number[], rating: ImageRating) {
  if (!ids.length || ratingBusy.value) return
  ratingBusy.value = true
  // 记下改前的值，失败时整体回滚（成功则等列表刷新后以服务端为准）
  const previous = new Map<number, string | undefined>()
  for (const id of ids) previous.set(id, ratingDrafts.value[id])
  const drafts = { ...ratingDrafts.value }
  for (const id of ids) drafts[id] = rating
  ratingDrafts.value = drafts
  try {
    const res = await setImagesRating(ids, rating, ratingSyncPrompt.value)
    const scope = ids.length > 1 ? ` ${ids.length} 张图片` : '这张图片'
    const tail = res.prompts_updated ? `，同步 ${res.prompts_updated} 条提示词` : ''
    if (rating === '') {
      toast.success(`已清除${scope}的分级覆盖${tail}`)
      // 清除后是后端算出来的派生值，本地推不出来：删掉草稿让列表回填
      const cleaned = { ...ratingDrafts.value }
      for (const id of ids) delete cleaned[id]
      ratingDrafts.value = cleaned
    } else {
      toast.success(`已把${scope}标为${ratingLabel(rating)}${tail}`)
    }
    queryClient.invalidateQueries({ queryKey: ['history'] })
    queryClient.invalidateQueries({ queryKey: ['facets'] })
    // 提示词分级跟着变了：不刷提示词页，那边会停在旧角标上
    queryClient.invalidateQueries({ queryKey: ['prompts'] })
  } catch (e) {
    const rolled = { ...ratingDrafts.value }
    for (const [id, prev] of previous) {
      if (prev === undefined) delete rolled[id]
      else rolled[id] = prev
    }
    ratingDrafts.value = rolled
    toast.error(`分级设置失败：${formatApiError(e)}`)
  } finally {
    ratingBusy.value = false
  }
}

/** 批量条：直接对当前选中生效，不用再开面板。 */
function applySelectionRating(rating: ImageRating) {
  void applyRating(Array.from(selected.value), rating)
}

/** 批量面板里的分级：下拉选完点按钮再提交（`clear` 映射成空串）。 */
async function applyBulkRating() {
  const choice = bulkRating.value
  const ids = Array.from(selected.value)
  if (!choice || !ids.length) return
  bulkBusy.value = true
  try {
    await applyRating(ids, choice === 'clear' ? '' : choice)
    bulkRating.value = ''
    bulkOpen.value = false
  } finally {
    bulkBusy.value = false
  }
}

// ---------------- 右键菜单 ----------------

interface ContextTarget {
  item: HistoryItem
  index: number
  x: number
  y: number
}

const ctxMenu = ref<ContextTarget | null>(null)

function openContextMenu(payload: ContextTarget) {
  ctxMenu.value = payload
}

function closeContextMenu() {
  ctxMenu.value = null
}

const ctxMenuTitle = computed(() => {
  const ctx = ctxMenu.value
  if (!ctx) return ''
  const count = ratingTargets(ctx.item).length
  return count > 1 ? `已选 ${count} 张 · 命令作用于整批` : ctx.item.filename
})

/** 分级条目右侧的说明：让人一眼看出"这一下会改几张、要不要动提示词"。 */
const ctxRatingHint = computed(() => {
  const ctx = ctxMenu.value
  if (!ctx) return ''
  const count = ratingTargets(ctx.item).length
  const scope = count > 1 ? `${count} 张` : ''
  const sync = ratingSyncPrompt.value ? '同步提示词' : '仅图片'
  return scope ? `${scope} · ${sync}` : sync
})

const ctxMenuItems = computed<ContextMenuItem[]>(() => {
  const ctx = ctxMenu.value
  if (!ctx) return []
  const targets = ratingTargets(ctx.item)
  const current = ratingDrafts.value[ctx.item.id] ?? ctx.item.content_rating
  const selectedHere = selected.value.has(ctx.item.id)
  return [
    { key: 'rating:nsfw', label: '标为 18+', hint: ctxRatingHint.value, checked: current === 'nsfw' },
    {
      key: 'rating:pending',
      label: '标为待确认',
      hint: ctxRatingHint.value,
      checked: current === 'pending',
    },
    { key: 'rating:safe', label: '标为安全', hint: ctxRatingHint.value, checked: current === 'safe' },
    {
      key: 'rating:clear',
      label: '清除分级覆盖',
      hint: '回落提示词 / 关键词',
      separatorBefore: true,
    },
    { key: 'open', label: '在灯箱中打开', separatorBefore: true },
    { key: 'select', label: selectedHere ? '取消选择这张' : '选择这张' },
    { key: 'favorite', label: ctx.item.is_favorite ? '取消收藏' : '收藏' },
    { key: 'locate', label: '在资源管理器中定位' },
    { key: 'copy-name', label: '复制文件名' },
    {
      key: 'delete',
      label: targets.length > 1 ? `删除选中的 ${targets.length} 张` : '删除这张',
      danger: true,
      separatorBefore: true,
    },
  ]
})

function onContextSelect(key: string) {
  const ctx = ctxMenu.value
  if (!ctx) return
  const targets = ratingTargets(ctx.item)
  if (key.startsWith('rating:')) {
    const value = key.slice('rating:'.length)
    void applyRating(targets, (value === 'clear' ? '' : value) as ImageRating)
    return
  }
  if (key === 'open') openLightbox(ctx.index)
  else if (key === 'select') toggleSelect(ctx.item.id)
  else if (key === 'favorite') favoriteImage(ctx.item.id)
  else if (key === 'locate') void revealImage(ctx.item)
  else if (key === 'copy-name') void copyFilename(ctx.item.filename)
  else if (key === 'delete') void batchDelete(targets)
}

async function applyBulk(pathTemplate: string, label: string, body?: Record<string, unknown>) {
  bulkBusy.value = true
  const ids = Array.from(selected.value)
  let ok = 0
  let failed = 0
  for (const id of ids) {
    try {
      await apiPost(pathTemplate.replace('{id}', String(id)), body)
      ok++
    } catch {
      failed++
    }
  }
  bulkBusy.value = false
  bulkOpen.value = false
  bulkTagId.value = null
  bulkCatId.value = null
  if (failed) {
    toast.error(`已给 ${ok} 张图片打上${label}，${failed} 张失败`)
  } else {
    toast.success(`已给 ${ok} 张图片打上${label}`)
  }
  queryClient.invalidateQueries({ queryKey: ['history'] })
}
// 打开/关闭灯箱都写进会话，刷新后按 id 恢复（ref 在深链 watcher 之前已声明）
watch(lightboxIndex, saveSession)
/** 灯箱里要能直接选工作流（投喂给工作流处理）。 */
const { workflows, allWorkflows } = useWorkflows(workflowPath)
/**
 * 自愈：早先版本会把「后端默认流」写进画廊这份记忆，而它可能是一份要喂图的
 * 编辑流 —— 画廊只会按提示词出图（再抽一张 / 替换碎片），选中它必然缺图。
 * 只清一次（清空后自动回落到提示词页那份），之后以用户的显式选择为准。
 */
let galleryWorkflowHealed = false
watch(
  allWorkflows,
  (list) => {
    if (galleryWorkflowHealed || !list.length) return
    galleryWorkflowHealed = true
    const row = list.find((w) => w.path === workflowPath.value)
    if (row && (Number(row.image_slots) || 0) > 0) workflowPath.value = ''
  },
  { immediate: true },
)
/** 重跑用的是画廊自己记的工作流；不支持画质/横竖时不发无效参数。 */
const { caps, defaultRatio } = useWorkflowCaps(workflowPath, allWorkflows, aspectRatio)
const lightboxOpen = computed(() => lightboxIndex.value !== null)

function openLightbox(index: number) {
  deepLinkItem.value = null
  // 冻结打开时的列表：背景刷新新增图片也不会把当前图换掉
  viewerSnapshot.value = items.value.slice()
  lightboxIndex.value = index
}

// ---------------- 筛选 ----------------

function toggleTag(id: number) {
  const idx = selectedTags.value.indexOf(id)
  if (idx >= 0) selectedTags.value.splice(idx, 1)
  else selectedTags.value.push(id)
  page.value = 1
}

function setTagMatch(mode: 'all' | 'any') {
  if (tagMatch.value === mode) return
  tagMatch.value = mode
  page.value = 1
}

function toggleMissing() {
  onlyMissing.value = !onlyMissing.value
  page.value = 1
}

/** 只看已收藏图片：与「只看文件缺失」并列的状态筛选。 */
function toggleFavoriteFilter() {
  onlyFavorite.value = !onlyFavorite.value
  page.value = 1
}

/** 收藏图片时是否同步收藏关联提示词（持久化到本机设置）。 */
function toggleFavoriteWithPrompt() {
  favoriteWithPrompt.value = !favoriteWithPrompt.value
}

// ---------------- 清理失效 ----------------

const toast = useToast()

const syncing = ref(false)

/**
 * 扫描本地 output 目录，把新图补进库。
 *
 * 页面加载/点刷新时各跑一次增量扫描：新图不再需要等后台每 30 秒的定时同步。
 * 只有确实新增了记录才重拉列表，避免每次进画廊都多一次请求。
 *
 * `force=true`（「重新扫描」）绕过后端 20 秒节流：一次真扫要拉 ComfyUI 的
 * /history（约 1.2s），连点刷新没必要每次都问，所以默认走节流。
 */
async function syncNewImages(showToast = false, force = false) {
  if (syncing.value) return
  syncing.value = true
  try {
    const result = await syncImagesLight(force)
    if (result.added > 0) {
      // 手动刷新发现新图时回到第 1 页，否则用户停在旧页码看不到它们
      if (showToast && page.value !== 1) page.value = 1
      queryClient.invalidateQueries({ queryKey: ['history'] })
      queryClient.invalidateQueries({ queryKey: ['facets'] })
      if (showToast) toast.success(`发现 ${result.added} 张新图`)
    } else if (showToast) {
      if (result.busy) toast.info('后台正在扫描，请稍后再试')
      else if (result.throttled) toast.info('刚刚才扫过，已直接返回；点「重新扫描」可强制再扫')
      else toast.info('没有发现新图')
    }
  } catch (e) {
    if (showToast) {
      toast.error(`刷新失败：${e instanceof Error ? e.message : String(e)}`)
    }
  } finally {
    syncing.value = false
  }
}

onMounted(() => {
  void syncNewImages(false)
})

/** 图片文件名点击复制。 */
async function copyFilename(name: string) {
  try {
    await navigator.clipboard.writeText(name)
    toast.success('已复制文件名')
  } catch {
    toast.error('复制失败（浏览器拒绝了剪贴板访问）')
  }
}
const cleaning = ref(false)

/**
 * 清理范围 = 当前筛选，但**刻意不传 missing**。
 *
 * 「只看文件缺失」是"看待清理的清单"，不是"清理范围"；带上它预览恒为 0，
 * 用户会以为功能坏了。
 */
function cleanupScope() {
  return {
    search: search.value.trim(),
    tag_ids: selectedTags.value.join(','),
    tag_match: tagMatch.value,
  }
}

/**
 * 两段式：先预览再执行。
 *
 * 后端默认 dry_run，只返回"将清理多少条 + 样本"，不写库；执行要显式带
 * dry_run=false&confirm=true。缺失占比过半时后端会熔断拒绝（路径解析异常时
 * 一键清空整库是历史事故的根源）。
 */
async function cleanupMissing() {
  if (cleaning.value) return
  cleaning.value = true
  try {
    const preview = await cleanupMissingImages(cleanupScope(), { dryRun: true })

    if (preview.guarded) {
      // 熔断说明缺失占比过半：可能是路径异常，也可能是图真的被删了。
      // 给一次显式强制清理的机会，但必须二次确认，且仍只软删记录。
      const sampleLines = preview.samples
        .slice(0, 5)
        .map((s) => `  · ${s.subfolder ? s.subfolder + '/' : ''}${s.filename}`)
        .join('\n')
      const forceOk = await confirmDialog({
        title: '熔断：缺失比例过高',
        content:
          `扫描 ${preview.total} 条记录，其中 ${preview.will_clean} 条找不到文件，已阻止清理。\n\n` +
          `${sampleLines}${preview.will_clean > 5 ? `\n  … 另有 ${preview.will_clean - 5} 条` : ''}\n\n` +
          '请先确认 ComfyUI output 目录可访问、这些图确实已不在磁盘上。\n' +
          '强制清理只会把这些记录标记为已删除，不动磁盘文件。确认继续？',
        positiveText: '强制清理',
        negativeText: '取消',
      })
      if (!forceOk) return

      const forced = await cleanupMissingImages(cleanupScope(), {
        dryRun: false,
        force: true,
      })
      if (!forced.success) {
        toast.error(forced.message || '强制清理未执行')
        return
      }
      toast.success(
        `已清理 ${forced.cleaned ?? 0} 条失效记录（共扫描 ${forced.total} 条）`,
      )
      queryClient.invalidateQueries({ queryKey: ['history'] })
      return
    }
    if (!preview.will_clean) {
      toast.info(`扫描 ${preview.total} 条记录，文件均存在，无需清理`)
      return
    }

    const samples = preview.samples
      .map((s) => `  · ${s.subfolder ? s.subfolder + '/' : ''}${s.filename}`)
      .join('\n')
    const more = preview.will_clean > 10 ? `\n  … 另有 ${preview.will_clean - 10} 条` : ''
    const allMissing = preview.total > 0 && preview.will_clean === preview.total
    const warn = allMissing
      ? '\n\n⚠ 当前筛选下的记录会【全部】失效，请先确认 ComfyUI output 目录可正常访问。'
      : ''

    const ok = await confirmDialog({
      title: '清理失效记录',
      content:
        `扫描 ${preview.total} 条记录，其中 ${preview.will_clean} 条的文件已不存在：\n\n` +
        `${samples}${more}${warn}` +
        '\n\n这一步只把记录标记为已删除，不动磁盘文件。确认继续？',
      positiveText: '清理',
      negativeText: '取消',
    })
    if (!ok) return

    const data = await cleanupMissingImages(cleanupScope(), { dryRun: false })
    if (!data.success) {
      toast.error(data.message || '清理未执行')
      return
    }
    toast.success(`已清理 ${data.cleaned ?? 0} 条失效记录（共扫描 ${data.total} 条）`)
    queryClient.invalidateQueries({ queryKey: ['history'] })
  } catch (e) {
    toast.error(`清理失败：${e instanceof Error ? e.message : String(e)}`)
  } finally {
    cleaning.value = false
  }
}

function toggleFacet(key: 'source' | 'date' | 'model' | 'orientation', value: string) {
  const targets = { source, date: dateFacet, model, orientation }
  const target = targets[key]
  target.value = target.value === value ? '' : value
  page.value = 1
}

function onCategoryChange(value: number | null) {
  categoryId.value = value
  page.value = 1
  clearSelection()
}
function clearFilters() {
  selectedTags.value = []
  categoryId.value = null
  tagMatch.value = 'all'
  onlyMissing.value = false
  onlyFavorite.value = false
  search.value = ''
  contentRating.value = ''
  page.value = 1
}
</script>

<template>
  <div class="gallery">
    <GalleryFilterSidebar
      :open="sidebarOpen"
      :filter-badge="filterBadge"
      :total="total"
      :categories="catData?.categories"
      :category-id="categoryId"
      :tags="tagData?.tags ?? []"
      :selected-tags="selectedTags"
      :tag-match="tagMatch"
      :only-missing="onlyMissing"
      :only-favorite="onlyFavorite"
      :facets="facets"
      :source="source"
      :date-facet="dateFacet"
      :model="model"
      :orientation="orientation"
      @toggle-sidebar="toggleSidebar"
      @select-category="onCategoryChange"
      @toggle-tag="toggleTag"
      @update:tag-match="setTagMatch"
      @toggle-missing="toggleMissing"
      @toggle-favorite="toggleFavoriteFilter"
      @clear-tags="selectedTags = []; page = 1"
      @clear-filters="clearFilters"
      @toggle-facet="toggleFacet"
    />

    <section class="main">
      <div class="toolbar">
        <button
          class="btn btn-sm"
          :class="{ on: sidebarOpen }"
          :title="sidebarOpen ? '收起筛选侧栏' : '展开筛选侧栏'"
          @click="toggleSidebar"
        >
          ☰ 筛选<span v-if="!sidebarOpen && filterBadge"> · {{ filterBadge }}</span>
        </button>
        <input
          v-model="search"
          class="search"
          type="search"
          placeholder="搜索文件名 / 提示词名称…"
          @input="page = 1"
        />
        <span class="count">
          共 <b>{{ total }}</b> 张
          <span v-if="isFetching" class="fetching">加载中…</span>
        </span>
        <span class="spacer" />
        <div class="density" role="group" aria-label="卡片密度">
          <button
            class="btn btn-sm"
            :class="{ active: density === 'compact' }"
            title="紧凑排列（更多列）"
            @click="setDensity('compact')"
          >
            紧凑
          </button>
          <button
            class="btn btn-sm"
            :class="{ active: density === 'standard' }"
            title="标准排列"
            @click="setDensity('standard')"
          >
            标准
          </button>
        </div>
        <button
          class="btn btn-sm"
          :disabled="syncing"
          title="扫描本地 output 目录，加载新图（20 秒内重复点会直接用上次结果）"
          @click="syncNewImages(true)"
        >
          {{ syncing ? '刷新中…' : '刷新' }}
        </button>
        <button
          class="btn btn-sm"
          :disabled="syncing"
          title="跳过节流，立即重新扫描磁盘与 ComfyUI 历史"
          @click="syncNewImages(true, true)"
        >
          重新扫描
        </button>
        <select
          v-model="contentRating"
          class="mini-select"
          title="内容分级：继承来源提示词，可在批量面板里单张/批量改"
          @change="page = 1"
        >
          <option value="">全部分级</option>
          <option value="safe">安全</option>
          <option value="pending">待确认</option>
          <option value="nsfw">18+</option>
        </select>
        <button
          class="btn btn-sm"
          :class="{ active: favoriteWithPrompt }"
          :aria-pressed="favoriteWithPrompt"
          :title="favoriteWithPrompt ? '收藏图片时会同步收藏关联提示词（点击关闭）' : '收藏图片时同时收藏关联提示词（记住选择）'"
          @click="toggleFavoriteWithPrompt"
        >
          ★ 同步提示词
        </button>
        <select v-model="sortBy" class="mini-select" title="排序">
          <option value="newest">最新优先</option>
          <option value="oldest">最旧优先</option>
          <option value="res_desc">分辨率 大→小</option>
          <option value="res_asc">分辨率 小→大</option>
          <option value="size_desc">体积 大→小</option>
          <option value="size_asc">体积 小→大</option>
        </select>
        <select v-model.number="pageSize" class="mini-select" title="每页条数">
          <option :value="30">30 / 页</option>
          <option :value="60">60 / 页</option>
          <option :value="120">120 / 页</option>
          <option :value="1000">1000 / 页</option>
        </select>
        <button
          class="btn btn-sm"
          :disabled="selectingAll"
          title="选中当前筛选下的全部图片（跨页）"
          @click="selectAllMatching"
        >
          全选全部 {{ total }} 张
        </button>
        <button
          class="btn btn-sm"
          :disabled="cleaning"
          title="扫描当前筛选下的记录，先预览再确认；只标记不动磁盘文件"
          @click="cleanupMissing"
        >
          <Icon name="brush-cleaning" /> 清理失效
        </button>
        <div class="pager">
          <button class="btn btn-sm" :disabled="page <= 1" @click="page--">上一页</button>
          <span class="page-num">{{ page }} / {{ totalPages }}</span>
          <button class="btn btn-sm" :disabled="page >= totalPages" @click="page++">
            下一页
          </button>
        </div>
      </div>

      <div v-if="selectedCount" class="bulk">
        <span class="bulk-count">已选 <b>{{ selectedCount }}</b> 张</span>
        <button class="btn btn-sm" title="勾选本页全部" @click="selectAllOnPage">全选本页</button>
        <button class="btn btn-sm" title="本页已选的取消、未选的勾上" @click="invertPageSelection">
          反选本页
        </button>
        <button class="btn btn-sm" @click="clearSelection">取消选择</button>
        <span class="spacer" />
        <span class="bulk-rating">
          <span class="bulk-rating-label">分级</span>
          <button
            class="btn btn-sm"
            :disabled="ratingBusy"
            title="标为 18+（安全模式隐藏）"
            @click="applySelectionRating('nsfw')"
          >
            18+
          </button>
          <button
            class="btn btn-sm"
            :disabled="ratingBusy"
            title="标为待确认（安全模式同样隐藏，等确认后再放行）"
            @click="applySelectionRating('pending')"
          >
            待确认
          </button>
          <button
            class="btn btn-sm"
            :disabled="ratingBusy"
            title="标为安全（安全模式可见）"
            @click="applySelectionRating('safe')"
          >
            安全
          </button>
          <button
            class="btn btn-sm"
            :disabled="ratingBusy"
            title="清除分级覆盖，回落到来源提示词 / 关键词判定"
            @click="applySelectionRating('')"
          >
            清除
          </button>
        </span>
        <button
          class="btn btn-sm"
          :class="{ active: ratingSyncPrompt }"
          :aria-pressed="ratingSyncPrompt"
          :title="
            ratingSyncPrompt
              ? '改分级时会同步来源提示词（同一提示词下的其它图也会跟着变）。点击改成只改图片'
              : '只改选中的图片，不动来源提示词（提示词页仍是原分级）。点击开启同步'
          "
          @click="toggleRatingSyncPrompt"
        >
          ⇄ 同步提示词
        </button>
        <button class="btn btn-sm" @click="openCompare">对比</button>
        <button class="btn btn-sm" @click="bulkOpen = true">打标签/分类</button>
        <button class="btn btn-sm" title="为全库缺少分类/标签的图片补齐" @click="backfillTaxonomy">
          补齐全库分类
        </button>
        <button class="btn btn-sm" @click="batchDownload">下载选中</button>
        <button class="btn btn-sm danger" :disabled="deleteMutation.isPending.value" @click="batchDelete()">
          {{ deleteMutation.isPending.value ? '删除中…' : '删除选中' }}
        </button>
      </div>

      <div v-if="isError" class="error">加载失败：{{ error?.message }}</div>

      <div v-else ref="gridEl" class="grid" @scroll.passive="onGridScroll">
        <GalleryGrid
          :items="items"
          :is-fetching="isFetching"
          :density="density"
          :skeleton-count="skeletonCount"
          :selected="selected"
          :favorite-pending="favoritePending"
          @open="openLightbox"
          @toggle-select="toggleSelect"
          @favorite="favoriteImage"
          @locate="revealImage"
          @copy-filename="copyFilename"
          @context-menu="openContextMenu"
        />
      </div>
    </section>

    <ContextMenu
      :open="ctxMenu !== null"
      :x="ctxMenu?.x ?? 0"
      :y="ctxMenu?.y ?? 0"
      :title="ctxMenuTitle"
      :items="ctxMenuItems"
      @select="onContextSelect"
      @close="closeContextMenu"
    />

    <Transition name="lightbox-fade">
      <Lightbox
        v-if="lightboxOpen"
        :items="viewerItems"
        :index="lightboxIndex!"
        :workflows="workflows"
        :regenerating="regenerating"
        can-rerun
        can-replace-rerun
        :quick-replace-enabled="quickReplaceEnabled"
        :replace-rerunning="replaceSubmitting"
        @update:index="lightboxIndex = $event"
        @close="closeLightbox"
        @regenerate="regenerate"
        @rerun="openRerun"
        @replace-rerun="openReplaceRerun"
        @replace-rerun-settings="openReplaceSettings"
        @jump-to-prompt="jumpToPrompt"
        @changed="queryClient.invalidateQueries({ queryKey: ['history'] })"
      />
    </Transition>

    <PromptTrialPanel
      :open="trialRerunOpen"
      scope="rerun"
      :initial="rerunInitial"
      raised
      :prompt-id="null"
      prompt-name=""
      :fallback-workflow="workflowPath"
      @close="trialRerunOpen = false"
    />

    <BatchReplaceModal
      :open="replaceModalOpen"
      :search="''"
      :category-id="null"
      :tag-ids="[]"
      :tag-match="'all'"
      :fragment-types="[]"
      :fragment-match="'has'"
      :favorite-only="false"
      :selected-ids="[]"
      :workflow-path="workflowPath"
      :lock-prompt-id="replacePromptIdOf(replaceTarget)"
      :lock-prompt-name="replacePromptNameOf(replaceTarget)"
      :job-id="replaceJobId"
      storage-mode="gallery"
      show-quick-toggle
      raised
      :submitting="replaceSubmitting"
      :quick-mode="quickReplaceEnabled"
      @close="replaceModalOpen = false"
      @submit="onReplaceSubmit"
      @update:quick-mode="setQuickReplaceEnabled"
      @quick-config="onQuickReplaceConfig"
      @go-jobs="replaceModalOpen = false; router.push('/jobs')"
      @jump-to-prompt="(id) => { replaceModalOpen = false; jumpToPrompt(id) }"
    />

    <CompareModal
      :open="compareOpen"
      :items="compareItems"
      @close="compareOpen = false"
    />

    <Modal :open="bulkOpen" title="批量处理" @close="bulkOpen = false">
      <div class="bulk-body">
        <div class="bulk-row">
          <span class="bulk-label">分级</span>
          <select v-model="bulkRating" class="bulk-select">
            <option value="">选择分级…</option>
            <option value="nsfw">18+（安全模式隐藏）</option>
            <option value="pending">待确认（安全模式也隐藏）</option>
            <option value="safe">安全</option>
            <option value="clear">清除覆盖（回落提示词 / 关键词）</option>
          </select>
          <button
            class="btn btn-sm"
            :disabled="bulkBusy || !bulkRating"
            @click="applyBulkRating"
          >
            应用到选中的 {{ selectedCount }} 张
          </button>
        </div>
        <div class="bulk-row">
          <span class="bulk-label">同步</span>
          <span class="bulk-hint">
            分级会同步给来源提示词；同一提示词下的其它图片也会跟着变
          </span>
          <button
            class="btn btn-sm"
            :class="{ active: ratingSyncPrompt }"
            :aria-pressed="ratingSyncPrompt"
            @click="toggleRatingSyncPrompt"
          >
            {{ ratingSyncPrompt ? '⇄ 已同步' : '仅改图片' }}
          </button>
        </div>
        <div class="bulk-row">
          <span class="bulk-label">标签</span>
          <select v-model="bulkTagId" class="bulk-select">
            <option :value="null">选择标签…</option>
            <option v-for="t in bulkTags?.tags ?? []" :key="t.id" :value="t.id">
              {{ t.name }}
            </option>
          </select>
          <button class="btn btn-sm" :disabled="bulkBusy || !bulkTagId" @click="applyBulkTag">
            应用到选中的 {{ selectedCount }} 张
          </button>
        </div>
        <div class="bulk-row">
          <span class="bulk-label">继承</span>
          <span class="bulk-hint">把来源提示词的分类/标签继承到选中的图片上</span>
          <button class="btn btn-sm" :disabled="bulkBusy" @click="applyInherit">
            继承分类
          </button>
        </div>
        <div class="bulk-row">
          <span class="bulk-label">处理</span>
          <select v-model="bulkWf" class="bulk-select">
            <option value="">选择工作流…</option>
            <option v-for="wf in workflows ?? []" :key="wf.path" :value="wf.path">
              {{ wf.name }}
            </option>
          </select>
          <button class="btn btn-sm" :disabled="bulkBusy || !bulkWf" @click="applyProcess">
            投喂处理
          </button>
        </div>
        <div class="bulk-row">
          <span class="bulk-label">分类</span>
          <select v-model="bulkCatId" class="bulk-select">
            <option :value="null">选择分类…</option>
            <option v-for="cat in bulkCatList" :key="cat.id" :value="cat.id">
              {{ cat.name }}
            </option>
          </select>
          <button class="btn btn-sm" :disabled="bulkBusy || !bulkCatId" @click="applyBulkCat">
            应用到选中的 {{ selectedCount }} 张
          </button>
        </div>
      </div>
    </Modal>
  </div>
</template>

<style scoped>
.gallery {
  display: flex;
  height: 100%;
  min-height: 0;
}

.mini-select {
  width: auto;
  padding: 2px 6px;
  font-size: var(--fs-xs);
}


.bulk-body {
  display: flex;
  flex-direction: column;
  gap: var(--gap);
  padding: var(--gap-lg);
}

.bulk-row {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
}

.bulk-label {
  width: 40px;
  flex: none;
  font-size: var(--fs-sm);
  color: var(--muted);
}

.bulk-hint {
  flex: 1;
  font-size: var(--fs-xs);
  color: var(--muted);
}

.bulk-select {
  flex: 1;
  min-width: 0;
}
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: var(--gap);
  padding: var(--gap) var(--gap-lg);
  border-bottom: 1px solid var(--border);
}

.toolbar .on {
  color: var(--accent-link);
}

.search {
  width: 260px;
}

.count {
  font-size: var(--fs-sm);
  color: var(--muted);
}

.count b {
  color: var(--text);
}

.fetching {
  margin-left: var(--gap-sm);
  color: var(--accent-link);
}

.spacer {
  flex: 1;
}

.pager {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
}

.page-num {
  font-size: var(--fs-sm);
  color: var(--muted);
  min-width: 62px;
  text-align: center;
}

.bulk {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  padding: var(--gap-sm) var(--gap-lg);
  background: var(--primary-soft);
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-sm);
}

.bulk-count b {
  color: var(--accent-link);
}

/* 批量条里的分级快捷按钮：四个挤在一起，用一条细竖线与后面的操作分开 */
.bulk-rating {
  display: inline-flex;
  align-items: center;
  gap: var(--gap-xs);
  padding-right: var(--gap-sm);
  border-right: 1px solid var(--border);
}

.bulk-rating-label {
  font-size: var(--fs-xs);
  color: var(--muted);
}

.btn.danger {
  border-color: var(--danger);
  color: var(--text);
}

.btn.danger:hover {
  background: var(--danger-soft);
}

.grid {
  flex: 1;
  overflow-y: auto;
  padding: var(--gap-lg);
}

.density {
  display: flex;
  gap: var(--gap-xs);
  flex: none;
}

.empty {
  font-size: var(--fs-sm);
  color: var(--muted);
}

.lightbox-fade-enter-active,
.lightbox-fade-leave-active {
  transition: opacity var(--dur) var(--ease);
}

.lightbox-fade-enter-from,
.lightbox-fade-leave-to {
  opacity: 0;
}

.empty.big {
  grid-column: 1 / -1;
  padding: 60px;
  text-align: center;
}

.error {
  margin: var(--gap-lg);
  padding: var(--gap);
  border-radius: var(--radius);
  border: 1px solid var(--danger);
  color: var(--text);
  background: var(--danger-soft);
}
</style>
