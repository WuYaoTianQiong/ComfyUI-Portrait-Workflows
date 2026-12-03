import { computed, effectScope, ref, watch } from 'vue'
import type { Ref, WritableComputedRef } from 'vue'

/**
 * 出图比例按「作用域 + 工作流」分别记忆。
 *
 * 空字符串表示"用工作流默认比例"，由 `WorkflowParams` 在拿到 ratios 后补上；
 * 这样新建工作流或切换工作流时不会继承上一个工作流的比例。
 *
 * 作用域口径与画质一致（`pb.aspectRatio.<scope>:<path>`，不传 scope 用老键
 * `pb.aspectRatio:<path>`）：提示词页和批量替换弹窗各记各的，第一次进入新
 * 作用域时读老键继承一次。
 */

const LEGACY_PREFIX = 'pb.aspectRatio:'
/** 带作用域的键：`pb.aspectRatio.<scope>:<path>`，与老键一眼可分。 */
const SCOPED_PREFIX = 'pb.aspectRatio.'
const cache = new Map<string, Ref<string>>()

/**
 * 落盘用的 watch 必须活在组件之外。
 *
 * 这些 ref 是模块级 cache，首次创建往往发生在某个组件的 setup 里（试跑面板
 * setup 中立即求值计划 → 逐流参数被创建）。默认 `watch` 会挂到当前组件的
 * effect scope 上，组件一卸载就被 stop，之后对同一 ref 的所有修改只改内存、
 * 不再写 localStorage —— 表现为「改完比例，刷新页面又变回上次的值」，
 * 而且是否复现取决于这次会话里谁先创建了那个 ref（所以看起来是"有几率"）。
 * detached scope 不挂在任何父 scope 下，随模块一直活到刷新。
 */
const persistScope = effectScope(true)

/** 作用域既可以是固定名字，也可以是会变的名字（如弹窗按入口切换存储位置）。 */
export type RatioScope = string | undefined | (() => string | undefined)

function resolveScope(scope: RatioScope): string | undefined {
  return typeof scope === 'function' ? scope() : scope
}

function storageKey(scope: string | undefined, path: string): string {
  if (!scope) return LEGACY_PREFIX + path
  return `${SCOPED_PREFIX}${scope}:${path}`
}

function readRatio(scope: string | undefined, path: string): string {
  if (!path) return ''
  try {
    const own = scope ? localStorage.getItem(storageKey(scope, path)) : null
    return own ?? localStorage.getItem(LEGACY_PREFIX + path) ?? ''
  } catch {
    return ''
  }
}

function ratioRefFor(scope: string | undefined, path: string): Ref<string> {
  const key = `${scope ?? ''}|${path}`
  const cached = cache.get(key)
  if (cached) return cached
  const ratio = ref(readRatio(scope, path))
  if (path) {
    persistScope.run(() => {
      watch(ratio, (value) => {
        try {
          if (value) localStorage.setItem(storageKey(scope, path), value)
          else localStorage.removeItem(storageKey(scope, path))
        } catch {
          /* 隐私模式下忽略 */
        }
      })
    })
  }
  cache.set(key, ratio)
  return ratio
}

export function useWorkflowAspectRatio(
  workflowPath: Ref<string>,
  scope?: RatioScope,
): WritableComputedRef<string> {
  return computed({
    get: () => ratioRefFor(resolveScope(scope), workflowPath.value).value,
    set: (value: string) => {
      ratioRefFor(resolveScope(scope), workflowPath.value).value = value
    },
  })
}
