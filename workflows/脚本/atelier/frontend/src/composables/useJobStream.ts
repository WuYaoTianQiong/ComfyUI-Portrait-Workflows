import { onBeforeUnmount } from 'vue'

import { jobEventsUrl } from '../api/jobs'
import type { JobSnapshot } from '../api/types'

/** 采样进度帧：易失信息，只有 job_id + 进度，不带整份任务快照。 */
export interface JobProgressEvent {
  job_id: number
  progress: { progress: number; max: number; current_node: string }
}

/**
 * 图库变更信号同时抛到 window 上。
 *
 * 起因：监听任务的组件只关心自己那几个 job，而「某张图被删 / 被找回」跟 job
 * 没关系 —— 横评格子、画廊缓存都得重取。用一条自定义事件广播出去，谁需要谁监听，
 * 不必把 useJobStream 的订阅关系绑成一张网。
 */
export const IMAGES_CHANGED_EVENT = 'atelier:images-changed'

interface JobStreamOptions {
  /** 连接错误时回调；默认不关闭连接，交给浏览器重连。 */
  onError?: () => void
  /** 单任务模式：错误后不再等待重连。 */
  closeOnError?: boolean
  /** 进度帧回调（ComfyUI ws 事件转推）；不传就忽略。 */
  onProgress?: (event: JobProgressEvent) => void
  /** 图库变更回调（完整性巡检 / 后台扫描发现增删）；不传就忽略。 */
  onImages?: (reason: string) => void
}

interface Subscriber {
  handler: (snapshot: JobSnapshot) => void
  onProgress?: (event: JobProgressEvent) => void
  onImages?: (reason: string) => void
  ids: Set<number> | null
  active: boolean
  onError?: () => void
  closeOnError?: boolean
}

/**
 * 任务 SSE 的唯一连接。
 *
 * 多个页面/组合式同时订阅时只保留一个 EventSource（订阅全部任务），
 * 每个订阅者按自己的 id 集合过滤。断线重连由浏览器带 Last-Event-ID 完成，
 * 后端会补发缺口事件。
 *
 * 事件分两类：`job`（整份快照，可重放、带 id）与 `progress`（易失的采样步进，
 * 不带 id）。后者不走重放，所以断线期间丢掉的进度不需要补 —— 下一帧就是最新的。
 */
const subscribers = new Set<Subscriber>()
let source: EventSource | null = null

function dispatch(snapshot: JobSnapshot) {
  for (const sub of Array.from(subscribers)) {
    if (!sub.active) continue
    if (sub.ids && !sub.ids.has(snapshot.id)) continue
    sub.handler(snapshot)
  }
}

function dispatchProgress(event: JobProgressEvent) {
  for (const sub of Array.from(subscribers)) {
    if (!sub.active || !sub.onProgress) continue
    if (sub.ids && !sub.ids.has(event.job_id)) continue
    sub.onProgress(event)
  }
}

function dispatchImages(reason: string) {
  for (const sub of Array.from(subscribers)) {
    if (!sub.active || !sub.onImages) continue
    sub.onImages(reason)
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(IMAGES_CHANGED_EVENT, { detail: { reason } }))
  }
}

function ensureSource() {
  if (source) return
  const es = new EventSource(jobEventsUrl())
  source = es
  const parse = (event: Event) => {
    try {
      dispatch(JSON.parse((event as MessageEvent).data) as JobSnapshot)
    } catch {
      /* 心跳/异常帧忽略 */
    }
  }
  const parseProgress = (event: Event) => {
    try {
      const data = JSON.parse((event as MessageEvent).data) as JobProgressEvent
      if (data && typeof data.job_id === 'number' && data.progress) dispatchProgress(data)
    } catch {
      /* 忽略 */
    }
  }
  es.addEventListener('snapshot', parse)
  es.addEventListener('job', parse)
  es.addEventListener('progress', parseProgress)
  es.addEventListener('images', (event: Event) => {
    try {
      const data = JSON.parse((event as MessageEvent).data) as { reason?: string }
      dispatchImages(data?.reason ?? '')
    } catch {
      dispatchImages('')
    }
  })
  es.onerror = () => {
    for (const sub of Array.from(subscribers)) {
      if (!sub.active) continue
      sub.onError?.()
      if (sub.closeOnError) subscribers.delete(sub)
    }
    maybeClose()
  }
}

function maybeClose() {
  if (subscribers.size) return
  source?.close()
  source = null
}

export function useJobStream(
  onSnapshot: (snapshot: JobSnapshot) => void,
  options: JobStreamOptions = {},
) {
  const sub: Subscriber = {
    handler: onSnapshot,
    onProgress: options.onProgress,
    onImages: options.onImages,
    ids: null,
    active: false,
    onError: options.onError,
    closeOnError: options.closeOnError,
  }
  subscribers.add(sub)

  function open(ids: number[] | null = null) {
    if (ids && !ids.length) return
    sub.ids = ids ? new Set(ids) : null
    sub.active = true
    // close() 会把订阅者移出派发表（上一批全部结束 → 断开连接 → maybeClose）。
    // 之后再提交必须重新挂回去，否则连接会重建、事件却派发不到这个订阅者 ——
    // 表现就是「第一批有进度，后面每一批都停在排队中」。
    subscribers.add(sub)
    ensureSource()
  }

  function close() {
    subscribers.delete(sub)
    maybeClose()
  }

  onBeforeUnmount(close)

  return { open, close }
}
