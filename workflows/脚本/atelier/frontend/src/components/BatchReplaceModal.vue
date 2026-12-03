<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useQuery } from '@tanstack/vue-query'

import Modal from './Modal.vue'
import WorkflowPicker from './WorkflowPicker.vue'
import WorkflowParams from './WorkflowParams.vue'
import Lightbox from './Lightbox.vue'
import { apiGet, thumbnailUrl } from '../api/client'
import { FRAGMENT_TYPES } from '../constants'
import { batchReplaceSegments, type ReplacementItem, type TypeOutcome } from '../utils/segmentation'
import { formatDateTime, formatElapsed, statusLabel } from '../utils/format'
import { useScopedWorkflow, useSettings } from '../composables/useSettings'
import { useWorkflows } from '../composables/useWorkflows'
import { useWorkflowCaps } from '../composables/useWorkflowCaps'
import { useWorkflowQuality } from '../composables/useWorkflowQuality'
import { useWorkflowAspectRatio } from '../composables/useWorkflowAspectRatio'
import { useJobStream } from '../composables/useJobStream'
import { useReplaceRows, type ReplaceMode, type ReplaceRow } from '../composables/useReplaceRows'
import { useImageLocation } from '../composables/useImageLocation'
import { useImagePreview } from '../composables/useImagePreview'
import type { JobSnapshot } from '../api/types'

/**
 * 批量替换碎片：把提示词里的多个碎片类型各自换成一段内容后出图。
 *
 * 候选碎片来自"所有提示词里出现过的同类碎片 + 碎片库"，所以能搜到具体那一段；
 * 范围优先用左侧已勾选，没勾选才用当前筛选全部；不写回提示词库。
 */
interface FullPromptRow {
  id: number
  name: string
  prompt: string
  seed: number | null
}

interface CandidateRow {
  fragment_id?: number
  prompt_id: number | null
  prompt_name: string
  type: string
  content: string
  source: 'prompt' | 'library'
  dup_count: number
}

const props = defineProps<{
  open: boolean
  search: string
  categoryId: number | null
  tagIds: number[]
  tagMatch: 'all' | 'any'
  /** 碎片筛选（与左侧列表同一份条件，否则"看到的"和"替换的"不是一批） */
  fragmentTypes: string[]
  fragmentMatch: 'has' | 'only'
  /** 只看已收藏（与左侧列表同一份条件） */
  favoriteOnly?: boolean
  selectedIds: number[]
  /** 页面当前的工作流；设置里还没选过时作为兜底。 */
  workflowPath: string
  /** 锁定到单条提示词（提示词详情里的「替换碎片」入口）。 */
  lockPromptId?: number | null
  lockPromptName?: string
  /** 最近一次替换出图的任务 id；有值时「任务与结果」页签可以接回来。 */
  jobId?: number | null
  /** 指定清单/任务存储模式：画廊入口传 gallery，避免与提示词页串设置。 */
  storageMode?: ReplaceMode
  /** 是否显示「记住设置，之后一键重跑」开关（仅画廊入口）。 */
  showQuickToggle?: boolean
  /** 免弹窗开关当前状态（由父组件持久化）。 */
  quickMode?: boolean
  /** 开在灯箱里时抬一层，否则会被查看器整块盖住。 */
  raised?: boolean
  /** 提交进行中：主按钮转圈并禁用，避免"点了没反应"。 */
  submitting?: boolean
}>()

const emit = defineEmits<{
  close: []
  'go-jobs': []
  'jump-to-prompt': [promptId: number]
  submit: [
    payload: {
      /** 本次清单里的类型（用于确认文案与任务标题） */
      types: string[]
      workflowPath: string
      quality: string
      aspectRatio: string
      items: Array<{ promptId: number; seed: number | null; promptOverride: string }>
    },
  ]
  'update:quickMode': [value: boolean]
  /** 免弹窗所需的完整设置快照（开关开启 / 提交 / 关闭时回传）。 */
  'quick-config': [
    config: {
      replacements: Array<{ type: string; content: string; missing: 'skip' | 'append' }>
      workflowPath: string
      quality: string
      aspectRatio: string
    },
  ]
}>()

// ---------------------------------------------------------------------------
// 入口模式：批量 / 单条 / 画廊
// ---------------------------------------------------------------------------
//
// 三个入口共用这个弹窗，但清单、最近任务、工作流都必须各存一份：批量配好的
// 「替换 8 类」不该出现在单条入口里，画廊挑的工作流也不该改掉提示词页的。
// 存储键的口径集中在 useReplaceRows、lastJobKey() 与 wfScope。

/** 单条入口锁定到一条提示词；该值决定清单与任务存到哪把键。 */
const lockedId = computed(() => props.lockPromptId ?? null)
const replaceMode = computed<ReplaceMode>(
  () => props.storageMode ?? (lockedId.value !== null ? 'single' : 'batch'),
)
const { rows, makeRow, load: loadRows, reset: resetRows } = useReplaceRows(() => replaceMode.value)

/**
 * 工作流 / 画质 / 比例：本弹窗按入口各记一份，不再借用页面那一份。
 * 画廊入口与画廊页共用 `gallery` —— 画廊没有别的选择入口，拆开会出现
 * "弹窗里改了工作流，画廊重跑却用另一个"。
 */
const { orientation } = useSettings()
const wfScope = computed<string>(() =>
  replaceMode.value === 'gallery' ? 'gallery' : `prompt.replace.${replaceMode.value}`,
)
const wfPath = useScopedWorkflow(() => wfScope.value, () => props.workflowPath)
const { workflows, allWorkflows } = useWorkflows(wfPath)
const quality = useWorkflowQuality(wfPath, () => wfScope.value)
const aspectRatio = useWorkflowAspectRatio(wfPath, () => wfScope.value)
const { selected: wfRow, caps, qualityOptions, aspectRatios, defaultRatio } = useWorkflowCaps(
  wfPath, allWorkflows, aspectRatio,
)
/**
 * 本弹窗只把提示词（替换后正文）注入工作流，不提供任何输入图。
 * 选中一份要喂图的编辑 / 换脸 / 参考合成流时必然缺图 —— ComfyUI 会以
 * 「Invalid image file」整批拒掉（2026-12-01 实测），所以在前端就说明并拦住。
 */
const needsImage = computed(() => (Number(wfRow.value?.image_slots) || 0) > 0)

// ---------------------------------------------------------------------------
// 提交后的任务进度与结果
// ---------------------------------------------------------------------------

const TERMINAL = new Set(['done', 'error', 'cancelled', 'stopped'])
const tab = ref<'config' | 'job'>('config')
const job = ref<JobSnapshot | null>(null)
const jobLoading = ref(false)

