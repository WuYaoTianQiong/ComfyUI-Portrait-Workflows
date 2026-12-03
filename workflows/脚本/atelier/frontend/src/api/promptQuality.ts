/** 提示词质量：查重（手动触发）与人物族裔规范化。 */
import { apiGet, apiPost } from './client'

export interface FragmentScores {
  [fragment: string]: number
}

export interface DuplicateEntry {
  id: number
  name: string
  tags: string
  created_at: string
  is_favorite: boolean
  prompt: string
}

export interface DuplicateSimilarity {
  weighted: number
  core_min: number
  fragments: FragmentScores
}

export interface DuplicateGroup {
  keeper: DuplicateEntry
  keeper_reason: string
  dups: (DuplicateEntry & { similarity: DuplicateSimilarity })[]
}

export interface DuplicateResult {
  scope: string
  analyzed: number
  group_count: number
  removable: number
  groups: DuplicateGroup[]
  /** true = 库里没查过，或查过之后库变了，需要重新扫。 */
  stale: boolean
  /** 正在后台跑的任务（有就说明在算）。 */
  running: { id: number; status: string; total: number; done: number } | null
  created_at?: string
  finished_at?: string
  message?: string
}

export interface ScanProgress {
  id: number
  status: 'running' | 'done' | 'failed'
  scope?: string
  total?: number
  done?: number
  error?: string
  analyzed?: number
  group_count?: number
  removable?: number
  groups?: DuplicateGroup[]
}

/** 读上次查重结果。不会触发计算。 */
export function getDuplicateReport(scope: '18+' | 'all' = '18+') {
  return apiGet<DuplicateResult>('/api/prompts/duplicates', { scope })
}

/** 手动触发查重：立刻返回，后台线程计算。 */
export function startDuplicateScan(scope: '18+' | 'all' = '18+', force = false) {
  return apiPost<
    | { reused: true; running: false; scan: unknown }
    | { reused: false; running: boolean; id?: number; status?: string }
  >('/api/prompts/duplicates/scan', { scope, force })
}

/** 轮询查重进度 / 结果。 */
export function getScanProgress(scanId: number) {
  return apiGet<ScanProgress>(`/api/prompts/duplicates/scan/${scanId}`)
}

export function deleteDuplicatePrompts(ids: number[], dryRun = false) {
  return apiPost<{ success: boolean; deleted: number; ids: number[]; missing: number[] }>(
    '/api/prompts/duplicates/delete',
    { ids, dry_run: dryRun },
  )
}

export interface EthnicityItem {
  id: number
  name: string
  notes: string[]
  tags_changed: boolean
  tags_before: string
  tags_after: string
  face_before: string
  face_after: string
}

export function listEthnicityCandidates(scope: '18+' | 'all' = '18+') {
  return apiGet<{ analyzed: number; changed: number; items: EthnicityItem[] }>(
    '/api/prompts/ethnicity',
    { scope },
  )
}

export function applyEthnicity(items: { id: number; updated_at?: string }[], dryRun = false) {
  return apiPost<{ success: boolean; applied: unknown[]; skipped: unknown[] }>(
    '/api/prompts/ethnicity/apply',
    { items, dry_run: dryRun },
  )
}
