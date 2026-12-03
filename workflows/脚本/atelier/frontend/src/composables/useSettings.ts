import { computed, ref, watch } from 'vue'
import type { Ref, WritableComputedRef } from 'vue'

/**
 * 出图设置（工作流 / 方向），持久化到 localStorage。
 *
 * 画质与比例不在这里：它们按「作用域 + 工作流」分别记忆，见 `useWorkflowQuality` /
 * `useWorkflowAspectRatio`。
 *
 * 旧前端把这些塞进 UiState 的十几个 key 里，且和画廊筛选混在一起；
 * 这里单独一份，键名带 `pb.` 前缀，语义清晰。
 */
export type Orientation = 'portrait' | 'landscape'

/**
 * 工作流设置的作用域 = 一个页面或一个弹窗。
 *
 * 历史教训：所有入口共用一份 `pb.workflowPath` 时，在「批量替换碎片」弹窗里
 * 换掉工作流，提示词页顶部、缺图补跑、批量出图会一起变；关掉再打开，也分不清
 * 看到的是自己上次选的还是别的入口改过的。
 *
 * 因此每个作用域各存一份「选中的工作流 + 画质 + 比例」，互不覆盖：
 * - 名字是 `页面` 或 `页面.弹窗`，一个作用域只服务一个入口；
 * - 画廊与它自己的「替换碎片」弹窗共用 `gallery` —— 画廊本身没有工作流选择器，
 *   选择入口就在那个弹窗里，拆开反而会出现"改了选择但页面用另一个"的死角。
 */
export type WorkflowScope =
  | 'prompt'
  | 'prompt.replace.batch'
  | 'prompt.replace.single'
  | 'prompt.missing'
  | 'prompt.batchGenerate'
  | 'composer'
  | 'editor'
  | 'upscale'
  | 'gallery'
  | 'trial'
  | 'rerun'

const KEY_PREFIX = 'pb.'

/**
 * 页面级老键名：初版就在用，不能改名，否则用户已经选好的工作流会丢。
 * 其余作用域统一用 `pb.workflowPath.<scope>`。
 */
const LEGACY_SCOPE_KEYS: Record<string, string> = {
  prompt: 'workflowPath',
  composer: 'composerWorkflowPath',
  editor: 'faceswapWorkflowPath',
  upscale: 'upscaleWorkflowPath',
}

function scopeKey(scope: string): string {
  return KEY_PREFIX + (LEGACY_SCOPE_KEYS[scope] ?? `workflowPath.${scope}`)
}

function read<T extends string>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(KEY_PREFIX + key)
    return (raw as T) || fallback
  } catch {
    return fallback
  }
}

function write(key: string, value: string) {
  try {
    localStorage.setItem(KEY_PREFIX + key, value)
  } catch {
    /* 隐私模式下 localStorage 可能不可用，忽略即可 */
  }
}

function readScope(scope: string): string {
  try {
    return localStorage.getItem(scopeKey(scope)) ?? ''
  } catch {
    return ''
  }
}

function writeScope(scope: string, value: string) {
  try {
    localStorage.setItem(scopeKey(scope), value)
  } catch {
    /* 隐私模式下 localStorage 可能不可用，忽略即可 */
  }
}

/** 同一作用域全局只建一个 ref：页面与它自己打开的弹窗读写的是同一份。 */
const scopeRefs = new Map<string, Ref<string>>()

export function scopeWorkflow(scope: string): Ref<string> {
  const cached = scopeRefs.get(scope)
  if (cached) return cached
  // 显式标注类型：ref(readScope(...)) 会被推断成字面量类型，后面赋别的字符串就报错
  const state = ref<string>(readScope(scope))
  watch(state, (value) => writeScope(scope, value))
  scopeRefs.set(scope, state)
  return state
}

/**
 * 弹窗自己的那份工作流。
 *
 * 本作用域选过就用自己那份；还没选过才显示 `fallback`（通常是父页面当前的选择），
 * 此时不写盘 —— 用户没在弹窗里做过选择，就不该凭空多出一条"弹窗记忆"。
 * 一旦在弹窗里换过工作流，之后只认自己那份，页面再改也不影响它。
 */
export function useScopedWorkflow(
  scope: () => string,
  fallback?: () => string,
): WritableComputedRef<string> {
  return computed<string>({
    get: () => scopeWorkflow(scope()).value || fallback?.() || '',
    set: (value) => {
      scopeWorkflow(scope()).value = value
    },
  })
}

/**
 * 工作流按作用域独立：换脸要的是「双 LoadImage 的换脸工作流」，和文生图工作流
 * 不是同一个集合，共用一份会把另一页的出图工作流改掉。
 */
const workflowPath = scopeWorkflow('prompt')
const composerWorkflowPath = scopeWorkflow('composer')
const faceswapWorkflowPath = scopeWorkflow('editor')
const upscaleWorkflowPath = scopeWorkflow('upscale')
const orientation = ref<Orientation>(read('orientation', 'portrait') as Orientation)

/**
 * 删除出图记录时是否连磁盘原图一起删。
 *
 * 破坏性选项，默认关闭；但用户一旦勾选就记住（画廊批量删除与灯箱单条删除
 * 共用这一份），下次打开确认框仍是勾选态，不用每次重新勾。
 */
// 显式写 <string>：否则 T 会被推断成字面量 '0'，和 '1' 的比较会被 TS 判成无意义
const deleteFiles = ref<boolean>(read<string>('deleteFiles', '0') === '1')

/**
 * 出图归档子目录（相对 ComfyUI output）。空字符串 = 旧的平铺行为。
 * 支持 {date}/{month}/{year}/{workflow}/{job_id}/{quality}/{orientation} 变量，
 * 由后端展开并做安全校验。
 */
const outputSubfolder = ref<string>(read('outputSubfolder', ''))

/**
 * 画廊收藏图片时，是否同时把关联提示词设为已收藏。
 *
 * 单向联动：只在收藏图片时同步；取消收藏图片不会反向取消提示词。
 * 默认开启，用户仍可在画廊工具栏关闭并记住选择。
 */
const favoriteWithPrompt = ref<boolean>(read<string>('favoriteWithPrompt', '1') === '1')

watch(orientation, (v) => write('orientation', v))
watch(deleteFiles, (v) => write('deleteFiles', v ? '1' : '0'))
watch(outputSubfolder, (v) => write('outputSubfolder', v))
watch(favoriteWithPrompt, (v) => write('favoriteWithPrompt', v ? '1' : '0'))

export function useSettings() {
  return {
    workflowPath,
    composerWorkflowPath,
    faceswapWorkflowPath,
    upscaleWorkflowPath,
    orientation,
    deleteFiles,
    outputSubfolder,
    favoriteWithPrompt,
  }
}
