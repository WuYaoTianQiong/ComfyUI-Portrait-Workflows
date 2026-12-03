/** 提示词域：列表 / 详情 / 出图历史 / 元数据 / 批量操作 / 导入导出。 */
import { apiDelete, apiGet, apiPost, apiPut, type QueryParams } from './client'
import type { PromptDetail, PromptListPage } from './types'

export interface PromptHistoryRefs {
  items: Array<{ id: number }>
}

export interface PromptIdsPage {
  ids: number[]
  total: number
}

export const PROMPT_EXPORT_URL = '/api/prompts/export'

export function listPrompts(params: QueryParams = {}) {
  return apiGet<PromptListPage>('/api/prompts', params)
}

/** 「全选全部」：当前筛选下的全部 id（不分页），不取正文。 */
export function listPromptIds(params: QueryParams = {}) {
  return apiGet<PromptIdsPage>('/api/prompts/ids', params)
}

export function getPrompt(id: number) {
  return apiGet<PromptDetail>(`/api/prompts/${id}`)
}

/** 只取 id，再由画廊同一套 `/api/images?ids=` 序列化，避免第二套图片 DTO。 */
export function getPromptHistoryRefs(id: number, limit = 24) {
  return apiGet<PromptHistoryRefs>(`/api/prompts/${id}/history`, { limit })
}

export function updatePrompt(id: number, payload: Partial<PromptDetail>) {
  return apiPut<{ success: boolean }>(`/api/prompts/${id}`, payload)
}

/**
 * 设置提示词收藏。
 *
 * `favorite` 显式给出目标状态时后端是幂等的（连点/重试不会来回翻转）；
 * 不传则兼容旧行为（取反）。
 */
export function setPromptFavorite(id: number, favorite?: boolean) {
  return apiPost<{ success: boolean; is_favorite: boolean }>(
    `/api/prompts/${id}/favorite`,
    undefined,
    typeof favorite === 'boolean' ? { favorite } : {},
  )
}

export function setPromptPinned(id: number) {
  return apiPost<{ success: boolean; is_pinned: boolean }>(`/api/prompts/${id}/pin`)
}

export function ratePrompt(id: number, rating: number) {
  return apiPost<{ success: boolean; rating: number }>(
    `/api/prompts/${id}/rate`,
    undefined,
    { rating },
  )
}

export function deletePrompt(id: number) {
  return apiDelete<{ success: boolean }>(`/api/prompts/${id}`)
}

export function batchFavoritePrompts(ids: number[], favorite = true) {
  return apiPost<{ success: boolean }>('/api/prompts/batch_favorite', { ids }, { favorite })
}

export function batchDeletePrompts(ids: number[]) {
  return apiPost<{ success: boolean; deleted: number }>('/api/prompts/batch_delete', { ids })
}

export function importPrompts(prompts: unknown[]) {
  return apiPost<{ success: boolean; imported: number; message: string }>(
    '/api/prompts/import',
    { prompts },
  )
}