/** 最近任务 id 同样按入口分开：否则单条入口会接回批量的任务与结果。 */
function lastJobKey(): string {
  return `pb.batchReplace.lastJob.${replaceMode.value}`
}

function readLastJobId(): number | null {
  try {
    const parsed = Number(localStorage.getItem(lastJobKey()) ?? '')
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null
  } catch {
    return null
  }
}

function rememberLastJobId(id: number | null) {
  try {
    if (id) localStorage.setItem(lastJobKey(), String(id))
    else localStorage.removeItem(lastJobKey())
  } catch {
    /* localStorage 不可用时忽略 */
  }
}

const stream = useJobStream((snapshot) => {
  job.value = snapshot
})

/** 打开弹窗时接回最近一次任务；有新提交（jobId 变化）时自动切到结果页签。 */
watch(
  [() => props.open, () => props.jobId],
  async ([open, id]) => {
    if (!open) {
      stream.close()
      return
    }
    const target = id ?? readLastJobId()
    if (!target) {
      job.value = null
      return
    }
    jobLoading.value = true
    try {
      const snapshot = await apiGet<JobSnapshot>(`/api/jobs/${target}`)
      job.value = snapshot
      if (!TERMINAL.has(snapshot.status)) stream.open([target])
      rememberLastJobId(target)
    } catch {
      job.value = null
      rememberLastJobId(null)
    } finally {
      jobLoading.value = false
    }
  },
  { immediate: true },
)

watch(
  () => props.jobId,
  (id) => {
    if (id) tab.value = 'job'
  },
)
watch(
  () => props.open,
  (open) => {
    if (open) tab.value = 'config'
  },
)

function elapsedText(item: JobSnapshot): string {
  const start = Date.parse(item.created_at)
  if (!start) return ''
  const end = TERMINAL.has(item.status) ? Date.parse(item.updated_at) : Date.now()
  if (!end) return ''
  return formatElapsed(Math.max(0, (end - start) / 1000))
}

function finishText(item: JobSnapshot): string {
  if (!item.updated_at) return ''
  return TERMINAL.has(item.status)
    ? formatDateTime(item.updated_at, true)
    : `更新于 ${formatDateTime(item.updated_at)}`
}

function workflowName(path?: string | null): string {
  const raw = path || ''
  if (!raw) return ''
  if (raw.startsWith('custom://')) return raw.slice('custom://'.length)
  const base = raw.replace(/\\/g, '/').split('/').pop() || raw
  return base.replace(/\.json$/i, '')
}

function jobPercent(item: JobSnapshot): number {
  if (!item.total) return item.status === 'done' ? 100 : 0
  return Math.min(100, Math.round(((item.done_count ?? 0) / item.total) * 100))
}

function thumbUrl(image: { filename: string; subfolder?: string | null; type?: string | null }): string {
  return thumbnailUrl({ filename: image.filename, subfolder: image.subfolder, img_type: image.type }, 200)
}

const {
  items: previewItems,
  readonly: previewReadonly,
  open: previewOpen,
  preview: previewImage,
  close: closePreviewImage,
} = useImagePreview()
const { revealImage } = useImageLocation()


const activeKey = ref<number | null>(null)
const fragQuery = ref('')
const promptQuery = ref('')
const selected = ref<Set<number>>(new Set())
const fullOpen = ref<Set<number>>(new Set())

/**
 * 完整提示词的手动改写（按提示词 id 存）：只影响本次出图，不写回提示词库。
 * 优先于碎片替换结果 —— 用户可以在「完整提示词」区里做最后微调。
 */
const promptEdits = ref<Record<number, string>>({})

/** 最终送出去图的文本：手动改过就用改后的，否则用替换结果。 */
function finalPrompt(row: MatchedRow): string {
  const edited = promptEdits.value[row.id]
  return edited !== undefined && edited.trim() ? edited : row.replaced
}

function setPromptEdit(id: number, value: string) {
  promptEdits.value = { ...promptEdits.value, [id]: value }
}

function resetPromptEdit(id: number) {
  const next = { ...promptEdits.value }
  delete next[id]
  promptEdits.value = next
}

/** 勾选优先：左侧有勾选就只看勾选项，没勾选才用当前筛选全部。 */
const scope = ref<'selected' | 'filtered'>(
  props.selectedIds.length ? 'selected' : 'filtered',
)

const activeRow = computed(() => rows.value.find((r) => r.key === activeKey.value) ?? null)
const activeType = computed(() => activeRow.value?.type ?? '')
const activeContent = computed(() => activeRow.value?.content.trim() ?? '')

const usedTypes = computed(() => new Set(rows.value.map((r) => r.type).filter(Boolean)))
const addableTypes = computed(() => FRAGMENT_TYPES.filter((t) => !usedTypes.value.has(t)))

/** 同一类型只允许出现一次：下拉里排除其他行已占用的类型。 */
function selectableTypes(row: ReplaceRow): readonly string[] {
  const others = new Set(
    rows.value.filter((r) => r.key !== row.key).map((r) => r.type).filter(Boolean),
  )
  return FRAGMENT_TYPES.filter((t) => !others.has(t))
}

function addRow(type: string) {
  if (!type || usedTypes.value.has(type)) return
  const row = makeRow(type)
  rows.value = [...rows.value, row]
  activeKey.value = row.key
}

function onAddType(event: Event) {
  const select = event.target as HTMLSelectElement
  addRow(select.value)
  select.value = ''
}

function removeRow(key: number) {
  rows.value = rows.value.filter((r) => r.key !== key)
  if (activeKey.value === key) activeKey.value = rows.value[0]?.key ?? null
}

function activate(key: number) {
  activeKey.value = key
}

/** 只有类型和内容都填好的行才参与预览与提交。 */
const validReplacements = computed<ReplacementItem[]>(() =>
  rows.value
    .filter((r) => r.type && r.content.trim())
    .map((r) => ({ type: r.type, content: r.content.trim(), missing: r.missing })),
)

watch(
  () => props.open,
  (open) => {
    if (!open) return
    // 清单按入口分开读：批量与单条不会再互相串设置
    loadRows()
    activeKey.value = rows.value[0]?.key ?? null
    // 范围不记忆：左侧勾选是本次打开时刚做出的明确选择，不能被上次的
    // 「当前筛选全部」盖掉，否则会出现"勾了 9 条却处理全部 304 条"。
    scope.value = props.selectedIds.length ? 'selected' : 'filtered'
    fragQuery.value = ''
    promptQuery.value = ''
    selected.value = new Set()
    fullOpen.value = new Set()
    promptEdits.value = {}
  },
  { immediate: true },
)

function resetOptions() {
  resetRows()
  activeKey.value = null
  scope.value = props.selectedIds.length ? 'selected' : 'filtered'
  fullOpen.value = new Set()
  promptEdits.value = {}
}

