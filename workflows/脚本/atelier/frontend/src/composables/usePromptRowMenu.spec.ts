import { describe, expect, it, vi } from 'vitest'

import { usePromptRowMenu, type PromptRowTarget } from './usePromptRowMenu'

const row: PromptRowTarget = {
  id: 7,
  name: '便利店夜景',
  isFavorite: false,
  isPinned: false,
  contentRating: 'pending',
  x: 120,
  y: 240,
}

function setup(batchSize = 0) {
  const copyPrompt = vi.fn()
  const copyName = vi.fn()
  const setFavorite = vi.fn()
  const togglePin = vi.fn()
  const setRating = vi.fn()
  const replaceFragment = vi.fn()
  const remove = vi.fn()
  const menu = usePromptRowMenu({
    batchSize: () => batchSize,
    copyPrompt,
    copyName,
    setFavorite,
    togglePin,
    setRating,
    replaceFragment,
    remove,
  })
  return { menu, copyPrompt, copyName, setFavorite, togglePin, setRating, replaceFragment, remove }
}

describe('usePromptRowMenu', () => {
  it('没打开时不摆条目，打开后按行的状态取文案', () => {
    const { menu } = setup()
    expect(menu.open.value).toBe(false)
    expect(menu.items.value).toEqual([])

    menu.show(row)
    expect(menu.open.value).toBe(true)
    expect(menu.title.value).toBe('便利店夜景')
    expect(menu.items.value.map((it) => it.key)).toEqual([
      'copy-prompt',
      'copy-name',
      'rating:nsfw',
      'rating:safe',
      'rating:clear',
      'favorite',
      'pin',
      'replace',
      'delete',
    ])
    expect(menu.items.value.find((it) => it.key === 'favorite')?.label).toBe('收藏')
    expect(menu.items.value.find((it) => it.key === 'delete')?.label).toBe('删除这条')
  })

  it('已收藏 / 已置顶时文案取反，名称空时标题回落 #id', () => {
    const { menu } = setup()
    menu.show({ ...row, name: '', isFavorite: true, isPinned: true })
    expect(menu.title.value).toBe('#7')
    expect(menu.items.value.find((it) => it.key === 'favorite')?.label).toBe('取消收藏')
    expect(menu.items.value.find((it) => it.key === 'pin')?.label).toBe('取消置顶')
  })

  it('分级条目按当前值打勾，点哪档就派哪档（清除派空串）', () => {
    const { menu, setRating } = setup()

    menu.show(row)
    expect(menu.items.value.find((it) => it.key === 'rating:nsfw')?.checked).toBe(false)
    expect(menu.items.value.find((it) => it.key === 'rating:safe')?.checked).toBe(false)

    const nsfwRow = { ...row, contentRating: 'nsfw' }
    menu.show(nsfwRow)
    expect(menu.items.value.find((it) => it.key === 'rating:nsfw')?.checked).toBe(true)
    expect(menu.items.value.find((it) => it.key === 'rating:safe')?.checked).toBe(false)

    menu.select('rating:safe')
    expect(setRating).toHaveBeenCalledWith(nsfwRow, 'safe')
    menu.select('rating:clear')
    expect(setRating).toHaveBeenLastCalledWith(nsfwRow, '')
  })

  it('每次点条目都按当前状态的相反值走，不依赖缓存', () => {
    const { menu, setFavorite } = setup()
    menu.show(row)
    menu.select('favorite')
    expect(setFavorite).toHaveBeenCalledWith(row, true)
  })

  it('右击的行在勾选集合里时删除按整批，标题带勾选数', () => {
    const { menu, remove } = setup(3)
    menu.show(row)
    expect(menu.title.value).toBe('便利店夜景 · 已勾选 3 条')
    expect(menu.items.value.find((it) => it.key === 'delete')?.label).toBe('删除选中的 3 条')

    menu.select('delete')
    expect(remove).toHaveBeenCalledWith(row, true)
  })

  it('只勾了当前这一条时仍按单条删', () => {
    const { menu, remove } = setup(1)
    menu.show(row)
    expect(menu.items.value.find((it) => it.key === 'delete')?.label).toBe('删除这条')
    menu.select('delete')
    expect(remove).toHaveBeenCalledWith(row, false)
  })

  it('其余条目只作用于被右击的那一条，关闭后不再派发', () => {
    const { menu, copyPrompt, copyName, togglePin, replaceFragment, setFavorite } = setup(5)
    menu.show(row)
    menu.select('copy-prompt')
    menu.select('copy-name')
    menu.select('pin')
    menu.select('replace')
    expect(copyPrompt).toHaveBeenCalledWith(row)
    expect(copyName).toHaveBeenCalledWith(row)
    expect(togglePin).toHaveBeenCalledWith(row)
    expect(replaceFragment).toHaveBeenCalledWith(row)

    menu.hide()
    menu.select('favorite')
    expect(setFavorite).not.toHaveBeenCalled()
    expect(menu.open.value).toBe(false)
  })
})
