import { computed, effectScope, ref, watch } from 'vue'
import type { Ref, WritableComputedRef } from 'vue'

/**
 * 画质按「作用域 + 工作流」分别记忆。
 *
 * 内部值是相对倍率 `0.75x…2.0x`：同一个档位在 Krea2（基准 1128×2008）
 * 和 Qwen（基准 832×1216）下实际尺寸不同，所以必须按工作流分开存。
 *
 * 再按作用域分开，是因为同一个工作流也会在多个入口出现：提示词页设 8K，
 * 打开「批量替换碎片」弹窗想临时跑 4K，两者不该互相改。
 * - 键名：`pb.quality.<scope>:<path>`；不传 scope 时用老键 `pb.quality:<path>`；
 * - 第一次进入新作用域时读老键当默认值（继承用户原有的选择，只继承一次），
 *   之后各存各的，不再互相影响。
 */

const LEGACY_PREFIX = 'pb.quality:'
/** 带作用域的键：`pb.quality.<scope>:<path>`，与老键 `pb.quality:<path>` 一眼可分。 */
const SCOPED_PREFIX = 'pb.quality.'
const DEFAULT_QUALITY = '1.0x'

/** 旧版本存的是 2K/4K/6K/8K/12K；读取时归一，避免旧选择失效。 */
const LEGACY_QUALITY: Record<string, string> = {
  '2K': '0.75x',
  '4K': '1.0x',
  '6K': '1.25x',
  '8K': '1.5x',
  '12K': '2.0x',
  high: '1.0x',
}

export function normalizeQualityKey(value: string | null | undefined): string {
  if (!value) return DEFAULT_QUALITY
  return LEGACY_QUALITY[value] ?? value
}

/** 作用域既可以是固定名字，也可以是会变的名字（如弹窗按入口切换存储位置）。 */
export type QualityScope = string | undefined | (() => string | undefined)

function resolveScope(scope: QualityScope): string | undefined {
  return typeof scope === 'function' ? scope() : scope
}

function storageKey(scope: string | undefined, path: string): string {
  if (!scope) return LEGACY_PREFIX + path
  return `${SCOPED_PREFIX}${scope}:${path}`
}

const cache = new Map<string, Ref<string>>()

/**
 * 落盘用的 watch 必须活在组件之外（与 `useWorkflowAspectRatio` 同一坑）：
 * 模块级 ref 首次可能在某个弹窗 / 页面的 setup 里被创建，默认 watch 会随那个
 * 组件卸载被 stop，之后改档位只改内存不落盘，刷新就回到旧值。
 */
const persistScope = effectScope(true)

function readQuality(scope: string | undefined, path: string): string {
  if (!path) return DEFAULT_QUALITY
  try {
    const own = scope ? localStorage.getItem(storageKey(scope, path)) : null
    return normalizeQualityKey(own ?? localStorage.getItem(LEGACY_PREFIX + path))
  } catch {
    return DEFAULT_QUALITY
  }
}

function qualityRefFor(scope: string | undefined, path: string): Ref<string> {
  const key = `${scope ?? ''}|${path}`
  const cached = cache.get(key)
  if (cached) return cached
  const quality = ref(readQuality(scope, path))
  if (path) {
    persistScope.run(() => {
      watch(quality, (value) => {
        try {
          localStorage.setItem(storageKey(scope, path), value)
        } catch {
          /* 隐私模式下 localStorage 不可用，忽略即可 */
        }
      })
    })
  }
  cache.set(key, quality)
  return quality
}

/**
 * 当前作用域下该工作流的画质档位；读写共用同一份，多处挂同一组合时保持同步。
 *
 * `scope` 传页面 / 弹窗的名字（见 `useSettings.ts` 的 `WorkflowScope`）；
 * 不传表示"这条工作流的通用档位"（横评逐流参数这类没有固定入口的场景）。
 */
export function useWorkflowQuality(
  workflowPath: Ref<string>,
  scope?: QualityScope,
): WritableComputedRef<string> {
  return computed({
    get: () => qualityRefFor(resolveScope(scope), workflowPath.value).value,
    set: (value: string) => {
      qualityRefFor(resolveScope(scope), workflowPath.value).value = normalizeQualityKey(value)
    },
  })
}