const usingSelected = computed(() => lockedId.value !== null || scope.value === 'selected')
const effectiveIds = computed(() =>
  lockedId.value !== null ? [lockedId.value] : props.selectedIds,
)

const { data: fullData } = useQuery<{ items: FullPromptRow[]; total: number }>({
  queryKey: computed(() =>
    usingSelected.value
      ? ['prompts-full', 'ids', effectiveIds.value.slice().sort((a, b) => a - b).join(',')]
      : [
          'prompts-full',
          'filter',
          props.search.trim(),
          props.categoryId,
          props.tagIds.slice().sort((a, b) => a - b).join(','),
          props.tagMatch,
          props.fragmentTypes.join(','),
          props.fragmentMatch,
          props.favoriteOnly,
        ],
  ),
  queryFn: () =>
    usingSelected.value
      ? apiGet('/api/prompts/full', { ids: effectiveIds.value.join(',') })
      : apiGet('/api/prompts/full', {
          search: props.search.trim(),
          category_id: props.categoryId ?? undefined,
          tag_ids: props.tagIds.length ? props.tagIds.join(',') : undefined,
          tag_match: props.tagMatch,
          fragment_types: props.fragmentTypes.join(','),
          fragment_match: props.fragmentMatch,
          favorite: props.favoriteOnly ? true : undefined,
        }),
  enabled: computed(
    () => props.open && (!usingSelected.value || effectiveIds.value.length > 0),
  ),
})

/** 候选 = 所有提示词里的同类碎片 + 碎片库，后端已按内容去重；跟随当前选中的替换行。 */
const { data: candidateData, isFetching: candidatesLoading } = useQuery<{
  grouped: Record<string, CandidateRow[]>
}>({
  queryKey: computed(() => ['replace-candidates', activeType.value]),
  queryFn: () =>
    apiGet('/api/composer/fragments', { fragment_type: activeType.value }),
  enabled: computed(() => props.open && !!activeType.value),
})

const candidates = computed(
  () => candidateData.value?.grouped?.[activeType.value] ?? [],
)

const filteredCandidates = computed(() => {
  const q = fragQuery.value.trim().toLowerCase()
  if (!q) return candidates.value
  return candidates.value.filter((c) =>
    `${c.content} ${c.prompt_name} ${c.type}`.toLowerCase().includes(q),
  )
})

function useCandidate(c: CandidateRow) {
  if (activeRow.value) activeRow.value.content = c.content
}

watch(activeType, () => {
  fragQuery.value = ''
})

interface DiffOutcome extends TypeOutcome {
  content: string
}

interface MatchedRow {
  id: number
  name: string
  seed: number | null
  replaced: string
  /** 实际发生的替换/追加，按清单顺序 */
  outcomes: DiffOutcome[]
  /** 该提示词没有、且这一项选择跳过的类型 */
  skipped: string[]
  replacedCount: number
  appendedCount: number
}

/**
 * 命中清单任一类型的提示词进入替换列表；每个类型按自己的缺失策略决定
 * 替换 / 追加 / 跳过。预览由后端算（`POST /api/composition/batch_replace`）——
 * `【类型】` 语法只有后端一份实现，其他块原样保留。
 * 用递增序号丢弃过期响应：用户连续修改内容时，先发的请求可能后到。
 */
const previewRows = ref<MatchedRow[]>([])
let previewSeq = 0

watch(
  [validReplacements, () => fullData.value?.items],
  async ([specs, items]) => {
    const prompts = items ?? []
    if (!props.open || !prompts.length) {
      previewRows.value = []
      return
    }
    const seq = ++previewSeq

    /**
     * 没命中清单（或压根没配替换）时，单条入口仍把原提示词列出来 ——
     * 用户可以直接在「完整提示词」区里改正文后出图，不该被"没差异"卡住。
     * 批量入口维持原样：只列真正发生替换/追加的条目。
     */
    const asIs = (p: FullPromptRow): MatchedRow => ({
      id: p.id,
      name: p.name || `#${p.id}`,
      seed: p.seed ?? null,
      replaced: p.prompt,
      outcomes: [],
      skipped: [],
      replacedCount: 0,
      appendedCount: 0,
    })
    const keepUnchanged = lockedId.value !== null

    if (!specs.length) {
      if (seq === previewSeq) previewRows.value = keepUnchanged ? prompts.map(asIs) : []
      return
    }
    const contentByType = new Map(specs.map((s) => [s.type, s.content]))
    try {
      const outcomes = await batchReplaceSegments(
        prompts.map((p) => ({ id: p.id, text: p.prompt })),
        specs,
      )
      if (seq !== previewSeq) return
      previewRows.value = prompts.flatMap((p) => {
        const hit = outcomes.get(p.id)
        if (!hit || hit.replaced === null) return keepUnchanged ? [asIs(p)] : []
        const changed = hit.outcomes.filter((o) => o.action !== 'skipped')
        if (!changed.length) return keepUnchanged ? [asIs(p)] : []
        return [{
          id: p.id,
          name: p.name || `#${p.id}`,
          seed: p.seed ?? null,
          replaced: hit.replaced,
          outcomes: changed.map((o) => ({
            ...o,
            content: contentByType.get(o.type) ?? '',
          })),
          skipped: hit.outcomes.filter((o) => o.action === 'skipped').map((o) => o.type),
          replacedCount: changed.filter((o) => o.action === 'replaced').length,
          appendedCount: changed.filter((o) => o.action === 'appended').length,
        }]
      })
    } catch {
      if (seq === previewSeq) previewRows.value = []
    }
  },
  { immediate: true },
)

const matchedAll = computed<MatchedRow[]>(() => previewRows.value)

/** 列表内的检索只影响"看/批量勾选"，不影响已经选中的其他条目。 */
const visibleRows = computed<MatchedRow[]>(() => {
  const q = promptQuery.value.trim().toLowerCase()
  if (!q) return matchedAll.value
  return matchedAll.value.filter((r) => {
    const haystack = [
      r.name,
      r.replaced,
      ...r.outcomes.map((o) => `${o.type} ${o.oldContent} ${o.content}`),
    ].join(' ')
    return haystack.toLowerCase().includes(q)
  })
})

/** 单条入口锁定的那一行；有它就把完整提示词编辑器拍平到右侧顶部。 */
const singleRow = computed(() =>
  lockedId.value !== null ? (matchedAll.value.find((r) => r.id === lockedId.value) ?? null) : null,
)

const totalCount = computed(() => fullData.value?.items.length ?? 0)
const unmatchedCount = computed(() => Math.max(0, totalCount.value - matchedAll.value.length))
const replacedCells = computed(() => matchedAll.value.reduce((n, r) => n + r.replacedCount, 0))
const appendedCells = computed(() => matchedAll.value.reduce((n, r) => n + r.appendedCount, 0))
const skippedCells = computed(() => matchedAll.value.reduce((n, r) => n + r.skipped.length, 0))

