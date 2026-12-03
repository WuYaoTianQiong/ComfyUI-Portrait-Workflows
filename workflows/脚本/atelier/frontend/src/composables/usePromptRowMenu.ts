import { computed, ref } from 'vue'

import type { ContextMenuItem } from '../components/ContextMenu.vue'

/**
 * 左侧提示词列表的行菜单（右键 / 悬浮「⋯」唤出）。
 *
 * 这里只做两件事：摆出条目、把点中的 `key` 抛回页面。具体动作全交给调用方 ——
 * 复制要读详情草稿（用户看到的可能是未保存的文本），收藏/置顶/删除要复用页面
 * 已有的 mutation 与确认框，搬进组合式只会再造一份状态。
 *
 * 删除是唯一带批量的条目：右击的那条已在勾选集合里时按整批删，和底部批量条
 * 的语义一致；其余条目只作用于被右击的那一条 —— 收藏/置顶混着选中态改，
 * 用户很难预期"这一下动了几条"。
 */
export interface PromptRowTarget {
  id: number
  /** 名称只用于菜单标题与确认框，可能是空串（回落 `#id`） */
  name: string
  isFavorite: boolean
  isPinned: boolean
  /** `nsfw` / `safe` / `pending`（空串 = 后端还没算出来）：分级条目用它打勾 */
  contentRating: string
  /** 视口坐标：右键取鼠标位置，点「⋯」取按钮位置 */
  x: number
  y: number
}

export interface PromptRowMenuDeps {
  /** 被右击的行在勾选集合里时返回勾选总数，否则 0（>1 才按整批删） */
  batchSize: (id: number) => number
  copyPrompt: (target: PromptRowTarget) => void | Promise<void>
  copyName: (target: PromptRowTarget) => void | Promise<void>
  setFavorite: (target: PromptRowTarget, favorite: boolean) => void
  togglePin: (target: PromptRowTarget) => void
  /** `''` = 清除覆盖，回落关键词判定 */
  setRating: (target: PromptRowTarget, rating: 'nsfw' | 'safe' | '') => void
  replaceFragment: (target: PromptRowTarget) => void
  remove: (target: PromptRowTarget, batch: boolean) => void | Promise<void>
}

export function usePromptRowMenu(deps: PromptRowMenuDeps) {
  const target = ref<PromptRowTarget | null>(null)

  const open = computed(() => target.value !== null)

  /** 只在"批量删"这一件事上用到，其余条目永远是单条 */
  const batchCount = computed(() => (target.value ? deps.batchSize(target.value.id) : 0))

  const title = computed(() => {
    const row = target.value
    if (!row) return ''
    const name = row.name || `#${row.id}`
    return batchCount.value > 1 ? `${name} · 已勾选 ${batchCount.value} 条` : name
  })

  const items = computed<ContextMenuItem[]>(() => {
    const row = target.value
    if (!row) return []
    const rating = row.contentRating
    return [
      { key: 'copy-prompt', label: '复制提示词' },
      { key: 'copy-name', label: '复制名称' },
      // 分级：和画廊图片右键同一套（18+ / 安全 / 清除覆盖），打勾表示当前生效的那一档
      { key: 'rating:nsfw', label: '标为 18+', checked: rating === 'nsfw', separatorBefore: true },
      { key: 'rating:safe', label: '标为安全', checked: rating === 'safe' },
      { key: 'rating:clear', label: '清除分级覆盖', hint: '回落关键词' },
      {
        key: 'favorite',
        label: row.isFavorite ? '取消收藏' : '收藏',
        separatorBefore: true,
      },
      { key: 'pin', label: row.isPinned ? '取消置顶' : '置顶' },
      {
        key: 'replace',
        label: '替换碎片出图',
        hint: '只改本次出图',
        separatorBefore: true,
      },
      {
        key: 'delete',
        label: batchCount.value > 1 ? `删除选中的 ${batchCount.value} 条` : '删除这条',
        hint: '出图记录保留',
        danger: true,
        separatorBefore: true,
      },
    ]
  })

  function show(next: PromptRowTarget) {
    target.value = next
  }

  function hide() {
    target.value = null
  }

  function select(key: string) {
    const row = target.value
    if (!row) return
    if (key === 'copy-prompt') void deps.copyPrompt(row)
    else if (key === 'copy-name') void deps.copyName(row)
    else if (key.startsWith('rating:')) {
      // `clear` 是菜单里的条目键，落到接口上是「空串 = 清除覆盖」，别把字面量透传下去
      const value = key.slice('rating:'.length)
      deps.setRating(row, value === 'clear' ? '' : (value as 'nsfw' | 'safe'))
    } else if (key === 'favorite') deps.setFavorite(row, !row.isFavorite)
    else if (key === 'pin') deps.togglePin(row)
    else if (key === 'replace') deps.replaceFragment(row)
    else if (key === 'delete') void deps.remove(row, batchCount.value > 1)
  }

  return { target, open, title, items, show, hide, select }
}
