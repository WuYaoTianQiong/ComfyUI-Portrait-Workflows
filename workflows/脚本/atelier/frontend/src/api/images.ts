/** 图库域：列表 / 分面 / 同步 / 批量删除 / 收藏 / 补齐 / 缺失清理。 */
import { apiGet, apiPost, type QueryParams } from './client'
import type { HistoryPage, ImageFacets, ImageIdsPage } from './types'

export interface LightSyncResult {
  added: number
  total: number
  busy: boolean
  /** 距上次扫描不足节流窗口，本次直接返回了缓存结果（没有真扫）。 */
  throttled?: boolean
}

export interface CleanupSample {
  id: number
  filename: string
  subfolder: string
  img_type: string
}

export interface CleanupPreview {
  success: boolean
  dry_run: boolean
  total: number
  will_clean: number
  samples: CleanupSample[]
  guarded: boolean
  message: string
}

export function listImages(params: QueryParams = {}) {
  return apiGet<HistoryPage>('/api/images', params)
}

export function listImageIds(params: QueryParams = {}) {
  return apiGet<ImageIdsPage>('/api/images/ids', params)
}

export function getImageFacets(params: QueryParams = {}) {
  return apiGet<ImageFacets>('/api/images/facets', params)
}

/** 增量扫描 output 目录；`busy=true` 表示后台已在扫描。
 *
 * 后端有节流：距上次真扫不足 20 秒会直接返回缓存（`throttled=true`）。
 * `force=true` 绕过节流立即真扫 —— 「重新扫描」按钮走这条。
 */
export function syncImagesLight(force = false) {
  return apiPost<LightSyncResult>(
    '/api/images/sync/light',
    undefined,
    force ? { force: true } : {},
  )
}

export interface FavoriteResult {
  success: boolean
  is_favorite: boolean
  /** 本次是否把关联提示词一并设为已收藏（图片无关联/未启用联动时为 false）。 */
  prompt_favorited?: boolean
}

/**
 * 设置图片收藏。
 *
 * `favorite` 显式给出目标状态时后端是幂等的（连点/重试不会来回翻转）；
 * 不传则兼容旧行为（取反）。`withPrompt=true` 时后端会把关联提示词也设为已收藏。
 */
export function setImageFavorite(id: number, withPrompt = false, favorite?: boolean) {
  const params: QueryParams = {}
  if (withPrompt) params.with_prompt = true
  if (typeof favorite === 'boolean') params.favorite = favorite
  return apiPost<FavoriteResult>(`/api/images/${id}/favorite`, undefined, params)
}

/** 临时试跑「存为提示词」后把整批图认领到新提示词名下。 */
export function linkImagesToPrompt(imageIds: number[], promptId: number) {
  return apiPost<{ success: boolean; linked: number }>('/api/images/link_prompt', {
    image_ids: imageIds,
    prompt_id: promptId,
  })
}

export interface ImageExistsItem {
  filename: string
  subfolder: string
  img_type: string
  exists: boolean
  /** 源文件版本；文件不在时为 null */
  version: string | null
}

export interface ImageRefInput {
  filename: string
  subfolder?: string | null
  img_type?: string | null
}

/**
 * 批量核对图片文件是否还在。
 *
 * 横评 / 试跑的格子是按「任务快照里的文件名」直接显示的，图被删掉之后既没有
 * SSE 事件、也不会自动重查，界面就会一直挂着一张裂图或旧缓存。回到面板 /
 * 窗口重新聚焦时用一次批量 stat 对齐状态，比逐张点开才发现图没了要好。
 */
export function checkImagesExist(refs: readonly ImageRefInput[]) {
  return apiPost<{ items: ImageExistsItem[] }>('/api/media/exists', {
    refs: refs.map((ref) => ({
      filename: ref.filename,
      subfolder: ref.subfolder ?? '',
      img_type: ref.img_type ?? 'output',
    })),
  })
}

export function batchDeleteImages(ids: number[], deleteFiles: boolean) {
  return apiPost<{ success: boolean; deleted: number; files_deleted: number }>(
    '/api/images/batch_delete',
    { ids, delete_files: deleteFiles },
  )
}

export function backfillImageTaxonomy() {
  return apiPost<{ success: boolean; backfilled: number }>('/api/images/backfill_taxonomy')
}

/** 内容分级：`''` = 清除覆盖，回落到「来源提示词 > 安全」的派生口径。 */
export type ImageRating = 'nsfw' | 'pending' | 'safe' | ''

export interface SetRatingResult {
  success: boolean
  /** 实际写入的图片数（已软删的 id 会被跳过） */
  updated: number
  /** 同步写入的提示词数；`syncPrompt=false` 时恒为 0 */
  prompts_updated: number
}

/**
 * 批量设置图片分级，并同步到来源提示词。
 *
 * 只写图片覆盖会出现「图上 18+、提示词页还是安全」的两套账，所以默认联动；
 * 代价是同一提示词下的其它图会一起变（它们继承提示词分级）。
 */
export function setImagesRating(ids: number[], rating: ImageRating, syncPrompt = true) {
  return apiPost<SetRatingResult>('/api/images/rating', {
    ids,
    rating,
    sync_prompt: syncPrompt,
  })
}

/**
 * 缺失记录清理：默认只预览；执行必须显式 `dryRun: false`（后端还要求 confirm）。
 * 缺失占比过半时后端会熔断拒绝，确认文件确实丢失后可传 `force: true` 强制放行。
 */
export function cleanupMissingImages(
  params: QueryParams = {},
  options: { dryRun: boolean; force?: boolean } = { dryRun: true },
) {
  const query: QueryParams = { ...params, dry_run: options.dryRun }
  if (!options.dryRun) query.confirm = true
  if (options.force) query.force = true
  return apiPost<CleanupPreview & { cleaned?: number }>(
    '/api/images/cleanup_missing',
    undefined,
    query,
  )
}