/**
 * 类型/范围/内容变化，或弹窗重新打开后默认全选匹配项；检索不改变已选集合。
 *
 * 必须把 props.open 纳入依赖：打开时 open watch 会清空 selected，若只看 id 串，
 * 再次打开同一条时 id 串没变 → 不会重新全选 → selectedCount=0 → 主按钮偶发灰色。
 */
watch(
  [() => props.open, () => matchedAll.value.map((r) => r.id).join(',')],
  ([open]) => {
    if (!open) return
    selected.value = new Set(matchedAll.value.map((r) => r.id))
  },
  { immediate: true },
)

const selectedRows = computed(() =>
  matchedAll.value.filter((r) => selected.value.has(r.id)),
)
const selectedCount = computed(() => selectedRows.value.length)

/** 检索把已选项藏起来时给出提示，避免反选后漏提交。 */
const hiddenSelectedCount = computed(() => {
  const visible = new Set(visibleRows.value.map((r) => r.id))
  return matchedAll.value.filter((r) => selected.value.has(r.id) && !visible.has(r.id)).length
})

const replacedSelectedCells = computed(() =>
  selectedRows.value.reduce((n, r) => n + r.replacedCount, 0),
)
const appendedSelectedCells = computed(() =>
  selectedRows.value.reduce((n, r) => n + r.appendedCount, 0),
)

/** 主按钮直接说清这次会发生什么，而不是笼统的「替换/追加」。 */
const submitLabel = computed(() => {
  const r = replacedSelectedCells.value
  const a = appendedSelectedCells.value
  if (!r && !a) return '开始出图'
  if (r && a) return `替换 ${r} · 追加 ${a} 处并出图`
  if (a) return `追加 ${a} 处并出图`
  return `替换 ${r} 处并出图`
})

/**
 * 单条模式只有一条结果，默认把完整提示词也展开，正好填满右侧核对区。
 * 把 `open` 也放进依赖：重新打开时 previewRows 可能没变，靠 ids 单独触发会漏掉。
 */
watch(
  () => [props.open, previewRows.value.map((r) => r.id).join(',')] as const,
  ([open]) => {
    if (open && lockedId.value !== null && previewRows.value.length === 1) {
      fullOpen.value = new Set([previewRows.value[0].id])
    }
  },
  { immediate: true },
)

function toggle(id: number) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

function toggleFull(id: number) {
  const next = new Set(fullOpen.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  fullOpen.value = next
}

function selectVisible() {
  const next = new Set(selected.value)
  for (const row of visibleRows.value) next.add(row.id)
  selected.value = next
}

function clearVisible() {
  const next = new Set(selected.value)
  for (const row of visibleRows.value) next.delete(row.id)
  selected.value = next
}

function invertVisible() {
  const next = new Set(selected.value)
  for (const row of visibleRows.value) {
    if (next.has(row.id)) next.delete(row.id)
    else next.add(row.id)
  }
  selected.value = next
}

/** 免弹窗需要的完整设置快照：替换清单 + 工作流 + 画质 / 比例。 */
function quickConfig() {
  return {
    replacements: validReplacements.value.map((r) => ({
      type: r.type,
      content: r.content,
      missing: r.missing === 'append' ? ('append' as const) : ('skip' as const),
    })),
    workflowPath: wfPath.value,
    quality: caps.value.quality ? quality.value : '1.0x',
    aspectRatio: caps.value.orientation ? (aspectRatio.value || defaultRatio.value) : '',
  }
}

function onQuickModeChange(event: Event) {
  const enabled = (event.target as HTMLInputElement).checked
  emit('update:quickMode', enabled)
  if (enabled) emit('quick-config', quickConfig())
}

function closeModal() {
  // 开关已开启时关闭弹窗也保存一次，避免改完设置点「取消」后旧配置还在用
  if (props.quickMode) emit('quick-config', quickConfig())
  emit('close')
}

function submit() {
  // 没配替换清单也要能跑：完整提示词区可直接编辑/原样出图，只要求选到了提示词。
  if (!selectedCount.value) return
  // 要喂图的工作流这条路走不通（按钮已禁用，这里兜一次，防脚本/回车绕过）
  if (needsImage.value) return
  if (props.quickMode) emit('quick-config', quickConfig())
  const items = selectedRows.value.map((r) => ({
    promptId: r.id,
    seed: r.seed,
    promptOverride: finalPrompt(r),
  }))
  emit('submit', {
    types: validReplacements.value.map((r) => r.type),
    workflowPath: wfPath.value,
    quality: caps.value.quality ? quality.value : '1.0x',
    aspectRatio: caps.value.orientation ? (aspectRatio.value || defaultRatio.value) : '',
    items,
  })
}
</script>

<template>
  <Modal
    :open="open"
    :title="lockedId ? '替换碎片出图' : '批量替换碎片'"
    width="min(1680px, 97vw)"
    height="min(860px, 92vh)"
    :raised="raised"
    @close="closeModal"
  >
    <template #head>
      <div class="tabs">
        <button class="btn btn-sm" :class="{ active: tab === 'config' }" @click="tab = 'config'">
          配置
        </button>
        <button class="btn btn-sm" :class="{ active: tab === 'job' }" @click="tab = 'job'">
          任务与结果
          <template v-if="job"> · {{ job.done_count ?? 0 }}/{{ job.total ?? 0 }}</template>
        </button>
      </div>
    </template>

    <div v-if="tab === 'config'" class="pane">
      <div class="context">
        <div class="context-row">
          <span class="step-no">1</span>
          <span class="step-title">范围与工作流</span>

          <div v-if="!lockedId" class="seg">
            <button
              class="btn btn-sm"
              :class="{ on: scope === 'selected' }"
              :disabled="!selectedIds.length"
              :title="selectedIds.length ? '只处理左侧已勾选的提示词' : '左侧还没有勾选'"
              @click="scope = 'selected'"
            >
              已勾选 {{ selectedIds.length }} 条
            </button>
            <button
              class="btn btn-sm"
              :class="{ on: scope === 'filtered' }"
              title="处理当前筛选下的全部提示词"
              @click="scope = 'filtered'"
            >
              当前筛选全部
            </button>
          </div>

          <span class="wf-label">出图工作流</span>
          <WorkflowPicker v-model="wfPath" :workflows="workflows" />
        </div>

        <div class="context-row settings-row">
          <span class="wf-label">出图设置</span>
          <WorkflowParams
            v-model:quality="quality"
            v-model:orientation="orientation"
            v-model:aspect-ratio="aspectRatio"
            :aspect-ratios="aspectRatios"
            :default-ratio="defaultRatio"
            :workflow-path="wfPath"
            :caps="caps"
            :quality-options="qualityOptions"
          />
          <span class="hint">原生 = 工作流基准；推荐 = 工作流原生比例</span>
        </div>

        <div class="context-row policy-row">
          <span class="hint">清单里每个类型单独设置「缺少时」策略；只改清单里的类型，其他块原样保留</span>
          <button
            class="btn btn-sm ghost"
            title="清除已记住的替换清单与工作流"
            @click="resetOptions"
          >
            重置选项
          </button>
          <span class="spacer" />
          <span v-if="!caps.prompt" class="warn">当前工作流不注入提示词，无法替换出图</span>
          <span v-else-if="needsImage" class="warn">
            这个工作流需要输入图片，替换碎片只喂文字，换成文生图工作流再出图
          </span>
        </div>
      </div>

      <div class="main" :class="singleRow ? 'main-triple' : 'main-double'">
        <section class="left">
          <div class="panel-head">
            <span class="step-no">2</span>
            <span class="step-title">替换清单</span>
            <span class="spacer" />
            <span class="count">
              已添加 {{ rows.length }} 类
              <template v-if="validReplacements.length !== rows.length">
                · {{ validReplacements.length }} 类就绪
              </template>
            </span>
          </div>

          <select
            class="add-type"
            :value="''"
            :disabled="!addableTypes.length"
            @change="onAddType"
          >
            <option value="">
              {{ addableTypes.length ? '＋ 添加碎片类型…' : '8 类都已添加' }}
            </option>
            <option v-for="t in addableTypes" :key="t" :value="t">【{{ t }}】</option>
          </select>

          <div v-if="rows.length" class="chips">
            <button
              v-for="row in rows"
              :key="row.key"
              class="chip"
              :class="{ active: row.key === activeKey, empty: !row.content.trim() }"
              :title="row.content.trim() || '还没有替换内容'"
              @click="activate(row.key)"
            >
              <span class="chip-type">【{{ row.type || '未选类型' }}】</span>
              <span v-if="row.missing === 'append'" class="chip-badge">追加</span>
              <span class="chip-x" title="移除这一项" @click.stop="removeRow(row.key)">×</span>
            </button>
          </div>

          <template v-if="activeRow">
            <div class="editor-head">
              <select v-model="activeRow.type" class="type-select">
                <option value="">选择碎片类型…</option>
                <option v-for="t in selectableTypes(activeRow)" :key="t" :value="t">
                  【{{ t }}】
                </option>
              </select>

              <div class="seg missing-seg">
                <span class="muted">缺少该类型时</span>
                <button
                  class="btn btn-sm"
                  :class="{ on: activeRow.missing === 'skip' }"
                  title="没有目标【类型】的提示词直接跳过"
                  @click="activeRow.missing = 'skip'"
                >
                  跳过
                </button>
                <button
                  class="btn btn-sm"
                  :class="{ on: activeRow.missing === 'append' }"
                  title="没有目标【类型】时，在提示词末尾追加一段"
                  @click="activeRow.missing = 'append'"
                >
                  在末尾追加
                </button>
              </div>

              <span class="spacer" />
              <span class="count">{{ activeContent.length }} 字</span>
              <button
                v-if="activeRow.content"
                class="btn btn-sm"
                title="清空替换内容"
                @click="activeRow.content = ''"
              >
                清空
              </button>
            </div>

            <textarea
              v-model="activeRow.content"
              class="content-input"
              spellcheck="false"
              :placeholder="`只替换目标【${activeRow.type || '类型'}】块，其他块原样保留；也可以直接手写`"
            />

            <div class="panel-head">
              <span>候选碎片</span>
              <span class="count">
                {{ candidates.length }} 条 · 来自提示词与碎片库
              </span>
            </div>
            <input
              v-model="fragQuery"
              class="cand-search"
              type="search"
              placeholder="搜索候选内容，例如：纤细、短发、夜景…"
            />

            <div v-if="filteredCandidates.length" class="cand-list">
              <button
                v-for="c in filteredCandidates"
                :key="`${c.source}-${c.fragment_id ?? c.prompt_id}-${c.content}`"
                class="cand-row"
                :class="{ on: c.content === activeContent }"
                :title="c.content"
                @click="useCandidate(c)"
              >
                <span class="cand-content">{{ c.content }}</span>
                <span class="cand-meta">
                  {{ c.source === 'library' ? '碎片库' : c.prompt_name || '提示词' }}
                  <i v-if="c.dup_count > 1">×{{ c.dup_count }}</i>
                </span>
              </button>
            </div>
            <div v-else class="empty-line">
              <template v-if="!activeRow.type">先选择碎片类型</template>
              <template v-else-if="candidatesLoading">正在读取候选碎片…</template>
              <template v-else-if="fragQuery.trim()">没有匹配的候选，可直接手写</template>
              <template v-else>这类碎片在提示词库和碎片库里都还没有，可直接手写</template>
            </div>
          </template>
          <div v-else class="empty-line">
            还没有替换项。先从上方添加一个碎片类型，再填替换内容。
          </div>
        </section>

        <!-- 单条入口：完整提示词是主角，独占一整行全宽展示，不再挤在差异卡里 -->
        <section v-if="singleRow" class="prompt-editor">
          <div class="prompt-editor-head">
            <span class="step-no">3</span>
            <span class="step-title">完整提示词（可直接编辑）</span>
            <span class="spacer" />
            <span class="count">{{ (promptEdits[singleRow.id] ?? singleRow.replaced).length }} 字</span>
            <button
              v-if="promptEdits[singleRow.id] !== undefined"
              class="btn btn-sm"
              title="放弃手动修改，恢复为替换后的文本"
              @click="resetPromptEdit(singleRow.id)"
            >
              恢复替换结果
            </button>
          </div>
          <textarea
            class="full-prompt-input editor-main"
            spellcheck="false"
            :value="promptEdits[singleRow.id] ?? singleRow.replaced"
            @input="setPromptEdit(singleRow.id, ($event.target as HTMLTextAreaElement).value)"
          />
          <span class="full-prompt-hint">
            这里改的文本只用于本次出图，不会写回提示词库；清空则按替换结果出图
          </span>
        </section>

        <section class="right">
          <div class="panel-head right-head">
            <span class="step-no">{{ singleRow ? 4 : 3 }}</span>
            <span class="step-title">将发生什么</span>
            <span
              v-if="lockedId"
              class="scope-chip"
              :title="`仅当前提示词：${lockPromptName || `#${lockedId}`}`"
            >
              仅当前提示词 · {{ lockPromptName || `#${lockedId}` }}
            </span>
            <span class="spacer" />
            <span class="count">
              已选 {{ selectedCount }} / {{ matchedAll.length }}
              <template v-if="promptQuery.trim()"> · 可见 {{ visibleRows.length }}</template>
              <template v-if="hiddenSelectedCount"> · 隐藏 {{ hiddenSelectedCount }}</template>
            </span>
          </div>

          <div class="op-summary" aria-live="polite">
            <template v-if="!rows.length">
              <span class="muted">
                {{ lockedId ? '可直接编辑完整提示词后出图' : '先添加碎片类型' }}
              </span>
            </template>
            <template v-else-if="!validReplacements.length">
              <span class="muted">填好至少一项替换内容后显示匹配数量</span>
            </template>
            <template v-else>
              <span>替换 <b>{{ replacedCells }}</b> 处</span>
              <span class="sep">·</span>
              <span>追加 <b>{{ appendedCells }}</b> 处</span>
              <template v-if="skippedCells">
                <span class="sep">·</span>
                <span>跳过 <b>{{ skippedCells }}</b> 处</span>
              </template>
              <span class="spacer" />
              <span class="muted">
                范围 {{ totalCount }} 条
                <template v-if="unmatchedCount"> · 未命中 {{ unmatchedCount }}</template>
              </span>
            </template>
          </div>

          <div v-if="!singleRow" class="list-toolbar">
            <input
              v-model="promptQuery"
              class="prompt-search"
              type="search"
              placeholder="按名称或原碎片过滤"
            />
            <button class="btn btn-sm" :disabled="!visibleRows.length" @click="selectVisible">
              全选
            </button>
            <button class="btn btn-sm" :disabled="!visibleRows.length" @click="clearVisible">
              取消全选
            </button>
            <button class="btn btn-sm" :disabled="!visibleRows.length" @click="invertVisible">
              反选
            </button>
          </div>

          <div v-if="visibleRows.length" class="prompt-list">
            <article
              v-for="row in visibleRows"
              :key="row.id"
              class="row diff-card"
              :class="{ picked: selected.has(row.id) }"
              :title="row.replaced"
            >
              <header class="diff-head">
                <label class="pick">
                  <input
                    type="checkbox"
                    :checked="selected.has(row.id)"
                    @change="toggle(row.id)"
                  />
                  <span class="name">{{ row.name }}</span>
                </label>
                <span v-if="row.appendedCount" class="tag append-tag">
                  追加 {{ row.appendedCount }}
                </span>
                <span v-if="row.replacedCount" class="tag replace-tag">
                  替换 {{ row.replacedCount }}
                </span>
                <span class="spacer" />
                <button v-if="!singleRow" class="btn btn-sm" @click="toggleFull(row.id)">
                  {{ fullOpen.has(row.id) ? '收起完整提示词' : '完整提示词' }}
                </button>
              </header>

              <div class="diff-body">
                <template v-for="o in row.outcomes" :key="o.type">
                  <div v-if="o.action === 'appended'" class="diff-note">
                    原提示词没有【{{ o.type }}】，将在末尾新增该块。
                  </div>
                  <div v-else class="diff-block old-block">
                    <span class="diff-label">原【{{ o.type }}】</span>
                    <span class="old" :title="o.oldContent">
                      {{ o.oldContent || '（该块为空）' }}
                    </span>
                  </div>
                  <div class="diff-block new-block">
                    <span class="diff-label">{{ o.action === 'appended' ? '将新增' : '替换为' }}</span>
                    <span class="new">{{ o.content }}</span>
                  </div>
                </template>
                <div v-if="row.skipped.length" class="diff-note muted">
                  未改：{{ row.skipped.map((t) => `【${t}】`).join('、') }}（原提示词没有这些类型）
                </div>
                <div v-if="fullOpen.has(row.id) && !singleRow" class="full-prompt">
                  <div class="full-prompt-head">
                    <span class="diff-label">
                      {{ lockedId ? '完整提示词（可直接编辑）' : '完整提示词（替换后，可直接编辑）' }}
                    </span>
                    <button
                      v-if="promptEdits[row.id] !== undefined"
                      class="btn btn-sm"
                      title="放弃手动修改，恢复为替换后的文本"
                      @click="resetPromptEdit(row.id)"
                    >
                      恢复替换结果
                    </button>
                  </div>
                  <textarea
                    class="full-prompt-input"
                    spellcheck="false"
                    :value="promptEdits[row.id] ?? row.replaced"
                    @input="setPromptEdit(row.id, ($event.target as HTMLTextAreaElement).value)"
                  />
                  <span class="full-prompt-hint">
                    这里改的文本只用于本次出图，不会写回提示词库；清空则按替换结果出图
                  </span>
                </div>
              </div>
            </article>
          </div>
          <div v-else class="empty-line">
            <template v-if="!rows.length">先添加碎片类型</template>
            <template v-else-if="!validReplacements.length">填好替换内容后，这里会逐条展示旧 → 新差异</template>
            <template v-else-if="promptQuery.trim()">没有匹配的提示词</template>
            <template v-else>
              这个范围里没有命中清单中任何类型的提示词；可调整类型，或把缺失策略改为「在末尾追加」。
            </template>
          </div>
        </section>
      </div>
    </div>

    <div v-else class="job-pane">
      <div v-if="jobLoading" class="job-empty">正在读取任务…</div>
      <div v-else-if="!job" class="job-empty">
        还没有替换出图任务。提交后会切到这里，实时显示进度与出图结果。
      </div>
      <template v-else>
        <div class="job-summary">
          <span class="job-status" :class="job.status">{{ statusLabel(job.status) }}</span>
          <span class="job-count">{{ job.done_count ?? 0 }}/{{ job.total ?? 0 }}</span>
          <span class="job-meta">耗时 {{ elapsedText(job) || '—' }}</span>
          <span class="job-meta">{{ finishText(job) }}</span>
          <span class="spacer" />
          <span v-if="job.workflow_path" class="job-meta" :title="job.workflow_path">
            {{ workflowName(job.workflow_path) }}
            <template v-if="job.quality"> · {{ job.quality }}</template>
          </span>
        </div>

        <div class="job-progress">
          <div class="job-bar" :class="job.status" :style="{ width: `${jobPercent(job)}%` }" />
        </div>

        <p class="job-hint">
          关闭弹窗不会中断任务；进度与结果也可以在「任务」页继续查看。
        </p>

        <div class="res-list">
          <article v-for="(row, idx) in job.items ?? []" :key="idx" class="res-item">
            <button
              v-if="row.images?.[0]"
              class="res-thumb"
              type="button"
              :title="`查看原图：${row.images[0].filename}`"
              @click="previewImage(row.images[0])"
            >
              <img :src="thumbUrl(row.images[0])" :alt="row.images[0].filename" loading="lazy" />
            </button>
            <span v-else class="res-thumb placeholder">…</span>

            <div class="res-body">
              <div class="res-prompt" :title="row.prompt_preview ?? ''">
                {{ row.prompt_preview || '（无预览）' }}
              </div>
              <div class="res-meta">
                <span :class="['res-status', row.status]">
                  {{ statusLabel(row.status) }}
                </span>
                <span v-if="row.seed" class="job-meta">seed {{ row.seed }}</span>
                <span v-if="row.error" class="res-error">{{ row.error }}</span>
              </div>
            </div>

            <button
              v-if="row.images?.[0]"
              class="btn btn-sm"
              type="button"
              title="在资源管理器中定位原图"
              @click="revealImage(row.images[0])"
            >
              定位
            </button>
          </article>
          <div v-if="!job.items?.length" class="job-empty">无明细</div>
        </div>
      </template>
    </div>

    <template #footer>
      <template v-if="tab === 'config'">
        <label
          v-if="showQuickToggle"
          class="quick-toggle"
          title="保存当前替换清单与出图设置，之后在画廊点工具栏按钮直接重跑"
        >
          <input type="checkbox" :checked="quickMode" @change="onQuickModeChange" />
          <span>记住设置，之后一键重跑（不再弹窗）</span>
        </label>
        <span class="note">只影响本次出图，不修改提示词库</span>
        <span class="spacer" />
        <button class="btn btn-sm" @click="closeModal">取消</button>
        <button
          class="btn btn-sm primary"
          :class="{ loading: submitting }"
          :disabled="submitting || !selectedCount || !caps.prompt || needsImage || !wfPath"
          @click="submit"
        >
          {{ submitting ? '提交中…' : submitLabel }}
        </button>
      </template>
      <template v-else>
        <span class="note">关闭弹窗后任务继续执行</span>
        <span class="spacer" />
        <button class="btn btn-sm" @click="tab = 'config'">继续替换</button>
        <button class="btn btn-sm" @click="emit('go-jobs')">打开任务页</button>
        <button class="btn btn-sm primary" @click="closeModal">关闭</button>
      </template>
    </template>

    <Lightbox
      v-if="previewOpen"
      :items="previewItems"
      :index="0"
      :readonly="previewReadonly"
      :workflows="workflows"
      :raised="raised"
      @close="closePreviewImage"
      @jump-to-prompt="(id) => emit('jump-to-prompt', id)"
    />
  </Modal>
</template>

<style scoped>
.tabs {
  display: flex;
  gap: var(--gap-xs);
}

.pane {
  box-sizing: border-box;
  height: 100%;
  padding: var(--gap) var(--gap-lg);
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}

/* ---------- 任务与结果页签 ---------- */

.job-pane {
  box-sizing: border-box;
  height: 100%;
  padding: var(--gap) var(--gap-lg);
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}

.job-empty {
  flex: 1;
  display: grid;
  place-items: center;
  padding: var(--gap-2xl);
  color: var(--muted);
  font-size: var(--fs-sm);
  text-align: center;
}

.job-summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--gap);
  font-size: var(--fs-sm);
}

.job-status {
  font-weight: 600;
}

.job-status.running,
.job-status.pending {
  color: var(--accent-link);
}

.job-status.done {
  color: var(--success);
}

.job-status.error,
.job-status.cancelled,
.job-status.stopped {
  color: var(--danger);
}

.job-count {
  font-variant-numeric: tabular-nums;
  color: var(--text);
}

.job-meta {
  color: var(--muted);
  font-size: var(--fs-xs);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.job-progress {
  flex: none;
  height: 4px;
  border-radius: var(--radius-pill);
  background: var(--panel-3);
  overflow: hidden;
}

.job-bar {
  height: 100%;
  background: var(--primary);
  transition: width 0.3s;
}

.job-bar.done {
  background: var(--success);
}

.job-bar.error {
  background: var(--danger);
}

.job-hint {
  margin: 0;
  color: var(--muted);
  font-size: var(--fs-xs);
}

.res-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
}

.res-item {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel-2);
}

.res-thumb {
  flex: none;
  width: 96px;
  height: 96px;
  padding: 0;
  border: none;
  border-radius: var(--radius-sm);
  background: var(--panel-3);
  overflow: hidden;
  display: grid;
  place-items: center;
  cursor: zoom-in;
}

.res-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.res-thumb.placeholder {
  color: var(--muted);
  cursor: default;
}

.res-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
}

.res-prompt {
  font-size: var(--fs-sm);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.res-meta {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  font-size: var(--fs-xs);
}

.res-status.done {
  color: var(--success);
}

.res-status.error {
  color: var(--danger);
}

.res-status.running,
.res-status.pending {
  color: var(--accent-link);
}

.res-error {
  color: var(--danger);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.res-item > .btn {
  flex: none;
}

.context {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
}

.context-row {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  flex-wrap: wrap;
  min-width: 0;
}

/* 工作流吃满这一行剩下的宽度：完整名称不再被压到 242px */
.context-row .wf-picker {
  flex: 1 1 260px;
  max-width: none;
}

.policy-row {
  gap: var(--gap-sm);
}

.muted {
  color: var(--muted);
}

.hint {
  color: var(--muted);
  font-size: var(--fs-xs);
  white-space: nowrap;
}

.missing-seg {
  align-items: center;
}

.missing-seg .muted {
  color: var(--muted);
  font-size: var(--fs-xs);
  white-space: nowrap;
}

.step-no,
.panel-head .step-no {
  display: inline-grid;
  place-items: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--primary-soft);
  color: var(--accent-link);
  font-size: var(--fs-xs);
  font-weight: 600;
  flex: none;
}

.step-title {
  font-weight: 600;
  font-size: var(--fs-sm);
  color: var(--text);
}

.type-select {
  min-width: 150px;
}

.add-type {
  width: 100%;
  box-sizing: border-box;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap-xs);
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: var(--gap-xs);
  padding: 2px 6px 2px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  background: var(--panel);
  color: var(--muted);
  font-size: var(--fs-xs);
  line-height: 1.6;
  cursor: pointer;
}

.chip:hover {
  border-color: var(--border-strong);
}

.chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--accent-link);
}

.chip.empty .chip-type {
  color: var(--warn);
}

.chip-badge {
  padding: 0 4px;
  border-radius: var(--radius-pill);
  background: var(--primary-soft);
  color: var(--accent-link);
  font-size: var(--fs-xs);
}

.chip-x {
  padding: 0 2px;
  color: var(--muted);
  font-size: var(--fs-sm);
}

.chip-x:hover {
  color: var(--danger);
}

.editor-head {
  display: flex;
  align-items: center;
  gap: var(--gap-xs);
  flex-wrap: wrap;
  min-width: 0;
}

.wf-label {
  flex: none;
  color: var(--muted);
  font-size: var(--fs-xs);
  white-space: nowrap;
}

.seg {
  display: flex;
  gap: var(--gap-xs);
}

.seg .btn.on {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--accent-link);
}

/* 三列并排：②替换清单 ③完整提示词 ④将发生什么 各占一列 */
.main {
  flex: 1;
  min-height: 0;
  display: grid;
  gap: var(--gap);
  align-items: stretch;
}

.main-triple {
  grid-template-columns: minmax(300px, 1fr) minmax(340px, 1.1fr) minmax(380px, 1.2fr);
}

/* 批量入口没有独立提示词编辑器，退回两列 */
.main-double {
  grid-template-columns: minmax(320px, 1fr) minmax(0, 1.6fr);
}

.left,
.right {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
  padding: var(--gap-sm);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel-2);
}

.panel-head {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  min-width: 0;
  font-size: var(--fs-sm);
  color: var(--muted);
}

.right-head {
  flex-wrap: wrap;
  row-gap: var(--gap-xs);
}

/* 锁定提示词是上下文，不是按钮：描边弱化，避免和可点控件抢注意力 */
.scope-chip {
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 1px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  color: var(--muted);
  font-size: var(--fs-xs);
}

/* 单条入口的主编辑器：全宽、随内容长高，一眼看完整条提示词 */
.prompt-editor {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
  padding: var(--gap-sm);
  border: 1px solid var(--primary);
  border-radius: var(--radius-sm);
  background: var(--panel-2);
}

.prompt-editor-head {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
}

/* 第 3 列的提示词框吃满整列高度：跟随弹窗弹性伸缩，超出才内部滚动 */
.prompt-editor .full-prompt-input {
  flex: 1 1 0;
  min-height: 0;
  max-height: none;
  height: auto;
  resize: none;
  overflow-y: auto;
}

.op-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--gap-sm);
  min-height: 30px;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel);
  color: var(--muted);
  font-size: var(--fs-sm);
}

.op-summary b {
  color: var(--text);
  font-weight: 600;
}

.op-summary .sep {
  color: var(--border-strong);
}

.content-input {
  width: 100%;
  box-sizing: border-box;
  flex: 0 0 104px;
  height: 104px;
  min-height: 104px;
  max-height: none;
  resize: none;
  font: inherit;
  font-size: var(--fs-sm);
  line-height: 1.5;
  color: var(--text);
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
}

.cand-search,
.prompt-search {
  width: 100%;
  box-sizing: border-box;
}

.prompt-search {
  flex: 1 1 200px;
  min-width: 140px;
  width: auto;
}

.cand-list {
  flex: 1 1 auto;
  min-height: 160px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 4px;
  background: var(--panel);
}

.cand-row {
  display: flex;
  flex-direction: column;
  gap: 1px;
  text-align: left;
  padding: 4px 6px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text);
}

.cand-row:hover {
  background: var(--panel-3);
}

.cand-row.on {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.cand-content {
  font-size: var(--fs-sm);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cand-meta {
  font-size: var(--fs-xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.list-toolbar {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  flex-wrap: wrap;
}

.prompt-list {
  flex: 1;
  min-height: 160px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: var(--gap-xs);
  background: var(--panel);
}

.empty-line {
  flex: 1;
  min-height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 14px;
  color: var(--muted);
  font-size: var(--fs-sm);
  line-height: 1.55;
}

/* 每条提示词一张差异卡：旧块/新块完整换行，不再单行省略 */
.row.diff-card {
  display: flex;
  flex-direction: column;
  gap: var(--gap-xs);
  padding: var(--gap-sm);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel-2);
  font-size: var(--fs-sm);
}

.row.diff-card:hover {
  border-color: var(--border-strong);
}

.row.diff-card.picked {
  border-color: var(--primary);
  box-shadow: inset 2px 0 0 var(--primary);
}

.diff-head {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  min-width: 0;
}

.pick {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
  min-width: 0;
  cursor: pointer;
}

.name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  font-weight: 600;
}

.tag {
  flex: none;
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  font-size: var(--fs-xs);
  line-height: 1.6;
}

.append-tag {
  background: var(--primary-soft);
  color: var(--accent-link);
}

.replace-tag {
  background: color-mix(in srgb, var(--success) 14%, transparent);
  color: var(--success);
}

.diff-body {
  display: flex;
  flex-direction: column;
  gap: var(--gap-sm);
}

.diff-note {
  color: var(--muted);
  font-size: var(--fs-sm);
}

.diff-block {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 5px 8px;
  border-left: 2px solid var(--border-strong);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  background: var(--panel);
}

.new-block {
  border-left-color: var(--primary);
  background: color-mix(in srgb, var(--primary) 8%, transparent);
}

.diff-label {
  color: var(--muted);
  font-size: var(--fs-xs);
}

.new-block .diff-label {
  color: var(--accent-link);
}

.old,
.new {
  display: block;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: var(--fs-sm);
  line-height: 1.55;
}

.old {
  color: var(--muted);
}

.new {
  color: var(--text);
}

.full-prompt {
  padding-top: 6px;
  border-top: 1px dashed var(--border);
}

.full-prompt-head {
  display: flex;
  align-items: center;
  gap: var(--gap-sm);
}

/* 完整提示词可编辑：给足高度，长提示词不用在只读小块里憋着 */
.full-prompt-input {
  width: 100%;
  box-sizing: border-box;
  min-height: 132px;
  max-height: 320px;
  resize: vertical;
  margin-top: 4px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--panel);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-sm);
  line-height: 1.55;
}

.full-prompt-hint {
  display: block;
  margin-top: 2px;
  color: var(--muted);
  font-size: var(--fs-xs);
}

.count {
  color: var(--muted);
  font-size: var(--fs-sm);
  white-space: nowrap;
}

.warn {
  color: var(--warn);
  font-size: var(--fs-sm);
}

.note {
  color: var(--muted);
  font-size: var(--fs-sm);
}

/* 画廊入口的免弹窗开关：和底部说明文案并排 */
.quick-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text);
  font-size: var(--fs-sm);
  white-space: nowrap;
  cursor: pointer;
}

.quick-toggle input {
  margin: 0;
}

.spacer {
  flex: 1;
}

@media (max-width: 1100px) {
  /* 窗口不够宽时退回纵向堆叠，避免三列挤成纸条 */
  .main-triple,
  .main-double {
    grid-template-columns: minmax(0, 1fr);
    overflow-y: auto;
  }

  .left,
  .right,
  .prompt-editor {
    min-height: 320px;
  }
}

@media (max-width: 700px) {
  /* 窄屏时工作流独占一行，避免和类型/范围抢位置 */
  .context-row .wf-picker {
    flex-basis: 100%;
  }
}
</style>
